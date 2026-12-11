from __future__ import annotations

from importlib.util import find_spec
from io import BytesIO
from itertools import chain
import os
from pathlib import Path
from threading import Lock

from diary import MAX_TRANSCRIPT_LENGTH


SAMPLE_RATE = 16_000
# Allow a short final encoder chunk beyond the browser's five-minute limit.
MAX_PCM_BYTES = (5 * 60 + 3) * SAMPLE_RATE * 2
MODEL_REPO = "Systran/faster-whisper-base"
MODEL_REVISION = "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66"
MODEL_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
MEDIA_FORMATS = {"audio/webm": "matroska", "audio/mp4": "mov", "audio/ogg": "ogg"}


def diary_model_path(directory: Path) -> Path:
    return directory / "models" / "whisper-base"


def install_diary_model(directory: Path) -> Path:
    from huggingface_hub import snapshot_download

    destination = diary_model_path(directory)
    snapshot_download(
        repo_id=MODEL_REPO,
        revision=MODEL_REVISION,
        local_dir=destination,
        allow_patterns=MODEL_FILES,
        token=False,
    )
    return destination


class LocalDiaryTranscriber:
    def __init__(self, model_path: Path) -> None:
        self.model_path = model_path
        self._model = None
        self._lock = Lock()

    @property
    def available(self) -> bool:
        return all((self.model_path / name).is_file() for name in MODEL_FILES) and (
            find_spec("faster_whisper") is not None
        )

    def transcribe(self, media_type: str, audio: bytes) -> str:
        if not self._lock.acquire(blocking=False):
            raise BlockingIOError("Another memo is being transcribed. Try again when it finishes.")
        try:
            waveform = _decode_audio(media_type, audio)
            if not waveform.size:
                return ""
            if self._model is None:
                from faster_whisper import WhisperModel

                self._model = WhisperModel(
                    str(self.model_path),
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=min(4, os.cpu_count() or 1),
                    local_files_only=True,
                )
            segments, _ = self._model.transcribe(waveform, beam_size=3, vad_filter=True)
            transcript = " ".join(segment.text.strip() for segment in segments).strip()
            return transcript[:MAX_TRANSCRIPT_LENGTH]
        finally:
            self._lock.release()


def _decode_audio(media_type: str, audio: bytes):
    import av
    import numpy as np

    try:
        with av.open(BytesIO(audio), mode="r", format=MEDIA_FORMATS[media_type]) as source:
            if not source.streams.audio:
                raise ValueError("There is no audio track in this memo.")
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            with BytesIO() as pcm:
                for frame in chain(source.decode(audio=0), (None,)):
                    for resampled in resampler.resample(frame):
                        if pcm.tell() + resampled.samples * 2 > MAX_PCM_BYTES:
                            raise ValueError("Transcription supports memos up to five minutes.")
                        pcm.write(resampled.to_ndarray().tobytes())
                return np.frombuffer(pcm.getvalue(), dtype=np.int16).astype(np.float32) / 32768.0
    except av.FFmpegError:
        raise ValueError("This recording couldn’t be decoded for transcription.") from None


if __name__ == "__main__":
    from dashboard import data_directory

    install_diary_model(data_directory())
    print("Local Diary model installed.")

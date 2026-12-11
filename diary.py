"""Store voice memos and their notes on this device."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
import os
from pathlib import Path
import sqlite3
import struct
import wave
from owner_profile import MOOD_OPTIONS as PROFILE_MOOD_OPTIONS


MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_TRANSCRIPT_LENGTH = 10_000
AUDIO_MEDIA_TYPES = frozenset({"audio/webm", "audio/mp4", "audio/ogg"})
MOOD_OPTIONS = (*PROFILE_MOOD_OPTIONS, ("\U0001f973", "Excited"), ("\U0001f610", "Okay"), ("\U0001f630", "Anxious"))


@dataclass(frozen=True, slots=True)
class DiaryEntry:
    id: int
    created_at: str
    created_label: str
    transcript: str
    mood: str


class VoiceDiary:
    """Store entries and recordings together in a dedicated private database."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _connection(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            if self.path.is_symlink() or not self.path.is_file():
                raise ValueError("The local diary must be a regular file.")
        else:
            os.close(descriptor)
        with closing(sqlite3.connect(self.path, timeout=5)) as connection, connection:
            connection.execute("PRAGMA secure_delete = ON")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS diary_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    transcript TEXT NOT NULL DEFAULT '',
                    mood TEXT NOT NULL DEFAULT '',
                    media_type TEXT NOT NULL,
                    audio BLOB NOT NULL,
                    recording_key TEXT UNIQUE
                )
                """
            )
            yield connection

    def list_entries(self) -> tuple[DiaryEntry, ...]:
        if not self.path.exists() and not self.path.is_symlink():
            return ()
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT id, created_at, transcript, mood FROM diary_entries ORDER BY id DESC"
            ).fetchall()

        entries = []
        for entry_id, created_at, transcript, mood in rows:
            local = datetime.fromisoformat(created_at).astimezone()
            clock = local.strftime("%I:%M %p").lstrip("0")
            label = f"{local:%a, %b} {local.day}, {local.year} at {clock}"
            entries.append(DiaryEntry(entry_id, created_at, label, transcript, mood))
        return tuple(entries)

    def seed_demo(self) -> None:
        if self.list_entries():
            return
        audio = BytesIO()
        with wave.open(audio, "wb") as sample:
            sample.setparams((1, 2, 8000, 0, "NONE", ""))
            tone = struct.pack("<32h", *([500] * 16 + [-500] * 16))
            sample.writeframes(tone * 160)
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO diary_entries (created_at, transcript, mood, media_type, audio)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    datetime.now(UTC).isoformat(),
                    "This sample memo plays a short generated tone. Try recording your own note.",
                    MOOD_OPTIONS[0][0],
                    "audio/wav",
                    audio.getvalue(),
                ),
            )

    def record(self, media_type: str, audio: bytes, recording_key: str | None = None) -> int:
        if len(audio) > MAX_AUDIO_BYTES:
            raise ValueError("The recording exceeds the 10 MB limit.")
        if not _matches_recording_format(media_type, audio):
            raise ValueError("The recording is empty or does not match its audio format.")
        with self._connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO diary_entries (created_at, media_type, audio, recording_key)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (recording_key) DO NOTHING
                """,
                (datetime.now(UTC).isoformat(), media_type, audio, recording_key),
            )
            if cursor.rowcount:
                return cursor.lastrowid
            entry_id, = connection.execute(
                "SELECT id FROM diary_entries WHERE recording_key = ?", (recording_key,)
            ).fetchone()
            return entry_id

    def read_audio(self, entry_id: int) -> tuple[str, bytes]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT media_type, audio FROM diary_entries WHERE id = ?", (entry_id,)
            ).fetchone()
        if row is None:
            raise LookupError("Diary entry was not found.")
        return row

    def read_mood(self, entry_id: int) -> str:
        with self._connection() as connection:
            row = connection.execute("SELECT mood FROM diary_entries WHERE id = ?", (entry_id,)).fetchone()
        if row is None:
            raise LookupError("Diary entry was not found.")
        return row[0]

    def edit(self, entry_id: int, transcript: str, mood: str) -> None:
        if len(transcript) > MAX_TRANSCRIPT_LENGTH:
            raise ValueError("Keep the transcript to 10,000 characters or fewer.")
        if mood and not any(mood == emoji for emoji, _ in MOOD_OPTIONS):
            raise ValueError("Choose a mood from the list.")
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE diary_entries SET transcript = ?, mood = ? WHERE id = ?",
                (transcript, mood, entry_id),
            )
            if not cursor.rowcount:
                raise LookupError("Diary entry was not found.")

    def delete(self, entry_id: int) -> None:
        with self._connection() as connection:
            cursor = connection.execute("DELETE FROM diary_entries WHERE id = ?", (entry_id,))
            if not cursor.rowcount:
                raise LookupError("Diary entry was not found.")


def _matches_recording_format(media_type: str, audio: bytes) -> bool:
    if media_type == "audio/webm":
        return audio.startswith(b"\x1a\x45\xdf\xa3") and b"\x42\x82\x84webm" in audio[:256]
    if media_type == "audio/mp4":
        file_type_size = int.from_bytes(audio[:4], "big")
        return audio[4:8] == b"ftyp" and 16 <= file_type_size <= len(audio) and file_type_size % 4 == 0
    if media_type == "audio/ogg" and len(audio) >= 28 and audio.startswith(b"OggS\0"):
        data_start = 27 + audio[26]
        first_page_size = data_start + sum(audio[27:data_start])
        return first_page_size <= len(audio) and audio[data_start:first_page_size].startswith(
            (b"OpusHead", b"\x01vorbis")
        )
    return False

"use strict";

const diary = document.querySelector("[data-diary-recorder]");
const recordButton = diary.querySelector("[data-start-recording]");
const stopButton = diary.querySelector("[data-stop-recording]");
const saveButton = diary.querySelector("[data-save-recording]");
const discardButton = diary.querySelector("[data-discard-recording]");
const levelDisplay = diary.querySelector("[data-capture-level]");
const elapsedTime = diary.querySelector("[data-capture-time]");
const meter = diary.querySelector("meter");
const preview = diary.querySelector("[data-draft-audio]");
const statusLine = diary.querySelector("[data-diary-status]");
const csrfInput = diary.querySelector("#diary-csrf");

const maxSeconds = 5 * 60;
const maxBytes = 10 * 1024 * 1024;
const recordingType = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"]
  .find((type) => window.MediaRecorder?.isTypeSupported?.(type));
const canRecord = Boolean(navigator.mediaDevices?.getUserMedia && recordingType);
let capture = null;
let draft = null;

function updateRecorder(state, message, error = false) {
  recordButton.hidden = state !== "idle" && state !== "requesting";
  recordButton.disabled = !canRecord || state === "requesting";
  stopButton.hidden = state !== "recording";
  levelDisplay.hidden = state !== "recording" && state !== "stopping";
  preview.hidden = saveButton.hidden = discardButton.hidden = !draft;
  saveButton.disabled = discardButton.disabled = state === "saving";
  statusLine.textContent = message;
  statusLine.toggleAttribute("data-error", error);
}

function stopMicrophone(take) {
  clearInterval(take.timer);
  take.stopMeter?.();
  take.stream?.getTracks().forEach((track) => track.stop());
}

function discardDraft() {
  if (draft) {
    preview.removeAttribute("src");
    preview.load();
    URL.revokeObjectURL(draft.url);
    draft = null;
  }
}

function watchMicLevel(stream) {
  const AudioContext = window.AudioContext || window.webkitAudioContext;
  if (!AudioContext) return;

  let context;
  try {
    context = new AudioContext();
    const analyser = context.createAnalyser();
    analyser.fftSize = 256;
    const source = context.createMediaStreamSource(stream);
    source.connect(analyser);
    const samples = new Uint8Array(analyser.fftSize);
    let animation;
    const readLevel = () => {
      analyser.getByteTimeDomainData(samples);
      let energy = 0;
      for (const sample of samples) {
        const amplitude = (sample - 128) / 128;
        energy += amplitude * amplitude;
      }
      meter.value = Math.min(1, Math.sqrt(energy / samples.length) * 4);
      animation = requestAnimationFrame(readLevel);
    };
    readLevel();
    void context.resume().catch(() => {});
    return () => {
      cancelAnimationFrame(animation);
      source.disconnect();
      void context.close().catch(() => {});
      meter.value = 0;
    };
  } catch {
    void context?.close().catch(() => {});
  }
}

function stopRecording(message = "Play it back or save it to your diary.") {
  if (capture?.recorder?.state !== "recording") return;
  capture.message = message;
  clearInterval(capture.timer);
  capture.recorder.stop();
  updateRecorder("stopping", "Preparing playback…");
}

async function record() {
  if (capture || draft) return;
  const take = { chunks: [], bytes: 0, message: "Recording ended. Play back what was captured." };
  capture = take;
  updateRecorder("requesting", "Waiting for microphone permission…");
  try {
    take.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (capture !== take) {
      stopMicrophone(take);
      return;
    }

    const recorder = take.recorder = new MediaRecorder(take.stream, {
      mimeType: recordingType,
      audioBitsPerSecond: 64_000,
    });
    recorder.addEventListener("dataavailable", ({ data }) => {
      if (!data.size || capture !== take) return;
      take.bytes += data.size;
      if (take.bytes <= maxBytes) take.chunks.push(data);
      else stopRecording();
    });
    recorder.addEventListener("stop", () => {
      if (capture !== take) return;
      stopMicrophone(take);
      capture = null;
      if (!take.bytes || take.bytes > maxBytes) {
        const message = take.bytes ? "This recording is too large. Try a shorter memo." : "No audio was captured. Try recording again.";
        updateRecorder("idle", message, true);
        recordButton.focus();
        return;
      }
      const type = take.chunks[0].type || recorder.mimeType || recordingType;
      const audio = new Blob(take.chunks, { type });
      draft = { audio, url: URL.createObjectURL(audio), key: crypto.randomUUID() };
      preview.src = draft.url;
      updateRecorder("review", take.message);
      saveButton.focus();
    });
    recorder.start(1_000);
    const startedAt = performance.now();
    elapsedTime.textContent = "0:00";
    take.stopMeter = watchMicLevel(take.stream);
    take.timer = setInterval(() => {
      const seconds = Math.min(maxSeconds, Math.floor((performance.now() - startedAt) / 1_000));
      elapsedTime.textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
      if (seconds >= maxSeconds) stopRecording("Five-minute limit reached. Your memo is ready to review.");
    }, 200);
    updateRecorder("recording", "Recording…");
    stopButton.focus();
  } catch (error) {
    stopMicrophone(take);
    if (capture !== take) return;
    capture = null;
    const message = error.name === "NotAllowedError"
      ? "Allow microphone access in your browser to start recording."
      : "Couldn’t start recording. Check that a microphone is connected.";
    updateRecorder("idle", message, true);
    recordButton.focus();
  }
}

async function postDiary(path, options = {}) {
  const send = () => fetch(path, {
    ...options,
    method: "POST",
    mode: "same-origin",
    cache: "no-store",
    redirect: "error",
    headers: { ...options.headers, "X-CSRF-Token": csrfInput.value },
  });
  const originalToken = csrfInput.value;
  const response = await send();
  if (![401, 403].includes(response.status)) return response;
  if (csrfInput.value !== originalToken) return send();

  const current = await fetch("/diary", { redirect: "manual", cache: "no-store" });
  if (!current.ok) return response;
  const page = new DOMParser().parseFromString(await current.text(), "text/html");
  const token = page.querySelector("#diary-csrf")?.value;
  if (!token || token === originalToken) return response;
  document.querySelectorAll('.diary-layout input[name="csrf"]').forEach((input) => {
    input.value = token;
  });
  return send();
}

async function save() {
  if (!draft) return;
  const take = draft;
  updateRecorder("saving", "Saving your memo…");
  try {
    const response = await postDiary("/diary/entries", {
      headers: { "Idempotency-Key": take.key },
      body: take.audio,
    });
    if (response.ok) {
      const { id } = await response.json();
      discardDraft();
      window.location.assign(`/diary?saved=saved&entry=${id}#entry-${id}`);
      return;
    }
    const message = [401, 403].includes(response.status)
      ? "Sign in again in a new tab, then return here and retry Save memo."
      : "Couldn’t save your memo. Your recording is still here.";
    updateRecorder("review", message, true);
  } catch {
    updateRecorder("review", "Couldn’t save your memo. Check the connection and try again.", true);
  }
  saveButton.focus();
}

function enableEntryTranscription(button) {
  const entry = button.closest("[data-diary-entry]");
  const status = entry.querySelector("[data-analysis-status]");
  const editor = entry.querySelector(".diary-edit");
  const transcript = editor.querySelector('[name="transcript"]');
  const transcriptDraft = editor.querySelector("[data-transcript-draft]");
  const generatedText = transcriptDraft.querySelector("textarea");
  const mood = editor.querySelector('[name="mood"]');
  const moodDraft = editor.querySelector("[data-mood-draft]");
  const moodDescription = moodDraft.querySelector("[data-suggested-mood]");
  let transcriptWasEdited = false;
  let suggestedMood = "";

  function report(message, error = false) {
    status.textContent = message;
    status.toggleAttribute("data-error", error);
  }

  transcript.addEventListener("input", () => { transcriptWasEdited = true; });
  transcriptDraft.querySelector("[data-use-transcript]").addEventListener("click", () => {
    transcript.value = generatedText.value;
    transcriptWasEdited = true;
    transcriptDraft.hidden = true;
    transcript.focus();
    report("Transcript draft added. Review it and save changes.");
  });
  moodDraft.querySelector("[data-use-mood]").addEventListener("click", () => {
    mood.value = suggestedMood;
    moodDraft.hidden = true;
    mood.focus();
    report("Emoji selected. Save changes to keep it.");
  });

  button.addEventListener("click", async () => {
    button.disabled = true;
    report("Transcribing on this computer…");
    try {
      const response = await postDiary(button.dataset.transcribeUrl);
      const result = await response.json().catch(() => null);
      if (!response.ok) {
        const message = [401, 403].includes(response.status)
          ? "Sign in again in a new tab, then return here and retry."
          : typeof result?.detail === "string" ? result.detail : "Couldn’t transcribe this memo. Try again.";
        report(message, true);
        return;
      }
      if (typeof result?.transcript !== "string") {
        report("Couldn’t read the transcript. Try again.", true);
        return;
      }
      if (!result.transcript.trim()) {
        report("No speech was detected in this memo.");
        return;
      }

      const needsReview = transcriptWasEdited || Boolean(transcript.value);
      if (needsReview) generatedText.value = result.transcript;
      else transcript.value = result.transcript;
      transcriptDraft.hidden = !needsReview;

      const option = Array.from(mood.options).find((item) => item.value && item.value === result.mood?.emoji);
      suggestedMood = option?.value || "";
      moodDescription.textContent = option ? `Suggested mood · ${option.textContent.trim()}` : "";
      moodDraft.hidden = !suggestedMood;
      editor.open = true;
      report(needsReview
        ? "Generated transcript ready. Choose Use transcript to apply it."
        : "Transcript draft added. Review it and save changes.");
    } catch {
      report("Couldn’t transcribe this memo. Check the connection and try again.", true);
    } finally {
      button.disabled = false;
    }
  });

  button.hidden = false;
}

document.querySelectorAll("[data-transcribe-url]").forEach(enableEntryTranscription);
recordButton.addEventListener("click", record);
stopButton.addEventListener("click", () => stopRecording());
saveButton.addEventListener("click", save);
discardButton.addEventListener("click", () => {
  discardDraft();
  updateRecorder("idle", "Recording discarded.");
  recordButton.focus();
});
window.addEventListener("beforeunload", (event) => {
  if (!capture?.recorder && !draft) return;
  event.preventDefault();
  event.returnValue = true;
});
window.addEventListener("pagehide", () => {
  const take = capture;
  capture = null;
  if (take) stopMicrophone(take);
  discardDraft();
  updateRecorder("idle", "Record up to 5 minutes.");
});
updateRecorder("idle", canRecord ? "Record up to 5 minutes." : "Recording is unavailable in this browser.", !canRecord);

for (const button of document.querySelectorAll("[data-confirm]")) {
  button.closest("form").addEventListener("submit", (event) => {
    if (!window.confirm(button.dataset.confirm)) event.preventDefault();
  });
}

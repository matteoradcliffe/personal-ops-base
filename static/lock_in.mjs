import { createTimer, remainingTime, restoreTimer, updateTimer } from "./lock_in_state.mjs";

const widget = document.querySelector("[data-lock-in]");
const summary = widget.querySelector("[data-lock-in-summary]");
const summaryTime = widget.querySelector("[data-lock-in-summary-time]");
const display = widget.querySelector("[data-lock-in-time]");
const status = widget.querySelector("[data-lock-in-status]");
const taskLabel = widget.querySelector("[data-lock-in-task]");
const notice = widget.querySelector("[data-lock-in-notice]");
const settingsForm = widget.querySelector("[data-lock-in-settings]");
const buttons = Object.fromEntries(
  [...widget.querySelectorAll("[data-timer-action]")].map((button) => [button.dataset.timerAction, button]),
);

const demo = widget.hasAttribute("data-demo");
const storageKey = `personal-ops-base:lock-in:v1:${demo ? "demo" : "owner"}`;
const taskNames = new Map(
  [...document.querySelectorAll("[data-task-row]")].map((row) => [
    row.dataset.taskRow,
    row.querySelector("[data-task-label]").textContent,
  ]),
);
const chimeKey = `${storageKey}:chime`;
const chimeWindowMs = 5_000;
let storage;
try {
  storage = demo ? window.sessionStorage : window.localStorage;
} catch {
  // A browser can block storage while still allowing a timer on this page.
}

let timer = readTimer() || createTimer();
let renderedSettings;
let tickJob;
let audioContext;
let lastChime;

function readTimer() {
  try {
    const raw = storage?.getItem(storageKey);
    return raw ? restoreTimer(JSON.parse(raw)) : null;
  } catch {
    return null;
  }
}

function saveTimer() {
  try {
    storage?.setItem(storageKey, JSON.stringify(timer));
  } catch {
    storage = null;
  }
}

function displayTime(ms) {
  const seconds = Math.ceil(ms / 1000);
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

function updateText(element, text) {
  if (element.textContent !== text) element.textContent = text;
}

function render(now) {
  const focusedControl = document.activeElement;
  const remaining = remainingTime(timer, now);
  const time = displayTime(remaining);
  const phase = timer.phase === "focus" ? "Focus" : "Break";
  const phaseStatus = {
    idle: "Ready to focus",
    running: `${phase} in progress`,
    paused: `${phase} paused`,
    complete: `${phase} complete`,
  }[timer.status];

  updateText(summaryTime, time);
  updateText(display, time);
  updateText(status, phaseStatus);
  const taskName = timer.task ? taskNames.get(timer.task.id) : "";
  updateText(taskLabel, taskName || "");
  taskLabel.hidden = !taskName;

  buttons.start.hidden = timer.status === "running" || timer.status === "paused";
  updateText(buttons.start, timer.status === "complete" && timer.phase === "focus" ? "Start break" : "Start focus");
  buttons.pause.hidden = timer.status !== "running";
  buttons.resume.hidden = timer.status !== "paused";
  buttons.reset.hidden = timer.status === "idle";
  if (focusedControl?.hidden && Object.values(buttons).includes(focusedControl)) {
    [buttons.start, buttons.pause, buttons.resume].find((button) => !button.hidden).focus();
  }

  const { focusMinutes, breakMinutes, chime } = timer.settings;
  const settingsValue = `${focusMinutes}/${breakMinutes}/${chime}`;
  if (settingsValue !== renderedSettings) {
    settingsForm.elements.focusMinutes.value = focusMinutes;
    settingsForm.elements.breakMinutes.value = breakMinutes;
    settingsForm.elements.chime.checked = chime;
    renderedSettings = settingsValue;
  }

  clearTimeout(tickJob);
  if (timer.status === "running") {
    tickJob = setTimeout(() => apply({ type: "tick" }), remaining % 1000 || 1000);
  }
}

async function readyAudio() {
  const AudioContext = window.AudioContext || window.webkitAudioContext;
  if (!AudioContext) return null;
  try {
    audioContext ??= new AudioContext();
    if (audioContext.state === "suspended") await audioContext.resume();
    return audioContext.state === "running" ? audioContext : null;
  } catch {
    return null;
  }
}

function focusedPage() {
  return document.visibilityState === "visible" && document.hasFocus();
}

async function chimeOnCompletion(now) {
  const { status, endsAt, phase, settings } = timer;
  if (status !== "complete" || !settings.chime || now - endsAt > chimeWindowMs || !focusedPage()) return;
  const completion = `${phase}:${endsAt}`;
  if (lastChime === completion) return;
  lastChime = completion;
  try {
    if (storage?.getItem(chimeKey) === completion) return;
    storage?.setItem(chimeKey, completion);
  } catch {
    // The focused page can still chime when the browser blocks storage.
  }

  const audio = await readyAudio();
  if (!audio || !focusedPage() || Date.now() - endsAt > chimeWindowMs) return;
  if (timer.status !== "complete" || timer.endsAt !== endsAt) return;
  const start = audio.currentTime;
  for (const [index, frequency] of [520, 690].entries()) {
    const tone = audio.createOscillator();
    const volume = audio.createGain();
    const time = start + index * .16;
    tone.type = "sine";
    tone.frequency.value = frequency;
    volume.gain.setValueAtTime(.0001, time);
    volume.gain.exponentialRampToValueAtTime(.12, time + .025);
    volume.gain.exponentialRampToValueAtTime(.0001, time + .28);
    tone.connect(volume).connect(audio.destination);
    tone.start(time);
    tone.stop(time + .3);
  }
}

function apply(action) {
  const now = Date.now();
  const current = readTimer() || timer;
  timer = updateTimer(current, action, now);
  if (timer !== current) saveTimer();
  render(now);
  void chimeOnCompletion(now);
  return timer !== current;
}

function showNotice(message = "") {
  updateText(notice, message || (storage ? "" : "This browser can only keep the timer on this page."));
}

for (const [type, button] of Object.entries(buttons)) {
  button.addEventListener("click", () => {
    if (timer.settings.chime && (type === "start" || type === "resume")) void readyAudio();
    apply({ type });
    showNotice();
  });
}

settingsForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const fields = settingsForm.elements;
  if (fields.chime.checked) void readyAudio();
  apply({
    type: "settings",
    settings: {
      focusMinutes: fields.focusMinutes.valueAsNumber,
      breakMinutes: fields.breakMinutes.valueAsNumber,
      chime: fields.chime.checked,
    },
  });
  showNotice(storage ? "Timer settings saved." : "Timer settings applied for this page.");
});

for (const button of document.querySelectorAll("[data-lock-in-start-task]")) {
  button.hidden = false;
  button.addEventListener("click", () => {
    if (timer.settings.chime) void readyAudio();
    const task = { id: button.dataset.lockInStartTask };
    const started = apply({ type: "start-task", task });
    widget.open = true;
    summary.scrollIntoView({ block: "nearest" });
    summary.focus({ preventScroll: true });
    showNotice(started && timer.task?.id === task.id && timer.status === "running" ? "" : "Reset the current timer to start another.");
  });
}

widget.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && widget.open) {
    event.preventDefault();
    widget.open = false;
    summary.focus();
  }
});

const sync = () => apply({ type: "tick" });
window.addEventListener("pageshow", sync);
window.addEventListener("focus", sync);
document.addEventListener("visibilitychange", sync);
window.addEventListener("storage", (event) => {
  if (event.key === storageKey || event.key === null) {
    if (event.newValue === null) timer = createTimer();
    sync();
  }
});
widget.hidden = false;
sync();

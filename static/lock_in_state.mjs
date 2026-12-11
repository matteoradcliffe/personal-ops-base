const MS_PER_MINUTE = 60_000;
const FOCUS_LIMIT = 120;
const BREAK_LIMIT = 60;
const DEFAULT_SETTINGS = { focusMinutes: 25, breakMinutes: 5, chime: false };

export function createTimer() {
  return {
    phase: "focus",
    status: "idle",
    endsAt: null,
    remainingMs: null,
    task: null,
    settings: { ...DEFAULT_SETTINGS },
  };
}

function isObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function readTask(value) {
  if (!isObject(value) || typeof value.id !== "string" || !value.id.trim()) return null;
  return { id: value.id };
}

function readSettings(value) {
  if (!isObject(value)) return null;
  const { focusMinutes, breakMinutes, chime } = value;
  if (!Number.isInteger(focusMinutes) || focusMinutes < 1 || focusMinutes > FOCUS_LIMIT) return null;
  if (!Number.isInteger(breakMinutes) || breakMinutes < 1 || breakMinutes > BREAK_LIMIT) return null;
  if (typeof chime !== "boolean") return null;
  return { focusMinutes, breakMinutes, chime };
}

function validClock({ phase, status, endsAt, remainingMs, task }) {
  switch (status) {
    case "idle":
      return phase === "focus" && task === null && endsAt === null && remainingMs === null;
    case "running":
    case "complete":
      return Number.isSafeInteger(endsAt) && endsAt >= 0 && remainingMs === null;
    case "paused": {
      const limit = (phase === "focus" ? FOCUS_LIMIT : BREAK_LIMIT) * MS_PER_MINUTE;
      return endsAt === null && Number.isSafeInteger(remainingMs) && remainingMs > 0 && remainingMs <= limit;
    }
    default:
      return false;
  }
}

export function restoreTimer(value) {
  if (!isObject(value) || (value.phase !== "focus" && value.phase !== "break")) return createTimer();
  const settings = readSettings(value.settings);
  const task = readTask(value.task);
  if (!settings || (value.task !== null && !task) || !validClock(value)) return createTimer();
  const { phase, status, endsAt, remainingMs } = value;
  return { phase, status, endsAt, remainingMs, task, settings };
}

function phaseDuration(settings, phase) {
  return (phase === "focus" ? settings.focusMinutes : settings.breakMinutes) * MS_PER_MINUTE;
}

export function remainingTime(state, now) {
  switch (state.status) {
    case "running":
      return Math.max(0, state.endsAt - now);
    case "paused":
      return state.remainingMs;
    case "complete":
      return 0;
    default:
      return phaseDuration(state.settings, state.phase);
  }
}

function startPhase(state, phase, now, task = state.task) {
  return {
    ...state,
    phase,
    status: "running",
    endsAt: now + phaseDuration(state.settings, phase),
    remainingMs: null,
    task,
  };
}

function applySettings(state, changes) {
  if (!isObject(changes)) return state;
  const settings = readSettings({ ...state.settings, ...changes });
  if (!settings) return state;
  if (
    settings.focusMinutes === state.settings.focusMinutes &&
    settings.breakMinutes === state.settings.breakMinutes &&
    settings.chime === state.settings.chime
  ) return state;
  return { ...state, settings };
}

export function updateTimer(state, action, now) {
  if (!Number.isSafeInteger(now) || now < 0) return state;
  const current = state.status === "running" && now >= state.endsAt
    ? { ...state, status: "complete" }
    : state;

  switch (action?.type) {
    case "start":
      if (current.status === "idle") return startPhase(current, "focus", now);
      if (current.status !== "complete") return current;
      return startPhase(current, current.phase === "focus" ? "break" : "focus", now);
    case "start-task": {
      if (current.status !== "idle" && current.status !== "complete") return current;
      const task = readTask(action.task);
      return task ? startPhase(current, "focus", now, task) : current;
    }
    case "pause":
      if (current.status !== "running") return current;
      return { ...current, status: "paused", endsAt: null, remainingMs: remainingTime(current, now) };
    case "resume":
      if (current.status !== "paused") return current;
      return { ...current, status: "running", endsAt: now + current.remainingMs, remainingMs: null };
    case "reset":
      if (current.status === "idle") return current;
      return { ...createTimer(), settings: current.settings };
    case "settings":
      return applySettings(current, action.settings);
    default:
      return current;
  }
}

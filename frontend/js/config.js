// Service endpoints & per-tab sessionStorage JWT state (allows Owner & Driver in separate tabs simultaneously)

export const OWNER_API_BASE = window.location.port === "8000" ? "" : "http://127.0.0.1:8000";
export const DRIVER_API_BASE = "http://127.0.0.1:8002";

const SESSION_KEY = "fleetguard_tab_session_v2";

export function getSession() {
  try {
    const raw = sessionStorage.getItem(SESSION_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function setSession(sessionObj) {
  sessionStorage.setItem(SESSION_KEY, JSON.stringify(sessionObj));
}

export function clearSession() {
  sessionStorage.removeItem(SESSION_KEY);
}

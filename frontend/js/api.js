// Authenticated REST + WebSocket helpers + XSS-safe escaping

import { clearSession, getSession } from "./config.js";

export function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export async function authFetch(url, options = {}) {
  const session = getSession();
  const headers = { ...(options.headers || {}) };
  if (session?.access_token) {
    headers["Authorization"] = `Bearer ${session.access_token}`;
  }
  if (options.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }

  const res = await fetch(url, { ...options, headers });
  if (res.status === 401 || res.status === 403) {
    clearSession();
    window.location.reload();
    throw new Error("Unauthorized session");
  }
  if (!res.ok) {
    const errText = await res.text();
    throw new Error(errText || `HTTP ${res.status}`);
  }
  return res.json();
}

export function connectServiceSocket(wsUrl, onMessage, onStatus) {
  let ws;
  let pingTimer;
  let closedByApp = false;

  function open() {
    if (closedByApp) return;
    ws = new WebSocket(wsUrl);
    ws.onopen = () => {
      onStatus(true);
      pingTimer = setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) ws.send("ping");
      }, 15000);
    };
    ws.onmessage = (evt) => {
      try {
        onMessage(JSON.parse(evt.data));
      } catch (e) {
        console.error("WS JSON error", e);
      }
    };
    ws.onclose = () => {
      clearInterval(pingTimer);
      onStatus(false);
      if (!closedByApp) setTimeout(open, 2500);
    };
    ws.onerror = () => ws.close();
  }

  open();
  return () => {
    closedByApp = true;
    clearInterval(pingTimer);
    if (ws) ws.close();
  };
}

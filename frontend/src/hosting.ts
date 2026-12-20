/// <reference types="vite/client" />
import { EventSourceParserStream } from "eventsource-parser/stream";

export const hosted = import.meta.env.MODE === "showcase" || !["127.0.0.1","localhost","[::1]"].includes(location.hostname);
export const downloadUrl = "https://github.com/Chandan-14r/windows-skydive/releases/download/v1.2.0/WindowsSkydive-Setup-1.2.0.exe";

let link: {origin: string; token: string; expiresAt: number} | undefined;
const changes = new EventTarget();
export const connected = () => {
  if (link && Date.now() >= link.expiresAt) {
    link = undefined;
    changes.dispatchEvent(new Event("change"));
  }
  return !!link;
};
export const connectionInfo = () =>
  connected() && link ? { origin: link.origin, expiresAt: link.expiresAt } : null;
export function subscribe(fn: () => void) {
  changes.addEventListener("change", fn);
  return () => changes.removeEventListener("change", fn);
}

export async function pingDesktop(port: number, signal?: AbortSignal): Promise<boolean> {
  if (!Number.isInteger(port) || port < 1024 || port > 65535) return false;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 4000);
  const onAbort = () => ctrl.abort();
  signal?.addEventListener("abort", onAbort, { once: true });
  try {
    const res = await fetch("http://127.0.0.1:" + port + "/api/skydive/pair-ping", {
      method: "GET",
      credentials: "omit",
      redirect: "error",
      signal: ctrl.signal,
    });
    if (!res.ok) return false;
    const data = await res.json();
    return Boolean(data?.ok && data?.app === "windows-skydive");
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", onAbort);
  }
}

export async function connect(code: string, signal: AbortSignal) {
  const parts = /^(\d{1,5})-(\d{8})$/.exec(code.trim());
  if (!hosted || !parts || +parts[1] < 1024 || +parts[1] > 65535) throw Error("Enter the full code shown in the Windows app.");
  const origin = "http://127.0.0.1:" + Number(parts[1]);
  const response = await fetch(origin + "/api/skydive/pair", {
    method: "POST", credentials: "omit", redirect: "error", signal,
    headers: {"Content-Type":"application/json"}, body: JSON.stringify({code:parts[2]}),
  });
  if (!response.ok) throw Error("That code is invalid or expired. Generate a new one in the app.");
  const {token} = await response.json();
  if (signal.aborted || !/^[\w-]{43}$/.test(token)) throw Error("Pairing did not complete.");
  link = {origin, token, expiresAt: Date.now() + 3600_000};
  changes.dispatchEvent(new Event("change"));
}

export function disconnect(revoke = true) {
  if (!link) return;
  if (revoke) void desktopFetch("/api/skydive/disconnect", {method:"POST",keepalive:true}).catch(() => {});
  link = undefined;
  changes.dispatchEvent(new Event("change"));
}
if (hosted) window.addEventListener("pagehide", () => disconnect());

export async function desktopFetch(path: string, init: RequestInit = {}) {
  if (!hosted) return fetch(path, init);
  const session = link;
  if (!session || Date.now() >= session.expiresAt) {
    if (session) disconnect(false);
    throw Error("Connect your Windows app first.");
  }
  const headers = new Headers(init.headers);
  headers.set("Authorization", "Bearer " + session.token);
  const isStream = path.includes("/events");
  const ctrl = !isStream && !init.signal ? new AbortController() : null;
  const timer = ctrl ? setTimeout(() => ctrl.abort(), 12000) : null;
  try {
    const response = await fetch(session.origin + path, {
      ...init,
      headers,
      credentials: "omit",
      redirect: "error",
      signal: init.signal ?? ctrl?.signal,
    });
    if (response.status === 401 && session === link) disconnect(false);
    return response;
  } finally {
    if (timer) clearTimeout(timer);
  }
}

// Native EventSource cannot carry an Authorization header.
class PairedEvents extends EventTarget {
  private controller = new AbortController();
  onerror?: () => void;
  close() { this.controller.abort(); }
  constructor(path: string) {
    super();
    void this.read(path).catch(() => { if (!this.controller.signal.aborted) this.onerror?.(); });
  }
  async read(path: string) {
    const res = await desktopFetch(path, {signal:this.controller.signal});
    if (!res.ok || !res.body) throw Error("Event stream unavailable");
    const reader = res.body.pipeThrough(new TextDecoderStream()).pipeThrough(new EventSourceParserStream()).getReader();
    while (!this.controller.signal.aborted) {
      const {done, value} = await reader.read();
      if (done) { this.onerror?.(); break; }
      this.dispatchEvent(new MessageEvent(value.event || "message", {data:value.data}));
    }
  }
}
export const sessionEvents = (id: string) => {
  const path = "/api/skydive/sessions/" + encodeURIComponent(id) + "/events";
  return hosted ? new PairedEvents(path) : new EventSource(path);
};

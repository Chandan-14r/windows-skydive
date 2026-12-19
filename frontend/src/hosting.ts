/// <reference types="vite/client" />
import { EventSourceParserStream } from "eventsource-parser/stream";

export const hosted = import.meta.env.MODE === "showcase" || !["127.0.0.1","localhost","[::1]"].includes(location.hostname);
export const downloadUrl = "https://github.com/Chandan-14r/windows-skydive/releases/download/v1.1.0/WindowsSkydive-Setup-1.1.0.exe";

let link: {origin: string; token: string} | undefined;
const changes = new EventTarget();
export const connected = () => !!link;
export function subscribe(fn: () => void) {
  changes.addEventListener("change", fn);
  return () => changes.removeEventListener("change", fn);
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
  link = {origin, token};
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
  if (!session) throw Error("Connect your Windows app first.");
  const headers = new Headers(init.headers);
  headers.set("Authorization", "Bearer " + session.token);
  const response = await fetch(session.origin + path, {...init, headers, credentials:"omit", redirect:"error"});
  if (response.status === 401 && session === link) disconnect(false);
  return response;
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

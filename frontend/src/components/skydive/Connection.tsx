import { useEffect, useRef, useState } from "react";
import { connect, connected, connectionInfo, disconnect, downloadUrl, hosted, pingDesktop } from "../../hosting";

export function Connection() {
  const [code, setCode] = useState("");
  const [note, setNote] = useState("");
  const [linked, setLinked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [copiedCode, setCopiedCode] = useState(false);
  const [codeSecondsLeft, setCodeSecondsLeft] = useState(0);
  const [sessionMinsLeft, setSessionMinsLeft] = useState(0);
  const [probeState, setProbeState] = useState<"idle" | "checking" | "reachable" | "blocked">("idle");

  const portMatch = /^(\d{4,5})-\d{8}$/.exec(code.trim())?.[1];
  const parsedPort = portMatch && Number(portMatch) >= 1024 && Number(portMatch) <= 65535 ? Number(portMatch) : 0;
  const localAddress = parsedPort ? "http://127.0.0.1:" + parsedPort + "/" : "";
  const controller = useRef<AbortController | null>(null);

  useEffect(() => {
    if (hosted) return () => controller.current?.abort();
    const refresh = async () => {
      try {
        const res = await fetch("/api/skydive/pair-state");
        if (res.ok) {
          const data = await res.json();
          setLinked(Boolean(data.connected));
          if (typeof data.code_expires_in_sec === "number") {
            setCodeSecondsLeft(data.code_expires_in_sec);
            if (data.code_expires_in_sec <= 0) setCode("");
          }
          if (typeof data.expires_in_sec === "number") {
            setSessionMinsLeft(Math.ceil(data.expires_in_sec / 60));
          }
          if (data.connected) setCode("");
        }
      } catch {
        setNote("Windows Skydive is offline.");
      }
    };
    void refresh();
    const timer = setInterval(refresh, 1500);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!hosted || !connected()) return;
    const update = () => {
      const info = connectionInfo();
      setSessionMinsLeft(info ? Math.max(0, Math.ceil((info.expiresAt - Date.now()) / 60000)) : 0);
    };
    update();
    const timer = setInterval(update, 15000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!hosted && code && codeSecondsLeft > 0) {
      const timer = setTimeout(() => setCodeSecondsLeft((s) => Math.max(0, s - 1)), 1000);
      return () => clearTimeout(timer);
    }
    if (!hosted && code && codeSecondsLeft === 0) {
      setCode("");
    }
  }, [code, codeSecondsLeft]);

  async function local(action: "pair-code" | "disconnect") {
    setBusy(true);
    setCopiedCode(false);
    try {
      const res = await fetch("/api/skydive/" + action, {
        method: "POST",
        headers: { "X-Skydive-Local": "1" },
      });
      if (!res.ok) throw Error();
      const result = await res.json();
      setCode(result.code || "");
      setCodeSecondsLeft(result.code ? 90 : 0);
      setLinked(false);
      setNote(action === "disconnect" ? "Disconnected and revoked browser access." : "");
    } catch {
      setNote("Could not reach the Windows app.");
    } finally {
      setBusy(false);
    }
  }

  async function testReachability() {
    if (!parsedPort) return;
    setProbeState("checking");
    const ok = await pingDesktop(parsedPort);
    setProbeState(ok ? "reachable" : "blocked");
  }

  if (connected()) {
    const info = connectionInfo();
    return (
      <div className="space-y-4">
        <div className="rounded-xl border border-emerald-500/35 bg-emerald-500/10 p-3.5 text-sm text-emerald-100">
          <strong className="flex items-center gap-2 text-emerald-300">
            <span className="sd-dot" /> Connected to Windows Skydive
          </strong>
          <p className="mt-1 text-xs text-slate-300">
            {info?.origin} · Session expires in ~{sessionMinsLeft || 60} min. Keep the Windows app running.
          </p>
        </div>
        <p className="text-xs text-slate-300">
          Disconnecting ends access immediately and clears this tab&apos;s desktop data. Stop any active task first.
        </p>
        <button className="sd-primary" onClick={() => disconnect()}>
          Disconnect PC
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <p className="text-sm text-slate-300">
        Pair only on your own PC. For up to one hour, this browser tab can see your app list, command history and
        pending actions, and run commands on Windows with safety confirmations enforced.
      </p>
      {hosted ? (
        <form
          className="space-y-4"
          onSubmit={async (e) => {
            e.preventDefault();
            if (busy) return;
            setBusy(true);
            setNote("");
            const c = (controller.current = new AbortController());
            const timer = setTimeout(() => c.abort(), 15000);
            try {
              await connect(code, c.signal);
            } catch (err) {
              if (err instanceof TypeError || c.signal.aborted) {
                setProbeState("blocked");
                setNote(
                  "Couldn’t reach Windows Skydive on loopback. Keep the app open on this PC and allow Local Network Access in your browser, or use the local dashboard address below."
                );
              } else {
                setNote((err as Error).message);
              }
            } finally {
              clearTimeout(timer);
              setBusy(false);
            }
          }}
        >
          <p className="text-sm">
            Open <strong>Web link</strong> in Windows Skydive v1.2.2 and choose <strong>Generate code</strong>. Enter it
            here within 90 seconds.
          </p>
          <input
            className="w-full rounded-xl bg-slate-950 border border-sky-700 p-3 font-mono tracking-wide"
            aria-label="Pairing code"
            autoComplete="off"
            required
            maxLength={14}
            placeholder="e.g. 54321-12345678"
            value={code}
            disabled={busy}
            onChange={(e) => {
              setCode(e.target.value);
              setCopied(false);
              setProbeState("idle");
              setNote("");
            }}
          />
          <div className="flex items-center justify-between gap-2 text-xs text-slate-300 flex-wrap">
            <span>Allow local network access if prompted. Keep the Windows app running.</span>
            {parsedPort > 0 && (
              <button
                type="button"
                className="text-sky-300 underline"
                disabled={probeState === "checking"}
                onClick={() => void testReachability()}
              >
                {probeState === "checking"
                  ? "Checking…"
                  : probeState === "reachable"
                    ? "App reachable ✓"
                    : probeState === "blocked"
                      ? "Blocked / offline"
                      : "Test connection"}
              </button>
            )}
          </div>
          <div className="flex gap-4 flex-wrap items-center">
            <button className="sd-primary" disabled={busy || !code}>
              {busy ? "Connecting…" : "Connect"}
            </button>
            <a href={downloadUrl} className="text-sky-300 underline">
              Download for Windows
            </a>
          </div>
          {localAddress && (
            <div className="space-y-2 rounded-xl border border-sky-900 bg-slate-950/50 p-4">
              <b>Browser blocking the connection?</b>
              <p className="text-xs text-slate-300">
                Copy this address and paste it into a new tab on this PC. This opens the Windows dashboard directly and
                bypasses browser local-network restrictions.
              </p>
              <div className="flex gap-3 flex-wrap items-center">
                <code className="select-all text-sm">{localAddress}</code>
                <button
                  type="button"
                  className="text-sky-300 underline"
                  onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(localAddress);
                      setCopied(true);
                    } catch {
                      setNote("Select and copy the local address above.");
                    }
                  }}
                >
                  {copied ? "Copied" : "Copy local address"}
                </button>
              </div>
            </div>
          )}
        </form>
      ) : (
        <div className="space-y-3">
          <p className="text-sm">
            Use this code only at{" "}
            <a
              href="https://windows-skydive.vercel.app/#app"
              target="_blank"
              rel="noopener noreferrer"
              className="text-sky-300 underline"
            >
              windows-skydive.vercel.app
            </a>{" "}
            under <strong>Connect PC</strong>. Never share it with anyone else.
          </p>
          {code && (
            <div className="sd-line flex-wrap gap-2">
              <strong className="font-mono text-lg select-all tracking-wider">{code}</strong>
              <span className="text-xs text-slate-300 tabular-nums">Expires in {codeSecondsLeft}s</span>
              <button
                type="button"
                className="text-sky-300 underline text-xs"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(code);
                    setCopiedCode(true);
                  } catch {
                    setNote("Select and copy the pairing code above.");
                  }
                }}
              >
                {copiedCode ? "Copied!" : "Copy"}
              </button>
            </div>
          )}
          {linked && (
            <p role="status" className="text-emerald-300 text-sm">
              Website connected ({sessionMinsLeft || 60} min remaining)
            </p>
          )}
          <div className="flex gap-3 flex-wrap items-center">
            <button
              className="sd-primary"
              disabled={busy}
              onClick={() => void local(linked || code ? "disconnect" : "pair-code")}
            >
              {linked ? "Disconnect website" : code ? "Cancel code" : "Generate code"}
            </button>
            <a
              href="https://windows-skydive.vercel.app/#app"
              target="_blank"
              rel="noopener noreferrer"
              className="text-sky-300 underline text-sm"
            >
              Open web dashboard
            </a>
          </div>
        </div>
      )}
      {note && <p role="alert" className="text-amber-300 text-xs">{note}</p>}
    </div>
  );
}

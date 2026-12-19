import {useEffect, useRef, useState} from "react";
import {connect, connected, disconnect, downloadUrl, hosted} from "../../hosting";

export function Connection() {
  const [code, setCode] = useState("");
  const [note, setNote] = useState("");
  const [linked, setLinked] = useState(false);
  const [busy, setBusy] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => {
    if (hosted) return () => controller.current?.abort();
    const refresh = async () => {
      try {
        const res = await fetch("/api/skydive/pair-state");
        if (res.ok) {
          const data = await res.json();
          setLinked(data.connected);
          if (data.connected) setCode("");
        }
      } catch { setNote("Windows Skydive is offline."); }
    };
    void refresh();
    const timer = setInterval(refresh, 1500);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    if (!hosted && code) {
      const timer = setTimeout(() => setCode(""), 90000);
      return () => clearTimeout(timer);
    }
  }, [code]);
  async function local(action: "pair-code" | "disconnect") {
    setBusy(true);
    try {
      const res = await fetch("/api/skydive/" + action, {method:"POST",headers:{"X-Skydive-Local":"1"}});
      if (!res.ok) throw Error();
      const result = await res.json();
      setCode(result.code || "");
      setLinked(false);
      setNote(action === "disconnect" ? "Disconnected." : "");
    } catch { setNote("Could not reach the Windows app."); }
    finally { setBusy(false); }
  }
  if (connected()) return <>
    <p>This tab is connected to your Windows app. Keep the app running. Disconnecting ends access and clears this tab’s desktop data. Stop any active task first.</p>
    <button className="sd-primary" onClick={() => disconnect()}>Disconnect PC</button>
  </>;
  return <>
    <p>Pair only on your own PC. For up to one hour, this browser tab can see your app list, command history and pending actions, and run commands on Windows.</p>
    {hosted ? <form className="space-y-4" onSubmit={async e => {
      e.preventDefault();
      if (busy) return;
      setBusy(true);
      setNote("");
      const c = controller.current = new AbortController();
      const timer = setTimeout(() => c.abort(), 20000);
      try { await connect(code,c.signal); }
      catch (err) { setNote(err instanceof TypeError || c.signal.aborted ?
        "Couldn’t reach Skydive. Keep the updated app open on this PC and allow local network access in your browser." :
        (err as Error).message); }
      finally {clearTimeout(timer); setBusy(false);}
    }}>
      <p>Open <strong>Web link</strong> in Windows Skydive v1.1.0 and choose <strong>Generate code</strong>. Enter it here within 90 seconds.</p>
      <input className="w-full rounded-xl bg-slate-950 border border-sky-700 p-3" aria-label="Pairing code" autoComplete="off" required maxLength={14} placeholder="Port-code" value={code} onChange={e=>setCode(e.target.value)} />
      <div className="flex gap-4 flex-wrap items-center">
        <button className="sd-primary" disabled={busy || !code}>{busy ? "Connecting…" : "Connect"}</button>
        <a href={downloadUrl} className="text-sky-300 underline">Download for Windows</a>
      </div>
    </form> : <>
      <p>Use this code only at <a href="https://windows-skydive.vercel.app/#app" target="_blank" rel="noopener noreferrer" className="text-sky-300 underline">windows-skydive.vercel.app</a> under Connect PC. Never share it.</p>
      {code && <div className="sd-line"><strong className="font-mono text-lg select-all">{code}</strong>Expires in 90 seconds</div>}
      {linked && <p role="status">Website connected</p>}
      <button className="sd-primary" disabled={busy} onClick={()=>void local(linked || code ? "disconnect" : "pair-code")}>{linked ? "Disconnect website" : code ? "Cancel code" : "Generate code"}</button>
    </>}
    {note && <p role="alert">{note}</p>}
  </>;
}

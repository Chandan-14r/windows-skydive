import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bell,
  Check,
  Copy,
  FolderOpen,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  Undo2,
  X,
} from "lucide-react";
import { api } from "../../lib/api";
import type { MemoryPersona, OrganizePlan } from "../../lib/types";

function StatusNote({ text, error }: { text: string; error?: boolean }) {
  if (!text) return null;
  return (
    <div className="mk-msg" data-err={Boolean(error)} role={error ? "alert" : "status"}>
      {text}
    </div>
  );
}

// ── 1. Persistent AI Memory & Personalization ────────────────────────────────

export function MemoryTab() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["skydive-memory"], queryFn: api.getMemory });
  const [cat, setCat] = useState("notes");
  const [keyInput, setKeyInput] = useState("");
  const [valInput, setValInput] = useState("");
  const [searchText, setSearchText] = useState("");
  const [showPrompt, setShowPrompt] = useState(false);
  const [note, setNote] = useState<{ text: string; err?: boolean }>({ text: "" });
  const [personaDraft, setPersonaDraft] = useState<Partial<MemoryPersona>>({});

  if (q.isPending) return <div className="mk-load"><Loader2 className="animate-spin" />Loading memory…</div>;
  if (q.isError || !q.data) return <StatusNote text="Could not load persistent memory." error />;

  const data = q.data;
  const persona = { ...data.persona, ...personaDraft };
  const filtered = searchText.trim()
    ? data.entries.filter((e) =>
        `${e.category} ${e.key} ${e.value} ${e.tags.join(" ")}`.toLowerCase().includes(searchText.trim().toLowerCase()),
      )
    : data.entries;

  const add = async () => {
    if (!keyInput.trim() || !valInput.trim()) return;
    try {
      await api.saveMemory({ category: cat, key: keyInput.trim(), value: valInput.trim() });
      setKeyInput("");
      setValInput("");
      setNote({ text: `Saved under ${cat}.` });
      await qc.invalidateQueries({ queryKey: ["skydive-memory"] });
    } catch (e) {
      setNote({ text: (e as Error).message, err: true });
    }
  };

  const remove = async (category: string, key: string) => {
    try {
      await api.deleteMemory(category, key);
      await qc.invalidateQueries({ queryKey: ["skydive-memory"] });
    } catch (e) {
      setNote({ text: (e as Error).message, err: true });
    }
  };

  const savePersona = async () => {
    try {
      await api.updatePersona(personaDraft);
      setPersonaDraft({});
      setNote({ text: "Personalization updated — injected into live voice and prompts." });
      await qc.invalidateQueries({ queryKey: ["skydive-memory"] });
    } catch (e) {
      setNote({ text: (e as Error).message, err: true });
    }
  };

  return (
    <div className="mk-panel">
      <div className="mk-card">
        <div className="mk-line">
          <strong style={{ marginRight: "auto" }}>Personalization</strong>
          <small>{data.storage_chars.toLocaleString()} / {data.storage_max_chars.toLocaleString()} chars</small>
        </div>
        <div className="mk-grid-2">
          <label className="mk-field">Assistant name
            <input className="mk-input" value={persona.assistant_name} onChange={(e) => setPersonaDraft({ ...personaDraft, assistant_name: e.target.value })} />
          </label>
          <label className="mk-field">Call me
            <input className="mk-input" placeholder="e.g. Alex" value={persona.user_call_name} onChange={(e) => setPersonaDraft({ ...personaDraft, user_call_name: e.target.value })} />
          </label>
          <label className="mk-field">Tone
            <select className="mk-select" value={persona.tone} onChange={(e) => setPersonaDraft({ ...personaDraft, tone: e.target.value as MemoryPersona["tone"] })}>
              <option value="warm_concise">Warm & concise</option>
              <option value="jarvis_formal">JARVIS formal</option>
              <option value="friendly_casual">Friendly casual</option>
              <option value="direct_technical">Direct technical</option>
            </select>
          </label>
          <label className="mk-field">Verbosity
            <select className="mk-select" value={persona.verbosity} onChange={(e) => setPersonaDraft({ ...personaDraft, verbosity: e.target.value as MemoryPersona["verbosity"] })}>
              <option value="brief">Brief</option>
              <option value="balanced">Balanced</option>
              <option value="detailed">Detailed</option>
            </select>
          </label>
        </div>
        <label className="mk-field">Custom instructions
          <input className="mk-input" placeholder="Always confirm before moving project folders..." value={persona.custom_instructions} onChange={(e) => setPersonaDraft({ ...personaDraft, custom_instructions: e.target.value })} />
        </label>
        <div className="mk-actions">
          <button className="mk-btn mk-btn-primary" onClick={savePersona}>Save Persona</button>
          <button className="mk-btn" onClick={() => setShowPrompt((s) => !s)}>
            {showPrompt ? "Hide Prompt Context" : "Preview Prompt Context"}
          </button>
        </div>
        {showPrompt && <pre className="mk-report">{data.prompt_preview}</pre>}
      </div>

      <div className="mk-card">
        <strong>Add Memory</strong>
        <div className="mk-grid-2">
          <select className="mk-select" aria-label="Memory category" value={cat} onChange={(e) => setCat(e.target.value)}>
            {data.categories.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <input className="mk-input" placeholder="Key (e.g. primary_editor)" value={keyInput} onChange={(e) => setKeyInput(e.target.value)} />
        </div>
        <div className="mk-line">
          <input className="mk-input" placeholder="Fact to remember..." value={valInput} onChange={(e) => setValInput(e.target.value)} onKeyDown={(e) => e.key === "Enter" && void add()} />
          <button className="mk-btn mk-btn-primary" onClick={add}><Plus />Save</button>
        </div>
        <StatusNote text={note.text} error={note.err} />
      </div>

      <div className="mk-line">
        <Search />
        <input className="mk-input" placeholder="Search saved memories..." value={searchText} onChange={(e) => setSearchText(e.target.value)} />
      </div>

      <div className="mk-list">
        {!filtered.length && <small>No memories saved yet. Try saying “Remember my favorite editor is VS Code”.</small>}
        {filtered.map((entry) => (
          <div className="mk-line mk-row" key={`${entry.category}:${entry.key}`}>
            <div className="mk-name">
              <b>{entry.key.replace(/_/g, " ")} <span className="mk-badge">{entry.category}</span></b>
              <small title={entry.value}>{entry.value}</small>
            </div>
            <button className="mk-icon" aria-label={`Forget ${entry.key}`} onClick={() => void remove(entry.category, entry.key)}>
              <Trash2 />
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}

// ── 2. Autonomous Background Research Agents ─────────────────────────────────

export function ResearchTab() {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["skydive-research"],
    queryFn: api.listResearch,
    refetchInterval: (query) =>
      query.state.data?.tasks?.some((t) => t.status === "queued" || t.status === "running") ? 2500 : false,
  });
  const [question, setQuestion] = useState("");
  const [agent, setAgent] = useState("researcher");
  const [selectedId, setSelectedId] = useState("");
  const [steerNote, setSteerNote] = useState("");
  const [note, setNote] = useState<{ text: string; err?: boolean }>({ text: "" });

  if (q.isPending) return <div className="mk-load"><Loader2 className="animate-spin" />Loading research agents…</div>;
  if (q.isError || !q.data) return <StatusNote text="Could not load research agents." error />;

  const { tasks, agents } = q.data;
  const selected = tasks.find((t) => t.id === selectedId) || tasks[0];

  const start = async () => {
    if (question.trim().length < 3) return;
    try {
      const res = await api.startResearch({ question: question.trim(), agent });
      setQuestion("");
      setSelectedId(res.task.id);
      setNote({ text: `Started ${res.task.id}. Checking real web sources with quote verification.` });
      await qc.invalidateQueries({ queryKey: ["skydive-research"] });
    } catch (e) {
      setNote({ text: (e as Error).message, err: true });
    }
  };

  return (
    <div className="mk-panel">
      <div className="mk-card">
        <strong>Launch Background Research Agent</strong>
        <div className="mk-grid-2">
          <select className="mk-select" value={agent} onChange={(e) => setAgent(e.target.value)}>
            {agents.map((a) => <option key={a.name} value={a.name}>{a.title} ({a.max_sources} sources)</option>)}
          </select>
          <button className="mk-btn mk-btn-primary" onClick={start}><Sparkles />Start Research</button>
        </div>
        <input className="mk-input" placeholder="Question to investigate (e.g. compare WebGPU vs WebGL2 performance)" value={question} onChange={(e) => setQuestion(e.target.value)} onKeyDown={(e) => e.key === "Enter" && void start()} />
        <StatusNote text={note.text} error={note.err} />
      </div>

      <div className="mk-chip-row">
        {tasks.map((t) => (
          <button key={t.id} className="mk-chip" data-active={selected?.id === t.id} onClick={() => setSelectedId(t.id)}>
            {(t.status === "running" || t.status === "queued") && <Loader2 className="animate-spin" />}
            {t.id} · {t.stage}
          </button>
        ))}
        {!tasks.length && <small>No research tasks yet.</small>}
      </div>

      {selected && (
        <div className="mk-card">
          <div className="mk-line">
            <div className="mk-name">
              <b>{selected.question}</b>
              <small>{selected.coverage_note || `Stage: ${selected.stage} · ${selected.sources.length} source(s) · ${selected.verified_count} verified quote(s)`}</small>
            </div>
            <span className="mk-badge" data-tone={selected.status === "done" ? "ok" : selected.status === "failed" ? "danger" : "warn"}>
              {selected.status}
            </span>
          </div>
          {(selected.status === "running" || selected.status === "queued") && (
            <div className="mk-line">
              <input className="mk-input" placeholder="Steer this agent mid-flight..." value={steerNote} onChange={(e) => setSteerNote(e.target.value)} />
              <button className="mk-btn" onClick={async () => {
                if (!steerNote.trim()) return;
                await api.steerResearch(selected.id, steerNote.trim());
                setSteerNote("");
                await qc.invalidateQueries({ queryKey: ["skydive-research"] });
              }}>Steer</button>
              <button className="mk-btn" onClick={async () => {
                await api.finishResearchEarly(selected.id);
                await qc.invalidateQueries({ queryKey: ["skydive-research"] });
              }}>Wrap Up</button>
              <button className="mk-btn mk-btn-danger" onClick={async () => {
                await api.cancelResearch(selected.id);
                await qc.invalidateQueries({ queryKey: ["skydive-research"] });
              }}>Cancel</button>
            </div>
          )}
          {selected.report && <pre className="mk-report">{selected.report}</pre>}
          {!selected.report && selected.events.length > 0 && (
            <div className="mk-report">
              {selected.events.slice(-6).map((ev, i) => (
                <div key={i}>[{ev.stage}] {ev.message}</div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ── 3. Custom Voice Wake Words ───────────────────────────────────────────────

export function WakeTab() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["skydive-wake"], queryFn: api.getWakeStatus });
  const [newPhrase, setNewPhrase] = useState("");
  const [testText, setTestText] = useState("Hey Skydive show system status");
  const [testRes, setTestRes] = useState("");
  const [note, setNote] = useState<{ text: string; err?: boolean }>({ text: "" });

  if (q.isPending) return <div className="mk-load"><Loader2 className="animate-spin" />Loading wake words…</div>;
  if (q.isError || !q.data) return <StatusNote text="Could not load wake-word settings." error />;

  const { config, openwakeword_installed, openwakeword_ready, active_engine, events } = q.data;

  const patch = async (updates: Parameters<typeof api.updateWakeConfig>[0]) => {
    try {
      await api.updateWakeConfig(updates);
      await qc.invalidateQueries({ queryKey: ["skydive-wake"] });
      setNote({ text: "Wake-word settings saved." });
    } catch (e) {
      setNote({ text: (e as Error).message, err: true });
    }
  };

  const addPhrase = async () => {
    const clean = newPhrase.trim().toLowerCase();
    if (clean.length < 2) return;
    setNewPhrase("");
    await patch({ phrases: [...config.phrases, clean] });
  };

  const removePhrase = async (p: string) => {
    if (config.phrases.length <= 1) return;
    await patch({ phrases: config.phrases.filter((x) => x !== p) });
  };

  const runTest = async () => {
    const res = await api.testWakePhrase(testText);
    setTestRes(
      res.detected
        ? `MATCH "${res.phrase}" (${Math.round(res.score * 100)}%) → command: "${res.command || "(wake only)"}"`
        : `No match (best score ${Math.round(res.score * 100)}%)`,
    );
  };

  return (
    <div className="mk-panel">
      <div className="mk-card">
        <div className="mk-line">
          <div className="mk-name">
            <b>Custom Wake Word Listener</b>
            <small>Engine: {active_engine} · openwakeword ONNX: {openwakeword_ready ? "ready" : openwakeword_installed ? "models missing" : "optional (not installed)"}</small>
          </div>
          <button className={`mk-btn ${config.enabled ? "mk-btn-primary" : ""}`} onClick={() => void patch({ enabled: !config.enabled })}>
            {config.enabled ? "Enabled" : "Disabled"}
          </button>
        </div>
        <div className="mk-chip-row">
          {config.phrases.map((p) => (
            <span className="mk-chip" key={p}>
              “{p}”
              {config.phrases.length > 1 && (
                <button aria-label={`Remove ${p}`} onClick={() => void removePhrase(p)}><X /></button>
              )}
            </span>
          ))}
        </div>
        <div className="mk-line">
          <input className="mk-input" placeholder="Add wake phrase (e.g. hey friday)" value={newPhrase} onChange={(e) => setNewPhrase(e.target.value)} onKeyDown={(e) => e.key === "Enter" && void addPhrase()} />
          <button className="mk-btn" onClick={addPhrase}><Plus />Add</button>
        </div>
        <div className="mk-grid-2">
          <label className="mk-field">Sensitivity threshold ({config.threshold})
            <input type="range" min="0.4" max="0.95" step="0.05" value={config.threshold} onChange={(e) => void patch({ threshold: Number(e.target.value) })} style={{ width: "100%" }} />
          </label>
          <label className="mk-field">Cooldown seconds ({config.cooldown_seconds}s)
            <input type="range" min="1" max="15" step="0.5" value={config.cooldown_seconds} onChange={(e) => void patch({ cooldown_seconds: Number(e.target.value) })} style={{ width: "100%" }} />
          </label>
        </div>
        <StatusNote text={note.text} error={note.err} />
      </div>

      <div className="mk-card">
        <strong>Test Phrase Matcher</strong>
        <div className="mk-line">
          <input className="mk-input" value={testText} onChange={(e) => setTestText(e.target.value)} />
          <button className="mk-btn mk-btn-primary" onClick={runTest}>Test</button>
        </div>
        {testRes && <StatusNote text={testRes} />}
      </div>

      <div className="mk-card">
        <strong>Recent Detections ({events.length})</strong>
        {!events.length && <small>No wake triggers recorded yet.</small>}
        {events.slice(0, 6).map((ev, i) => (
          <div className="mk-line" key={i}>
            <span className="mk-badge">{ev.phrase}</span>
            <small>{Math.round(ev.score * 100)}% · {ev.command || "wake"} · {ev.source}</small>
          </div>
        ))}
      </div>
    </div>
  );
}

// ── 4. Proactive System Alerts & Topic Monitors ──────────────────────────────

export function AlertsTab() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["skydive-proactive"], queryFn: api.getProactive, refetchInterval: 10000 });
  const [topic, setTopic] = useState("");
  const [checkin, setCheckin] = useState("");
  const [note, setNote] = useState<{ text: string; err?: boolean }>({ text: "" });

  if (q.isPending) return <div className="mk-load"><Loader2 className="animate-spin" />Reading system alerts…</div>;
  if (q.isError || !q.data) return <StatusNote text="Could not load proactive alerts." error />;

  const { config, metrics, alerts, monitors } = q.data;

  const patchCfg = async (updates: Parameters<typeof api.updateProactiveConfig>[0]) => {
    await api.updateProactiveConfig(updates);
    await qc.invalidateQueries({ queryKey: ["skydive-proactive"] });
  };

  const addMon = async () => {
    if (topic.trim().length < 2) return;
    try {
      const res = await api.addMonitor(topic.trim());
      setTopic("");
      setNote({ text: res.message });
      await qc.invalidateQueries({ queryKey: ["skydive-proactive"] });
    } catch (e) {
      setNote({ text: (e as Error).message, err: true });
    }
  };

  return (
    <div className="mk-panel">
      <div className="mk-card">
        <div className="mk-line">
          <strong style={{ marginRight: "auto" }}>Hardware Alert Thresholds</strong>
          <button className="mk-btn" onClick={async () => {
            const res = await api.checkProactiveNow();
            setNote({ text: `Checked system & topics — ${res.alerts_fired} new alert(s).` });
            await qc.invalidateQueries({ queryKey: ["skydive-proactive"] });
          }}><RefreshCw />Check Now</button>
          <button className={`mk-btn ${config.hardware_alerts ? "mk-btn-primary" : ""}`} onClick={() => void patchCfg({ hardware_alerts: !config.hardware_alerts })}>
            {config.hardware_alerts ? "Watching" : "Paused"}
          </button>
        </div>
        <div className="mk-grid-4">
          <label className="mk-field">CPU ≥ %
            <input className="mk-input" type="number" min={30} max={99} value={config.cpu_threshold} onChange={(e) => void patchCfg({ cpu_threshold: Number(e.target.value) })} />
          </label>
          <label className="mk-field">RAM ≥ %
            <input className="mk-input" type="number" min={30} max={99} value={config.ram_threshold} onChange={(e) => void patchCfg({ ram_threshold: Number(e.target.value) })} />
          </label>
          <label className="mk-field">Disk ≥ %
            <input className="mk-input" type="number" min={30} max={99} value={config.disk_threshold} onChange={(e) => void patchCfg({ disk_threshold: Number(e.target.value) })} />
          </label>
          <label className="mk-field">Battery ≤ %
            <input className="mk-input" type="number" min={5} max={60} value={config.battery_low_threshold} onChange={(e) => void patchCfg({ battery_low_threshold: Number(e.target.value) })} />
          </label>
        </div>
        <small>
          Live: RAM {metrics.ram_percent ?? "—"}% · Disk {metrics.disk_percent ?? "—"}% · Battery {metrics.battery_percent !== null ? `${metrics.battery_percent}%` : "AC/Desktop"}
        </small>
      </div>

      <div className="mk-card">
        <div className="mk-line">
          <strong style={{ marginRight: "auto" }}>Alerts ({alerts.length})</strong>
          <button className="mk-btn" onClick={async () => {
            const res = await api.previewCheckin();
            setCheckin(res.prompt);
          }}><Bell />Check-In Prompt</button>
          {alerts.length > 0 && (
            <button className="mk-btn" onClick={async () => {
              await api.clearAlerts();
              await qc.invalidateQueries({ queryKey: ["skydive-proactive"] });
            }}>Clear</button>
          )}
        </div>
        {checkin && <pre className="mk-report">{checkin}</pre>}
        <div className="mk-list" style={{ maxHeight: 160 }}>
          {!alerts.length && <small>All clear — zero system or topic alerts.</small>}
          {alerts.map((a) => (
            <div className="mk-line mk-row" key={a.id}>
              <div className="mk-name">
                <b>{a.title} <span className="mk-badge" data-tone={a.severity === "critical" ? "danger" : a.severity === "warning" ? "warn" : "ok"}>{a.severity}</span></b>
                <small>{a.message}</small>
              </div>
              {!a.acknowledged && (
                <button className="mk-icon" aria-label="Acknowledge alert" onClick={async () => {
                  await api.ackAlert(a.id);
                  await qc.invalidateQueries({ queryKey: ["skydive-proactive"] });
                }}><Check /></button>
              )}
            </div>
          ))}
        </div>
      </div>

      <div className="mk-card">
        <strong>Daily Topic Monitors</strong>
        <div className="mk-line">
          <input className="mk-input" placeholder="Topic to monitor daily (crypto/finance blocked)" value={topic} onChange={(e) => setTopic(e.target.value)} onKeyDown={(e) => e.key === "Enter" && void addMon()} />
          <button className="mk-btn mk-btn-primary" onClick={addMon}><Plus />Track</button>
        </div>
        <StatusNote text={note.text} error={note.err} />
        <div className="mk-chip-row">
          {monitors.map((m) => (
            <span className="mk-chip" key={m.slug} title={m.last_headline || "Pending check"}>
              {m.topic}
              <button aria-label={`Stop monitoring ${m.topic}`} onClick={async () => {
                await api.removeMonitor(m.slug);
                await qc.invalidateQueries({ queryKey: ["skydive-proactive"] });
              }}><X /></button>
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}

// ── 5. Automated Daily Routines ──────────────────────────────────────────────

export function RoutinesTab() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["skydive-routines"], queryFn: api.getRoutines });
  const [name, setName] = useState("");
  const [kind, setKind] = useState<"say" | "briefing" | "research" | "command">("briefing");
  const [text, setText] = useState("");
  const [time, setTime] = useState("09:00");
  const [quietDraft, setQuietDraft] = useState("");
  const [note, setNote] = useState<{ text: string; err?: boolean }>({ text: "" });

  if (q.isPending) return <div className="mk-load"><Loader2 className="animate-spin" />Loading routines…</div>;
  if (q.isError || !q.data) return <StatusNote text="Could not load routines." error />;

  const create = async () => {
    if (!name.trim()) return;
    try {
      await api.createRoutine({
        name: name.trim(),
        kind,
        text: text.trim() || (kind === "briefing" ? "Daily briefing" : ""),
        trigger: { type: "time", rule: { type: "weekly", time, days: [1, 2, 3, 4, 5, 6, 7] } },
        enabled: true,
      });
      setName("");
      setText("");
      setNote({ text: "Routine created and scheduled." });
      await qc.invalidateQueries({ queryKey: ["skydive-routines"] });
    } catch (e) {
      setNote({ text: (e as Error).message, err: true });
    }
  };

  return (
    <div className="mk-panel">
      <div className="mk-card">
        <div className="mk-line">
          <strong style={{ marginRight: "auto" }}>Quiet Hours</strong>
          <input className="mk-input" style={{ maxWidth: 140 }} placeholder="23:00-07:00" value={quietDraft || q.data.quiet_hours} onChange={(e) => setQuietDraft(e.target.value)} />
          <button className="mk-btn" onClick={async () => {
            try {
              await api.saveRoutineSettings(quietDraft || q.data.quiet_hours);
              setNote({ text: "Quiet hours updated." });
              await qc.invalidateQueries({ queryKey: ["skydive-routines"] });
            } catch (e) {
              setNote({ text: (e as Error).message, err: true });
            }
          }}>Save</button>
        </div>
        <div className="mk-grid-2">
          <input className="mk-input" placeholder="Routine name" value={name} onChange={(e) => setName(e.target.value)} />
          <div className="mk-line">
            <select className="mk-select" value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
              <option value="briefing">Briefing</option>
              <option value="say">Reminder</option>
              <option value="research">Research</option>
              <option value="command">Command</option>
            </select>
            <input className="mk-input" type="time" value={time} onChange={(e) => setTime(e.target.value)} style={{ maxWidth: 112 }} />
          </div>
        </div>
        <div className="mk-line">
          <input className="mk-input" placeholder="Message, command, or research topic..." value={text} onChange={(e) => setText(e.target.value)} />
          <button className="mk-btn mk-btn-primary" onClick={create}><Plus />Add</button>
        </div>
        <StatusNote text={note.text} error={note.err} />
      </div>

      <div className="mk-list">
        {q.data.routines.map((r) => (
          <div className="mk-line mk-row" key={r.id}>
            <div className="mk-name">
              <b>{r.name} <span className="mk-badge">{r.kind}</span></b>
              <small>{r.schedule_label}{r.next_label ? ` · Next: ${r.next_label}` : ""}</small>
            </div>
            <button className="mk-icon" aria-label={`Run ${r.name}`} title="Run now" onClick={async () => {
              const res = await api.runRoutineNow(r.id);
              setNote({ text: res.result });
              await qc.invalidateQueries({ queryKey: ["skydive-routines"] });
              await qc.invalidateQueries({ queryKey: ["skydive-proactive"] });
            }}><Play /></button>
            <button className={`mk-btn ${r.enabled ? "mk-btn-primary" : ""}`} onClick={async () => {
              await api.updateRoutine(r.id, { enabled: !r.enabled });
              await qc.invalidateQueries({ queryKey: ["skydive-routines"] });
            }}>{r.enabled ? "On" : "Off"}</button>
            {!r.system && (
              <button className="mk-icon" aria-label={`Delete ${r.name}`} onClick={async () => {
                await api.deleteRoutine(r.id);
                await qc.invalidateQueries({ queryKey: ["skydive-routines"] });
              }}><Trash2 /></button>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

// ── 6. AI-Powered Safe File Management ───────────────────────────────────────

export function FilesTab() {
  const [folder, setFolder] = useState("Downloads");
  const [queryText, setQueryText] = useState("");
  const [plan, setPlan] = useState<OrganizePlan | null>(null);
  const [note, setNote] = useState<{ text: string; err?: boolean }>({ text: "" });
  const [dupMsg, setDupMsg] = useState("");
  const q = useQuery({
    queryKey: ["skydive-files", folder],
    queryFn: () => api.listFiles(folder),
    retry: false,
  });

  const makePlan = async () => {
    try {
      const p = await api.planOrganizeFiles(folder);
      setPlan(p);
      setNote({ text: p.total ? `Preview ready: ${p.total} file(s) would be sorted cleanly.` : `${folder} is already organized.` });
    } catch (e) {
      setNote({ text: (e as Error).message, err: true });
    }
  };

  const applyPlan = async () => {
    if (!plan) return;
    try {
      const res = await api.applyOrganizeFiles(folder, plan.moves);
      setPlan(null);
      setNote({ text: `Organized ${res.moved} file(s). Click Undo to revert anytime.` });
      await q.refetch();
    } catch (e) {
      setNote({ text: (e as Error).message, err: true });
    }
  };

  const scanDups = async () => {
    try {
      const res = await api.findDuplicateFiles(folder);
      setDupMsg(
        res.groups.length
          ? `${res.groups.length} duplicate group(s) found (${res.reclaimable_label} reclaimable across ${res.scanned} files).`
          : `No duplicate files found across ${res.scanned} files.`,
      );
    } catch (e) {
      setNote({ text: (e as Error).message, err: true });
    }
  };

  const undo = async () => {
    const res = await api.undoFileAction();
    setNote({ text: res.summary, err: !res.ok });
    await q.refetch();
  };

  const visibleItems = (q.data?.items || []).filter((it) =>
    !queryText.trim() || it.name.toLowerCase().includes(queryText.trim().toLowerCase()),
  );

  return (
    <div className="mk-panel">
      <div className="mk-chip-row">
        {["Downloads", "Desktop", "Documents", "Pictures", "Videos"].map((f) => (
          <button key={f} className="mk-chip" data-active={folder === f} onClick={() => { setFolder(f); setPlan(null); }}>
            <FolderOpen />{f}
          </button>
        ))}
      </div>
      <div className="mk-actions" style={{ flexWrap: "wrap" }}>
        <button className="mk-btn mk-btn-primary" onClick={makePlan}><Sparkles />Preview Smart Organize</button>
        {plan && plan.total > 0 && <button className="mk-btn mk-btn-primary" onClick={applyPlan}><Check />Apply ({plan.total})</button>}
        <button className="mk-btn" onClick={scanDups}><Copy />Find Duplicates</button>
        <button className="mk-btn" onClick={undo}><Undo2 />Undo Last</button>
      </div>
      <StatusNote text={note.text} error={note.err} />
      {dupMsg && <StatusNote text={dupMsg} />}
      {plan && plan.total > 0 && (
        <div className="mk-card">
          <strong>Proposed Sort Plan</strong>
          <div className="mk-chip-row">
            {Object.entries(plan.by_category).map(([c, n]) => (
              <span className="mk-badge" key={c}>{c}: {n}</span>
            ))}
          </div>
          <div className="mk-list" style={{ maxHeight: 130 }}>
            {plan.moves.slice(0, 20).map((m) => (
              <div className="mk-line" key={m.src}><small>{m.name} → <b>{m.category}/</b></small></div>
            ))}
          </div>
        </div>
      )}
      <input className="mk-input" placeholder={`Filter ${folder}...`} value={queryText} onChange={(e) => setQueryText(e.target.value)} />
      <div className="mk-list">
        {q.isPending && <div className="mk-load"><Loader2 className="animate-spin" />Reading folder…</div>}
        {q.isError && <StatusNote text="Folder unavailable." error />}
        {visibleItems.slice(0, 40).map((it) => (
          <div className="mk-line mk-row" key={it.path}>
            <div className="mk-name">
              <b>{it.name}</b>
              <small>{it.category} · {it.size_label}</small>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

// ── 7. Plugin Ecosystem ──────────────────────────────────────────────────────

export function PluginsTab() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["skydive-plugins"], queryFn: api.listPlugins });
  const [installName, setInstallName] = useState("hello_custom");
  const [installCode, setInstallCode] = useState("");
  const [showInstall, setShowInstall] = useState(false);
  const [runArgs, setRunArgs] = useState<Record<string, string>>({});
  const [note, setNote] = useState<{ text: string; err?: boolean }>({ text: "" });

  if (q.isPending) return <div className="mk-load"><Loader2 className="animate-spin" />Loading plugins…</div>;
  if (q.isError || !q.data) return <StatusNote text="Could not load plugins." error />;

  const openCreator = async () => {
    if (!installCode) {
      const tpl = await api.getPluginTemplate();
      setInstallCode(tpl.template);
    }
    setShowInstall((s) => !s);
  };

  return (
    <div className="mk-panel">
      <div className="mk-actions" style={{ flexWrap: "wrap" }}>
        <button className="mk-btn" onClick={async () => {
          await api.reloadPlugins();
          await qc.invalidateQueries({ queryKey: ["skydive-plugins"] });
          setNote({ text: "Reloaded plugin registry." });
        }}><RefreshCw />Reload</button>
        <button className="mk-btn mk-btn-primary" onClick={openCreator}><Plus />New Plugin</button>
      </div>
      <StatusNote text={note.text} error={note.err} />

      {showInstall && (
        <div className="mk-card">
          <small>Installed user plugins start disabled until you review and enable them.</small>
          <input className="mk-input" value={installName} onChange={(e) => setInstallName(e.target.value)} placeholder="filename (no .py)" />
          <textarea className="mk-textarea" value={installCode} onChange={(e) => setInstallCode(e.target.value)} />
          <button className="mk-btn mk-btn-primary" onClick={async () => {
            try {
              const res = await api.installPlugin(installName, installCode);
              setNote({ text: res.ok ? `Installed ${res.name} (disabled by default).` : res.error, err: !res.ok });
              await qc.invalidateQueries({ queryKey: ["skydive-plugins"] });
              if (res.ok) setShowInstall(false);
            } catch (e) {
              setNote({ text: (e as Error).message, err: true });
            }
          }}>Save Plugin</button>
        </div>
      )}

      <div className="mk-list">
        {q.data.plugins.map((p) => (
          <div className="mk-card" style={{ marginBottom: 8 }} key={p.file}>
            <div className="mk-line">
              <div className="mk-name">
                <b>{p.name} <span className="mk-badge">{p.source}</span></b>
                <small>{p.valid ? p.description : p.error}</small>
              </div>
              {p.valid && (
                <button className={`mk-btn ${p.enabled ? "mk-btn-primary" : ""}`} onClick={async () => {
                  await api.togglePlugin(p.name, !p.enabled);
                  await qc.invalidateQueries({ queryKey: ["skydive-plugins"] });
                }}>{p.enabled ? "On" : "Off"}</button>
              )}
            </div>
            {p.valid && p.enabled && (
              <div className="mk-line">
                <input
                  className="mk-input"
                  placeholder={
                    p.name === "unit_converter"
                      ? '{"value":10,"from_unit":"km","to_unit":"mi"}'
                      : p.name === "system_notes"
                        ? '{"action":"list"}'
                        : "{}"
                  }
                  value={runArgs[p.name] ?? ""}
                  onChange={(e) => setRunArgs({ ...runArgs, [p.name]: e.target.value })}
                />
                <button className="mk-btn" onClick={async () => {
                  try {
                    const parsed = runArgs[p.name]?.trim() ? JSON.parse(runArgs[p.name]) : {};
                    const res = await api.runPlugin(p.name, parsed);
                    setNote({ text: `${p.name}: ${res.summary}`, err: !res.ok });
                  } catch (e) {
                    setNote({ text: (e as Error).message, err: true });
                  }
                }}><Play />Run</button>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

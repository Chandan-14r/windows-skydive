import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AppWindow,
  ArrowRightLeft,
  Bell,
  Brain,
  CalendarClock,
  FolderOpen,
  LayoutGrid,
  Loader2,
  Maximize2,
  Mic,
  Minimize2,
  PanelLeft,
  PanelRight,
  Plug,
  RefreshCw,
  Sparkles,
  Square,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { api } from "../../lib/api";
import { JarvisReactor, type ReactorState } from "./JarvisReactor";
import { AlertsTab, FilesTab, MemoryTab, PluginsTab, ResearchTab, RoutinesTab, WakeTab } from "./MarkSuiteTabs";
import "./mark.css";

interface Props {
  canRun: boolean;
  run: (command: string) => void;
  reactorState?: ReactorState;
}

type DeckTab =
  | "overview"
  | "windows"
  | "audio"
  | "memory"
  | "research"
  | "wake"
  | "alerts"
  | "routines"
  | "files"
  | "plugins";

function Meter({ label, value }: { label: string; value: number }) {
  return (
    <div className="mk-meter" data-high={value >= 85}>
      <svg viewBox="0 0 84 84" aria-hidden="true">
        <circle cx="42" cy="42" r="37" />
        <circle cx="42" cy="42" r="37" pathLength={100} strokeDasharray={value + " 100"} />
      </svg>
      <strong>{Math.round(value)}<small>%</small></strong>
      <span>{label}</span>
    </div>
  );
}

const windowTools = [
  ["Snap left", PanelLeft, "Snap", " left"],
  ["Snap right", PanelRight, "Snap", " right"],
  ["Minimize", Minimize2, "Minimize", ""],
  ["Maximize", Maximize2, "Maximize", ""],
  ["Restore", Square, "Restore", ""],
  ["Next monitor", ArrowRightLeft, "Move", " to the next monitor"],
] as const;

const TABS: [DeckTab, string, typeof Activity][] = [
  ["overview", "Overview", LayoutGrid],
  ["windows", "Windows", AppWindow],
  ["audio", "Audio", Volume2],
  ["memory", "Memory", Brain],
  ["research", "Research", Sparkles],
  ["wake", "Wake Word", Mic],
  ["alerts", "Alerts", Bell],
  ["routines", "Routines", CalendarClock],
  ["files", "Files", FolderOpen],
  ["plugins", "Plugins", Plug],
];

export function MarkPanel({ canRun, run, reactorState = "idle" }: Props) {
  const [tab, setTab] = useState<DeckTab>("overview");
  const [hudOpen, setHudOpen] = useState(false);
  const [levels, setLevels] = useState<Record<string, number>>({});

  const markQ = useQuery({
    queryKey: ["mark-lviii"],
    queryFn: api.getMarkDashboard,
    refetchInterval: (q) => (q.state.data?.ok ? 6000 : false),
    gcTime: 0,
    retry: false,
  });
  const proactiveQ = useQuery({
    queryKey: ["skydive-proactive"],
    queryFn: api.getProactive,
    refetchInterval: 12000,
    retry: false,
  });
  const routinesQ = useQuery({ queryKey: ["skydive-routines"], queryFn: api.getRoutines, retry: false });
  const memoryQ = useQuery({ queryKey: ["skydive-memory"], queryFn: api.getMemory, retry: false });
  const wakeQ = useQuery({ queryKey: ["skydive-wake"], queryFn: api.getWakeStatus, retry: false });

  const markData = markQ.data;
  const unacked = proactiveQ.data?.unacknowledged ?? 0;
  const effectiveState: ReactorState =
    reactorState !== "idle" ? reactorState : unacked > 0 ? "alert" : wakeQ.data?.config.enabled ? "listening" : "idle";

  const metrics = markData?.ok
    ? markData.meta.stats
    : {
        cpu_percent: proactiveQ.data?.metrics.cpu_percent ?? null,
        ram_percent: proactiveQ.data?.metrics.ram_percent ?? null,
        disk_percent: proactiveQ.data?.metrics.disk_percent ?? null,
        gpu_percent: null,
        process_count: null,
        uptime: "",
        ram_used_gb: proactiveQ.data?.metrics.ram_used_gb ?? null,
        ram_total_gb: proactiveQ.data?.metrics.ram_total_gb ?? null,
      };

  const refresh = (
    <button
      className="mk-icon"
      title="Refresh"
      aria-label="Refresh"
      disabled={markQ.isFetching || proactiveQ.isFetching}
      onClick={() => {
        void markQ.refetch();
        void proactiveQ.refetch();
      }}
    >
      <RefreshCw className={markQ.isFetching || proactiveQ.isFetching ? "animate-spin" : ""} />
    </button>
  );

  const renderWindowsOrAudio = (audioTab: boolean) => {
    if (markQ.isPending) {
      return <div className="mk-load" role="status"><Loader2 className="animate-spin" />Reading Windows…</div>;
    }
    if (markQ.isError || !markData?.ok) {
      return (
        <div className="mk-card">
          <div className="mk-line"><span role="alert">{markData?.summary || "Optional Mark LVIII window/audio worker not configured."}</span>{refresh}</div>
          <small>For personal, noncommercial use, run once from your Skydive folder with Python 3.12:</small>
          <code>py -3.12 backend\install_mark_lviii.py</code>
          <small>Installed builds use <code>py -3.12 _internal\install_mark_lviii.py</code>. All 8 suite tabs (Memory, Research, Wake, Alerts, Routines, Files, Plugins, JARVIS HUD) work without this add-on.</small>
          <Attribution />
        </div>
      );
    }
    const { windows, monitors, audio } = markData.meta;
    return (
      <div className="mk-panel">
        <div className="mk-list">
          {audioTab ? (
            <>
              {!audio?.length && <div>{audio ? "Play sound in an app to see its controls." : "Windows audio is unavailable."}</div>}
              {audio?.map(({ name, level, muted }) => {
                const next = levels[name] ?? level;
                const validName = /^[\w][\w.+ -]{0,79}$/.test(name) && !/\b(and|then)\b/i.test(name);
                const toggle = muted ? "Unmute" : "Mute";
                return (
                  <div className="mk-line mk-row" key={name}>
                    <button
                      className="mk-icon"
                      aria-label={toggle + " " + name}
                      title={toggle}
                      disabled={!canRun || !validName}
                      onClick={() => run(toggle + " " + name)}
                    >
                      {muted ? <VolumeX /> : <Volume2 />}
                    </button>
                    <div className="mk-name"><b>{name}</b><small>{muted ? "Muted" : level + "% now"}</small></div>
                    <input
                      type="range"
                      min="0"
                      max="100"
                      aria-label={name + " volume"}
                      value={next}
                      disabled={!canRun || !validName}
                      onChange={(e) => setLevels({ ...levels, [name]: Number(e.target.value) })}
                    />
                    <button
                      className="mk-set"
                      disabled={!canRun || !validName || (level === next && !muted)}
                      onClick={() => run("Set volume for " + name + " to " + next + "%")}
                    >
                      Set {next}%
                    </button>
                  </div>
                );
              })}
            </>
          ) : (
            <>
              {!windows.length && <div>No other app windows found.</div>}
              {windows.map((win) => (
                <div className="mk-line mk-row" key={win.id}>
                  <button
                    className="mk-name"
                    disabled={!canRun}
                    title={"Focus " + win.title}
                    onClick={() => run("Focus window " + win.id)}
                  >
                    <b>{win.name}{win.minimized && " · Minimized"}</b>
                    <small>{win.title}</small>
                  </button>
                  <div className="mk-tools">
                    {windowTools.map(([label, Icon, verb, after]) =>
                      monitors < 2 && label === "Next monitor" ? null : (
                        <button
                          className="mk-icon"
                          key={label}
                          aria-label={label + " " + win.name}
                          title={label}
                          disabled={!canRun || (win.minimized && ["Next monitor", "Minimize"].includes(label))}
                          onClick={() => run(verb + " window " + win.id + after)}
                        >
                          <Icon />
                        </button>
                      ),
                    )}
                  </div>
                </div>
              ))}
            </>
          )}
        </div>
        <small>
          {audioTab
            ? "Set changes the app’s volume and unmutes it. Try “Mute Spotify”."
            : "Select a window to focus it, or try “Snap Notepad left”."}
        </small>
      </div>
    );
  };

  return (
    <div className="mk-panel">
      {/* JARVIS Animated Reactor Hero */}
      <div className="mk-hero">
        <JarvisReactor state={effectiveState} size={136} label={effectiveState} />
        <div className="mk-hero-meta">
          <div className="mk-hero-title">
            <strong>Mark LVIII Command Deck</strong>
            <span className="mk-badge" data-tone={unacked > 0 ? "warn" : "ok"}>
              {unacked > 0 ? `${unacked} alert${unacked === 1 ? "" : "s"}` : "All systems nominal"}
            </span>
            <button className="mk-btn" style={{ marginLeft: "auto" }} onClick={() => setHudOpen(true)}>
              <Maximize2 />HUD Mode
            </button>
            {refresh}
          </div>
          <small>
            {metrics.process_count ? `${metrics.process_count} processes · Up ${metrics.uptime} · ` : ""}
            {memoryQ.data?.total ?? 0} memories · {routinesQ.data?.routines.filter((r) => r.enabled).length ?? 0} active routines · Wake {wakeQ.data?.config.enabled ? "ON" : "off"}
          </small>
          <div className="mk-chip-row">
            <button className="mk-btn" disabled={!canRun} onClick={() => run("Give me my morning briefing")}>Morning Briefing</button>
            <button className="mk-btn" disabled={!canRun} onClick={() => run("Organize my Downloads folder")}>Sort Downloads</button>
            <button className="mk-btn" onClick={() => setTab("research")}>New Research</button>
          </div>
        </div>
      </div>

      {/* Unified Suite Tabs */}
      <div className="mk-tabs" role="tablist" aria-label="Mark LVIII modules">
        {TABS.map(([id, label, Icon]) => (
          <button
            key={id}
            role="tab"
            aria-selected={tab === id}
            onClick={() => setTab(id)}
          >
            <Icon />{label}
            {id === "alerts" && unacked > 0 && <span className="mk-badge" data-tone="warn">{unacked}</span>}
          </button>
        ))}
      </div>

      {/* Active Tab Content */}
      {tab === "overview" && (
        <div className="mk-panel">
          <div className="mk-meters">
            {metrics.cpu_percent !== null && <Meter label="CPU" value={metrics.cpu_percent} />}
            {metrics.ram_percent !== null && <Meter label="RAM" value={metrics.ram_percent} />}
            {metrics.gpu_percent !== null && <Meter label="GPU" value={metrics.gpu_percent} />}
            {metrics.disk_percent !== null && <Meter label="Disk used" value={metrics.disk_percent} />}
          </div>
          {metrics.ram_used_gb !== null && metrics.ram_total_gb !== null && (
            <small className="mk-caption">
              {metrics.ram_used_gb} of {metrics.ram_total_gb} GB RAM used
              {markData?.ok ? ` · ${markData.meta.monitors} ${markData.meta.monitors === 1 ? "display" : "displays"}` : " · Native Win32 telemetry"}
            </small>
          )}
          <div className="mk-grid-2">
            <button className="mk-card" style={{ textAlign: "left" }} onClick={() => setTab("memory")}>
              <b><Brain /> Persistent Memory</b>
              <small>{memoryQ.data?.total ?? 0} saved facts · persona active in live voice</small>
            </button>
            <button className="mk-card" style={{ textAlign: "left" }} onClick={() => setTab("research")}>
              <b><Sparkles /> Research Agents</b>
              <small>Multi-stage web research with quote verification</small>
            </button>
            <button className="mk-card" style={{ textAlign: "left" }} onClick={() => setTab("routines")}>
              <b><CalendarClock /> Daily Routines</b>
              <small>{routinesQ.data?.routines.length ?? 0} routines · quiet hours {routinesQ.data?.quiet_hours || "off"}</small>
            </button>
            <button className="mk-card" style={{ textAlign: "left" }} onClick={() => setTab("files")}>
              <b><FolderOpen /> Smart File Manager</b>
              <small>Preview-first sorting, duplicates, Recycle Bin & undo</small>
            </button>
          </div>
          <Attribution />
        </div>
      )}
      {tab === "windows" && renderWindowsOrAudio(false)}
      {tab === "audio" && renderWindowsOrAudio(true)}
      {tab === "memory" && <MemoryTab />}
      {tab === "research" && <ResearchTab />}
      {tab === "wake" && <WakeTab />}
      {tab === "alerts" && <AlertsTab />}
      {tab === "routines" && <RoutinesTab />}
      {tab === "files" && <FilesTab />}
      {tab === "plugins" && <PluginsTab />}

      {/* Full-Viewport JARVIS HUD Focus Mode */}
      {hudOpen && (
        <div className="mk-hud-overlay" role="dialog" aria-modal="true" aria-label="JARVIS HUD Mode">
          <div className="mk-line">
            <strong style={{ letterSpacing: "0.14em", fontSize: 13, color: "#7de8ff" }}>WINDOWS SKYDIVE · MARK LVIII HUD</strong>
            <button className="mk-btn" style={{ marginLeft: "auto" }} onClick={() => setHudOpen(false)}>
              <X />Exit HUD
            </button>
          </div>
          <div className="mk-hud-center">
            <JarvisReactor state={effectiveState} size={300} label={effectiveState.toUpperCase()} />
            <div className="mk-hud-stats">
              <div className="mk-hud-stat">
                <strong>{metrics.cpu_percent !== null ? `${Math.round(metrics.cpu_percent)}%` : "—"}</strong>
                <small>CPU</small>
              </div>
              <div className="mk-hud-stat">
                <strong>{metrics.ram_percent !== null ? `${Math.round(metrics.ram_percent)}%` : "—"}</strong>
                <small>RAM</small>
              </div>
              <div className="mk-hud-stat">
                <strong>{metrics.disk_percent !== null ? `${Math.round(metrics.disk_percent)}%` : "—"}</strong>
                <small>Disk</small>
              </div>
              <div className="mk-hud-stat">
                <strong>{unacked}</strong>
                <small>Alerts</small>
              </div>
              <div className="mk-hud-stat">
                <strong>{memoryQ.data?.total ?? 0}</strong>
                <small>Memories</small>
              </div>
            </div>
          </div>
          <div className="mk-actions" style={{ justifyContent: "center", flexWrap: "wrap" }}>
            <button className="mk-btn mk-btn-primary" disabled={!canRun} onClick={() => { setHudOpen(false); run("Give me my morning briefing"); }}>Run Daily Briefing</button>
            <button className="mk-btn" disabled={!canRun} onClick={() => { setHudOpen(false); run("Show system status"); }}>System Status</button>
            <button className="mk-btn" onClick={() => { setHudOpen(false); setTab("research"); }}>Open Research Agents</button>
          </div>
        </div>
      )}
    </div>
  );
}

function Attribution() {
  return (
    <small className="mk-source">
      Inspired by{" "}
      <a href="https://github.com/FatihMakes/Mark-LVIII" rel="noreferrer" target="_blank">Mark LVIII by FatihMakes</a>
      {" · Optional window/audio add-on under "}
      <a href="https://creativecommons.org/licenses/by-nc/4.0/" rel="noreferrer" target="_blank">CC BY-NC 4.0</a>
    </small>
  );
}

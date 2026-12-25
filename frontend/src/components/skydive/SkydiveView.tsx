import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  Activity,
  ArrowRight,
  Box,
  Calculator,
  ChevronDown,
  CircleHelp,
  FolderOpen,
  Gauge,
  Github,
  House,
  Info,
  Keyboard,
  Mail,
  MapPin,
  Maximize,
  Maximize2,
  MessageCircle,
  NotebookPen,
  Rocket,
  SendHorizontal,
  Settings,
  Star,
  X,
  Youtube,
  Zap,
  AlertTriangle,
  Camera,
  Check,
  ChevronRight,
  Copy,
  Eye,
  EyeOff,
  FileCheck2,
  Fingerprint,
  History,
  KeyRound,
  Loader2,
  Mic,
  MicOff,
  Monitor,
  MousePointer2,
  Play,
  Radio,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Square,
  Terminal,
  Volume2,
  VolumeX,
  XCircle,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { type LiveVoicePreset, useCommandDictation, useSkydiveLiveVoice } from "../../hooks/useSkydiveLiveVoice";
import { api } from "../../lib/api";
import { connected, hosted, sessionEvents } from "../../hosting";
import { Connection } from "./Connection";
import { useScreenShare } from "../../hooks/useScreenShare";
import { builtins } from "../../lib/packs";
import { webAction } from "../../lib/webCommands";
import { lazy, Suspense } from "react";
import type {
  SkydiveReceiptVerification,
  SkydiveSessionItem,
  SkydiveStepItem,
  UserProfile,
} from "../../lib/types";
import { ApiKeySetupModal } from "./ApiKeySetupModal";
import { AppPacksDrawer } from "./AppPacksDrawer";
import { CameraRpsArena } from "./CameraRpsArena";
import { HotkeyRecorder } from "./HotkeyRecorder";
import { MarkPanel } from "./MarkPanel";
import { SocialStudioModal } from "./SocialStudioModal";
import { CommandOverlay } from "./CommandOverlay";

interface SkydiveViewProps {
  user?: UserProfile | null;
  onRequestLogin?: () => void;
}

const STAGE_SHORTCUTS: Array<{ label: string; goal: string }> = [
  { label: "Alarm 7 AM", goal: "Schedule an alarm for 7 am" },
  { label: "Calculator", goal: "Open Windows Calculator and compute 256 * 16 cleanly, then stop." },
  { label: "Screenshot", goal: "Take screenshot" },
  { label: "Battery", goal: "Check battery status" },
];

const PHASE_BADGE: Record<string, string> = {
  act: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  guide: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  confirm: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  observe: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
  abort: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  complete: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
};

const WebGame = lazy(() => import("./WebGame").then(m => ({default:m.WebGame})));
const repo = "https://github.com/Chandan-14r/windows-skydive";
function Wave({ reverse = false }: { reverse?: boolean }) {
  const bars = [
    4, 8, 11, 7, 14, 20, 12, 24, 38, 54, 29, 17, 10, 20, 15, 29, 44, 60, 40, 24, 16, 32, 58, 76, 52, 33, 20,
    12, 25, 38, 28, 13, 9, 5,
  ];
  return (
    <span aria-hidden="true" className={reverse ? "sd-wave reverse" : "sd-wave"}>
      {bars.map((height, i) => (
        <i key={i} style={{ height, animationDelay: i * -0.17 + "s" }} />
      ))}
    </span>
  );
}

function renderInlineFormatted(text: string) {
  // Safe React-only inline formatter for **bold** and `code` (zero dangerouslySetInnerHTML)
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return <strong key={idx} className="sd-md-strong">{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return <code key={idx} className="sd-md-code">{part.slice(1, -1)}</code>;
    }
    return <span key={idx}>{part}</span>;
  });
}

function SkydiveFormattedText({ text }: { text: string }) {
  const lines = (text || "").split(/\r?\n/);
  return (
    <div className="sd-md-body">
      {lines.map((line, i) => {
        const trimmed = line.trim();
        if (!trimmed) return <div key={i} className="sd-md-gap" />;
        const bullet = /^(?:[-•*])\s+(.+)$/.exec(trimmed);
        if (bullet) {
          return (
            <div key={i} className="sd-md-li">
              <span className="sd-md-bullet" aria-hidden="true" />
              <span>{renderInlineFormatted(bullet[1])}</span>
            </div>
          );
        }
        return <p key={i} className="sd-md-p">{renderInlineFormatted(line)}</p>;
      })}
    </div>
  );
}

function friendlyModelLabel(raw?: string | null): string {
  const m = String(raw || "").toLowerCase();
  if (!m) return "";
  if (m === "mark-lviii") return "Mark LVIII";
  if (m === "mark-lviii-suite") return "Mark LVIII Suite";
  if (m.includes("universal-site")) return "Universal Site";
  if (m.includes("browser")) return "Browser";
  if (m.includes("youtube")) return "YouTube";
  if (m.includes("screen-first")) return "Screen UI";
  if (m.includes("win32-rules") || m.includes("os-skill")) return "Fast Action";
  if (m.includes("app-pack")) return "App Pack";
  if (m.includes("smart-intent") || m.includes("local")) return "Local Smart";
  if (m.includes("ollama")) return "Ollama";
  if (m.includes("groq")) return "Groq AI";
  if (m.includes("openai")) return "OpenAI";
  if (m.includes("gemini")) return "Gemini";
  return raw!.split("/").pop()?.slice(0, 18) || "";
}

export function SkydiveView(_props: SkydiveViewProps) {
  const prefersReducedMotion = useReducedMotion();
  const queryClient = useQueryClient();
  const webMode = hosted && !connected();
  const screen = useScreenShare();
  const [webHistory, setWebHistory] = useState<{text:string; reply:string}[]>(() => {
    if (!webMode) return [];
    try { return JSON.parse(sessionStorage.getItem("webCommands") || "[]"); } catch { return []; }
  });
  useEffect(() => {
    if (webMode) try { sessionStorage.setItem("webCommands",JSON.stringify(webHistory)); } catch { /* tab only */ }
  }, [webHistory,webMode]);

  const [goal, setGoal] = useState("");
  const [mode, setMode] = useState<"act" | "guide">("act");
  const [speedTier, setSpeedTier] = useState<"fast" | "precision" | "frontier">("fast");
  const [voicePreset, setVoicePreset] = useState<LiveVoicePreset>("Puck");
  const [maxSteps, setMaxSteps] = useState(8);
  const [verifyVault, setVerifyVault] = useState(false);
  const [strictSafety, setStrictSafety] = useState(true);
  const [confirmWhatsApp, setConfirmWhatsApp] = useState(() => {
    try { return localStorage.getItem("skydive.confirmWhatsApp") === "on"; }
    catch { return false; }
  });
  const toggleConfirmWhatsApp = (next: boolean) => {
    setConfirmWhatsApp(next);
    try { localStorage.setItem("skydive.confirmWhatsApp", next ? "on" : "off"); } catch { /* session only */ }
  };
  const [showOverlay, setShowOverlay] = useState(true);
  const [autoMinimizeBrowser, setAutoMinimizeBrowser] = useState(false);
  const [liveFeedOn, setLiveFeedOn] = useState(false);
  const [snapshotNonce, setSnapshotNonce] = useState(() => Date.now());

  const [railTab, setRailTab] = useState<"steps" | "receipt" | "settings">("steps");
  const [activeSession, setActiveSession] = useState<SkydiveSessionItem | null>(null);
  const [liveSteps, setLiveSteps] = useState<SkydiveStepItem[]>([]);
  const [focusedStep, setFocusedStep] = useState<SkydiveStepItem | null>(null);
  const [expandedStepHash, setExpandedStepHash] = useState<number | null>(null);
  const [phaseBanner, setPhaseBanner] = useState<string>("");
  const [pendingConfirm, setPendingConfirm] = useState<{
    sessionId: string;
    step: SkydiveStepItem;
    explanation: string;
  } | null>(null);
  const [receiptVerification, setReceiptVerification] = useState<SkydiveReceiptVerification | null>(null);
  const [copiedReceipt, setCopiedReceipt] = useState(false);
  const [voiceQuickPrompt, setVoiceQuickPrompt] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [cameraRpsOpen, setCameraRpsOpen] = useState(false);
  const [setupOpen, setSetupOpen] = useState(false);
  const [socialOpen, setSocialOpen] = useState(false);
  const [socialTopic, setSocialTopic] = useState("");
  const [selectedApp, setSelectedApp] = useState<string>("");
  const [globalHotkey, setGlobalHotkey] = useState("alt+space");
  useEffect(() => {
    if (hosted) return;
    void api.getOverlayHotkey().then((res) => {
      if (res?.configured) setGlobalHotkey(res.configured);
      else if (res?.hotkey) setGlobalHotkey(res.hotkey);
    }).catch(() => {});
  }, []);
  const [overlayOpen, setOverlayOpen] = useState(false);

  const eventSourceRef = useRef<ReturnType<typeof sessionEvents> | null>(null);

  const statusQuery = useQuery({
    queryKey: ["skydive-status"],
    queryFn: api.getSkydiveStatus,
    refetchInterval: 2500,
  });
  const pendingActionQuery = useQuery({
    queryKey: ["skydive-pending-action"],
    queryFn: api.getPendingAction,
    refetchInterval: 700,
  });

  const setupQuery = useQuery({
    queryKey: ["skydive-setup"],
    queryFn: api.getSkydiveSetup,
    enabled: !hosted,
    staleTime: 20_000,
  });

  const packsQuery = useQuery({
    queryKey: ["skydive-app-packs"],
    queryFn: api.listSkydiveAppPacks,
    staleTime: 30_000,
  });

  const catalogQuery = useQuery({
    queryKey: ["skydive-catalog"],
    queryFn: api.getSkydiveCatalog,
    staleTime: 60_000,
  });

  const sessionsQuery = useQuery({
    queryKey: ["skydive-sessions"],
    queryFn: () => api.listSkydiveSessions(15),
  });

  const attachEventStream = (sessionId: string) => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
    const es = sessionEvents(sessionId);
    eventSourceRef.current = es;

    es.addEventListener("session_started", (e) => {
      try {
        const d = JSON.parse((e as MessageEvent).data);
        setPhaseBanner(`${d.screen_width}×${d.screen_height} · ${d.mode.toUpperCase()} PILOT`);
      } catch {
        // ignore
      }
    });

    es.addEventListener("observing", (e) => {
      try {
        const d = JSON.parse((e as MessageEvent).data);
        setPhaseBanner(`Turn ${d.turn} · Observing desktop state...`);
      } catch {
        // ignore
      }
    });

    es.addEventListener("step", (e) => {
      try {
        const d = JSON.parse((e as MessageEvent).data) as { step: SkydiveStepItem };
        setLiveSteps((prev) => {
          const idx = prev.findIndex((s) => s.step_index === d.step.step_index);
          if (idx >= 0) {
            const copy = [...prev];
            copy[idx] = d.step;
            return copy;
          }
          return [...prev, d.step];
        });
        setFocusedStep(d.step);
        setPendingConfirm(null);
        setPhaseBanner(`#${d.step.step_index} ${d.step.action_name.toUpperCase()} · ${d.step.intent}`);
      } catch {
        // ignore
      }
    });

    es.addEventListener("confirmation_required", (e) => {
      try {
        const d = JSON.parse((e as MessageEvent).data) as {
          session_id: string;
          step: SkydiveStepItem;
          explanation: string;
        };
        setPendingConfirm({
          sessionId: d.session_id,
          step: d.step,
          explanation: d.explanation,
        });
        setFocusedStep(d.step);
        setLiveSteps((prev) => [...prev, d.step]);
        setActiveSession((prev) => (prev ? { ...prev, status: "awaiting_confirmation" } : prev));
        setPhaseBanner("Safety gate active — awaiting approval");
      } catch {
        // ignore
      }
    });

    const handleTerminal = (evtName: string) => (e: Event) => {
      if (!(e instanceof MessageEvent) || typeof e.data !== "string" || !e.data.trim()) return;
      try {
        const d = JSON.parse(e.data) as { session?: SkydiveSessionItem; error?: string };
        if (d.session) {
          setActiveSession(d.session);
          if (d.session.steps) setLiveSteps(d.session.steps);
        } else {
          setActiveSession((prev) =>
            prev ? { ...prev, status: evtName === "error" ? "error" : "aborted" } : prev,
          );
        }
        if (evtName === "error" && d.error) setActionError(d.error);
        setPendingConfirm(null);
        setPhaseBanner(
          d.session?.final_summary ||
            (evtName === "completed"
              ? "Completed & sealed with SHA-256 Merkle Receipt."
              : evtName === "aborted"
                ? "Session safely aborted."
                : d.error || "Session ended."),
        );
        void queryClient.invalidateQueries({ queryKey: ["skydive-sessions"] });
        void queryClient.invalidateQueries({ queryKey: ["skydive-status"] });
      } catch {
        // ignore
      } finally {
        es.close();
        if (eventSourceRef.current === es) eventSourceRef.current = null;
      }
    };

    es.addEventListener("completed", handleTerminal("completed"));
    es.addEventListener("aborted", handleTerminal("aborted"));
    es.addEventListener("error", handleTerminal("error"));
    es.onerror = () => {
      es.close();
      if (eventSourceRef.current === es) eventSourceRef.current = null;
    };
  };

  useEffect(() => {
    return () => {
      eventSourceRef.current?.close();
    };
  }, []);

  const actRunningFromState =
    ((activeSession?.status === "running" || activeSession?.status === "awaiting_confirmation") &&
      activeSession.mode === "act") ||
    Boolean(statusQuery.data?.act_running);

  const liveVoice = useSkydiveLiveVoice({
    speedTier,
    voicePreset,
    isActRunning: actRunningFromState,
    onSessionLaunched: ({ session_id, goal: g, mode: m }) => {
      setGoal(g);
      setMode(m);
      setActionError(null);
      setReceiptVerification(null);
      setLiveSteps([]);
      setFocusedStep(null);
      setRailTab("steps");
      void api.getSkydiveSession(session_id).then((res) => setActiveSession(res.session));
      void queryClient.invalidateQueries({ queryKey: ["skydive-status"] });
      attachEventStream(session_id);
    },
    onAborted: (reason) => {
      setPhaseBanner(reason);
      void queryClient.invalidateQueries({ queryKey: ["skydive-status"] });
    },
    onOpenCameraRps: () => setCameraRpsOpen(true),
  });

  const startMutation = useMutation({
    mutationFn: (override?: { goal?: string; mode?: "act" | "guide" }) =>
      api.startSkydiveSession({
        goal: (override?.goal ?? goal).trim(),
        mode: override?.mode ?? mode,
        max_steps: maxSteps,
        speed_tier: speedTier,
        verify_against_vault: verifyVault,
        require_safety_confirmations: strictSafety,
        confirm_whatsapp: hosted ? true : confirmWhatsApp,
        notify_whatsapp: false,
        show_overlay: showOverlay,
        auto_minimize_browser: autoMinimizeBrowser,
      }),
    onMutate: () => {
      setActionError(null);
      setReceiptVerification(null);
      setPendingConfirm(null);
      setPhaseBanner("");
      setLiveSteps([]);
      setFocusedStep(null);
      setRailTab("steps");
    },
    onSuccess: (res) => {
      setActiveSession(res.session);
      attachEventStream(res.session.id);
      void queryClient.invalidateQueries({ queryKey: ["skydive-status"] });
    },
    onError: (err) => {
      setActionError(err instanceof Error ? err.message : "Failed to run Skydive mission.");
    },
  });

  const confirmDraftMutation = useMutation({
    mutationFn: (approve: boolean) => api.confirmWhatsAppDraft(approve, activeWhatsAppDraft!.id),
    onSuccess: (res, approve) => {
      setActiveSession(res.session);
      if (res.session.steps) {
        setLiveSteps(res.session.steps);
        setFocusedStep(res.session.steps[res.session.steps.length - 1] ?? null);
      }
      setPhaseBanner(res.session.final_summary || (approve ? "Checking the pending action…" : "Cancelling…"));
      if (res.session.status === "running") attachEventStream(res.session.id);
      void queryClient.invalidateQueries({ queryKey: ["skydive-status"] });
      void queryClient.invalidateQueries({ queryKey: ["skydive-sessions"] });
    },
    onError: (err) => {
      setActionError(err instanceof Error ? err.message : "Draft confirmation failed.");
    },
  });

  const confirmMutation = useMutation({
    mutationFn: ({ sessionId, approve }: { sessionId: string; approve: boolean }) =>
      api.confirmSkydiveStep(sessionId, approve),
    onSuccess: (_res, vars) => {
      setPendingConfirm(null);
      setPhaseBanner(vars.approve ? "Approved — resuming execution." : "Rejected — stopped cleanly.");
    },
  });

  const abortMutation = useMutation({
    mutationFn: api.abortSkydive,
    onSuccess: () => {
      setPendingConfirm(null);
      setFocusedStep(null);
      setActiveSession((prev) =>
        prev && (prev.status === "running" || prev.status === "awaiting_confirmation")
          ? { ...prev, status: "aborted" }
          : prev,
      );
      setPhaseBanner("Hardware Emergency Stop activated.");
      void queryClient.invalidateQueries({ queryKey: ["skydive-status"] });
      void queryClient.invalidateQueries({ queryKey: ["skydive-sessions"] });
    },
  });

  const verifyReceiptMutation = useMutation({
    mutationFn: (sessionId: string) => api.verifySkydiveReceipt(sessionId),
    onSuccess: (res) => setReceiptVerification(res),
  });

  const statusData = statusQuery.data;
  const setupData = setupQuery.data;
  const indexedAppsCount = statusData?.indexed_apps_count ?? catalogQuery.data?.count ?? 0;
  const packs = webMode ? builtins : packsQuery.data?.packs ?? [];
  const sessions = sessionsQuery.data?.sessions ?? [];
  const activeWhatsAppDraft = pendingActionQuery.data
    ? pendingActionQuery.data.draft
    : statusData?.pending_whatsapp_draft ?? null;
  const pendingLabel = activeWhatsAppDraft?.action === "comment" ? "Public YouTube comment" :
    activeWhatsAppDraft?.action === "voice" ? "WhatsApp voice call" :
    activeWhatsAppDraft?.action === "video" ? "WhatsApp video call" : "WhatsApp message";

  const isRunning =
    activeSession?.status === "running" ||
    activeSession?.status === "awaiting_confirmation" ||
    startMutation.isPending;

  const keysConfigured = Boolean(setupData?.gemini_configured || statusData?.gemini_configured);
  const crosshairX = focusedStep?.norm_x;
  const crosshairY = focusedStep?.norm_y;

  const loadHistoricalSession = async (sid: string) => {
    setActionError(null);
    setReceiptVerification(null);
    const res = await api.getSkydiveSession(sid);
    setActiveSession(res.session);
    setPhaseBanner(res.session.final_summary || "");
    const steps = res.session.steps ?? [];
    setLiveSteps(steps);
    setFocusedStep(steps[steps.length - 1] ?? null);
    setRailTab("steps");
  };
  const [tab, setTab] = useState<"Voice Assistant" | "Type Command" | "Quick Actions">("Voice Assistant");
  const [theme, setTheme] = useState<"dark" | "light">(() => {
    try { return localStorage.getItem("skydive.theme") === "light" ? "light" : "dark"; }
    catch { return "dark"; }
  });
  const toggleTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    try { localStorage.setItem("skydive.theme", next); } catch { /* session only */ }
  };
  const [panel, setPanel] = useState("");
  const [snapshot, setSnapshot] = useState(false);
  const [previewError, setPreviewError] = useState(false);
  const shell = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (shell.current) shell.current.inert = !!(pendingConfirm || setupOpen || drawerOpen || overlayOpen);
  }, [pendingConfirm, setupOpen, drawerOpen, overlayOpen]);
  const dialog = useRef<HTMLDialogElement>(null);
  const voiceOn = liveVoice.connected || liveVoice.connecting;
  const { dictating, notice, toggleDictation } = useCommandDictation(
    (hosted || tab === "Type Command") && !voiceOn && !panel && !setupOpen && !drawerOpen && !pendingConfirm && !overlayOpen,
    activeSession?.goal === goal ? "" : goal, setGoal, liveVoice.voiceLang,
  );
  const thread = useRef<HTMLDivElement>(null);
  const followThread = useRef(true);
  const recordCommand = liveVoice.recordCommand;
  useEffect(() => {
    if (activeSession?.final_summary) {
      const steps = activeSession.steps?.length ? activeSession.steps : liveSteps;
      const lastLatency = steps.length ? steps[steps.length - 1]?.latency_ms : null;
      const normStatus =
        activeSession.status === "error" || activeSession.status === "aborted"
          ? activeSession.status
          : "completed";
      recordCommand(activeSession.id, activeSession.goal, activeSession.final_summary, {
        status: normStatus,
        model: activeSession.model_used,
        latencyMs: typeof lastLatency === "number" && lastLatency >= 0 ? lastLatency : null,
      });
    }
  }, [activeSession, liveSteps, recordCommand]);
  const busy = isRunning || Boolean(statusData?.act_running);
  const online = !statusQuery.isError && Boolean(statusData || setupData);
  const canRun = (online || webMode) && !busy && !dictating;
  const error =
    actionError || screen.problem || liveVoice.error || confirmMutation.error?.message || abortMutation.error?.message;
  const panelName = pendingConfirm ? "" : cameraRpsOpen ? "Camera RPS" : panel;
  useEffect(() => {
    if (panelName) dialog.current?.showModal();
    else dialog.current?.close();
  }, [panelName]);
  const closePanel = () => {
    setCameraRpsOpen(false);
    setPanel("");
  };
  const openPanel = (name: string) => {
    setPanel(name === "Home" ? "" : name);
    if (name === "History" && !webMode) void sessionsQuery.refetch();
    if (name === "Settings") setRailTab("settings");
  };
  useEffect(() => {
    const dismiss = (e: KeyboardEvent) => {
      if (e.isComposing) return;
      if (e.ctrlKey && !e.shiftKey && !e.altKey && !e.metaKey && e.code === "Space") {
        e.preventDefault();
        setOverlayOpen((prev) => {
          const next = !prev;
          if (next && voiceOn) liveVoice.disconnect();
          if (next) setPanel("");
          return next;
        });
        return;
      }
      if (e.key === "Escape") {
        setSetupOpen(false);
        setDrawerOpen(false);
        setOverlayOpen(false);
      }
      if ((e.ctrlKey && e.key.toLowerCase() === "k") || (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey)) {
        const tag = (e.target as HTMLElement | null)?.tagName?.toLowerCase();
        if (tag === "input" || tag === "textarea" || tag === "select") return;
        e.preventDefault();
        if (voiceOn) liveVoice.disconnect();
        setTab("Type Command");
        setPanel("");
      }
    };
    window.addEventListener("keydown", dismiss);
    return () => window.removeEventListener("keydown", dismiss);
  }, [voiceOn, liveVoice]);
  const showDesktopInfo = () => setPanel(connected() ? "Connected PC" : hosted ? "Connect PC" : "Web link");
  const run = (command: string, taskMode: "act" | "guide" = "act") => {
    if (!canRun || !command.trim()) return;
    if (webMode) {
      const action = webAction(command);
      let reply = action.reply;
      if (taskMode === "guide") reply = "Guide · " + reply;
      else if (action.url) {
        const next = window.open("about:blank","_blank");
        if (next) {
          next.opener = null;
          next.location.replace(action.url);
          reply = "New tab · " + new URL(action.url).hostname;
        } else reply = "Your browser blocked the new tab. Allow pop-ups for Skydive and try again.";
      } else if (action.packs) setDrawerOpen(true);
      else if ("social" in action && action.social) {
        setSocialTopic(command);
        setSocialOpen(true);
      }
      else if (action.desktop) showDesktopInfo();
      setWebHistory(prev=>[{text:command, reply},...prev].slice(0,30));
      liveVoice.speakShortConfirmation(reply);
      setGoal("");
      return;
    }
    setGoal(command);
    setMode(taskMode);
    setPhaseBanner("");
    startMutation.mutate({ goal: command, mode: taskMode });
  };
  const toggleVoice = () => (voiceOn ? liveVoice.disconnect() : void liveVoice.connect());
  const togglePreview = () => {
    if (hosted) return void screen.toggle();
    setPreviewError(false);
    setSnapshotNonce(Date.now());
    setSnapshot(false);
    setLiveFeedOn(!liveFeedOn);
  };
  const viewRun = () => {
    if (webMode) return openPanel("History");
    setRailTab("steps");
    setPanel("Command details");
  };
  const quickActions = [
    { label: "Screenshot", icon: Camera, color: "purple", command: "Take screenshot" },
    { label: "Calculator", icon: Calculator, color: "blue", command: "Open Calculator" },
    { label: "WhatsApp", icon: MessageCircle, color: "green", command: "Open WhatsApp Beta" },
    { label: "Fullscreen", icon: Maximize, color: "orange", command: "Maximize the YouTube video" },
    { label: "File Manager", icon: FolderOpen, color: "pink", command: "Open File Explorer" },
    { label: "YouTube", icon: Youtube, color: "red", command: "Open YouTube" },
    { label: "GitHub", icon: Github, color: "blue", command: "Open my GitHub repositories" },
    { label: "Notepad", icon: NotebookPen, color: "green", command: "Open Notepad" },
    { label: "Gmail", icon: Mail, color: "orange", command: "Open Gmail" },
    { label: "Google Maps", icon: MapPin, color: "purple", command: "Open Google Maps" },
  ];
  const shortcuts = webMode ? [
    quickActions[5], quickActions[6], quickActions[2], quickActions[8], quickActions[9],
    {label:"Spotify",icon:Volume2,color:"green",command:"Open Spotify"},
    {label:"Reddit",icon:MessageCircle,color:"orange",command:"Open Reddit"},
    {label:"Discord",icon:MessageCircle,color:"purple",command:"Open Discord"},
    {label:"Google",icon:Zap,color:"blue",command:"Open Google"},
    {label:"App Packs",icon:Box,color:"pink",command:"App Packs"},
  ] : quickActions;
  const actions = (all = false) => (
    <div className="sd-actions">
      {shortcuts.slice(0, all ? undefined : 5).map(({ label, icon: Icon, color, command }) => (
        <button
          key={label}
          disabled={!canRun}
          data-color={color}
          title={command}
          onClick={() => run(command)}
        >
          <span>
            <Icon aria-hidden="true" />
          </span>
          {label}
        </button>
      ))}
    </div>
  );
  const speed = (
    <label className="sd-speed">
      <Zap size={18} fill="currentColor" />
      <select
        aria-label="Execution speed"
        value={speedTier}
        onChange={(e) => setSpeedTier(e.target.value as typeof speedTier)}
      >
        <option value="fast">Fast &amp; Smart</option>
        <option value="precision">Precision</option>
        <option value="frontier">Frontier</option>
      </select>
      <ChevronDown size={14} />
    </label>
  );
  const preview = (
    <div className="sd-screen">
      {hosted && screen.stream ?
        <video ref={v=>{if(v && v.srcObject!==screen.stream) v.srcObject=screen.stream!;}} autoPlay muted playsInline className="absolute inset-0 w-full h-full object-contain" />
      : (liveFeedOn || snapshot) && !previewError ? (
        <img
          key={snapshotNonce}
          src={snapshot ? api.getSkydiveSnapshotUrl(snapshotNonce) : api.getSkydiveDesktopStreamUrl()}
          onError={() => setPreviewError(true)}
          alt={snapshot ? "Desktop snapshot" : "Live Windows desktop"}
        />
      ) : (
        <button
          className="sd-cover"
          onClick={() => {
            if (hosted) return void screen.toggle();
            setPreviewError(false);
            setSnapshot(false);
            setLiveFeedOn(true);
            setSnapshotNonce(Date.now());
          }}
        >
          <span>
            <Play size={15} fill="currentColor" />
            {hosted ? screen.pending ? "Choose screen…" : "Share screen" : previewError ? "Retry preview" : "Start preview"}
          </span>
        </button>
      )}
    </div>
  );
  const state = webMode ? (webHistory.length ? "View history" : "Ready for web") : !online
    ? statusQuery.isError
      ? "Offline"
      : "Connecting…"
    : pendingConfirm
      ? "Approval needed"
      : busy
        ? "Running command"
        : activeSession?.status === "error"
          ? "Command failed"
          : activeSession?.status === "aborted"
            ? "Stopped"
            : activeSession?.status === "completed"
              ? "Completed"
              : "Ready for commands";
  const history: Array<{
    role: string;
    id: string;
    text: string;
    status?: "completed" | "error" | "aborted";
    model?: string;
    latencyMs?: number | null;
  }> = webMode ? webHistory.slice().reverse().flatMap(({text,reply},i)=>[
    {role:"user",id:"web-"+i,text}, {role:"assistant",id:"reply-"+i,text:reply}
  ]) : liveVoice.conversationHistory;
  const latest = history[history.length - 1];
  const message = liveVoice.busyMessage || (busy && phaseBanner) ||
    (voiceOn && liveVoice.modelTranscript) || phaseBanner || activeSession?.final_summary;
  const showMessage = message && latest?.text !== message &&
    (busy || !latest || liveVoice.modelTranscript || liveVoice.busyMessage || !!error);
  useEffect(() => {
    if (thread.current && followThread.current) thread.current.scrollTop = thread.current.scrollHeight;
  }, [message, history]);
  const [copiedTurnId, setCopiedTurnId] = useState<string | null>(null);
  const [cursorTesting, setCursorTesting] = useState(false);
  const copyTurnText = (id: string, text: string) => {
    void navigator.clipboard?.writeText(text).then(() => {
      setCopiedTurnId(id);
      window.setTimeout(() => setCopiedTurnId((cur) => (cur === id ? null : cur)), 1600);
    }).catch(() => {});
  };
  const triggerCursorDemo = async () => {
    if (webMode || cursorTesting) return;
    setCursorTesting(true);
    try {
      await api.testGhostCursor();
    } catch {
      // silent fallback
    } finally {
      window.setTimeout(() => setCursorTesting(false), 900);
    }
  };
  const lastStepLatencyMs = liveSteps.length ? liveSteps[liveSteps.length - 1]?.latency_ms : null;
  const updateQuery = useQuery({
    queryKey: ["skydive-update-check"],
    queryFn: async () => {
      const res = await fetch("/api/skydive/update-check");
      if (!res.ok) return null;
      return res.json() as Promise<{
        current_version: string;
        latest_version: string;
        update_available: boolean;
        release_url: string;
        download_url: string;
      }>;
    },
    enabled: !hosted,
    staleTime: 30 * 60_000,
    retry: false,
  });
  return (
    <div className="sd" data-theme={theme}>
      <div ref={shell} className="sd-shell">
        <aside className="sd-side">
          <button className="sd-brand" onClick={() => openPanel("Home")}>
            <span className="sd-windows" aria-hidden="true">
              <i />
              <i />
              <i />
              <i />
            </span>
            <strong>
              Windows
              <br />
              Skydive
            </strong>
            <small>Your AI desktop agent</small>
          </button>
          <nav aria-label="Main">
            {(
              [
                ["Home", House],
                ...(!hosted ? [["Mark LVIII", Gauge] as const] : []),
                ["History", History],
                ["Settings", Settings],
                ["About", Info],
                ["Help", CircleHelp],
              ] as const
            ).map(([name, Icon]) => (
              <button
                key={name}
                aria-current={(panel || "Home") === name ? "page" : undefined}
                onClick={() => openPanel(name)}
              >
                <Icon />
                {name}
              </button>
            ))}
          </nav>
          <div className="sd-side-bottom">
            <div className="sd-device">
              <Monitor size={19} />
              <div>
                <b>{webMode ? "Web mode" : "Windows PC"}</b>
                <small>
                  <i className={online ? "sd-dot" : "sd-dot muted"} />
                  {webMode ? "Browser only" : online ? "Connected" : state}
                </small>
              </div>
            </div>
            <a className="sd-star" href={repo} target="_blank" rel="noopener noreferrer">
              <Github size={18} /> Star on GitHub <Star size={15} />
            </a>
          </div>
        </aside>
        <div className="sd-main">
          <header className="sd-top" data-running={busy || voiceOn}>
            {webMode ? <span className="sd-speed"><Zap/>Web mode</span> : speed}
            <div className="sd-tools">
              <button aria-label="App Packs" onClick={() => setDrawerOpen(true)}>
                <Box />
                App Packs <small>{packs.length || "…"}</small>
              </button>
              <button title="Play camera rock, paper, scissors" onClick={() => setCameraRpsOpen(true)}>
                <Camera />
                Camera RPS
              </button>
              <button title="Organize posts for Reddit, X, Instagram & more with local pics/videos" onClick={() => setSocialOpen(true)}>
                <SendHorizontal />
                Social Studio
              </button>
              <button onClick={showDesktopInfo}>
                <Monitor /> {connected() ? "Connected PC" : hosted ? "Connect PC" : "Web link"}
              </button>
              {!hosted && <button onClick={() => setSetupOpen(true)}>
                <KeyRound />
                API Keys
              </button>}
              <button
                type="button"
                onClick={() => {
                  if (voiceOn) liveVoice.disconnect();
                  setPanel("");
                  setOverlayOpen(true);
                }}
                title="Open Command & Compose Overlay (Ctrl+Space)"
                aria-label="Open Command and Compose Overlay"
              >
                <Terminal />
                Overlay <small>Ctrl+Space</small>
              </button>
              {(busy || voiceOn) && (
                <button
                  className="sd-stop"
                  onClick={() => {
                    if (voiceOn) liveVoice.disconnect();
                    abortMutation.mutate();
                  }}
                >
                  <Square fill="currentColor" />
                  Stop
                </button>
              )}
            </div>
          </header>
          <section className="sd-hero">
            <div>
              <h1>
                Welcome to <strong>Windows Skydive</strong>
              </h1>
              <p>Speak. Command. Get it done.</p>
            </div>
          </section>
          {error && (
            <div role="alert" className="sd-error">
              <AlertTriangle size={18} />
              {error}
            </div>
          )}
          {/* Interactive WhatsApp Draft Confirmation Strip */}
          {activeWhatsAppDraft && (
            <div className="rounded-2xl border border-amber-400/45 bg-amber-500/10 px-4 py-2.5 flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="text-xs font-semibold text-amber-300 flex items-center gap-1.5">
                  <ShieldCheck className="h-4 w-4 shrink-0" />
                  <span>{pendingLabel} · {activeWhatsAppDraft.recipient}</span>
                </div>
                <div className="text-sm text-slate-200 break-words">
                  {activeWhatsAppDraft.message && <q>{activeWhatsAppDraft.message}</q>} Say “confirm” or use the button.
                </div>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  disabled={confirmDraftMutation.isPending}
                  onClick={() => confirmDraftMutation.mutate(true)}
                  className="btn-press rounded-full bg-emerald-500 hover:bg-emerald-400 px-3 py-1.5 text-xs font-semibold text-black inline-flex items-center gap-1"
                >
                  <Check className="h-3.5 w-3.5" />
                  {activeWhatsAppDraft.action === "comment" ? "Post comment" : activeWhatsAppDraft.action === "message" ? "Confirm & send" : "Start call"}
                </button>
                <button
                  type="button"
                  disabled={confirmDraftMutation.isPending}
                  onClick={() => confirmDraftMutation.mutate(false)}
                  className="btn-press rounded-full border border-rose-500/45 bg-rose-500/15 hover:bg-rose-500 hover:text-white px-3 py-1.5 text-xs font-medium text-rose-300 inline-flex items-center gap-1"
                >
                  <XCircle className="h-3.5 w-3.5" />
                  Cancel
                </button>
              </div>
            </div>
          )}
          <div className="sd-grid">
            <section className="sd-card sd-command">
              <div className="sd-tabs" role="group" aria-label="Command input">
                {(
                  [
                    ["Voice Assistant", Mic],
                    ["Type Command", Keyboard],
                    ["Quick Actions", Zap],
                  ] as const
                ).map(([name, Icon]) => (
                  <button key={name} aria-pressed={tab === name} onClick={() => {
                    if (name === "Type Command" && voiceOn) liveVoice.disconnect();
                    setTab(name);
                  }}>
                    <Icon />
                    {name}
                  </button>
                ))}
              </div>
              {tab === "Voice Assistant" ? (
                <>
                  <div className="sd-voice" data-active={voiceOn}>
                    <div className="sd-sound">
                      <Wave />
                      <button
                        className="sd-mic"
                        aria-pressed={voiceOn}
                        aria-label={voiceOn ? "Disconnect voice" : "Tap to speak"}
                        onClick={hosted ? () => {setTab("Type Command");toggleDictation();} : toggleVoice}
                        disabled={!webMode && !online && !voiceOn}
                      >
                        {liveVoice.connecting ? (
                          <Loader2 className="animate-spin" />
                        ) : voiceOn ? (
                          <MicOff />
                        ) : (
                          <Mic />
                        )}
                      </button>
                      <Wave reverse />
                    </div>
                    <h2>
                      {liveVoice.connecting
                        ? "Connecting…"
                        : liveVoice.speaking
                          ? "Speaking…"
                          : voiceOn
                            ? "Listening…"
                            : "Tap to speak"}
                    </h2>
                    <p>
                      {hosted ? "Speak, review your words, then run the command." : voiceOn
                        ? liveVoice.userTranscript || "Tap the mic again to disconnect"
                        : liveVoice.spokenReplies ? "Spoken replies on" : "Commands run as you speak. Replies appear in chat."}
                    </p>
                  </div>
                  <div className="sd-prompts">
                    {(webMode ? ["Open YouTube","Open GitHub","Open WhatsApp","Open Gmail"] : ["Open YouTube", "Take a screenshot", "Open WhatsApp", "Launch Calculator"]).map(
                      (prompt, i) => (
                        <button
                          key={prompt}
                          disabled={!canRun}
                          onClick={() => run(webMode ? shortcuts[i].command : quickActions[[5, 0, 2, 1][i]].command)}
                        >
                          <Sparkles />
                          {prompt}
                        </button>
                      ),
                    )}
                  </div>
                </>
              ) : tab === "Type Command" ? (
                <form
                  className="sd-type"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!dictating) run(goal, mode);
                  }}
                >
                  <textarea
                    autoFocus
                    maxLength={1500}
                    aria-label={webMode ? "Web command" : "Desktop command"}
                    readOnly={dictating}
                    placeholder={
                      selectedApp
                        ? `Command ${selectedApp} (e.g. ${selectedApp === "YouTube" ? "“Play video at 1.5x speed”" : `“Open ${selectedApp}”`})`
                        : "Try “Open my GitHub repositories” or “Play video at 1.5x speed”"
                    }
                    value={goal}
                    onChange={(e) => setGoal(e.target.value)}
                    onKeyDown={(e) => {
                      if (!dictating && e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                        e.preventDefault();
                        run(goal, mode);
                      }
                    }}
                  />
                  <div className="flex flex-wrap items-center gap-1.5 pb-1" role="group" aria-label="Target app selector">
                    {["", "YouTube", "WhatsApp", "Chrome", "Edge", "VS Code"].map((appName) => {
                      const active = selectedApp === appName;
                      const label = appName || "Active window";
                      return (
                        <button
                          key={label}
                          type="button"
                          aria-pressed={active}
                          onClick={() => {
                            setSelectedApp(appName);
                            if (appName && !webMode && canRun) {
                              run(`Switch to ${appName}`, "act");
                            }
                          }}
                          className={`rounded-full border px-2.5 py-0.5 text-[11px] transition-colors active:scale-[0.97] ${
                            active
                              ? "border-sky-400/70 bg-sky-500/20 text-sky-200 font-semibold"
                              : "border-white/10 bg-white/[0.03] text-slate-400 hover:text-white"
                          }`}
                        >
                          {label}
                        </button>
                      );
                    })}
                    {!webMode && selectedApp === "YouTube" && (
                      <span className="inline-flex flex-wrap items-center gap-1 ml-1 pl-2 border-l border-white/10">
                        {["1x", "1.25x", "1.5x", "2x"].map((spd) => (
                          <button
                            key={spd}
                            type="button"
                            disabled={!canRun}
                            onClick={() => run(`Play video at ${spd} speed`, "act")}
                            className="rounded-full border border-emerald-400/35 bg-emerald-500/10 hover:bg-emerald-500/20 px-2 py-0.5 text-[11px] font-mono text-emerald-200 active:scale-[0.97]"
                          >
                            {spd}
                          </button>
                        ))}
                      </span>
                    )}
                  </div>
                  <div>
                    <button type="button" aria-pressed={mode === "act"} onClick={() => setMode("act")}>
                      Act
                    </button>
                    <button type="button" aria-pressed={mode === "guide"} onClick={() => setMode("guide")}>
                      Guide
                    </button>
                    <button type="button" className="sd-dictate" aria-pressed={dictating} disabled={voiceOn}
                      onClick={toggleDictation} title="Dictate editable text without running it">
                      {dictating ? <Square size={14} /> : <Mic size={15} />}
                      {dictating ? "Stop" : "Dictate"}
                    </button>
                    <button className="sd-primary" disabled={dictating || !canRun || !goal.trim()}>
                      <Play size={14} />
                      {mode === "act" ? "Run command" : "Show me"}
                    </button>
                  </div>
                  <p role="status">
                    {dictating ? "Listening… Your words will stay in the text box." : notice || (mode === "act"
                      ? "Skydive will perform this command."
                      : webMode ? "Explain without opening a tab." : "Skydive will point to the target without clicking.")}
                  </p>
                </form>
              ) : (
                actions(true)
              )}
            </section>
            <div className="sd-right">
              <section className="sd-card sd-preview">
                <div className="sd-heading">
                  <h2>
                    <i className={(screen.stream || liveFeedOn) && !previewError ? "sd-dot" : "sd-dot muted"} />
                    {snapshot ? "Snapshot" : "Live Preview"}
                  </h2>
                  <button
                    aria-label={screen.stream || liveFeedOn || snapshot ? "Hide desktop" : "Show desktop"}
                    title={screen.stream || liveFeedOn || snapshot ? "Hide desktop" : "Show desktop"}
                    onClick={() => (snapshot ? setSnapshot(false) : togglePreview())}
                  >
                    {screen.stream || liveFeedOn || snapshot ? <EyeOff /> : <Eye />}
                  </button>
                  <button
                    aria-label="Expand preview"
                    title="Expand preview"
                    onClick={() => setPanel("Desktop preview")}
                  >
                    <Maximize2 />
                  </button>
                </div>
                {panelName !== "Desktop preview" && preview}
              </section>
              <button
                className="sd-card sd-status"
                onClick={viewRun}
                aria-label={"View command details, " + state}
              >
                <span className={webMode || (online && !busy && activeSession?.status !== "error") ? "ok" : ""}>
                  {webMode ? <Monitor /> : busy || (!online && !statusQuery.isError) ? (
                    <Loader2 className="animate-spin" />
                  ) : online && activeSession?.status !== "error" ? (
                    <Check />
                  ) : (
                    <AlertTriangle />
                  )}
                </span>
                <div>
                  <small>Execution status{typeof lastStepLatencyMs === "number" && lastStepLatencyMs >= 0 ? ` · ${lastStepLatencyMs}ms` : ""}</small>
                  <b role="status">{state}</b>
                </div>
                <Activity />
                <ChevronRight />
              </button>
            </div>
            <section className="sd-card sd-quick">
              <div className="sd-heading">
                <h2>
                  <Rocket />
                  Quick Actions
                </h2>
                <button
                  onClick={() => {
                    setTab("Quick Actions");
                    document.querySelector(".sd-command")?.scrollIntoView({ block: "nearest" });
                  }}
                >
                  View all <ArrowRight />
                </button>
              </div>
              {actions()}
            </section>
            <section className="sd-card sd-assistant">
              <div className="sd-heading">
                <h2>
                  <Sparkles />
                  Skydive Live
                </h2>
                {!webMode && online && (
                  <button
                    type="button"
                    className="sd-cursor-btn"
                    onClick={() => void triggerCursorDemo()}
                    disabled={cursorTesting}
                    title="Watch the virtual AI Ghost Cursor glide & ripple on your screen"
                  >
                    <MousePointer2 size={13} />
                    {cursorTesting ? "Gliding…" : "Test cursor"}
                  </button>
                )}
                <button className="sd-replies" onClick={liveVoice.toggleReplies}
                  aria-label="Spoken replies" aria-pressed={liveVoice.spokenReplies}
                  title={liveVoice.spokenReplies ? "Mute spoken replies" : "Enable spoken replies"}>
                  {liveVoice.spokenReplies ? <Volume2 /> : <VolumeX />}
                  {liveVoice.spokenReplies ? "Voice on" : "Text only"}
                </button>
                <button onClick={() => setPanel("Voice conversation")} aria-label="Expand conversation">
                  <Maximize2 />
                </button>
              </div>
              <div className="sd-chat sd-feed" role="log" aria-label="Assistant conversation" ref={thread}
                onScroll={(event) => {
                  const el = event.currentTarget;
                  followThread.current = el.scrollHeight - el.clientHeight - el.scrollTop < 24;
                }}>
                {!latest && !message && <div className="sd-welcome">
                  <span className="sd-avatar" />
                  <div>
                    <strong className="sd-welcome-title">Ready when you are</strong>
                    <p>Ask a question or command any app, site, or button on screen.</p>
                  </div>
                </div>}
                {history.map((turn) => {
                  const metaModel = turn.model ? friendlyModelLabel(turn.model) : "";
                  const metaLatency = typeof turn.latencyMs === "number" && turn.latencyMs >= 0
                    ? `${turn.latencyMs}ms`
                    : "";
                  const isErr = turn.status === "error";
                  const isAborted = turn.status === "aborted";
                  return turn.role === "user" ? (
                    <div key={turn.id} className="sd-turn sd-turn-user">
                      <span className="sd-user-pill">{turn.text}</span>
                    </div>
                  ) : (
                    <article key={turn.id} className={`sd-turn sd-turn-ai${isErr ? " is-error" : ""}`}>
                      <span className="sd-ai-orb" aria-hidden="true" />
                      <div className="sd-ai-content">
                        <SkydiveFormattedText text={turn.text} />
                        <div className="sd-ai-meta">
                          <span className={`sd-meta-dot${isErr ? " err" : ""}`} />
                          <span>{isErr ? "Needs attention" : isAborted ? "Stopped" : webMode ? "Web" : "Done"}</span>
                          {metaModel && <span className="sd-meta-chip">{metaModel}</span>}
                          {metaLatency && <span className="sd-meta-chip">{metaLatency}</span>}
                          <button
                            type="button"
                            className="sd-copy-btn"
                            aria-label="Copy response"
                            onClick={() => copyTurnText(turn.id, turn.text)}
                          >
                            {copiedTurnId === turn.id ? <Check size={12} /> : <Copy size={12} />}
                          </button>
                        </div>
                      </div>
                    </article>
                  );
                })}
                {busy && (
                  <div className="sd-turn sd-turn-ai sd-thinking">
                    <span className="sd-ai-orb pulse" aria-hidden="true" />
                    <div className="sd-ai-content">
                      <span className="sd-shimmer-line">{phaseBanner || "Thinking & planning next action…"}</span>
                    </div>
                  </div>
                )}
                {!busy && showMessage && (
                  <article className="sd-turn sd-turn-ai">
                    <span className="sd-ai-orb" aria-hidden="true" />
                    <div className="sd-ai-content">
                      <SkydiveFormattedText text={message || ""} />
                    </div>
                  </article>
                )}
              </div>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!voiceQuickPrompt.trim()) return;
                  if (liveVoice.connected) liveVoice.sendText(voiceQuickPrompt);
                  else run(voiceQuickPrompt);
                  setVoiceQuickPrompt("");
                }}
              >
                <input
                  aria-label="Assistant command"
                  maxLength={1500}
                  value={voiceQuickPrompt}
                  onChange={(e) => setVoiceQuickPrompt(e.target.value)}
                  placeholder={liveVoice.connected ? "Send to voice assistant…" : "Enter a command…"}
                />
                <button
                  disabled={!voiceQuickPrompt.trim() || (!liveVoice.connected && !canRun)}
                  aria-label="Send command"
                >
                  <SendHorizontal />
                </button>
              </form>
            </section>
          </div>
          <footer>
            <span>Windows Skydive · {webMode ? "Web mode" : connected() ? "Connected mode" : "v1.2.2"}</span>
            <button onClick={viewRun}>
              <FileCheck2 />
              {webMode ? "Web history" : "Steps & receipt"}
            </button>
            <span>
              {webMode ? "History stays in this tab" : <>Press <kbd>Esc</kbd> twice to stop</>}
            </span>
          </footer>
        </div>
      </div>

      <dialog
        ref={dialog}
        className="sd-dialog"
        aria-labelledby="sd-title"
        data-wide={panelName === "Desktop preview" || panelName === "Mark LVIII" || cameraRpsOpen}
        onCancel={closePanel}
        onClick={(e) => {
          if (e.target === dialog.current) closePanel();
        }}
      >
        <div className="sd-body space-y-4">
          <div className="sd-heading">
            <h2 id="sd-title">{panelName}</h2>
            <button aria-label="Close panel" onClick={closePanel}>
              <X />
            </button>
          </div>
          {hosted ? cameraRpsOpen && <Suspense fallback={<p>Opening game…</p>}><WebGame /></Suspense>
            : <CameraRpsArena open={cameraRpsOpen} onClose={closePanel} />}
          {["Connect PC","Connected PC","Web link"].includes(panel) && <Connection />}
          {!hosted && panel === "Mark LVIII" && (
            <MarkPanel
              canRun={canRun}
              reactorState={
                liveVoice.speaking
                  ? "speaking"
                  : busy || liveVoice.connecting
                    ? "thinking"
                    : liveVoice.connected
                      ? "listening"
                      : "idle"
              }
              run={(command) => {
                closePanel();
                run(command, "act");
              }}
            />
          )}
          {panel === "Desktop preview" && (
            <>
              {preview}
              <div className="flex flex-wrap gap-2">
                <button className="sd-primary" onClick={togglePreview}>
                  {screen.stream || liveFeedOn ? "Hide desktop" : hosted ? "Share screen" : "Start preview"}
                </button>
                {!hosted && <button
                  className="sd-primary"
                  onClick={() => {
                    setLiveFeedOn(false);
                    setSnapshot(true);
                    setPreviewError(false);
                    setSnapshotNonce(Date.now());
                  }}
                >
                  Capture snapshot
                </button>}
                {snapshot && <button onClick={() => setSnapshot(false)}>Hide snapshot</button>}
              </div>
            </>
          )}
          {webMode && panel === "History" && <div className="sd-history">
            {!webHistory.length ? <p>Run a command to see it here.</p> :
              <button onClick={()=>setWebHistory([])}>Clear web history</button>}
            {webHistory.map(({text,reply},i)=><button key={i} onClick={()=>{setGoal(text);setTab("Type Command");closePanel();}}>
              <span>{text}<small>{reply}</small></span><ChevronRight/></button>)}
          </div>}
          {!webMode && panel === "History" && (
            <div className="sd-history">
              {sessions.length === 0 && (
                <p>{sessionsQuery.isLoading ? "Loading history…" : "Your commands will appear here."}</p>
              )}
              {sessions.map((s) => (
                <button
                  key={s.id}
                  disabled={busy}
                  onClick={async () => {
                    try {
                      await loadHistoricalSession(s.id);
                      viewRun();
                    } catch {
                      setActionError("Could not load this command.");
                      closePanel();
                    }
                  }}
                >
                  <span>
                    {s.goal}
                    <small>
                      {s.created_at && new Date(s.created_at).toLocaleString()} · {s.status} · {s.step_count}{" "}
                      steps
                    </small>
                  </span>
                  <ChevronRight />
                </button>
              ))}
            </div>
          )}
          {webMode && panel === "Settings" && <>
            <button className="sd-line w-full" onClick={toggleTheme}>Theme · {theme === "dark" ? "Dark" : "Light"}</button>
            <label className="sd-line">
              Speech language{" "}
              <select value={liveVoice.voiceLang} onChange={(e) => liveVoice.setVoiceLang(e.target.value)}>
                <option value="en-IN">English (India)</option>
                <option value="en-US">English (US)</option>
                <option value="en-GB">English (UK)</option>
                <option value="auto">Browser default</option>
              </select>
            </label>
            <button className="sd-line w-full" onClick={liveVoice.toggleReplies}>Spoken replies · {liveVoice.spokenReplies ? "On" : "Off"}</button>
            <button className="sd-line w-full" onClick={showDesktopInfo}>Connect PC <ChevronRight/></button>
            <p>Web history stays in this tab. Voice input uses your browser’s speech service. Sharing a screen only displays it here.</p>
          </>}
          {!webMode && panel === "Settings" && (
            <>
              {!hosted && (
                <HotkeyRecorder
                  value={globalHotkey}
                  onChange={setGlobalHotkey}
                  autoSave={true}
                />
              )}
              <button className="sd-line w-full" onClick={toggleTheme}>Theme · {theme === "dark" ? "Dark" : "Light"}</button>
              <label className="sd-line">
                Speech language{" "}
                <select value={liveVoice.voiceLang} onChange={(e) => liveVoice.setVoiceLang(e.target.value)}>
                  <option value="en-IN">English (India)</option>
                  <option value="en-US">English (US)</option>
                  <option value="en-GB">English (UK)</option>
                  <option value="auto">Browser default</option>
                </select>
              </label>
              <div className="sd-line">Execution speed {speed}</div>
              {!hosted && updateQuery.data?.update_available && (
                <a className="sd-line w-full text-emerald-300" href={updateQuery.data.download_url} target="_blank" rel="noopener noreferrer">
                  Update available · v{updateQuery.data.latest_version} <ChevronRight />
                </a>
              )}
              <label className="sd-line">
                {hosted ? "Voice preset (desktop only)" : "Assistant voice"}{" "}
                <select
                  value={voicePreset}
                  disabled={hosted || voiceOn}
                  onChange={(e) => setVoicePreset(e.target.value as LiveVoicePreset)}
                >
                  {["Puck", "Kore", "Aoede", "Charon", "Fenrir"].map((name) => (
                    <option key={name}>{name}</option>
                  ))}
                </select>
              </label>
              <button
                className="sd-line w-full"
                onClick={() => {
                  if (hosted) return showDesktopInfo();
                  closePanel();
                  setSetupOpen(true);
                }}
              >
                {hosted ? "Manage connection" : "API keys"} {keysConfigured ? "· Gemini configured" : ""}
                <ChevronRight />
              </button>
              <div className="space-y-2.5 max-h-[540px] overflow-y-auto pr-1 text-xs">
                {[
                  {
                    title: "Strict Safety Gate",
                    desc: "Require confirmation before payments, deletes, or external sends.",
                    val: strictSafety,
                    set: setStrictSafety,
                  },
                  {
                    title: "Confirm WhatsApp Before Sending",
                    desc: "Off = fast direct send (still verifies exact recipient & message). On = draft and wait for confirmation.",
                    val: hosted ? true : confirmWhatsApp,
                    set: toggleConfirmWhatsApp,
                  },
                  {
                    title: "Highlight desktop targets",
                    desc: "Draw click-through targeting brackets across live Windows apps.",
                    val: showOverlay,
                    set: setShowOverlay,
                  },
                  {
                    title: "Auto-Hide Browser During Act",
                    desc: "Minimize browser window during Act steps and restore afterward.",
                    val: autoMinimizeBrowser,
                    set: setAutoMinimizeBrowser,
                  },
                  {
                    title: "Vault Claim Pre-Check",
                    desc: "Cross-check typed claims against local Knowledge Vault docs.",
                    val: verifyVault,
                    set: setVerifyVault,
                  },
                ].map((opt) => (
                  <label
                    key={opt.title}
                    className="flex items-center justify-between gap-3 rounded-xl border border-white/8 bg-white/[0.025] p-3 cursor-pointer"
                  >
                    <div>
                      <div className="font-medium text-slate-100">{opt.title}</div>
                      <div className="text-[11px] text-slate-400 mt-0.5">{opt.desc}</div>
                    </div>
                    <input
                      type="checkbox"
                      disabled={hosted && (opt.title === "Strict Safety Gate" || opt.title === "Confirm WhatsApp Before Sending")} checked={opt.val}
                      onChange={(e) => opt.set(e.target.checked)}
                      className="accent-emerald-500 h-4 w-4 shrink-0"
                    />
                  </label>
                ))}

                <div className="rounded-xl border border-white/8 bg-white/[0.025] p-3 flex items-center justify-between">
                  <span className="font-medium text-slate-100">Maximum steps</span>
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={maxSteps}
                    onChange={(e) => setMaxSteps(Math.max(1, Math.min(20, Number(e.target.value) || 8)))}
                    className="w-16 rounded-lg border border-white/12 bg-[#07090e] px-2 py-1 text-xs font-mono text-white text-center tabular-nums"
                  />
                </div>
              </div>
            </>
          )}
          {panel === "About" && (
            <>
              <p>
                Windows Skydive is an open-source desktop assistant. Use voice or text to open apps, browse
                the web, and automate tasks on your PC.
              </p>
              <p>
                {!webMode && <>Engine {statusData?.engine_version} · {indexedAppsCount} indexed apps · </>}{packs.length} app
                packs
              </p>
              <a className="sd-primary" href={repo} target="_blank" rel="noopener noreferrer">
                <Github size={17} />
                View on GitHub
              </a>
            </>
          )}
          {webMode && panel === "Help" && <>
            <p>Try “Open YouTube”, “Search Google for museums”, “Open Gmail” or “Calculate 32 × 16”. Searches open in a new tab.</p>
            <p>Use the microphone to dictate, review and run. Your browser may use an online speech service. Screen sharing stays in the dashboard.</p>
            <p>For installed apps and desktop commands, pair this browser with Skydive on the same PC.</p>
            <button className="sd-primary" onClick={showDesktopInfo}>Connect PC</button>
          </>}
          {!webMode && panel === "Help" && (
            <>
              <h3>Run your first command</h3>
              <p>
                Choose Type Command and enter “Open YouTube”. Use Act to run it or Guide to point to a visible
                item. Select a sample to edit it first.
              </p>
              <div className="sd-history">
                {STAGE_SHORTCUTS.map((sc) => (
                  <button
                    key={sc.label}
                    onClick={() => {
                      setGoal(sc.goal);
                      if (voiceOn) liveVoice.disconnect();
                      setTab("Type Command");
                      closePanel();
                    }}
                  >
                    {sc.goal}
                    <ChevronRight />
                  </button>
                ))}
              </div>
              <h3>Voice and privacy</h3>
              <p>
                Voice Assistant runs spoken commands. Replies appear in chat. Select Text only to turn
                on spoken replies, or select Voice on to mute them. For editable text, choose Type Command
                and Dictate. Review the transcript before selecting Run command.
              </p>
              <p>
                Dictation uses your browser’s speech service. Live voice can send audio and desktop images
                to Gemini. Hiding the preview only hides the dashboard image. Tap the microphone again to
                disconnect.
              </p>
              <h3>Stop a command</h3>
              <p>
                Use Stop or press Escape twice. Keep safety confirmations enabled in Settings to review
                sensitive actions.
              </p>
            </>
          )}
          {panel === "Voice conversation" && (
            <>
              <div className="sd-line">
                <button onClick={liveVoice.toggleReplies} aria-pressed={liveVoice.spokenReplies}>
                  {liveVoice.spokenReplies ? <Volume2 size={16} /> : <VolumeX size={16} />}
                  {liveVoice.spokenReplies ? "Spoken replies on" : "Text only"}
                </button>
                {voiceOn && <button onClick={liveVoice.disconnect}>Disconnect voice</button>}
              </div>
              <div className="sd-chat sd-feed sd-expanded" role="log" aria-label="Conversation history">
                {history.map((turn, idx) => {
                  const isLastAssistant = turn.role === "assistant" && idx === history.length - 1;
                  const metaModel = isLastAssistant ? friendlyModelLabel(activeSession?.model_used) : "";
                  const metaLatency = isLastAssistant && typeof lastStepLatencyMs === "number" && lastStepLatencyMs >= 0
                    ? `${lastStepLatencyMs}ms`
                    : "";
                  return turn.role === "user" ? (
                    <div key={turn.id} className="sd-turn sd-turn-user">
                      <span className="sd-user-pill">{turn.text}</span>
                    </div>
                  ) : (
                    <article key={turn.id} className="sd-turn sd-turn-ai">
                      <span className="sd-ai-orb" aria-hidden="true" />
                      <div className="sd-ai-content">
                        <SkydiveFormattedText text={turn.text} />
                        <div className="sd-ai-meta">
                          <span className="sd-meta-dot" />
                          <span>Skydive</span>
                          {metaModel && <span className="sd-meta-chip">{metaModel}</span>}
                          {metaLatency && <span className="sd-meta-chip">{metaLatency}</span>}
                          <button
                            type="button"
                            className="sd-copy-btn"
                            aria-label="Copy response"
                            onClick={() => copyTurnText(turn.id, turn.text)}
                          >
                            {copiedTurnId === turn.id ? <Check size={12} /> : <Copy size={12} />}
                          </button>
                        </div>
                      </div>
                    </article>
                  );
                })}
                {voiceOn && liveVoice.userTranscript && !history.slice(-2).some(t => t.text === liveVoice.userTranscript) && (
                  <div className="sd-turn sd-turn-user">
                    <span className="sd-user-pill">{liveVoice.userTranscript}</span>
                  </div>
                )}
                {showMessage && (
                  <article className="sd-turn sd-turn-ai">
                    <span className="sd-ai-orb pulse" aria-hidden="true" />
                    <div className="sd-ai-content">
                      <SkydiveFormattedText text={message || ""} />
                    </div>
                  </article>
                )}
                {!latest && !message && !liveVoice.userTranscript && (
                  <p className="sd-empty-feed">Your questions, actions, and live answers will appear here.</p>
                )}
              </div>
              {voiceOn && <p><Radio size={14} /> {liveVoice.statusMessage}</p>}
              {liveVoice.error && <p role="alert">{liveVoice.error}</p>}
            </>
          )}
          {panel === "Command details" && (
            <>
              <div className="sd-line">
                <button aria-pressed={railTab === "steps"} onClick={() => setRailTab("steps")}>
                  Steps ({liveSteps.length})
                </button>
                <button aria-pressed={railTab === "receipt"} onClick={() => setRailTab("receipt")}>
                  Receipt
                </button>
                <button onClick={() => openPanel("History")}>History</button>
              </div>
              {!hosted && railTab === "steps" && focusedStep?.frame_url && (
                <div className="relative">
                  <img src={focusedStep.frame_url} alt="Selected step" className="rounded-xl w-full" />
                  {/* Precision Coordinate Crosshair */}
                  {typeof crosshairX === "number" && typeof crosshairY === "number" && (
                    <motion.div
                      initial={
                        prefersReducedMotion
                          ? { opacity: 0 }
                          : { transform: "translate(-50%, -50%) scale(0.92)", opacity: 0 }
                      }
                      animate={{ transform: "translate(-50%, -50%) scale(1)", opacity: 1 }}
                      transition={{ duration: 0.16, ease: [0.23, 1, 0.32, 1] }}
                      style={{
                        left: `${Math.max(2, Math.min(98, crosshairX / 10))}%`,
                        top: `${Math.max(4, Math.min(96, crosshairY / 10))}%`,
                      }}
                      className="pointer-events-none absolute z-20"
                    >
                      <div className="relative flex items-center justify-center">
                        <span className="h-7 w-7 rounded-full border-2 border-emerald-400 bg-emerald-400/15 shadow-[0_0_20px_rgba(16,185,129,0.55)]" />
                        <span className="absolute h-2 w-2 rounded-full bg-white" />
                      </div>
                      {focusedStep?.intent && (
                        <div
                          className={`mt-2 relative whitespace-nowrap max-w-[230px] truncate rounded-lg border border-emerald-500/45 bg-[#07090e]/92 px-2.5 py-1 text-[10px] font-mono text-white shadow-lg ${
                            crosshairX >= 620
                              ? "left-full -translate-x-full"
                              : crosshairX <= 380
                                ? "left-0"
                                : "-translate-x-1/2 left-1/2"
                          }`}
                        >
                          [{focusedStep.action_name}] {focusedStep.intent}
                        </div>
                      )}
                    </motion.div>
                  )}
                </div>
              )}
              {railTab === "steps" && (
                <div className="space-y-2.5 max-h-[540px] overflow-y-auto pr-1">
                  {activeSession && (
                    <div className="rounded-xl border border-white/10 bg-white/[0.03] p-3 space-y-1">
                      <div className="flex items-center justify-between gap-2 text-[10px] font-mono">
                        <span className="text-slate-400">#{activeSession.id.slice(0, 8)}</span>
                        <span
                          className={`rounded-full px-2 py-0.5 uppercase font-semibold ${
                            activeSession.status === "completed"
                              ? "bg-emerald-500/15 text-emerald-300"
                              : activeSession.status === "aborted" || activeSession.status === "error"
                                ? "bg-rose-500/15 text-rose-300"
                                : "bg-amber-500/15 text-amber-300"
                          }`}
                        >
                          {activeSession.status}
                        </span>
                      </div>
                      <p className="text-xs font-medium text-white leading-snug">{activeSession.goal}</p>
                      {activeSession.final_summary && (
                        <p className="text-[11px] text-slate-300 border-t border-white/8 pt-1.5 mt-1.5 leading-relaxed">
                          {activeSession.final_summary}
                        </p>
                      )}
                    </div>
                  )}

                  {liveSteps.length === 0 ? (
                    <div className="rounded-2xl border border-dashed border-white/10 p-6 text-center space-y-2">
                      <Monitor className="h-6 w-6 mx-auto text-emerald-400/70" />
                      <p className="text-xs font-medium text-slate-200">No steps yet</p>
                      <p className="text-[11px] text-slate-400 leading-relaxed">
                        Run a command to see the actions Skydive takes.
                      </p>
                    </div>
                  ) : (
                    liveSteps.map((st) => {
                      const selected = focusedStep?.step_index === st.step_index;
                      const expanded = expandedStepHash === st.step_index;
                      return (
                        <div
                          key={`${st.session_id}-${st.step_index}`}
                          className={`rounded-xl border p-3 transition-colors space-y-1.5 ${
                            selected
                              ? "border-emerald-500/50 bg-emerald-500/[0.08]"
                              : "border-white/8 bg-white/[0.02] hover:border-white/20"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <button
                              type="button"
                              onClick={() => setFocusedStep(st)}
                              className="flex items-center gap-1.5 text-left min-w-0"
                            >
                              <span
                                className={`rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold uppercase ${
                                  PHASE_BADGE[st.phase] ?? PHASE_BADGE.act
                                }`}
                              >
                                #{st.step_index} {st.action_name}
                              </span>
                              {st.actual_x !== null && st.actual_y !== null && (
                                <span className="font-mono text-[10px] text-slate-400 tabular-nums">
                                  ({st.actual_x},{st.actual_y})
                                </span>
                              )}
                            </button>
                            <span className="font-mono text-[10px] text-slate-400 tabular-nums shrink-0">
                              {st.latency_ms}ms
                            </span>
                          </div>
                          <p className="text-xs text-slate-100 leading-snug">{st.intent}</p>
                          {st.grounding_note && (
                            <div className="rounded-lg bg-emerald-500/10 px-2 py-1 text-[10px] text-emerald-300 flex items-center gap-1">
                              <ShieldCheck className="h-3 w-3 shrink-0" />
                              <span className="truncate">{st.grounding_note}</span>
                            </div>
                          )}
                          <button
                            type="button"
                            onClick={() => setExpandedStepHash(expanded ? null : st.step_index)}
                            className="inline-flex items-center gap-1 text-[10px] font-mono text-slate-500 hover:text-slate-300"
                          >
                            <ChevronRight
                              className={`h-2.5 w-2.5 transition-transform ${expanded ? "rotate-90" : ""}`}
                            />
                            <span>{expanded ? st.frame_sha256 : `Audit · ${st.safety_status}`}</span>
                          </button>
                        </div>
                      );
                    })
                  )}
                </div>
              )}

              {railTab === "receipt" && (
                <div className="space-y-3 max-h-[540px] overflow-y-auto pr-1">
                  {activeSession?.receipt ? (
                    <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/[0.06] p-3.5 space-y-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-[11px] font-semibold text-emerald-300">
                          {activeSession.receipt.algorithm}
                        </span>
                        <span className="rounded-full bg-emerald-500/20 px-2 py-0.5 text-[10px] font-mono text-emerald-300">
                          {receiptVerification
                            ? receiptVerification.valid
                              ? "VERIFIED"
                              : "FAILED"
                            : "SEALED"}
                        </span>
                      </div>
                      <div className="font-mono text-[10px] text-slate-400 break-all rounded-lg bg-black/40 border border-white/8 p-2">
                        {activeSession.merkle_root}
                      </div>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => verifyReceiptMutation.mutate(activeSession.id)}
                          disabled={verifyReceiptMutation.isPending}
                          className="btn-press flex-1 rounded-full bg-emerald-500 hover:bg-emerald-400 text-black font-semibold px-3 py-1.5 text-xs inline-flex items-center justify-center gap-1.5"
                        >
                          {verifyReceiptMutation.isPending ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <FileCheck2 className="h-3.5 w-3.5" />
                          )}
                          Verify Proofs
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            void navigator.clipboard.writeText(
                              JSON.stringify(activeSession.receipt, null, 2),
                            );
                            setCopiedReceipt(true);
                            window.setTimeout(() => setCopiedReceipt(false), 1600);
                          }}
                          className="btn-press rounded-full border border-white/12 bg-white/5 px-3 py-1.5 text-xs text-slate-200 inline-flex items-center gap-1"
                        >
                          {copiedReceipt ? (
                            <Check className="h-3 w-3 text-emerald-400" />
                          ) : (
                            <Copy className="h-3 w-3" />
                          )}
                          JSON
                        </button>
                      </div>
                      {receiptVerification && (
                        <div className="space-y-1 pt-1 border-t border-white/10">
                          {receiptVerification.leaf_checks.map((lc) => (
                            <div
                              key={lc.index}
                              className="flex items-center justify-between text-[10px] font-mono text-slate-300"
                            >
                              <span className="truncate">
                                #{lc.index} {lc.action_name}
                              </span>
                              <span className={lc.valid ? "text-emerald-400" : "text-rose-400"}>
                                {lc.valid ? "OK" : "ERR"}
                              </span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  ) : (
                    <div className="rounded-2xl border border-dashed border-white/10 p-6 text-center space-y-2">
                      <Fingerprint className="h-6 w-6 mx-auto text-emerald-400/70" />
                      <p className="text-xs font-medium text-slate-200">No Merkle Receipt Yet</p>
                      <p className="text-[11px] text-slate-400 leading-relaxed">
                        Every completed mission seals its screenshots and coordinates into an immutable
                        SHA-256 proof.
                      </p>
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </dialog>
      {/* Safety Confirmation Overlay */}
      <AnimatePresence>
        {pendingConfirm && (
          <motion.div
            initial={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, transform: "scale(0.96)" }}
            animate={{ opacity: 1, transform: "scale(1)" }}
            exit={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, transform: "scale(0.96)" }}
            transition={{ duration: 0.18, ease: [0.23, 1, 0.32, 1] }}
            className="fixed inset-0 z-[200] bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
          >
            <div
              role="alertdialog"
              aria-label="Action confirmation required"
              className="max-w-md w-full rounded-2xl border border-amber-500/50 bg-[#0d1119] p-5 shadow-2xl space-y-3"
            >
              <div className="flex items-center gap-2 text-amber-400">
                <ShieldAlert className="h-5 w-5 shrink-0" />
                <h3 className="text-sm font-semibold">Action Confirmation Required</h3>
              </div>
              <p className="text-xs text-slate-200 leading-relaxed">{pendingConfirm.explanation}</p>
              <div className="rounded-xl border border-white/10 bg-white/5 px-3 py-2 font-mono text-[11px] text-slate-300">
                Action: <span className="text-amber-300">{pendingConfirm.step.action_name}</span>{" "}
                {pendingConfirm.step.actual_x !== null &&
                  `@ (${pendingConfirm.step.actual_x}, ${pendingConfirm.step.actual_y})`}
              </div>
              {confirmMutation.error && (
                <p role="alert" className="text-rose-300">
                  {confirmMutation.error.message}
                </p>
              )}
              <div className="flex items-center gap-2 pt-1">
                <button
                  type="button"
                  onClick={() =>
                    confirmMutation.mutate({ sessionId: pendingConfirm.sessionId, approve: true })
                  }
                  className="btn-press flex-1 rounded-full bg-emerald-500 hover:bg-emerald-400 px-3 py-2 text-xs font-semibold text-black inline-flex items-center justify-center gap-1.5"
                >
                  <Check className="h-3.5 w-3.5" />
                  Approve
                </button>
                <button
                  type="button"
                  onClick={() =>
                    confirmMutation.mutate({ sessionId: pendingConfirm.sessionId, approve: false })
                  }
                  className="btn-press flex-1 rounded-full border border-rose-500/50 bg-rose-500/15 hover:bg-rose-500 hover:text-white px-3 py-2 text-xs font-semibold text-rose-300 inline-flex items-center justify-center gap-1.5"
                >
                  <XCircle className="h-3.5 w-3.5" />
                  Reject
                </button>
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
      {/* App Packs & 400+ Apps Slide-Over Drawer */}
      <AppPacksDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        packs={packs}
        catalog={catalogQuery.data}
        catalogLoading={catalogQuery.isFetching}
        ready={online || webMode}
        busy={busy}
        onRefreshCatalog={() => void catalogQuery.refetch()}
        onRefreshPacks={() => void queryClient.invalidateQueries({ queryKey: ["skydive-app-packs"] })}
        onRunGoal={(g) => run(g)}
        onFillGoal={(g) => {
          setTab("Type Command");
          setGoal(g);
          setMode("act");
        }}
      />

      {/* Social Post Studio (Reddit, X, Instagram, LinkedIn & Auto Media) */}
      <SocialStudioModal
        open={socialOpen}
        onClose={() => setSocialOpen(false)}
        webMode={webMode}
        initialTopic={socialTopic}
      />

      {/* API Keys & Free Offline Engine Setup Modal */}
      <ApiKeySetupModal
        open={setupOpen}
        onClose={() => setSetupOpen(false)}
        setup={setupData}
        onSaved={() => {
          void queryClient.invalidateQueries({ queryKey: ["skydive-setup"] });
          void queryClient.invalidateQueries({ queryKey: ["skydive-status"] });
          if (!hosted) {
            void api.getOverlayHotkey().then((res) => {
              if (res?.configured) setGlobalHotkey(res.configured);
              else if (res?.hotkey) setGlobalHotkey(res.hotkey);
            }).catch(() => {});
          }
        }}
      />

      {/* Inline Floating Command & Compose Overlay (Ctrl+Space) */}
      <CommandOverlay
        open={overlayOpen}
        onClose={() => setOverlayOpen(false)}
        theme={theme}
        speedTier={speedTier}
        confirmWhatsApp={confirmWhatsApp}
        strictSafety={strictSafety}
        voiceLang={liveVoice.voiceLang}
        onSessionStarted={(session) => {
          setActiveSession(session);
          setActionError(null);
          setReceiptVerification(null);
          setLiveSteps([]);
          setFocusedStep(null);
          setRailTab("steps");
          attachEventStream(session.id);
          void queryClient.invalidateQueries({ queryKey: ["skydive-status"] });
        }}
        onWebCommandRun={(cmd, reply) => {
          setWebHistory((prev) => [{ text: cmd, reply }, ...prev].slice(0, 30));
        }}
        onOpenAppPacks={() => {
          setOverlayOpen(false);
          setDrawerOpen(true);
        }}
        onShowConnect={() => {
          setOverlayOpen(false);
          showDesktopInfo();
        }}
      />
    </div>
  );
}

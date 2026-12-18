import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  AlertTriangle,
  Camera,
  Check,
  ChevronRight,
  Copy,
  Crosshair,
  Eye,
  EyeOff,
  FileCheck2,
  Fingerprint,
  History,
  KeyRound,
  Layers,
  Loader2,
  Mic,
  MicOff,
  Monitor,
  MousePointerClick,
  Play,
  Radio,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Square,
  Volume2,
  XCircle,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { type LiveVoicePreset, useSkydiveLiveVoice } from "../../hooks/useSkydiveLiveVoice";
import { api } from "../../lib/api";
import type {
  SkydiveReceiptVerification,
  SkydiveSessionItem,
  SkydiveStepItem,
  UserProfile,
} from "../../lib/types";
import { ApiKeySetupModal } from "./ApiKeySetupModal";
import { AppPacksDrawer } from "./AppPacksDrawer";
import { CameraRpsArena } from "./CameraRpsArena";

interface SkydiveViewProps {
  user?: UserProfile | null;
  onRequestLogin?: () => void;
}

const STAGE_SHORTCUTS: Array<{ label: string; goal: string }> = [
  { label: "Calculator", goal: "Open Windows Calculator and compute 256 * 16 cleanly, then stop." },
  { label: "Screenshot", goal: "Take screenshot" },
  { label: "Fullscreen Video", goal: "Maximize the YouTube video" },
  { label: "WhatsApp Draft", goal: "Open WhatsApp Beta and open chat with Mom and send hello" },
];

const PHASE_BADGE: Record<string, string> = {
  act: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  guide: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  confirm: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  observe: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
  abort: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  complete: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
};

export function SkydiveView(_props: SkydiveViewProps) {
  const prefersReducedMotion = useReducedMotion();
  const queryClient = useQueryClient();

  const [goal, setGoal] = useState("Open Windows Calculator and compute 256 * 16 cleanly, then stop.");
  const [mode, setMode] = useState<"act" | "guide">("act");
  const [speedTier, setSpeedTier] = useState<"fast" | "precision" | "frontier">("fast");
  const [voicePreset, setVoicePreset] = useState<LiveVoicePreset>("Puck");
  const [maxSteps, setMaxSteps] = useState(8);
  const [verifyVault, setVerifyVault] = useState(false);
  const [strictSafety, setStrictSafety] = useState(true);
  const [showOverlay, setShowOverlay] = useState(true);
  const [autoMinimizeBrowser, setAutoMinimizeBrowser] = useState(false);
  const [liveFeedOn, setLiveFeedOn] = useState(true);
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
  const setupPromptedRef = useRef(false);
  const eventSourceRef = useRef<EventSource | null>(null);

  const statusQuery = useQuery({
    queryKey: ["skydive-status"],
    queryFn: api.getSkydiveStatus,
    refetchInterval: 2500,
  });

  const setupQuery = useQuery({
    queryKey: ["skydive-setup"],
    queryFn: api.getSkydiveSetup,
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

  // Immediately inform new users on first launch which API keys unlock Voice/Vision (unless configured)
  useEffect(() => {
    if (setupPromptedRef.current || !setupQuery.data) return;
    setupPromptedRef.current = true;
    const d = setupQuery.data;
    if (!d.gemini_configured && !d.groq_or_openai_configured && !d.ollama?.available) {
      setSetupOpen(true);
    }
  }, [setupQuery.data]);

  const attachEventStream = (sessionId: string) => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
    const es = new EventSource(`/api/skydive/sessions/${sessionId}/events`, {
      withCredentials: true,
    });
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
            prev ? { ...prev, status: evtName === "error" ? "error" : "aborted" } : prev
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
              : d.error || "Session ended.")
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
        notify_whatsapp: false,
        show_overlay: showOverlay,
        auto_minimize_browser: autoMinimizeBrowser,
      }),
    onMutate: () => {
      setActionError(null);
      setReceiptVerification(null);
      setPendingConfirm(null);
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
    mutationFn: (approve: boolean) => api.confirmWhatsAppDraft(approve),
    onSuccess: (res, approve) => {
      setActiveSession(res.session);
      if (res.session.steps) {
        setLiveSteps(res.session.steps);
        setFocusedStep(res.session.steps[res.session.steps.length - 1] ?? null);
      }
      setPhaseBanner(
        res.session.final_summary || (approve ? "WhatsApp draft sent." : "WhatsApp draft cleared.")
      );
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
          : prev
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
  const packs = packsQuery.data?.packs ?? [];
  const sessions = sessionsQuery.data?.sessions ?? [];
  const activeWhatsAppDraft = liveVoice.pendingDraft ?? statusData?.pending_whatsapp_draft ?? null;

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
    const steps = res.session.steps ?? [];
    setLiveSteps(steps);
    setFocusedStep(steps[steps.length - 1] ?? null);
    setRailTab("steps");
  };

  return (
    <div className="h-full overflow-y-auto px-2.5 sm:px-5 pb-24 pt-2">
      {/* Main Obsidian Telemetry Cockpit Frame */}
      <div className="max-w-7xl mx-auto rounded-[28px] border border-white/[0.08] bg-[#07090e] text-slate-100 shadow-[0_28px_80px_rgba(0,0,0,0.6)] overflow-hidden">
        {/* Compact 52px Single-Row Header */}
        <header className="px-4 sm:px-5 py-3 border-b border-white/[0.07] bg-[#0a0d14] flex flex-wrap items-center justify-between gap-2.5">
          <div className="flex items-center gap-3">
            <div className="h-8 w-8 rounded-xl bg-emerald-500/15 border border-emerald-500/35 flex items-center justify-center">
              <Crosshair className="h-4 w-4 text-emerald-400" />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-semibold tracking-tight text-white">WINDOWS SKYDIVE</span>
              <span className="rounded-full border border-white/10 bg-white/[0.04] px-2 py-0.5 font-mono text-[10px] text-slate-400 tabular-nums">
                v{statusData?.engine_version ?? "2.6"}
              </span>
              <span className="hidden sm:inline-flex items-center gap-1 rounded-full border border-white/8 bg-white/[0.03] px-2 py-0.5 font-mono text-[10px] text-slate-400 tabular-nums">
                <Monitor className="h-3 w-3 text-emerald-400" />
                {statusData ? `${statusData.screen_width}×${statusData.screen_height}` : "..."}
              </span>
              {statusData?.ollama?.available && (
                <span className="hidden md:inline-flex items-center gap-1 rounded-full border border-emerald-500/25 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                  OLLAMA LOCAL
                </span>
              )}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={() => setDrawerOpen(true)}
              className="btn-press inline-flex items-center gap-1.5 rounded-full border border-white/12 bg-white/[0.04] hover:border-emerald-500/45 px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors"
            >
              <Layers className="h-3.5 w-3.5 text-emerald-400" />
              <span>App Packs</span>
              <span className="font-mono text-[10px] text-slate-400 tabular-nums">({indexedAppsCount})</span>
            </button>

            <button
              type="button"
              onClick={() => setCameraRpsOpen((v) => !v)}
              className={`btn-press inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-colors ${
                cameraRpsOpen
                  ? "border-emerald-500 bg-emerald-500 text-black font-semibold"
                  : "border-white/12 bg-white/[0.04] hover:border-emerald-500/45 text-slate-200"
              }`}
            >
              <Camera className="h-3.5 w-3.5" />
              <span>Camera RPS</span>
            </button>

            <button
              type="button"
              onClick={() => setSetupOpen(true)}
              className={`btn-press inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-colors ${
                keysConfigured
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20"
                  : "border-amber-400/50 bg-amber-500/15 text-amber-300 hover:bg-amber-500/25"
              }`}
            >
              <KeyRound className="h-3.5 w-3.5" />
              <span>{keysConfigured ? "API Keys" : "Setup Keys"}</span>
            </button>

            <button
              type="button"
              onClick={() => abortMutation.mutate()}
              disabled={abortMutation.isPending}
              className="btn-press inline-flex items-center gap-1.5 rounded-full border border-rose-500/45 bg-rose-500/12 hover:bg-rose-500 hover:text-white px-3 py-1.5 text-xs font-semibold text-rose-300 transition-colors"
            >
              <Square className="h-3 w-3 fill-current" />
              <span>Stop</span>
            </button>
          </div>
        </header>

        {/* Subtle First-Run Key Callout when Gemini isn't configured yet */}
        {setupData && !setupData.gemini_configured && (
          <div className="px-5 py-2 border-b border-amber-500/20 bg-amber-500/[0.07] flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="text-amber-200/90">
              Add a free <strong>GEMINI_API_KEY</strong> (or enable local Ollama) to unlock Gemini 4 Live Voice &amp; Computer Use.
            </span>
            <button
              type="button"
              onClick={() => setSetupOpen(true)}
              className="btn-press rounded-full bg-amber-400 hover:bg-amber-300 text-black font-semibold px-3 py-0.5 text-[11px]"
            >
              Configure Keys
            </button>
          </div>
        )}

        {/* Main Workspace Split */}
        <div className="p-4 sm:p-5 grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
          {/* Left 8 Cols: Edge-to-Edge Live Desktop Stage + Raycast Command Dock */}
          <div className="lg:col-span-8 space-y-3.5">
            {/* Live Stage Header Bar */}
            <div className="flex items-center justify-between gap-2 px-1">
              <div className="flex items-center gap-2 min-w-0">
                <span
                  className={`h-2 w-2 rounded-full shrink-0 ${
                    isRunning
                      ? "bg-emerald-400"
                      : liveFeedOn
                      ? "bg-emerald-500/80"
                      : "bg-slate-600"
                  }`}
                />
                <span className="text-xs font-medium text-slate-200 truncate">
                  {phaseBanner || "Live Desktop Telemetry · Press ESC ×2 or flick corner to override"}
                </span>
              </div>
              <button
                type="button"
                onClick={() => {
                  setSnapshotNonce(Date.now());
                  setLiveFeedOn((v) => !v);
                }}
                className="btn-press shrink-0 rounded-full border border-white/10 bg-white/[0.04] hover:bg-white/[0.09] px-2.5 py-1 text-[10px] font-mono text-slate-300 inline-flex items-center gap-1"
              >
                {liveFeedOn ? <Eye className="h-3 w-3 text-emerald-400" /> : <EyeOff className="h-3 w-3" />}
                <span>{liveFeedOn ? "LIVE MJPEG" : "SNAPSHOT"}</span>
              </button>
            </div>

            {/* 16:9 Cinema Desktop Viewport */}
            <div className="relative w-full aspect-video rounded-2xl overflow-hidden border border-white/[0.09] bg-[#04050a] shadow-inner">
              <img
                src={
                  liveFeedOn
                    ? api.getSkydiveDesktopStreamUrl()
                    : focusedStep?.frame_url || api.getSkydiveSnapshotUrl(snapshotNonce)
                }
                alt="Live Windows Desktop Viewport"
                className="w-full h-full object-contain select-none"
              />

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

              {/* Safety Confirmation Overlay */}
              <AnimatePresence>
                {pendingConfirm && (
                  <motion.div
                    initial={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, transform: "scale(0.96)" }}
                    animate={{ opacity: 1, transform: "scale(1)" }}
                    exit={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, transform: "scale(0.96)" }}
                    transition={{ duration: 0.18, ease: [0.23, 1, 0.32, 1] }}
                    className="absolute inset-0 z-30 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
                  >
                    <div className="max-w-md w-full rounded-2xl border border-amber-500/50 bg-[#0d1119] p-5 shadow-2xl space-y-3">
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
            </div>

            {/* Interactive WhatsApp Draft Confirmation Strip */}
            {activeWhatsAppDraft && (
              <div className="rounded-2xl border border-amber-400/45 bg-amber-500/10 px-4 py-2.5 flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0 flex-1 space-y-0.5">
                  <div className="text-xs font-semibold text-amber-300 flex items-center gap-1.5">
                    <ShieldCheck className="h-4 w-4 shrink-0" />
                    <span>WhatsApp Draft for {activeWhatsAppDraft.recipient} (Not Sent Yet)</span>
                  </div>
                  <div className="text-xs text-slate-200 truncate">
                    “{activeWhatsAppDraft.message}” · Say &quot;confirm&quot; or click Confirm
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
                    Confirm &amp; Send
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

            {/* Camera RPS Showcase Panel */}
            <CameraRpsArena open={cameraRpsOpen} onClose={() => setCameraRpsOpen(false)} />

            {/* Raycast-Style Floating Bottom Command & Voice Dock */}
            <div className="rounded-2xl border border-white/[0.09] bg-[#0d1119] p-3.5 space-y-3 shadow-[0_14px_40px_rgba(0,0,0,0.4)]">
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (goal.trim() && !startMutation.isPending) {
                    startMutation.mutate(undefined);
                  }
                }}
                className="flex flex-col sm:flex-row gap-2"
              >
                <input
                  type="text"
                  value={goal}
                  onChange={(e) => setGoal(e.target.value)}
                  placeholder="Command Windows apps, click any button, or run an App Pack..."
                  className="flex-1 rounded-full border border-white/12 bg-[#07090e] px-4 py-2.5 text-sm text-white placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                />
                <button
                  type="submit"
                  disabled={startMutation.isPending || !goal.trim() || !statusData?.ready}
                  className="btn-press inline-flex items-center justify-center gap-2 rounded-full bg-emerald-500 hover:bg-emerald-400 disabled:opacity-45 px-5 py-2.5 text-xs font-semibold text-black shadow-[0_8px_24px_rgba(16,185,129,0.28)]"
                >
                  {startMutation.isPending ? (
                    <Loader2 className={`h-4 w-4 ${prefersReducedMotion ? "" : "animate-spin"}`} />
                  ) : (
                    <Play className="h-3.5 w-3.5 fill-current" />
                  )}
                  <span>{isRunning ? "Switch Task" : mode === "guide" ? "Spotlight" : "Execute"}</span>
                </button>
              </form>

              {/* Compact Unified Controls Row */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <div className="inline-flex rounded-full border border-white/10 bg-[#07090e] p-0.5">
                    <button
                      type="button"
                      onClick={() => setMode("act")}
                      className={`btn-press rounded-full px-2.5 py-1 text-[11px] font-medium inline-flex items-center gap-1 ${
                        mode === "act" ? "bg-emerald-500 text-black font-semibold" : "text-slate-400 hover:text-white"
                      }`}
                    >
                      <MousePointerClick className="h-3 w-3" />
                      Act
                    </button>
                    <button
                      type="button"
                      onClick={() => setMode("guide")}
                      className={`btn-press rounded-full px-2.5 py-1 text-[11px] font-medium inline-flex items-center gap-1 ${
                        mode === "guide" ? "bg-sky-400 text-black font-semibold" : "text-slate-400 hover:text-white"
                      }`}
                    >
                      <Eye className="h-3 w-3" />
                      Guide
                    </button>
                  </div>

                  <select
                    value={speedTier}
                    onChange={(e) => setSpeedTier(e.target.value as "fast" | "precision" | "frontier")}
                    aria-label="Model Speed Tier"
                    style={{ colorScheme: "dark" }}
                    className="rounded-full border border-white/10 bg-[#07090e] px-3 py-1 text-[11px] text-slate-300 focus:outline-none focus:border-emerald-500"
                  >
                    <option value="fast">Fast (Flash-Lite)</option>
                    <option value="precision">Precision (2.5 Flash)</option>
                    <option value="frontier">Frontier (Hydrogen)</option>
                  </select>

                  <button
                    type="button"
                    onClick={() => (liveVoice.connected ? liveVoice.disconnect() : void liveVoice.connect())}
                    className={`btn-press inline-flex items-center gap-1.5 rounded-full border px-3.5 py-1.5 text-[11px] font-semibold transition-all ${
                      liveVoice.connected
                        ? "border-emerald-500/60 bg-emerald-500/18 text-emerald-300"
                        : "border-emerald-400/65 bg-gradient-to-r from-emerald-500/25 to-sky-500/10 text-white shadow-[0_0_24px_rgba(16,185,129,0.18)] hover:border-emerald-300"
                    }`}
                  >
                    {liveVoice.connecting ? (
                      <Loader2 className={`h-3 w-3 ${prefersReducedMotion ? "" : "animate-spin"}`} />
                    ) : liveVoice.connected ? (
                      <Mic className="h-3 w-3 text-emerald-400" />
                    ) : (
                      <MicOff className="h-3 w-3 text-slate-400" />
                    )}
                    <span>{liveVoice.connected ? `Voice · ${voicePreset}` : "Voice Pilot"}</span>
                    {!liveVoice.connected && (
                      <span className="rounded-full bg-emerald-400 px-1.5 py-0.5 text-[8px] font-black tracking-wide text-black">
                        MAIN
                      </span>
                    )}
                  </button>

                  {!liveVoice.connected && (
                    <select
                      aria-label="Voice Persona"
                      value={voicePreset}
                      onChange={(e) => setVoicePreset(e.target.value as LiveVoicePreset)}
                      style={{ colorScheme: "dark" }}
                      className="rounded-full border border-white/10 bg-[#07090e] px-2.5 py-1 text-[10px] font-mono text-slate-400 focus:outline-none"
                    >
                      <option value="Puck">Puck</option>
                      <option value="Kore">Kore</option>
                      <option value="Aoede">Aoede</option>
                      <option value="Charon">Charon</option>
                      <option value="Fenrir">Fenrir</option>
                    </select>
                  )}
                </div>

                {/* Minimal 4-item Quick Launch Strip */}
                <div className="flex flex-wrap items-center gap-1">
                  {STAGE_SHORTCUTS.map((sc) => (
                    <button
                      key={sc.label}
                      type="button"
                      onClick={() => setGoal(sc.goal)}
                      className="btn-press rounded-full border border-white/8 bg-white/[0.03] hover:border-emerald-500/40 px-2.5 py-1 text-[10px] text-slate-400 hover:text-white transition-colors"
                    >
                      {sc.label}
                    </button>
                  ))}
                </div>
              </div>

              {/* Live Voice Active Conversation / Error Strip */}
              {(liveVoice.connected || liveVoice.error || liveVoice.busyMessage) && (
                <div className="rounded-xl border border-white/8 bg-black/40 p-2.5 space-y-2">
                  <div className="flex items-center justify-between gap-2 text-[11px] font-mono text-slate-400">
                    <span className="flex items-center gap-1.5 text-emerald-300">
                      <Radio className="h-3 w-3" />
                      {liveVoice.statusMessage || "Gemini 4 Live Voice Active"}
                    </span>
                    {liveVoice.speaking && (
                      <span className="inline-flex items-center gap-1 text-emerald-300">
                        <Volume2 className="h-3 w-3" /> SPEAKING
                      </span>
                    )}
                  </div>
                  {liveVoice.busyMessage && (
                    <div className="text-[11px] text-amber-300">{liveVoice.busyMessage}</div>
                  )}
                  {liveVoice.error && <div className="text-[11px] text-rose-400">{liveVoice.error}</div>}
                  {(liveVoice.conversationHistory.length > 0 || liveVoice.userTranscript || liveVoice.modelTranscript) && (
                    <div className="space-y-1 text-xs max-h-28 overflow-y-auto pr-1">
                      {liveVoice.conversationHistory.slice(-4).map((turn) => (
                        <div key={turn.id} className={turn.role === "user" ? "text-sky-300" : "text-emerald-300"}>
                          <span className="font-mono text-[10px] opacity-70 mr-1.5">
                            {turn.role === "user" ? "YOU:" : "AI:"}
                          </span>
                          {turn.text}
                        </div>
                      ))}
                      {liveVoice.userTranscript && (
                        <div className="text-sky-200">
                          <span className="font-mono text-[10px] opacity-70 mr-1.5">YOU:</span>
                          {liveVoice.userTranscript}
                        </div>
                      )}
                      {liveVoice.modelTranscript && liveVoice.speaking && (
                        <div className="text-emerald-200">
                          <span className="font-mono text-[10px] opacity-70 mr-1.5">AI:</span>
                          {liveVoice.modelTranscript}
                        </div>
                      )}
                    </div>
                  )}
                  {liveVoice.connected && (
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        if (voiceQuickPrompt.trim()) {
                          liveVoice.sendText(voiceQuickPrompt);
                          setVoiceQuickPrompt("");
                        }
                      }}
                      className="flex gap-2"
                    >
                      <input
                        type="text"
                        value={voiceQuickPrompt}
                        onChange={(e) => setVoiceQuickPrompt(e.target.value)}
                        placeholder="Whisper text command into live voice session..."
                        className="flex-1 rounded-full border border-white/10 bg-[#07090e] px-3 py-1.5 text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                      />
                      <button
                        type="submit"
                        className="btn-press rounded-full bg-white/10 hover:bg-emerald-500 hover:text-black px-3 py-1.5 text-xs font-medium text-white"
                      >
                        Steer
                      </button>
                    </form>
                  )}
                </div>
              )}

              {actionError && (
                <div className="rounded-xl border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-rose-300 flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4 shrink-0" />
                  <span>{actionError}</span>
                </div>
              )}
            </div>
          </div>

          {/* Right 4 Cols: Clean Visual Action Rail & Merkle Flight Recorder */}
          <div className="lg:col-span-4 rounded-2xl border border-white/[0.08] bg-[#0b0e16] p-4 space-y-3.5">
            <div className="flex items-center gap-1 rounded-full border border-white/10 bg-[#07090e] p-1">
              {(
                [
                  { id: "steps", label: `Steps (${liveSteps.length})`, icon: Sparkles },
                  { id: "receipt", label: "Receipt", icon: Fingerprint },
                  { id: "settings", label: "Controls", icon: History },
                ] as const
              ).map((t) => {
                const Icon = t.icon;
                const active = railTab === t.id;
                return (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => setRailTab(t.id)}
                    className={`btn-press flex-1 rounded-full px-2.5 py-1.5 text-[11px] font-medium inline-flex items-center justify-center gap-1.5 transition-colors ${
                      active ? "bg-emerald-500 text-black font-semibold" : "text-slate-400 hover:text-white"
                    }`}
                  >
                    <Icon className="h-3 w-3" />
                    <span>{t.label}</span>
                  </button>
                );
              })}
            </div>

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
                    <p className="text-xs font-medium text-slate-200">Telemetry Rail Ready</p>
                    <p className="text-[11px] text-slate-400 leading-relaxed">
                      Every desktop action, screen verification check, and SHA-256 Merkle frame streams here in real time.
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
                          <ChevronRight className={`h-2.5 w-2.5 transition-transform ${expanded ? "rotate-90" : ""}`} />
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
                        {receiptVerification ? (receiptVerification.valid ? "VERIFIED" : "FAILED") : "SEALED"}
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
                          void navigator.clipboard.writeText(JSON.stringify(activeSession.receipt, null, 2));
                          setCopiedReceipt(true);
                          window.setTimeout(() => setCopiedReceipt(false), 1600);
                        }}
                        className="btn-press rounded-full border border-white/12 bg-white/5 px-3 py-1.5 text-xs text-slate-200 inline-flex items-center gap-1"
                      >
                        {copiedReceipt ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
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
                            <span className="truncate">#{lc.index} {lc.action_name}</span>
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
                      Every completed mission seals its screenshots and coordinates into an immutable SHA-256 proof.
                    </p>
                  </div>
                )}
              </div>
            )}

            {railTab === "settings" && (
              <div className="space-y-2.5 max-h-[540px] overflow-y-auto pr-1 text-xs">
                {[
                  {
                    title: "Strict Safety Gate",
                    desc: "Require confirmation before payments, deletes, or external sends.",
                    val: strictSafety,
                    set: setStrictSafety,
                  },
                  {
                    title: "Desktop Target Reticle HUD",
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
                      checked={opt.val}
                      onChange={(e) => opt.set(e.target.checked)}
                      className="accent-emerald-500 h-4 w-4 shrink-0"
                    />
                  </label>
                ))}

                <div className="rounded-xl border border-white/8 bg-white/[0.025] p-3 flex items-center justify-between">
                  <span className="font-medium text-slate-100">Max VLM Turns</span>
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={maxSteps}
                    onChange={(e) => setMaxSteps(Math.max(1, Math.min(20, Number(e.target.value) || 8)))}
                    className="w-16 rounded-lg border border-white/12 bg-[#07090e] px-2 py-1 text-xs font-mono text-white text-center tabular-nums"
                  />
                </div>

                {sessions.length > 0 && (
                  <div className="pt-2 border-t border-white/8 space-y-1.5">
                    <div className="text-[10px] font-mono uppercase text-slate-400">Recent Flights</div>
                    {sessions.slice(0, 6).map((s) => (
                      <button
                        key={s.id}
                        type="button"
                        onClick={() => void loadHistoricalSession(s.id)}
                        className="w-full text-left rounded-xl border border-white/8 bg-white/[0.02] hover:border-emerald-500/40 px-3 py-2 space-y-0.5"
                      >
                        <div className="flex items-center justify-between text-[10px] font-mono text-slate-400">
                          <span>{s.mode.toUpperCase()} · {s.step_count} steps</span>
                          <span>{s.status}</span>
                        </div>
                        <div className="text-xs text-slate-200 truncate">{s.goal}</div>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* App Packs & 400+ Apps Slide-Over Drawer */}
      <AppPacksDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        packs={packs}
        catalog={catalogQuery.data}
        catalogLoading={catalogQuery.isFetching}
        ready={Boolean(statusData?.ready)}
        busy={startMutation.isPending}
        onRefreshCatalog={() => void catalogQuery.refetch()}
        onRefreshPacks={() => void queryClient.invalidateQueries({ queryKey: ["skydive-app-packs"] })}
        onRunGoal={(g) => {
          setGoal(g);
          setMode("act");
          startMutation.mutate({ goal: g, mode: "act" });
        }}
        onFillGoal={(g) => {
          setGoal(g);
          setMode("act");
        }}
      />

      {/* API Keys & Free Offline Engine Setup Modal */}
      <ApiKeySetupModal
        open={setupOpen}
        onClose={() => setSetupOpen(false)}
        setup={setupData}
        onSaved={() => {
          void queryClient.invalidateQueries({ queryKey: ["skydive-setup"] });
          void queryClient.invalidateQueries({ queryKey: ["skydive-status"] });
        }}
      />
    </div>
  );
}

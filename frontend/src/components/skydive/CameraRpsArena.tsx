import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  Camera,
  CameraOff,
  CheckCircle2,
  Cpu,
  Play,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../lib/api";
import type { CameraRpsPreviewResponse, CameraRpsResolveResponse } from "../../lib/types";

interface CameraRpsArenaProps {
  open: boolean;
  onClose: () => void;
}

const MOVE_EMOJI: Record<string, string> = {
  rock: "✊",
  paper: "✋",
  scissors: "✌️",
  moving: "👋",
  unclear: "📷",
};

const MOVE_LABEL: Record<string, string> = {
  rock: "ROCK",
  paper: "PAPER",
  scissors: "SCISSORS",
  moving: "MOVING",
  unclear: "SHOW HAND",
};

export function CameraRpsArena({ open, onClose }: CameraRpsArenaProps) {
  const prefersReducedMotion = useReducedMotion();
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const timerRef = useRef<number | null>(null);
  const previewBusyRef = useRef(false);

  const [camMode, setCamMode] = useState<"browser" | "bridge" | "none">("none");
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string>("");
  const [camError, setCamError] = useState<string | null>(null);

  const [phase, setPhase] = useState<"idle" | "countdown" | "analyzing" | "result">("idle");
  const [countdown, setCountdown] = useState<number>(3);
  const [commitHash, setCommitHash] = useState<string>("");
  const [result, setResult] = useState<CameraRpsResolveResponse | null>(null);
  const [livePreview, setLivePreview] = useState<CameraRpsPreviewResponse>({
    move: "unclear",
    emoji: "📷",
    confidence: 0,
    finger_count: 0,
    note: "Waiting for camera frame...",
  });
  const [score, setScore] = useState<{ you: number; ai: number; draws: number }>({
    you: 0,
    ai: 0,
    draws: 0,
  });

  const stopCamera = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (streamRef.current) {
      for (const track of streamRef.current.getTracks()) {
        track.stop();
      }
      streamRef.current = null;
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
    void api.releaseCameraRpsBridge().catch(() => undefined);
    setCamMode("none");
  }, []);

  const refreshDevices = useCallback(async () => {
    try {
      if (!navigator.mediaDevices?.enumerateDevices) return;
      const list = await navigator.mediaDevices.enumerateDevices();
      const cams = list.filter((d) => d.kind === "videoinput");
      setDevices(cams);
      if (cams.length > 0 && !selectedDeviceId) {
        setSelectedDeviceId(cams[0].deviceId);
      }
    } catch {
      // ignore enumeration failures
    }
  }, [selectedDeviceId]);

  const tryBrowserCamera = useCallback(
    async (explicitDeviceId?: string): Promise<boolean> => {
      if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
        return false;
      }
      const targetId = explicitDeviceId ?? selectedDeviceId;
      const constraintsList: MediaStreamConstraints[] = [
        ...(targetId
          ? [
              {
                video: {
                  deviceId: { exact: targetId },
                  width: { ideal: 640 },
                  height: { ideal: 480 },
                },
                audio: false,
              },
            ]
          : []),
        { video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" }, audio: false },
        { video: true, audio: false },
      ];

      let lastErr: unknown = null;
      for (const c of constraintsList) {
        try {
          const stream = await navigator.mediaDevices.getUserMedia(c);
          streamRef.current = stream;
          if (videoRef.current) {
            videoRef.current.srcObject = stream;
            await videoRef.current.play().catch(() => undefined);
          }
          setCamMode("browser");
          setCamError(null);
          void refreshDevices();
          return true;
        } catch (err) {
          lastErr = err;
        }
      }
      const msg = lastErr instanceof Error ? lastErr.message : "Browser camera access blocked or in use.";
      setCamError(`${msg} Switching to Windows Local Camera Bridge...`);
      return false;
    },
    [refreshDevices, selectedDeviceId]
  );

  const tryWindowsCameraBridge = useCallback(async (): Promise<boolean> => {
    try {
      const res = await fetch("/api/skydive/rps/cam-snapshot", { credentials: "include" });
      if (res.ok) {
        setCamMode("bridge");
        setCamError(null);
        return true;
      }
      const detail = await res.text().catch(() => "");
      setCamError(
        `No webcam could be opened (browser & Windows DirectShow reported busy or no camera: ${detail.slice(0, 120)}).`
      );
      setCamMode("none");
      return false;
    } catch {
      setCamError("Camera permission blocked in browser AND local OpenCV webcam bridge failed.");
      setCamMode("none");
      return false;
    }
  }, []);

  const startCamera = useCallback(
    async (preferBridge = false, explicitDeviceId?: string) => {
      stopCamera();
      setCamError(null);
      if (!preferBridge) {
        const okBrowser = await tryBrowserCamera(explicitDeviceId);
        if (okBrowser) return true;
      }
      return tryWindowsCameraBridge();
    },
    [stopCamera, tryBrowserCamera, tryWindowsCameraBridge]
  );

  useEffect(() => {
    if (open) {
      void startCamera();
    } else {
      stopCamera();
      setPhase("idle");
      setResult(null);
      setCommitHash("");
    }
    return () => {
      stopCamera();
    };
  }, [open, startCamera, stopCamera]);

  const captureFrameB64 = useCallback((maxWidth = 640): string | null => {
    if (camMode === "bridge") return "server_cam";
    const vid = videoRef.current;
    if (!vid || vid.videoWidth < 32 || vid.videoHeight < 32) return null;
    let canvas = canvasRef.current;
    if (!canvas) {
      canvas = document.createElement("canvas");
      canvasRef.current = canvas;
    }
    canvas.width = maxWidth;
    canvas.height = Math.max(90, Math.round((vid.videoHeight / Math.max(1, vid.videoWidth)) * maxWidth));
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    ctx.drawImage(vid, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/jpeg", 0.78);
  }, [camMode]);

  // Real-time interactive hand-gesture emoji feedback loop (~5 FPS, zero cloud API quota)
  useEffect(() => {
    if (!open || camMode === "none" || phase === "analyzing") return;
    const id = window.setInterval(() => {
      if (previewBusyRef.current) return;
      const sample = captureFrameB64(240);
      if (!sample) return;
      previewBusyRef.current = true;
      void api
        .previewCameraRps(sample)
        .then((res) => {
          setLivePreview(res);
        })
        .catch(() => undefined)
        .finally(() => {
          previewBusyRef.current = false;
        });
    }, 210);
    return () => window.clearInterval(id);
  }, [open, camMode, phase, captureFrameB64]);

  const speakShort = (text: string) => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
    try {
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(text);
      u.rate = 1.06;
      window.speechSynthesis.speak(u);
    } catch {
      // ignore speech synthesis failures
    }
  };

  const startRound = async () => {
    setCamError(null);
    if (camMode === "none") {
      const ok = await startCamera();
      if (!ok) return;
    }

    try {
      setResult(null);
      const committed = await api.commitCameraRps();
      setCommitHash(committed.commit_hash);
      setPhase("countdown");
      setCountdown(3);
      speakShort("Rock, Paper, Scissors, shoot!");

      let rem = 3;
      if (timerRef.current !== null) {
        window.clearInterval(timerRef.current);
      }
      timerRef.current = window.setInterval(() => {
        rem -= 1;
        if (rem > 0) {
          setCountdown(rem);
          return;
        }
        if (timerRef.current !== null) {
          window.clearInterval(timerRef.current);
          timerRef.current = null;
        }
        setCountdown(0);
        setPhase("analyzing");

        const b64 = captureFrameB64(640);
        if (!b64) {
          setCamError("Camera frame not ready — allow camera permission or click Windows Camera Fallback.");
          setPhase("idle");
          return;
        }

        void api
          .resolveCameraRps(committed.round_id, b64)
          .then((res) => {
            setResult(res);
            setPhase("result");
            if (res.verdict === "player_win") {
              setScore((s) => ({ ...s, you: s.you + 1 }));
            } else if (res.verdict === "ai_win") {
              setScore((s) => ({ ...s, ai: s.ai + 1 }));
            } else if (res.verdict === "draw") {
              setScore((s) => ({ ...s, draws: s.draws + 1 }));
            }
            speakShort(res.message);
          })
          .catch((err) => {
            setCamError(err instanceof Error ? err.message : "Failed to verify hand throw.");
            setPhase("idle");
          });
      }, 850);
    } catch (err) {
      setCamError(err instanceof Error ? err.message : "Could not initialize SHA-256 commitment.");
      setPhase("idle");
    }
  };

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          initial={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, transform: "translateY(8px) scale(0.985)" }}
          animate={{ opacity: 1, transform: "translateY(0px) scale(1)" }}
          exit={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, transform: "translateY(6px) scale(0.985)" }}
          transition={{ duration: 0.18, ease: [0.23, 1, 0.32, 1] }}
          className="rounded-2xl border border-emerald-500/30 bg-[#0b0f17] p-4 text-slate-100 space-y-3.5 shadow-[0_24px_60px_rgba(0,0,0,0.55)]"
        >
          {/* Header Row */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <div className="h-7 w-7 rounded-xl bg-emerald-500/15 border border-emerald-500/35 flex items-center justify-center">
                <Camera className="h-3.5 w-3.5 text-emerald-400" />
              </div>
              <div>
                <div className="flex items-center gap-2">
                  <span className="text-xs font-semibold tracking-tight text-white">
                    Live Camera Rock-Paper-Scissors
                  </span>
                  <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/35 bg-emerald-500/12 px-2 py-0.5 text-[10px] font-mono text-emerald-300">
                    <ShieldCheck className="h-3 w-3" />
                    SHA-256 ZERO-CHEAT
                  </span>
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-mono tabular-nums">
              <span className="rounded-full bg-white/[0.06] border border-white/10 px-2.5 py-0.5 text-sky-300">
                YOU {score.you}
              </span>
              <span className="rounded-full bg-white/[0.06] border border-white/10 px-2.5 py-0.5 text-emerald-300">
                AI {score.ai}
              </span>
              <span className="rounded-full bg-white/[0.06] border border-white/10 px-2.5 py-0.5 text-slate-400">
                TIE {score.draws}
              </span>
              <button
                type="button"
                onClick={onClose}
                aria-label="Close Camera Rock-Paper-Scissors"
                className="btn-press rounded-full p-1.5 text-slate-400 hover:bg-white/10 hover:text-white ml-1"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-12 gap-3.5 items-stretch">
            {/* Live Camera Feed + Instant Interactive Emoji Overlay */}
            <div className="md:col-span-6 relative aspect-[4/3] rounded-2xl overflow-hidden border border-white/10 bg-[#04050a]">
              {camMode === "bridge" ? (
                <img
                  src={api.getCameraRpsBridgeStreamUrl()}
                  alt="Windows OpenCV Webcam Feed"
                  className="w-full h-full object-cover scale-x-[-1]"
                />
              ) : (
                <video
                  ref={videoRef}
                  playsInline
                  muted
                  className="w-full h-full object-cover scale-x-[-1]"
                />
              )}

              {/* Live Motion Emoji Pill (mirrors hand pose instantly as you move!) */}
              {camMode !== "none" && (
                <motion.div
                  key={`${livePreview.move}-${livePreview.emoji}`}
                  initial={prefersReducedMotion ? { opacity: 0.9 } : { scale: 0.9, opacity: 0.85 }}
                  animate={{ scale: 1, opacity: 1 }}
                  transition={{ type: "spring", duration: 0.25, bounce: 0.25 }}
                  className="absolute top-2.5 left-2.5 z-10 inline-flex items-center gap-2 rounded-full border border-white/15 bg-black/75 backdrop-blur-md px-3 py-1.5 shadow-lg"
                >
                  <span className="text-xl leading-none" role="img" aria-label={livePreview.move}>
                    {livePreview.emoji || MOVE_EMOJI[livePreview.move]}
                  </span>
                  <div className="leading-tight">
                    <div className="text-[10px] font-mono font-semibold tracking-wider text-emerald-300">
                      LIVE · {MOVE_LABEL[livePreview.move] ?? "READY"}
                    </div>
                    <div className="text-[9px] text-slate-400 max-w-[130px] truncate">
                      {livePreview.note}
                    </div>
                  </div>
                </motion.div>
              )}

              {/* AI Opponent State Badge */}
              <div className="absolute top-2.5 right-2.5 z-10 inline-flex items-center gap-1.5 rounded-full border border-white/12 bg-black/75 backdrop-blur-md px-2.5 py-1 text-[11px] font-mono text-slate-200">
                <span className="text-base leading-none">
                  {phase === "result" && result ? MOVE_EMOJI[result.ai_move] : commitHash ? "🔒" : "🤖"}
                </span>
                <span>{phase === "result" && result ? result.ai_move.toUpperCase() : commitHash ? "HASH LOCKED" : "AI READY"}</span>
              </div>

              {camMode === "none" && (
                <div className="absolute inset-0 flex flex-col items-center justify-center gap-2.5 p-4 text-center">
                  <CameraOff className="h-7 w-7 text-slate-500" />
                  <p className="text-xs text-slate-300 max-w-xs">
                    {camError || "Camera permission required to play live."}
                  </p>
                  <div className="flex flex-wrap items-center justify-center gap-2">
                    <button
                      type="button"
                      onClick={() => void startCamera(false)}
                      className="btn-press rounded-full bg-emerald-500 hover:bg-emerald-400 text-black font-semibold px-3 py-1.5 text-[11px] inline-flex items-center gap-1"
                    >
                      <RefreshCw className="h-3 w-3" />
                      Retry Browser Cam
                    </button>
                    <button
                      type="button"
                      onClick={() => void startCamera(true)}
                      className="btn-press rounded-full border border-white/15 bg-white/8 hover:bg-white/15 text-slate-100 px-3 py-1.5 text-[11px] inline-flex items-center gap-1"
                    >
                      <Cpu className="h-3 w-3 text-emerald-400" />
                      Use Windows Cam Bridge
                    </button>
                  </div>
                </div>
              )}

              {phase === "countdown" && (
                <div className="absolute inset-0 bg-black/45 flex flex-col items-center justify-center gap-1">
                  <span className="text-6xl font-bold text-white tracking-tight tabular-nums drop-shadow-lg">
                    {countdown > 0 ? countdown : "SHOOT!"}
                  </span>
                  <span className="text-xs font-mono text-emerald-300">
                    Current hand: {livePreview.emoji} {MOVE_LABEL[livePreview.move]}
                  </span>
                </div>
              )}

              {phase === "analyzing" && (
                <div className="absolute inset-0 bg-black/60 flex items-center justify-center text-xs font-mono text-emerald-300">
                  VERIFYING HAND THROW (ZERO GUESSING)...
                </div>
              )}
            </div>

            {/* Right Info + Pre-Commit Proof + Controls */}
            <div className="md:col-span-6 flex flex-col justify-between gap-2.5 text-xs">
              <div className="space-y-2.5">
                {/* Camera Source & Device Picker */}
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/8 bg-white/[0.03] px-2.5 py-1.5">
                  <span className="text-[10px] font-mono text-slate-400 uppercase">
                    Source: {camMode === "bridge" ? "Windows OpenCV" : camMode === "browser" ? "Browser WebRTC" : "Offline"}
                  </span>
                  <div className="flex items-center gap-1.5">
                    {devices.length > 0 && camMode !== "bridge" && (
                      <select
                        value={selectedDeviceId}
                        onChange={(e) => {
                          setSelectedDeviceId(e.target.value);
                          void startCamera(false, e.target.value);
                        }}
                        aria-label="Camera Device"
                        style={{ colorScheme: "dark" }}
                        className="rounded-lg border border-white/12 bg-black/50 px-2 py-0.5 text-[10px] text-slate-200 max-w-[140px]"
                      >
                        {devices.map((d, i) => (
                          <option key={d.deviceId || i} value={d.deviceId}>
                            {d.label || `Camera ${i + 1}`}
                          </option>
                        ))}
                      </select>
                    )}
                    <button
                      type="button"
                      onClick={() => void startCamera(camMode !== "bridge")}
                      className="btn-press rounded-lg border border-white/12 bg-white/5 hover:bg-white/10 px-2 py-0.5 text-[10px] font-mono text-slate-300"
                    >
                      {camMode === "bridge" ? "Try Browser Cam" : "OpenCV Bridge"}
                    </button>
                  </div>
                </div>

                {commitHash && (
                  <div className="rounded-xl border border-emerald-500/25 bg-emerald-500/[0.06] px-2.5 py-2 space-y-0.5">
                    <div className="text-[10px] font-mono uppercase text-emerald-400">
                      Locked AI Move Commitment (Before Throw)
                    </div>
                    <div className="font-mono text-[10px] text-emerald-200/90 break-all">{commitHash}</div>
                  </div>
                )}

                {result ? (
                  <div className="rounded-xl border border-white/12 bg-white/[0.04] p-3 space-y-2">
                    <div className="flex items-center justify-around text-center py-1">
                      <div>
                        <div className="text-3xl leading-none">{MOVE_EMOJI[result.player_move] ?? "❓"}</div>
                        <div className="mt-1 text-[10px] font-mono text-sky-300">
                          YOU · {result.player_move.toUpperCase()}
                        </div>
                      </div>
                      <span className="text-xs font-mono text-slate-500">VS</span>
                      <div>
                        <div className="text-3xl leading-none">{MOVE_EMOJI[result.ai_move] ?? "🤖"}</div>
                        <div className="mt-1 text-[10px] font-mono text-emerald-300">
                          AI · {result.ai_move.toUpperCase()}
                        </div>
                      </div>
                    </div>
                    <p className="text-xs font-medium text-white text-center">{result.message}</p>
                    <div className="text-[10px] font-mono text-slate-400 space-y-0.5 border-t border-white/8 pt-1.5">
                      <div>
                        Confidence: {Math.round(result.confidence * 100)}% ({result.classifier})
                      </div>
                      {result.observation && <div>Judge: {result.observation}</div>}
                      {result.proof_valid && (
                        <div className="text-emerald-400 flex items-center gap-1 pt-0.5">
                          <CheckCircle2 className="h-3 w-3 shrink-0" />
                          Verified sha256(&quot;{result.ai_move}:{result.nonce.slice(0, 8)}…&quot;) == commit_hash
                        </div>
                      )}
                    </div>
                  </div>
                ) : (
                  <div className="rounded-xl border border-white/8 bg-white/[0.025] p-3 text-[11px] text-slate-300 leading-relaxed space-y-1.5">
                    <div className="flex items-center gap-1.5 text-emerald-300 font-medium">
                      <Sparkles className="h-3.5 w-3.5" />
                      <span>Real-Time Motion Tracking + Cryptographic Fairness</span>
                    </div>
                    <p>
                      Wave or hold <strong>✊ Rock</strong>, <strong>✋ Paper</strong>, or{" "}
                      <strong>✌️ Scissors</strong> — your live gesture emoji updates instantly as you move. Press{" "}
                      <em>Start Zero-Cheat Round</em> to hash &amp; lock AI&apos;s throw before you reveal.
                    </p>
                  </div>
                )}

                {camError && <div className="text-[11px] text-rose-400">{camError}</div>}
              </div>

              <button
                type="button"
                disabled={phase === "countdown" || phase === "analyzing"}
                onClick={() => void startRound()}
                className="btn-press w-full inline-flex items-center justify-center gap-2 rounded-full bg-emerald-500 hover:bg-emerald-400 disabled:opacity-50 px-4 py-2.5 text-xs font-semibold text-black shadow-[0_8px_24px_rgba(16,185,129,0.28)]"
              >
                {result ? <RefreshCw className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5 fill-current" />}
                <span>
                  {phase === "countdown"
                    ? `Throw in ${countdown}...`
                    : result
                    ? "Play Next Round"
                    : "Start Zero-Cheat Round"}
                </span>
              </button>
            </div>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

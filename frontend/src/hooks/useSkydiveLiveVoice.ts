import { useCallback, useEffect, useRef, useState } from "react";
import { connected, hosted } from "../hosting";
import { api } from "../lib/api";
import type { WhatsAppDraftItem } from "../lib/types";

export type LiveVoicePreset = "Puck" | "Kore" | "Aoede" | "Charon" | "Fenrir";

export interface LiveVoiceTurn {
  id: string;
  role: "user" | "assistant";
  text: string;
  status?: "completed" | "error" | "aborted";
  model?: string;
  latencyMs?: number | null;
}

function joinTranscriptChunks(prev: string, chunk: string): string {
  if (!prev) return chunk;
  if (!chunk) return prev;
  if (/\s$/.test(prev) || /^\s/.test(chunk)) return prev + chunk;
  if (/[.?!,;:]/.test(prev[prev.length - 1]) && /^[A-Za-z0-9]/.test(chunk[0])) {
    return `${prev} ${chunk}`;
  }
  if (/[a-z0-9]$/.test(prev) && /^[A-Z]/.test(chunk)) {
    return `${prev} ${chunk}`;
  }
  return prev + chunk;
}

interface UseSkydiveLiveVoiceOptions {
  speedTier?: "fast" | "precision" | "frontier";
  voicePreset?: LiveVoicePreset;
  isActRunning?: boolean;
  onSessionLaunched?: (payload: { session_id: string; goal: string; mode: "act" | "guide" }) => void;
  onAborted?: (reason: string) => void;
  onOpenCameraRps?: () => void;
}

const NON_COMMAND_REMARKS = new Set([
  "ok",
  "okay",
  "alright",
  "merci",
  "thanks",
  "thank you",
  "yes",
  "yeah",
  "yep",
  "no",
  "nope",
  "hi",
  "hello",
  "hey",
  "bye",
  "cool",
  "nice",
  "great",
  "good",
  "sure",
  "wait",
  "hold on",
  "one moment",
  "one second",
  "hmm",
  "uh",
  "um",
  "sorry",
  "pardon",
  "what",
  "why",
  "really",
  "do you want this one",
  "what do you see",
  "what is this",
  "can you hear me",
  "testing",
  "test",
]);

const EXPLICIT_DESKTOP_IMPERATIVE_RE =
  /\b(call|comment|post|message|visit|navigate|look\s+up|open|launch|start|run|type|write|ask|enter|input|paste|click|double[- ]?click|right[- ]?click|tap|press|hotkey|scroll|a little more|a bit more|minimize|maximize|restore|unmaximize|snap|split|resize|scale|zoom|shrink|enlarge|screenshot|capture|snip|shut\s*down|power\s*off|turn\s*off|restart|reboot|lock|sleep|close|dismiss|focus|switch\s+to|go\s+to|go\s+back|go\s+forward|browse|select|drag|move|point\s+(?:at|to)|spotlight|highlight|show\s+me|where\s+is|locate|find|compute|calculate|search|refresh|reload|reopen|new\s+tab|next\s+tab|previous\s+tab|last\s+tab|tab\s+[1-9]|address\s+bar|page\s*down|page\s*up|volume|mute|unmute|full\s*screen|bold|italicize|underline|copy|cut|undo|redo|delete|remove|clear|save|cancel\s+shut\s*down|confirm|send\s+(?:it|that|the\s+message)|yes\s+confirm|yes\s+send|go\s+ahead|follow|subscribe|remind|reminder|timer|rock\s+paper\s+scissors)\b/i;

const DIRECT_COMMAND = /^(?:(?:please|hey sky ?dive|can you|could you|would you|now|then|next|also)[, ]+)*(?:scroll|click|tap|play|watch|confirm|cancel|stop|abort|call|voice call|video call|send|search|find|open|close|dismiss|post|comment|message|draft|type|write|a little more|a bit more|in (?:chat ?gpt|perplexity|youtube|google|bing|duckduckgo|github|wikipedia|reddit|edge|chrome|firefox|brave|gemini|claude)|on (?:chat ?gpt|perplexity|youtube|google|bing|duckduckgo|github|wikipedia|reddit|edge|chrome|firefox|brave|gemini|claude))\b/i;

function isExplicitDesktopCommand(
  rawText: string,
  intent?: VoiceIntentResponse["intent"]
): boolean {
  const trimmed = rawText.trim();
  if (!trimmed) return false;
  if (intent?.kind === "browser" || intent?.kind === "mark_lviii") return true;
  if (DIRECT_COMMAND.test(trimmed)) return true;
  if (/^(?:chat\s*gpt|(?:google\s+)?gemini|x|twitter|git\s*hub|youtube|gmail|reddit|wikipedia|claude|perplexity)[.!?]?$/i.test(trimmed)) return true;
  if (intent?.kind === "empty" || intent?.kind === "query" || intent?.kind === "navigate") {
    return false;
  }

  const norm = trimmed
    .toLowerCase()
    .replace(/[.!?,;:"'`]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!norm || norm.length < 3 || NON_COMMAND_REMARKS.has(norm)) {
    return false;
  }

  const stripped = norm
    .replace(/^(?:hey\s+veritas|veritas|please|can\s+you|could\s+you|would\s+you)\s+/, "")
    .trim();
  if (!stripped || NON_COMMAND_REMARKS.has(stripped)) {
    return false;
  }

  const isQuestion =
    trimmed.endsWith("?") ||
    /^(?:do\s+you|did\s+you|are\s+you|is\s+it|is\s+there|what\s+is|what's|why|who|how\s+(?:are|is|do))\b/i.test(
      norm
    );
  const isGuideQuestion =
    /\b(where\s+is|show\s+me\s+where|point\s+(?:at|to)|spotlight|highlight|locate|find)\b/i.test(norm) ||
    /^(?:can|could|would)\s+you\s+(?:open|launch|start|type|write|click|double[- ]?click|press|close|minimize|maximize|show|spotlight)\b/i.test(
      norm
    );

  if (isQuestion && !isGuideQuestion) {
    return false;
  }

  return EXPLICIT_DESKTOP_IMPERATIVE_RE.test(stripped);
}

interface VoiceIntentResponse {
  transcript?: string;
  intent?: {
    kind?: string;
    action?: string | null;
    goal?: string | null;
    mode?: "act" | "guide" | null;
    query?: string | null;
  };
}

interface SpeechRecognitionInstance {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: SpeechRecognitionResultEvent) => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}

interface SpeechRecognitionResultEvent {
  resultIndex: number;
  results: {
    length: number;
    [index: number]: {
      isFinal: boolean;
      [altIndex: number]: { transcript: string };
    };
  };
}

export function getSpeechRecognitionCtor(): (new () => SpeechRecognitionInstance) | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as {
    SpeechRecognition?: new () => SpeechRecognitionInstance;
    webkitSpeechRecognition?: new () => SpeechRecognitionInstance;
  };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

export function formatSpeechErrorMessage(code?: string, lang?: string): string {
  switch ((code || "").toLowerCase()) {
    case "not-allowed":
      return "Microphone access was blocked. Allow microphone permission in your browser's address bar and try again.";
    case "service-not-allowed":
      return "Speech recognition is disabled in this browser. Open windows-skydive.vercel.app in Chrome or Edge, or press Windows + H.";
    case "network":
      return "This browser can't reach its speech service (common in embedded browsers, Brave, or offline mode). Use Chrome/Edge, type below, or press Windows + H.";
    case "audio-capture":
      return "No microphone detected. Check your microphone connection and Windows sound settings.";
    case "no-speech":
      return "No speech heard. Tap Dictate and speak closer to your microphone.";
    case "language-not-supported":
      return `Speech language "${lang || "default"}" isn't supported by this browser. Switch Speech language in Settings or press Windows + H.`;
    case "aborted":
      return "";
    default:
      return "Speech recognition isn't available in this browser. Open in Chrome/Edge, type below, or press Windows + H.";
  }
}

/** Dictation only edits a draft. It never enters the live command dispatcher. */
export function useCommandDictation(enabled: boolean, draft: string, write: (text: string) => void, lang?: string) {
  const recognizer = useRef<SpeechRecognitionInstance | null>(null);
  const recorderCleanup = useRef<(() => void) | null>(null);
  const recorderStop = useRef<(() => void) | null>(null);
  const [dictating, setDictating] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (!enabled) setDictating(false);
    return () => {
      const current = recognizer.current;
      recognizer.current = null;
      current?.abort();
      recorderCleanup.current?.();
      recorderCleanup.current = null;
      recorderStop.current = null;
    };
  }, [enabled]);

  async function startBackendWavDictation(prefix: string, browserFallbackMsg: string) {
    if (hosted && !connected()) {
      setNotice(browserFallbackMsg);
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      setNotice(browserFallbackMsg);
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
      const AudioCtx = getAudioContextCtor();
      const ctx = new AudioCtx();
      if (ctx.state === "suspended") await ctx.resume();
      const source = ctx.createMediaStreamSource(stream);
      const processor = ctx.createScriptProcessor(4096, 1, 1);
      const silentGain = ctx.createGain();
      silentGain.gain.value = 0;
      const chunks: Int16Array[] = [];
      let stopped = false;

      const teardown = () => {
        try { processor.onaudioprocess = null; processor.disconnect(); } catch { /* ignore */ }
        try { source.disconnect(); } catch { /* ignore */ }
        try { silentGain.disconnect(); } catch { /* ignore */ }
        for (const tr of stream.getTracks()) tr.stop();
        void ctx.close().catch(() => undefined);
      };

      const finish = async () => {
        if (stopped) return;
        stopped = true;
        window.clearTimeout(maxTimer);
        recorderCleanup.current = null;
        recorderStop.current = null;
        teardown();
        if (chunks.length < 2) {
          setDictating(false);
          setNotice("No speech captured. Tap Dictate and speak again.");
          return;
        }
        setNotice("Transcribing...");
        try {
          const wavBlob = encodeWavFromInt16Chunks(chunks, 16000);
          const data = await api.transcribeVoice(wavBlob);
          const transcript = (data.transcript || "").trim();
          if (transcript) {
            write([prefix, transcript].filter(Boolean).join(" ").slice(0, 1500));
            setNotice("Review or edit the text before running it.");
          } else {
            setNotice("No speech detected. Try speaking closer to your microphone.");
          }
        } catch (err) {
          const status = (err as { status?: number })?.status;
          if (status === 503) {
            setNotice(browserFallbackMsg);
          } else {
            setNotice("Voice transcription failed. Try Chrome/Edge, type below, or press Windows + H.");
          }
        } finally {
          setDictating(false);
        }
      };

      const maxTimer = window.setTimeout(() => { void finish(); }, 10000);
      processor.onaudioprocess = (e) => {
        if (stopped) return;
        const f32 = e.inputBuffer.getChannelData(0);
        const pcm16 = float32ToInt16Resampled(f32, ctx.sampleRate, 16000);
        if (chunks.length < 180) chunks.push(pcm16);
      };
      source.connect(processor);
      processor.connect(silentGain);
      silentGain.connect(ctx.destination);
      recorderCleanup.current = () => {
        if (stopped) return;
        stopped = true;
        window.clearTimeout(maxTimer);
        teardown();
      };
      recorderStop.current = () => { void finish(); };
      setDictating(true);
      setNotice("Recording via desktop voice fallback… Tap Stop when done.");
    } catch (err) {
      const name = (err as { name?: string })?.name || "";
      if (name === "NotAllowedError" || name === "PermissionDeniedError") {
        setNotice(formatSpeechErrorMessage("not-allowed"));
      } else if (name === "NotFoundError" || name === "DevicesNotFoundError") {
        setNotice(formatSpeechErrorMessage("audio-capture"));
      } else {
        setNotice(browserFallbackMsg);
      }
      setDictating(false);
    }
  }

  function startBrowserRecognition(prefix: string, targetLang: string, retriedFallbackLang: boolean) {
    const Ctor = getSpeechRecognitionCtor();
    const unsupportedMsg = "Your browser doesn't support built-in speech recognition. Use Chrome or Edge, or press Windows + H.";
    if (!Ctor) {
      void startBackendWavDictation(prefix, unsupportedMsg);
      return;
    }
    let capturedAny = false;
    try {
      const rec = new Ctor();
      recognizer.current = rec;
      rec.lang = targetLang;
      rec.continuous = false;
      rec.interimResults = true;
      rec.onresult = (event) => {
        if (recognizer.current !== rec) return;
        const parts = [prefix];
        let heard = "";
        for (let i = 0; i < event.results.length; i++) {
          const piece = event.results[i][0].transcript.trim();
          if (piece) heard += piece;
          parts.push(piece);
        }
        if (heard) capturedAny = true;
        write(parts.filter(Boolean).join(" ").slice(0, 1500));
      };
      rec.onerror = (ev) => {
        if (recognizer.current !== rec) return;
        const code = (ev?.error || "").toLowerCase();
        recognizer.current = null;
        if (code === "language-not-supported" && !retriedFallbackLang && targetLang.toLowerCase() !== "en-us") {
          startBrowserRecognition(prefix, "en-US", true);
          return;
        }
        if (code === "network" || code === "service-not-allowed") {
          setDictating(false);
          void startBackendWavDictation(prefix, formatSpeechErrorMessage(code, targetLang));
          return;
        }
        const msg = formatSpeechErrorMessage(code, targetLang);
        if (msg) setNotice(msg);
        setDictating(false);
      };
      rec.onend = () => {
        if (recognizer.current !== rec) return;
        recognizer.current = null;
        setDictating(false);
        setNotice(capturedAny ? "Review or edit the text before running it." : "No speech detected. Try again or type your command.");
      };
      setNotice("");
      rec.start();
      setDictating(true);
    } catch {
      recognizer.current = null;
      setDictating(false);
      void startBackendWavDictation(prefix, formatSpeechErrorMessage("service-not-allowed", targetLang));
    }
  }

  function toggleDictation() {
    if (!enabled) return;
    if (recorderStop.current) {
      recorderStop.current();
      return;
    }
    if (recognizer.current) {
      recognizer.current.stop();
      return;
    }
    const prefix = draft.trimEnd();
    const targetLang = lang && lang !== "auto" ? lang : (navigator.language || "en-IN");
    startBrowserRecognition(prefix, targetLang, false);
  }
  return { dictating, notice, toggleDictation };
}

function getAudioContextCtor(): typeof AudioContext {
  const w = window as unknown as {
    AudioContext?: typeof AudioContext;
    webkitAudioContext?: typeof AudioContext;
  };
  const Ctor = w.AudioContext ?? w.webkitAudioContext;
  if (!Ctor) {
    throw new Error("Web Audio API is not supported in this browser.");
  }
  return Ctor;
}

function float32ToInt16Resampled(input: Float32Array, fromRate: number, toRate = 16000): Int16Array {
  if (fromRate === toRate) {
    const out = new Int16Array(input.length);
    for (let i = 0; i < input.length; i++) {
      const s = Math.max(-1, Math.min(1, input[i]));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return out;
  }
  const ratio = fromRate / toRate;
  const newLen = Math.max(1, Math.floor(input.length / ratio));
  const out = new Int16Array(newLen);
  for (let i = 0; i < newLen; i++) {
    const pos = i * ratio;
    const idx = Math.floor(pos);
    const nextIdx = Math.min(input.length - 1, idx + 1);
    const frac = pos - idx;
    const interp = input[idx] * (1 - frac) + input[nextIdx] * frac;
    const s = Math.max(-1, Math.min(1, interp));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out;
}

function int16ToBase64(pcm: Int16Array): string {
  const bytes = new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength);
  let bin = "";
  const chunkSize = 0x4000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    bin += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(bin);
}

function base64ToFloat32(b64: string): Float32Array {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) {
    bytes[i] = bin.charCodeAt(i);
  }
  const view = new Int16Array(bytes.buffer);
  const f32 = new Float32Array(view.length);
  for (let i = 0; i < view.length; i++) {
    f32[i] = view[i] / 32768.0;
  }
  return f32;
}

function createPcm24kBuffer(ctx: AudioContext, samples: Float32Array): AudioBuffer {
  try {
    const buf = ctx.createBuffer(1, samples.length, 24000);
    buf.getChannelData(0).set(samples);
    return buf;
  } catch {
    const targetRate = ctx.sampleRate || 48000;
    const ratio = 24000 / targetRate;
    const newLen = Math.max(1, Math.floor(samples.length / ratio));
    const resampled = new Float32Array(newLen);
    for (let i = 0; i < newLen; i++) {
      const pos = i * ratio;
      const idx = Math.floor(pos);
      const nextIdx = Math.min(samples.length - 1, idx + 1);
      const frac = pos - idx;
      resampled[i] = samples[idx] * (1 - frac) + samples[nextIdx] * frac;
    }
    const buf = ctx.createBuffer(1, resampled.length, targetRate);
    buf.getChannelData(0).set(resampled);
    return buf;
  }
}

function encodeWavFromInt16Chunks(chunks: Int16Array[], sampleRate = 16000): Blob {
  let totalSamples = 0;
  for (const c of chunks) totalSamples += c.length;
  const dataByteLen = totalSamples * 2;
  const buffer = new ArrayBuffer(44 + dataByteLen);
  const view = new DataView(buffer);

  const writeAscii = (offset: number, str: string) => {
    for (let i = 0; i < str.length; i++) {
      view.setUint8(offset + i, str.charCodeAt(i));
    }
  };

  writeAscii(0, "RIFF");
  view.setUint32(4, 36 + dataByteLen, true);
  writeAscii(8, "WAVE");
  writeAscii(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeAscii(36, "data");
  view.setUint32(40, dataByteLen, true);

  let offset = 44;
  for (const chunk of chunks) {
    for (let i = 0; i < chunk.length; i++) {
      view.setInt16(offset, chunk[i], true);
      offset += 2;
    }
  }
  return new Blob([buffer], { type: "audio/wav" });
}

const WORKLET_CODE = `
class VeritasPcmCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._buf = new Float32Array(2048);
    this._idx = 0;
  }
  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0]) return true;
    const chan = input[0];
    for (let i = 0; i < chan.length; i++) {
      this._buf[this._idx++] = chan[i];
      if (this._idx >= this._buf.length) {
        this.port.postMessage(this._buf.slice(0));
        this._idx = 0;
      }
    }
    return true;
  }
}
registerProcessor("veritas-pcm-capture", VeritasPcmCaptureProcessor);
`;

let cachedWorkletBlobUrl: string | null = null;
function getWorkletBlobUrl(): string {
  if (!cachedWorkletBlobUrl) {
    const blob = new Blob([WORKLET_CODE], { type: "application/javascript" });
    cachedWorkletBlobUrl = URL.createObjectURL(blob);
  }
  return cachedWorkletBlobUrl;
}

export function useSkydiveLiveVoice(options: UseSkydiveLiveVoiceOptions = {}) {
  const { speedTier = "fast", voicePreset = "Puck", isActRunning = false, onSessionLaunched, onAborted, onOpenCameraRps } = options;
  const speedTierRef = useRef<"fast" | "precision" | "frontier">(speedTier);
  speedTierRef.current = speedTier;
  const voicePresetRef = useRef<LiveVoicePreset>(voicePreset);
  voicePresetRef.current = voicePreset;
  const isActRunningRef = useRef<boolean>(isActRunning);
  isActRunningRef.current = isActRunning;
  const onLaunchedRef = useRef(onSessionLaunched);
  const onAbortedRef = useRef(onAborted);
  const onOpenCameraRpsRef = useRef(onOpenCameraRps);
  onLaunchedRef.current = onSessionLaunched;
  onAbortedRef.current = onAborted;
  onOpenCameraRpsRef.current = onOpenCameraRps;

  const [connected, setConnected] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [voiceLang, setVoiceLangState] = useState<string>(() => {
    try { return localStorage.getItem("skydive.voiceLang") || "en-IN"; }
    catch { return "en-IN"; }
  });
  const voiceLangRef = useRef(voiceLang);
  voiceLangRef.current = voiceLang;
  const setVoiceLang = useCallback((next: string) => {
    voiceLangRef.current = next;
    setVoiceLangState(next);
    try { localStorage.setItem("skydive.voiceLang", next); } catch { /* session only */ }
  }, []);
  const [spokenReplies, setSpokenReplies] = useState(() => {
    try { return localStorage.getItem("skydive.spokenReplies") === "on"; }
    catch { return false; }
  });
  const spokenRef = useRef(spokenReplies);
  const [transportMode, setTransportMode] = useState<"idle" | "gemini-live" | "fallback">("idle");
  const [statusMessage, setStatusMessage] = useState<string>("");
  const [busyMessage, setBusyMessage] = useState<string | null>(null);
  const [userTranscript, setUserTranscript] = useState("");
  const [modelTranscript, setModelTranscript] = useState("");
  const [conversationHistory, setConversationHistory] = useState<LiveVoiceTurn[]>([]);
  const commandTurn = useRef(false);
  const recordCommand = useCallback(
    (
      id: string,
      goal: string,
      result: string,
      meta?: { status?: "completed" | "error" | "aborted"; model?: string; latencyMs?: number | null },
    ) => {
      setConversationHistory((previous) => {
        const idx = previous.findIndex((turn) => turn.id === id);
        if (idx >= 0) {
          const cur = previous[idx];
          if (
            cur.status === meta?.status &&
            cur.model === meta?.model &&
            cur.latencyMs === meta?.latencyMs &&
            cur.text === result
          ) {
            return previous;
          }
          const next = previous.slice();
          next[idx] = {
            ...cur,
            text: result,
            status: meta?.status ?? cur.status,
            model: meta?.model ?? cur.model,
            latencyMs: meta?.latencyMs ?? cur.latencyMs,
          };
          return next;
        }
        return [
          ...previous.slice(-18),
          { id: "goal-" + id, role: "user", text: goal },
          {
            id,
            role: "assistant",
            text: result,
            status: meta?.status,
            model: meta?.model,
            latencyMs: meta?.latencyMs,
          },
        ];
      });
    },
    [],
  );
  const [pendingDraft, setPendingDraft] = useState<WhatsAppDraftItem | null>(null);
  const [error, setError] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const liveReadyRef = useRef<boolean>(false);
  const fallbackModeRef = useRef<boolean>(false);
  const intentionalCloseRef = useRef<boolean>(false);
  const speakingRef = useRef<boolean>(false);
  const lastSpokeAtRef = useRef<number>(0);
  const handshakeTimerRef = useRef<number | null>(null);
  const transcriptClearTimerRef = useRef<number | null>(null);
  const busyClearTimerRef = useRef<number | null>(null);
  const userTurnDoneRef = useRef<boolean>(true);
  const modelTurnDoneRef = useRef<boolean>(true);
  const userTurnTextRef = useRef<string>("");
  const modelTurnTextRef = useRef<string>("");

  const micCtxRef = useRef<AudioContext | null>(null);
  const playCtxRef = useRef<AudioContext | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const procNodeRef = useRef<ScriptProcessorNode | null>(null);
  const workletNodeRef = useRef<AudioWorkletNode | null>(null);
  const workletUrlRef = useRef<string | null>(null);
  const nextPlayTimeRef = useRef<number>(0);
  const activeSourcesRef = useRef<AudioBufferSourceNode[]>([]);

  // Fallback voice recognition + VAD WAV capture state
  const recRef = useRef<SpeechRecognitionInstance | null>(null);
  const vadActiveRef = useRef<boolean>(false);
  const vadSpeechSeenRef = useRef<boolean>(false);
  const vadLastSpeechAtRef = useRef<number>(0);
  const vadStartedAtRef = useRef<number>(0);
  const vadPcmChunksRef = useRef<Int16Array[]>([]);
  const vadBusyRef = useRef<boolean>(false);
  const lastDispatchedGoalRef = useRef<{ key: string; at: number } | null>(null);

  const updateSpeakingState = useCallback((next: boolean) => {
    speakingRef.current = next;
    if (!next) {
      lastSpokeAtRef.current = performance.now();
    }
    setSpeaking(next);
  }, []);

  const showBusyNotice = useCallback((msg: string) => {
    setBusyMessage(msg);
    setStatusMessage(msg);
    if (busyClearTimerRef.current !== null) {
      window.clearTimeout(busyClearTimerRef.current);
    }
    busyClearTimerRef.current = window.setTimeout(() => {
      setBusyMessage(null);
      busyClearTimerRef.current = null;
    }, 6000);
  }, []);

  const clearTranscriptTimer = useCallback(() => {
    if (transcriptClearTimerRef.current !== null) {
      window.clearTimeout(transcriptClearTimerRef.current);
      transcriptClearTimerRef.current = null;
    }
  }, []);

  const speakShortConfirmation = useCallback(
    (text: string) => {
      if (!spokenRef.current || !("speechSynthesis" in window) || !text.trim()) return;
      try {
        window.speechSynthesis.cancel();
        const u = new SpeechSynthesisUtterance(text.slice(0, 220));
        u.rate = 1.04;
        u.onstart = () => updateSpeakingState(true);
        u.onend = () => updateSpeakingState(false);
        u.onerror = () => updateSpeakingState(false);
        updateSpeakingState(true);
        window.speechSynthesis.speak(u);
      } catch {
        updateSpeakingState(false);
      }
    },
    [updateSpeakingState]
  );

  const clearAudioQueue = useCallback(() => {
    for (const src of activeSourcesRef.current) {
      try {
        src.stop();
      } catch {
        // ignore stopped buffer source
      }
    }
    activeSourcesRef.current = [];
    if (playCtxRef.current) {
      nextPlayTimeRef.current = playCtxRef.current.currentTime;
    }
    updateSpeakingState(false);
  }, [updateSpeakingState]);

  const toggleReplies = useCallback(() => {
    const enabled = !spokenRef.current;
    spokenRef.current = enabled;
    setSpokenReplies(enabled);
    if (!enabled) {
      clearAudioQueue();
      window.speechSynthesis?.cancel();
      lastSpokeAtRef.current = 0;
    }
    try { localStorage.setItem("skydive.spokenReplies", enabled ? "on" : "off"); }
    catch { /* Keep the preference for this session. */ }
  }, [clearAudioQueue]);

  const executeFallbackCommand = useCallback(
    async (rawText: string, precomputedIntent?: VoiceIntentResponse["intent"]) => {
      const text = rawText.trim();
      if (!text) return;
      clearTranscriptTimer();
      setError(null);
      setUserTranscript(text.slice(-280));

      const direct = DIRECT_COMMAND.test(text);
      let intent = direct ? undefined : precomputedIntent;
      // Skip a redundant network lookup for unambiguous controls.
      if (!intent && !direct) {
        try {
          const res = await fetch("/api/skydive/voice/intent", {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ transcript: text, context: "skydive" }),
          });
          if (res.ok) {
            const data = (await res.json()) as VoiceIntentResponse;
            intent = data.intent;
          }
        } catch {
          // fallback to deterministic check below
        }
      }

      const low = text.toLowerCase();
      const isAbort =
        intent?.kind === "skydive_abort" ||
        /\b(abort|emergency stop|stop skydive|cancel skydive)\b/.test(low) ||
        ["stop", "abort", "halt"].includes(low.replace(/[.!?]+$/, "").trim());

      const cancel = /^cancel[.!?]*$/i.test(text);
      if (cancel && !isAbort) {
        try {
          const response = await fetch("/api/skydive/whatsapp-draft");
          if (response.ok && (await response.json()).draft) intent = { kind: "cancel", goal: "cancel draft" };
        } catch { /* fall back to stop */ }
      }
      if (isAbort || (cancel && intent?.kind !== "cancel")) {
        try {
          setBusyMessage(null);
          await api.abortSkydive();
          onAbortedRef.current?.("Aborted via Voice Pilot command");
          setStatusMessage("Emergency stop executed via Voice Pilot.");
          setModelTranscript("Emergency stop executed.");
          speakShortConfirmation("Emergency stop executed.");
        } catch (err) {
          setError(err instanceof Error ? err.message : "Failed to abort Skydive.");
        }
        return;
      }

      if (!isExplicitDesktopCommand(text, intent)) {
        setStatusMessage(
          `Ignored casual speech ("${text.slice(0, 56)}") — say an explicit command like "Scroll down", "Minimize", or "Open Calculator".`
        );
        return;
      }

      if (intentionalCloseRef.current) return;
      const hadRunning = isActRunningRef.current;
      const mode: "act" | "guide" =
        intent?.kind === "browser" ? "act" :
        intent?.mode === "guide" ||
        intent?.kind === "skydive_guide" ||
        /\b(point\s+(?:at|to)|spotlight|highlight|where is|show me where|without clicking|guide)\b/.test(low)
          ? "guide"
          : "act";
      const goal = (intent?.goal || text).trim();
      const dedupeKey = `${mode}:${goal.toLowerCase().replace(/\s+/g, " ")}`;
      const prevDispatch = lastDispatchedGoalRef.current;
      const nowMs = performance.now();
      const duplicateWindow = /^(?:scroll|click|tap|a little more|a bit more)\b/i.test(goal) ? 160 : 2400;
      if (prevDispatch && prevDispatch.key === dedupeKey && nowMs - prevDispatch.at < duplicateWindow) {
        return;
      }
      lastDispatchedGoalRef.current = { key: dedupeKey, at: nowMs };

      try {
        setBusyMessage(null);
        setStatusMessage(
          hadRunning
            ? `Switching directly to: ${goal}...`
            : `Executing Skydive (${mode.toUpperCase()})...`
        );
        setModelTranscript("");
        const res = await api.startSkydiveSession({
          goal,
          mode,
          max_steps: 8,
          speed_tier: speedTierRef.current,
          verify_against_vault: false,
          require_safety_confirmations: true,
          confirm_whatsapp: (() => {
            try { return localStorage.getItem("skydive.confirmWhatsApp") === "on"; }
            catch { return false; }
          })(),
          notify_whatsapp: false,
          show_overlay: true,
          auto_minimize_browser: false,
        });
        onLaunchedRef.current?.({
          session_id: res.session.id,
          goal,
          mode,
        });
        if (res.session.final_summary) speakShortConfirmation(res.session.final_summary);
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Failed to launch Skydive session.";
        setError(msg);
      }
    },
    [clearTranscriptTimer, showBusyNotice, speakShortConfirmation]
  );

  const startVadFallbackLoop = useCallback(() => {
    vadActiveRef.current = true;
    vadSpeechSeenRef.current = false;
    vadPcmChunksRef.current = [];
  }, []);

  const flushVadClip = useCallback(async () => {
    if (vadBusyRef.current) return;
    const chunks = vadPcmChunksRef.current;
    vadPcmChunksRef.current = [];
    vadSpeechSeenRef.current = false;
    if (chunks.length < 4) return;

    vadBusyRef.current = true;
    try {
      const wavBlob = encodeWavFromInt16Chunks(chunks, 16000);
      const data = await api.transcribeVoice(wavBlob) as VoiceIntentResponse;
      const transcript = (data.transcript || "").trim();
      if (transcript && vadActiveRef.current && !intentionalCloseRef.current) {
        await executeFallbackCommand(transcript, data.intent);
      }
    } catch (err) {
      const status = (err as { status?: number })?.status;
      if (status === 503) {
        setError("Browser speech recognition unavailable. Configure Gemini, Groq, or OpenAI, or use typed commands.");
      } else if (status && status >= 400) {
        setError("Unable to transcribe voice. Try again or use typed commands.");
      }
    } finally {
      vadBusyRef.current = false;
    }
  }, [executeFallbackCommand]);

  const startFallbackRecognizer = useCallback(
    (reason: string) => {
      if (fallbackModeRef.current || intentionalCloseRef.current) return;
      fallbackModeRef.current = true;
      liveReadyRef.current = false;
      setConnecting(false);
      setConnected(true);
      setTransportMode("fallback");
      setError(null);
      setBusyMessage(null);
      setStatusMessage(
        `Fallback Voice Pilot active (${reason}). Say an explicit command (e.g. "Open Calculator", "Spotlight settings", "Stop") or use Steer.`
      );

      const Ctor = getSpeechRecognitionCtor();
      if (!Ctor) {
        startVadFallbackLoop();
        return;
      }

      try {
        const rec = new Ctor();
        rec.lang = voiceLangRef.current === "auto" ? (navigator.language || "en-IN") : voiceLangRef.current;
        rec.continuous = true;
        rec.interimResults = true;
        recRef.current = rec;

        rec.onresult = (event) => {
          if (speakingRef.current || performance.now() - lastSpokeAtRef.current < 450) {
            return;
          }
          let interim = "";
          let finalTxt = "";
          for (let i = event.resultIndex; i < event.results.length; i++) {
            const res = event.results[i];
            const txt = res[0]?.transcript ?? "";
            if (res.isFinal) finalTxt += ` ${txt}`;
            else interim += ` ${txt}`;
          }
          if (interim.trim()) {
            clearTranscriptTimer();
            setUserTranscript(interim.trim().slice(-280));
          }
          if (finalTxt.trim()) {
            void executeFallbackCommand(finalTxt.trim());
          }
        };

        rec.onerror = (ev) => {
          const code = ev?.error || "";
          if (
            code === "network" ||
            code === "service-not-allowed" ||
            code === "language-not-supported" ||
            code === "audio-capture" ||
            (code === "aborted" && !intentionalCloseRef.current)
          ) {
            try {
              rec.abort();
            } catch {
              // ignore
            }
            recRef.current = null;
            startVadFallbackLoop();
          }
        };

        rec.onend = () => {
          if (fallbackModeRef.current && !intentionalCloseRef.current && recRef.current === rec && !vadActiveRef.current) {
            try {
              rec.start();
            } catch {
              startVadFallbackLoop();
            }
          }
        };

        rec.start();
      } catch {
        startVadFallbackLoop();
      }
    },
    [clearTranscriptTimer, executeFallbackCommand, startVadFallbackLoop]
  );

  const cleanupConnection = useCallback(
    (preserveError: boolean) => {
      intentionalCloseRef.current = true;
      fallbackModeRef.current = false;
      liveReadyRef.current = false;
      vadActiveRef.current = false;
      vadSpeechSeenRef.current = false;
      vadPcmChunksRef.current = [];
      userTurnDoneRef.current = true;
      modelTurnDoneRef.current = true;
      userTurnTextRef.current = "";
      modelTurnTextRef.current = "";
      commandTurn.current = false;

      if (handshakeTimerRef.current !== null) {
        window.clearTimeout(handshakeTimerRef.current);
        handshakeTimerRef.current = null;
      }
      clearTranscriptTimer();
      if (busyClearTimerRef.current !== null) {
        window.clearTimeout(busyClearTimerRef.current);
        busyClearTimerRef.current = null;
      }

      if (typeof window !== "undefined" && "speechSynthesis" in window) {
        try {
          window.speechSynthesis.cancel();
        } catch {
          // ignore
        }
      }

      if (recRef.current) {
        try {
          recRef.current.abort();
        } catch {
          // ignore
        }
        recRef.current = null;
      }

      clearAudioQueue();

      if (workletNodeRef.current) {
        try {
          workletNodeRef.current.port.onmessage = null;
          workletNodeRef.current.disconnect();
        } catch {
          // ignore
        }
        workletNodeRef.current = null;
      }
      if (workletUrlRef.current && workletUrlRef.current !== cachedWorkletBlobUrl) {
        URL.revokeObjectURL(workletUrlRef.current);
      }
      workletUrlRef.current = null;

      if (procNodeRef.current) {
        try {
          procNodeRef.current.onaudioprocess = null;
          procNodeRef.current.disconnect();
        } catch {
          // ignore
        }
        procNodeRef.current = null;
      }
      if (mediaStreamRef.current) {
        for (const tr of mediaStreamRef.current.getTracks()) {
          tr.stop();
        }
        mediaStreamRef.current = null;
      }
      if (micCtxRef.current) {
        void micCtxRef.current.close().catch(() => undefined);
        micCtxRef.current = null;
      }
      if (playCtxRef.current) {
        void playCtxRef.current.close().catch(() => undefined);
        playCtxRef.current = null;
      }
      if (wsRef.current) {
        try {
          if (wsRef.current.readyState === WebSocket.OPEN) {
            wsRef.current.send(JSON.stringify({ type: "stop" }));
          }
          wsRef.current.close();
        } catch {
          // ignore
        }
        wsRef.current = null;
      }
      setConnected(false);
      setConnecting(false);
      setTransportMode("idle");
      setBusyMessage(null);
      setStatusMessage("");
      setUserTranscript("");
      setModelTranscript("");
      setPendingDraft(null);
      if (!preserveError) {
        setError(null);
      }
      updateSpeakingState(false);
    },
    [clearAudioQueue, clearTranscriptTimer, updateSpeakingState]
  );

  const disconnect = useCallback(() => {
    cleanupConnection(false);
  }, [cleanupConnection]);

  useEffect(() => () => cleanupConnection(false), [cleanupConnection]);

  const schedulePcmPlayback = useCallback(
    (b64: string) => {
      if (!spokenRef.current) return;
      const AudioCtx = getAudioContextCtor();
      if (!playCtxRef.current) {
        playCtxRef.current = new AudioCtx();
        nextPlayTimeRef.current = playCtxRef.current.currentTime;
      }
      const ctx = playCtxRef.current;
      if (ctx.state === "suspended") {
        void ctx.resume().catch(() => undefined);
      }
      const samples = base64ToFloat32(b64);
      const buffer = createPcm24kBuffer(ctx, samples);

      const src = ctx.createBufferSource();
      src.buffer = buffer;
      src.connect(ctx.destination);

      const now = ctx.currentTime;
      const startAt = Math.max(now + 0.01, nextPlayTimeRef.current);
      nextPlayTimeRef.current = startAt + buffer.duration;
      activeSourcesRef.current.push(src);
      updateSpeakingState(true);

      src.onended = () => {
        activeSourcesRef.current = activeSourcesRef.current.filter((s) => s !== src);
        if (activeSourcesRef.current.length === 0) {
          updateSpeakingState(false);
        }
      };
      src.start(startAt);
    },
    [updateSpeakingState]
  );

  const connect = useCallback(async () => {
    if (connected || connecting) return;
    intentionalCloseRef.current = false;
    fallbackModeRef.current = false;
    liveReadyRef.current = false;
    vadActiveRef.current = false;
    userTurnDoneRef.current = true;
    modelTurnDoneRef.current = true;
    clearTranscriptTimer();

    setError(null);
    setBusyMessage(null);
    setStatusMessage("Connecting to Gemini 4 Live Voice...");
    setConnecting(true);
    setTransportMode("idle");
    setUserTranscript("");
    setModelTranscript("");

    try {
      // Open WebSocket IMMEDIATELY in parallel with getUserMedia() so there is no serial waterfall
      const ws = new WebSocket(api.getSkydiveLiveWsUrl(speedTierRef.current, voicePresetRef.current));
      wsRef.current = ws;

      handshakeTimerRef.current = window.setTimeout(() => {
        if (!liveReadyRef.current && !intentionalCloseRef.current && !fallbackModeRef.current) {
          try {
            ws.close();
          } catch {
            // ignore
          }
          startFallbackRecognizer("Gemini Live slow — switched to fast local mic");
        }
      }, 4000);

      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(String(ev.data)) as {
            type: string;
            data?: string;
            text?: string;
            message?: string;
            session_id?: string;
            goal?: string;
            mode?: "act" | "guide";
            reason?: string;
            draft?: WhatsAppDraftItem | null;
            fallback_recommended?: boolean;
          };
          if (msg.type === "connected") {
            if (handshakeTimerRef.current !== null) {
              window.clearTimeout(handshakeTimerRef.current);
              handshakeTimerRef.current = null;
            }
            liveReadyRef.current = true;
            setError(null);
            setBusyMessage(null);
            setConnected(true);
            setConnecting(false);
            setTransportMode("gemini-live");
            setStatusMessage(`Live voice connected (${voicePresetRef.current}) — talk interactively or give commands.`);
          } else if (msg.type === "whatsapp_draft_pending" && msg.draft) {
            setPendingDraft(msg.draft);
          } else if (msg.type === "whatsapp_draft_cleared") {
            setPendingDraft(null);
          } else if (msg.type === "open_camera_rps") {
            onOpenCameraRpsRef.current?.();
          } else if (msg.type === "status" && msg.message) {
            setStatusMessage(msg.message);
          } else if (msg.type === "audio" && msg.data) {
            schedulePcmPlayback(msg.data);
          } else if (msg.type === "user_transcript" && msg.text) {
            clearTranscriptTimer();
            const chunk = msg.text;
            const startsFresh = userTurnDoneRef.current;
            userTurnDoneRef.current = false;
            const nextU = (startsFresh ? chunk : joinTranscriptChunks(userTurnTextRef.current, chunk)).slice(-1500);
            if (startsFresh) setModelTranscript("");
            userTurnTextRef.current = nextU;
            setUserTranscript(nextU);
          } else if (msg.type === "model_transcript" && msg.text) {
            const chunk = msg.text;
            const startsFresh = modelTurnDoneRef.current;
            modelTurnDoneRef.current = false;
            const nextM = (startsFresh ? chunk : joinTranscriptChunks(modelTurnTextRef.current, chunk)).slice(-8000);
            modelTurnTextRef.current = nextM;
            if (!commandTurn.current) setModelTranscript(nextM);
          } else if (msg.type === "turn_complete") {
            userTurnDoneRef.current = true;
            modelTurnDoneRef.current = true;
            const finishedU = userTurnTextRef.current.trim();
            const finishedM = modelTurnTextRef.current.trim();
            userTurnTextRef.current = "";
            modelTurnTextRef.current = "";
            if (!commandTurn.current && (finishedU || finishedM)) {
              const nowTs = Date.now();
              const additions: LiveVoiceTurn[] = [];
              if (finishedU) additions.push({ id: `u-${nowTs}`, role: "user", text: finishedU });
              if (finishedM) additions.push({ id: `a-${nowTs + 1}`, role: "assistant", text: finishedM });
              setConversationHistory((prev) => [...prev.slice(-(20 - additions.length)), ...additions]);
            }
            commandTurn.current = false;
            clearTranscriptTimer();
            transcriptClearTimerRef.current = window.setTimeout(() => {
              setUserTranscript("");
              transcriptClearTimerRef.current = null;
            }, 6500);
          } else if (msg.type === "interrupted") {
            modelTurnDoneRef.current = true;
            clearAudioQueue();
          } else if (msg.type === "skydive_busy") {
            setStatusMessage(msg.message || "Switching to latest command...");
          } else if (msg.type === "skydive_launched" && msg.session_id && msg.goal) {
            commandTurn.current = true;
            setModelTranscript("");
            setError(null);
            setBusyMessage(null);
            setStatusMessage(`Launched ${msg.mode === "guide" ? "Guide" : "Act"}: ${msg.goal}`);
            onLaunchedRef.current?.({
              session_id: msg.session_id,
              goal: msg.goal,
              mode: msg.mode === "guide" ? "guide" : "act",
            });
          } else if (msg.type === "aborted") {
            setError(null);
            setBusyMessage(null);
            setStatusMessage(msg.reason || "Aborted by voice command");
            onAbortedRef.current?.(msg.reason || "Aborted by voice command");
          } else if (msg.type === "error") {
            if (handshakeTimerRef.current !== null) {
              window.clearTimeout(handshakeTimerRef.current);
              handshakeTimerRef.current = null;
            }
            liveReadyRef.current = false;
            if (msg.fallback_recommended !== false && !intentionalCloseRef.current) {
              startFallbackRecognizer(msg.message || "Gemini Live WS unavailable");
            } else {
              setError(msg.message || "Gemini Live Voice session error.");
              cleanupConnection(true);
            }
          }
        } catch {
          // ignore malformed event
        }
      };

      ws.onerror = () => {
        if (!intentionalCloseRef.current && !fallbackModeRef.current) {
          startFallbackRecognizer("WebSocket connection error");
        }
      };

      ws.onclose = () => {
        liveReadyRef.current = false;
        if (handshakeTimerRef.current !== null) {
          window.clearTimeout(handshakeTimerRef.current);
          handshakeTimerRef.current = null;
        }
        if (intentionalCloseRef.current) {
          setConnected(false);
          setConnecting(false);
          return;
        }
        if (!fallbackModeRef.current) {
          startFallbackRecognizer("Live WS closed");
        }
      };

      // Initialize microphone + AudioContext + cached AudioWorklet in parallel with WS handshake
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
      });
      if (intentionalCloseRef.current) {
        for (const tr of stream.getTracks()) tr.stop();
        return;
      }
      mediaStreamRef.current = stream;

      // Use native device sampleRate (never force 16000Hz which throws on Windows Realtek/Bluetooth drivers)
      const AudioCtx = getAudioContextCtor();
      const micCtx = new AudioCtx();
      micCtxRef.current = micCtx;
      if (micCtx.state === "suspended") {
        void micCtx.resume().catch(() => undefined);
      }

      const handleMicFloat32 = (f32: Float32Array) => {
        const activeWs = wsRef.current;
        const pcm16 = float32ToInt16Resampled(f32, micCtx.sampleRate, 16000);

        if (liveReadyRef.current && activeWs && activeWs.readyState === WebSocket.OPEN) {
          activeWs.send(JSON.stringify({ type: "audio", data: int16ToBase64(pcm16) }));
          return;
        }

        if (fallbackModeRef.current && vadActiveRef.current && !vadBusyRef.current) {
          if (speakingRef.current || performance.now() - lastSpokeAtRef.current < 450) {
            return;
          }
          let sumSq = 0;
          for (let i = 0; i < f32.length; i++) sumSq += f32[i] * f32[i];
          const rms = Math.sqrt(sumSq / Math.max(1, f32.length));
          const now = performance.now();

          if (rms > 0.01) {
            if (!vadSpeechSeenRef.current) {
              vadSpeechSeenRef.current = true;
              vadStartedAtRef.current = now;
              clearTranscriptTimer();
              setUserTranscript("Listening...");
            }
            vadLastSpeechAtRef.current = now;
            if (vadPcmChunksRef.current.length < 180) {
              vadPcmChunksRef.current.push(pcm16);
            }
          } else if (vadSpeechSeenRef.current) {
            if (vadPcmChunksRef.current.length < 180) {
              vadPcmChunksRef.current.push(pcm16);
            }
            if (now - vadLastSpeechAtRef.current > 1150 || now - vadStartedAtRef.current > 10000) {
              void flushVadClip();
            }
          }
        }
      };

      const source = micCtx.createMediaStreamSource(stream);
      const silentGain = micCtx.createGain();
      silentGain.gain.value = 0;

      let workletAttached = false;
      if (typeof AudioWorkletNode !== "undefined" && micCtx.audioWorklet) {
        try {
          const blobUrl = getWorkletBlobUrl();
          workletUrlRef.current = blobUrl;
          await micCtx.audioWorklet.addModule(blobUrl);
          if (intentionalCloseRef.current) return;
          const workletNode = new AudioWorkletNode(micCtx, "veritas-pcm-capture");
          workletNode.port.onmessage = (ev) => {
            if (ev.data instanceof Float32Array) {
              handleMicFloat32(ev.data);
            }
          };
          source.connect(workletNode);
          workletNode.connect(silentGain);
          silentGain.connect(micCtx.destination);
          workletNodeRef.current = workletNode;
          workletAttached = true;
        } catch {
          workletAttached = false;
        }
      }

      if (!workletAttached) {
        const processor = micCtx.createScriptProcessor(4096, 1, 1);
        procNodeRef.current = processor;
        processor.onaudioprocess = (e) => {
          handleMicFloat32(e.inputBuffer.getChannelData(0));
        };
        source.connect(processor);
        processor.connect(silentGain);
        silentGain.connect(micCtx.destination);
      }

      if (!liveReadyRef.current && !fallbackModeRef.current && !intentionalCloseRef.current) {
        setStatusMessage("Mic ready — finalizing voice connection...");
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Microphone permission required for Live Voice Pilot.";
      setError(msg);
      cleanupConnection(true);
    }
  }, [
    cleanupConnection,
    clearAudioQueue,
    clearTranscriptTimer,
    connected,
    connecting,
    flushVadClip,
    schedulePcmPlayback,
    showBusyNotice,
    startFallbackRecognizer,
  ]);

  const sendText = useCallback(
    (text: string) => {
      const trimmed = text.trim();
      if (!trimmed) return;
      setError(null);
      setBusyMessage(null);
      if (DIRECT_COMMAND.test(trimmed)) {
        void executeFallbackCommand(trimmed);
        return;
      }
      if (wsRef.current?.readyState === WebSocket.OPEN && liveReadyRef.current) {
        modelTurnDoneRef.current = true;
        userTurnTextRef.current = trimmed;
        setUserTranscript(trimmed);
        setModelTranscript("");
        wsRef.current.send(JSON.stringify({ type: "text", text: trimmed }));
        return;
      }
      if (fallbackModeRef.current || connected) {
        void executeFallbackCommand(trimmed);
      }
    },
    [connected, executeFallbackCommand]
  );

  return {
    connected,
    connecting,
    speaking,
    spokenReplies,
    toggleReplies,
    voiceLang,
    setVoiceLang,
    transportMode,
    statusMessage,
    busyMessage,
    userTranscript,
    modelTranscript,
    conversationHistory,
    recordCommand,
    speakShortConfirmation,
    pendingDraft,
    error,
    connect,
    disconnect,
    sendText,
  };
}

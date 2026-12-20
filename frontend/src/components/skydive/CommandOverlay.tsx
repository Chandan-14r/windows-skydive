import {
  Check,
  Copy,
  CornerDownLeft,
  GripHorizontal,
  Loader2,
  Lock,
  Mic,
  RefreshCw,
  SendHorizontal,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Square,
  Terminal,
  Wand2,
  X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { connected, hosted } from "../../hosting";
import { useCommandDictation } from "../../hooks/useSkydiveLiveVoice";
import { api } from "../../lib/api";
import {
  buildLocalShowcaseDraft,
  buildWriteAnywherePayload,
  classifyOverlayKeyDown,
  computeOverlayDesiredHeight,
  findSelectedOverlayField,
  formatTargetContextSummary,
  getOverlayCapabilities,
  resolveOverlayEnvironment,
  validateWriteTarget,
  type OverlayInteractionMode,
} from "../../lib/overlayState";
import type {
  AiProviderChoice,
  ComposeMode,
  ComposeTone,
  OverlayContextResponse,
  SkydiveSessionItem,
  WhatsAppDraftItem,
} from "../../lib/types";
import { webAction } from "../../lib/webCommands";

export interface CommandOverlayProps {
  standalone?: boolean;
  open?: boolean;
  onClose?: () => void;
  theme?: "dark" | "light";
  speedTier?: "fast" | "precision" | "frontier";
  confirmWhatsApp?: boolean;
  strictSafety?: boolean;
  voiceLang?: string;
  onSessionStarted?: (session: SkydiveSessionItem) => void;
  onWebCommandRun?: (command: string, reply: string) => void;
  onOpenAppPacks?: () => void;
  onShowConnect?: () => void;
}

const COMPOSE_MODES: Array<{ value: ComposeMode; label: string }> = [
  { value: "compose", label: "Write" },
  { value: "rewrite", label: "Rewrite" },
  { value: "answer", label: "Reply" },
  { value: "summarize", label: "Summarize" },
];

const COMPOSE_TONES: Array<{ value: ComposeTone; label: string }> = [
  { value: "neutral", label: "Neutral" },
  { value: "concise", label: "Concise" },
  { value: "professional", label: "Professional" },
  { value: "friendly", label: "Friendly" },
];

const PROVIDERS: Array<{ value: AiProviderChoice; label: string }> = [
  { value: "auto", label: "Auto (Local first)" },
  { value: "ollama", label: "Ollama" },
  { value: "openai_compat", label: "OpenAI / Open-Source" },
  { value: "gemini", label: "Gemini" },
];

export function CommandOverlay({
  standalone = false,
  open = false,
  onClose,
  theme: propTheme,
  speedTier = "fast",
  confirmWhatsApp = false,
  strictSafety = true,
  voiceLang = "en-IN",
  onSessionStarted,
  onWebCommandRun,
  onOpenAppPacks,
  onShowConnect,
}: CommandOverlayProps) {
  const isVisible = standalone || open;
  const env = resolveOverlayEnvironment(hosted, connected());
  const caps = getOverlayCapabilities(env);

  const [resolvedTheme] = useState<"dark" | "light">(() => {
    if (propTheme) return propTheme;
    try {
      return localStorage.getItem("skydive.theme") === "light" ? "light" : "dark";
    } catch {
      return "dark";
    }
  });
  const theme = propTheme ?? resolvedTheme;

  const [interactionMode, setInteractionMode] = useState<OverlayInteractionMode>("command");
  const [commandExecMode, setCommandExecMode] = useState<"act" | "guide">("act");
  const [composeKind, setComposeKind] = useState<ComposeMode>("compose");
  const [composeTone, setComposeTone] = useState<ComposeTone>("neutral");
  const [composeProvider, setComposeProvider] = useState<AiProviderChoice>("auto");
  const [showContextInput, setShowContextInput] = useState(false);
  const [contextText, setContextText] = useState("");

  const [input, setInput] = useState("");
  const [selectedFieldId, setSelectedFieldId] = useState("cursor");
  const [overlayContext, setOverlayContext] = useState<OverlayContextResponse | null>(null);
  const [refreshingCtx, setRefreshingCtx] = useState(false);

  const [busy, setBusy] = useState(false);
  const [inserting, setInserting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null);

  const [draftText, setDraftText] = useState("");
  const [draftMeta, setDraftMeta] = useState<{ provider: string; model: string; latencyMs: number } | null>(null);
  const [copied, setCopied] = useState(false);
  const [commandResult, setCommandResult] = useState<{ title: string; detail: string } | null>(null);
  const [pendingDraft, setPendingDraft] = useState<WhatsAppDraftItem | null>(null);
  const [confirmingDraft, setConfirmingDraft] = useState(false);

  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const lastHeightRef = useRef<number>(0);

  const { dictating, notice: dictationNotice, toggleDictation } = useCommandDictation(
    isVisible,
    input,
    setInput,
    voiceLang,
  );

  const focusInput = useCallback(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.focus({ preventScroll: true });
    const len = el.value.length;
    try {
      el.setSelectionRange(len, len);
    } catch {
      // ignore selection error on hidden/non-focusable states
    }
  }, []);

  const refreshContext = useCallback(
    async (forceRefresh = false) => {
      if (!caps.canFetchContext) return;
      setRefreshingCtx(true);
      try {
        const ctx = await api.getOverlayContext(forceRefresh);
        setOverlayContext(ctx);
        setSelectedFieldId((prev) => {
          if (prev === "cursor") return prev;
          const exists = ctx.target?.text_fields?.some((f) => f.field_id === prev);
          return exists ? prev : "cursor";
        });
      } catch {
        // Keep last known context silently when background server is starting
      } finally {
        setRefreshingCtx(false);
      }
    },
    [caps.canFetchContext],
  );

  const handleDismiss = useCallback(async () => {
    if (standalone) {
      if (!hosted) {
        try {
          await api.hideOverlay(true);
        } catch {
          // ignore if standalone browser tab without PyWebView
        }
      }
      return;
    }
    onClose?.();
  }, [standalone, onClose]);

  useEffect(() => {
    if (!isVisible) return;
    focusInput();
    void refreshContext(!standalone);
  }, [isVisible, standalone, focusInput, refreshContext]);

  useEffect(() => {
    if (!standalone) return;
    const onShown = () => {
      void refreshContext(false);
      requestAnimationFrame(() => focusInput());
    };
    const onFocus = () => {
      void refreshContext(false);
      requestAnimationFrame(() => focusInput());
    };
    const onVisibility = () => {
      if (!document.hidden) {
        void refreshContext(false);
        requestAnimationFrame(() => focusInput());
      }
    };
    window.addEventListener("skydive:overlay-shown", onShown);
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener("skydive:overlay-shown", onShown);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [standalone, refreshContext, focusInput]);

  useEffect(() => {
    if (!isVisible) return;
    const onWindowKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented) {
        e.preventDefault();
        void handleDismiss();
      }
    };
    window.addEventListener("keydown", onWindowKeyDown);
    return () => window.removeEventListener("keydown", onWindowKeyDown);
  }, [isVisible, handleDismiss]);

  useEffect(() => {
    if (!standalone || hosted) return;
    const desired = computeOverlayDesiredHeight({
      hasDraftCard: Boolean(draftText || draftMeta),
      hasCommandResult: Boolean(commandResult),
      hasError: Boolean(errorMsg),
      hasPendingDraft: Boolean(pendingDraft),
      composeMode: interactionMode === "compose",
      expandedContext: showContextInput,
    });
    const measured = panelRef.current ? Math.min(560, Math.max(desired, panelRef.current.scrollHeight + 4)) : desired;
    if (Math.abs(measured - lastHeightRef.current) >= 8) {
      lastHeightRef.current = measured;
      void api.resizeOverlay(680, measured).catch(() => {});
    }
  }, [
    standalone,
    draftText,
    draftMeta,
    commandResult,
    errorMsg,
    pendingDraft,
    interactionMode,
    showContextInput,
  ]);

  if (!isVisible) return null;

  const target = overlayContext?.target ?? null;
  const targetSummary = formatTargetContextSummary(target, env);
  const selectedField = findSelectedOverlayField(target, selectedFieldId);
  const textFields = target?.text_fields ?? [];

  const handleCompose = async () => {
    const trimmed = input.trim();
    if (!trimmed) return;
    setErrorMsg(null);
    setNoticeMsg(null);
    setCommandResult(null);

    if (env === "connected") {
      setNoticeMsg(caps.localOnlyGuidance);
      return;
    }

    if (env === "web") {
      const localDraft = buildLocalShowcaseDraft(trimmed, composeKind, composeTone, contextText);
      setDraftText(localDraft);
      setDraftMeta({ provider: "web-preview", model: "local-template", latencyMs: 0 });
      setNoticeMsg("Web preview draft ready. Copy it or connect your PC to insert across Windows apps.");
      return;
    }

    setBusy(true);
    try {
      const res = await api.composeText({
        prompt: trimmed,
        mode: composeKind,
        tone: composeTone,
        target_hwnd: target?.hwnd || undefined,
        target_title: target?.title || undefined,
        context_text: contextText.trim() || undefined,
        provider: composeProvider,
      });
      if (!res.ok) {
        setErrorMsg(res.error || `Compose failed (${res.error_code || "provider_error"}).`);
        return;
      }
      setDraftText(res.text);
      setDraftMeta({
        provider: res.provider || composeProvider,
        model: res.model || "default",
        latencyMs: res.latency_ms ?? 0,
      });
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to compose text.");
    } finally {
      setBusy(false);
    }
  };

  const handleRunCommand = async () => {
    const trimmed = input.trim();
    if (!trimmed) return;
    setErrorMsg(null);
    setNoticeMsg(null);
    setDraftText("");
    setDraftMeta(null);

    if (env === "web") {
      const action = webAction(trimmed);
      let reply = action.reply;
      if (commandExecMode === "guide") {
        reply = "Guide · " + reply;
      } else if (action.url) {
        const next = window.open("about:blank", "_blank");
        if (next) {
          next.opener = null;
          next.location.replace(action.url);
          reply = "Opened " + new URL(action.url).hostname + " in a new tab.";
        } else {
          reply = "Pop-up blocked by browser. Allow pop-ups for Skydive and try again.";
        }
      } else if (action.packs) {
        onOpenAppPacks?.();
      } else if (action.desktop) {
        setNoticeMsg(caps.localOnlyGuidance);
      }
      setCommandResult({ title: trimmed, detail: reply });
      onWebCommandRun?.(trimmed, reply);
      setInput("");
      return;
    }

    setBusy(true);
    try {
      if (standalone && !hosted) {
        try {
          await api.hideOverlay(true);
        } catch {
          // ignore if running in standalone browser tab
        }
      }
      const res = await api.startSkydiveSession({
        goal: trimmed,
        mode: commandExecMode,
        max_steps: 8,
        speed_tier: speedTier,
        verify_against_vault: false,
        require_safety_confirmations: strictSafety,
        confirm_whatsapp: hosted ? true : confirmWhatsApp,
        notify_whatsapp: false,
        show_overlay: true,
        auto_minimize_browser: false,
      });
      onSessionStarted?.(res.session);
      setCommandResult({
        title: trimmed,
        detail: res.session.final_summary || `Started ${commandExecMode.toUpperCase()} session (#${res.session.id.slice(0, 8)}).`,
      });
      setInput("");
      if (!standalone && res.session.status === "running") {
        onClose?.();
      }
    } catch (err) {
      if (standalone && !hosted) {
        await api.showOverlay().catch(() => {});
      }
      setErrorMsg(err instanceof Error ? err.message : "Failed to run command.");
    } finally {
      setBusy(false);
    }
  };

  const handleSubmit = () => {
    if (busy || dictating) return;
    if (interactionMode === "compose") {
      void handleCompose();
    } else {
      void handleRunCommand();
    }
  };

  const handleInsert = async () => {
    if (inserting || !caps.canInsertDesktop) return;
    const validation = validateWriteTarget(draftText, target, selectedFieldId);
    if (!validation.ok) {
      setErrorMsg(validation.reason);
      return;
    }
    setInserting(true);
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const payload = buildWriteAnywherePayload({
        text: draftText,
        selectedFieldId,
        target,
        confirmWhatsApp,
        requireSafetyConfirmations: strictSafety,
      });
      const res = await api.writeAnywhere(payload);
      if (res.pending_draft || res.requires_confirmation) {
        if (res.pending_draft) setPendingDraft(res.pending_draft);
        setNoticeMsg(res.reason || "Safety confirmation required before sending.");
        return;
      }
      if (res.safety_blocked || res.ambiguous || !res.inserted) {
        setErrorMsg(res.reason || res.error || res.warning || "Could not insert text into target window.");
        return;
      }
      setNoticeMsg(
        res.warning
          ? res.warning
          : `Inserted into ${res.target_title || targetSummary.appLabel} (${res.method || payload.mode}).`,
      );
      if (standalone && !hosted) {
        await api.hideOverlay(true).catch(() => {});
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Write-Anywhere insertion failed.");
    } finally {
      setInserting(false);
    }
  };

  const handleConfirmPendingDraft = async (approve: boolean) => {
    if (!pendingDraft || confirmingDraft) return;
    setConfirmingDraft(true);
    setErrorMsg(null);
    try {
      const res = await api.confirmWhatsAppDraft(approve, pendingDraft.id);
      setPendingDraft(res.pending_whatsapp_draft ?? null);
      setNoticeMsg(res.session.final_summary || (approve ? "Confirmed and sent." : "Draft cancelled."));
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Confirmation failed.");
    } finally {
      setConfirmingDraft(false);
    }
  };

  const handleCopyDraft = async () => {
    if (!draftText) return;
    try {
      await navigator.clipboard.writeText(draftText);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1400);
    } catch {
      setErrorMsg("Clipboard access denied. Select the draft text and copy manually.");
    }
  };

  const handleTextareaKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    const action = classifyOverlayKeyDown(
      {
        key: e.key,
        ctrlKey: e.ctrlKey,
        metaKey: e.metaKey,
        shiftKey: e.shiftKey,
        altKey: e.altKey,
        isComposing: e.nativeEvent.isComposing,
      },
      {
        hasInput: Boolean(input.trim()),
        hasDraft: Boolean(draftText.trim()),
        dictating,
        canInsert: caps.canInsertDesktop,
      },
    );
    if (action === "dismiss") {
      e.preventDefault();
      void handleDismiss();
    } else if (action === "insert") {
      e.preventDefault();
      void handleInsert();
    } else if (action === "submit") {
      e.preventDefault();
      handleSubmit();
    }
  };

  const surface = (
    <div
      ref={panelRef}
      data-theme={theme}
      role={standalone ? "main" : "dialog"}
      aria-modal={standalone ? undefined : true}
      aria-label="Skydive Command and Compose Overlay"
      className={standalone ? "sd-overlay-panel sd-overlay-panel--standalone" : "sd-overlay-panel"}
      onClick={(e) => e.stopPropagation()}
    >
      {/* Top Context Strip */}
      <div className="sd-overlay-header">
        <div className={`sd-overlay-drag ${standalone ? "pywebview-drag-region" : ""}`}>
          {standalone && <GripHorizontal className="sd-overlay-grip" aria-hidden="true" />}
          <span className="sd-overlay-app-pill" title={`${targetSummary.appLabel} (${targetSummary.processLabel})`}>
            <span className={`sd-overlay-dot ${targetSummary.hasCaret ? "is-caret" : ""}`} aria-hidden="true" />
            <span className="sd-overlay-app-name">{targetSummary.appLabel}</span>
            <span className="sd-overlay-proc">{targetSummary.processLabel}</span>
          </span>
          {targetSummary.hasCaret && (
            <span className="sd-overlay-badge sd-overlay-badge--ok">Caret ready</span>
          )}
          {targetSummary.protectedLabel && (
            <span className="sd-overlay-badge sd-overlay-badge--warn">
              <ShieldCheck className="h-3 w-3" aria-hidden="true" />
              {targetSummary.protectedLabel}
            </span>
          )}
        </div>

        <div className="sd-overlay-controls sd-no-drag">
          {caps.canFetchContext && (
            <>
              <select
                aria-label="Target field"
                value={selectedFieldId}
                onChange={(e) => setSelectedFieldId(e.target.value)}
                className="sd-overlay-select"
              >
                <option value="cursor">Focused cursor</option>
                {textFields.map((f) => (
                  <option key={f.field_id} value={f.field_id} disabled={Boolean(f.is_password)}>
                    {f.is_password
                      ? `Password: ${f.name || f.control_type} (protected)`
                      : `${f.name || f.control_type} (${f.control_type})`}
                  </option>
                ))}
              </select>
              <button
                type="button"
                onClick={() => void refreshContext(true)}
                disabled={refreshingCtx}
                aria-label="Refresh target window context"
                title="Refresh target window context"
                className="sd-overlay-icon-btn sd-overlay-btn"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${refreshingCtx ? "animate-spin" : ""}`} />
              </button>
            </>
          )}

          <div className="sd-overlay-segmented" role="group" aria-label="Overlay mode">
            <button
              type="button"
              aria-pressed={interactionMode === "command"}
              onClick={() => {
                setInteractionMode("command");
                focusInput();
              }}
              className="sd-overlay-seg-btn sd-overlay-btn"
            >
              <Terminal className="h-3.5 w-3.5" aria-hidden="true" />
              Command
            </button>
            <button
              type="button"
              aria-pressed={interactionMode === "compose"}
              onClick={() => {
                setInteractionMode("compose");
                focusInput();
              }}
              className="sd-overlay-seg-btn sd-overlay-btn"
            >
              <Wand2 className="h-3.5 w-3.5" aria-hidden="true" />
              Compose
            </button>
          </div>

          <button
            type="button"
            onClick={() => void handleDismiss()}
            aria-label="Close overlay"
            title="Dismiss (Esc)"
            className="sd-overlay-icon-btn sd-overlay-btn"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Mode Sub-bar (Command Act/Guide OR Compose Mode/Tone/Provider) */}
      <div className="sd-overlay-subbar">
        {interactionMode === "command" ? (
          <div className="sd-overlay-subbar-row">
            <div className="sd-overlay-pill-group" role="group" aria-label="Execution mode">
              <button
                type="button"
                aria-pressed={commandExecMode === "act"}
                onClick={() => setCommandExecMode("act")}
                className="sd-overlay-chip sd-overlay-btn"
              >
                Act
              </button>
              <button
                type="button"
                aria-pressed={commandExecMode === "guide"}
                onClick={() => setCommandExecMode("guide")}
                className="sd-overlay-chip sd-overlay-btn"
              >
                Guide
              </button>
            </div>
            <span className="sd-overlay-hint-inline">
              Silent typed input · zero microphone needed
              {overlayContext?.hotkey && overlayContext.hotkey !== "none"
                ? ` · Global ${overlayContext.hotkey.toUpperCase()}`
                : ""}
            </span>
          </div>
        ) : (
          <div className="sd-overlay-subbar-row">
            <select
              aria-label="Compose task"
              value={composeKind}
              onChange={(e) => setComposeKind(e.target.value as ComposeMode)}
              className="sd-overlay-select"
            >
              {COMPOSE_MODES.map((m) => (
                <option key={m.value} value={m.value}>
                  {m.label}
                </option>
              ))}
            </select>
            <select
              aria-label="Compose tone"
              value={composeTone}
              onChange={(e) => setComposeTone(e.target.value as ComposeTone)}
              className="sd-overlay-select"
            >
              {COMPOSE_TONES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
            {caps.canComposeRemote && (
              <select
                aria-label="AI provider"
                value={composeProvider}
                onChange={(e) => setComposeProvider(e.target.value as AiProviderChoice)}
                className="sd-overlay-select"
              >
                {PROVIDERS.map((p) => (
                  <option key={p.value} value={p.value}>
                    {p.label}
                  </option>
                ))}
              </select>
            )}
            <button
              type="button"
              aria-pressed={showContextInput}
              onClick={() => setShowContextInput((v) => !v)}
              className="sd-overlay-chip sd-overlay-btn"
            >
              {showContextInput ? "Hide context" : "+ Context"}
            </button>
          </div>
        )}
      </div>

      {/* Optional Reference Context for Rewrite / Reply / Summarize */}
      {interactionMode === "compose" && showContextInput && (
        <div className="sd-overlay-card">
          <textarea
            rows={2}
            value={contextText}
            onChange={(e) => setContextText(e.target.value)}
            aria-label="Context text"
            placeholder="Paste original message, email, or notes to rewrite, reply to, or summarize..."
            className="sd-overlay-context-input"
          />
        </div>
      )}

      {/* Main Input Form */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          handleSubmit();
        }}
        className="sd-overlay-form"
      >
        <textarea
          ref={textareaRef}
          autoFocus
          rows={2}
          maxLength={2000}
          readOnly={dictating}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={handleTextareaKeyDown}
          aria-label={interactionMode === "compose" ? "Compose prompt" : "Command input"}
          placeholder={
            interactionMode === "compose"
              ? `What should Skydive ${composeKind}? (Enter to draft, Ctrl+Enter to insert)`
              : "Type a command silently (e.g., Open Notepad, Schedule alarm 7am, Search YouTube)..."
          }
          className="sd-overlay-textarea"
        />
        <div className="sd-overlay-footer">
          <div className="sd-overlay-shortcuts">
            <span>
              <kbd>Enter</kbd> {interactionMode === "compose" ? "Draft" : "Run"}
            </span>
            <span>
              <kbd>Shift+Enter</kbd> Newline
            </span>
            {caps.canInsertDesktop && (
              <span>
                <kbd>Ctrl+Enter</kbd> Insert
              </span>
            )}
            <span>
              <kbd>Esc</kbd> Close
            </span>
          </div>
          <div className="sd-overlay-actions">
            <button
              type="button"
              onClick={toggleDictation}
              aria-pressed={dictating}
              title="Optional voice dictation (typing works silently without mic)"
              className="sd-overlay-secondary-btn sd-overlay-btn"
            >
              {dictating ? <Square className="h-3.5 w-3.5" /> : <Mic className="h-3.5 w-3.5" />}
              <span>{dictating ? "Stop" : "Dictate"}</span>
            </button>
            <button
              type="submit"
              disabled={busy || dictating || !input.trim()}
              className="sd-overlay-primary-btn sd-overlay-btn"
            >
              {busy ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : interactionMode === "compose" ? (
                <Sparkles className="h-3.5 w-3.5" />
              ) : (
                <SendHorizontal className="h-3.5 w-3.5" />
              )}
              <span>
                {busy
                  ? interactionMode === "compose"
                    ? "Drafting..."
                    : "Running..."
                  : interactionMode === "compose"
                    ? "Generate Draft"
                    : commandExecMode === "guide"
                      ? "Guide"
                      : "Run"}
              </span>
            </button>
          </div>
        </div>
      </form>

      {/* Guidance for Connected / Web Modes */}
      {(env === "connected" && interactionMode === "compose") || (env === "web" && !draftText && !commandResult) ? (
        <div className="sd-overlay-notice">
          <span>{caps.localOnlyGuidance}</span>
          {onShowConnect && env === "web" && (
            <button type="button" onClick={onShowConnect} className="sd-overlay-link-btn">
              Connect PC
            </button>
          )}
        </div>
      ) : null}

      {dictationNotice && (
        <div role="status" className="sd-overlay-notice">
          <span>{dictationNotice}</span>
        </div>
      )}

      {noticeMsg && !errorMsg && (
        <div role="status" className="sd-overlay-notice sd-overlay-notice--ok">
          <Check className="h-3.5 w-3.5 shrink-0" />
          <span>{noticeMsg}</span>
        </div>
      )}

      {errorMsg && (
        <div role="alert" className="sd-overlay-error">
          <ShieldAlert className="h-4 w-4 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      {/* Editable Compose Draft Card */}
      {draftText !== "" && (
        <div className="sd-overlay-card">
          <div className="sd-overlay-card-head">
            <span className="sd-overlay-card-title">
              <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
              Draft
            </span>
            {draftMeta && (
              <span className="sd-overlay-meta-pill">
                {draftMeta.provider} · {draftMeta.model}
                {draftMeta.latencyMs > 0 ? ` · ${draftMeta.latencyMs}ms` : ""}
              </span>
            )}
          </div>
          <textarea
            aria-label="Generated draft"
            rows={4}
            value={draftText}
            onChange={(e) => setDraftText(e.target.value)}
            onKeyDown={(e) => {
              if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && caps.canInsertDesktop && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void handleInsert();
              }
            }}
            className="sd-overlay-draft-textarea"
          />
          <div className="sd-overlay-card-actions">
            {caps.canInsertDesktop ? (
              <button
                type="button"
                disabled={inserting || !draftText.trim() || Boolean(selectedField?.is_password)}
                onClick={() => void handleInsert()}
                className="sd-overlay-primary-btn sd-overlay-btn"
              >
                {inserting ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : selectedField?.is_password ? (
                  <Lock className="h-3.5 w-3.5" />
                ) : (
                  <CornerDownLeft className="h-3.5 w-3.5" />
                )}
                <span>
                  {selectedField ? `Insert into ${selectedField.name || selectedField.control_type}` : "Insert at Cursor"}
                </span>
              </button>
            ) : (
              onShowConnect &&
              env === "web" && (
                <button type="button" onClick={onShowConnect} className="sd-overlay-secondary-btn sd-overlay-btn">
                  Connect PC to Insert
                </button>
              )
            )}
            <button type="button" onClick={() => void handleCopyDraft()} className="sd-overlay-secondary-btn sd-overlay-btn">
              {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              <span>{copied ? "Copied" : "Copy"}</span>
            </button>
            {interactionMode === "compose" && input.trim() && (
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleCompose()}
                className="sd-overlay-secondary-btn sd-overlay-btn"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
                <span>Regenerate</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                setDraftText("");
                setDraftMeta(null);
              }}
              className="sd-overlay-ghost-btn sd-overlay-btn"
            >
              Clear
            </button>
          </div>
        </div>
      )}

      {/* Command Result Card */}
      {commandResult && (
        <div className="sd-overlay-card">
          <div className="sd-overlay-card-head">
            <span className="sd-overlay-card-title">
              <Terminal className="h-3.5 w-3.5" aria-hidden="true" />
              {commandResult.title}
            </span>
          </div>
          <p className="sd-overlay-result-text">{commandResult.detail}</p>
        </div>
      )}

      {/* Inline Safety / WhatsApp / YouTube Draft Confirmation */}
      {pendingDraft && (
        <div role="alertdialog" aria-label="Pending action confirmation" className="sd-overlay-card sd-overlay-card--safety">
          <div className="sd-overlay-card-head">
            <span className="sd-overlay-card-title">
              <ShieldCheck className="h-4 w-4" aria-hidden="true" />
              {pendingDraft.action === "comment"
                ? "YouTube Comment Draft"
                : pendingDraft.action === "message"
                  ? "WhatsApp Draft"
                  : "WhatsApp Call"}{" "}
              · {pendingDraft.recipient}
            </span>
          </div>
          {pendingDraft.message && <p className="sd-overlay-result-text">“{pendingDraft.message}”</p>}
          <div className="sd-overlay-card-actions">
            <button
              type="button"
              disabled={confirmingDraft}
              onClick={() => void handleConfirmPendingDraft(true)}
              className="sd-overlay-primary-btn sd-overlay-btn"
            >
              <Check className="h-3.5 w-3.5" />
              <span>{pendingDraft.action === "comment" ? "Post Comment" : "Confirm & Send"}</span>
            </button>
            <button
              type="button"
              disabled={confirmingDraft}
              onClick={() => void handleConfirmPendingDraft(false)}
              className="sd-overlay-danger-btn sd-overlay-btn"
            >
              <X className="h-3.5 w-3.5" />
              <span>Cancel</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );

  if (standalone) {
    return (
      <div className="sd-overlay-standalone" data-theme={theme}>
        {surface}
      </div>
    );
  }

  return (
    <div
      className="sd-overlay-backdrop"
      data-theme={theme}
      onClick={() => void handleDismiss()}
    >
      {surface}
    </div>
  );
}

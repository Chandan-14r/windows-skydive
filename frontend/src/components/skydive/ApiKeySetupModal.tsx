import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { CheckCircle2, ExternalLink, KeyRound, Loader2, Server, Sparkles, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../../lib/api";
import type { AiProviderChoice, SkydiveSetupResponse } from "../../lib/types";

interface ApiKeySetupModalProps {
  open: boolean;
  onClose: () => void;
  setup: SkydiveSetupResponse | undefined;
  onSaved: () => void;
}

interface ProviderPreset {
  id: string;
  label: string;
  aiProvider: AiProviderChoice;
  baseUrl: string;
  suggestedModel: string;
  localNoKey?: boolean;
}

const PROVIDER_PRESETS: ProviderPreset[] = [
  {
    id: "openai",
    label: "OpenAI",
    aiProvider: "openai_compat",
    baseUrl: "https://api.openai.com/v1",
    suggestedModel: "gpt-4o-mini",
  },
  {
    id: "groq",
    label: "Groq",
    aiProvider: "openai_compat",
    baseUrl: "https://api.groq.com/openai/v1",
    suggestedModel: "llama-3.3-70b-versatile",
  },
  {
    id: "openrouter",
    label: "OpenRouter",
    aiProvider: "openai_compat",
    baseUrl: "https://openrouter.ai/api/v1",
    suggestedModel: "openai/gpt-4o-mini",
  },
  {
    id: "lmstudio",
    label: "LM Studio",
    aiProvider: "openai_compat",
    baseUrl: "http://127.0.0.1:1234/v1",
    suggestedModel: "local-model",
    localNoKey: true,
  },
  {
    id: "vllm",
    label: "vLLM / llama.cpp",
    aiProvider: "openai_compat",
    baseUrl: "http://127.0.0.1:8000/v1",
    suggestedModel: "default",
    localNoKey: true,
  },
  {
    id: "ollama",
    label: "Ollama",
    aiProvider: "ollama",
    baseUrl: "http://localhost:11434",
    suggestedModel: "llama3.2",
    localNoKey: true,
  },
];

const HOTKEY_OPTIONS = [
  { value: "alt+space", label: "Alt + Space (default)" },
  { value: "ctrl+shift+space", label: "Ctrl + Shift + Space" },
  { value: "ctrl+alt+space", label: "Ctrl + Alt + Space" },
  { value: "none", label: "Disabled (none)" },
];

export function ApiKeySetupModal({ open, onClose, setup, onSaved }: ApiKeySetupModalProps) {
  const prefersReducedMotion = useReducedMotion();
  const [geminiKey, setGeminiKey] = useState("");
  const [groqOrOpenaiKey, setGroqOrOpenaiKey] = useState("");
  const [openaiBaseUrl, setOpenaiBaseUrl] = useState("");
  const [openaiModel, setOpenaiModel] = useState("");
  const [ollamaUrl, setOllamaUrl] = useState("http://localhost:11434");
  const [ollamaModel, setOllamaModel] = useState("");
  const [aiProvider, setAiProvider] = useState<AiProviderChoice>("auto");
  const [overlayHotkey, setOverlayHotkey] = useState("alt+space");
  const [activePreset, setActivePreset] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!setup) return;
    const findKey = (envVar: string) => setup.keys?.find((k) => k.env_var === envVar)?.value ?? "";
    const oUrl = findKey("OLLAMA_BASE_URL");
    if (oUrl) setOllamaUrl(oUrl);
    const compatUrl = setup.openai_base_url ?? setup.openai_compat?.base_url ?? findKey("OPENAI_BASE_URL");
    if (compatUrl !== undefined) setOpenaiBaseUrl(compatUrl);
    const compatModel = setup.openai_model ?? setup.openai_compat?.model ?? findKey("OPENAI_MODEL");
    if (compatModel !== undefined) setOpenaiModel(compatModel);
    const olModel = setup.ollama_model ?? findKey("OLLAMA_MODEL");
    if (olModel !== undefined) setOllamaModel(olModel);
    const prov = (setup.ai_provider ?? findKey("AI_PROVIDER") ?? "auto") as AiProviderChoice;
    if (["auto", "ollama", "openai_compat", "gemini"].includes(prov)) {
      setAiProvider(prov);
    }
    const hk = setup.overlay_hotkey ?? findKey("SKYDIVE_OVERLAY_HOTKEY");
    if (hk) setOverlayHotkey(hk);
  }, [setup, open]);

  const applyPreset = (preset: ProviderPreset) => {
    setActivePreset(preset.id);
    setAiProvider(preset.aiProvider);
    setFeedback(null);
    setError(null);
    if (preset.id === "ollama") {
      setOllamaUrl(preset.baseUrl);
      if (!ollamaModel.trim()) {
        setOllamaModel(setup?.ollama?.models?.[0] || preset.suggestedModel);
      }
    } else {
      setOpenaiBaseUrl(preset.baseUrl);
      setOpenaiModel(preset.suggestedModel);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setFeedback(null);
    try {
      await api.saveSkydiveSetupKeys({
        ...(geminiKey.trim() ? { gemini_api_key: geminiKey.trim() } : {}),
        ...(groqOrOpenaiKey.trim() ? { openai_api_key: groqOrOpenaiKey.trim() } : {}),
        ...(ollamaUrl.trim() ? { ollama_base_url: ollamaUrl.trim() } : {}),
        openai_base_url: openaiBaseUrl.trim(),
        openai_model: openaiModel.trim(),
        ollama_model: ollamaModel.trim(),
        ai_provider: aiProvider,
        overlay_hotkey: overlayHotkey.trim() || "alt+space",
      });
      setGeminiKey("");
      setGroqOrOpenaiKey("");
      setFeedback("Saved to local .env & activated immediately.");
      onSaved();
      window.setTimeout(onClose, 700);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save provider settings.");
    } finally {
      setSaving(false);
    }
  };

  const ollamaModels = setup?.ollama?.models ?? [];

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16, ease: [0.23, 1, 0.32, 1] }}
          role="dialog"
          aria-modal="true"
          aria-label="API keys and AI providers"
          className="fixed inset-0 z-[70] bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        >
          <motion.div
            initial={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, transform: "scale(0.95) translateY(8px)" }}
            animate={{ opacity: 1, transform: "scale(1) translateY(0px)" }}
            exit={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, transform: "scale(0.96) translateY(6px)" }}
            transition={{ duration: 0.2, ease: [0.23, 1, 0.32, 1] }}
            className="w-full max-w-xl max-h-[88vh] overflow-y-auto rounded-[28px] border border-white/12 bg-[#0c152e] p-6 text-slate-100 shadow-[0_32px_90px_rgba(0,0,0,0.75)] space-y-5"
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="h-10 w-10 rounded-2xl bg-emerald-500/15 border border-emerald-500/35 flex items-center justify-center shrink-0">
                  <KeyRound className="h-5 w-5 text-emerald-400" />
                </div>
                <div>
                  <h2 className="text-base font-semibold tracking-tight text-white">
                    AI Providers, Open-Source Models &amp; Hotkey
                  </h2>
                  <p className="text-xs text-slate-400 mt-0.5">
                    Configure OpenAI-compatible endpoints, local Ollama, Gemini, and the global overlay hotkey.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={onClose}
                autoFocus
                aria-label="Close API keys"
                className="btn-press rounded-full p-1.5 text-slate-400 hover:bg-white/10 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-400"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {/* Provider Quick Presets */}
            <div className="space-y-2">
              <div className="flex items-center justify-between text-[11px] font-mono text-slate-400">
                <span>QUICK PRESETS</span>
                {setup?.openai_compat?.configured && (
                  <span
                    className={
                      setup.openai_compat.available
                        ? "text-emerald-300"
                        : "text-amber-300"
                    }
                  >
                    OpenAI-Compat: {setup.openai_compat.available ? "Reachable" : "Configured"}
                  </span>
                )}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {PROVIDER_PRESETS.map((preset) => {
                  const selected =
                    activePreset === preset.id ||
                    (preset.id !== "ollama" && openaiBaseUrl.trim() === preset.baseUrl);
                  return (
                    <button
                      key={preset.id}
                      type="button"
                      onClick={() => applyPreset(preset)}
                      className={`btn-press rounded-full border px-3 py-1 text-xs font-medium focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-400 ${
                        selected
                          ? "border-emerald-400/60 bg-emerald-500/20 text-emerald-200"
                          : "border-white/12 bg-white/[0.04] text-slate-300 hover:bg-white/10 hover:text-white"
                      }`}
                    >
                      {preset.label}
                      {preset.localNoKey ? " · Local" : ""}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Key Matrix Overview */}
            {(setup?.keys?.length ?? 0) > 0 && (
              <div className="space-y-2 max-h-40 overflow-y-auto pr-1">
                {(setup?.keys ?? []).map((item) => (
                  <div
                    key={item.env_var}
                    className="rounded-2xl border border-white/10 bg-white/[0.03] px-3.5 py-2 flex items-start justify-between gap-3"
                  >
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <code className="font-mono text-[11px] font-semibold text-white">{item.env_var}</code>
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-mono ${
                            item.configured
                              ? "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30"
                              : "bg-amber-500/15 text-amber-300 border border-amber-500/30"
                          }`}
                        >
                          {item.configured ? "ACTIVE" : item.required}
                        </span>
                      </div>
                      <p className="text-[11px] text-slate-400 leading-snug">{item.unlocks}</p>
                    </div>
                    {item.get_url && (
                      <a
                        href={item.get_url}
                        target="_blank"
                        rel="noreferrer"
                        className="shrink-0 inline-flex items-center gap-1 rounded-full border border-white/12 bg-white/5 hover:bg-white/12 px-2.5 py-1 text-[10px] font-medium text-emerald-300"
                      >
                        <span>Get Key</span>
                        <ExternalLink className="h-2.5 w-2.5" />
                      </a>
                    )}
                  </div>
                ))}
              </div>
            )}

            <form onSubmit={(e) => void handleSave(e)} className="space-y-3">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label htmlFor="sd-ai-provider" className="block text-[11px] font-mono text-slate-300 mb-1">
                    AI_PROVIDER (Routing)
                  </label>
                  <select
                    id="sd-ai-provider"
                    value={aiProvider}
                    onChange={(e) => setAiProvider(e.target.value as AiProviderChoice)}
                    className="w-full rounded-xl border border-white/12 bg-[#07090e] px-3 py-2 text-xs text-white focus:outline-none focus:border-emerald-500"
                  >
                    <option value="auto">Auto (Local Ollama first)</option>
                    <option value="ollama">Ollama Only (Strict Local)</option>
                    <option value="openai_compat">OpenAI-Compatible / Open-Source</option>
                    <option value="gemini">Gemini</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="sd-overlay-hotkey" className="block text-[11px] font-mono text-slate-300 mb-1">
                    SKYDIVE_OVERLAY_HOTKEY
                  </label>
                  <select
                    id="sd-overlay-hotkey"
                    value={HOTKEY_OPTIONS.some((o) => o.value === overlayHotkey) ? overlayHotkey : "alt+space"}
                    onChange={(e) => setOverlayHotkey(e.target.value)}
                    className="w-full rounded-xl border border-white/12 bg-[#07090e] px-3 py-2 text-xs text-white focus:outline-none focus:border-emerald-500"
                  >
                    {HOTKEY_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label htmlFor="sd-openai-base-url" className="block text-[11px] font-mono text-slate-300 mb-1">
                    OPENAI_BASE_URL
                  </label>
                  <input
                    id="sd-openai-base-url"
                    type="text"
                    value={openaiBaseUrl}
                    onChange={(e) => setOpenaiBaseUrl(e.target.value)}
                    placeholder="https://api.openai.com/v1 or http://127.0.0.1:1234/v1"
                    className="w-full rounded-xl border border-white/12 bg-[#07090e] px-3 py-2 text-xs font-mono text-white placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                  />
                </div>
                <div>
                  <label htmlFor="sd-openai-model" className="block text-[11px] font-mono text-slate-300 mb-1">
                    OPENAI_MODEL
                  </label>
                  <input
                    id="sd-openai-model"
                    type="text"
                    value={openaiModel}
                    onChange={(e) => setOpenaiModel(e.target.value)}
                    placeholder="gpt-4o-mini or llama-3.3-70b-versatile"
                    className="w-full rounded-xl border border-white/12 bg-[#07090e] px-3 py-2 text-xs font-mono text-white placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                  />
                </div>
              </div>

              <div>
                <label htmlFor="sd-openai-key" className="block text-[11px] font-mono text-slate-300 mb-1">
                  OPENAI_API_KEY / GROQ (gsk_*) / OPENROUTER{" "}
                  <span className="text-slate-400">(Blank keeps current; optional for local servers)</span>
                </label>
                <input
                  id="sd-openai-key"
                  type="password"
                  value={groqOrOpenaiKey}
                  onChange={(e) => setGroqOrOpenaiKey(e.target.value)}
                  placeholder={setup?.groq_or_openai_configured ? "•••••••• (leave blank to keep current)" : "sk-... or gsk_... (optional for LM Studio / vLLM)"}
                  className="w-full rounded-xl border border-white/12 bg-[#07090e] px-3.5 py-2 text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                />
              </div>

              <div>
                <label htmlFor="sd-gemini-key" className="block text-[11px] font-mono text-slate-300 mb-1">
                  GEMINI_API_KEY {setup?.gemini_configured && <span className="text-emerald-400">(Configured)</span>}
                </label>
                <input
                  id="sd-gemini-key"
                  type="password"
                  value={geminiKey}
                  onChange={(e) => setGeminiKey(e.target.value)}
                  placeholder={setup?.gemini_configured ? "•••••••• (leave blank to keep current)" : "AIzaSy... (from Google AI Studio)"}
                  className="w-full rounded-xl border border-white/12 bg-[#07090e] px-3.5 py-2 text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                />
              </div>

              <div className="rounded-xl border border-white/10 bg-white/[0.02] p-3 space-y-2.5">
                <div className="flex items-center justify-between gap-3">
                  <div className="flex items-center gap-2 text-xs text-slate-300 min-w-0">
                    <Server className="h-3.5 w-3.5 text-emerald-400 shrink-0" />
                    <span className="truncate">
                      Ollama: {setup?.ollama?.available ? `Connected (${ollamaModels.length} models)` : "Offline"}
                    </span>
                  </div>
                  <input
                    type="text"
                    value={ollamaUrl}
                    onChange={(e) => setOllamaUrl(e.target.value)}
                    aria-label="Ollama Base URL"
                    className="w-48 rounded-lg border border-white/10 bg-[#07090e] px-2.5 py-1 text-[11px] font-mono text-slate-200 focus:outline-none focus:border-emerald-500"
                  />
                </div>
                <div className="flex items-center justify-between gap-3">
                  <label htmlFor="sd-ollama-model" className="text-[11px] font-mono text-slate-400 shrink-0">
                    OLLAMA_MODEL
                  </label>
                  <input
                    id="sd-ollama-model"
                    type="text"
                    list="sd-ollama-models"
                    value={ollamaModel}
                    onChange={(e) => setOllamaModel(e.target.value)}
                    placeholder={ollamaModels[0] || "llama3.2 / qwen2.5-vl"}
                    className="w-48 rounded-lg border border-white/10 bg-[#07090e] px-2.5 py-1 text-[11px] font-mono text-slate-200 focus:outline-none focus:border-emerald-500"
                  />
                  <datalist id="sd-ollama-models">
                    {ollamaModels.map((m) => (
                      <option key={m} value={m} />
                    ))}
                  </datalist>
                </div>
              </div>

              {feedback && (
                <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/12 px-3 py-2 text-xs text-emerald-300 flex items-center gap-1.5">
                  <CheckCircle2 className="h-4 w-4 shrink-0" />
                  <span>{feedback}</span>
                </div>
              )}
              {error && <div role="alert" className="text-xs text-rose-400">{error}</div>}

              <div className="flex items-center justify-between gap-2 pt-1">
                <button
                  type="button"
                  onClick={onClose}
                  className="btn-press rounded-full border border-white/12 bg-white/5 hover:bg-white/10 px-4 py-2 text-xs font-medium text-slate-300"
                >
                  Skip for Now
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="btn-press inline-flex items-center gap-1.5 rounded-full bg-emerald-500 hover:bg-emerald-400 disabled:opacity-50 px-5 py-2 text-xs font-semibold text-black shadow-[0_8px_24px_rgba(16,185,129,0.28)]"
                >
                  {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                  <span>Save to .env &amp; Activate</span>
                </button>
              </div>
            </form>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { CheckCircle2, ExternalLink, KeyRound, Loader2, Server, Sparkles, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../../lib/api";
import type { SkydiveSetupResponse } from "../../lib/types";

interface ApiKeySetupModalProps {
  open: boolean;
  onClose: () => void;
  setup: SkydiveSetupResponse | undefined;
  onSaved: () => void;
}

export function ApiKeySetupModal({ open, onClose, setup, onSaved }: ApiKeySetupModalProps) {
  const prefersReducedMotion = useReducedMotion();
  const [geminiKey, setGeminiKey] = useState("");
  const [groqOrOpenaiKey, setGroqOrOpenaiKey] = useState("");
  const [ollamaUrl, setOllamaUrl] = useState(setup?.ollama?.models ? "http://localhost:11434" : "http://localhost:11434");
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const geminiUrl = setup?.keys?.find((key) => key.env_var === "GEMINI_API_KEY")?.get_url
    ?? "https://aistudio.google.com/apikey";
  const groqUrl = setup?.keys?.find((key) => key.env_var === "OPENAI_API_KEY")?.get_url
    ?? "https://console.groq.com/keys";

  useEffect(() => {
    const oKey = setup?.keys?.find((k) => k.env_var === "OLLAMA_BASE_URL");
    if (oKey?.value) setOllamaUrl(oKey.value);
  }, [setup]);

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
      });
      setGeminiKey("");
      setGroqOrOpenaiKey("");
      setFeedback("Saved to local .env & activated immediately.");
      onSaved();
      window.setTimeout(onClose, 700);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save API keys.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16, ease: [0.23, 1, 0.32, 1] }}
          className="fixed inset-0 z-[70] bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        >
          <motion.div
            initial={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, transform: "scale(0.95) translateY(8px)" }}
            animate={{ opacity: 1, transform: "scale(1) translateY(0px)" }}
            exit={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, transform: "scale(0.96) translateY(6px)" }}
            transition={{ duration: 0.2, ease: [0.23, 1, 0.32, 1] }}
            className="w-full max-w-lg max-h-[86vh] overflow-y-auto rounded-[28px] border border-white/12 bg-[#0d1119] p-6 text-slate-100 shadow-[0_32px_90px_rgba(0,0,0,0.75)] space-y-5"
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="h-10 w-10 rounded-2xl bg-emerald-500/15 border border-emerald-500/35 flex items-center justify-center">
                  <KeyRound className="h-5 w-5 text-emerald-400" />
                </div>
                <div>
                  <h2 className="text-base font-semibold tracking-tight text-white">
                    Skydive Engine &amp; API Keys Setup
                  </h2>
                  <p className="text-xs text-slate-400 mt-0.5">
                    Zero sign-in required. Connect free cloud keys or run offline with Ollama.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={onClose}
                aria-label="Close API setup"
                className="btn-press rounded-full p-1.5 text-slate-400 hover:bg-white/10 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {/* Key Matrix Overview */}
            <div className="space-y-2">
              {(setup?.keys ?? []).map((item) => (
                <div
                  key={item.env_var}
                  className="rounded-2xl border border-white/10 bg-white/[0.03] px-3.5 py-2.5 flex items-start justify-between gap-3"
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
                  <a
                    href={item.get_url}
                    target="_blank"
                    rel="noreferrer"
                    className="shrink-0 inline-flex items-center gap-1 rounded-full border border-white/12 bg-white/5 hover:bg-white/12 px-2.5 py-1 text-[10px] font-medium text-emerald-300"
                  >
                    <span>Get Free</span>
                    <ExternalLink className="h-2.5 w-2.5" />
                  </a>
                </div>
              ))}
            </div>

            <form onSubmit={(e) => void handleSave(e)} className="space-y-3">
              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label className="text-[11px] font-mono text-slate-300">
                    GEMINI_API_KEY {setup?.gemini_configured && <span className="text-emerald-400">(Configured)</span>}
                  </label>
                  <a
                    href={geminiUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-[10px] font-medium text-emerald-300 hover:text-emerald-200"
                  >
                    Get Gemini key <ExternalLink className="h-2.5 w-2.5" />
                  </a>
                </div>
                <input
                  type="password"
                  value={geminiKey}
                  onChange={(e) => setGeminiKey(e.target.value)}
                  placeholder={setup?.gemini_configured ? "•••••••• (leave blank to keep current)" : "AIzaSy... (from Google AI Studio)"}
                  className="w-full rounded-xl border border-white/12 bg-[#07090e] px-3.5 py-2 text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                />
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label className="text-[11px] font-mono text-slate-300">
                    OPENAI_API_KEY / GROQ (gsk_*) <span className="text-slate-500">(Optional Speed Boost)</span>
                  </label>
                  <a
                    href={groqUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-[10px] font-medium text-emerald-300 hover:text-emerald-200"
                  >
                    Get Groq key <ExternalLink className="h-2.5 w-2.5" />
                  </a>
                </div>
                <input
                  type="password"
                  value={groqOrOpenaiKey}
                  onChange={(e) => setGroqOrOpenaiKey(e.target.value)}
                  placeholder={setup?.groq_or_openai_configured ? "•••••••• (leave blank to keep current)" : "gsk_... or sk-..."}
                  className="w-full rounded-xl border border-white/12 bg-[#07090e] px-3.5 py-2 text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                />
              </div>

              <div className="flex items-center justify-between gap-3 rounded-xl border border-white/8 bg-white/[0.02] px-3 py-2">
                <div className="flex items-center gap-2 text-xs text-slate-300 min-w-0">
                  <Server className="h-3.5 w-3.5 text-emerald-400 shrink-0" />
                  <span className="truncate">
                    Ollama: {setup?.ollama?.available ? `Connected (${setup.ollama.models.length} models)` : "Offline"}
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

              {feedback && (
                <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/12 px-3 py-2 text-xs text-emerald-300 flex items-center gap-1.5">
                  <CheckCircle2 className="h-4 w-4 shrink-0" />
                  <span>{feedback}</span>
                </div>
              )}
              {error && <div className="text-xs text-rose-400">{error}</div>}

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

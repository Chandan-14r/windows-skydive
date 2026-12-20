import {
  ArrowDownToLine,
  Bot,
  CheckCircle2,
  ExternalLink,
  KeyRound,
  Mic,
  MonitorSmartphone,
  ShieldCheck,
  Sparkles,
  WandSparkles,
} from "lucide-react";

import {downloadUrl as DOWNLOAD_URL} from "../hosting";
const GEMINI_URL = "https://aistudio.google.com/apikey";
const GROQ_URL = "https://console.groq.com/keys";

export function LandingPage() {
  return (
    <main className="min-h-screen overflow-hidden bg-[#05070b] text-slate-100">
      <div className="pointer-events-none fixed inset-0 bg-[radial-gradient(circle_at_50%_-10%,rgba(16,185,129,0.18),transparent_35%),radial-gradient(circle_at_85%_35%,rgba(14,165,233,0.10),transparent_28%)]" />

      <header className="relative z-10 mx-auto flex max-w-6xl items-center justify-between px-5 py-5">
        <a href="/" className="flex items-center gap-2 text-sm font-semibold tracking-tight text-white">
          <span className="grid h-9 w-9 place-items-center rounded-xl border border-emerald-400/30 bg-emerald-500/15">
            <WandSparkles className="h-5 w-5 text-emerald-300" />
          </span>
          Windows Skydive
        </a>
        <a
          href="https://github.com/Chandan-14r/windows-skydive"
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1.5 rounded-full border border-white/10 bg-white/[0.04] px-3 py-1.5 text-xs text-slate-300 hover:border-emerald-400/40 hover:text-white"
        >
          GitHub <ExternalLink className="h-3 w-3" />
        </a>
      </header>

      <section className="relative z-10 mx-auto grid max-w-6xl items-center gap-10 px-5 pb-16 pt-12 lg:grid-cols-[1.15fr_0.85fr] lg:pt-20">
        <div>
          <div className="mb-5 inline-flex items-center gap-2 rounded-full border border-emerald-400/30 bg-emerald-500/10 px-3 py-1 text-xs font-semibold text-emerald-300">
            <Sparkles className="h-3.5 w-3.5" />
            Voice-first Windows automation
          </div>
          <h1 className="max-w-3xl text-5xl font-semibold leading-[1.02] tracking-tight text-white sm:text-6xl">
            Control Windows by talking to it.
          </h1>
          <p className="mt-5 max-w-2xl text-base leading-7 text-slate-400">
            Windows Skydive uses live voice, screen-first grounding, and safe draft confirmation to automate
            Windows apps on your own PC.
          </p>
          <div className="mt-7 flex flex-wrap gap-3">
            <a
              href={DOWNLOAD_URL}
              className="inline-flex items-center gap-2 rounded-full bg-emerald-400 px-5 py-3 text-sm font-semibold text-black shadow-[0_14px_45px_rgba(16,185,129,0.25)] hover:bg-emerald-300"
            >
              <ArrowDownToLine className="h-4 w-4" />
              Download Windows Installer
            </a>
            <a
              href="#app"
              className="inline-flex items-center gap-2 rounded-full border border-white/12 bg-white/[0.04] px-5 py-3 text-sm font-medium text-slate-200 hover:border-emerald-400/40"
            >
              <MonitorSmartphone className="h-4 w-4" />
              Try web mode
            </a>
          </div>
          <p className="mt-3 text-xs text-slate-500">Windows 10/11 · v1.2.0 · Opens in its own window</p>
        </div>

        <div className="relative rounded-[28px] border border-emerald-400/25 bg-[#0b1015]/90 p-5 shadow-[0_30px_90px_rgba(0,0,0,0.55)]">
          <div className="absolute -inset-px rounded-[28px] bg-gradient-to-br from-emerald-400/20 via-transparent to-sky-400/10" />
          <div className="relative">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-[11px] font-mono uppercase tracking-[0.22em] text-emerald-300">Main feature</p>
                <h2 className="mt-1 text-2xl font-semibold text-white">Voice Pilot</h2>
              </div>
              <span className="grid h-14 w-14 place-items-center rounded-2xl border border-emerald-400/40 bg-emerald-500/15">
                <Mic className="h-7 w-7 text-emerald-300" />
              </span>
            </div>
            <div className="mt-6 space-y-3">
              {["Talk naturally to launch apps", "Observe the screen and act safely", "Confirm WhatsApp drafts before sending"].map(
                (text) => (
                  <div key={text} className="flex items-center gap-2 rounded-xl border border-white/8 bg-white/[0.03] px-3 py-2.5 text-sm text-slate-300">
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
                    {text}
                  </div>
                ),
              )}
            </div>
          </div>
        </div>
      </section>

      <section className="relative z-10 mx-auto max-w-6xl px-5 pb-16">
        <div className="rounded-3xl border border-amber-400/25 bg-amber-500/[0.08] p-5 sm:flex sm:items-center sm:justify-between sm:gap-6">
          <div className="flex items-start gap-3">
            <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl border border-amber-300/30 bg-amber-400/10">
              <KeyRound className="h-5 w-5 text-amber-300" />
            </span>
            <div>
              <h2 className="text-sm font-semibold text-white">Optional AI providers</h2>
              <p className="mt-1 text-xs leading-5 text-amber-100/70">
                Start without a key. To connect, open Web link in the Windows app and enter its code under Connect PC in web mode. Configure optional AI providers in the desktop app.
              </p>
            </div>
          </div>
          <div className="mt-4 flex flex-wrap gap-2 sm:mt-0">
            <a
              href={GEMINI_URL}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 rounded-full border border-white/12 bg-black/20 px-3 py-1.5 text-xs text-slate-200 hover:border-emerald-400/40"
            >
              Get Gemini key <ExternalLink className="h-3 w-3" />
            </a>
            <a
              href={GROQ_URL}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 rounded-full border border-white/12 bg-black/20 px-3 py-1.5 text-xs text-slate-200 hover:border-emerald-400/40"
            >
              Get Groq key <ExternalLink className="h-3 w-3" />
            </a>
          </div>
        </div>
      </section>

      <section className="relative z-10 mx-auto max-w-6xl px-5 pb-20">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {[
            { icon: Bot, title: "Write anywhere silently", text: "Global Alt+Space overlay types into any focused or targeted Windows field." },
            { icon: ShieldCheck, title: "OpenAI & open-source AI", text: "Connect OpenAI, Groq, OpenRouter, LM Studio, Ollama, or Gemini." },
            { icon: Mic, title: "Voice + instant alarms", text: "Talk naturally or schedule persistent alarms, timers & OS actions." },
            { icon: Sparkles, title: "Fast local-first engine", text: "Disk-cached catalog, rapidfuzz intents, UIA & cached RapidOCR." },
          ].map(({ icon: Icon, title, text }) => (
            <div key={title} className="rounded-2xl border border-white/[0.08] bg-white/[0.025] p-4">
              <Icon className="h-5 w-5 text-emerald-400" />
              <h3 className="mt-3 text-sm font-semibold text-white">{title}</h3>
              <p className="mt-1 text-xs leading-5 text-slate-500">{text}</p>
            </div>
          ))}
        </div>
      </section>
    </main>
  );
}

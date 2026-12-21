import { Keyboard, RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../../lib/api";

export const HOTKEY_PRESETS = [
  { value: "alt+space", label: "Alt+Space" },
  { value: "ctrl+shift+space", label: "Ctrl+Shift+Space" },
  { value: "ctrl+alt+space", label: "Ctrl+Alt+Space" },
  { value: "ctrl+shift+k", label: "Ctrl+Shift+K" },
  { value: "f9", label: "F9" },
  { value: "none", label: "Disabled" },
] as const;

export function formatHotkeyDisplay(spec: string): string {
  if (!spec || spec.toLowerCase() === "none") return "Disabled";
  return spec
    .split("+")
    .map((p) => {
      const low = p.trim().toLowerCase();
      if (low === "ctrl") return "Ctrl";
      if (low === "alt") return "Alt";
      if (low === "shift") return "Shift";
      if (low === "win") return "Win";
      if (low === "space") return "Space";
      if (low === "grave") return "`";
      if (low === "backslash") return "\\";
      return low.toUpperCase();
    })
    .join(" + ");
}

function eventToHotkeySpec(e: KeyboardEvent): string | null {
  const key = e.key.toLowerCase();
  // Ignore standalone modifiers while user is holding them
  if (["control", "shift", "alt", "meta", "os"].includes(key)) return null;

  const mods: string[] = [];
  if (e.ctrlKey) mods.push("ctrl");
  if (e.altKey) mods.push("alt");
  if (e.shiftKey) mods.push("shift");
  if (e.metaKey) mods.push("win");

  let main = "";
  if (e.code === "Space" || key === " ") main = "space";
  else if (e.code === "Backquote" || key === "`") main = "grave";
  else if (e.code === "Backslash" || key === "\\") main = "backslash";
  else if (/^f([1-9]|1[0-9]|2[0-4])$/i.test(key)) main = key;
  else if (/^Key([A-Z])$/.test(e.code)) main = e.code.slice(3).toLowerCase();
  else if (/^Digit([0-9])$/.test(e.code)) main = e.code.slice(5);
  else if (key === "enter") main = "enter";
  else if (key === "tab") main = "tab";
  else return null;

  const isFn = /^f\d+$/.test(main);
  if (mods.length === 0 && !isFn) return null;
  return [...mods, main].join("+");
}

interface HotkeyRecorderProps {
  value: string;
  onChange: (next: string) => void;
  /** When true, immediately persists to backend & live-re-registers RegisterHotKey. */
  autoSave?: boolean;
  compact?: boolean;
}

export function HotkeyRecorder({ value, onChange, autoSave = false, compact = false }: HotkeyRecorderProps) {
  const [recording, setRecording] = useState(false);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState<{ active?: boolean; error?: string; note?: string }>({});

  const applyHotkey = async (spec: string) => {
    onChange(spec);
    if (!autoSave) return;
    setSaving(true);
    setStatus({});
    try {
      const res = await api.setOverlayHotkey(spec);
      onChange(res.hotkey || spec);
      setStatus({
        active: res.hotkey_active,
        error: res.hotkey_error,
        note: res.hotkey_error
          ? ""
          : res.hotkey === "none"
            ? "Global shortcut disabled."
            : res.hotkey_active
              ? `Active globally: ${formatHotkeyDisplay(res.hotkey)}`
              : `Saved ${formatHotkeyDisplay(res.hotkey)} (active in Windows desktop app)`,
      });
    } catch (err) {
      setStatus({ error: err instanceof Error ? err.message : "Could not save hotkey." });
    } finally {
      setSaving(false);
    }
  };

  useEffect(() => {
    if (!recording) return;
    const onKeyDown = (e: KeyboardEvent) => {
      e.preventDefault();
      e.stopPropagation();
      if (e.key === "Escape") {
        setRecording(false);
        return;
      }
      if (e.key === "Backspace" || e.key === "Delete") {
        setRecording(false);
        void applyHotkey("none");
        return;
      }
      const spec = eventToHotkeySpec(e);
      if (spec) {
        setRecording(false);
        void applyHotkey(spec);
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [recording, autoSave]);

  return (
    <div className={compact ? "sd-hotkey sd-hotkey--compact space-y-2" : "sd-hotkey rounded-xl border border-white/10 bg-white/[0.025] p-3 space-y-2.5"}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <Keyboard className="sd-hotkey-icon h-4 w-4 text-sky-300 shrink-0" />
          <div>
            <div className="sd-hotkey-title text-xs font-medium text-slate-100">Global Launch Hotkey</div>
            {!compact && (
              <div className="sd-hotkey-sub text-[11px] text-slate-400">
                Press anywhere on Windows to open Skydive silently.
              </div>
            )}
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            disabled={saving}
            onClick={() => setRecording((v) => !v)}
            aria-pressed={recording}
            className={`sd-hotkey-btn rounded-full border px-3 py-1.5 text-xs font-mono font-semibold transition-colors active:scale-[0.97] ${
              recording
                ? "sd-hotkey-btn--recording border-amber-400 bg-amber-500/20 text-amber-200"
                : "border-sky-400/50 bg-sky-500/15 text-sky-200 hover:bg-sky-500/25"
            }`}
          >
            {recording ? "Press keys… (Esc cancels)" : formatHotkeyDisplay(value)}
          </button>
          {value !== "alt+space" && (
            <button
              type="button"
              disabled={saving}
              onClick={() => void applyHotkey("alt+space")}
              title="Reset to Alt + Space"
              aria-label="Reset global hotkey to default"
              className="sd-hotkey-reset rounded-full border border-white/12 bg-white/5 p-1.5 text-slate-300 hover:text-white active:scale-[0.97]"
            >
              <RotateCcw className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      <div className="flex flex-wrap gap-1.5">
        {HOTKEY_PRESETS.map((preset) => {
          const active = value.toLowerCase() === preset.value;
          return (
            <button
              key={preset.value}
              type="button"
              disabled={saving}
              onClick={() => void applyHotkey(preset.value)}
              className={`sd-hotkey-preset rounded-full border px-2.5 py-0.5 text-[11px] transition-colors active:scale-[0.97] ${
                active
                  ? "sd-hotkey-preset--active border-emerald-400/60 bg-emerald-500/15 text-emerald-200"
                  : "border-white/10 bg-white/[0.03] text-slate-400 hover:text-white"
              }`}
            >
              {preset.label}
            </button>
          );
        })}
      </div>

      {status.error && (
        <p role="alert" className="sd-hotkey-err text-[11px] text-rose-300">
          {status.error}
        </p>
      )}
      {status.note && !status.error && (
        <p role="status" className={`sd-hotkey-note text-[11px] ${status.active ? "sd-hotkey-note--ok text-emerald-300" : "text-slate-300"}`}>
          {status.note}
        </p>
      )}
    </div>
  );
}

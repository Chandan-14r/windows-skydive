import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  AppWindow,
  Layers,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { useMemo, useState } from "react";
import {connected, hosted} from "../../hosting";
import {webAction} from "../../lib/webCommands";
import { api } from "../../lib/api";
import type { SkydiveAppPack, SkydiveCatalogItem, SkydiveCatalogResponse } from "../../lib/types";

interface AppPacksDrawerProps {
  open: boolean;
  onClose: () => void;
  packs: SkydiveAppPack[];
  catalog: SkydiveCatalogResponse | undefined;
  catalogLoading: boolean;
  ready: boolean;
  busy: boolean;
  onRefreshCatalog: () => void;
  onRefreshPacks: () => void;
  onRunGoal: (goal: string) => void;
  onFillGoal: (goal: string) => void;
}

export function AppPacksDrawer({
  open,
  onClose,
  packs,
  catalog,
  catalogLoading,
  ready,
  busy,
  onRefreshCatalog,
  onRefreshPacks,
  onRunGoal,
  onFillGoal,
}: AppPacksDrawerProps) {
  const web = hosted && !connected();
  const prefersReducedMotion = useReducedMotion();
  const [tab, setTab] = useState<"packs" | "installed" | "windows">("packs");
  const [filter, setFilter] = useState("");
  const [addingPack, setAddingPack] = useState(false);

  const [newAppName, setNewAppName] = useState("");
  const [newActionLabel, setNewActionLabel] = useState("");
  const [newTrigger, setNewTrigger] = useState("");
  const [newKind, setNewKind] = useState<"launch" | "url" | "hotkey">("launch");
  const [newTargetOrKeys, setNewTargetOrKeys] = useState("");
  const [savingPack, setSavingPack] = useState(false);

  const filteredApps = useMemo(() => {
    const all = catalog?.apps ?? [];
    const q = filter.trim().toLowerCase();
    if (!q) return all.slice(0, 40);
    return all
      .filter(
        (item) =>
          item.name.toLowerCase().includes(q) ||
          item.aliases.some((a) => a.toLowerCase().includes(q))
      )
      .slice(0, 40);
  }, [catalog, filter]);

  const handleSavePack = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newAppName.trim() || !newTargetOrKeys.trim()) return;
    setSavingPack(true);
    try {
      const trig = newTrigger.trim() || newActionLabel.trim() || `open ${newAppName.trim()}`;
      const actionPayload =
        newKind === "hotkey"
          ? {
              label: newActionLabel.trim() || "Run Hotkey",
              goal: trig,
              triggers: [trig.toLowerCase()],
              kind: "hotkey" as const,
              keys: newTargetOrKeys.split("+").map((s) => s.trim().toLowerCase()).filter(Boolean),
              focus_app: newAppName.trim().toLowerCase(),
            }
          : newKind === "url"
          ? {
              label: newActionLabel.trim() || `Open ${newAppName.trim()}`,
              goal: trig,
              triggers: [trig.toLowerCase()],
              kind: "url" as const,
              url: newTargetOrKeys.trim(),
            }
          : {
              label: newActionLabel.trim() || `Launch ${newAppName.trim()}`,
              goal: trig,
              triggers: [trig.toLowerCase()],
              kind: "launch" as const,
              target: newTargetOrKeys.trim(),
            };

      await api.saveSkydiveAppPack({
        name: newAppName.trim(),
        category: "Custom",
        window_keywords: [newAppName.trim().toLowerCase()],
        description: `Custom quick integration for ${newAppName.trim()}`,
        actions: [actionPayload],
      });
      setNewAppName("");
      setNewActionLabel("");
      setNewTrigger("");
      setNewTargetOrKeys("");
      setAddingPack(false);
      onRefreshPacks();
    } finally {
      setSavingPack(false);
    }
  };

  return (
    <AnimatePresence>
      {open && (
        <div role="dialog" aria-modal="true" aria-label="App packs" className="fixed inset-0 z-[70] flex justify-end">
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.16, ease: [0.23, 1, 0.32, 1] }}
            onClick={onClose}
            className="absolute inset-0 bg-black/60 backdrop-blur-[2px]"
          />
          <motion.aside
            initial={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, transform: "translateX(28px)" }}
            animate={{ opacity: 1, transform: "translateX(0px)" }}
            exit={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, transform: "translateX(24px)" }}
            transition={{ duration: 0.2, ease: [0.23, 1, 0.32, 1] }}
            className="relative z-10 w-full max-w-md h-full border-l border-white/10 bg-[#0c152e] text-slate-100 flex flex-col shadow-[-24px_0_70px_rgba(0,0,0,0.65)]"
          >
            {/* Header */}
            <div className="px-5 py-4 border-b border-white/[0.08] flex items-center justify-between gap-2">
              <div className="flex items-center gap-2.5">
                <div className="h-8 w-8 rounded-xl bg-emerald-500/15 border border-emerald-500/35 flex items-center justify-center">
                  <Layers className="h-4 w-4 text-emerald-400" />
                </div>
                <div>
                  <h3 className="text-sm font-semibold text-white tracking-tight">
                    {web ? "Command library" : "App packs & Windows apps"}
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    {packs.length} app packs · {web ? "PC actions require a connection" : (catalog?.count ?? 0) + " Windows apps"}
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={onClose}
                autoFocus aria-label="Close App packs"
                className="btn-press rounded-full p-1.5 text-slate-400 hover:bg-white/10 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {/* Segment Switcher */}
            <div className="px-5 pt-3 pb-2">
              <div className="flex items-center gap-1 rounded-full border border-white/10 bg-[#121722] p-1">
                {(
                  [
                    { id: "packs", label: `App Packs (${packs.length})` },
                    { id: "installed", label: `All Apps (${catalog?.apps.length ?? 0})` },
                    { id: "windows", label: `Open (${catalog?.open_windows.length ?? 0})` },
                  ] as const
                ).filter(t=>!web || t.id==="packs").map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => {setTab(t.id);setFilter("");}}
                    className={`btn-press flex-1 rounded-full px-2.5 py-1.5 text-[11px] font-medium transition-colors ${
                      tab === t.id ? "bg-emerald-500 text-black font-semibold" : "text-slate-400 hover:text-white"
                    }`}
                  >
                    {t.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Drawer Body */}
            <div className="flex-1 overflow-y-auto px-5 py-3 space-y-3">
              {tab === "packs" && (
                <>
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-mono uppercase tracking-wider text-slate-400">
                      {web ? "Search by app or action" : "App integrations"}
                    </span>
                    <button
                      type="button"
                      hidden={hosted} style={hosted ? {display:"none"} : undefined} onClick={() => setAddingPack((v) => !v)}
                      className="btn-press inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/12 hover:bg-emerald-500/20 px-2.5 py-1 text-[11px] font-medium text-emerald-300"
                    >
                      <Plus className="h-3 w-3" />
                      <span>Integrate App</span>
                    </button>
                  </div>

                  {addingPack && (
                    <form
                      onSubmit={(e) => void handleSavePack(e)}
                      className="rounded-2xl border border-emerald-500/35 bg-emerald-500/[0.06] p-3.5 space-y-2.5"
                    >
                      <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                        <Sparkles className="h-3.5 w-3.5 text-emerald-400" />
                        <span>Add Custom JSON App Pack</span>
                      </div>
                      <input
                        type="text"
                        required
                        value={newAppName}
                        onChange={(e) => setNewAppName(e.target.value)}
                        placeholder="App name (e.g. Obsidian, Notion, Postman)"
                        className="w-full rounded-xl border border-white/12 bg-[#07090e] px-3 py-1.5 text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                      />
                      <div className="grid grid-cols-2 gap-2">
                        <input
                          type="text"
                          value={newActionLabel}
                          onChange={(e) => setNewActionLabel(e.target.value)}
                          placeholder="Action label (e.g. Daily Note)"
                          className="rounded-xl border border-white/12 bg-[#07090e] px-3 py-1.5 text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                        />
                        <select
                          value={newKind}
                          onChange={(e) => setNewKind(e.target.value as "launch" | "url" | "hotkey")}
                          style={{ colorScheme: "dark" }}
                          className="rounded-xl border border-white/12 bg-[#07090e] px-2.5 py-1.5 text-xs text-white focus:outline-none focus:border-emerald-500"
                        >
                          <option value="launch">Launch App / Exe</option>
                          <option value="url">Open App / URL</option>
                          <option value="hotkey">Window Hotkey</option>
                        </select>
                      </div>
                      <input
                        type="text"
                        value={newTrigger}
                        onChange={(e) => setNewTrigger(e.target.value)}
                        placeholder="Voice/text trigger (e.g. open daily note in obsidian)"
                        className="w-full rounded-xl border border-white/12 bg-[#07090e] px-3 py-1.5 text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                      />
                      <input
                        type="text"
                        required
                        value={newTargetOrKeys}
                        onChange={(e) => setNewTargetOrKeys(e.target.value)}
                        placeholder={
                          newKind === "hotkey"
                            ? "Hotkey keys (e.g. ctrl+shift+n)"
                            : newKind === "url"
                            ? "https://... or obsidian://..."
                            : "Target app name or path"
                        }
                        className="w-full rounded-xl border border-white/12 bg-[#07090e] px-3 py-1.5 text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                      />
                      <div className="flex justify-end gap-2">
                        <button
                          type="button"
                          onClick={() => setAddingPack(false)}
                          className="rounded-full px-3 py-1 text-[11px] text-slate-400 hover:text-white"
                        >
                          Cancel
                        </button>
                        <button
                          type="submit"
                          disabled={savingPack}
                          className="btn-press rounded-full bg-emerald-500 hover:bg-emerald-400 text-black font-semibold px-3.5 py-1 text-[11px] inline-flex items-center gap-1"
                        >
                          {savingPack && <Loader2 className="h-3 w-3 animate-spin" />}
                          Save App Pack
                        </button>
                      </div>
                    </form>
                  )}

                  <input aria-label="Search App Packs" className="w-full bg-slate-950 rounded-xl p-3 text-sm" placeholder="Search apps or commands" value={filter} onChange={e=>setFilter(e.target.value)}/>
                  {packs.filter(p => [p.name,p.category,...p.actions.map(a=>a.label)].join(" ").toLowerCase().includes(filter.trim().toLowerCase())).map((pack) => (
                    <div
                      key={pack.id}
                      className="rounded-2xl border border-white/10 bg-[#121722] p-3.5 space-y-2.5"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <div className="flex items-center gap-2">
                            <span className="text-xs font-semibold text-white">{pack.name}</span>
                            <span className="rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-[9px] font-mono text-slate-400 uppercase">
                              {pack.category}
                            </span>
                          </div>
                          {pack.description && (
                            <p className="text-[11px] text-slate-400 mt-0.5 leading-snug">
                              {pack.description}
                            </p>
                          )}
                        </div>
                        {!hosted && pack.category === "Custom" && (
                          <button
                            type="button"
                            onClick={() =>
                              void api.deleteSkydiveAppPack(pack.id).then(() => onRefreshPacks())
                            }
                            aria-label={`Remove ${pack.name}`}
                            className="btn-press rounded-lg p-1 text-slate-500 hover:text-rose-400 hover:bg-white/5"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {pack.actions.map((act) => (
                          <button
                            key={act.label}
                            type="button"
                            disabled={!ready || busy}
                            onClick={() => {
                              onRunGoal(act.goal || act.triggers[0] || `Open ${pack.name}`);
                              onClose();
                            }}
                            className="btn-press inline-flex items-center gap-1 rounded-full border border-white/12 bg-white/[0.04] hover:border-emerald-500/50 hover:text-emerald-300 disabled:opacity-45 px-2.5 py-1 text-[11px] text-slate-200 transition-colors"
                          >
                            <Play className="h-2.5 w-2.5 fill-current text-emerald-400" />
                            <span>{act.label}{web && webAction(act.goal).desktop ? " · PC" : ""}</span>
                          </button>
                        ))}
                      </div>
                    </div>
                  ))}
                </>
              )}

              {tab === "installed" && (
                <>
                  <div className="flex items-center gap-2">
                    <div className="relative flex-1">
                      <Search className="h-3.5 w-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
                      <input
                        type="text"
                        value={filter}
                        onChange={(e) => setFilter(e.target.value)}
                        placeholder="Search 400+ installed Windows apps..."
                        className="w-full rounded-full border border-white/12 bg-[#121722] pl-8 pr-3 py-1.5 text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-emerald-500"
                      />
                    </div>
                    <button
                      type="button"
                      onClick={onRefreshCatalog}
                      disabled={catalogLoading}
                      className="btn-press rounded-full border border-white/12 bg-white/5 px-2.5 py-1.5 text-[11px] text-slate-300 inline-flex items-center gap-1"
                    >
                      <RefreshCw className={`h-3 w-3 ${catalogLoading ? "animate-spin" : ""}`} />
                    </button>
                  </div>

                  <div className="grid grid-cols-1 gap-1.5">
                    {filteredApps.map((item: SkydiveCatalogItem) => (
                      <div
                        key={`${item.kind}-${item.name}-${item.launch}`}
                        className="flex items-center justify-between gap-2 rounded-xl border border-white/8 bg-[#121722] px-3 py-2"
                      >
                        <button
                          type="button"
                          onClick={() => {
                            onFillGoal(`Open ${item.name}`);
                            onClose();
                          }}
                          className="min-w-0 flex-1 text-left"
                        >
                          <div className="text-xs font-medium text-white truncate">{item.name}</div>
                          <div className="text-[10px] font-mono text-slate-500 uppercase">{item.kind}</div>
                        </button>
                        <button
                          type="button"
                          disabled={!ready || busy}
                          onClick={() => {
                            onRunGoal(`Open ${item.name}`);
                            onClose();
                          }}
                          className="btn-press rounded-full bg-emerald-500/15 border border-emerald-500/35 hover:bg-emerald-500 hover:text-black text-emerald-300 px-2.5 py-1 text-[10px] font-semibold inline-flex items-center gap-1"
                        >
                          <Play className="h-2.5 w-2.5 fill-current" />
                          Run
                        </button>
                      </div>
                    ))}
                  </div>
                </>
              )}

              {tab === "windows" && (
                <div className="space-y-1.5">
                  {(catalog?.open_windows ?? []).map((win) => (
                    <button
                      key={`${win.hwnd}-${win.title}`}
                      type="button"
                      onClick={() => {
                        onRunGoal(`Focus or switch to ${win.title}`);
                        onClose();
                      }}
                      className="btn-press w-full text-left rounded-xl border border-white/10 bg-[#121722] hover:border-emerald-500/50 px-3 py-2.5 flex items-center justify-between gap-2"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <AppWindow className="h-3.5 w-3.5 text-emerald-400 shrink-0" />
                        <div className="min-w-0">
                          <div className="text-xs font-medium text-white truncate">{win.title}</div>
                          <div className="text-[10px] font-mono text-slate-500">{win.process}</div>
                        </div>
                      </div>
                      {win.foreground && (
                        <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[9px] font-mono text-emerald-300 shrink-0">
                          ACTIVE
                        </span>
                      )}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </motion.aside>
        </div>
      )}
    </AnimatePresence>
  );
}

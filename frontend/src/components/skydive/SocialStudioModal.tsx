import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  Check,
  Copy,
  ExternalLink,
  Film,
  Image as ImageIcon,
  Loader2,
  Search,
  Send,
  Share2,
  Sparkles,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../../lib/api";
import type { SocialMediaItem, SocialPostDraft } from "../../lib/types";

const ALL_PLATFORMS = [
  { id: "reddit", label: "Reddit" },
  { id: "x", label: "X / Twitter" },
  { id: "instagram", label: "Instagram" },
  { id: "linkedin", label: "LinkedIn" },
  { id: "facebook", label: "Facebook" },
  { id: "threads", label: "Threads" },
  { id: "bluesky", label: "Bluesky" },
  { id: "youtube", label: "YouTube" },
] as const;

interface SocialStudioModalProps {
  open: boolean;
  onClose: () => void;
  webMode: boolean;
  initialTopic?: string;
}

export function SocialStudioModal({ open, onClose, webMode, initialTopic = "" }: SocialStudioModalProps) {
  const prefersReducedMotion = useReducedMotion();
  const [topic, setTopic] = useState(initialTopic);
  const [platforms, setPlatforms] = useState<string[]>(["reddit", "x", "instagram"]);
  const [subreddit, setSubreddit] = useState("r/opensource");
  const [tone, setTone] = useState("engaging");
  const [autoMedia, setAutoMedia] = useState(true);
  const [mediaKind, setMediaKind] = useState<"any" | "image" | "video">("any");
  const [folder, setFolder] = useState("");
  const [mediaQuery, setMediaQuery] = useState("");
  const [mediaItems, setMediaItems] = useState<SocialMediaItem[]>([]);
  const [selectedPaths, setSelectedPaths] = useState<string[]>([]);
  const [drafts, setDrafts] = useState<SocialPostDraft[]>([]);
  const [busy, setBusy] = useState(false);
  const [mediaLoading, setMediaLoading] = useState(false);
  const [providerUsed, setProviderUsed] = useState("");
  const [notice, setNotice] = useState("");
  const [copiedKey, setCopiedKey] = useState("");

  useEffect(() => {
    if (open && initialTopic && !topic) setTopic(initialTopic);
  }, [open, initialTopic, topic]);

  const loadMedia = async (q = mediaQuery, k = mediaKind, f = folder) => {
    if (webMode) return;
    setMediaLoading(true);
    try {
      const res = await api.searchSocialMedia({ query: q, kind: k, folder: f, limit: 16 });
      setMediaItems(res.items);
    } catch {
      setNotice("Could not scan local media folders.");
    } finally {
      setMediaLoading(false);
    }
  };

  useEffect(() => {
    if (open && !webMode) {
      void loadMedia("", mediaKind, folder);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, webMode]);

  const togglePlatform = (id: string) => {
    setPlatforms((prev) =>
      prev.includes(id) ? (prev.length > 1 ? prev.filter((p) => p !== id) : prev) : [...prev, id],
    );
  };

  const toggleMediaPath = (path: string) => {
    setSelectedPaths((prev) =>
      prev.includes(path) ? prev.filter((p) => p !== path) : [...prev, path].slice(0, 6),
    );
  };

  const handleOrganize = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!topic.trim()) return;
    setBusy(true);
    setNotice("");
    try {
      if (webMode) {
        const created: SocialPostDraft[] = platforms.map((p) => {
          const clean = topic.trim();
          const tags = clean
            .split(/\W+/)
            .filter((w) => w.length > 3)
            .slice(0, 3)
            .map((w) => "#" + w[0].toUpperCase() + w.slice(1));
          const body =
            p === "x"
              ? `${clean}\n\n${tags.join(" ")}`.slice(0, 280)
              : p === "instagram"
                ? `${clean}\n\n.\n.\n${tags.join(" ")}`
                : p === "linkedin"
                  ? `Excited to share: ${clean}\n\n• Built for speed & reliability.\n• Feedback welcome!\n\n${tags.join(" ")}`
                  : `${clean}\n\nHappy to hear your thoughts!`;
          const url =
            p === "reddit"
              ? `https://www.reddit.com/${subreddit.startsWith("r/") ? subreddit + "/" : ""}submit?title=${encodeURIComponent(clean.slice(0, 120))}&text=${encodeURIComponent(body)}`
              : p === "x"
                ? `https://x.com/intent/tweet?text=${encodeURIComponent(body)}`
                : p === "linkedin"
                  ? "https://www.linkedin.com/feed/?shareActive=true"
                  : p === "instagram"
                    ? "https://www.instagram.com/"
                    : p === "facebook"
                      ? "https://www.facebook.com/"
                      : p === "threads"
                        ? "https://www.threads.net/"
                        : p === "bluesky"
                          ? "https://bsky.app/"
                          : "https://studio.youtube.com/";
          return {
            platform: p,
            display_name: ALL_PLATFORMS.find((x) => x.id === p)?.label ?? p,
            title: p === "reddit" || p === "youtube" ? clean.slice(0, 100) : "",
            body,
            hashtags: tags,
            subreddit: p === "reddit" ? subreddit : "",
            character_limit: p === "x" ? 280 : p === "bluesky" ? 300 : p === "threads" ? 500 : 2200,
            character_count: body.length,
            composer_url: url,
            media_paths: [],
            media_note: "Connect PC to auto-attach local photos/videos.",
          };
        });
        setDrafts(created);
        setProviderUsed("web-organizer");
        setNotice("Organized drafts for web mode. Connect PC to auto-discover & stage local pics/videos.");
        return;
      }

      const res = await api.organizeSocialPosts({
        topic: topic.trim(),
        platforms,
        subreddit,
        tone,
        media_wanted: autoMedia && selectedPaths.length === 0,
        media_kind: mediaKind,
        folder_hint: folder,
        media_query: mediaQuery || topic.trim(),
        media_count: 2,
        media_paths: selectedPaths.length ? selectedPaths : undefined,
      });
      setDrafts(res.drafts);
      setProviderUsed(res.provider + (res.model ? `/${res.model}` : ""));
      if (selectedPaths.length === 0 && res.selected_media.length > 0) {
        setSelectedPaths(res.selected_media.map((m) => m.path));
      }
      if (res.suggested_media.length > 0) {
        setMediaItems(res.suggested_media);
      }
      setNotice(
        `Organized ${res.drafts.length} platform post(s) in ${res.latency_ms}ms` +
          (res.selected_media.length ? ` with ${res.selected_media.length} media file(s) matched.` : "."),
      );
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Could not organize posts.");
    } finally {
      setBusy(false);
    }
  };

  const updateDraft = (platform: string, patch: Partial<SocialPostDraft>) => {
    setDrafts((prev) =>
      prev.map((d) =>
        d.platform === platform
          ? {
              ...d,
              ...patch,
              character_count: (patch.body ?? d.body).length,
            }
          : d,
      ),
    );
  };

  const handlePrepare = async (d: SocialPostDraft, copyMode: "auto" | "text" | "media") => {
    if (webMode) {
      if (copyMode === "text") {
        await navigator.clipboard.writeText(d.title ? `${d.title}\n\n${d.body}` : d.body).catch(() => {});
        setCopiedKey(d.platform + "-text");
        setTimeout(() => setCopiedKey(""), 1600);
        return;
      }
      window.open(d.composer_url, "_blank", "noopener,noreferrer");
      return;
    }
    try {
      const res = await api.prepareSocialPost({
        platform: d.platform,
        title: d.title,
        body: d.body,
        subreddit: d.subreddit,
        media_paths: copyMode === "text" ? [] : selectedPaths,
        open_browser: true,
        copy_mode: copyMode,
      });
      setNotice(res.note);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Could not prepare composer.");
    }
  };

  const handleCopyMedia = async () => {
    if (webMode || selectedPaths.length === 0) return;
    try {
      const res = await api.copySocialMedia(selectedPaths);
      setNotice(
        res.ok
          ? `Copied ${res.copied} media file(s) to clipboard — press Ctrl+V in Reddit, X, LinkedIn, or Instagram!`
          : res.error || "Could not copy media.",
      );
    } catch {
      setNotice("Could not copy media files to clipboard.");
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
          role="dialog"
          aria-modal="true"
          aria-label="Social Post Studio"
          className="fixed inset-0 z-[80] bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        >
          <motion.div
            initial={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, transform: "scale(0.96) translateY(8px)" }}
            animate={{ opacity: 1, transform: "scale(1) translateY(0px)" }}
            exit={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, transform: "scale(0.97) translateY(6px)" }}
            transition={{ duration: 0.2, ease: [0.23, 1, 0.32, 1] }}
            className="w-full max-w-4xl max-h-[90vh] overflow-y-auto rounded-[28px] border border-white/12 bg-[#0c152e] p-6 text-slate-100 shadow-[0_32px_90px_rgba(0,0,0,0.75)] space-y-5"
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="h-10 w-10 rounded-2xl bg-sky-500/15 border border-sky-400/35 flex items-center justify-center">
                  <Share2 className="h-5 w-5 text-sky-300" />
                </div>
                <div>
                  <h2 className="text-base font-semibold tracking-tight text-white">
                    Social Post Studio
                  </h2>
                  <p className="text-xs text-slate-400">
                    Organize tailored posts for Reddit, X, Instagram &amp; more, auto-match local pics/videos, and stage into signed-in composers.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={onClose}
                aria-label="Close Social Post Studio"
                className="rounded-full p-1.5 text-slate-400 hover:bg-white/10 hover:text-white active:scale-[0.97]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <form onSubmit={(e) => void handleOrganize(e)} className="space-y-4">
              <div className="flex flex-wrap gap-1.5">
                {ALL_PLATFORMS.map((p) => {
                  const active = platforms.includes(p.id);
                  return (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => togglePlatform(p.id)}
                      className={`rounded-full border px-3 py-1.5 text-xs font-medium transition-colors active:scale-[0.97] ${
                        active
                          ? "border-sky-400/70 bg-sky-500/20 text-sky-200"
                          : "border-white/10 bg-white/[0.03] text-slate-400 hover:text-white"
                      }`}
                    >
                      {p.label}
                    </button>
                  );
                })}
              </div>

              <textarea
                rows={3}
                value={topic}
                onChange={(e) => setTopic(e.target.value)}
                placeholder="Tell Skydive what to post — e.g. Launching Windows Skydive v1.2, a free open-source desktop AI with a silent Alt+Space overlay, write-anywhere typing, and persistent alarms!"
                className="w-full rounded-2xl border border-white/12 bg-[#070b18] px-4 py-3 text-sm text-white placeholder:text-slate-500 focus:outline-none focus:border-sky-400"
              />

              <div className="flex flex-wrap items-center gap-3 text-xs">
                {platforms.includes("reddit") && (
                  <label className="flex items-center gap-2 text-slate-300">
                    Subreddit
                    <input
                      value={subreddit}
                      onChange={(e) => setSubreddit(e.target.value)}
                      className="w-36 rounded-lg border border-white/12 bg-[#070b18] px-2.5 py-1.5 text-xs text-white"
                      placeholder="r/opensource"
                    />
                  </label>
                )}
                <label className="flex items-center gap-2 text-slate-300">
                  Tone
                  <select
                    value={tone}
                    onChange={(e) => setTone(e.target.value)}
                    className="rounded-lg border border-white/12 bg-[#070b18] px-2.5 py-1.5 text-xs text-white"
                  >
                    <option value="engaging">Engaging</option>
                    <option value="professional">Professional</option>
                    <option value="casual">Casual</option>
                    <option value="concise">Concise</option>
                    <option value="launch announcement">Launch Announcement</option>
                  </select>
                </label>
                {!webMode && (
                  <label className="flex items-center gap-1.5 text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={autoMedia}
                      onChange={(e) => setAutoMedia(e.target.checked)}
                      className="accent-sky-400"
                    />
                    Auto-pick matching pics/videos
                  </label>
                )}
                <button
                  type="submit"
                  disabled={busy || !topic.trim()}
                  className="ml-auto inline-flex items-center gap-1.5 rounded-full bg-emerald-400 hover:bg-emerald-300 disabled:opacity-50 px-5 py-2 text-xs font-semibold text-black active:scale-[0.97]"
                >
                  {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                  {busy ? "Organizing…" : "Organize Posts"}
                </button>
              </div>
            </form>

            {!webMode && (
              <div className="rounded-2xl border border-white/10 bg-white/[0.02] p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                    <ImageIcon className="h-4 w-4 text-sky-300" />
                    Local Pictures &amp; Videos ({selectedPaths.length} selected)
                  </span>
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <select
                      value={folder}
                      onChange={(e) => {
                        setFolder(e.target.value);
                        void loadMedia(mediaQuery, mediaKind, e.target.value);
                      }}
                      className="rounded-lg border border-white/12 bg-[#070b18] px-2 py-1 text-xs text-white"
                    >
                      <option value="">All folders</option>
                      <option value="screenshots">Screenshots</option>
                      <option value="pictures">Pictures</option>
                      <option value="videos">Videos</option>
                      <option value="downloads">Downloads</option>
                      <option value="desktop">Desktop</option>
                    </select>
                    <select
                      value={mediaKind}
                      onChange={(e) => {
                        const k = e.target.value as "any" | "image" | "video";
                        setMediaKind(k);
                        void loadMedia(mediaQuery, k, folder);
                      }}
                      className="rounded-lg border border-white/12 bg-[#070b18] px-2 py-1 text-xs text-white"
                    >
                      <option value="any">Pics + Videos</option>
                      <option value="image">Images only</option>
                      <option value="video">Videos only</option>
                    </select>
                    <div className="flex items-center gap-1 rounded-lg border border-white/12 bg-[#070b18] px-2 py-1">
                      <Search className="h-3 w-3 text-slate-400" />
                      <input
                        value={mediaQuery}
                        onChange={(e) => setMediaQuery(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            void loadMedia(mediaQuery, mediaKind, folder);
                          }
                        }}
                        placeholder="Search filename…"
                        className="w-28 bg-transparent text-xs text-white focus:outline-none"
                      />
                    </div>
                    {selectedPaths.length > 0 && (
                      <button
                        type="button"
                        onClick={() => void handleCopyMedia()}
                        className="rounded-full border border-sky-400/50 bg-sky-500/15 px-3 py-1 text-xs text-sky-200 active:scale-[0.97]"
                      >
                        Copy {selectedPaths.length} file(s) (Ctrl+V)
                      </button>
                    )}
                  </div>
                </div>
                {mediaLoading ? (
                  <p className="text-xs text-slate-400">Scanning Pictures, Screenshots, Videos, Downloads &amp; Desktop…</p>
                ) : mediaItems.length === 0 ? (
                  <p className="text-xs text-slate-500">No matching images or videos found in your media folders.</p>
                ) : (
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 max-h-48 overflow-y-auto pr-1">
                    {mediaItems.map((m) => {
                      const sel = selectedPaths.includes(m.path);
                      return (
                        <button
                          key={m.id}
                          type="button"
                          onClick={() => toggleMediaPath(m.path)}
                          className={`group relative rounded-xl border overflow-hidden text-left transition-colors active:scale-[0.97] ${
                            sel ? "border-emerald-400 ring-1 ring-emerald-400/60" : "border-white/10 hover:border-white/25"
                          }`}
                        >
                          {m.kind === "image" ? (
                            <img
                              src={api.getSocialMediaPreviewUrl(m.path)}
                              alt={m.name}
                              loading="lazy"
                              className="h-20 w-full object-cover bg-slate-900"
                            />
                          ) : (
                            <div className="h-20 w-full grid place-items-center bg-slate-900 text-sky-300">
                              <Film className="h-6 w-6" />
                            </div>
                          )}
                          <div className="p-1.5 bg-[#070b18]/90">
                            <div className="text-[10px] text-white truncate">{m.name}</div>
                            <div className="text-[9px] text-slate-400 truncate">
                              {m.folder} · {m.match_reason}
                            </div>
                          </div>
                          {sel && (
                            <span className="absolute top-1.5 right-1.5 grid h-5 w-5 place-items-center rounded-full bg-emerald-400 text-black">
                              <Check className="h-3 w-3" />
                            </span>
                          )}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            )}

            {notice && (
              <div role="status" className="rounded-xl border border-sky-400/30 bg-sky-500/10 px-3.5 py-2 text-xs text-sky-100">
                {notice}
              </div>
            )}

            {drafts.length > 0 && (
              <div className="space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs text-slate-400">
                    Organized drafts {providerUsed ? `· ${providerUsed}` : ""} · Never publishes automatically
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      drafts.forEach((d, idx) =>
                        void handlePrepare(d, idx === 0 && selectedPaths.length > 0 ? "media" : "text"),
                      );
                    }}
                    className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/50 bg-emerald-500/15 px-3.5 py-1.5 text-xs font-medium text-emerald-200 active:scale-[0.97]"
                  >
                    <Send className="h-3.5 w-3.5" /> Open All Composers
                  </button>
                </div>
                <div className="grid gap-3 md:grid-cols-2">
                  {drafts.map((d) => (
                    <div
                      key={d.platform}
                      className="rounded-2xl border border-white/10 bg-[#070b18] p-4 space-y-2.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <strong className="text-sm text-white">{d.display_name}</strong>
                        <span
                          className={`text-[10px] font-mono tabular-nums ${
                            d.character_count > d.character_limit ? "text-rose-400" : "text-slate-400"
                          }`}
                        >
                          {d.character_count}/{d.character_limit}
                        </span>
                      </div>
                      {(d.platform === "reddit" || d.platform === "youtube") && (
                        <input
                          value={d.title}
                          onChange={(e) => updateDraft(d.platform, { title: e.target.value })}
                          placeholder="Post title"
                          className="w-full rounded-lg border border-white/10 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                        />
                      )}
                      {d.platform === "reddit" && (
                        <input
                          value={d.subreddit}
                          onChange={(e) => updateDraft(d.platform, { subreddit: e.target.value })}
                          placeholder="r/opensource"
                          className="w-full rounded-lg border border-white/10 bg-slate-950 px-2.5 py-1 text-[11px] text-sky-300"
                        />
                      )}
                      <textarea
                        rows={4}
                        value={d.body}
                        onChange={(e) => updateDraft(d.platform, { body: e.target.value })}
                        className="w-full rounded-lg border border-white/10 bg-slate-950 px-2.5 py-2 text-xs text-slate-100 leading-relaxed"
                      />
                      <p className="text-[11px] text-slate-400">{d.media_note}</p>
                      <div className="flex flex-wrap gap-2">
                        <button
                          type="button"
                          onClick={() => void handlePrepare(d, "text")}
                          className="inline-flex items-center gap-1 rounded-full border border-white/12 bg-white/5 px-3 py-1.5 text-xs text-slate-200 active:scale-[0.97]"
                        >
                          {copiedKey === d.platform + "-text" ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
                          Copy Text
                        </button>
                        <button
                          type="button"
                          onClick={() => void handlePrepare(d, selectedPaths.length > 0 ? "media" : "auto")}
                          className="inline-flex items-center gap-1 rounded-full bg-sky-400 hover:bg-sky-300 px-3 py-1.5 text-xs font-semibold text-black active:scale-[0.97]"
                        >
                          <ExternalLink className="h-3 w-3" />
                          Open Composer
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

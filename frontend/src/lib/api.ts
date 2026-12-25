import type {
  CameraRpsCommitResponse,
  CameraRpsPreviewResponse,
  CameraRpsResolveResponse,
  ComposeRequest,
  ComposeResponse,
  DuplicateScanResult,
  MarkDashboard,
  MemoryEntry,
  MemoryPersona,
  MemorySnapshot,
  OrganizePlan,
  OverlayContextResponse,
  OverlayHideResponse,
  OverlayShowResponse,
  PluginItem,
  ProactiveConfig,
  ProactiveSnapshot,
  ResearchAgent,
  ResearchTask,
  RoutineItem,
  RoutinesSnapshot,
  SafeFileItem,
  SkydiveAppPack,
  SkydiveCatalogResponse,
  SkydiveReceiptVerification,
  SkydiveSessionItem,
  SkydiveSetupResponse,
  SkydiveStatusResponse,
  WakeConfig,
  WakeStatus,
  WhatsAppDraftItem,
  WriteAnywhereRequest,
  WriteAnywhereResponse,
} from "./types";

import { desktopFetch } from "../hosting";
const API_BASE = "/api";

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const isFormData = init?.body instanceof FormData;
  const res = await desktopFetch(`${API_BASE}${path}`, {
    credentials: "include",
    headers: {
      ...(isFormData ? {} : { "Content-Type": "application/json" }),
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => res.statusText);
    throw new Error(`API ${res.status}: ${text}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getMarkDashboard: () => requestJson<MarkDashboard>("/skydive/mark-lviii"),
  // Memory & personalization
  getMemory: () => requestJson<MemorySnapshot>("/skydive/memory"),
  saveMemory: (payload: { category: string; key: string; value: string; tags?: string[] }) =>
    requestJson<{ ok: boolean }>("/skydive/memory", { method: "POST", body: JSON.stringify(payload) }),
  searchMemory: (query: string, category?: string) =>
    requestJson<{ results: MemoryEntry[] }>("/skydive/memory/search", { method: "POST", body: JSON.stringify({ query, category }) }),
  deleteMemory: (category: string, key: string) =>
    requestJson<{ ok: boolean; removed: boolean }>(`/skydive/memory/${encodeURIComponent(category)}/${encodeURIComponent(key)}`, { method: "DELETE" }),
  updatePersona: (payload: Partial<MemoryPersona>) =>
    requestJson<{ ok: boolean; persona: MemoryPersona }>("/skydive/memory/persona", { method: "PUT", body: JSON.stringify(payload) }),
  // Autonomous research
  listResearch: () => requestJson<{ tasks: ResearchTask[]; agents: ResearchAgent[] }>("/skydive/research"),
  startResearch: (payload: { question: string; agent?: string; minutes?: number }) =>
    requestJson<{ ok: boolean; task: ResearchTask }>("/skydive/research", { method: "POST", body: JSON.stringify(payload) }),
  getResearch: (taskId: string) => requestJson<{ task: ResearchTask }>(`/skydive/research/${encodeURIComponent(taskId)}`),
  steerResearch: (taskId: string, note: string) =>
    requestJson<{ ok: boolean; task: ResearchTask }>(`/skydive/research/${encodeURIComponent(taskId)}/steer`, { method: "POST", body: JSON.stringify({ note }) }),
  cancelResearch: (taskId: string) =>
    requestJson<{ ok: boolean }>(`/skydive/research/${encodeURIComponent(taskId)}/cancel`, { method: "POST" }),
  finishResearchEarly: (taskId: string) =>
    requestJson<{ ok: boolean }>(`/skydive/research/${encodeURIComponent(taskId)}/finish`, { method: "POST" }),
  // Custom wake words
  getWakeStatus: () => requestJson<WakeStatus>("/skydive/wake"),
  updateWakeConfig: (payload: Partial<WakeConfig>) =>
    requestJson<{ ok: boolean; config: WakeConfig }>("/skydive/wake", { method: "PUT", body: JSON.stringify(payload) }),
  testWakePhrase: (transcript: string) =>
    requestJson<{ detected: boolean; phrase: string; score: number; command: string; cooled_down: boolean }>("/skydive/wake/test", { method: "POST", body: JSON.stringify({ transcript, enforce_cooldown: false }) }),
  // Proactive alerts & monitors
  getProactive: () => requestJson<ProactiveSnapshot>("/skydive/proactive"),
  updateProactiveConfig: (payload: Partial<ProactiveConfig>) =>
    requestJson<{ ok: boolean; config: ProactiveConfig }>("/skydive/proactive/config", { method: "PUT", body: JSON.stringify(payload) }),
  checkProactiveNow: () => requestJson<{ ok: boolean; alerts_fired: number; snapshot: ProactiveSnapshot }>("/skydive/proactive/check-now", { method: "POST" }),
  ackAlert: (id: string) => requestJson<{ ok: boolean }>(`/skydive/proactive/alerts/${encodeURIComponent(id)}/ack`, { method: "POST" }),
  clearAlerts: () => requestJson<{ ok: boolean; cleared: number }>("/skydive/proactive/alerts/clear", { method: "POST" }),
  addMonitor: (topic: string) => requestJson<{ ok: boolean; message: string }>("/skydive/proactive/monitors", { method: "POST", body: JSON.stringify({ topic }) }),
  removeMonitor: (slug: string) => requestJson<{ ok: boolean }>(`/skydive/proactive/monitors/${encodeURIComponent(slug)}`, { method: "DELETE" }),
  previewCheckin: () => requestJson<{ ok: boolean; period: string; prompt: string }>("/skydive/proactive/check-in", { method: "POST" }),
  // Automated routines
  getRoutines: () => requestJson<RoutinesSnapshot>("/skydive/routines"),
  createRoutine: (payload: { name: string; kind: RoutineItem["kind"]; text: string; trigger: Record<string, unknown>; quiet?: boolean; enabled?: boolean }) =>
    requestJson<{ ok: boolean; routine: RoutineItem }>("/skydive/routines", { method: "POST", body: JSON.stringify(payload) }),
  updateRoutine: (id: string, payload: Partial<RoutineItem>) =>
    requestJson<{ ok: boolean; routine: RoutineItem }>(`/skydive/routines/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(payload) }),
  deleteRoutine: (id: string) =>
    requestJson<{ ok: boolean }>(`/skydive/routines/${encodeURIComponent(id)}`, { method: "DELETE" }),
  runRoutineNow: (id: string) =>
    requestJson<{ ok: boolean; routine: string; result: string }>(`/skydive/routines/${encodeURIComponent(id)}/run`, { method: "POST" }),
  saveRoutineSettings: (quiet_hours: string) =>
    requestJson<{ ok: boolean; quiet_hours: string }>("/skydive/routines/settings", { method: "PUT", body: JSON.stringify({ quiet_hours }) }),
  // Safe AI file management
  listFiles: (folder: string) =>
    requestJson<{ folder: string; count: number; items: SafeFileItem[] }>("/skydive/files/list", { method: "POST", body: JSON.stringify({ folder }) }),
  searchFiles: (folder: string, query: string) =>
    requestJson<{ folder: string; query: string; matches: SafeFileItem[]; truncated: boolean }>("/skydive/files/search", { method: "POST", body: JSON.stringify({ folder, query }) }),
  planOrganizeFiles: (folder: string) =>
    requestJson<OrganizePlan>("/skydive/files/organize/plan", { method: "POST", body: JSON.stringify({ folder }) }),
  applyOrganizeFiles: (folder: string, moves?: OrganizePlan["moves"]) =>
    requestJson<{ ok: boolean; moved: number; errors: string[] }>("/skydive/files/organize/apply", { method: "POST", body: JSON.stringify({ folder, moves }) }),
  findDuplicateFiles: (folder: string) =>
    requestJson<DuplicateScanResult>("/skydive/files/duplicates", { method: "POST", body: JSON.stringify({ folder }) }),
  runFileAction: (payload: { action: "mkdir" | "rename" | "move" | "copy" | "trash"; path: string; destination?: string; new_name?: string }) =>
    requestJson<{ ok: boolean; summary: string; path?: string }>("/skydive/files/action", { method: "POST", body: JSON.stringify(payload) }),
  undoFileAction: () => requestJson<{ ok: boolean; summary: string }>("/skydive/files/undo", { method: "POST" }),
  getFileHistory: () => requestJson<{ history: { id: string; op: string; label: string; at: string }[] }>("/skydive/files/history"),
  // Plugins
  listPlugins: () => requestJson<{ plugins: PluginItem[] }>("/skydive/plugins"),
  reloadPlugins: () => requestJson<{ ok: boolean; plugins: PluginItem[] }>("/skydive/plugins/reload", { method: "POST" }),
  togglePlugin: (name: string, enabled: boolean) =>
    requestJson<{ ok: boolean; name: string; enabled: boolean }>(`/skydive/plugins/${encodeURIComponent(name)}/toggle`, { method: "POST", body: JSON.stringify({ enabled }) }),
  updatePluginConfig: (name: string, values: Record<string, unknown>) =>
    requestJson<{ ok: boolean; namespace: string; values: Record<string, unknown> }>(`/skydive/plugins/${encodeURIComponent(name)}/config`, { method: "PUT", body: JSON.stringify({ values }) }),
  runPlugin: (name: string, parameters: Record<string, unknown>) =>
    requestJson<{ ok: boolean; name: string; summary: string; result: unknown }>(`/skydive/plugins/${encodeURIComponent(name)}/run`, { method: "POST", body: JSON.stringify({ parameters }) }),
  getPluginTemplate: () => requestJson<{ template: string }>("/skydive/plugins/template"),
  installPlugin: (filename: string, code: string) =>
    requestJson<{ ok: boolean; file: string; name: string; error: string; enabled: boolean }>("/skydive/plugins/install", { method: "POST", body: JSON.stringify({ filename, code }) }),
  getSkydiveStatus: () => requestJson<SkydiveStatusResponse>("/skydive/status"),
  transcribeVoice: async (wavBlob: Blob): Promise<{ transcript?: string; provider?: string }> => {
    const res = await desktopFetch(`${API_BASE}/skydive/voice/transcribe`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "audio/wav" },
      body: wavBlob,
    });
    if (!res.ok) {
      const err = new Error(`API ${res.status}: ${await res.text().catch(() => res.statusText)}`) as Error & { status?: number };
      err.status = res.status;
      throw err;
    }
    return res.json() as Promise<{ transcript?: string; provider?: string }>;
  },
  getPendingAction: () => requestJson<{ draft: WhatsAppDraftItem | null }>("/skydive/whatsapp-draft"),
  getSkydiveCatalog: () => requestJson<SkydiveCatalogResponse>("/skydive/catalog"),
  startSkydiveSession: (payload: {
    goal: string;
    mode: "act" | "guide";
    max_steps?: number;
    speed_tier?: "fast" | "precision" | "frontier";
    verify_against_vault?: boolean;
    require_safety_confirmations?: boolean;
    confirm_whatsapp?: boolean;
    notify_whatsapp?: boolean;
    show_overlay?: boolean;
    auto_minimize_browser?: boolean;
  }) =>
    requestJson<{ session: SkydiveSessionItem }>("/skydive/sessions", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listSkydiveSessions: (limit = 15) =>
    requestJson<{ sessions: SkydiveSessionItem[] }>(`/skydive/sessions?limit=${limit}`),
  getSkydiveSession: (sessionId: string) =>
    requestJson<{ session: SkydiveSessionItem }>(`/skydive/sessions/${sessionId}`),
  confirmSkydiveStep: (sessionId: string, approve: boolean) =>
    requestJson<{ resolved: boolean; approved: boolean; session_id: string }>(
      `/skydive/sessions/${sessionId}/confirm`,
      {
        method: "POST",
        body: JSON.stringify({ approve }),
      }
    ),
  confirmWhatsAppDraft: (approve: boolean, action_id: string) =>
    requestJson<{ session: SkydiveSessionItem; pending_whatsapp_draft: WhatsAppDraftItem | null }>(
      "/skydive/whatsapp-draft/confirm",
      {
        method: "POST",
        body: JSON.stringify({ approve, action_id }),
      }
    ),
  abortSkydive: () =>
    requestJson<{ aborted: boolean; stopped_sessions: number }>("/skydive/abort", {
      method: "POST",
    }),
  clearSkydiveOverlay: () =>
    requestJson<{ cleared: boolean }>("/skydive/overlay/clear", {
      method: "POST",
    }),
  testGhostCursor: () =>
    requestJson<{ ok: boolean; points: number[][]; message: string }>("/skydive/overlay/test-cursor", {
      method: "POST",
    }),
  getOverlayContext: (refresh = false) =>
    requestJson<OverlayContextResponse>(`/skydive/overlay/context${refresh ? "?refresh=true" : ""}`),
  showOverlay: (target_hwnd?: number) =>
    requestJson<OverlayShowResponse>("/skydive/overlay/show", {
      method: "POST",
      body: JSON.stringify(target_hwnd ? { target_hwnd } : {}),
    }),
  hideOverlay: (restore_focus = true) =>
    requestJson<OverlayHideResponse>("/skydive/overlay/hide", {
      method: "POST",
      body: JSON.stringify({ restore_focus }),
    }),
  resizeOverlay: (width: number, height: number) =>
    requestJson<{ resized?: boolean; width?: number; height?: number }>("/skydive/overlay/resize", {
      method: "POST",
      body: JSON.stringify({ width, height }),
    }),
  composeText: (payload: ComposeRequest) =>
    requestJson<ComposeResponse>("/skydive/compose", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  writeAnywhere: (payload: WriteAnywhereRequest) =>
    requestJson<WriteAnywhereResponse>("/skydive/write", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  verifySkydiveReceipt: (sessionId: string) =>
    requestJson<SkydiveReceiptVerification>(`/skydive/sessions/${sessionId}/verify-receipt`, {
      method: "POST",
    }),
  getSkydiveDesktopStreamUrl: () => `${API_BASE}/skydive/stream-desktop`,
  getSkydiveSnapshotUrl: (nonce: number) => `${API_BASE}/skydive/snapshot?t=${nonce}`,
  getSkydiveLiveWsUrl: (
    speedTier: "fast" | "precision" | "frontier" = "precision",
    voicePreset: "Puck" | "Kore" | "Aoede" | "Charon" | "Fenrir" = "Puck"
  ) => {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    return `${proto}//${window.location.host}/api/skydive/live-ws?speed_tier=${encodeURIComponent(speedTier)}&voice=${encodeURIComponent(voicePreset)}`;
  },
  commitCameraRps: () =>
    requestJson<CameraRpsCommitResponse>("/skydive/rps/commit", { method: "POST" }),
  previewCameraRps: (image_b64: string) =>
    requestJson<CameraRpsPreviewResponse>("/skydive/rps/preview", {
      method: "POST",
      body: JSON.stringify({ image_b64 }),
    }),
  getCameraRpsBridgeStreamUrl: () => `${API_BASE}/skydive/rps/cam-stream?fps=12`,
  releaseCameraRpsBridge: () =>
    requestJson<{ released: boolean }>("/skydive/rps/release-cam", { method: "POST" }),
  resolveCameraRps: (round_id: string, image_b64: string) =>
    requestJson<CameraRpsResolveResponse>("/skydive/rps/resolve", {
      method: "POST",
      body: JSON.stringify({ round_id, image_b64 }),
    }),
  getSkydiveSetup: () => requestJson<SkydiveSetupResponse>("/skydive/setup"),
  getOverlayHotkey: () =>
    requestJson<{ hotkey: string; hotkey_active: boolean; hotkey_error: string; configured: string }>(
      "/skydive/overlay/hotkey"
    ),
  setOverlayHotkey: (hotkey: string) =>
    requestJson<{ hotkey: string; hotkey_active: boolean; hotkey_error: string; configured: string }>(
      "/skydive/overlay/hotkey",
      {
        method: "POST",
        body: JSON.stringify({ hotkey }),
      }
    ),
  saveSkydiveSetupKeys: (payload: {
    gemini_api_key?: string;
    openai_api_key?: string;
    ollama_base_url?: string;
    openai_base_url?: string;
    openai_model?: string;
    ollama_model?: string;
    ai_provider?: string;
    overlay_hotkey?: string;
  }) =>
    requestJson<SkydiveSetupResponse>("/skydive/setup/keys", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listSkydiveAppPacks: () =>
    requestJson<{ packs: SkydiveAppPack[]; count: number }>("/skydive/app-packs"),
  saveSkydiveAppPack: (payload: Partial<SkydiveAppPack> & { name: string }) =>
    requestJson<{ pack: SkydiveAppPack }>("/skydive/app-packs", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteSkydiveAppPack: (packId: string) =>
    requestJson<{ deleted: boolean; id: string }>(`/skydive/app-packs/${encodeURIComponent(packId)}`, {
      method: "DELETE",
    }),
  searchSocialMedia: (params: { query?: string; kind?: "any" | "image" | "video"; folder?: string; limit?: number } = {}) => {
    const qs = new URLSearchParams();
    if (params.query) qs.set("query", params.query);
    if (params.kind) qs.set("kind", params.kind);
    if (params.folder) qs.set("folder", params.folder);
    if (params.limit) qs.set("limit", String(params.limit));
    return requestJson<{ items: import("./types").SocialMediaItem[]; count: number }>(
      `/skydive/social/media?${qs.toString()}`
    );
  },
  getSocialMediaPreviewUrl: (path: string) =>
    `${API_BASE}/skydive/social/media-preview?path=${encodeURIComponent(path)}`,
  organizeSocialPosts: (payload: {
    topic: string;
    platforms: string[];
    subreddit?: string;
    tone?: string;
    media_wanted?: boolean;
    media_kind?: "any" | "image" | "video";
    folder_hint?: string;
    media_query?: string;
    media_count?: number;
    media_paths?: string[];
    provider?: string;
    model?: string;
  }) =>
    requestJson<import("./types").SocialOrganizeResponse>("/skydive/social/organize", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  prepareSocialPost: (payload: {
    platform: string;
    title: string;
    body: string;
    subreddit?: string;
    media_paths?: string[];
    open_browser?: boolean;
    copy_mode?: "auto" | "text" | "media";
  }) =>
    requestJson<{
      ok: boolean;
      platform: string;
      display_name: string;
      composer_url: string;
      opened_browser: boolean;
      clipboard_status: string;
      staged_media: string[];
      note: string;
    }>("/skydive/social/prepare", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  copySocialMedia: (media_paths: string[]) =>
    requestJson<{ ok: boolean; copied: number; files?: string[]; error?: string }>("/skydive/social/copy-media", {
      method: "POST",
      body: JSON.stringify({ media_paths }),
    }),
};

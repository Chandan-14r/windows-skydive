import type {
  CameraRpsCommitResponse,
  CameraRpsPreviewResponse,
  CameraRpsResolveResponse,
  ComposeRequest,
  ComposeResponse,
  OverlayContextResponse,
  OverlayHideResponse,
  OverlayShowResponse,
  SkydiveAppPack,
  SkydiveCatalogResponse,
  SkydiveReceiptVerification,
  SkydiveSessionItem,
  SkydiveSetupResponse,
  SkydiveStatusResponse,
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

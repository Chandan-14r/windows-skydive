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
};

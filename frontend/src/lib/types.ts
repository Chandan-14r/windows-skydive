export interface UserProfile {
  id: string;
  username: string;
}

export interface WhatsAppDraftItem {
  id: string;
  action: "message" | "voice" | "video" | "comment";
  contact: string;
  recipient: string;
  message: string;
  hwnd?: number;
}

export interface CameraRpsCommitResponse {
  round_id: string;
  commit_hash: string;
  algorithm: string;
}

export interface CameraRpsPreviewResponse {
  move: "rock" | "paper" | "scissors" | "moving" | "unclear";
  emoji: string;
  confidence: number;
  finger_count: number;
  note: string;
}

export interface CameraRpsResolveResponse {
  round_id: string;
  verdict: "player_win" | "ai_win" | "draw" | "unclear";
  player_move: "rock" | "paper" | "scissors" | "unclear";
  ai_move: "rock" | "paper" | "scissors";
  nonce: string;
  commit_hash: string;
  verified_sha256: string;
  proof_valid: boolean;
  confidence: number;
  observation: string;
  classifier: string;
  message: string;
}

export interface SkydiveSetupKeyInfo {
  env_var: string;
  label: string;
  required: string;
  configured: boolean;
  value?: string;
  unlocks: string;
  get_url: string;
}

export interface SkydiveSetupResponse {
  env_path: string;
  gemini_configured: boolean;
  groq_or_openai_configured: boolean;
  groq_detected: boolean;
  ai_provider?: AiProviderChoice | string;
  openai_base_url?: string;
  openai_model?: string;
  ollama_model?: string;
  overlay_hotkey?: string;
  openai_compat?: {
    configured?: boolean;
    available?: boolean;
    base_url?: string;
    model?: string;
    models?: string[];
    error?: string;
  };
  keys: SkydiveSetupKeyInfo[];
  ollama?: {
    available: boolean;
    models: string[];
    vision_models: string[];
    chat_models: string[];
  };
}

export interface SkydiveAppPackAction {
  label: string;
  goal: string;
  triggers: string[];
  kind: "launch" | "url" | "hotkey" | "press_key" | "builtin" | string;
  target?: string;
  url?: string;
  keys?: string[];
  key?: string;
  focus_app?: string;
}

export interface SkydiveAppPack {
  id: string;
  name: string;
  category: string;
  icon: string;
  process_hints: string[];
  window_keywords: string[];
  description: string;
  actions: SkydiveAppPackAction[];
}

export interface SocialMediaItem {
  id: string;
  path: string;
  name: string;
  folder: string;
  kind: "image" | "video";
  size_bytes: number;
  modified_at: string;
  match_reason: string;
}

export interface SocialPostDraft {
  platform: string;
  display_name: string;
  title: string;
  body: string;
  hashtags: string[];
  subreddit: string;
  character_limit: number;
  character_count: number;
  composer_url: string;
  media_paths: string[];
  media_note: string;
}

export interface SocialOrganizeResponse {
  ok: boolean;
  topic: string;
  provider: string;
  model: string;
  latency_ms: number;
  drafts: SocialPostDraft[];
  selected_media: SocialMediaItem[];
  suggested_media: SocialMediaItem[];
}

export interface SkydiveStatusResponse {
  ready: boolean;
  gemini_configured: boolean;
  engine_version?: string;
  opensky_integrated?: boolean;
  win32_sendinput?: boolean;
  groq_configured?: boolean;
  openai_compat_configured?: boolean;
  ai_provider?: string;
  overlay_hotkey?: string;
  indexed_apps_count?: number;
  packages: {
    mss: boolean;
    dxcam?: boolean;
    rapidocr?: boolean;
    pyautogui: boolean;
    pynput: boolean;
    pygetwindow?: boolean;
    google_genai: boolean;
  };
  live_voice_model: string;
  computer_use_models: string[];
  ollama?: {
    available: boolean;
    models: string[];
    vision_models: string[];
    chat_models: string[];
  };
  screen_width: number;
  screen_height: number;
  active_session_ids: string[];
  act_running?: boolean;
  pending_whatsapp_draft?: WhatsAppDraftItem | null;
}

export interface SkydiveCatalogItem {
  name: string;
  aliases: string[];
  launch: string;
  kind: "builtin" | "taskbar" | "desktop" | "start_app" | string;
  shortcut_path: string;
}

export interface SkydiveOpenWindowItem {
  hwnd: number;
  title: string;
  process: string;
  norm_bounds: [number, number, number, number];
  foreground: boolean;
}

export interface SkydiveCatalogResponse {
  apps: SkydiveCatalogItem[];
  taskbar_pins: SkydiveCatalogItem[];
  desktop_items: SkydiveCatalogItem[];
  open_windows: SkydiveOpenWindowItem[];
  count: number;
  cached_at: string;
}

export interface SkydiveStepItem {
  id: string;
  session_id: string;
  step_index: number;
  phase: "observe" | "guide" | "act" | "confirm" | "complete" | "abort";
  action_name: string;
  norm_x: number | null;
  norm_y: number | null;
  actual_x: number | null;
  actual_y: number | null;
  args: Record<string, unknown>;
  intent: string;
  thought_text: string;
  safety_decision: { decision?: string; explanation?: string };
  safety_status: "allowed" | "pending_user" | "approved" | "rejected" | "blocked";
  grounding_note: string;
  frame_sha256: string;
  frame_url: string;
  latency_ms: number;
  created_at: string | null;
}

export interface SkydiveReceiptCertificate {
  receipt_id: string;
  algorithm: string;
  receipt_kind: string;
  session_id: string;
  merkle_root: string;
  issued_at: string;
  summary: {
    goal: string;
    mode: "act" | "guide";
    status: string;
    step_count: number;
    model_used: string;
  };
  leaves: Array<{
    index: number;
    leaf_hash: string;
    payload: Record<string, unknown>;
  }>;
  proofs: Record<string, Array<{ hash: string; position: "left" | "right" }>>;
}

export interface SkydiveSessionItem {
  id: string;
  user_id: string | null;
  goal: string;
  mode: "act" | "guide";
  execution_target: string;
  model_used: string;
  status: "running" | "awaiting_confirmation" | "completed" | "aborted" | "error";
  screen_width: number;
  screen_height: number;
  verify_against_vault: boolean;
  notify_whatsapp: boolean;
  step_count: number;
  merkle_root: string;
  receipt: SkydiveReceiptCertificate | null;
  final_summary: string;
  error_message: string;
  created_at: string | null;
  ended_at: string | null;
  steps?: SkydiveStepItem[];
}

export interface SkydiveReceiptVerification {
  valid: boolean;
  integrity_status: "VALID" | "TAMPERED";
  expected_merkle_root: string;
  recomputed_merkle_root: string;
  tamper_reasons: string[];
  leaf_checks: Array<{
    index: number;
    leaf_type?: string;
    action_name?: string;
    valid: boolean;
    computed_hash: string;
  }>;
  checked_at: string;
}

export type AiProviderChoice = "auto" | "ollama" | "openai_compat" | "gemini";
export type ComposeMode = "compose" | "rewrite" | "answer" | "summarize";
export type ComposeTone = "neutral" | "concise" | "professional" | "friendly";

export interface OverlayTextField {
  field_id: string;
  name: string;
  control_type: string;
  norm_x: number;
  norm_y: number;
  editable?: boolean;
  is_password?: boolean;
  focused?: boolean;
  source?: string;
}

export interface OverlayTargetContext {
  hwnd: number;
  title: string;
  process_name: string;
  has_caret: boolean;
  is_whatsapp: boolean;
  is_youtube: boolean;
  text_fields: OverlayTextField[];
  captured_at: string;
}

export interface OverlayContextResponse {
  desktop_shell: "pywebview" | "browser";
  hotkey: string;
  hotkey_active: boolean;
  hotkey_error: string;
  visible: boolean;
  target: OverlayTargetContext | null;
}

export interface OverlayShowResponse {
  shown: boolean;
  mode: "pywebview" | "inline";
  context: OverlayContextResponse;
}

export interface OverlayHideResponse {
  hidden?: boolean;
  restored?: boolean;
  target_hwnd?: number;
}

export interface ComposeRequest {
  prompt: string;
  instruction?: string;
  mode?: ComposeMode;
  tone?: ComposeTone;
  target_hwnd?: number;
  target_title?: string;
  context_text?: string;
  provider?: AiProviderChoice;
  model?: string;
}

export interface ComposeResponse {
  ok: boolean;
  text: string;
  provider: string;
  model: string;
  latency_ms: number;
  error_code: string;
  error: string;
}

export interface WriteAnywhereRequest {
  text: string;
  mode: "cursor" | "target_field";
  target_hwnd?: number;
  target_hint?: string;
  field_id?: string;
  norm_x?: number;
  norm_y?: number;
  clear_before?: boolean;
  press_enter?: boolean;
  hide_overlay_first?: boolean;
  confirm_whatsapp?: boolean;
  require_safety_confirmations?: boolean;
}

export interface WriteAnywhereResponse {
  inserted: boolean;
  safety_blocked?: boolean;
  ambiguous?: boolean;
  reason?: string;
  error?: string;
  method?: string;
  target_hwnd?: number;
  target_title?: string;
  pending_draft?: WhatsAppDraftItem | null;
  requires_confirmation?: boolean;
  typed?: boolean;
  warning?: string;
}

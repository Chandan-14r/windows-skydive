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

export interface SkydiveStatusResponse {
  ready: boolean;
  gemini_configured: boolean;
  engine_version?: string;
  opensky_integrated?: boolean;
  win32_sendinput?: boolean;
  groq_configured?: boolean;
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

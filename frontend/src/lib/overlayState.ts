import type {
  ComposeMode,
  ComposeTone,
  OverlayTargetContext,
  OverlayTextField,
  WriteAnywhereRequest,
} from "./types";

export type OverlayInteractionMode = "command" | "compose";
export type OverlayEnvironment = "desktop" | "connected" | "web";

export interface OverlayCapabilities {
  env: OverlayEnvironment;
  canFetchContext: boolean;
  canComposeRemote: boolean;
  canInsertDesktop: boolean;
  canRunDesktopSession: boolean;
  canRunWebAction: boolean;
  localOnlyGuidance: string;
}

export interface OverlayKeyInput {
  key: string;
  ctrlKey: boolean;
  metaKey: boolean;
  shiftKey: boolean;
  altKey: boolean;
  isComposing?: boolean;
}

export interface OverlayKeyContext {
  hasInput: boolean;
  hasDraft: boolean;
  dictating: boolean;
  canInsert: boolean;
}

export type OverlayKeyAction = "none" | "dismiss" | "submit" | "insert";

export function isOverlayRoute(hash: string, search: string): boolean {
  if (hash === "#overlay") return true;
  if (!search) return false;
  const normalized = search.startsWith("?") ? search.slice(1) : search;
  return new URLSearchParams(normalized).get("overlay") === "1";
}

export function resolveOverlayEnvironment(isHosted: boolean, isConnected: boolean): OverlayEnvironment {
  if (!isHosted) return "desktop";
  return isConnected ? "connected" : "web";
}

export function getOverlayCapabilities(env: OverlayEnvironment): OverlayCapabilities {
  if (env === "desktop") {
    return {
      env,
      canFetchContext: true,
      canComposeRemote: true,
      canInsertDesktop: true,
      canRunDesktopSession: true,
      canRunWebAction: false,
      localOnlyGuidance: "",
    };
  }
  if (env === "connected") {
    return {
      env,
      canFetchContext: false,
      canComposeRemote: false,
      canInsertDesktop: false,
      canRunDesktopSession: true,
      canRunWebAction: false,
      localOnlyGuidance:
        "Connected mode dispatches desktop commands via paired sessions. Use the local Windows app or 127.0.0.1 dashboard for direct Write-Anywhere insertion and local compose.",
    };
  }
  return {
    env,
    canFetchContext: false,
    canComposeRemote: false,
    canInsertDesktop: false,
    canRunDesktopSession: false,
    canRunWebAction: true,
    localOnlyGuidance:
      "Web showcase runs browser commands and local draft previews. Connect your PC or open the Windows app to insert text across Windows apps.",
  };
}

export function classifyOverlayKeyDown(
  event: OverlayKeyInput,
  ctx: OverlayKeyContext,
): OverlayKeyAction {
  if (event.isComposing) return "none";
  if (event.key === "Escape") return "dismiss";
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
    return ctx.hasDraft && ctx.canInsert && !ctx.dictating ? "insert" : "none";
  }
  if (event.key === "Enter" && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey) {
    return ctx.hasInput && !ctx.dictating ? "submit" : "none";
  }
  return "none";
}

export function findSelectedOverlayField(
  target: OverlayTargetContext | null,
  selectedFieldId: string,
): OverlayTextField | null {
  if (!target || !selectedFieldId || selectedFieldId === "cursor") return null;
  return target.text_fields.find((field) => field.field_id === selectedFieldId) ?? null;
}

export function validateWriteTarget(
  text: string,
  target: OverlayTargetContext | null,
  selectedFieldId: string,
): { ok: true } | { ok: false; reason: string } {
  if (!text.trim()) {
    return { ok: false, reason: "Draft text is empty." };
  }
  const field = findSelectedOverlayField(target, selectedFieldId);
  if (field?.is_password) {
    return {
      ok: false,
      reason: "Password fields are protected and cannot be written to automatically.",
    };
  }
  return { ok: true };
}

export function buildWriteAnywherePayload(params: {
  text: string;
  selectedFieldId: string;
  target: OverlayTargetContext | null;
  pressEnter?: boolean;
  clearBefore?: boolean;
  confirmWhatsApp?: boolean;
  requireSafetyConfirmations?: boolean;
}): WriteAnywhereRequest {
  const field = findSelectedOverlayField(params.target, params.selectedFieldId);
  const targetHwnd = params.target?.hwnd && params.target.hwnd > 0 ? params.target.hwnd : undefined;

  if (field) {
    return {
      text: params.text,
      mode: "target_field",
      target_hwnd: targetHwnd,
      target_hint: field.name || field.control_type,
      field_id: field.field_id,
      norm_x: field.norm_x,
      norm_y: field.norm_y,
      clear_before: Boolean(params.clearBefore),
      press_enter: Boolean(params.pressEnter),
      hide_overlay_first: true,
      confirm_whatsapp: Boolean(params.confirmWhatsApp),
      require_safety_confirmations: params.requireSafetyConfirmations ?? true,
    };
  }

  return {
    text: params.text,
    mode: "cursor",
    target_hwnd: targetHwnd,
    clear_before: Boolean(params.clearBefore),
    press_enter: Boolean(params.pressEnter),
    hide_overlay_first: true,
    confirm_whatsapp: Boolean(params.confirmWhatsApp),
    require_safety_confirmations: params.requireSafetyConfirmations ?? true,
  };
}

export function formatTargetContextSummary(
  target: OverlayTargetContext | null,
  env: OverlayEnvironment,
): {
  appLabel: string;
  processLabel: string;
  hasCaret: boolean;
  isWhatsApp: boolean;
  isYouTube: boolean;
  protectedLabel: string | null;
} {
  if (env === "connected") {
    return {
      appLabel: "Connected PC (Paired)",
      processLabel: "Remote session",
      hasCaret: false,
      isWhatsApp: false,
      isYouTube: false,
      protectedLabel: null,
    };
  }
  if (env === "web") {
    return {
      appLabel: "Web Showcase",
      processLabel: "Browser tab",
      hasCaret: false,
      isWhatsApp: false,
      isYouTube: false,
      protectedLabel: null,
    };
  }
  if (!target || (!target.title && !target.process_name && !target.hwnd)) {
    return {
      appLabel: "No target captured",
      processLabel: "Focus an app first",
      hasCaret: false,
      isWhatsApp: false,
      isYouTube: false,
      protectedLabel: null,
    };
  }

  const cleanTitle = (target.title || "").trim();
  const proc = (target.process_name || "").trim();
  const appLabel = cleanTitle ? (cleanTitle.length > 44 ? cleanTitle.slice(0, 41) + "..." : cleanTitle) : proc || "Active window";
  const protectedLabel = target.is_whatsapp
    ? "WhatsApp Safety Gate"
    : target.is_youtube
      ? "YouTube Comment Gate"
      : null;

  return {
    appLabel,
    processLabel: proc || "Windows",
    hasCaret: Boolean(target.has_caret),
    isWhatsApp: Boolean(target.is_whatsapp),
    isYouTube: Boolean(target.is_youtube),
    protectedLabel,
  };
}

export function computeOverlayDesiredHeight(opts: {
  hasDraftCard: boolean;
  hasCommandResult: boolean;
  hasError: boolean;
  hasPendingDraft: boolean;
  composeMode: boolean;
  expandedContext: boolean;
}): number {
  let height = 224;
  if (opts.composeMode) height += 36;
  if (opts.expandedContext) height += 64;
  if (opts.hasDraftCard) height += 176;
  else if (opts.hasCommandResult) height += 84;
  if (opts.hasPendingDraft) height += 82;
  if (opts.hasError) height += 48;
  return Math.max(220, Math.min(560, height));
}

export function buildLocalShowcaseDraft(
  prompt: string,
  composeMode: ComposeMode,
  tone: ComposeTone,
  contextText?: string,
): string {
  const cleanPrompt = prompt.trim();
  const cleanContext = (contextText || "").trim();
  if (!cleanPrompt) return "";

  const opener =
    tone === "friendly"
      ? "Hi there,"
      : tone === "professional"
        ? "Hello,"
        : tone === "concise"
          ? ""
          : "Hi,";

  const closing =
    tone === "friendly"
      ? "Best,\n"
      : tone === "professional"
        ? "Best regards,"
        : "";

  if (composeMode === "summarize") {
    const source = cleanContext || cleanPrompt;
    return `Summary (${tone}):\n• ${source.slice(0, 220)}${source.length > 220 ? "..." : ""}`;
  }
  if (composeMode === "rewrite") {
    const source = cleanContext || cleanPrompt;
    return tone === "concise"
      ? source.replace(/\s+/g, " ").trim()
      : `${opener ? opener + "\n\n" : ""}${source}${closing ? "\n\n" + closing : ""}`;
  }
  if (composeMode === "answer") {
    return `${opener ? opener + "\n\n" : ""}Regarding "${cleanPrompt}":\n\nHere is a draft reply you can review and copy.${closing ? "\n\n" + closing : ""}`;
  }
  return `${opener ? opener + "\n\n" : ""}${cleanPrompt}${cleanContext ? `\n\nContext: ${cleanContext}` : ""}${closing ? "\n\n" + closing : ""}`;
}

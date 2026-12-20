import { test } from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

async function loadTs(specifier) {
  try {
    return await import(specifier);
  } catch (err) {
    if (!err || err.code !== "ERR_UNKNOWN_FILE_EXTENSION") throw err;
    const ts = (await import("typescript")).default;
    const source = await readFile(new URL(specifier, import.meta.url), "utf8");
    const { outputText } = ts.transpileModule(source, {
      compilerOptions: {
        module: ts.ModuleKind.ESNext,
        target: ts.ScriptTarget.ES2022,
      },
    });
    return import(`data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`);
  }
}

const {
  buildLocalShowcaseDraft,
  buildWriteAnywherePayload,
  classifyOverlayKeyDown,
  computeOverlayDesiredHeight,
  formatTargetContextSummary,
  getOverlayCapabilities,
  isOverlayRoute,
  resolveOverlayEnvironment,
  validateWriteTarget,
} = await loadTs("./src/lib/overlayState.ts");

test("isOverlayRoute detects #overlay and ?overlay=1 without false positives", () => {
  assert.equal(isOverlayRoute("#overlay", ""), true);
  assert.equal(isOverlayRoute("", "?overlay=1"), true);
  assert.equal(isOverlayRoute("#app", "?foo=bar"), false);
  assert.equal(isOverlayRoute("", ""), false);
});

test("environment capabilities strictly guard hosted and connected modes", () => {
  const desktop = getOverlayCapabilities(resolveOverlayEnvironment(false, false));
  assert.equal(desktop.canFetchContext, true);
  assert.equal(desktop.canComposeRemote, true);
  assert.equal(desktop.canInsertDesktop, true);
  assert.equal(desktop.canRunDesktopSession, true);

  const paired = getOverlayCapabilities(resolveOverlayEnvironment(true, true));
  assert.equal(paired.canFetchContext, false);
  assert.equal(paired.canComposeRemote, false);
  assert.equal(paired.canInsertDesktop, false);
  assert.equal(paired.canRunDesktopSession, true);
  assert.match(paired.localOnlyGuidance, /Connected mode/i);

  const web = getOverlayCapabilities(resolveOverlayEnvironment(true, false));
  assert.equal(web.canFetchContext, false);
  assert.equal(web.canComposeRemote, false);
  assert.equal(web.canInsertDesktop, false);
  assert.equal(web.canRunDesktopSession, false);
  assert.equal(web.canRunWebAction, true);
});

test("keyboard shortcuts support silent Enter, Shift+Enter, Ctrl+Enter, and Esc", () => {
  const baseKey = { ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, isComposing: false };

  assert.equal(
    classifyOverlayKeyDown(
      { ...baseKey, key: "Enter" },
      { hasInput: true, hasDraft: false, dictating: false, canInsert: true },
    ),
    "submit",
  );
  assert.equal(
    classifyOverlayKeyDown(
      { ...baseKey, key: "Enter", shiftKey: true },
      { hasInput: true, hasDraft: true, dictating: false, canInsert: true },
    ),
    "none",
  );
  assert.equal(
    classifyOverlayKeyDown(
      { ...baseKey, key: "Enter", ctrlKey: true },
      { hasInput: true, hasDraft: true, dictating: false, canInsert: true },
    ),
    "insert",
  );
  assert.equal(
    classifyOverlayKeyDown(
      { ...baseKey, key: "Enter", ctrlKey: true },
      { hasInput: true, hasDraft: true, dictating: false, canInsert: false },
    ),
    "none",
  );
  assert.equal(
    classifyOverlayKeyDown(
      { ...baseKey, key: "Escape" },
      { hasInput: false, hasDraft: false, dictating: false, canInsert: false },
    ),
    "dismiss",
  );
  assert.equal(
    classifyOverlayKeyDown(
      { ...baseKey, key: "Enter", isComposing: true },
      { hasInput: true, hasDraft: true, dictating: false, canInsert: true },
    ),
    "none",
  );
});

test("write-anywhere payload builder targets cursor or visible field and blocks password fields", () => {
  const target = {
    hwnd: 4242,
    title: "Untitled - Notepad",
    process_name: "notepad.exe",
    has_caret: true,
    is_whatsapp: false,
    is_youtube: false,
    captured_at: "2026-12-20T05:30:00Z",
    text_fields: [
      {
        field_id: "f-editor",
        name: "Text Editor",
        control_type: "Document",
        norm_x: 500,
        norm_y: 420,
        editable: true,
        is_password: false,
      },
      {
        field_id: "f-pass",
        name: "Password",
        control_type: "Edit",
        norm_x: 500,
        norm_y: 620,
        editable: true,
        is_password: true,
      },
    ],
  };

  const cursorReq = buildWriteAnywherePayload({
    text: "Hello from Skydive",
    selectedFieldId: "cursor",
    target,
  });
  assert.equal(cursorReq.mode, "cursor");
  assert.equal(cursorReq.target_hwnd, 4242);
  assert.equal(cursorReq.hide_overlay_first, true);

  const fieldReq = buildWriteAnywherePayload({
    text: "Targeted text",
    selectedFieldId: "f-editor",
    target,
  });
  assert.equal(fieldReq.mode, "target_field");
  assert.equal(fieldReq.field_id, "f-editor");
  assert.equal(fieldReq.norm_x, 500);
  assert.equal(fieldReq.norm_y, 420);
  assert.equal(fieldReq.target_hint, "Text Editor");

  assert.equal(validateWriteTarget("   ", target, "cursor").ok, false);
  const passCheck = validateWriteTarget("secret", target, "f-pass");
  assert.equal(passCheck.ok, false);
  assert.match(passCheck.reason, /Password fields are protected/i);
  assert.equal(validateWriteTarget("Safe note", target, "f-editor").ok, true);
});

test("target summary, resize clamping, and zero-mic showcase compose draft work cleanly", () => {
  const waSummary = formatTargetContextSummary(
    {
      hwnd: 101,
      title: "WhatsApp",
      process_name: "WhatsApp.exe",
      has_caret: true,
      is_whatsapp: true,
      is_youtube: false,
      text_fields: [],
      captured_at: "",
    },
    "desktop",
  );
  assert.equal(waSummary.hasCaret, true);
  assert.equal(waSummary.protectedLabel, "WhatsApp Safety Gate");

  const minH = computeOverlayDesiredHeight({
    hasDraftCard: false,
    hasCommandResult: false,
    hasError: false,
    hasPendingDraft: false,
    composeMode: false,
    expandedContext: false,
  });
  assert.ok(minH >= 220 && minH <= 560);

  const maxH = computeOverlayDesiredHeight({
    hasDraftCard: true,
    hasCommandResult: true,
    hasError: true,
    hasPendingDraft: true,
    composeMode: true,
    expandedContext: true,
  });
  assert.ok(maxH >= 220 && maxH <= 560);

  const draft = buildLocalShowcaseDraft("Thank Sarah for the design review", "compose", "professional");
  assert.match(draft, /Thank Sarah for the design review/);
  assert.match(draft, /Best regards/);
});

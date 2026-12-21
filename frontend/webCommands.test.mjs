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

const { webAction } = await loadTs("./src/lib/webCommands.ts");

test("browser destinations use exact known sites", () => {
  assert.equal(webAction("Hey Skydive, open YouTube!").url, "https://www.youtube.com");
  assert.equal(webAction("Open my Git Hub repos").url, "https://github.com/repos");
  assert.equal(webAction("Open WhatsApp Beta").url, "https://web.whatsapp.com");
  for (const cmd of ["open javascript:alert(1)", "open github.com.example.net", "open WhatsApp and send hi", "unknown"]) {
    assert.equal(webAction(cmd).url, undefined);
  }
});

test("search terms are encoded", () => {
  assert.equal(webAction("search YouTube for jazz & tea").url, "https://www.youtube.com/results?search_query=jazz%20%26%20tea");
  assert.equal(webAction("search for parks on Google Maps").url, "https://www.google.com/maps/search/?api=1&query=parks");
  assert.equal(webAction("search Reddit for Windows 11").url, "https://www.reddit.com/search/?q=Windows%2011");
  assert.equal(webAction("search Wikipedia for Python").url, "https://en.wikipedia.org/w/index.php?search=Python");
  assert.equal(webAction("search Stack Overflow for React hooks").url, "https://stackoverflow.com/search?q=React%20hooks");
});

test("expanded known sites work cleanly", () => {
  assert.equal(webAction("open Claude").url, "https://claude.ai");
  assert.equal(webAction("open Notion").url, "https://www.notion.so");
  assert.equal(webAction("open Google Calendar").url, "https://calendar.google.com");
  assert.equal(webAction("compute 144 ÷ 12").reply, "12");
});

test("do not fake desktop actions or eval user input", () => {
  assert.ok(webAction("click the second video").desktop);
  assert.ok(webAction("call someone").desktop);
  assert.equal(webAction("calculate 256 × 16").reply, "4096");
  assert.equal(webAction("calculate 0 / 0").url, undefined);
  assert.ok(webAction("app packs").packs);
});

test("social posting commands route cleanly", () => {
  assert.ok(webAction("tweet about launching Windows Skydive").url.startsWith("https://x.com/intent/tweet?text="));
  assert.ok(webAction("post to reddit about Windows Skydive").url.startsWith("https://www.reddit.com/submit?"));
  assert.ok(webAction("post to reddit, instagram and twitter about launch").social);
});

test("universal website access supports any valid domain and fallback search", () => {
  assert.equal(webAction("open Physics Wallah").url, "https://www.pw.live");
  assert.equal(webAction("open DP DeepSeek").url, "https://chat.deepseek.com");
  assert.equal(webAction("open linear.app").url, "https://linear.app");
  assert.equal(webAction("visit example.org").url, "https://example.org");
  assert.equal(webAction("open github.com.example.net").url, undefined);
  assert.equal(
    webAction("open MyCollegePortal website").url,
    "https://www.google.com/search?q=MyCollegePortal",
  );
  assert.equal(
    webAction("visit RareBrandSite").url,
    "https://www.google.com/search?q=RareBrandSite",
  );
});

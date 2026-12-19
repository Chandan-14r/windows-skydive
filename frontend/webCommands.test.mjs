import {test} from "node:test";
import assert from "node:assert/strict";
import {webAction} from "./src/lib/webCommands.ts";

test("browser destinations use exact known sites",()=>{
  assert.equal(webAction("Hey Skydive, open YouTube!").url,"https://www.youtube.com");
  assert.equal(webAction("Open my Git Hub repos").url,"https://github.com/repos");
  assert.equal(webAction("Open WhatsApp Beta").url,"https://web.whatsapp.com");
  for (const cmd of ["open javascript:alert(1)","open github.com.example.net","open WhatsApp and send hi","unknown"]) {
    assert.equal(webAction(cmd).url,undefined);
  }
});
test("search terms are encoded",()=>{
  assert.equal(webAction("search YouTube for jazz & tea").url,"https://www.youtube.com/results?search_query=jazz%20%26%20tea");
  assert.equal(webAction("search for parks on Google Maps").url,"https://www.google.com/maps/search/?api=1&query=parks");
});
test("do not fake desktop actions or eval user input",()=>{
  assert.ok(webAction("click the second video").desktop);
  assert.ok(webAction("call someone").desktop);
  assert.equal(webAction("calculate 256 × 16").reply,"4096");
  assert.equal(webAction("calculate 0 / 0").url,undefined);
  assert.ok(webAction("app packs").packs);
});

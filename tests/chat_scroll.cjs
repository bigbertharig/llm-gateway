// Run with playwright-core on NODE_PATH and CHROME_PATH pointing to Chrome.
// Uses the actual dashboard renderer and CSS, with no live network or sign-in.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");

async function check() {
  const browser = await chromium.launch({executablePath: process.env.CHROME_PATH});
  try {
    const page = await browser.newPage();
    const assets = path.resolve(__dirname, "../src/llm_gateway/dashboard/static");
    await page.route("**/*", route => {
      const url = new URL(route.request().url());
      if (url.pathname.includes("/api/")) return route.fulfill({status: 404, json: {}});
      const file = url.pathname === "/dashboard/cloud" ? "index.html" : path.basename(url.pathname);
      return route.fulfill({path: path.join(assets, file)});
    });
    for (const width of [1280, 390]) {
      await page.setViewportSize({width, height: 800});
      await page.goto("http://localhost/dashboard/cloud");
      const errors = await page.evaluate(async () => {
        document.body.innerHTML = '<div id="coding-layout" style="display:block">' +
          '<div id="chat-messages" class="chat-messages" style="height:400px;max-width:760px">' +
          '<div class="chat-turn-timeline"></div></div></div>';
        const box = document.querySelector("#chat-messages");
        const turn = {id: "turn", created_at: "2026-01-01T00:00:00Z",
          prompt: "A very long request that wraps over many lines. ".repeat(500)};
        const events = [], failures = [];
        renderCodexTurnTimeline(box.firstChild, turn, events);
        box.scrollTop = box.scrollHeight;
        if (box.scrollTop < 1000) throw Error("Expected a multi-screen prompt");
        for (let i = 0; i < 16; i++) {
          if (i === 8) box.scrollTop -= 650;
          if (i === 12) box.scrollTop = box.scrollHeight;
          const before = captureTranscriptPosition(box);
          events.push({received_at: new Date().toISOString(),
            item: {type: "agentMessage", id: "event" + i, text: "Update " + i}});
          renderCodexTurnTimeline(box.firstChild, turn, events);
          restoreTranscriptPosition(box, before);
          // Deferred layout can invalidate an apparently correct synchronous scrollTop.
          for (let frame = 0; frame < 3; frame++) await new Promise(requestAnimationFrame);
          const expected = i >= 8 && i < 12 ? before.top : box.scrollHeight - box.clientHeight;
          if (Math.abs(box.scrollTop - expected) > 1) failures.push({i, expected, actual: box.scrollTop});
        }
        return failures;
      });
      assert.deepEqual(errors, [], "Unexpected scroll changes at " + width + "px: " + JSON.stringify(errors));
    }
  } finally {
    await browser.close();
  }
}
check().catch(error => { console.error(error); process.exitCode = 1; });

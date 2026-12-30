// Run with playwright-core on NODE_PATH and CHROME_PATH pointing to Chrome.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");

async function check() {
  const browser = await chromium.launch({executablePath: process.env.CHROME_PATH});
  try {
    const page = await browser.newPage({viewport: {width:1440, height:900}});
    page.setDefaultTimeout(5000);
    let enabled = true;
    const errors = [], frames = [];
    page.on("pageerror", e => errors.push(e.message));
    const assets = path.resolve(__dirname, "../src/llm_gateway/dashboard/static");
    const conversations = ["a","b","c"].map(id => ({id, mode:"coding", cwd:"work", model:"Codex",
      provider:"codex", title:id, messages:[], events:[], historical_turns:[], last_turn:null}));
    await page.routeWebSocket("**/dashboard/terminal", ws => {
      ws.onMessage(message => {
        const data = JSON.parse(message);
        frames.push(data);
        if (data.root) ws.send("PowerShell ready");
      });
    });
    await page.route("**/*", route => {
      const url = new URL(route.request().url());
      if (url.pathname === "/dashboard/terminal/status") return route.fulfill({json:{enabled}});
      if (url.pathname.includes("/api/")) {
        const api = url.pathname.split("/api/")[1], file = url.searchParams.get("path");
        const json = ({
          "chat/conversations": {conversations},
          "chat/workspaces": {workspaces:["work"]},
          "chat/workspaces/tree": {entries:[]},
          "chat/workspaces/file": {path:file, content:"sample body", truncated:false},
          "chat/options": {models:[]}
        })[api] || conversations.find(c => api === "chat/conversations/" + c.id);
        return route.fulfill({status:json ? 200 : 404, json:json || {}});
      }
      if (!url.pathname.startsWith("/dashboard/")) return route.fulfill({status:404,json:{}});
      const file = /^\/dashboard\/\w+$/.test(url.pathname) ? "index.html" : path.basename(url.pathname);
      return route.fulfill({path:path.join(assets,file)});
    });
    await page.goto("http://127.0.0.1:18444/dashboard/coding");
    await page.waitForFunction(() => codingExplorerRoot === "work");
    await page.evaluate(async () => {
      for (const id of ["a","b","c"]) await openChat(id);
      movePaneTab("chat:b", true);
      await openChat("a");
    });
    await page.reload();
    await page.waitForFunction(() => displayedChatId === "a" && sideSnapshot?.id === "b");
    await page.evaluate(async () => {
      for (const file of ["one","two","three"]) await loadCodingFile(file);
      movePaneTab("file:two", false);
      await loadCodingFile("one");
      show("chat");
    });
    await page.reload();
    await page.click('nav [data-tab="coding"]');
    const restored = () => page.waitForFunction(() => displayedChatId === "a" &&
      codingFile?.path === "one" && rightFile?.path === "two" && !sideId);
    await restored();
    await page.click('nav [data-tab="cloud"]');
    await page.click('nav [data-tab="coding"]');
    await restored();
    assert.deepEqual(await page.evaluate(() => codingDocumentOrder), ["file:one","file:three","file:two"]);
    await page.click("#coding-open-terminal");
    await page.waitForFunction(() => document.querySelector("#coding-terminal").innerText.includes("PowerShell ready"));
    await page.keyboard.type("pwd");
    await page.click('[title="one"] .coding-editor-tab-label');
    await page.click("#coding-open-terminal");
    assert.equal(frames.filter(frame => frame.root === "work").length, 1);
    assert.equal(frames.map(frame => frame.input || "").join(""), "pwd");
    await page.click('[aria-label="Close PowerShell"]');
    await page.reload();
    await page.waitForFunction(() => codingDocuments.size === 3);
    assert.equal(await page.evaluate(() => codingDocuments.has("terminal")), false);
    enabled = false;
    await page.reload();
    await page.waitForFunction(() => codingDocuments.size === 3);
    assert.equal(await page.locator("#coding-open-terminal").isVisible(), false);
    assert.deepEqual(errors, []);
    console.log("PASS: split chats, file selection and order, navigation, refresh, terminal input and close");
  } finally { await browser.close(); }
}
check().catch(error => { console.error(error); process.exitCode = 1; });

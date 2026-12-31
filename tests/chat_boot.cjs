// Run with node tests/chat_boot.cjs from the Gateway checkout.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const source = fs.readFileSync("src/llm_gateway/dashboard/static/dashboard-chat.js", "utf8");
new (require("node:vm").Script)(source);
function part(start,end) {
  const a=source.indexOf(start), b=source.indexOf(end,a);
  assert(a>=0 && b>a);
  return source.slice(a,b);
}
const bootCode = part("const boots = new Map()", '$("#chat-retry").onclick');
assert(!bootCode.includes("toast("));
const summary = part('if (c.last_turn_state === "running" || bootPending', '\n  }');
const nodes = new Map(), storage = new Map(), timers = new Map();
const chatId = "demo", chatBoundModel = "flash", rigConfigured = true;
let chatBusy,chatOptionsAt,posts=0,reply,status;
const busyChats=new Set(),chatLoadInfo=new Map([["flash",{model:"Flash Next",ready:false}]]);
const document={hidden:false,createElement:()=>({setAttribute(){}})};
const sessionStorage={getItem:key=>storage.get(key)||null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)};
function $(key) {
  if (!nodes.has(key) && key !== "#chat-boot") nodes.set(key,{before(line){nodes.set("#"+line.id,line);}});
  return nodes.get(key);
}
const setTimeout=(cb,ms)=>{timers.set(ms,cb);return ms;}, clearTimeout=ms=>timers.delete(ms);
const setInterval=setTimeout,clearInterval=clearTimeout;
const loadEstimate=()=>null, noop=()=>{}, scrollChatToEnd=noop,recordLoadTime=noop,
renderModelAvailability=noop,refreshChatOptions=noop,loadDuration=n=>n+"s";
async function api(path) {
  if(path.endsWith("/prepare")) {posts++;return reply();}
  assert(path.startsWith("chat/load-status?"));return status;
}
eval(part("function bootText(", "let chatBoundModel =") + bootCode + "\nfunction refresh(c) { " + summary + " }\n" + String.raw`
(async()=>{
  const c={id:chatId,model:chatBoundModel,provider:"local"};
  const run = () => prepareChat(chatId,chatBoundModel);
  let complete;
  reply=()=>new Promise(resolve=>complete=resolve);
  const request=run();
  assert($("#chat-send").disabled);
  assert.match($("#chat-boot").textContent,/Waiting for Orchestration/);
  nodes.delete("#chat-boot");
  refresh(c); restoreBoot(c);
  assert(busyChats.has(chatId) && $("#chat-send").disabled);
  await run(); assert.equal(posts,1);
  complete({state:"ready",context_length:8192,gpu_ids:[0]}); await request;
  nodes.delete("#chat-boot"); refresh(c); restoreBoot(c);
  assert.match($("#chat-boot").textContent,/Hello! Flash Next is ready/);
  assert(!$("#chat-send").disabled && !busyChats.has(chatId));
  chatLoadInfo.get("flash").ready=false;
  reply=()=>{throw Object.assign(new Error("Timeout"),{status:504})};
  await run();assert($("#chat-send").disabled);
  status={state:"ready"};await timers.get(2500)();
  assert(!$("#chat-send").disabled);assert.equal(posts,2);
  reply=()=>{throw Object.assign(new Error("Busy"),{status:409})};
  await run();restoreBoot(c);
  assert($("#chat-send").disabled && !$("#chat-retry").hidden);
  assert.match($("#chat-boot").textContent,/Busy/);
  boots.clear();storage.set("chat-boot-demo",JSON.stringify({model:"flash",started:Date.now()}));
  restoreBoot(c);assert($("#chat-send").disabled);
  await timers.get(0)();assert(!$("#chat-send").disabled);
  assert.equal(posts,3);assert.equal(timers.size,0);
  console.log("PASS pending refresh, duplicate prevention, persistent greeting, late ready, refusal, reload");
})().catch(error=>{console.error(error);process.exitCode=1});
`);

{
  const progress = {textContent: "Generating flash-next-q2 - 30s elapsed"};
  const $ = () => progress, bootPending = () => false, isClaudeCode = () => false;
  const sync = eval("(" + part("function syncTurnProgress(", "function showChatSnapshot(") + ")");
  sync({id:"coding",model:"Codex"},true,true);
  assert.equal(progress.textContent,"Codex is working");
  progress.textContent = "Codex: reading";
  sync({id:"coding",model:"Codex"},true,false);
  assert.equal(progress.textContent,"Codex: reading");
  sync({id:"chat",model:"flash-next-q2"},false,true);
  assert.equal(progress.textContent,"");
  assert.equal(progress.hidden,true);
  console.log("PASS progress follows the selected conversation");
}

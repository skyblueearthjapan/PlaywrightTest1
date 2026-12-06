// Read-only observer for Kaipoke on a person's already logged-in Chrome (CDP).
// - Opens its OWN background tab, enables Fetch interception on it BEFORE any navigation.
// - Allow-list: GET/HEAD/OPTIONS and a fixed set of read-only POST paths. Everything else is failed
//   (Fetch.failRequest BlockedByClient) and logged with its (scrubbed) body.
// - All saved output is scrubbed: tokens masked, non-ASCII text (names, addresses, notes) replaced
//   unless it consists only of known label words, phone/mail/birth/address-like keys masked.
// - Commands are read from <dir>/cmd/*.json (processed in name order); results go to <dir>/out/.
// Usage: node observe_cdp.js <workdir>
"use strict";
const fs = require("fs");
const path = require("path");

const DIR = process.argv[2];
// --passive: no Fetch guard. Writes made by a PERSON in this tab go through and are only logged (O-D2).
const PASSIVE = process.argv.includes("--passive");
// --attach: with --passive, attach to the person's existing Kaipoke tab instead of opening one. Never closes it.
const ATTACH = PASSIVE && process.argv.includes("--attach");
if (!DIR) { console.error("usage: node observe_cdp.js <workdir>"); process.exit(3); }
for (const d of ["cmd", "out", "done"]) fs.mkdirSync(path.join(DIR, d), { recursive: true });
const NETLOG = path.join(DIR, "net.jsonl");

const ORIGIN = "https://r.kaipoke.biz";
const READ_POST = [
  /^\/kaipokebiz\/servlet\/ajaxservlet$/,
  /^\/bizhnc\/monthlyShiftsList\/searchMonthlyShiftsList\/?$/,
  /^\/bizhnc\/monthlyShiftAssignPopup\/(doEditPopup|doInitPopup|doDisplayHelper|doClearHelper|validateMonthlyService)\/?$/,
  /^\/bizhnc\/commonShiftAssignPopup\/(populateInsurance|changeEstimation|populateEstimationEndTime)\/?$/,
  /^\/bizhnc\/monthlyShiftsList\/ajaxCheckHasRelationHelpers\/?$/,
  /^\/bizhnc\/visitingScheduleExport\/exportCsv\/?$/,
  // Screen moves of the normal login path (choose the home-nursing office, then SSO into /bizhnc).
  // The RPA passes these on every login (lib/common.py goto_yoriyori). They write no schedule data.
  /^\/kaipokebiz\/common\/COM020101\.do$/,
  /^\/bizhnc\/hncRedirect\/doForwardHncSSO\/?$/,
];
// Never allowed even for GET (bulk / write-like segments).
const WRITE_SEG = /(regis|dell|delete|save|update|insert|deploy|domatch|reflect|copyprev|register|remove|commit|apply)/i;

// ---------------------------------------------------------------- scrubbing
const LABEL_WORDS = ["准看護師", "看護師", "保健師", "助産師", "理学療法士", "作業療法士", "言語聴覚士", "精神科", "精神",
  "医療", "介護", "保険", "訪問", "看護", "基本", "療養費", "加算", "算定", "通常", "時間", "未満", "以上", "予定", "実績",
  "同行", "複数名", "選択", "してください", "未選択", "以降", "まで", "日目", "緊急", "早朝", "夜間", "深夜", "長時間",
  "特別", "管理", "指示", "同一", "建物", "その他", "区分", "サービス", "提供", "内容", "職員", "職種", "登録", "削除",
  "あり", "なし", "有", "無", "分", "月", "火", "水", "木", "金", "土", "日", "年", "時", "週", "回", "目", "人", "名",
  "以内", "超", "未", "定期", "巡回", "随時", "対応", "型", "連携", "初回", "退院", "支援", "指導", "共同", "複数回",
  "乳幼児", "専門", "管理療養費", "情報", "提供療養費", "ターミナルケア", "療養費", "介護予防", "予防"];
LABEL_WORDS.sort((a, b) => b.length - a.length);
const SENSITIVE_KEY = /(token|tel|phone|mail|birth|zip|postal|address|addr|password|passwd|cookie|kana|viewstate|session|sso|csrf|auth|key)/i;
function scrubStr(s) {
  if (typeof s !== "string") return s;
  if (!/[^\x00-\x7f]/.test(s)) return s;
  let r = s;
  for (const w of LABEL_WORDS) r = r.split(w).join("");
  r = r.replace(/[\x00-\x7f\s　（）・、。：／〜～－ー‐「」【】]/g, "");
  return r.length === 0 ? s : `<ja:${s.length}>`;
}
function scrub(o, key = "") {
  if (o === null || o === undefined) return o;
  if (typeof o === "string") {
    if (key && SENSITIVE_KEY.test(key) && o !== "") return "***";
    return scrubStr(o);
  }
  if (Array.isArray(o)) return o.map((v) => scrub(v, key));
  if (typeof o === "object") {
    const r = {};
    for (const [k, v] of Object.entries(o)) r[scrubStr(k)] = scrub(v, k);
    return r;
  }
  return o;
}
function parseForm(body) {
  const pairs = [];
  for (const part of (body || "").split("&")) {
    if (!part) continue;
    const i = part.indexOf("=");
    const k = decodeURIComponent((i < 0 ? part : part.slice(0, i)).replace(/\+/g, " "));
    let v = i < 0 ? "" : part.slice(i + 1);
    try { v = decodeURIComponent(v.replace(/\+/g, " ")); } catch (e) { /* keep raw */ }
    pairs.push([k, v]);
  }
  return pairs;
}
function scrubBody(body, ctype) {
  if (body == null) return null;
  const t = String(body).trim();
  if (t.startsWith("{") || t.startsWith("[")) {
    try { return { json: scrub(JSON.parse(t)) }; } catch (e) { /* fallthrough */ }
  }
  if (/^[^<\s]*=/.test(t) || /x-www-form-urlencoded/i.test(ctype || "")) {
    return { form: parseForm(t).map(([k, v]) => [k, scrub(v, k)]) };
  }
  return { other_len: t.length };
}
function logNet(o) { fs.appendFileSync(NETLOG, JSON.stringify({ t: new Date().toISOString(), ...o }) + "\n"); }

// ---------------------------------------------------------------- CDP
function activePort() {
  const ud = path.join(process.env.LOCALAPPDATA, "Google", "Chrome", "User Data", "DevToolsActivePort");
  const [port, p] = fs.readFileSync(ud, "utf8").split(/\r?\n/);
  return `ws://127.0.0.1:${port}${p}`;
}
let ws, nextId = 1;
const pending = new Map();
const handlers = [];
function send(method, params = {}, sessionId) {
  const id = nextId++;
  const msg = { id, method, params };
  if (sessionId) msg.sessionId = sessionId;
  ws.send(JSON.stringify(msg));
  return new Promise((res, rej) => pending.set(id, { res, rej, method }));
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let targetId = null, session = null;
const guardedSessions = new Set();
let dialogMode = "dismiss";
const netResp = new Map(); // network requestId -> {url, method}
const jsonResponses = [];

function decide(method, url) {
  let u;
  try { u = new URL(url); } catch (e) { return "block:bad_url"; }
  if (u.protocol === "data:" || u.protocol === "blob:") return "allow";
  const m = method.toUpperCase();
  if (u.origin === ORIGIN || /kaipoke/i.test(u.hostname)) {
    const segs = u.pathname.split("/").filter(Boolean);
    if (segs.some((s) => WRITE_SEG.test(s))) return "block:write_segment";
    if (m === "GET" || m === "HEAD" || m === "OPTIONS") return "allow";
    if (m === "POST" && READ_POST.some((re) => re.test(u.pathname))) return "allow";
    return "block:not_in_allow_list";
  }
  // other origins (static assets / analytics): only GET-like
  if (m === "GET" || m === "HEAD" || m === "OPTIONS") return "allow";
  return "block:third_party_non_get";
}

async function guard(sessionId) {
  await send("Fetch.enable", { patterns: [{ urlPattern: "*", requestStage: "Request" }] }, sessionId);
  guardedSessions.add(sessionId);
}

async function onEvent(msg) {
  const { method, params, sessionId } = msg;
  if (method === "Fetch.requestPaused") {
    const r = params.request;
    const d = decide(r.method, r.url);
    const u = new URL(r.url);
    if (d === "allow") {
      if (r.method !== "GET" || /bizhnc|kaipokebiz/.test(u.pathname)) {
        logNet({ decision: "allow", method: r.method, path: u.pathname, body: r.method === "POST" ? scrubBody(r.postData, r.headers["Content-Type"]) : undefined });
      }
      send("Fetch.continueRequest", { requestId: params.requestId }, sessionId).catch(() => {});
    } else {
      logNet({ decision: d, method: r.method, path: u.pathname, body: scrubBody(r.postData, r.headers["Content-Type"]) });
      send("Fetch.failRequest", { requestId: params.requestId, errorReason: "BlockedByClient" }, sessionId).catch(() => {});
    }
    return;
  }
  if (method === "Network.requestWillBeSent") {
    const u = params.request.url;
    if (/\/bizhnc\/|\/kaipokebiz\//.test(u) && params.request.method === "POST") {
      netResp.set(params.requestId, { url: u, sessionId });
      if (PASSIVE) logNet({ decision: "passive", method: "POST", path: new URL(u).pathname,
        body: scrubBody(params.request.postData, (params.request.headers || {})["Content-Type"]) });
    }
    return;
  }
  if (method === "Network.loadingFinished" && netResp.has(params.requestId)) {
    const info = netResp.get(params.requestId);
    netResp.delete(params.requestId);
    try {
      const b = await send("Network.getResponseBody", { requestId: params.requestId }, info.sessionId);
      const body = b.base64Encoded ? null : b.body;
      const sb = scrubBody(body);
      const rec = { path: new URL(info.url).pathname, response: sb };
      jsonResponses.push(rec);
      logNet({ decision: "response", ...rec });
    } catch (e) { /* ignore */ }
    return;
  }
  if (method === "Page.javascriptDialogOpening") {
    logNet({ decision: "dialog", type: params.type, message: scrubStr(params.message), handled: PASSIVE ? "person" : dialogMode });
    if (!PASSIVE) send("Page.handleJavaScriptDialog", { accept: dialogMode === "accept" }, sessionId).catch(() => {});
    return;
  }
  if (method === "Target.attachedToTarget" && params.sessionId && sessionId === session) {
    // child frame / worker of our tab: guard before it runs
    if (!PASSIVE) { try { await guard(params.sessionId); } catch (e) { /* not a network target */ } }
    send("Runtime.runIfWaitingForDebugger", {}, params.sessionId).catch(() => {});
    logNet({ decision: "child_attached", type: params.targetInfo.type });
    return;
  }
  if (!PASSIVE && method === "Target.targetCreated" && params.targetInfo.openerId && params.targetInfo.openerId === targetId) {
    logNet({ decision: "popup_closed", type: params.targetInfo.type });
    send("Target.closeTarget", { targetId: params.targetInfo.targetId }).catch(() => {});
  }
}

const PRELUDE = `(() => {
  window.open = function () { console.warn('observe: window.open blocked'); return null; };
  const fix = (f) => { try { if (f && f.target && f.target !== '_self') f.target = '_self'; } catch (e) {} };
  const sub = HTMLFormElement.prototype.submit;
  HTMLFormElement.prototype.submit = function () { fix(this); return sub.call(this); };
  document.addEventListener('submit', (e) => fix(e.target), true);
  document.addEventListener('click', (e) => { const a = e.target && e.target.closest && e.target.closest('a[target]'); if (a) a.removeAttribute('target'); }, true);
})();`;

async function evalJs(expr, awaitPromise = true, timeoutMs = 60000) {
  const r = await send("Runtime.evaluate", { expression: expr, awaitPromise, returnByValue: true, timeout: timeoutMs, userGesture: true }, session);
  if (r.exceptionDetails) return { error: (r.exceptionDetails.exception && r.exceptionDetails.exception.description || r.exceptionDetails.text || "").slice(0, 500) };
  return { value: r.result.value };
}

async function waitLoad(ms = 30000) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    await sleep(500);
    try {
      const r = await evalJs("document.readyState", false, 5000);
      if (r.value === "complete") return true;
    } catch (e) { /* navigating */ }
  }
  return false;
}

let closing = false;
async function cleanup(reason) {
  if (closing) return; closing = true;
  try { if (targetId && !ATTACH) await Promise.race([send("Target.closeTarget", { targetId }), sleep(3000)]); } catch (e) { /* ignore */ }
  fs.writeFileSync(path.join(DIR, "closed.json"), JSON.stringify({ reason, t: new Date().toISOString() }));
  try { ws.close(); } catch (e) { /* ignore */ }
  setTimeout(() => process.exit(0), 300);
}

// In PASSIVE mode the tab may be the person's own: only commands that cannot change the page run.
const PASSIVE_ALLOWED = new Set(["screenshot", "front", "wait", "shutdown"]);

async function runCommand(name, c) {
  if (PASSIVE && !PASSIVE_ALLOWED.has(c.type)) {
    fs.writeFileSync(path.join(DIR, "out", name), JSON.stringify({ refused: "refused_in_passive", type: c.type }, null, 1));
    return;
  }
  const out = { name, type: c.type };
  if (c.dialog) dialogMode = c.dialog;
  try {
    if (c.type === "navigate") {
      await send("Page.navigate", { url: c.url }, session);
      out.loaded = await waitLoad(c.timeoutMs || 30000);
      out.url = (await evalJs("location.pathname", false)).value;
    } else if (c.type === "eval") {
      const r = await evalJs(c.expr, true, c.timeoutMs || 60000);
      if (c.waitMs) await sleep(c.waitMs);
      out.result = scrub(r);
    } else if (c.type === "screenshot") {
      await send("Page.bringToFront", {}, session).catch(() => {});
      const shot = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: !!c.full }, session);
      fs.writeFileSync(path.join(DIR, "out", name.replace(/\.json$/, ".png")), Buffer.from(shot.data, "base64"));
      out.png = true;
    } else if (c.type === "front") {
      await send("Page.bringToFront", {}, session);
    } else if (c.type === "wait") {
      await sleep(c.ms || 1000);
    } else if (c.type === "shutdown") {
      out.ok = true;
      fs.writeFileSync(path.join(DIR, "out", name), JSON.stringify(out, null, 1));
      await cleanup("shutdown");
      return;
    }
  } catch (e) { out.error = String(e && e.message || e).slice(0, 500); }
  dialogMode = "dismiss";
  fs.writeFileSync(path.join(DIR, "out", name), JSON.stringify(out, null, 1));
}

async function main() {
  ws = new WebSocket(activePort());
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = (e) => rej(new Error("ws_error")); });
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      const p = pending.get(msg.id); pending.delete(msg.id);
      msg.error ? p.rej(new Error(p.method + ": " + msg.error.message)) : p.res(msg.result);
    } else if (msg.method) onEvent(msg).catch((e) => logNet({ decision: "handler_error", err: String(e) }));
  };
  ws.onclose = () => { if (!closing) { fs.writeFileSync(path.join(DIR, "closed.json"), JSON.stringify({ reason: "ws_closed" })); process.exit(1); } };

  await send("Target.setDiscoverTargets", { discover: true });
  if (ATTACH) {
    const all = (await send("Target.getTargets")).targetInfos.filter((x) => x.type === "page" && x.url.startsWith(ORIGIN));
    if (all.length !== 1) { console.error("attach: kaipoke tabs = " + all.length); await cleanup("attach_not_unique"); return; }
    targetId = all[0].targetId;
  } else {
    const t = await send("Target.createTarget", { url: "about:blank", background: !PASSIVE });
    targetId = t.targetId;
  }
  const a = await send("Target.attachToTarget", { targetId, flatten: true });
  session = a.sessionId;
  if (!PASSIVE) await guard(session);
  await send("Network.enable", {}, session);
  // The person's own tab keeps its service worker as it is.
  if (!ATTACH) await send("Network.setBypassServiceWorker", { bypass: true }, session);
  await send("Page.enable", {}, session);
  await send("Runtime.enable", {}, session);
  if (!PASSIVE) await send("Page.addScriptToEvaluateOnNewDocument", { source: PRELUDE }, session);
  await send("Target.setAutoAttach", { autoAttach: true, waitForDebuggerOnStart: !PASSIVE, flatten: true }, session);
  if (PASSIVE) {
    fs.writeFileSync(path.join(DIR, "ready.json"), JSON.stringify({ guarded: false, passive: true, t: new Date().toISOString() }));
  } else {
    // self-test: a POST outside the allow-list must be blocked. The path does not exist on the server,
    // so even a failed guard would send nothing that writes.
    const st = await evalJs(`fetch('${ORIGIN}/observe-selftest-nonexistent', {method:'POST', mode:'no-cors', body:'selftest=1'}).then(()=> 'SENT').catch(()=> 'BLOCKED')`);
    fs.writeFileSync(path.join(DIR, "ready.json"), JSON.stringify({ guarded: true, selftest: st.value, t: new Date().toISOString() }));
    if (st.value !== "BLOCKED") { await cleanup("selftest_failed"); return; }
  }

  for (const sig of ["SIGINT", "SIGTERM", "SIGBREAK"]) process.on(sig, () => cleanup(sig));
  process.on("uncaughtException", (e) => { logNet({ decision: "fatal", err: String(e) }); cleanup("exception"); });

  const idleLimit = Date.now() + 90 * 60 * 1000;
  while (!closing) {
    const files = fs.readdirSync(path.join(DIR, "cmd")).filter((f) => f.endsWith(".json")).sort();
    for (const f of files) {
      const p = path.join(DIR, "cmd", f);
      let c;
      try { c = JSON.parse(fs.readFileSync(p, "utf8")); } catch (e) { await sleep(300); continue; }
      fs.renameSync(p, path.join(DIR, "done", f));
      await runCommand(f, c);
      if (closing) return;
    }
    if (Date.now() > idleLimit) { await cleanup("time_limit"); return; }
    await sleep(400);
  }
}
main().catch(async (e) => { console.error("fatal", String(e).slice(0, 300)); await cleanup("fatal"); });

// 向這台電腦上的 Lumina 拿工作，交給 Gemini 分頁的 content.js 執行，再把結果送回去。
// 改自使用者自己的 stock腳本\gemini_bridge：同一個最小化視窗、同一個分頁，不搶焦點。
// lane：用哪個視窗。平常只有 main；多帳號同時進行時每個副帳一個，因為同一個視窗裡沒在前面的分頁會停止更新。
importScripts("config.js");               // Lumina 啟動時寫入：LUMINA = {server, token}
const BUILD = "0.1.18";                   // 跟 manifest 一起改；和 Lumina 資料夾裡的版本不同時，Lumina 會請它重新載入
const HOME = "https://gemini.google.com";
let polling = false;

chrome.alarms.create("keepalive", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(() => poll());
chrome.runtime.onStartup.addListener(() => poll());
chrome.runtime.onInstalled.addListener(() => poll());
poll();

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function call(path, body) {
  const r = await fetch(LUMINA.server + "/api/web/ext/" + path, {
    method: "POST", cache: "no-store", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token: LUMINA.token, build: BUILD, ...body }),
  });
  if (!r.ok) throw new Error(path + " " + r.status);
  return r.json();
}

async function report(id, result) {
  for (let i = 0; i < 5; i++) {           // 結果弄丟就要重問一次，所以多試幾次（只是重送「結果」，不會重送訊息）
    try { await call("result", { id, result }); return; } catch (e) { await sleep(1000 * (i + 1)); }
  }
}

const CHUNK = 32 * 1024 * 1024;
const held = new Map();                    // 工作編號 → 附件內容：分頁要附加哪一個時才給
chrome.runtime.onMessage.addListener((msg, _s, reply) => {
  if (msg && msg.kind === "lumina-file") {          // Chrome 一則內部訊息最多 64 MB，大檔分段給
    const s = (held.get(msg.id) || [])[msg.i];
    reply(typeof s === "string" ? { b64: s.slice(msg.from, msg.from + CHUNK), end: msg.from + CHUNK >= s.length } : {});
    return;
  }
  if (msg && msg.kind === "lumina-result") { held.delete(msg.id); report(msg.id, msg.result); }
  if (msg && msg.kind === "lumina-log") call("log", { id: msg.id, text: msg.text }).catch(() => {});
});

async function poll() {
  if (polling) return;
  polling = true;
  try {
    while (true) {
      let job;
      try { job = await call("poll", {}); } catch (e) { await sleep(5000); continue; }   // Lumina 沒開：慢慢等
      if (!job.id) continue;
      const one = handle(job).catch((e) => report(job.id, { ok: false, stage: "before", error: String((e && e.message) || e) }));
      if (!job.lane || job.lane === "main") await one;                                   // 各自的視窗互不相干，不用等前一件開好頁面
    }
  } finally { polling = false; }
}

async function handle(job) {
  if (job.action === "reload") { await report(job.id, { ok: true }); chrome.runtime.reload(); return; }
  if (job.action === "stop") {                                   // 送訊息的工作交給分頁後就回來輪詢，所以進行中也收得到
    const t = await windowTab(job.lane);
    if (t) await chrome.tabs.sendMessage(t.id, { kind: "lumina-stop", id: job.target }).catch(() => {});
    await report(job.id, { ok: true }); return;
  }
  if (job.action === "close") { await closeWindow(job.lane); await report(job.id, { ok: true }); return; }
  if (job.action === "accounts") { await report(job.id, { ok: true, accounts: await scan() }); return; }
  const tab = await openAt(job.url, job.fresh || job.action === "remove", job.lane);      // 要刪的一律重新載入：在頁面裡切換會看到已經刪掉的舊內容
  const now = (await chrome.tabs.get(tab.id)).url || "";
  const gate = blocked(now);
  if (gate) { await report(job.id, { ok: false, stage: "before", gate, error: gate }); return; }
  await deliver(tab.id, job);
}

// 被導到登入頁或驗證頁：不碰，交給使用者
function blocked(url) {
  if (/^https:\/\/accounts\.google\.com\//.test(url)) return "signed_out";
  if (/\/sorry\//.test(url) || /^https:\/\/(www\.)?google\.com\/sorry/.test(url)) return "verify";
  return url.startsWith(HOME) ? "" : "elsewhere";
}

// 這個 Chrome 裡登入了哪些帳號：依序打開 /u/0、/u/1…，讀右上角的帳號按鈕；編號超過時 Google 會導回別的帳號
async function scan() {
  const out = [], seen = new Set();
  for (let u = 0; u < 10; u++) {
    const tab = await openAt(`${HOME}/u/${u}/app`, true);
    if (blocked((await chrome.tabs.get(tab.id)).url || "")) break;
    const who = await ask(tab.id, { kind: "lumina-who" });
    if (!who || !who.email || seen.has(who.email)) break;
    seen.add(who.email);
    out.push({ ...who, avatar: await picture(who.avatar), u });
  }
  return out;
}

// 頭像的網址要登入才讀得到，所以在這裡讀好再交給 Lumina
async function picture(src) {
  if (!/^https:\/\/lh3\.(google|googleusercontent)\.com\//.test(src || "")) return "";
  try {
    const r = await fetch(src.replace(/=s\d+(-[\w-]+)?$/, "=s128-c"), { credentials: "include" });
    const b = new Uint8Array(await r.arrayBuffer());
    if (!r.ok || b.length > 400000) return "";
    let s = "";
    for (let i = 0; i < b.length; i += 8192) s += String.fromCharCode(...b.subarray(i, i + 8192));
    return btoa(s);
  } catch (e) { return ""; }
}

const winKey = (lane) => "luminaWindow" + (!lane || lane === "main" ? "" : ":" + lane);
async function windowTab(lane) {
  const WIN = winKey(lane);
  let { [WIN]: id } = await chrome.storage.session.get(WIN);
  if (!id && WIN !== winKey()) return null;
  if (!id) {                               // 剛啟動或剛更新：沿用縮在工作列的那個視窗（不碰使用者開著看的）
    const taken = Object.values(await chrome.storage.session.get(null));
    const ws = (await chrome.windows.getAll({ populate: true })).filter((x) => !taken.includes(x.id));
    const w = ws.find((x) => x.state === "minimized" && x.tabs.length === 1 && /^(about:blank|https:\/\/gemini\.google\.com\/)/.test(x.tabs[0].url || ""));
    if (!w) return null;
    id = w.id;
    await chrome.storage.session.set({ [WIN]: id });
  }
  try {
    const w = await chrome.windows.get(id, { populate: true });
    return w.tabs.find((t) => t.active) || w.tabs[0] || null;
  } catch (e) { return null; }                                    // 被使用者關掉了
}

async function newWindow(url, lane) {
  const WIN = winKey(lane);
  const w = await chrome.windows.create({ url, state: "minimized", type: "normal" });
  await chrome.storage.session.set({ [WIN]: w.id });
  await loaded(w.tabs[0].id);
  return w.tabs[0];
}

async function openAt(url, fresh, lane) {
  const tab = await windowTab(lane);
  if (!tab) return newWindow(url, lane);
  // 使用者打開看過再縮小的視窗，Chrome 會當成隱藏頁面、停止更新，按傳送沒有反應：換一個新的縮小視窗。
  // 使用者正開著看的也不動它，另開一個。
  const w = await chrome.windows.get(tab.windowId);
  const st = /^about:blank/.test(tab.url || "") ? null : await chrome.tabs.sendMessage(tab.id, { kind: "lumina-state" }).catch(() => ({ hidden: true }));
  if (st && !st.busy && (st.hidden || w.state !== "minimized")) {
    const t = await newWindow(url, lane);
    if (w.state === "minimized") await chrome.windows.remove(w.id).catch(() => {});
    return t;
  }
  const base = (s) => { try { const p = new URL(s); return p.origin + (p.pathname.match(/^\/u\/\d+/) || ["/u/0"])[0]; } catch (e) { return ""; } };
  if (!fresh && base(tab.url) === base(url)) {                    // 同一個帳號：在頁面裡切換，不重新載入
    const r = await ask(tab.id, { kind: "lumina-goto", url });
    if (r && r.ok) return tab;
  }
  const done = loaded(tab.id);
  await chrome.tabs.update(tab.id, { url });
  await done;
  return tab;
}

async function closeWindow(lane) {
  const WIN = winKey(lane);
  const { [WIN]: id } = await chrome.storage.session.get(WIN);
  await chrome.storage.session.remove(WIN);
  if (id) await chrome.windows.remove(id).catch(() => {});
}

function loaded(tabId) {
  return new Promise((resolve) => {
    const end = () => { chrome.tabs.onUpdated.removeListener(on); clearTimeout(timer); setTimeout(resolve, 2000); };
    const on = (id, info) => { if (id === tabId && info.status === "complete") end(); };
    const timer = setTimeout(end, 40000);
    chrome.tabs.onUpdated.addListener(on);
  });
}

async function ask(tabId, msg) {
  for (let i = 0; i < 15; i++) {
    try { const r = await chrome.tabs.sendMessage(tabId, msg); if (r) return r; } catch (e) { /* 還沒載入 */ }
    await sleep(1000);
  }
  return null;
}

async function deliver(tabId, job) {
  if (job.files) {
    held.set(job.id, job.files.map((f) => f.b64));
    job = { ...job, files: job.files.map(({ b64, ...f }) => f) };
  }
  const r = await ask(tabId, { kind: "lumina-job", job });
  if (!r || !r.accepted) { held.delete(job.id); throw new Error(r ? "Gemini 分頁還在忙" : "Gemini 分頁沒有回應"); }
}

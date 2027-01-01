// 在 Gemini 網頁裡工作：讀帳號、模型選單、用量頁；送一則訊息並等回覆。全部是頁面裡的操作，不用偵錯連線。
// 送出「之前」失敗回報 stage:"before"（可以重來）；按下傳送「之後」才失敗回報 stage:"after"（不知道有沒有送到，絕不重送）。
const SEL = {
  editor: "div.ql-editor[contenteditable='true'], rich-textarea [contenteditable='true'], div[role='textbox'][contenteditable='true']",
  preview: "uploader-file-preview", uploading: "input-area-v2 mat-spinner",
  send: "button[aria-label='傳送訊息'], button[aria-label*='Send'], button[aria-label*='送信'], button.send-button",
  stop: "button[aria-label*='停止'], button[aria-label*='Stop']",
  response: "model-response", query: "user-query",
  picker: "button[aria-label^='開啟模式挑選器'], button[data-test-id='bard-mode-menu-button'], button[aria-label*='mode picker']",
  item: "gem-menu-item, [role='menuitemradio'], [role='menuitem'], [role='option']",
};
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const textOf = (e) => ((e && (e.innerText || "").trim()) || (e && (e.textContent || "").trim()) || "");
const flat = (s) => String(s || "").replace(/\s+/g, " ").trim();
const err = (e) => String((e && e.message) || e);
let busy = false, now = "", halt = false;          // now：正在做的工作；halt：使用者按了停止

async function waitFor(fn, ms, what) {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (halt) throw stop("stopped", "已停止"); const v = fn(); if (v) return v; await sleep(250); }
  throw new Error("等不到：" + what);
}

chrome.runtime.onMessage.addListener((msg, _s, reply) => {
  if (!msg) return;
  if (msg.kind === "lumina-state") { reply({ hidden: document.hidden, busy, ours: ours() }); return; }
  if (msg.kind === "lumina-stop") { if (busy && msg.id === now) halt = true; reply({ ok: true }); return; }
  if (msg.kind === "lumina-who") { who().then(reply, (e) => reply({ error: err(e) })); return true; }
  if (msg.kind === "lumina-goto") {
    (busy ? Promise.reject(new Error("還在忙")) : goto(msg.url)).then(() => reply({ ok: true }), (e) => reply({ ok: false, error: err(e) }));
    return true;
  }
  if (msg.kind !== "lumina-job") return;
  if (busy) { reply({ accepted: false }); return; }
  busy = true; now = msg.job.id; halt = false;
  reply({ accepted: true });
  const job = msg.job, st = { stage: "before" };
  const run = { send, models, usage, inspect, choose: async (j) => { await checkAccount(j.email); await choose(j); return models(j); }, remove: async (j) => { const r = await removeChat(j); log(j.id, `刪除 ${chatId(j.url)}：${r.done}`); return r; } }[job.action];
  Promise.resolve().then(() => { if (!run) throw new Error("不認得的工作：" + job.action); return run(job, st); })
    .catch(async (e) => { if (halt) { halt = false; if (st.stage === "after") await pressStop(); throw stop("stopped", "已停止"); } throw e; })
    .then((r) => ({ ok: true, ...r }), (e) => ({ ok: false, stage: st.stage, error: err(e) + (e.gate ? "" : diag()), gate: e.gate || "", url: location.href }))
    .then((result) => { busy = false; halt = false; chrome.runtime.sendMessage({ kind: "lumina-result", id: job.id, result }); });
});
// 出錯時附上頁面狀態，才查得到原因（不含對話內容）
function diag() {
  const b = $(SEL.send), ed = $(SEL.editor);
  return `｜頁面${document.hidden ? "隱藏" : "可見"}，問 ${$$(SEL.query).length}，答 ${$$(SEL.response).length}，輸入框 ${ed ? ed.textContent.length : "無"} 字，附件 ${$$(SEL.preview).length}，` +
    `傳送鍵 ${b ? flat(b.getAttribute("aria-label")) + (b.disabled || b.getAttribute("aria-disabled") === "true" ? "（不能按）" : "") : "無"}，停止鍵 ${$(SEL.stop) ? "有" : "無"}，視窗 ${consent() || "無"}`;
}
const log = (id, text) => chrome.runtime.sendMessage({ kind: "lumina-log", id, text });
const stop = (gate, text) => Object.assign(new Error(text), { gate });

// ---------- 帳號 ----------
async function who() {
  const find = () => $$("a[aria-label*='@'], button[aria-label*='@'], [aria-label*='Google'][aria-label*='@']")[0];
  const el = await waitFor(find, 25000, "右上角的帳號按鈕");
  const label = el.getAttribute("aria-label") || "";
  const email = (label.match(/[\w.+-]+@[\w.-]+\w/) || [""])[0].toLowerCase();
  const name = flat(label.replace(/^[^:：]*[:：]/, "").replace(/[（(][^（()）]*@[^（()）]*[)）]/, "").replace(email, "").replace(/\s*[,，]\s*Google.*$/, ""));
  const isPic = (i) => /^https:\/\/lh3\.(google|googleusercontent)\.com\//.test(i.src);
  const img = (await waitFor(() => $$("img", el).find(isPic) || $$("img").find((i) => isPic(i) && /\/(a|ogw)\//.test(i.src)), 6000, "頭像").catch(() => null));
  return { email, name, avatar: img ? img.src : "" };
}

async function checkAccount(want) {
  const w = await who();
  if (want && w.email !== want.toLowerCase()) throw stop("wrong_account", "目前開的不是指定的帳號");
}

// ---------- 模型 ----------
// 看得到的選單項目；外層包著的不算（gem-menu-item 裡面可能還有一個 role=menuitem）
const items = () => $$(SEL.item).filter((e) => e.offsetParent !== null && !e.closest("nav, bard-sidenav, side-navigation-v2") && !(e.parentElement && e.parentElement.closest(SEL.item)));
async function openPicker() {
  const p = await waitFor(() => $(SEL.picker), 25000, "模型選單按鈕");
  if (!items().length) {
    const old = new Set($$("*"));
    p.click();
    await waitFor(() => items().length, 8000, "模型選單").catch((e) => {      // 改版了：附上按下去之後多出來的東西，才知道怎麼改
      const more = $$("*").filter((x) => !old.has(x) && x.children.length < 3 && textOf(x)).slice(0, 25);
      throw new Error(err(e) + "｜按鈕 " + current().slice(0, 80) + "｜多出 " + more.map((x) => x.tagName.toLowerCase() + (x.getAttribute("role") ? `[${x.getAttribute("role")}]` : "") + ":" + flat(textOf(x)).slice(0, 24)).join(" / "));
    });
    await sleep(500);
  }
  return p;
}
async function closeMenus() {
  for (let i = 0; i < 3 && items().length; i++) {
    ($(".cdk-overlay-backdrop") || document.body).click();
    document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await sleep(400);
  }
}
const readItems = (from = items()) => from.map((e) => ({
  text: flat(textOf(e)), on: e.getAttribute("aria-checked") === "true" || e.getAttribute("aria-selected") === "true",
  off: e.getAttribute("aria-disabled") === "true" || !!e.disabled, menu: e.getAttribute("aria-haspopup") || "",
}));
const current = () => { const p = $(SEL.picker); return p ? flat((p.getAttribute("aria-label") || "") + "｜" + textOf(p)) : ""; };

// 打開選單裡的「思考程度」（在同一個選單往下展開），回傳裡面的選項；沒有這一項就是空的
const LEVEL = /^(思考程度|思考レベル|思考の深さ|Thinking level|Thinking)/;
const shown = () => $$(SEL.item).filter((e) => e.getClientRects().length);
const label = (e) => flat(textOf($(".label", e)) || textOf(e));
const checked = (e) => e.getAttribute("aria-checked") === "true";
async function openLevels() {
  const it = items().find((e) => LEVEL.test(label(e)));
  if (!it) return [];
  const inside = () => $$(SEL.item, it).filter((e) => e.getClientRects().length);
  if (inside().length) return inside();
  const old = new Set(shown());
  it.click();
  await waitFor(() => shown().some((e) => !old.has(e)), 5000, "思考程度的選項").catch((e) => { if (e.gate) throw e; });
  await sleep(500);
  return shown().filter((e) => !old.has(e));
}

async function models(job) {
  await checkAccount(job.email);
  await openPicker();
  const list = readItems(), read = async () => (await openLevels()).map((e) => ({ text: label(e), on: checked(e) }));
  let levels = await read();
  if (!levels.length && list.some((x) => LEVEL.test(x.text))) {      // 有「思考程度」卻沒展開：關掉再開一次
    await closeMenus();
    await openPicker();
    levels = await read();
  }
  await closeMenus();
  return { items: list, levels, current: current() };
}

async function choose(job) {
  // 按鈕上已經寫著要的模型和程度就不用打開選單；最低的那一級不會寫出來
  const cur = current(), lv0 = job.model.levels || [], other = lv0.filter((x) => x !== job.model.level && cur.includes(x));
  if (cur.includes(job.model.name) && (!job.model.level || (!other.length && (cur.includes(job.model.level) || job.model.level === lv0[0])))) return;
  await openPicker();
  const pick = () => items().find((e) => flat(textOf(e)) === job.model.text) || items().find((e) => flat(textOf(e)).includes(job.model.name));
  const it = pick();
  if (!it) { await closeMenus(); throw stop("no_model", "這個帳號的選單裡沒有 " + job.model.name); }
  if (!checked(it)) { it.click(); await sleep(900); }
  if (job.model.level) {
    if (!items().length) await openPicker();
    const lv = (await openLevels()).find((e) => label(e) === job.model.level);
    if (!lv) { await closeMenus(); throw stop("no_model", `${job.model.name} 沒有思考程度「${job.model.level}」`); }
    if (!checked(lv)) {
      lv.click(); await sleep(900);
      if (!items().length) await openPicker();                       // 重新打開確認真的換過去了：按鈕上的字不一定會寫程度
      const on = (await openLevels()).find(checked);
      if (!on || label(on) !== job.model.level) { await closeMenus(); throw stop("no_model", `思考程度沒有換成「${job.model.level}」`); }
    }
  }
  await closeMenus();
  if (!current().includes(job.model.name)) throw stop("no_model", "切換模型失敗，目前是：" + current());
}

// ---------- 用量 ----------
async function usage(job) {
  await checkAccount(job.email).catch((e) => { if (e.gate) throw e; });     // 用量頁可能沒有帳號按鈕
  const main = () => $("main") || document.body;
  let last = "", same = 0;
  for (let i = 0; i < 40 && same < 4; i++) { await sleep(500); const t = textOf(main()); same = /%/.test(t) && t === last ? same + 1 : 0; last = t; }
  const bars = $$("[role='progressbar'], progress, mat-progress-bar").map((b) => ({
    now: b.getAttribute("aria-valuenow") || b.value || "", max: b.getAttribute("aria-valuemax") || b.max || "",
    label: flat(b.getAttribute("aria-label") || textOf(b.parentElement)).slice(0, 200) }));
  return { text: last.slice(0, 6000), bars, url: location.href };
}

async function inspect(job) {               // 實驗 0：看頁面實際長相，只讀
  await sleep(1500);
  return { url: location.href, vis: document.visibilityState, size: [innerWidth, innerHeight], current: current(),
           labels: $$("[aria-label]").map((e) => e.tagName.toLowerCase() + "：" + flat(e.getAttribute("aria-label"))).filter((t) => !t.includes("@")).slice(0, 80),
           text: job.text ? textOf($("main") || document.body).slice(0, 4000) : "" };
}

// ---------- 換對話 ----------
async function goto(url) {
  const path = new URL(url).pathname, home = (path.match(/^\/u\/\d+/) || [""])[0] + "/app";
  const route = (p) => { history.pushState({}, "", p); dispatchEvent(new PopStateEvent("popstate", { state: {} })); };
  route(home);
  await waitFor(() => !$$(SEL.query).length && !$$(SEL.response).length, 15000, "上一個對話清空");
  await sleep(800);
  if (path !== home) { route(path); await waitFor(() => $$(SEL.query).length, 20000, "原本的對話"); }
  await sleep(1200);
}

// ---------- 附件 ----------
let seq = 0;
function upload(f, how) {
  return new Promise((resolve) => {
    const nonce = Math.random().toString(36).slice(2) + Date.now(), n = ++seq;
    document.documentElement.dataset.sbNonce = nonce;
    const end = (r) => { removeEventListener("message", on); clearTimeout(timer); delete document.documentElement.dataset.sbNonce; resolve(r); };
    const on = (ev) => { const m = ev.data; if (ev.source === window && m && m.type === "sb-upload-done" && m.nonce === nonce && m.seq === n) end(m); };
    const timer = setTimeout(() => end({ ok: false, error: "頁面沒有回應" }), 10000);
    addEventListener("message", on);
    postMessage({ type: "sb-upload", nonce, seq: n, how, name: f.name, mime: f.mime, b64: f.b64 }, location.origin);
  });
}
// Google 要使用者本人同意的視窗（例如每個帳號第一次上傳檔案）：不代按，停下來請使用者按
function consent() {
  const d = $$("mat-dialog-container, [role='dialog'], [role='alertdialog']").find((x) => x.offsetParent !== null || x.getClientRects().length);
  const yes = d && $$("button", d).some((b) => /^(同意|我同意|接受|同意する|同意します|I agree|Agree|Accept)$/i.test(flat(textOf(b))));
  return yes ? flat(textOf($("h1, h2, [mat-dialog-title]", d)) || textOf(d)).slice(0, 60) : "";
}
function checkConsent() {
  const t = consent();
  if (t) throw stop("consent", t);
}

// 網頁跳出來的提示（檔案太長、格式不支援…）：附件放不進去時才知道原因
const notice = () => flat($$("simple-snack-bar, mat-snack-bar-container, [role='alert']").map(textOf).filter(Boolean).join(" / ")).slice(0, 160);
const TOO_BIG = /內容可能過大[^\n]{0,30}|too large for the best results|最適な結果を得られない[^\n]{0,20}/i;

// 附件的內容向背景程式一段一段拿
async function content(id, i) {
  const parts = [];
  for (let from = 0, r; !r || !r.end; from += r.b64.length) {
    r = await chrome.runtime.sendMessage({ kind: "lumina-file", id, i, from }).catch(() => null);
    if (!r || typeof r.b64 !== "string") throw new Error("拿不到附件的內容");
    parts.push(r.b64);
  }
  return parts.join("");
}

async function attach(files, id) {
  const chips = () => $$(SEL.preview).length;
  for (let i = 0; i < files.length; i++) {
    const f = { ...files[i], b64: await content(id, i) };
    log(id, "附加 " + f.name);
    const before = chips();
    let ok = false;
    for (const how of ["paste", "drop"]) {
      if (!(await upload(f, how)).ok) continue;
      ok = await waitFor(() => chips() > before || consent(), 15000, "附件").then(() => true, () => false);
      checkConsent();
      if (ok) break;
    }
    if (!ok) throw new Error("附件放不進去：" + f.name + (notice() ? "（網頁說：" + notice() + "）" : ""));
    await sleep(300 + Math.random() * 500);
  }
  log(id, "等附件上傳");
  await waitFor(() => { checkConsent(); return !$$(SEL.uploading).length; }, 120000 + files.reduce((n, f) => n + (f.size || 0), 0) / 500, "附件上傳完成");
}

// ---------- 刪掉 Lumina 開的對話 ----------
const chatId = (u) => (String(u || "").match(/\/app\/([0-9a-f]{8,})/) || ["", ""])[1];
const MARK = /這一則的代碼：[0-9a-f]{6}/;           // Lumina 送的每一則最後都有
// 這個分頁是不是 Lumina 用的：每一則都是 Lumina 送的，而且輸入框裡沒有使用者自己打的字
function ours() {
  const ed = $(SEL.editor), draft = ed ? ed.textContent.trim() : "";
  return $$(SEL.query).every((q) => MARK.test(q.textContent)) && (!draft || MARK.test(draft));
}
async function removeChat(job) {
  const id = chatId(job.url), here = () => chatId(location.pathname) === id;
  if (!id) throw new Error("沒有對話編號");
  await checkAccount(job.email);
  await waitFor(() => !here() || $$(SEL.query).length, 25000, "要刪的對話");
  if (!here()) return { done: "gone" };                         // 已經不在了，Google 會導回首頁
  await sleep(1500);
  if (!$$(SEL.query).every((q) => MARK.test(q.textContent))) return { done: "kept" };      // 有不是 Lumina 送的：使用者自己接著用了，不刪
  const btn = await waitFor(() => $("button[data-test-id='conversation-actions-menu-icon-button'], button[data-test-id='conversation-actions-button'], conversation-actions-icon button, conversation-actions button"), 8000, "對話選單");
  btn.click();
  await waitFor(() => items().length, 6000, "對話選單的項目");
  await sleep(500);
  const del = items().find((e) => /^(刪除|削除|チャットを削除|Delete)( ?對話| chat)?$/i.test(flat(textOf(e))));
  if (job.dry || !del) {
    const seen = items().map((e) => flat(textOf(e)) + "｜" + (e.getAttribute("data-test-id") || ""));
    await closeMenus();
    if (job.dry) return { done: "dry", items: seen, found: !!del, button: btn.outerHTML.slice(0, 300) };
    throw new Error("選單裡沒有刪除：" + seen.join(" / "));
  }
  del.click();
  const box = await waitFor(() => $$("mat-dialog-container, [role='dialog'], [role='alertdialog']").find((x) => x.getClientRects().length), 8000, "確認刪除的視窗");
  await sleep(600);
  const yes = $$("button", box).find((b) => /^(刪除|削除|Delete)$/i.test(flat(textOf(b))));
  if (!yes || !here()) throw new Error("確認視窗和預期不同：" + flat(textOf(box)).slice(0, 120));
  yes.click();
  await waitFor(() => !here() || !$$(SEL.query).length, 20000, "對話刪除完成");      // 刪掉後畫面清空，網址不一定會變
  await sleep(1500);
  return { done: "deleted" };
}

// ---------- 送出與等回覆 ----------
// 使用者按了停止：把網頁上正在寫的回答也停掉
async function pressStop() {
  const wait = Date.now() + 5000, end = Date.now() + 15000;
  for (let hit = false; Date.now() < end; await sleep(400)) {
    const b = $(SEL.stop);
    if (b) { b.click(); hit = true; } else if (hit || Date.now() > wait) return;
  }
}

const LIMIT = /已達(?:到)?[^\n]{0,20}(?:上限|限制)[^\n]{0,40}|上限に達し[^\n]{0,60}|(?:reached|hit) your[^\n]{0,20}limit[^\n]{0,60}/i;
function checkLimit() {
  const zone = $("input-container, input-area-v2") || document.body;
  const near = textOf(zone.parentElement || zone).match(LIMIT);
  if (near) throw stop("limit", flat(near[0]));
}

async function send(job, st) {
  const editor = await waitFor(() => $(SEL.editor), 30000, "Gemini 輸入框");
  await checkAccount(job.email);
  if (chatId(job.url)) {                       // 接著問：確認真的在那段對話裡，不然會變成沒有前文的新對話
    await waitFor(() => $$(SEL.query).length || chatId(location.pathname) !== chatId(job.url), 20000, "原本的對話").catch((e) => { if (e.gate) throw e; });
    if (chatId(location.pathname) !== chatId(job.url)) throw stop("gone", "網頁上的這段對話已經不在了");
    if (!$$(SEL.query).length) throw new Error("原本的對話沒有載入");
  }
  checkLimit();
  checkConsent();
  if (job.model) { log(job.id, "選模型"); await choose(job); }
  // 上次沒送出的草稿和附件會混進這一則：先清掉文字，附件清不掉就不送
  if (editor.textContent.trim()) { editor.focus(); document.execCommand("selectAll"); document.execCommand("delete"); }
  for (const b of $$("button[aria-label='移除附件'], button[aria-label*='Remove file'], button[aria-label*='ファイルを削除']")) b.click();
  if (job.files && job.files.length) await attach(job.files, job.id);
  log(job.id, "輸入文字");
  editor.focus();
  document.execCommand("insertText", false, job.text);
  if (!editor.textContent.includes(job.text.slice(0, 5))) {
    editor.textContent = job.text;
    editor.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: job.text }));
  }
  for (const t of ["keydown", "keyup"]) editor.dispatchEvent(new KeyboardEvent(t, { key: " ", code: "Space", bubbles: true }));
  const big = (textOf(($("input-container, input-area-v2") || document.body).parentElement) + " " + notice()).match(TOO_BIG);
  const btn = await waitFor(() => { checkConsent(); const b = $(SEL.send); return b && !b.disabled && b.getAttribute("aria-disabled") !== "true" ? b : null; }, 15000, "傳送鍵可以按");
  const old = $$(SEL.response), nQ = $$(SEL.query).length, lastOld = old[old.length - 1] || null, href = location.href;
  const filled = editor.textContent.length, chips = $$(SEL.preview).length;
  st.stage = "after";
  log(job.id, "按傳送");
  btn.click();
  // Gemini 只留最近十則在畫面上，不能只數則數：看最後一則是不是換了
  const newest = () => { const r = $$(SEL.response); const x = r[r.length - 1]; return x && x !== lastOld ? x : null; };
  const went = () => $$(SEL.query).length > nQ || newest() || $(SEL.stop) || location.href !== href;
  // 真的送出時，輸入框和附件會馬上清空。頁面看得到、而且文字和附件都還原封不動，就是網頁沒理會這一下：可以再按，也能確定沒送出。
  // 隱藏的頁面會停止更新，看起來沒變也不算數。
  const still = () => !document.hidden && !went() && !consent() && $(SEL.editor) === editor && editor.textContent.length === filled && filled > 0 && $$(SEL.preview).length === chips;
  for (let n = 1; ; n++) {
    const ok = await waitFor(went, 10000, "訊息送出").then(() => true, (e) => { if (e.gate) throw e; return false; });
    if (ok) break;
    checkConsent();
    if (!still()) { await waitFor(went, 20000, "訊息送出"); break; }
    if (n === 3) { st.stage = "before"; throw new Error("按了傳送，網頁沒有反應" + (notice() ? "（網頁說：" + notice() + "）" : "")); }
    log(job.id, "傳送沒反應，再按一次" + diag());
    const b = $(SEL.send);
    if (b) b.click();
  }
  log(job.id, "sent");
  let last = "", since = Date.now(), nextLog = 0, told = false;      // told：已經把這段對話的編號告訴 Lumina（之後才刪得掉）
  const end = Date.now() + (job.timeout || 1200) * 1000;
  while (Date.now() < end) {
    await sleep(1500);
    if (!told && chatId(location.pathname)) { told = true; log(job.id, "chat " + chatId(location.pathname)); }
    if (halt) throw stop("stopped", "已停止");
    const el = newest(), txt = el ? textOf(el) : "", working = !!$(SEL.stop);
    if (!txt || txt !== last || working) since = Date.now();
    last = txt;
    if (Date.now() > nextLog) { log(job.id, "chars " + txt.length); nextLog = Date.now() + 5000; }
    if (!txt && !working) { checkLimit(); checkConsent(); }
    if (txt && Date.now() - since >= (document.hidden ? 12000 : 5000)) {
      const body = $("message-content, .markdown", el) || el;
      return { markdown: md(body).trim(), codes: $$("code", el).map((c) => c.textContent || ""), url: location.href, model: current(), warning: big ? flat(big[0]) : "" };
    }
  }
  throw new Error("等 Gemini 回覆超過時間");
}

// ---------- 網頁 → Markdown（Lumina 的畫面用 Markdown） ----------
function md(node) {
  const kids = (n) => Array.from(n.childNodes).map(one).join("");
  const lines = (s) => s.replace(/\n{3,}/g, "\n\n");
  function list(n, ordered) {
    let i = Number(n.getAttribute("start") || 1);
    return "\n" + Array.from(n.children).filter((c) => c.tagName === "LI").map((li) => {
      const mark = ordered ? `${i++}. ` : "- ";
      return mark + kids(li).trim().replace(/\n{2,}/g, "\n").replace(/\n/g, "\n" + " ".repeat(mark.length));
    }).join("\n") + "\n\n";
  }
  function table(n) {
    const rows = $$("tr", n).map((tr) => Array.from(tr.children).map((c) => kids(c).trim().replace(/\s*\n\s*/g, "<br>").replace(/\|/g, "\\|")));
    if (!rows.length) return "";
    const row = (r) => "| " + r.join(" | ") + " |";
    return "\n" + [row(rows[0]), "|" + rows[0].map(() => "---|").join(""), ...rows.slice(1).map(row)].join("\n") + "\n\n";
  }
  function one(n) {
    if (n.nodeType === 3) return n.textContent;
    if (n.nodeType !== 1) return "";
    const t = n.tagName, math = n.getAttribute("data-math");
    if (math) return n.classList.contains("math-block") ? `\n$$\n${math}\n$$\n\n` : `$${math}$`;
    if (/^(BUTTON|MAT-ICON|STYLE|SCRIPT|SVG|SOURCES-CAROUSEL-INLINE|SOURCE-FOOTNOTE)$/i.test(t) || n.getAttribute("aria-hidden") === "true") return "";
    if (t === "CODE-BLOCK" || t === "PRE") {
      const c = $("code", n), lang = flat(textOf($(".code-block-decoration span", n))).toLowerCase();
      return "\n```" + (/^[\w+#-]{1,20}$/.test(lang) ? lang : "") + "\n" + ((c || n).textContent || "").replace(/\n$/, "") + "\n```\n\n";
    }
    if (t === "CODE") return "`" + n.textContent + "`";
    if (t === "BR") return "\n";
    if (t === "HR") return "\n---\n\n";
    if (/^H[1-6]$/.test(t)) return "\n" + "#".repeat(+t[1]) + " " + kids(n).trim() + "\n\n";
    if (t === "P") return kids(n).trim() + "\n\n";
    if (t === "UL" || t === "OL") return list(n, t === "OL");
    if (t === "TABLE") return table(n);
    if (t === "BLOCKQUOTE") return kids(n).trim().replace(/^/gm, "> ") + "\n\n";
    if (t === "B" || t === "STRONG") { const x = kids(n); return x.trim() ? `**${x.trim()}**` : x; }
    if (t === "I" || t === "EM") { const x = kids(n); return x.trim() ? `*${x.trim()}*` : x; }
    if (t === "A" && /^https?:/.test(n.href)) return `[${kids(n).trim() || n.href}](${n.href})`;
    return kids(n);
  }
  return lines(one(node));
}

# -*- coding: utf-8 -*-
"""擴充功能 background.js 的視窗分配：用 node 跑，Chrome 的 API 換成假的。

    python -X utf8 dev/ext_test.py
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if not shutil.which("node"):
    print("沒有 node，跳過\n0 項檢查，0 項失敗")
    sys.exit(0)
bg = (ROOT / "web_ext/background.js").read_text(encoding="utf-8").replace("\npoll();\n", "\n", 1)
js = r"""
const wins = new Map(), sess = {}, sent = [], out = []; let id = 100, heard, seen;
const LUMINA = {server: "", token: ""}; globalThis.LUMINA = LUMINA; globalThis.importScripts = () => {};
const upd = new Set(), ev = () => ({addListener(){}, removeListener(){}});
const mk = (url, state) => { const w = {id: ++id, state, tabs: [{id: ++id, windowId: id - 1, active: true, url, busy: false}]}; wins.set(w.id, w); return w; };
const tabOf = t => [...wins.values()].flatMap(w => w.tabs).find(x => x.id === t);
globalThis.chrome = {
  alarms: {create(){}, onAlarm: ev()}, runtime: {onStartup: ev(), onInstalled: ev(), onMessage: {addListener: f => { heard = f; }}, reload(){}},
  storage: {session: {get: async k => k === null ? {...sess} : {[k]: sess[k]}, set: async o => Object.assign(sess, o), remove: async k => { delete sess[k]; }}},
  windows: {getAll: async () => [...wins.values()], get: async i => { if (!wins.has(i)) throw Error("no"); return wins.get(i); }, create: async o => mk(o.url, o.state), remove: async i => { wins.delete(i); }},
  tabs: {get: async i => tabOf(i), update: async (i, o) => { tabOf(i).url = o.url; upd.forEach(f => f(i, {status: "complete"})); }, onUpdated: {addListener: f => upd.add(f), removeListener: f => upd.delete(f)},
    sendMessage: async (i, m) => { const t = tabOf(i); if (!t) throw Error("gone");
      if (m.kind === "lumina-state") return {hidden: false, busy: t.busy}; if (m.kind === "lumina-goto"){ t.url = m.url; return {ok: true}; }
      if (m.kind === "lumina-job"){ if (t.busy) return {accepted: false}; t.busy = true; seen = m.job; sent.push([m.job.id, t.windowId]); return {accepted: true}; }
      if (m.kind === "lumina-stop"){ sent.push(["stop:" + m.id, t.windowId]); return {ok: true}; } return {}; }}};
const real = setTimeout; globalThis.setTimeout = (f, ms) => real(f, Math.min(ms, 5) + (ms >= 40000 ? 50 : 0));
globalThis.fetch = async (u, o) => { out.push([u.split("/").pop(), JSON.parse(o.body)]); return {ok: true, json: async () => ({})}; };
__BG__
(async () => {
  const U = u => `https://gemini.google.com/u/${u}/app`, R = {};
  mk("https://news.example.com/", "normal");
  const old = mk("about:blank", "minimized");
  await handle({id: "m1", action: "send", url: U(1)});
  R.adopt = sent[0][1] === old.id;                                  // 平常：沿用縮在工作列的那個
  await Promise.all([handle({id: "a", action: "send", url: U(1), lane: "s1"}), handle({id: "b", action: "send", url: U(2), lane: "s2"})]);
  const w = Object.fromEntries(sent);
  R.apart = new Set([w.m1, w.a, w.b]).size;                         // 三個各自的視窗
  R.minimized = [w.a, w.b].every(x => wins.get(x).state === "minimized");
  await handle({id: "x", action: "stop", target: "b", lane: "s2"});
  R.stop = sent.at(-1)[1] === w.b;
  tabOf(wins.get(w.a).tabs[0].id).busy = false;
  await handle({id: "a2", action: "send", url: U(1) + "/c1", lane: "s1"});
  R.reuse = sent.at(-1)[1] === w.a;                                 // 同一個副帳沿用自己的視窗
  await handle({id: "c", action: "close", lane: "s1"});
  R.closed = [wins.has(w.a), wins.has(w.b), wins.has(w.m1)];
  await handle({id: "a3", action: "send", url: U(1), lane: "s1"});
  R.again = wins.has(sent.at(-1)[1]) && ![w.b, w.m1].includes(sent.at(-1)[1]);
  wins.get(w.b).tabs[0].busy = false;
  const ask1 = (i) => { let r; heard({kind: "lumina-file", id: "f1", i, from: 0}, null, x => { r = x.b64 && [x.b64, x.end]; }); return r; };
  await handle({id: "f1", action: "send", url: U(2), lane: "s2", files: [{name: "a", b64: "AA"}, {name: "b", b64: "BB"}]});
  R.files = [JSON.stringify(seen.files), ask1(0), ask1(1)];          // 附件內容不跟工作一起給，分頁一個一個拿
  heard({kind: "lumina-result", id: "f1", result: {}});
  R.freed = ask1(0) === undefined;
  R.keys = Object.keys(sess).sort();
  console.log(JSON.stringify(R)); process.exit(0);
})();
"""
p = subprocess.run(["node", "-"], input=js.replace("__BG__", bg).encode("utf-8"), capture_output=True, timeout=60)
want = {"adopt": True, "apart": 3, "minimized": True, "stop": True, "reuse": True, "closed": [False, True, True], "again": True, "files": ['[{"name":"a"},{"name":"b"}]', ["AA", True], ["BB", True]], "freed": True,
        "keys": ["luminaWindow", "luminaWindow:s1", "luminaWindow:s2"]}
try:
    got = json.loads(p.stdout.decode("utf-8"))
except ValueError:
    got = {"error": p.stderr.decode("utf-8", "replace")[-600:]}
bad = [k for k in want if got.get(k) != want[k]]
for k in bad:
    print("✗", k, got.get(k), "應該是", want[k])
if "error" in got:
    print(got["error"])
v = json.loads((ROOT / "web_ext/manifest.json").read_text(encoding="utf-8"))["version"]
if f'BUILD = "{v}"' not in bg:
    bad.append("版本"); print("✗ manifest.json 和 background.js 的版本不一樣")

# ---------------------------------------------------------------- content.js：按了傳送，網頁沒有反應
js = r"""
let clock = 1e12; Date.now = () => clock; globalThis.setTimeout = (f, ms) => { clock += ms || 0; setImmediate(f); return 0; }; globalThis.clearTimeout = () => {};
let heard, result, S;
const node = (o = {}) => ({textContent: "", innerText: "", childNodes: [], children: [], getAttribute: k => (o.attr || {})[k] ?? null, focus(){}, dispatchEvent(){}, click(){}, closest: () => null, getClientRects: () => [1], querySelectorAll: () => [], querySelector: () => null, ...o});
globalThis.location = {href: "https://gemini.google.com/u/1/app", pathname: "/u/1/app", origin: ""};
globalThis.KeyboardEvent = globalThis.InputEvent = class {};
const q = (s) => {
  if (s.includes("ql-editor")) return [S.editor];
  if (s === "user-query") return Array(S.sent ? 1 : 0).fill(node());
  if (s === "model-response") return S.sent ? [S.answer] : [];
  if (s.includes("停止")) return S.sent && S.left-- > 0 ? [node()] : [];
  if (s.includes("傳送訊息")) return [S.button];
  if (s.includes("aria-label*='@'")) return [node({attr: {"aria-label": "Google 帳戶：甲 (a@x.tw)"}})];
  if (s === "img") return [{src: "https://lh3.google.com/a/x"}];
  return [];
};
globalThis.document = {get hidden(){ return S.hidden; }, querySelectorAll: q, querySelector: s => q(s)[0] || null, body: node(), documentElement: {dataset: {}},
  execCommand: (c, _u, t) => { if (c === "insertText") S.editor.textContent = t; }};
const logs = [];
globalThis.chrome = {runtime: {onMessage: {addListener: f => { heard = f; }}, sendMessage: m => { if (m.kind === "lumina-log") logs.push(m.text); if (m.kind === "lumina-result") result(m.result); return Promise.resolve(); }}};
__CT__
async function go(need, more = {}) {          // need：第幾下才有反應
  S = {sent: false, hidden: false, clicks: 0, left: 2, editor: node(), ...more};
  S.answer = node({innerText: "答案", textContent: "答案", childNodes: [{nodeType: 3, textContent: "答案"}], nodeType: 1, tagName: "DIV"});
  S.button = node({attr: {"aria-label": "傳送訊息"}, click(){ S.clicks++; if (S.clicks >= need) { S.sent = true; S.editor.textContent = ""; } else if (S.cleared) S.editor.textContent = ""; }});
  const r = await new Promise(ok => { result = ok; heard({kind: "lumina-job", job: {id: "j", action: "send", url: location.href, email: "a@x.tw", text: "問題在這裡"}}, null, () => {}); });
  return [r.ok, r.ok ? r.markdown : r.stage, S.clicks];
}
(async () => {
  console.log(JSON.stringify([await go(1), await go(2), await go(99), await go(99, {hidden: true}), await go(99, {cleared: true})])); process.exit(0);
})();
"""
ct = (ROOT / "web_ext/content.js").read_text(encoding="utf-8")
p = subprocess.run(["node", "-"], input=js.replace("__CT__", ct).encode("utf-8"), capture_output=True, timeout=60)
try:
    got = json.loads(p.stdout.decode("utf-8"))
except ValueError:
    got = [p.stderr.decode("utf-8", "replace")[-900:]] * 5
cases = [("正常：按一下就送出", [True, "答案", 1]), ("第一下沒反應：再按一次就送出", [True, "答案", 2]), ("一直沒反應：確定沒送出", [False, "before", 3]),
         ("頁面隱藏：看不準，不再按", [False, "after", 1]), ("輸入框清空了：可能已經送出，不再按", [False, "after", 1])]
for (name, w), g in zip(cases, got):
    if g != w:
        bad.append(name); print("✗", name, g, "應該是", w)
print(f"{len(want) + len(cases) + 1} 項檢查，{len(bad)} 項失敗")
sys.exit(bool(bad))

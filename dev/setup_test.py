# -*- coding: utf-8 -*-
"""額度原則、AI 助手的通行碼、沒有 Antigravity 的電腦、解除安裝的測試。不連網、不碰使用者的資料。

    python -X utf8 dev/setup_test.py
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import assistants    # noqa: E402
import jobs          # noqa: E402
import quota         # noqa: E402
import release       # noqa: E402
import server        # noqa: E402

fails, count = [], 0


def check(label, got, want=True):
    global count
    count += 1
    if got != want:
        fails.append(f"{label}：得到 {str(got)[:400]!r}，應該是 {want!r}")


tmp = tempfile.TemporaryDirectory(prefix="lumina_setup_")
T = Path(tmp.name).resolve()

# ---- 額度 ----
now = time.time()
iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
usage = {"groups": [{"name": "Gemini Models", "buckets": [
    {"window": "weekly", "remaining_fraction": 0.32, "reset_time": iso(now + 3.5 * 86400)},
    {"window": "5h", "remaining_fraction": 0.05, "reset_time": iso(now - 60)}]}, {"name": "Claude", "buckets": [{"window": "5h", "remaining_fraction": 0.0}]}]}
w = quota.main_windows(usage)
check("主帳只看 Gemini 那一組", (w["weekly"]["left"], w["5h"]["left"]), (32, 100))
check("平均用的話該剩多少", quota.even("weekly", now + 3.5 * 86400, now), 50)
check("最緊的是每週", quota.lowest(w), (32, "weekly"))
check("沒有資料", (quota.main_windows({}), quota.line({}), quota.lowest({})), ({}, "用量不明", (None, None)))
check("額度用完說得出時間", bool(re.fullmatch(r"主帳的額度用完了，\d\d/\d\d \d\d:\d\d 恢復。", quota.explain("Individual quota reached. Please upgrade. Resets in 3h46m55s."))))
check("別的錯誤不當成額度", quota.explain("invalid model selection"), "")
check("沒有原則時叫它先問", "先問使用者" in quota.rule_text(""))
check("有原則就照做", "審稿用副帳" in quota.rule_text(" 審稿用副帳 ") and "不用再問" in quota.rule_text("審稿用副帳"))

# ---- 日文的 Gemini 用量頁（照字面推測的樣子，沒有真的日文帳號可以對） ----
import webgem        # noqa: E402
u = webgem.parse_usage({"text": "現在の使用状況\n5 時間の上限\n40% 使用\n午後11:35 にリセット\n週間の上限\n残り 80%\n12月9日 にリセット"})
check("日文的用量", (u.get("h5"), u.get("week"), "h5_reset" in u, "week_reset" in u), (40.0, 20.0, True, True))
check("日文的上午下午", time.strftime("%H:%M", time.localtime(webgem.reset_time("午後3:05 にリセット"))), "15:05")

# ---- 助手的通行碼 ----
A = assistants.Assistants(T / "setting", ROOT)
s = A.add("codex")
tok = A.load()["codex"]["token"]
check("設定內容不含通行碼", tok in json.dumps(s), False)
check("再按一次沿用", (A.add("codex"), A.load()["codex"]["token"])[1], tok)
check("認得通行碼", A.find(tok)[0], "codex")
check("不認得的", (A.find("x"), A.find("")), (None, None))
(T / "setting" / "claude_token").write_text("old", encoding="utf-8")
check("橋接程式拿到自己的", assistants.token_for(T, ["x", "--as", "codex"]), tok)
check("沒有代號用舊的", assistants.token_for(T, ["x"]), "old")
check("代號不能是路徑", assistants.token_for(T, ["x", "--as", "../x"]), "old")
try:
    import tomllib                          # Python 3.11 以上才有
except ImportError:
    tomllib = None
if tomllib:
    check("Codex 的設定是合法的 TOML", tomllib.loads(s["text"])["mcp_servers"]["lumina"]["args"][1:], ["--as", "codex"])
check("桌面版的設定是合法的 JSON", json.loads(A.setup("claude-desktop")["text"])["mcpServers"]["lumina"]["env"], {"PYTHONUTF8": "1"})

# ---- 伺服器：通行碼、不能改檔、額度原則 ----
server.SETTING_DIR, server.SETTINGS, server.USAGE_CACHE = T / "setting", T / "setting" / "config.json", T / "usage.json"
server.ASSIST = A
server.agy_installed = lambda: True          # 測試不需要真的裝 Antigravity
server.JOBS = jobs.Manager(T / "jobs", server.JobOps())
made = []
server.JOBS.create = lambda **k: made.append(k) or {"id": "j1", **k}
srv = server.Server(("127.0.0.1", 0), server.Handler)
server.PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{server.PORT}"


def call(path, data=None, token=""):
    h = {"Content-Type": "application/json", "Origin": URL, **({"X-Lumina-Token": token} if token else {})}
    try:
        r = urllib.request.urlopen(urllib.request.Request(URL + path, None if data is None else json.dumps(data).encode(), h), timeout=20)
    except urllib.error.HTTPError as e:
        r = e
    return json.loads(r.read())


check("沒有通行碼不能派", call("/api/jobs/create", {"prompt": "x"})["ok"], False)
check("通行碼不對不能派", call("/api/jobs/create", {"prompt": "x"}, "bad")["ok"], False)
check("舊的通行碼照常能用", call("/api/jobs/create", {"prompt": "x"}, "old")["ok"])
proj = T / "proj"
proj.mkdir()
server.check_work_dir, server.CODE = (lambda p: ""), T / "code"
server.open_ws = lambda p: {"id": "w1", "work_dir": str(p)}
server.ws_dir = lambda w: w["work_dir"]
job = {"prompt": "x", "work_dir": str(proj)}
check("一般助手可以派改檔的", (call("/api/jobs/create", job, tok)["ok"], made[-1]["read_only"]), (True, None))
call("/api/assistants", {"act": "read_only", "id": "codex", "value": True})
check("設成不能改檔後一律唯讀", (call("/api/jobs/create", job, tok)["ok"], made[-1]["read_only"]), (True, True))
check("不能自己說可以", (call("/api/jobs/create", {**job, "read_only": False, "only_read": False}, tok)["ok"], made[-1]["read_only"]), (True, True))
check("不能派驗收", "不能改檔" in call("/api/jobs/create", {**job, "accept": "python t.py"}, tok)["message"])
check("不能同意離開沙盒", "不能改檔" in call("/api/jobs/answer", {"id": "j1", "decision": "allow_all"}, tok)["message"])
check("不影響別的助手", (call("/api/jobs/create", job, "old")["ok"], made[-1]["read_only"]), (True, None))
check("清單不含通行碼", tok in json.dumps(call("/api/assistants")), False)
check("記下額度原則", (call("/api/jobs/quota_rule", {"rule": "審稿用副帳"}, tok)["ok"], server.load_settings()["quota_rule"]), (True, "審稿用副帳"))
check("額度原則要通行碼", call("/api/jobs/quota_rule", {"rule": "亂改"})["ok"], False)
check("助手看得到原則", "審稿用副帳" in server.accounts_text())
server.USAGE_CACHE.write_text(json.dumps({"groups": [{"name": "Gemini", "buckets": [{"window": "weekly", "remaining_fraction": 0.1, "reset_time": iso(now + 9e4)}]}]}), encoding="utf-8")
check("快用完時派工會提醒", "只剩 10%" in call("/api/jobs/create", {"prompt": "x"}, "old")["quota"])
check("網頁版不提醒主帳", server.quota_note("web:neon-high"), "")
who = lambda k: next(x for x in call("/api/assistants")["items"] if x["id"] == k)
check("沒接過的不顯示", (who("claude-desktop")["added"], who("claude-desktop")["seen"]), (False, None))
import importlib.util   # noqa: E402
spec = importlib.util.spec_from_file_location("bridge", ROOT / "tools/claude_bridge_mcp.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
bridge.API, argv = URL, sys.argv[:]
bridge.CLIENT["name"] = "local-agent-mode-lumina"
bridge.hello()
check("以前接好的連進來：看得出已經接上", (who("claude-desktop")["seen"] is not None, who("claude-desktop")["added"], who("claude-code")["seen"]), (True, False, None))
bridge.CLIENT["name"] = "claude-code"
sys.argv = ["x", "--as", "claude-code"]
check("用新設定的不算以前接好的", "X-Lumina-Client" in bridge.hdr(), False)
sys.argv = argv
bridge.CLIENT["name"] = "怪名字\r\nX-Evil: 1"
check("名字不能夾帶別的標頭", bridge.hdr()["X-Lumina-Client"], "X-Evil 1")
check("重開後還記得", assistants.Assistants(T / "setting", ROOT).seen().keys(), {"claude-desktop": 1}.keys())
check("光報名字不能派工", call("/api/jobs/create", {"prompt": "x"})["ok"], False)
call("/api/assistants", {"act": "remove", "id": "codex"})
check("移除後不能派", "移除" in call("/api/jobs/create", {"prompt": "x"}, tok)["message"])

# ---- 沒有 Antigravity 的電腦 ----
server.agy_installed = lambda: False
server.agy_account = lambda: 1 / 0
server.local_models = lambda: []
server.LOCAL_UP[0] = False
server.WEB.models = lambda: []
r = call("/api/models")
check("什麼都沒有：顯示開始畫面", (r["setup"], r["models"], r["error"]), (True, [], None))
check("派工說得出原因", "首頁" in call("/api/jobs/create", {"prompt": "x"}, "old")["message"])
server.WEB.models = lambda: [{"id": i, "name": i} for i in ("web:helium-low", "web:helium-high", "web:neon-high")]
r = call("/api/models")
check("有網頁版：直接能用", (r["setup"], r["default"], len(r["models"])), (False, "web:helium-high", 3))
check("派工自動用網頁版", (call("/api/jobs/create", {"prompt": "x"}, "old")["ok"], made[-1]["model"]), (True, "web:helium-high"))
check("用量不報錯", call("/api/usage"), {})
try:
    server.run_agy_text("x", "title")
    check("背景小工作不跑", "跑了")
except RuntimeError as e:
    check("背景小工作不跑", "Antigravity" in str(e))
check("登出時不當成模型下架", r.get("stale"))

# ---- 設定：同時讀寫不會變回預設值，只改有送出的項目 ----
server.save_settings({"instructions": "我的指示", "font_size": "large"})
stop, seen = threading.Event(), []
reader = [threading.Thread(target=lambda: [seen.append(server.load_settings()["instructions"]) for _ in iter(lambda: stop.is_set(), True)], daemon=True) for _ in range(3)]
[t.start() for t in reader]
for n in range(60):
    server.save_settings({"bg_alpha": n})
stop.set()
[t.join() for t in reader]
check("邊寫邊讀都是完整的", set(seen), {"我的指示"})
call("/api/settings", {"font_size": "small"})
check("只改有送出的", (server.load_settings()["font_size"], server.load_settings()["instructions"], server.load_settings()["bg_alpha"]), ("small", "我的指示", 59))
call("/api/settings", {"instructions": server.DEFAULT_INSTRUCTIONS["zh"]})
call("/api/settings", {"lang": "ja"})
check("換語言時沒改過的指示跟著換", server.load_settings()["instructions"], server.DEFAULT_INSTRUCTIONS["ja"])
check("沒有留下暫存檔", list((T / "setting").glob("*.tmp")), [])

# ---- 前端元件跟著程式附，不從外部載入 ----
page = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
check("沒有從外部網站載入程式", re.findall(r'<(?:script|link)[^>]+(?:src|href)="https?:[^"]+', page), [])
for f in re.findall(r'(?:src|href)="(/vendor/[^"]+)"', page):
    q = urllib.request.urlopen(URL + f, timeout=10)
    check(f"{f} 讀得到", (q.status, "css" in q.headers["Content-Type"] or "javascript" in q.headers["Content-Type"]), (200, True))
check("字型讀得到", urllib.request.urlopen(URL + "/vendor/katex/fonts/KaTeX_Main-Regular.woff2", timeout=10).headers["Content-Type"], "font/woff2")
check("不能讀到外面", "error" in call("/vendor/..%2f..%2fserver.py"))

# ---- 舊的桌面捷徑 ----
lnk = T / "Lumina.lnk"
lnk.write_bytes(b"L\0" + f"C:\\Windows\\System32\\wscript.exe \"{server.ROOT}\\x.vbs\"".encode("utf-16-le"))
check("認得靠 VBScript 的捷徑", server.needs_vbs(lnk))
lnk.write_bytes(f"C:\\Windows\\System32\\wscript.exe D:\\別的\\x.vbs".encode("utf-16-le"))
check("別的資料夾的不動", server.needs_vbs(lnk), False)
srv.shutdown()

# ---- 本地模型沒有沙盒：自動模式下不跑會刪整個資料夾的程式，其他照常 ----
server.PERM_LOG = T / "perm.jsonl"
server.SETTINGS.write_text(json.dumps({"auto_approve": True}), encoding="utf-8")
(proj / "wipe.py").write_text("import shutil\nshutil.rmtree('build')\n", encoding="utf-8")
(proj / "ok.py").write_text("print(1)\n", encoding="utf-8")
run = {"emit": lambda e: None, "cwd": str(proj), "work_dir": str(proj), "sandbox": False}
judge = lambda f: server._judge_tool("run_command", {"CommandLine": f"python {f}", "Cwd": str(proj)}, run, "c", "c", None)["decision"]
check("沒有沙盒：刪資料夾的程式擋下", judge("wipe.py"), "deny")
check("沒有沙盒：一般程式照常", judge("ok.py"), "auto_approve")

# ---- 發布的檔案 ----
check("清單裡的檔案都在", [f for f in release.PROGRAM_FILES if not (ROOT / f).is_file()], [])
need = {m for f in release.PROGRAM_FILES if f.endswith(".py") for m in re.findall(r"^\s*(?:import|from) (\w+)", (ROOT / f).read_text(encoding="utf-8"), re.M) if (ROOT / f"{m}.py").is_file()}
check("用到的模組都有打包", sorted(m for m in need if f"{m}.py" not in release.PROGRAM_FILES), [])
for f in ("tools/start.ps1", "tools/uninstall.ps1"):
    check(f"{f} 開頭有 BOM", (ROOT / f).read_bytes()[:3], b"\xef\xbb\xbf")
check("install.ps1 只有英文字元", (ROOT / "install.ps1").read_bytes().isascii())

# ---- 一行安裝：中斷過的要能重來，解除安裝留下的資料要保留 ----
def install(zip_, dest):
    env = {**os.environ, "LUMINA_ZIP": str(zip_), "LUMINA_DIR": str(dest), "LUMINA_NO_START": "1"}
    return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"Get-Content -Raw '{ROOT / 'install.ps1'}' | Invoke-Expression"], env=env, capture_output=True, timeout=60)


z = T / "l.zip"
with zipfile.ZipFile(z, "w") as f:
    for n in ("server.py", "version.py", "static/a.txt", "tools/start.ps1"):
        f.writestr(f"Lumina/{n}", "new")
dest = T / "inst" / "Lumina"
(T / "inst" / "Lumina.installing").mkdir(parents=True)                       # 上次做到一半
(T / "inst" / "Lumina.installing" / "junk").write_text("x")
r = install(z, dest)
if r.returncode or not dest.is_dir():
    sys.exit("一行安裝失敗：\n" + (r.stdout + r.stderr).decode("utf-8", "replace"))
check("安裝完成", (r.returncode, sorted(p.name for p in dest.iterdir()), (T / "inst" / "Lumina.installing").exists()), (0, ["server.py", "static", "tools", "version.py"], False))
(dest / "server.py").unlink()
(dest / "data").mkdir()
(dest / "data" / "me.json").write_text("mine")
install(z, dest)
check("重裝保留原本的資料", ((dest / "data" / "me.json").read_text(), (dest / "server.py").read_text()), ("mine", "new"))

# ---- 解除安裝：在暫存資料夾放一份假的，真的跑一次 ----


def fake(name):
    d = T / name / "Lumina"
    files = ["server.py", "version.py", "static/a.txt", "tools/uninstall.ps1"]
    for f in files + ["data/history/1.json", "output/a.md", "setting/config.json", "runtime/python.exe", "components/x/y.dll", "web_ext/config.js", "我的筆記.txt"]:
        (d / f).parent.mkdir(parents=True, exist_ok=True)
        (d / f).write_text("x", encoding="utf-8")
    (d / "tools/uninstall.ps1").write_bytes((ROOT / "tools/uninstall.ps1").read_bytes())
    (d / "manifest.json").write_text(json.dumps({"files": {f: "" for f in files + ["../outside.txt"]}}), encoding="utf-8")
    (T / name / "outside.txt").write_text("x", encoding="utf-8")
    return d


def remove(d):
    return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(d / "tools/uninstall.ps1"), "-Quiet"], capture_output=True, timeout=60)


left = lambda d: sorted(str(p.relative_to(d)).replace("\\", "/") for p in d.rglob("*") if p.is_file())
d = fake("a")
r = remove(d)
check("解除安裝成功", (r.returncode, r.stderr), (0, b""))
check("只留個人資料和使用者放的檔案", left(d), ["data/history/1.json", "output/a.md", "setting/config.json", "我的筆記.txt"])
check("不碰資料夾外面", (T / "a" / "outside.txt").is_file())
d = fake("b")
(d / ".git").mkdir()
n = len(left(d))
check("開發用的資料夾不刪", (remove(d).returncode, len(left(d))), (1, n))
d = fake("c")
(d / "server.py").unlink()
n = len(left(d))
check("不像 Lumina 的資料夾不刪", (remove(d).returncode, len(left(d))), (1, n))

tmp.cleanup()
for f in fails:
    print("✗", f)
print(f"{count} 項檢查，{len(fails)} 項失敗")
sys.exit(bool(fails))

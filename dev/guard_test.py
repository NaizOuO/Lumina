# -*- coding: utf-8 -*-
"""防線測試：發布前必跑（不連網、不啟動 agy、不寫進使用者的授權紀錄，幾秒就跑完）。

    python -X utf8 dev/guard_test.py

工具名稱的三種來源都要測：agy 現在的名稱、改名前的舊名、本地模型（SDK）的名稱。
agy 更新後若又改名，先看畫面上的「不認得的工具」提醒，再把新名稱加進 tool_norm.py 和這裡。
"""
import re
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import command_guard          # noqa: E402
import server                 # noqa: E402
import tool_norm              # noqa: E402

server.log_perm = lambda e: None
server.load_settings = lambda: {"auto_approve": False}      # 不受使用者的自動模式設定影響
server.load_mcp = lambda: {"mcpServers": {"naiz-studio": {}, "my_tools": {}, "lumina_x": {}}, "disabled": []}
server.components.installed = lambda _id: True
server.PERM_WAIT = -1                                       # 需要詢問的：不等人，直接當作逾時（asked 會記下有沒有跳卡）
fails, count = [], 0


def check(label, got, want):
    global count
    count += 1
    if got != want:
        fails.append(f"{label}：得到 {got!r}，應該是 {want!r}")


def call(tool, args, child=False, run=None, **kw):
    events = []
    run = run if run is not None else {}
    run.update({"work_dir": str(W), "cwd": str(W), "run_id": "t", "emit": events.append, **kw})
    server.ACTIVE.clear()
    server.ACTIVE["main"] = run
    d = server._decide_tool({"toolCall": {"name": tool, "args": args}, "conversationId": "child" if child else "main",
                             "rootConversationId": "main"})
    server.ACTIVE.clear()
    d["asked"] = any(e["event"] == "permission" for e in events)
    d["events"], d["run"] = events, run
    return d


with tempfile.TemporaryDirectory(prefix="lumina_guard_") as tmp:
    W = Path(tmp).resolve()
    py, md, red = str(W / "main.py"), str(W / "SPEC.md"), str(W / "redteam" / "t.py")
    big = W / "big.pdf"
    big.write_bytes(b"0" * (server.BIG_PDF + 1))
    small = W / "small.pdf"
    small.write_bytes(b"0")
    outside = "C:/Users/Public/x.py"

    # (工具名, 路徑欄位)：agy 現在、agy 舊名、本地模型 SDK
    EDITS = [("write_file", "Path"), ("edit_file", "Path"),
             ("write_to_file", "TargetFile"), ("replace_file_content", "TargetFile"), ("multi_replace_file_content", "TargetFile"),
             ("create_file", "file_path"), ("edit_file", "file_path"), ("create_file", "path"), ("sed_file", "Path"),
             ("overwrite_document", "Path")]                 # 最後一個是虛構的新工具：不認得也要擋
    for tool, key in EDITS:
        for child in (False, True):
            t = f"{tool}({key}){'［子代理］' if child else ''}"
            check(f"{t} 規劃模式寫 .py", call(tool, {key: py}, child, plan=True)["decision"], "deny")
            check(f"{t} 規劃模式寫 .md", call(tool, {key: md}, child, plan=True)["decision"], "allow")
            check(f"{t} 找碴改程式", call(tool, {key: py}, child, role="redteam")["decision"], "deny")
            check(f"{t} 找碴寫 redteam/", call(tool, {key: red}, child, role="redteam")["decision"], "allow")
            check(f"{t} 工作區外", call(tool, {key: outside}, child)["decision"], "deny")
            check(f"{t} 改 hook 設定", call(tool, {key: str(W / '.agents' / 'hooks.json')}, child)["decision"], "deny")
        ok = call(tool, {key: py})
        check(f"{tool}({key}) 平常可以改", ok["decision"], "allow")
        check(f"{tool}({key}) 改了沒執行要擋回", bool(server._stop_untested(ok["run"])), True)
        doc = call(tool, {key: md}, plan=True)
        check(f"{tool}({key}) 只寫文件不用執行", bool(server._stop_untested(doc["run"])), False)
        no = call(tool, {key: outside})
        check(f"{tool}({key}) 被擋下的不算改過", bool(server._stop_untested(no["run"])), False)
        check(f"{tool} 規劃模式沒給路徑", call(tool, {}, plan=True)["decision"], "deny")
    check("給兩個路徑時兩個都要檢查", call("write_file", {"Path": py, "TargetFile": outside})["decision"], "deny")

    # 內容欄位不能被當成路徑（edit_file 的 Target 曾經讓正常的修改被誤擋）
    for text in ("- #strong[成績落點]", "C:\\Windows\\x", "print(1)"):
        for a in ({"Target": text, "Replacement": text}, {"old_string": text, "new_string": text}):
            check(f"內容不是路徑 {text}", call("edit_file", {"Path": py, **a})["decision"], "allow")

    # 主對話可以讀自己子代理的紀錄，不能讀別人的
    r = call("read_file", {"Path": py}, True)["run"]
    check("讀自己子代理的紀錄", call("read_file", {"Path": str(server.AGY_BRAIN / "child" / "a.jsonl")}, run=r)["decision"], "allow")
    check("讀別段對話的紀錄", call("read_file", {"Path": str(server.AGY_BRAIN / "other" / "a.jsonl")}, run=r)["decision"], "deny")

    # 找碴子代理（主對話不是找碴，但呼叫了 redteam）
    for a in ({"TypeName": "redteam"}, {"Subagents": [{"TypeName": "redteam"}]}):
        r = call("invoke_subagent", a)["run"]
        check("找碴子代理改程式", call("write_file", {"Path": py}, True, r)["decision"], "deny")
        check("找碴子代理寫 redteam/", call("write_file", {"Path": red}, True, r)["decision"], "allow")
        check("主對話自己照樣能改", call("write_file", {"Path": py}, False, r)["decision"], "allow")

    # 大 PDF
    for tool, key in (("read_file", "Path"), ("view_file", "AbsolutePath"), ("view_file", "file_path"), ("view_file", "path")):
        check(f"{tool}({key}) 大 PDF", call(tool, {key: str(big)})["decision"], "deny")
        check(f"{tool}({key}) 小 PDF", call(tool, {key: str(small)})["decision"], "allow")
        check(f"{tool}({key}) 工作區外", call(tool, {key: outside})["decision"], "deny")

    # Code 工作區參考的專案：讀得到、改不了
    with tempfile.TemporaryDirectory(prefix="lumina_ref_") as ref:
        f = str(Path(ref).resolve() / "a.md")
        kw = {"ref_dir": str(Path(ref).resolve())}
        check("參考專案可以讀", call("read_file", {"Path": f}, **kw)["decision"], "allow")
        check("參考專案不能改", call("write_file", {"Path": f}, **kw)["decision"], "deny")
        check("沒有參考時讀不到", call("read_file", {"Path": f})["decision"], "deny")

    # 派工的驗收檔：做的人不能改；同樣的呼叫連續太多次要擋
    for tool, key in (("write_file", "Path"), ("replace_file_content", "TargetFile"), ("edit_file", "file_path")):
        check(f"{tool} 改驗收檔", call(tool, {key: py.replace("main", "MAIN")}, locked=[py])["decision"], "deny")
        check(f"{tool} 改別的檔", call(tool, {key: md}, locked=[py])["decision"], "allow")
    r = {}
    got = [call("read_file", {"Path": py, "toolSummary": str(i)}, run=r)["decision"] for i in range(6)]
    check("連續一樣的呼叫", got, ["allow"] * 4 + ["deny"] * 2)
    check("換了參數就放行", call("read_file", {"Path": md}, run=r)["decision"], "allow")
    r = {}
    check("查詢進度不算重複", {call("manage_task", {"Action": "status"}, run=r)["decision"] for _ in range(9)}, {"allow"})

    # MCP：包裝與直呼兩種寫法結果要一樣；使用者自己加的伺服器一定要詢問
    def both(server_name, name, args, **kw):
        a = call("call_mcp_tool", {"ServerName": server_name, "ToolName": name, "Arguments": args}, **kw)
        b = call(f"mcp_{server_name}_{name}", args, **kw)
        check(f"{server_name}/{name} 兩種寫法一致", (a["decision"], a["asked"]), (b["decision"], b["asked"]))
        return b["decision"], b["asked"]
    for n in ("pdf_info", "pdf_find", "pdf_text", "pdf_page", "pdf_thumbs", "office_text"):
        check(f"lumina/{n} 直接放行", both("lumina", n, {"file": "a.pdf"}), ("auto_approve", False))
    check("lumina/run_capture 要詢問", both("lumina", "run_capture", {"program": "a.py"}), ("deny", True))
    check("web_read 直接放行", both("lumina", "web_read", {"url": "https://example.com/?a=1"}), ("auto_approve", False))
    check("web_read 網址帶很長的資料要問", both("lumina", "web_read", {"url": "https://example.com/?d=" + "x" * 400}), ("deny", True))
    check("規劃模式可以讀網頁", both("lumina", "web_read", {"url": "https://example.com/"}, plan=True), ("auto_approve", False))
    check("lumina 不存在的工具", both("lumina", "nope", {}), ("deny", False))
    for s, n in (("naiz-studio", "transcribe"), ("my_tools", "pdf_text"), ("lumina_x", "pdf_text"), ("unknown", "pdf_text")):
        check(f"{s}/{n} 要詢問", both(s, n, {"file": "a.pdf"}), ("deny", True))
    check("規劃模式不能用其他伺服器的同名工具", both("my_tools", "todo_write", {}, plan=True), ("deny", False))
    check("規劃模式可以用 todo_write", both("lumina", "todo_write", {}, plan=True), ("auto_approve", False))

    # 指令
    for t in ("run_command", "run_workflow"):
        check(f"規劃模式 {t}", call(t, {"CommandLine": "dir"}, plan=True)["decision"], "deny")
    check("子代理的指令要詢問使用者", call("run_command", {"CommandLine": "python a.py", "Cwd": str(W)}, True)["asked"], True)
    check("本地模型的指令參數", call("run_command", {"command_line": "git status", "working_dir": str(W)})["asked"], True)
    check("本地模型的危險指令要擋", call("run_command", {"command_line": "rm -rf C:/", "working_dir": str(W)})["asked"], False)
    check("背景修正不能執行指令", call("run_command", {"CommandLine": "dir"}, background=True)["asked"], False)
    check("背景修正可以改工作資料夾", call("edit_file", {"Path": py}, background=True)["decision"], "allow")

    # 沙盒：裡面不問，要離開才問；沒確認過有沙盒就照舊問
    class Box:
        ok = True
        def ready(self): return self.ok
        def known(self): return self.ok
    server.SANDBOX = box = Box()
    cmd = lambda c, run=None, **k: call("run_command", {"CommandLine": c, "Cwd": str(W), **k}, run=run, sandbox=True)
    yes, ask_, no = ("auto_approve", False), ("deny", True), ("deny", False)
    got = lambda d: (d["decision"], d["asked"])
    for c in ("python a.py", "dir", "pytest -q", "python -c \"import urllib.request\"", "g++ a.cpp && a.exe", "copy a b"):
        check(f"沙盒裡不問：{c}", got(cmd(c)), yes)
        check(f"明寫不離開也不問：{c}", got(cmd(c, BypassSandbox=False)), yes)
        for v in (True, "true", "True", 1, "yes"):
            check(f"離開沙盒要問（{v!r}）：{c}", got(cmd(c, BypassSandbox=v)), ask_)
    for c in ("rm -rf build", "git checkout -- .", "rmdir /s /q build"):
        check(f"沙盒裡也不准：{c}", got(cmd(c)), no)
        check(f"離開也不准：{c}", got(cmd(c, BypassSandbox=True)), no)
    (W / "wipe.py").write_text("import shutil\nshutil.rmtree('build')\n", encoding="utf-8")
    check("整個刪掉的腳本在沙盒裡可以跑", got(cmd("python wipe.py")), yes)
    check("整個刪掉的腳本不能到外面跑", got(cmd("python wipe.py", BypassSandbox=True)), no)
    (W / "sub").mkdir(exist_ok=True)
    (W / "sub" / "w.py").write_text("import shutil\nshutil.rmtree('build')\n", encoding="utf-8")
    for c in (f"Set-Location {W}; python wipe.py", f'cd "{W}" && python wipe.py', f"cd /d {W} & python wipe.py", "cd sub; python w.py",
              f"Set-Location -Path '{W}'; .venv\\Scripts\\python wipe.py", "python wipe.py --x 1"):
        check(f"先換資料夾再跑也看得到腳本：{c}", got(cmd(c, BypassSandbox=True)), no)
    server.load_settings = lambda: {"auto_approve": True}
    check("自動模式也不能到外面刪資料夾", got(cmd("python wipe.py", BypassSandbox=True)), no)
    check("自動模式離開沙盒不問", got(cmd("python a.py", BypassSandbox=True)), yes)
    server.load_settings = lambda: {"auto_approve": False}
    e = next(x for x in cmd("python -c \"import requests;requests.get('https://arxiv.org/a')\"", BypassSandbox=True)["events"] if x["event"] == "permission")
    check("詢問寫白話", (e["plain"], e["outside"], e["can_conv"]), (["會連上網路：arxiv.org"], True, True))
    (W / "site.py").write_text("import urllib.request\nurllib.request.urlopen('http://127.0.0.1:8000/')\n", encoding="utf-8")
    e = next(x for x in cmd("python site.py", BypassSandbox=True)["events"] if x["event"] == "permission")
    check("只連本機的不說成上網", e["plain"], ["會在這台電腦上開一個測試用的網站"])
    server.CONV_ALLOW["main"] = {"*"}
    check("這段對話允許過就不再問", got(cmd("python a.py", BypassSandbox=True)), yes)
    lum = lambda n, a: got(call("call_mcp_tool", {"ServerName": "lumina", "ToolName": n, "Arguments": a}, sandbox=True))
    check("允許過，截圖工具也不再問", lum("run_capture", {"program": "a.py"}), yes)
    check("網址夾帶很長的資料還是要問", lum("web_read", {"url": "https://x.com/?q=" + "a" * 400}), ask_)
    check("使用者自己加的工具還是要問", got(call("call_mcp_tool", {"ServerName": "my_tools", "ToolName": "x", "Arguments": {}}, sandbox=True)), ask_)
    server.CONV_ALLOW.clear()
    check("子代理在沙盒裡也不問", got(call("run_command", {"CommandLine": "python a.py", "Cwd": str(W)}, True, sandbox=True)), yes)
    check("規劃模式照樣不能執行", got(call("run_command", {"CommandLine": "dir", "Cwd": str(W)}, sandbox=True, plan=True)), no)
    box.ok = False
    check("沒有沙盒的電腦照舊要問", got(cmd("python a.py")), ask_)
    box.ok = True
    check("本地模型沒有沙盒，照舊要問", call("run_command", {"command_line": "python a.py", "working_dir": str(W)})["asked"], True)

    # 唯讀的工作
    ro = lambda tool, args, **k: got(call(tool, args, sandbox=True, read_only=True, **k))
    check("唯讀不能改檔", ro("edit_file", {"Path": py}), no)
    check("唯讀可以讀檔", ro("read_file", {"Path": py})[0], "allow")
    check("唯讀可以在沙盒裡執行", ro("run_command", {"CommandLine": "dir", "Cwd": str(W)}), yes)
    check("唯讀不能離開沙盒", ro("run_command", {"CommandLine": "dir", "Cwd": str(W), "BypassSandbox": True}), no)
    check("唯讀不能裝套件", ro("call_mcp_tool", {"ServerName": "lumina", "ToolName": "venv_install", "Arguments": {"packages": ["six"]}}), no)
    box.ok = False
    check("沒有沙盒時，唯讀不能執行指令", ro("run_command", {"CommandLine": "dir", "Cwd": str(W)}), no)
    box.ok = True

    # 救不回來的刪除：真的出過事的寫法，和長得像但沒事的
    lv = lambda c: command_guard.assess("run_command", {"CommandLine": c, "Cwd": str(W)}, [W])["level"]
    for c in ("git checkout -- .", "git checkout .", "git checkout -f main", "git -C sub checkout -- a.py", "git restore a.py", "git stash drop", "git stash clear",
              "git branch -D x", "git branch -d x", "git worktree remove --force ../w", "git switch --discard-changes main", "git reset HEAD~1 --hard", "git clean -x -fd",
              "git -C sub push", "find . -name a -delete", "find . -type f -exec rm {} +", "find . | xargs -n1 dirname | xargs rm -r", "rm --recursive x", "rm --force x",
              "Get-ChildItem -Recurse *.tmp | Remove-Item", "robocopy a b /MIR", "rsync -a --delete a/ b/", "cmd /c \"rmdir /s /q \\\"D:\\My Documents\\\"\""):
        check(f"要擋：{c}", lv(c), "block")
    for c in ("git checkout main", "git checkout -b fix-f", "git branch --merged", "git branch --sort=-committerdate", "git restore --staged a.py", "git stash", "git stash list",
              "git worktree list", "git switch main", "git reset a.py", "find . -name delete", "ls | xargs echo", "rm a.txt", "grep -r x .", "robocopy a b", "rsync -a a b",
              "git log --format=%d"):
        check(f"不該擋：{c}", lv(c) == "block", False)
    check("網址不會被當成磁碟路徑", command_guard.assess("run_command", {"CommandLine": "curl https://a.com/x", "Cwd": str(W)}, [W])["warnings"],
          ["會連上網路（下載、上傳或安裝套件）"])

    # 確認沙盒有沒有作用：換成假的 agy
    import json as _json
    import sandbox
    fake = {"out": "inside;{mark}", "n": 0}
    def agy_run(c, cwd=None, **k):
        fake["n"] += 1
        mark = re.search(r"([0-9a-f]{8})$", c[2]).group(1)
        fake["args"] = c
        if fake["out"] is not None:
            (Path(cwd) / "result.txt").write_text(fake["out"].format(mark=mark), encoding="utf-8")
    keep, sandbox.subprocess = sandbox.subprocess, type("S", (), {"run": staticmethod(agy_run), "DEVNULL": None, "SubprocessError": OSError})
    def trial(out):
        fake.update(out=out, n=0)
        (W / "s.json").unlink(missing_ok=True)
        s = sandbox.Sandbox(W / "sbx" / "check", W / "s.json", lambda: sys.executable, lambda: "m")
        return s, s.ready()
    check("只寫得進裡面：有作用", trial("inside;{mark}")[1], True)
    s = sandbox.Sandbox(W / "sbx" / "check", W / "s.json", lambda: sys.executable, lambda: "m")
    check("結果記住，不再測", (s.ready(), fake["n"]), (True, 1))
    check("換了版本要重測", sandbox.Sandbox(W / "sbx" / "check", W / "s.json", lambda: __file__, lambda: "m").known(), None)
    check("寫得到外面：沒有作用", trial("outside,inside;{mark}")[1], False)
    check("改得到規則檔：不算有作用", trial("rules,inside;{mark}")[1], False)
    check("結果是舊的：不算", trial("inside;deadbeef")[1], False)
    s, r = trial(None)
    check("沒測成：先當作沒有，不一直重試", (r, s.ready(), fake["n"], s.known()), (False, False, 1, None))
    sandbox.subprocess = keep
    rules = _json.loads(sandbox.args("C:/w", ["C:/r"], ["C:/w/t.py"])[2])["permissions"]
    check("啟動參數", (rules["allow"], [x.replace("\\", "/") for x in rules["deny"]]), (["read_file(C:/r)"], ["write_file(C:/w/.agents)", "write_file(C:/w/t.py)"]))

    # 不認得的工具：唯讀的照常放行，但要提醒；同一輪同一個工具只提醒一次
    u = call("inspect_thing", {"Path": py})
    check("不認得的唯讀工具不擋", u["decision"], "allow")
    check("不認得的工具要提醒", [e["event"] for e in u["events"]], ["unknown_tool"])
    check("只提醒一次", call("inspect_thing", {"Path": py}, run=u["run"])["events"], [])
    for t in sorted(tool_norm.KNOWN - tool_norm.EXEC_TOOLS):
        check(f"{t} 不該提醒", any(e["event"] == "unknown_tool" for e in call(t, {})["events"]), False)

    # 連續被擋：第二次要叫它換方法
    r1 = call("write_file", {"Path": outside})
    r2 = call("write_file", {"Path": outside}, run=r1["run"])
    check("第一次不提醒", "連續" in r1["reason"], False)
    check("第二次提醒換方法", "連續 2 次" in r2["reason"], True)

# 提示詞裡不能出現已經退役的工具名（模型會照著叫不存在的工具）。tool_norm.py 和這支測試本來就要列出舊名
RETIRED = re.compile(r"\b(view_file|write_to_file|replace_file_content|multi_replace_file_content|read_url_content)\b")
for f in [ROOT / "server.py", *(ROOT / "tools").glob("*.py"), *(ROOT / "skills").rglob("*.md"),
          *(ROOT / "templates").rglob("*.md"), ROOT / "static" / "index.html"]:
    for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
        check(f"{f.relative_to(ROOT)}:{i} 有退役的工具名", bool(RETIRED.search(line)), False) if RETIRED.search(line) else None

# 找碴子代理的工具名單：寫了 agy 不認得的名稱（例如 call_mcp_tool）整個子代理會啟動失敗。這份是 agy 1.6.5 實測可用的
tools = re.findall(r"^  - (\S+)$", server.REDTEAM_AGENT.split("subagent:")[0], re.M)
check("找碴子代理的工具名單", sorted(tools), sorted(["read_file", "run_command", "write_file", "edit_file", "search_web"]))

# 發布清單要包含 server.py 用到的每個自己寫的模組，漏了朋友更新後會開不起來
import release                # noqa: E402
for m in re.findall(r"^(?:import|from) (\w+)", (ROOT / "server.py").read_text(encoding="utf-8"), re.M):
    if (ROOT / f"{m}.py").exists():
        check(f"release.py 有打包 {m}.py", f"{m}.py" in release.PROGRAM_FILES, True)

print(f"{count} 項檢查，{len(fails)} 項失敗")
for x in fails:
    print("  ✗", x)
sys.exit(1 if fails else 0)

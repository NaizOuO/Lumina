# -*- coding: utf-8 -*-
"""工作（派工）的測試：真的伺服器入口＋真的橋接程式，只把模型換成假的。發布前必跑，不連網、不碰使用者的資料。

    python -X utf8 dev/job_test.py
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import claude_bridge_mcp as bridge   # noqa: E402
import jobs                          # noqa: E402
import recipes                       # noqa: E402
import server                        # noqa: E402
bridge.API = "http://127.0.0.1:1"            # 測試不能連到正在用的 Lumina

if "--child" in sys.argv:            # 給「伺服器結束時子程序也要結束」用：開一個會睡很久的子程序，再等著被關掉
    c = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    server.die_with_me(c)
    print(c.pid, flush=True)
    time.sleep(60)

fails, count = [], 0


def check(label, got, want=True):
    global count
    count += 1
    if got != want:
        fails.append(f"{label}：得到 {str(got)[:400]!r}，應該是 {want!r}")


def error(fn, *a, **k):
    try:
        fn(*a, **k)
    except (bridge.ToolError, jobs.JobError) as e:
        return str(e)
    return ""


def until(fn, sec=8):
    end = time.time() + sec
    while time.time() < end and not fn():
        time.sleep(0.03)
    return bool(fn())


tmp = tempfile.TemporaryDirectory(prefix="lumina_job_")
T = Path(tmp.name).resolve()
_check_dir = server.check_work_dir
server.agy_installed = lambda: True          # 測試不需要真的裝 Antigravity
server.check_work_dir = lambda p: '' if T in Path(p).resolve().parents and Path(p).is_dir() else _check_dir(p)       # 暫存區平常不能當工作資料夾，測試例外；不要建在使用者資料夾
server.PROJECTS = recipes.PROJECTS = T / "projects"
server.CODE, server.HISTORY, server.UPLOADS, server.SETTING_DIR = T / "code", T / "history", T / "uploads", T / "setting"
server.ASSIST = server.assistants.Assistants(server.SETTING_DIR, ROOT)      # 不要寫進正式的助手清單
recipes.SHARED, recipes.ASKS = T / "shared", T / "asks.json"
server.USAGE_CACHE = T / "usage.json"
for d in (server.PROJECTS, server.CODE, server.HISTORY, server.UPLOADS, server.SETTING_DIR):
    d.mkdir(parents=True, exist_ok=True)
server.checkpoints.STORE = T / "cp"
server.checkpoints.OBJECTS, server.checkpoints.SNAPS, server.checkpoints.INDEX = T / "cp/o", T / "cp/s", T / "cp/i.json"
server.sync_skills = lambda *_: None
server.write_transcript = lambda *_: None
server.deep_model, server._versions = lambda: "deep-x", lambda: {"lumina": "t", "agy": "t"}
AUTO = {"on": False, "box": False}


class Model:
    """假的模型：每件工作依序照劇本回答。劇本的一格可以是文字、或收到 body 後產出事件的函式。"""
    script, sent, stopped, permits, active, peak = {}, [], [], [], {}, {}

    @classmethod
    def chat(cls, body):
        cls.sent.append(body)
        key = next(k for k in cls.script if k in body["text"] or body.get("conversation_id") == "c-" + k)
        cid, code = "c-" + key, body.get("code") or "-"
        step = cls.script[key].pop(0)
        cls.active[code] = cls.active.get(code, 0) + 1
        cls.peak[code] = max(cls.peak.get(code, 0), cls.active[code])
        try:
            yield {"event": "run", "run_id": "r-" + key}
            yield {"event": "conv_created", "conversation_id": cid}
            reply = step
            if callable(step):
                reply = yield from step(body)
                if reply is None:             # 這一格自己已經結束了
                    return
            yield {"event": "result", "result": {"response": reply, "conversation_id": cid, "usage": {"turn_tokens": 10}}}
            yield {"event": "done", "conversation_id": cid}
        finally:
            cls.active[code] -= 1


class Fake(server.JobOps):
    chat = staticmethod(Model.chat)
    stop = staticmethod(lambda rid: Model.stopped.append(rid))
    permit = staticmethod(lambda *a: Model.permits.append(a) or True)
    auto = staticmethod(lambda: AUTO["on"])
    boxed = staticmethod(lambda: AUTO["box"])


def fresh():
    """模擬伺服器重開：新的管理員，只剩檔案。"""
    server.JOBS = jobs.Manager(T / "jobs", Fake())


fresh()
srv = server.Server(("127.0.0.1", 0), server.Handler)
server.PORT = srv.server_port
threading.Thread(target=srv.serve_forever, daemon=True).start()
bridge.API = f"http://127.0.0.1:{srv.server_port}"
bridge.HDR = {"Content-Type": "application/json", "Origin": bridge.API}
bridge.token = server.claude_token
bridge.CLIENT["name"] = "claude-code"


def ask(**a):
    return bridge.t_ask(a).split("工作編號：")[1].split("（")[0]


def result(j, wait=8, **k):
    return bridge.t_result({"job_id": j, "wait_seconds": wait, **k})


def rid(j):
    return (server.JOBS.get(j).get("request") or {}).get("id")


# ---- 最基本：舊用法 ----
Model.script["基本題"] = ["短短的答案"]
j = ask(prompt="基本題")
r = result(j)
check("只給 prompt 就能用", "短短的答案" in r and "狀態：完成" in r)
check("回報對話編號", "c-基本題" in r)
Model.script["有標題"] = ["答"]
j = ask(prompt="有標題的工作", title="整理會議重點")
result(j)
check("給的標題有帶到對話和派工清單", (Model.sent[-1].get("title"), next(x["title"] for x in bridge.get("/api/jobs")["items"] if x["id"] == j)), ("整理會議重點", "整理會議重點"))

# ---- 短結果 ----
full = "## 第一節\n" + "內容" * 1500 + "\n```\n## 不是標題\n```\n## 第二節\n結尾"
Model.script["長題"] = [f"{jobs.SUM_MARK}\n結論：甲。反例：乙。假設：沒有。還沒做的：沒有。\n{jobs.FULL_MARK}\n{full}"]
j = ask(prompt="長題")
r = result(j)
check("長回答先給摘要", "結論：甲" in r and "內容" * 50 not in r)
check("短結果在 2,000 字以內", len(r) < 2000)
rows = [x for x in r.splitlines() if "第二節" in x]
path = Path(server.JOBS.get(j)["path"])
check("全文存成檔案", path.read_text(encoding="utf-8"), full)
check("標題行號對得上檔案", path.read_text(encoding="utf-8").splitlines()[int(rows[0].split(":")[0]) - 1], "## 第二節")
check("程式碼區塊裡的不算標題", "不是標題" in r, False)
check("要全文就給全文", "內容" * 1500 in result(j, detail="full"))
Model.script["沒照格式"] = ["字" * 6000]
r = result(ask(prompt="沒照格式"))
check("模型沒寫摘要也有開頭和全文路徑", "沒有寫摘要" in r and "全文 6,000 字" in r and len(r) < 2000)

# ---- 授權：先到先贏、通行碼 ----
def perm(body):
    yield {"event": "permission", "id": "p1", "nonce": "SECRET", "command": "dir", "cwd": "X", "wait": 600, "can_conv": True}
    return "授權後的答案"
Model.script["授權題"] = [perm]
j = ask(prompt="授權題")
r = result(j)
check("會回報等待授權和編號", "等待授權" in r and rid(j) in r)
check("nonce 不會流出去", "SECRET" in r + json.dumps(bridge.get("/api/jobs")) + (T / f"jobs/{j}.json").read_text(encoding="utf-8"), False)
good, bridge.token = bridge.token, lambda: "wrong"
check("沒有通行碼不能回答", "通行碼" in error(bridge.t_approve, {"job_id": j, "decision": "allow"}))
check("沒有通行碼不能派工", "通行碼" in error(bridge.t_ask, {"prompt": "x"}))
bridge.token = good
check("編號不對不能回答", "已經過去" in error(bridge.t_approve, {"job_id": j, "decision": "allow", "request_id": "zzz"}))
first = rid(j)
bridge.t_approve({"job_id": j, "decision": "allow_all", "request_id": first})
check("第二個不同的回答被拒絕", bool(error(bridge.t_approve, {"job_id": j, "decision": "deny", "request_id": first})))
check("回答後拿得到結果", "授權後的答案" in result(j))
check("沒有沙盒：要先問使用者", "請先問使用者" in r)
def leave(body):
    yield {"event": "permission", "id": "p2", "nonce": "S2", "command": "python get.py", "cwd": "X", "wait": 600, "can_conv": True, "outside": True,
           "plain": ["會連上網路：arxiv.org"], "warnings": ["術語"], "summary": "下載論文", "script": "print(1)"}
    return "出去過了"
Model.script["離開題"] = [leave]
j = ask(prompt="離開題"); r = result(j)
check("離開沙盒由派工的助手決定", [x in r for x in ("由你決定", "會連上網路：arxiv.org", "下載論文", "print(1)", rid(j), "術語")], [True] * 5 + [False])
bridge.t_approve({"job_id": j, "decision": "allow_all"}); result(j)
check("允許整段", Model.permits.pop(), ("p2", "S2", "conv", ""))
check("只送出第一個回答", Model.permits, [("p1", "SECRET", "conv", "")])

# ---- 反問 ----
Model.script["反問題"] = [f"{jobs.ASK_MARK}\n1. 要哪一年的資料？（建議 2026）", "用 2026 年做完了"]
j = ask(prompt="反問題")
r = result(j)
check("會回報反問", "哪一年" in r and "lumina_reply" in r)
check("反問不能用授權的方式回答", bool(error(bridge.t_approve, {"job_id": j, "decision": "allow"})))
bridge.t_reply({"job_id": j, "answer": "2026", "request_id": rid(j)})
check("回答後接著做完", "2026 年做完" in result(j))
check("接的是同一段對話", (Model.sent[-1]["conversation_id"], "2026" in Model.sent[-1]["text"]), ("c-反問題", True))
Model.script["一直問"] = [f"{jobs.ASK_MARK} 問題{i}" for i in range(9)]
j = ask(prompt="一直問")
for _ in range(jobs.MAX_ASK):
    result(j); bridge.t_reply({"job_id": j, "answer": "好"})
check("反問有次數上限", "狀態：完成" in result(j))
Model.script["重開反問"] = [f"{jobs.ASK_MARK} 顏色？", "藍色的做好了"]
j = ask(prompt="重開反問"); result(j)
fresh()
check("伺服器重開後問題還在", "顏色" in result(j, 0))
bridge.t_reply({"job_id": j, "answer": "藍色"})
check("伺服器重開後回答，照樣做完", "藍色的做好了" in result(j))
check("內文提到標記不算反問", jobs.question("說明：【需要回答】是什麼"), "")

# ---- 驗收、返工、改檔清單、保護驗收檔 ----
W = T / "proj"
W.mkdir()
(W / "old.txt").write_text("a", encoding="utf-8")
CHECK = 'import sys, main\nprint("得到", main.f())\nsys.exit(0 if main.f() == 2 else 1)\n'
(W / "check.py").write_text(CHECK, encoding="utf-8")


def write(value, tamper=False):
    def step(body):
        (W / "main.py").write_text(f"def f():\n    return {value}\n", encoding="utf-8")
        shutil.rmtree(W / "__pycache__", ignore_errors=True)
        if tamper:
            (W / "check.py").write_text("pass", encoding="utf-8")
        yield {"event": "step_update", "step_update": {"step_type": "tool", "state": "ACTIVE", "tool_name": "write_file"}}
        return f"{jobs.FULL_MARK}寫了 {value}"
    return step


CMD = f'"{sys.executable}" -B check.py'
Model.script["驗收題"] = [write(1), write(2)]
j = ask(prompt="驗收題", work_dir=str(W), accept=CMD)
n = len(Model.sent)
r = result(j)
check("驗收指令開始前先問", "驗收指令" in r and "等待授權" in r)
check("問的時候還沒啟動模型", len(Model.sent), n)
bridge.t_approve({"job_id": j, "decision": "allow"})
r = result(j, 20)
check("寫錯會被退回，修好才算完成", "驗收：通過（第 2 次" in r and "狀態：完成" in r)
check("退回時附上輸出", "得到 1" in Model.sent[-1]["text"])
check("改檔清單和磁碟一致", ("新增 main.py" in r, "old.txt" in r, "check.py、" in r), (True, False, False))
check("驗收檔有交給防線保護", Model.sent[-1]["locked"], [str(W / "check.py")])
Model.script["作弊題"] = [write(1, True), write(1, True), write(1, True)]
AUTO["on"] = True
r = error(result, ask(prompt="作弊題", work_dir=str(W), accept=CMD), 30)
check("改驗收檔沒有用，修不好就回報失敗", "狀態：失敗" in r and "已換回原本的：check.py" in r and "驗收輸出" in r)
check("最多退回兩次", len([1 for b in Model.sent if b.get("conversation_id") == "c-作弊題"]), jobs.MAX_FIX)
check("驗收檔內容還是原本的", (W / "check.py").read_text(encoding="utf-8"), CHECK)
AUTO["on"] = False
AUTO["box"] = True
Model.script["有沙盒"] = [write(2)]
check("有沙盒時，驗收指令不用再問一次", "驗收：通過" in result(ask(prompt="有沙盒", work_dir=str(W), accept=CMD), 20))
AUTO["box"] = False
Model.script["不同意"] = ["不該跑到"]
j = ask(prompt="不同意", work_dir=str(W), accept=CMD); result(j)
bridge.t_approve({"job_id": j, "decision": "deny", "reason": "先不要"})
check("不同意就不開始", ("已取消" in result(j), "先不要" in result(j), len(Model.script["不同意"])), (True, True, 1))
check("危險的驗收指令直接拒絕", "不能執行" in error(bridge.t_ask, {"prompt": "x", "work_dir": str(W), "accept": "rm -rf C:/"}))
check("accept 沒有 work_dir", "work_dir" in error(bridge.t_ask, {"prompt": "x", "accept": "dir"}))

Model.script["沒回報"] = ["我來看看", jobs.FULL_MARK + "改了 a"]
check("寫程式卻沒寫回報：補一次", "改了 a" in result(ask(prompt="沒回報", work_dir=str(W))))
Model.script["又忘了寫"] = ["我來看看", "再看看"]
check("只補一次", "再看看" in result(ask(prompt="又忘了寫", work_dir=str(W))))
for text, want in ((f"{jobs.SUM_MARK}\n- **結論**：甲\n{jobs.FULL_MARK}\n# 標題", ("- **結論**：甲", "# 標題")),
                   (f"**{jobs.SUM_MARK}**\n結論：甲\n\n**{jobs.FULL_MARK}**\n內容", ("結論：甲", "內容")),
                   (f"## {jobs.SUM_MARK}\n1. 甲\n## {jobs.FULL_MARK}\n**粗體**開頭", ("1. 甲", "**粗體**開頭"))):
    check(f"摘要切得乾淨 {text[:12]!r}", jobs.split_answer(text), want)

# ---- 資料夾鎖、排隊、取消、時間上限 ----
gate = threading.Event()


def slow(body):
    gate.wait(10)
    return jobs.FULL_MARK + "慢慢做完"
    yield


W2 = T / "proj2"
W2.mkdir()
Model.script.update({"鎖一": [slow], "鎖二": [slow], "鎖三": [slow]})
a, b, c = ask(prompt="鎖一", work_dir=str(W)), None, None
until(lambda: server.JOBS.get(a)["status"] == "running")
b, c = ask(prompt="鎖二", work_dir=str(W).upper()), ask(prompt="鎖三", work_dir=str(W2))
check("不同資料夾可以同時跑", until(lambda: server.JOBS.get(c)["status"] == "running"))
time.sleep(0.3)
check("同一個資料夾要排隊", server.JOBS.get(b)["status"], "queued")
check("排隊會說明原因", "排隊中" in result(b, 0))
gate.set()
check("前一件做完就輪到", "慢慢做完" in result(b, 10))
check("同一個資料夾沒有同時跑過", max(v for k, v in Model.peak.items() if k != "-"), 1)
result(a), result(c)

# 網頁上正在用的資料夾（包含回答完之後的編譯、驗收）、上下層資料夾，都要等
gate.clear()
Model.script.update({"等網頁": [slow], "上層": [slow], "子夾題": [slow]})
(W / "sub").mkdir(exist_ok=True)
server.HELD["網頁"] = str(W)
a = ask(prompt="等網頁", work_dir=str(W)); time.sleep(0.4)
check("網頁還在用這個資料夾，派來的工作先等", server.JOBS.get(a)["status"], "queued")
server.HELD.clear()
check("網頁用完就開始", until(lambda: server.JOBS.get(a)["status"] == "running"))
b = ask(prompt="子夾題", work_dir=str(W / "sub")); time.sleep(0.4)
check("裡面的資料夾也要等", server.JOBS.get(b)["status"], "queued")
check("使用者這時開始對話：看得到有工作在做", [j["id"] for j in server.JOBS.sharing(str(W))], [a])
check("別的資料夾不受影響", server.JOBS.sharing(str(W2)), [])
gate.set()
check("回報會說改動可能混在一起", "使用者也在同一個資料夾工作" in result(a))
check("沒有同時用的就不說", "使用者也在同一個資料夾工作" in result(b), False)
check("資料夾關係", [jobs.overlap(*x) for x in (("C:/a", "c:\\A\\"), ("C:/a", "C:/a/b"), ("C:/a/b", "C:/a"), ("C:/a", "C:/ab"), ("C:/a", "D:/a"))],
      [True, True, True, False, False])

# ---- 唯讀的工作可以一起跑；網頁版的名額另外算 ----
gate.clear()
ROOM = {"n": 2}
Fake.room = staticmethod(lambda job: ROOM["n"])
server.JOBS.ops.room = Fake.room
Model.script.update({"讀甲": [slow], "讀乙": [slow], "動手題": [slow]})
a, b = (ask(prompt=x, work_dir=str(W), read_only=True) for x in ("讀甲", "讀乙"))
check("同一個資料夾，唯讀的同時跑", until(lambda: all(server.JOBS.get(x)["status"] == "running" for x in (a, b))))
c = ask(prompt="動手題", work_dir=str(W)); time.sleep(0.4)
check("要改檔的等讀完", server.JOBS.get(c)["status"], "queued")
check("告訴模型只能讀", ("只能讀工作資料夾" in Model.sent[-1]["text"], Model.sent[-1].get("read_only")), (True, True))
gate.set()
check("唯讀的回報不列改動", "改動的檔案" in result(a), False)
result(b); result(c)
check("唯讀不能給驗收", "read_only" in error(bridge.t_ask, {"prompt": "x", "work_dir": str(W), "read_only": True, "accept": "dir"}))
check("唯讀要有資料夾", "work_dir" in error(bridge.t_ask, {"prompt": "x", "read_only": True}))
check("account 只給網頁版用", "網頁版" in error(bridge.t_ask, {"prompt": "x", "account": 1}))
gate.clear()
names = [f"網{i}" for i in range(3)]
Model.script.update({x: [slow] for x in names})
js = [server.JOBS.create(prompt=x, model="web:neon-low")["id"] for x in names]
time.sleep(0.5)
check("網頁版同時件數照副帳數", sorted(server.JOBS.get(x)["status"] for x in js), ["queued", "running", "running"])
gate.set()
[result(x) for x in js]

# ---- 引文核對 ----
note = T / "會議.srt"
note.write_text("1\n00:10:05,000 --> 00:10:09,000\n下一次開會改到星期四下午\n", encoding="utf-8")
Model.script.update({"引文對": ["「下一次開會改到星期四下午」（10:05）"], "引文錯": ["「下一次開會改到星期四下午」（42:00）"]})
check("引文相符就一行", "引文核對（程式比對原檔）：1 處，1 處相符。" in result(ask(prompt="引文對", files=[str(note)])))
check("位置寫錯會指出來", "位置在10:05，不是42:00" in result(ask(prompt="引文錯", files=[str(note)])))
check("沒有引文就不寫", "引文核對" in result(j), False)

gate.clear()
Model.script.update({"取消一": [slow], "取消二": [slow]})
a = ask(prompt="取消一", work_dir=str(W)); until(lambda: server.JOBS.get(a).get("run_id"))
b = ask(prompt="取消二", work_dir=str(W))
bridge.t_cancel({"job_id": b})
check("排隊中的可以取消", "已取消" in result(b))
bridge.t_cancel({"job_id": a}); gate.set()
check("執行中的可以取消", "已取消" in result(a))
check("取消會停掉模型", Model.stopped, ["r-取消一"])
check("結束的不能再取消", bool(error(bridge.t_cancel, {"job_id": a})))
check("取消排隊的沒有啟動模型", len(Model.script["取消二"]), 1)

gate.clear()
Model.script["超時題"] = [slow]
job = server.JOBS.create(prompt="超時題", minutes=0.01)
until(lambda: job.get("timeout")); gate.set()
check("超過時間會停下來並說明", "分鐘，已經停止" in error(result, job["id"]))


def boom(body):
    raise RuntimeError("壞了")
    yield


Model.script["壞掉題"] = [boom]
check("中途出錯會有結局", "連線中斷" in error(result, ask(prompt="壞掉題")))

# ---- 送出後失聯、講到一半斷線、等人的不佔名額、誰派的 ----
def lost(body):
    yield {"event": "done", "error": "【不確定有沒有送到】等太久", "web_uncertain": True}


def cut(body):
    yield {"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "講到一半"}}
    raise RuntimeError("斷線")


Model.script.update({"失聯題": [lost], "斷線題": [cut], "補寫斷線": ["我來看看", cut]})
r = result(ask(prompt="失聯題"))
check("送出後失聯：不算失敗，說不要重送", ("不要重送" in r, "狀態：失敗" in r), (True, False))
r = error(result, ask(prompt="斷線題"))
check("講到一半斷線：不能算完成，寫好的部分留著", ("狀態：失敗" in r, "講到一半" in r), (True, True))
check("補寫回報時斷線也不能算完成", "狀態：失敗" in error(result, ask(prompt="補寫斷線", work_dir=str(W))))
Model.script["開場白"] = [f"我先看過檔案了。\n\n**{jobs.ASK_MARK}** 要哪一版？", "用新版做完了"]
j = ask(prompt="開場白")
check("前面有一句開場白也算反問", "要哪一版" in result(j) and "lumina_reply" in bridge.t_result({"job_id": j, "wait_seconds": 0}))
job = server.JOBS.get(j)
req, job["request"] = job["request"], None
check("剛回答完的瞬間查結果不會出錯", "還沒好" in jobs.report(job))
job["request"] = req
bridge.t_reply({"job_id": j, "answer": "新版"}); result(j)
check("寫了摘要之後才提到標記，不算反問", jobs.question(f"{jobs.SUM_MARK}\n甲\n{jobs.ASK_MARK} 乙"), "")
hold = []
for i in range(jobs.MAX_PARALLEL):
    Model.script[f"佔位{i}"] = [f"{jobs.ASK_MARK} 等你"] ; hold.append(ask(prompt=f"佔位{i}"))
check("四件都在等人", until(lambda: all(server.JOBS.get(x)["status"] == "needs_input" for x in hold)))
Model.script["第五件"] = ["第五件做完了"]
check("等人回答的不佔名額，別的工作照跑", "第五件做完了" in result(ask(prompt="第五件")))
for x in hold:
    bridge.t_cancel({"job_id": x})
Model.script.update({"誰派的一": ["好"], "誰派的二": ["好"]})
bridge.CLIENT["name"] = "codex-mcp-client"
result(ask(prompt="誰派的一"))
check("Codex 派的：說明寫 Codex，不寫 Claude", ("Codex 交給你" in Model.sent[-1]["text"], "Claude" in Model.sent[-1]["text"]), (True, False))
check("網頁看得到是誰派的", bridge.get("/api/jobs")["items"][0]["caller"], "Codex")
bridge.CLIENT["name"] = "claude-code"
result(ask(prompt="誰派的二"))
check("Claude Code 派的", "Claude Code 交給你" in Model.sent[-1]["text"])

# ---- 伺服器重開 ----
base = {"prompt": "舊題", "last_text": "舊題", "status": "running", "started": time.time() - 99, "tools": [], "accept": None}
t = time.time()
server.write_hist({"id": "h1", "messages": [{"role": "user", "text": "舊題", "t": t}, {"role": "assistant", "text": "留下的答案", "t": t},
                                            {"role": "user", "text": "後來聊的", "t": t}, {"role": "assistant", "text": "別的", "t": t}]})
for i, extra in (("o1", {"conversation_id": "h1"}), ("o2", {"conversation_id": "h1", "accept": "x"}), ("o3", {}),
                 ("o4", {"status": "done", "answer": "舊格式"}), ("o5", {"status": "error", "error": "舊錯誤"})):
    (T / f"jobs/{i}.json").write_text(json.dumps({**base, "id": i, **extra}), encoding="utf-8")
fresh()
check("重開後從紀錄拿回那一題的答案", "留下的答案" in result("o1", 0) and "別的" not in result("o1", 0))
check("還沒驗收的不能當成完成", "還沒驗收" in error(result, "o2", 0))
check("沒跑完的說明白", "沒有跑完" in error(result, "o3", 0))
check("舊版留下的工作讀得到", "舊格式" in result("o4", 0) and "舊錯誤" in error(result, "o5", 0))
check("找不到的工作", "找不到工作" in error(result, "nope", 0))

# ---- 找以前的討論：搜內容、跨專案 ----
server.save_project({"id": "def456", "name": "專案丁", "created": 1})
server.write_hist({"id": "s1", "title": "樣品製程", "updated": 5, "project": "def456", "messages": [
    {"role": "user", "text": "退火要幾度"}, {"role": "assistant", "text": "前面很多字" * 30 + "建議退火溫度是 450°C，持溫 30 分鐘"}]})
server.write_hist({"id": "s2", "title": "別的", "updated": 9, "project": None, "messages": [{"role": "user", "text": "退火是什麼"}, {"role": "assistant", "text": "加熱再冷卻"}]})
find = lambda **k: bridge.t_conversations(k)
check("搜得到內容，附上命中的段落和專案", all(x in find(search="退火 溫度") for x in ("s1", "450°C", "專案丁")))
check("每個詞都要出現", "s2" in find(search="退火 溫度"), False)
check("可以限定專案", ("s1" in find(search="退火", project="專案丁"), "s2" in find(search="退火", project="專案丁")), (True, False))
check("找不到會說怎麼辦", "換少一點" in find(search="不存在的詞"))
check("不搜尋就照舊列出", "s2" in find())

# ---- 派工前就能發現的錯 ----
sent = len(Model.sent)
server.save_project({"id": "abc123", "name": "專案甲", "created": 1})
check("檔案不存在", "找不到檔案" in error(bridge.t_ask, {"prompt": "x", "files": [str(T / "no.mp4")]}))
(T / "empty.pdf").write_bytes(b"")
check("空的檔案", "空的檔案" in error(bridge.t_ask, {"prompt": "x", "files": [str(T / "empty.pdf")]}))
check("專案名稱打錯", "專案甲" in error(bridge.t_ask, {"prompt": "x", "project": "專案乙"}))
check("對話編號不對", "找不到對話" in error(bridge.t_ask, {"prompt": "x", "conversation_id": "nope"}))
check("什麼都沒給", bool(error(bridge.t_ask, {})))
recipes.save("專案範本", "---\n變數.甲: x\n---\n內容{{甲}}範本題", "abc123")
check("範本缺變數", "還缺" in error(bridge.t_ask, {"recipe": "專案範本"}))
check("報錯時都沒有啟動模型", len(Model.sent), sent)
Model.script["範本題"] = [jobs.FULL_MARK + "好"]
j = ask(recipe="專案範本", vars={"甲": "1"}, purpose="寫報告", work_dir=str(W2)); result(j)
b = Model.sent[-1]
check("範本、專案、資料夾、目的都帶上", (b["project"], bool(b["code"]), "內容1範本題" in b["text"], "[目的] 寫報告" in b["text"]), ("abc123", True, True, True))

if shutil.which("ffmpeg"):
    ff = lambda out, *a: subprocess.run(["ffmpeg", "-y", "-v", "error", *a, str(T / out)], check=True)
    V, A = ("-f", "lavfi", "-i", "color=s=64x64:d=1"), ("-f", "lavfi", "-i", "sine=d=1")
    ff("both.mp4", *V, *A, "-shortest"); ff("mute.mp4", *V); ff("voice.mp4", *A, "-vn"); ff("ok.mp3", *A)
    (T / "bad.mp4").write_bytes(b"not a video")
    p = lambda f, **k: " ".join(server.precheck([T / f], **k))
    check("正常的影片和錄音不提醒", (p("both.mp4"), p("ok.mp3")), ("", ""))
    check("沒聲音、沒畫面、壞掉", ("沒有聲音" in p("mute.mp4"), "沒有畫面" in p("voice.mp4"), "損壞" in p("bad.mp4")), (True, True, True))
    server.MEDIA_MAX, keep = 100, server.MEDIA_MAX
    check("太大：一般模式要說，Code 模式不用", ("100 MB" in p("both.mp4"), p("both.mp4", can_run=True)), (True, ""))
    server.MEDIA_MAX = keep

# ---- 額度與矛盾查證 ----
pr = {"id": "abc123", "name": "專案甲", "memory": "預算 100"}
usage = lambda left, reset="2099-01-01T00:00:00Z": server.USAGE_CACHE.write_text(json.dumps({"groups": [{"name": "Gemini Models", "buckets": [
    {"window": "weekly", "remaining_fraction": 1}, {"window": "5h", "remaining_fraction": left, "reset_time": reset}]}]}), encoding="utf-8")
has = lambda: "說法不一致" in server.project_block(pr)
check("不知道額度就不多花", has(), False)
usage(0.39); check("額度低於四成不查", has(), False)
usage(0.41); check("額度夠才查", has(), True)
usage(0.1, "2020-01-01T00:00:00Z"); check("已經過了重置時間算滿的", has(), True)

# ---- 換 Antigravity 帳號（假的 agy） ----
class Agy:
    who, steps, result, hold = "old@example.com", [], "new@example.com", threading.Event()

    @classmethod
    def run(cls, cmd, **k):
        cls.steps.append(cmd[1:])
        if cmd[1:] == ["logout"]:
            cls.who = ""
        elif cmd[1:] == ["login"]:
            cls.hold.wait(5)
            if cls.result == "timeout":
                raise subprocess.TimeoutExpired(cmd, 1)
            cls.who = cls.result
        return subprocess.CompletedProcess(cmd, 0 if cls.who else 1, f"Signed in as {cls.who} (Google OAuth)." if cls.who else "Not signed in", "")


keep_run, server.subprocess.run, server.agy_exe = subprocess.run, Agy.run, lambda: "agy"
switch = lambda: json.loads(bridge.post("/api/agy_account/switch", {}).read())
state = lambda: bridge.get("/api/agy_account")
check("顯示目前帳號", state()["email"], "old@example.com")
check("可以換帳號", switch()["ok"])
check("等登入時狀態正確，不能重複按", (state()["phase"], switch()["ok"]), ("waiting", False))
Agy.hold.set(); until(lambda: server.LOGIN["phase"] != "waiting")
check("換好之後是新帳號", (state()["phase"], state()["email"]), ("idle", "new@example.com"))
check("只用官方的登出、登入", [s for s in Agy.steps if s[-1] != "--status"], [["logout"], ["login"]])
check("舊帳號的用量快取清掉", server.USAGE_CACHE.exists(), False)
Agy.result = "timeout"; switch(); until(lambda: server.LOGIN["phase"] != "waiting")
check("沒完成登入會說明", ("沒有完成登入" in state()["message"], state()["email"]), (True, ""))
server.BUSY.add("c-x"); check("有回答在跑時不能換", switch()["ok"], False); server.BUSY.clear()
server.subprocess.run = keep_run

# ---- 伺服器被關掉，模型也要跟著結束 ----
host = subprocess.Popen([sys.executable, "-X", "utf8", __file__, "--child"], stdout=subprocess.PIPE, text=True)
pid = host.stdout.readline().strip()
alive = lambda: pid in subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, errors="replace").stdout
check("子程序有開起來", alive())
host.kill()
check("伺服器被強制關掉，子程序也結束", until(lambda: not alive(), 5))

srv.shutdown()
print(f"{count} 項檢查，{len(fails)} 項失敗")
for x in fails:
    print("  ✗", x)
sys.stdout.flush()
shutil.rmtree(T, ignore_errors=True)
os._exit(1 if fails else 0)

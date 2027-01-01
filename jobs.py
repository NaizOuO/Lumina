# -*- coding: utf-8 -*-
"""工作：別的程式（目前是 Claude）派給 Lumina 的一件事，由伺服器負責到底。

狀態：queued → running → needs_input／needs_approval → verifying → done／failed／cancelled／uncertain
- 伺服器是唯一的事實來源。派工的程式關掉、重開都不影響，拿編號回來問就好。
- 每次需要回答（授權、反問）都有一個編號，先到先贏；同一題不能回答兩次。
- 同一個工作資料夾，同時只有一件工作在改檔，不然「改了哪些檔案」會算到別人的。只讀不改的（read_only）可以一起跑。
- 驗收由程式重跑，不採信模型自己說的；沒過就交回去修，最多 MAX_FIX 次。驗收用的檔案，做的人不能改。
- uncertain：已經送出、但不知道結果。給人看，絕不自動重送。

這個模組不直接碰 agy：要用到的動作由 server.py 傳進來（Ops），測試時換成假的。
"""
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

import cites

WAITING = ("needs_input", "needs_approval")
WORKING = ("queued", "running", "verifying")
FINAL = ("done", "failed", "cancelled", "uncertain")
MAX_FIX = 2                 # 驗收沒過，最多交回去修幾次
MAX_ASK = 3                 # 一件工作最多反問幾次
MAX_PARALLEL = 4
LIMIT_MIN = 120             # 一件工作最多跑幾分鐘（等人回答的時間不算）
ANSWER_WAIT = 2 * 3600      # 反問、驗收授權最多等人多久
BRIEF_MAX = 1500            # 摘要最多幾個字
SHORT = 2500                # 回答本來就這麼短：直接給全文，不用摘要

ASK_MARK, SUM_MARK, FULL_MARK = "【需要回答】", "【摘要】", "【完整內容】"

GUIDE = (
    "\n\n---\n[交辦說明] 這件工作是 {who} 交給你的，結果會交回給 {who} 整理後給使用者。"
    "影片、音訊、圖片可以直接讀檔來看；PDF 和 Office 檔用內建的 lumina 工具讀需要的頁。"
    "回答要具體、有根據：影片內容寫時間點（mm:ss），引用說話內容盡量用原話；看不清楚或不確定的直接說，不要猜。不需要客套話。\n"
    f"缺少關鍵資料、不問就一定會做錯時：先不要動手，整則回答只寫「{ASK_MARK}」加上你的問題（最多 3 題，附上你的建議）。"
    "能合理判斷的就自己決定，寫進假設，不要問。\n"
    f"回答的格式：先寫一行「{SUM_MARK}」，下面 700 字以內寫四項：逐題直接回答上面問的每一題，要的數字、名稱、頁碼或時間點都寫進來，讓人只看摘要就夠用；反例與看不清楚的地方；自己做的假設；還沒做的（沒有就寫「沒有」）。"
    f"再寫一行「{FULL_MARK}」，下面是完整內容，用 ## 標題分段。內容本來就很短時，只寫完整內容就好。")
CODE_GUIDE = (
    "\n只改完成任務需要的檔案，不要重構或改動無關的部分；範圍外的想法寫成建議，不要直接做。"
    "完整內容要分清楚【已驗證】（實際執行過）、【推論】、【未測】。")
READ_GUIDE = ("\n這件工作只能讀工作資料夾，不能改裡面的任何檔案：可能有別的工作同時在讀。要改的地方寫出檔名、行號和改法。")
TEST_GUIDE = ("\n做完後會由程式執行驗收指令：{cmd}。全部通過才算完成；驗收用的檔案不能修改。"
              "驗收已經有了：不用再呼叫找碴子代理、不用另外寫一套驗收測試，除非上面有要求。")
FIX_TEXT = ("程式重跑驗收，沒有通過。以下是輸出的最後一段。請找出原因修好，自己再跑一次確認。"
            "不要改驗收用的檔案，也不要為了通過而繞過檢查。\n```\n{out}\n```")


REPORT_TEXT = (f"你停下來時還沒有寫回報。不要再執行或修改任何東西，照交辦說明的格式（{SUM_MARK}、{FULL_MARK}）"
               "把這次做了什麼、怎麼驗證的、還有什麼問題寫出來。")


def overlap(a, b):
    """兩個資料夾是同一個，或一個包著另一個。"""
    try:
        a, b = (os.path.normcase(os.path.realpath(str(x))) for x in (a, b))
        return os.path.commonpath([a, b]) in (a, b)
    except ValueError:                                # 不同磁碟
        return False


class JobError(ValueError):
    """訊息會直接給派工的人看。"""


class Ops:
    """要向 server.py 借用的動作。"""
    chat = None          # chat(body) → 一個一個產出 agy 事件（dict）
    stop = None          # stop(run_id)
    permit = None        # permit(id, nonce, choice, reason) → 有沒有成功送出
    assess = None        # assess(command, work_dir) → {"level", "reasons", "warnings"}
    auto = None          # auto() → 使用者有沒有開自動模式
    boxed = None         # boxed() → 沙盒確認過有作用
    run_check = None     # run_check(command, work_dir) → (過了沒, 輸出)
    snapshot = None      # snapshot(work_dir) → 檢查點編號
    changes = None       # changes(編號) → [{"path", "kind"}]
    dir_busy = None      # dir_busy(work_dir) → 有沒有別的對話正在用這個資料夾
    room = None          # room(job) → 這一類模型最多同時做幾件（網頁版看有幾個副帳能用）；None 用 MAX_PARALLEL
    cites = None         # cites(job, 完整內容) → 引文核對的結果（見 cites.py）或 None
    history = None       # history(cid) → 對話紀錄或 None
    versions = None      # versions() → {"lumina", "agy"}


def _mark(m):
    """標記本身，連同模型常加的 #、** 和冒號；標記後面換行才出現的粗體是內容，不動它。"""
    return r"[#*\s]*" + re.escape(m) + r"\*{0,2}[:：]?\s*"


def split_answer(text):
    """回答 → (摘要, 完整內容)。沒照格式寫時，摘要是空的。"""
    text = (text or "").strip()
    a, b = re.search(_mark(SUM_MARK), text), re.search(_mark(FULL_MARK), text)
    if a and b and a.end() <= b.start():
        return text[a.end():b.start()].strip(), text[b.end():].strip()
    return "", re.sub(_mark(SUM_MARK) + "|" + _mark(FULL_MARK), "\n", text).strip()


def question(text):
    """模型在反問時回傳問題，否則空字串。標記要在一行的開頭；前面最多容許一小段開場白，已經開始寫摘要或正文的不算。"""
    m = re.search(r"^[ \t#*>]*" + re.escape(ASK_MARK), text or "", re.M)
    if not m or len(text[:m.start()].strip()) > 300 or SUM_MARK in text[:m.start()] or FULL_MARK in text[:m.start()]:
        return ""
    return text[m.end():].strip(" \n:：*")


def outline(text):
    """標題和行號，拿來決定要讀全文的哪一段。"""
    rows, code = [], False
    for n, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            code = not code
        m = None if code else re.match(r"#{1,4}\s+(.+)", line)
        if m:
            rows.append(f"{n}: {m.group(1).strip(' *#')[:60]}")
    return rows


def test_files(command, work_dir):
    """驗收指令裡提到、而且真的在工作資料夾裡的檔案：做的人不能改這些。"""
    out, root = [], Path(work_dir).resolve()
    for t in re.findall(r'"([^"]+)"|(\S+)', command):
        p = Path(t[0] or t[1])
        p = (p if p.is_absolute() else root / p)
        try:
            p = p.resolve()
            if p.is_file() and root in p.parents:
                out.append(str(p))
        except OSError:
            continue
    return sorted(set(out))


class Manager:
    def __init__(self, folder, ops):
        self.folder, self.ops = Path(folder), ops
        self.jobs, self.lock = {}, threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.kept = {}              # 工作編號 → {驗收檔: 內容}

    # ---- 存檔 ----
    def _file(self, jid):
        return self.folder / f"{re.sub(r'[^0-9a-zA-Z_-]', '', str(jid))}.json"

    def save(self, job, **new):
        with self.changed:
            job.update(new)
            self.jobs[job["id"]] = job
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self.folder / f"{job['id']}.tmp"
            keep = {k: v for k, v in job.items() if not k.startswith("_")}      # 底線開頭的只在執行中有意義，不存
            tmp.write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding="utf-8")
            for _ in range(40):                   # 有別的程式正在讀這個檔時，Windows 會拒絕換檔：等一下再試
                try:
                    tmp.replace(self._file(job["id"]))
                    break
                except PermissionError:
                    time.sleep(0.05)
            self.changed.notify_all()

    def get(self, jid):
        with self.lock:
            if jid in self.jobs:
                return self.jobs[jid]
        try:
            job = json.loads(self._file(jid).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise JobError(f"找不到工作 {jid}。")
        with self.lock:
            job = self.jobs.setdefault(jid, job)
        self._recover(job)
        return job

    def recent(self, n=20):
        """最近的工作（新的在前），給網頁看。"""
        try:
            files = sorted(self.folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:n]
        except OSError:
            files = []
        out = []
        for f in files:
            try:
                out.append(self.get(f.stem))
            except JobError:
                pass
        return sorted(out, key=lambda j: j.get("started") or 0, reverse=True)

    def _recover(self, job):
        """從檔案讀回來、狀態卻是進行中：伺服器中途重開過（或是舊版橋接程式留下的）。看對話紀錄有沒有留下答案。"""
        if job.get("status") == "error":              # 舊版的名稱
            job["status"] = "failed"
        if job.get("status") in FINAL or job.get("status") == "needs_input":      # 反問可以繼續等：回答時才接著跑
            return
        asked = job.get("last_text") or job.get("sent") or job.get("prompt") or ""
        msgs = ((self.ops.history(job["conversation_id"]) if job.get("conversation_id") else None) or {}).get("messages") or []
        hit = next((b for m, b in reversed(list(zip(msgs, msgs[1:]))) if m.get("role") == "user" and b.get("role") == "assistant"
                    and (m.get("text") or "").startswith(asked) and not b.get("pending") and (b.get("t") or 0) >= job["started"]), None)
        if hit and not job.get("accept"):
            job["tokens"] = (hit.get("meta") or {}).get("tokens")
            self._finish(job, "done", hit.get("text") or "", finished=hit.get("t"))
        else:
            self._finish(job, "failed", (hit or {}).get("text") or "",
                         "Lumina 中途重開過，這件工作沒有跑完" + ("（有回答，但還沒驗收）" if hit else "") + "。可以帶 conversation_id 接著做。")

    # ---- 派工 ----
    def create(self, **job):
        """job：prompt、sent、staged、ws、work_dir、project、conversation_id、model、accept、protect、detail、minutes…"""
        job = {"prompt": "", "staged": [], "files": [], "accept": None, "protect": [], "minutes": LIMIT_MIN, **job}
        if job["accept"] and not job.get("work_dir"):
            raise JobError("accept（驗收指令）要和 work_dir 一起用。")
        if job["accept"] and job.get("read_only"):
            raise JobError("read_only 的工作不能改檔，不用給 accept。")
        if job["accept"]:
            a = self.ops.assess(job["accept"], job["work_dir"])
            if a["level"] == "block":
                raise JobError("驗收指令不能執行：" + "；".join(a["reasons"]))
            job["accept_warn"] = a["warnings"]
        job["sent"] = (job.get("sent") or job["prompt"]) + GUIDE.replace("{who}", job.get("caller") or "另一個 AI 助手") + (READ_GUIDE if job.get("read_only") else CODE_GUIDE if job.get("work_dir") else "") + \
            (TEST_GUIDE.format(cmd=job["accept"]) if job["accept"] else "")
        job.update(id=uuid.uuid4().hex[:10], status="queued", created=time.time(), started=time.time(), finished=None, tools=[],
                   answer="", error=None, tokens=0, rounds=[], asks=0, request=None, changes=[], check=None, busy_secs=0,
                   versions=self.ops.versions() if self.ops.versions else {})
        self.save(job)
        threading.Thread(target=self._guard, args=(job, job["sent"], True), daemon=True).start()
        return job

    def _guard(self, job, text, fresh):
        try:
            self._run(job, text, fresh)
        except Exception as e:                       # 不管出什麼錯，工作都要有結局，不能永遠停在「執行中」
            self._finish(job, "failed", job.get("answer") or "", f"Lumina 處理這件工作時出錯：{type(e).__name__}: {e}")

    # ---- 等人回答 ----
    def _ask(self, job, kind, text, seconds, **extra):
        """提出一個問題並等答案。回傳答案 dict；取消或等太久回傳 None。"""
        rid = uuid.uuid4().hex[:8]
        self.save(job, status="needs_input" if kind == "input" else "needs_approval",
                  request={"id": rid, "kind": kind, "text": text, "t": time.time(), **extra})
        return self._wait_answer(job, rid, seconds)

    def _wait_answer(self, job, rid, seconds):
        end = time.time() + seconds
        with self.changed:
            while not job.get("cancel") and (job.get("request") or {}).get("id") == rid and "answer" not in job["request"]:
                left = end - time.time()
                if left <= 0:
                    break
                self.changed.wait(min(left, 5))
            got = (job.get("request") or {}).get("answer")
            job["request"] = None
            return None if job.get("cancel") else got

    def answer(self, jid, rid, value):
        """回答一個問題。先到先贏：已經回答過、過期、編號不對都會拒絕。"""
        job = self.get(jid)
        with self.changed:
            req = job.get("request")
            if job["status"] not in WAITING or not req or "answer" in req:
                raise JobError("這件工作現在沒有在等回答（可能已經回答過了）。")
            if rid and rid != req["id"]:
                raise JobError("這個問題已經過去了，現在等的是另一題。用 lumina_result 看目前的問題。")
            if req["kind"] == "input":
                if not str(value.get("text") or "").strip():
                    raise JobError("這題要用文字回答。")
            elif value.get("decision") not in ("allow", "allow_all", "deny"):
                raise JobError("授權只能回答 allow、allow_all 或 deny。")
            req["answer"] = value
            alive = job.get("_alive")
            self.changed.notify_all()
        if req["kind"] == "input" and not alive:      # 伺服器重開過，原本等答案的執行緒不在了：從這裡接著跑
            job["request"] = None
            threading.Thread(target=self._guard, args=(job, self._reply_text(value), False), daemon=True).start()
        return job

    @staticmethod
    def _reply_text(value):
        return "[回答你的問題] " + str(value.get("text") or "").strip() + "\n\n請接著完成原本的工作，格式照先前的交辦說明。"

    def cancel(self, jid):
        job = self.get(jid)
        with self.changed:
            if job["status"] in FINAL:
                raise JobError("這件工作已經結束了。")
            job["cancel"] = True
            run_id, alive = job.get("run_id"), job.get("_alive")
            self.changed.notify_all()
        if run_id:
            self.ops.stop(run_id)
        if not alive:
            self._finish(job, "cancelled", job.get("answer") or "")
        return job

    def wait(self, jid, seconds):
        """等到需要人處理或結束，最多 seconds 秒。"""
        job, end = self.get(jid), time.time() + max(0, seconds)
        with self.changed:
            while job["status"] in WORKING and time.time() < end:
                self.changed.wait(min(end - time.time(), 5))
        return job

    # ---- 執行 ----
    def _turn_free(self, job):
        """輪到這件工作了嗎：資料夾沒有別人在用，同時執行的件數也沒滿。"""
        others = [j for j in self.jobs.values() if j is not job and j.get("_alive") and j.get("_go")]
        web = lambda j: str(j.get("model") or "").startswith("web:")       # 網頁版用副帳的額度，名額和 Antigravity 分開算
        limit = max(1, self.ops.room(job)) if web(job) and self.ops.room else MAX_PARALLEL
        if sum(j.get("status") not in WAITING and web(j) == web(job) for j in others) >= limit:      # 在等人回答的不佔名額（資料夾還是它的）
            return False
        wd = job.get("work_dir")
        if not wd:
            return True
        if job.get("read_only"):                      # 只讀：只要沒有派來的工作正在改就好
            return not any(j.get("work_dir") and not j.get("read_only") and overlap(j["work_dir"], wd) for j in others)
        return not (any(j.get("work_dir") and overlap(j["work_dir"], wd) for j in others) or self.ops.dir_busy(wd))

    def sharing(self, work_dir):
        """使用者要在這個資料夾開始對話：不擋使用者，但正在這裡做的工作要記下來，回報時說明改動可能混在一起。回傳那些工作。"""
        out = [j for j in list(self.jobs.values()) if j.get("_go") and j.get("work_dir") and j.get("status") not in FINAL and overlap(j["work_dir"], work_dir)]
        for j in out:
            j["shared"] = True
        return out

    def _run(self, job, text, fresh):
        job["_alive"] = True
        try:
            if job["accept"] and not job.get("accept_ok"):
                # 驗收指令是派工的助手自己寫的，有沙盒時不用再回頭問它；沒有沙盒的電腦照舊要使用者同意
                if not self.ops.auto() and not (self.ops.boxed and self.ops.boxed()):
                    got = self._ask(job, "approval", f"驗收指令：{job['accept']}", ANSWER_WAIT, cwd=job["work_dir"],
                                    warnings=job.get("accept_warn") or [], note="每一輪做完，由程式在工作資料夾執行這個指令")
                    if not got or got["decision"] == "deny":
                        return self._finish(job, "cancelled", "", None if job.get("cancel") else
                                            "驗收指令沒有得到同意，所以沒有開始。" + (f"原因：{got['reason']}" if got and got.get("reason") else ""))
                job["accept_ok"] = True
            self.save(job, status="queued")
            with self.changed:
                while not job.get("cancel") and not self._turn_free(job):
                    self.changed.wait(1)
                job["_go"] = True
            if job.get("cancel"):
                return self._finish(job, "cancelled", "")
            if job.get("work_dir") and not job.get("read_only"):
                if fresh or not job.get("snap"):
                    job["snap"] = self.ops.snapshot(job["work_dir"])
                if job["accept"]:
                    job["protect"] = sorted({*job["protect"], *test_files(job["accept"], job["work_dir"])})
                self.kept[job["id"]] = {p: Path(p).read_bytes() for p in job["protect"] if Path(p).is_file()}
            self._loop(job, text)
        finally:
            for k in ("_alive", "_go", "run_id"):
                job.pop(k, None)
            self.kept.pop(job["id"], None)
            with self.changed:
                self.changed.notify_all()

    def _ended(self, job, reply, err):
        """這一輪是不是到此為止（取消、超時、失聯、出錯）。已經寫出來的部分會留著，但不能當成做完了。"""
        if job.get("cancel"):
            self._finish(job, "cancelled", reply)
        elif job.get("timeout"):
            self._finish(job, "failed", reply, f"超過 {job['minutes']} 分鐘，已經停止。可以帶 conversation_id 接著做。")
        elif job.pop("_uncertain", None):             # 送出後失聯：不當成失敗，免得派工的人重送一次
            self._finish(job, "uncertain", reply, err)
        elif err:
            self._finish(job, "failed", reply, err)
        else:
            return False
        return True

    def _loop(self, job, text):
        fixes = 0
        while True:
            reply, err = self._chat(job, text)
            if self._ended(job, reply, err):
                return
            ask = question(reply)
            if ask and job["asks"] < MAX_ASK:
                job["asks"] += 1
                got = self._ask(job, "input", ask, ANSWER_WAIT)
                if got is None:
                    return self._finish(job, "cancelled" if job.get("cancel") else "failed", reply,
                                        None if job.get("cancel") else "Lumina 問了問題，但沒有人回答。帶 conversation_id 回答就能接著做。")
                text = self._reply_text(got)
                continue
            if job.get("work_dir") and FULL_MARK not in reply and not job.get("nudged"):
                job["nudged"] = True                  # 模型有時講一句「我來看看」就結束了：讓它補一次回報，只補一次
                more, err = self._chat(job, REPORT_TEXT)
                reply = more or reply
                if self._ended(job, reply, err):
                    return
            if not job["accept"]:
                return self._finish(job, "done", reply)
            self.save(job, status="verifying", answer=reply)
            restored = self._restore(job)
            ok, out = self.ops.run_check(job["accept"], job["work_dir"])
            job["check"] = {"ok": ok, "tries": fixes + 1, "output": out[-1500:], "restored": restored}
            job["rounds"].append({"ok": ok, "output": out[-800:]})
            if job.get("cancel"):
                return self._finish(job, "cancelled", reply)
            if ok:
                return self._finish(job, "done", reply)
            if fixes >= MAX_FIX:
                return self._finish(job, "failed", reply, f"驗收沒有通過（已經交回去修 {fixes} 次）。")
            fixes += 1
            text = FIX_TEXT.format(out=out[-2500:])

    def _restore(self, job):
        """驗收前，把被動過的驗收檔換回原本的內容。回傳被換回的檔名。"""
        back = []
        for p, data in (self.kept.get(job["id"]) or {}).items():
            try:
                same = Path(p).is_file() and Path(p).read_bytes() == data
                if not same:
                    Path(p).parent.mkdir(parents=True, exist_ok=True)
                    Path(p).write_bytes(data)
                    back.append(Path(p).name)
            except OSError:
                back.append(Path(p).name + "（換不回來）")
        return back

    def _chat(self, job, text):
        """跑一輪對話。回傳 (回答, 錯誤)。"""
        body = {"text": text, "files": job["staged"] if not job.get("last_text") else [], "model": job.get("model"),
                "locked": job["protect"]}
        body.update({k: v for k, v in (("code", job.get("ws")), ("project", job.get("project")), ("title", job.get("title")), ("read_only", job.get("read_only")), ("account", job.get("account")),
                                       ("conversation_id", job.get("conversation_id"))) if v})
        self.save(job, status="running", last_text=text)
        reply, err, begin = "", None, time.time()
        job["_paused"] = 0                            # 等人授權的時間，不算進時間上限
        spent = job["busy_secs"]
        done = threading.Event()

        def watch():                                  # 總時間上限：另外計時，模型卡住沒有輸出時也停得下來
            while not done.wait(2):
                if job["status"] not in WAITING and spent + time.time() - begin - job.get("_paused", 0) > job["minutes"] * 60:
                    job["timeout"] = True
                    if job.get("run_id"):
                        self.ops.stop(job["run_id"])
                    return
        threading.Thread(target=watch, daemon=True).start()
        try:
            for e in self.ops.chat(body):
                ev, su = e.get("event"), e.get("step_update") or {}
                if ev == "web_status" and e.get("slot") and job.get("slot") != e["slot"]:
                    self.save(job, slot=e["slot"])
                if ev == "run":
                    job["run_id"] = e.get("run_id")
                    if job.get("cancel") or job.get("timeout"):             # 送出的同時按了取消，或還沒開始就超時
                        self.ops.stop(job["run_id"])
                elif su.get("step_type") == "tool" and su.get("state") == "ACTIVE":
                    p = (su.get("tool_info") or {}).get("parameters") or {}
                    name = p.get("ToolName") if su.get("tool_name") == "call_mcp_tool" else su.get("tool_name")
                    self.save(job, tools=(job["tools"] + [name or "?"])[-200:])
                elif su.get("step_type") == "agent_response" and su.get("text_delta"):
                    reply += su["text_delta"]
                elif ev == "permission":
                    self._permission(job, e)
                elif ev in ("pdf", "images") and e.get("reply"):
                    reply = e["reply"]
                elif ev == "result":
                    r = e.get("result") or {}
                    reply = r.get("response") or reply
                    u = r.get("usage") or {}
                    job["tokens"] = (job["tokens"] or 0) + (u.get("turn_tokens") or u.get("total_tokens") or 0)
                    if r.get("conversation_id"):
                        job["conversation_id"] = r["conversation_id"]
                if ev in ("conv_created", "done") and e.get("conversation_id") and job.get("conversation_id") != e["conversation_id"]:
                    self.save(job, conversation_id=e["conversation_id"])
                if ev == "done":
                    err = e.get("error")
                    job["_uncertain"] = bool(e.get("web_uncertain"))
        except Exception as x:
            err = f"和模型的連線中斷：{type(x).__name__}: {x}"
        finally:
            done.set()
            job["run_id"] = None
            job["busy_secs"] = round(spent + time.time() - begin - job.pop("_paused", 0), 1)
        return reply.strip(), err

    def _permission(self, job, e):
        t0 = time.time()
        got = self._ask(job, "approval", str(e.get("command") or ""), max(10, (e.get("wait") or 600) - 20), cwd=e.get("cwd"),
                        warnings=(e.get("plain") if e.get("outside") else e.get("warnings")) or [], can_all=bool(e.get("can_conv")),
                        outside=bool(e.get("outside")), why=e.get("summary") or "", script=e.get("script") or "")
        if got:
            choice = {"allow": "once", "allow_all": "conv" if e.get("can_conv") else "once"}.get(got["decision"], "deny")
            reason = got.get("reason") or ("派工的人或使用者拒絕" if choice == "deny" else "")
        else:
            choice, reason = "deny", "使用者取消了這件工作" if job.get("cancel") else "沒有在時間內得到使用者同意"
        self.ops.permit(e.get("id"), e.get("nonce"), choice, reason)
        job["_paused"] = job.get("_paused", 0) + time.time() - t0
        self.save(job, status="running")

    # ---- 結束 ----
    def _finish(self, job, status, reply, error=None, finished=None):
        if job.get("snap"):
            try:
                root = Path(job["work_dir"])
                job["changes"] = [{"path": str(Path(c["path"]).relative_to(root)), "kind": c["kind"]}
                                  for c in self.ops.changes(job["snap"])]
            except (OSError, ValueError):
                pass
        brief, full = split_answer(reply)
        found = None
        if full and job.get("_alive") and self.ops.cites and status != "cancelled":
            try:
                found = self.ops.cites(job, full)
            except Exception:
                pass                                  # 核對失敗不影響結果
        path = None
        if len(full) > SHORT:
            path = self.folder / f"{job['id']}.md"
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                path.write_text(full, encoding="utf-8")
            except OSError:
                path = None
        self.save(job, status=status, answer=reply, brief=brief[:BRIEF_MAX] + ("…" if len(brief) > BRIEF_MAX else ""), error=error, request=None, cites=found,
                  path=str(path) if path else None, finished=finished or time.time())


def public(job):
    """給外面看的內容：去掉內部用的欄位。"""
    return {k: v for k, v in job.items() if not k.startswith("_") and k not in ("last_text", "sent", "snap", "run_id", "staged")}


def report(job, detail="brief"):
    """工作 → 給派工的人（Claude、Codex……）看的文字。"""
    st, jid = job["status"], job["id"]
    mins = ((job.get("finished") or time.time()) - job["started"]) / 60
    r = job.get("request")
    if st in WAITING and r:                           # 剛回答完、還沒接著跑的瞬間沒有 request：當作處理中
        if st == "needs_input":
            return (f"Lumina 需要回答才能繼續：\n{r['text']}\n\n你確定知道答案就直接回答，不確定就問使用者。"
                    f"用 lumina_reply（job_id={jid}、request_id={r['id']}、answer=…）。")
        warn = "；".join(r.get("warnings") or [])
        if r.get("outside"):
            return (f"等待授權：Lumina 想離開沙盒執行\n{r['text']}\n（位置：{r.get('cwd')}）\n" + (f"它的說明：{r['why']}\n" if r.get("why") else "")
                    + f"程式判斷：{warn}\n" + (f"腳本內容（開頭）：\n{r['script'][:1500]}\n" if r.get("script") else "")
                    + "由你決定，不用每次問使用者：使用者交辦的事本來就需要、而且只影響這件工作（連網查資料、裝進專案的套件、開本機網站或瀏覽器測試）→ allow，"
                    "後面還會一直用到就 allow_all。和交辦無關、說明和內容對不上 → deny 並寫原因。"
                    "會改到別的資料夾、把使用者的資料送出去、安裝到整台電腦、或你看不懂 → 先問使用者。"
                    f"用 lumina_approve（job_id={jid}、request_id={r['id']}）。")
        return (f"等待授權：Lumina 想執行\n{r['text']}\n（位置：{r.get('cwd')}" + (f"；{r['note']}" if r.get("note") else "")
                + (f"；注意：{warn}" if warn else "") + "）\n"
                f"請先問使用者，再用 lumina_approve（job_id={jid}、request_id={r['id']}）回答 allow／allow_all／deny。不要自己替使用者決定。")
    if st in WORKING + WAITING:
        used = "、".join(job["tools"][-6:]) or "還在讀內容"
        what = {"queued": "排隊中（同一個資料夾有別的工作在改，或同時執行的件數滿了）", "verifying": "正在跑驗收"}.get(st, f"處理中，最近用的工具：{used}")
        return f"還沒好（已經 {mins:.1f} 分鐘）：{what}。請再呼叫 lumina_result（job_id={jid}）繼續等。"
    head = [f"狀態：{ {'done': '完成', 'failed': '失敗', 'cancelled': '已取消', 'uncertain': '不確定有沒有送出，請人看過再決定，不要重送'}[st] }"
            f"｜{mins:.1f} 分鐘" + (f"｜{job['tokens']:,} tokens" if job.get("tokens") else ""),
            f"conversation_id：{job.get('conversation_id')}（追問時帶上）" + (f"｜用副帳 {job['slot']}" if job.get("slot") else "")]
    if job.get("error"):
        head.append(f"問題：{str(job['error'])[:600]}")
    c = job.get("check")
    if c:
        head.append(f"驗收：{'通過' if c['ok'] else '沒有通過'}（第 {c['tries']} 次；由程式執行 {job['accept']}）"
                    + (f"；驗收檔被改過，已換回原本的：{'、'.join(c['restored'])}" if c["restored"] else ""))
        if not c["ok"]:
            head.append("驗收輸出：\n" + c["output"][-700:])
    ch = job.get("changes") or []
    if job.get("work_dir") and not job.get("read_only"):
        names = {"added": "新增", "modified": "修改", "deleted": "刪除"}
        head.append("改動的檔案（程式比對）：" + ("、".join(f"{names[x['kind']]} {x['path']}" for x in ch[:15]) +
                                        (f"…共 {len(ch)} 個" if len(ch) > 15 else "") if ch else "沒有"))
        if job.get("shared"):
            head.append("注意：做的期間，使用者也在同一個資料夾工作，上面的改動可能有使用者自己改的。")
    if job.get("cites"):
        line = cites.note(job["cites"])
        if line:
            head.append(line)
    if job.get("repeat"):
        head.append(f"提醒：差不多的要求這是第 {job['repeat']} 次了。可以問使用者要不要存成範本（Lumina 網頁輸入框旁的「📋 範本」），下次只要給名稱。")
    for n in job.get("notes") or []:
        head.append("附件提醒：" + n)
    brief, full = split_answer(job.get("answer") or "")
    if detail == "full" or len(full) <= SHORT:
        return "\n".join(head) + "\n\n" + ((brief + "\n\n" if brief and brief not in full else "") + full or "（Lumina 沒有回覆內容）")
    rows = outline(full)
    return ("\n".join(head) + "\n\n" + (job.get("brief") or full[:BRIEF_MAX] + "\n…（模型沒有寫摘要，這是開頭）")
            + f"\n\n全文 {len(full):,} 字：{job.get('path')}\n"
            + ("標題（行號）：\n" + "\n".join(rows[:20]) + (f"\n…共 {len(rows)} 個標題" if len(rows) > 20 else "") + "\n" if rows else "")
            + "需要細節時讀那個檔案的對應行；讀不到本機檔案就用 lumina_result 加 detail=full。")

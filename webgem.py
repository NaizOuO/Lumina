# -*- coding: utf-8 -*-
"""Gemini 網頁版額度：副帳（照順序用）、派送訊息給擴充功能、用量與可用模型。

- 帳號由使用者自己在 Lumina 專用的 Chrome 登入，這裡不碰密碼、cookie。
- 送出後結果不明就回報 uncertain，絕不自動重送。
- 平常一次只送一則；目前這格用完時停下來，由使用者按一下才換下一格。
- 使用者打開「多帳號同時進行」（預設關）：每個副帳各跑各的，一件工作固定用一個副帳，用完自動換下一個。同一個副帳還是一次一則。
- 自己開的網頁對話會記下編號，KEEP_DAYS 天沒用就到網頁上刪掉；使用者自己開的、自己接著用的都不動。
"""
import base64
import collections
import json
import mimetypes
import os
import random
import re
import secrets
import subprocess
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

PREFIX = "web:"
SLOTS = 9                        # 副帳最多幾個；加上主帳共 10 個，這也是一個 Chrome 能同時登入的上限
HOME = "https://gemini.google.com"
POLL = 25                        # 擴充功能一次長輪詢最多等幾秒
ALIVE = 45                       # 這麼久沒來輪詢就當作 Chrome 沒開
GAP = (3, 8)                     # 兩則訊息之間隨機等幾秒
MAX_FILE = 100 * 1024 * 1024        # Google 的上限：一般檔案 100 MB
MAX_TOTAL = 250 * 1024 * 1024       # 一則全部加起來（內容要整包交給擴充功能）
MAX_FILES = 10
KEEP_DAYS = 3                    # 網頁上的對話最後一次使用後留幾天（Lumina 這邊的紀錄不受影響）
FORGET_ONCE = 5                  # 一次最多刪幾段
FORGET_TRIES = 3                 # 同一段失敗幾次就不再試，交給使用者
LEVELS = {"低": "low", "Low": "low", "中等": "medium", "中": "medium", "Medium": "medium", "高": "high", "High": "high",
          "很高": "xhigh", "極高": "xhigh", "超高": "xhigh", "Extra": "xhigh", "Extra high": "xhigh", "最高": "max", "Max": "max"}
USUAL_LEVELS = ({"id": "low", "name": "低"}, {"id": "medium", "name": "中等"}, {"id": "high", "name": "高"})
KNOWN_MODELS = ("Neon", "Helium", "Carbon", "Hydrogen", "Argon", "Flash-Lite", "Flash", "Pro")


class WebError(RuntimeError):
    """kind：limit／signed_out／verify／wrong_account／no_model／offline／no_account／gone（網頁上的對話不在了）／stopped（使用者按了停止）／off（設定裡關掉）／before（沒送出）／uncertain（不知道有沒有送到）"""
    def __init__(self, kind, text, **extra):
        super().__init__(text)
        self.kind, self.extra = kind, extra


# ---------------------------------------------------------------- 解析
def reset_time(text, now=None):
    """「將於下午11:35 重設」「將於12月9日 重設」「resets at 11:35 PM」→ 時間戳；看不懂回傳 None。"""
    now, s = now or datetime.now(), str(text or "")
    day = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日", s)
    clock = re.search(r"(上午|下午|凌晨|晚上|中午|午前|午後)?\s*(\d{1,2}):(\d{2})\s*(AM|PM)?", s, re.I)
    if not day and not clock:
        rel = re.search(r"(\d+)\s*(天|日|day|小時|時間|hour|hr|分鐘|分|min)", s, re.I)
        if not rel:
            return None
        n, u = int(rel.group(1)), rel.group(2).lower()
        more = re.search(r"(?:小時|時間|hours?|hr)\D{0,6}(\d+)\s*(?:分|min)", s, re.I) if u in ("小時", "時間", "hour", "hr") else None
        d = timedelta(days=n) if u in ("天", "日", "day") else timedelta(hours=n, minutes=int(more.group(1)) if more else 0) \
            if u in ("小時", "時間", "hour", "hr") else timedelta(minutes=n)
        return (now + d).timestamp()
    t = now.replace(second=0, microsecond=0, hour=0, minute=0)
    if clock:
        h, m, tag = int(clock.group(2)), int(clock.group(3)), (clock.group(1) or clock.group(4) or "").upper()
        if tag in ("下午", "晚上", "PM", "中午", "午後") and h < 12:
            h += 12
        if tag in ("上午", "凌晨", "AM", "午前") and h == 12:
            h = 0
        if h > 23 or m > 59:
            return None
        t = t.replace(hour=h, minute=m)
    if day:
        try:
            t = t.replace(month=int(day.group(1)), day=int(day.group(2)))
        except ValueError:
            return None
        if t < now - timedelta(days=180):
            t = t.replace(year=t.year + 1)
    elif t <= now:
        t += timedelta(days=1)
    return t.timestamp()


def parse_usage(raw, now=None):
    """用量頁的文字 → {"h5": 已用 %, "week": 已用 %, "h5_reset", "week_reset"}。看不懂的欄位就不給，不猜。"""
    out = {}
    lines = [x.strip() for x in str((raw or {}).get("text") or "").splitlines() if x.strip()]
    where = None
    for ln in lines:
        week = re.search(r"每週|每周|一週|本週|週間|毎週|今週|weekly|week", ln, re.I)
        five = re.search(r"5\s*小時|五小時|5\s*時間|5[\s-]*hour|目前用量|現在の使用|current usage", ln, re.I)
        if week or five:
            where = "week" if week and not five else "h5"
        if not where:
            continue
        p = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%", ln)
        if p and where not in out and float(p.group(1)) <= 100:
            v = float(p.group(1))
            left = re.search(r"剩餘|剩下|還有|残り|remaining|left", ln, re.I)
            out[where] = round(100 - v if left else v, 1)
        if re.search(r"重設|重置|更新|リセット|refresh|reset", ln, re.I) and where + "_reset" not in out:
            t = reset_time(ln, now)
            if t:
                out[where + "_reset"] = t
    return out


def parse_models(raw):
    """模型選單的項目 → [{"name", "text"}]。認得的名稱才算模型；「思考程度」這類設定不列。"""
    out = []
    for it in (raw or {}).get("items") or []:
        text = str(it.get("text") or "")
        name = next((n for n in KNOWN_MODELS if re.search(rf"(?<![A-Za-z]){n}(?![A-Za-z])", text)), None)
        if name and not it.get("off") and name not in [m["name"] for m in out]:
            out.append({"name": name, "text": text[:120]})
    return out


def parse_levels(raw):
    """思考程度的選項 → [{"id": "low", "name": "低"}]。不認得的不列。"""
    out = []
    for it in (raw or {}).get("levels") or []:
        name = str(it.get("text") or "").strip()
        if LEVELS.get(name) and LEVELS[name] not in [x["id"] for x in out]:
            out.append({"id": LEVELS[name], "name": name})
    return out


def slot_levels(s):
    """這一格能選的思考程度。選單有「思考程度」但這次沒讀到選項時，先當作平常的三種；送出前會到網頁上核對。"""
    return s.get("levels") or (list(USUAL_LEVELS) if any(re.match(r"思考程度|思考レベル|思考の深さ|Thinking", str(x or "")) for x in s.get("menu_raw") or []) else [])


def split_model(name):
    """「neon-high」→ ("neon", "high")；沒有寫程度就是 ("neon", "")，照網頁上目前的設定。"""
    m = re.fullmatch(r"(.+)-(low|medium|high|xhigh|max)", str(name or "").lower())
    return (m[1], m[2]) if m else (str(name or "").lower(), "")


def chat_id(url):
    m = re.search(r"/app/([0-9a-f]{8,})", str(url or ""))
    return m[1] if m else ""


def model_id(name, level=""):
    return PREFIX + name.lower() + (f"-{level}" if level else "")


# ---------------------------------------------------------------- 主體
class Hub:
    def __init__(self, folder, server_url, ext_dir):
        self.dir, self.server, self.ext = Path(folder), server_url, Path(ext_dir)
        self.lock = threading.RLock()
        self.cond = threading.Condition(self.lock)
        self.gate = threading.Condition()          # 誰可以動：using 是正在用的副帳，alone 是有人要獨佔（重新讀取帳號）
        self.using, self.alone, self.lanes = set(), 0, {}
        self.multi = lambda: False                 # server.py 換成讀設定
        self.claims = {}                           # 哪一次回答用哪個副帳：一件工作從頭到尾用同一個
        self.queue, self.waiting = [], {}          # 要給擴充功能的工作；編號 → {"event", "result", "log"}
        self.poller = None
        self.seen, self.build, self.last_send, self.reloaded, self.last = 0, "", 0, 0, {}
        self.token = self._token()
        self.data = self._load()
        self.login = None                          # 正在登入哪一格
        self.enabled = lambda: True                # server.py 換成讀設定
        self.stopped = collections.deque(maxlen=200)      # 使用者按了停止的那幾次回答
        self.chats = self._load_chats()

    # ---- 存檔 ----
    def _token(self):
        f = self.dir / "ext_token"
        try:
            t = f.read_text(encoding="ascii").strip()
            if len(t) >= 32:
                return t
        except OSError:
            pass
        self.dir.mkdir(parents=True, exist_ok=True)
        t = secrets.token_urlsafe(32)
        f.write_text(t, encoding="ascii")
        return t

    def write_config(self):
        """擴充功能要知道連到哪個埠、用哪個通行碼。內容沒變就不寫。"""
        text = "const LUMINA = " + json.dumps({"server": self.server, "token": self.token}) + ";\n"
        f = self.ext / "config.js"
        try:
            if self.ext.is_dir() and (not f.exists() or f.read_text(encoding="utf-8") != text):
                f.write_text(text, encoding="utf-8")
        except OSError:
            pass

    def _load(self):
        try:
            d = json.loads((self.dir / "accounts.json").read_text(encoding="utf-8"))
            slots = (d.get("slots") or [])[:SLOTS]
            return {"slots": slots + [None] * (SLOTS - len(slots)), "current": min(max(int(d.get("current") or 0), 0), SLOTS - 1)}
        except (OSError, ValueError, TypeError):
            return {"slots": [None] * SLOTS, "current": 0}

    def save(self):
        self._write("accounts.json", self.data)

    def _write(self, name, data):
        with self.lock:
            tmp = self.dir / f"{name}.{uuid.uuid4().hex[:6]}.tmp"
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            for i in range(20):                    # 防毒或其他執行緒剛好在讀時會被拒
                try:
                    os.replace(tmp, self.dir / name)
                    return
                except PermissionError:
                    time.sleep(0.05 * (i + 1))
            tmp.unlink(missing_ok=True)

    # ---- 擴充功能那一端 ----
    def want_build(self):
        """資料夾裡的擴充功能版本；讀不到就當作一樣，不要一直請它重新載入。"""
        try:
            return json.loads((self.ext / "manifest.json").read_text(encoding="utf-8"))["version"]
        except (OSError, ValueError, KeyError):
            return self.build

    def ext_ok(self, d):
        return secrets.compare_digest(str(d.get("token") or ""), self.token)

    def online(self):
        return time.time() - self.seen < ALIVE

    def poll(self, d, gone=lambda: False):
        """gone()：對方已經斷線（Chrome 被關掉）。這時不能把工作交出去，也要馬上算離線，下一則才會重新打開 Chrome。"""
        end, me = time.time() + POLL, object()
        with self.cond:
            self.poller = me
            self.seen, self.build = time.time(), str(d.get("build") or "")
            if self.build != self.want_build() and not self.queue and not self.waiting and time.time() - self.reloaded > 60:   # 擴充功能更新了，Chrome 還在跑舊的
                self.reloaded = time.time()        # 有工作進行中時不重新載入，會把它打斷
                return {"id": "reload", "action": "reload"}
            while True:
                if gone():
                    if self.poller is me:              # 沒有更新的連線：Chrome 真的關了
                        self.seen = 0
                    return {}
                if (self.queue and self.enabled()) or time.time() >= end:      # 設定裡關掉時什麼工作都不給
                    break
                self.cond.wait(1)
                if not gone():
                    self.seen = time.time()
            if not self.enabled():
                return {}
            return self.queue.pop(0) if self.queue else {}

    def requeue(self, job):
        """工作剛交出去連線就斷了（Chrome 被關掉）：放回去，不要讓它消失。"""
        if job.get("id") in self.waiting:
            with self.cond:
                self.queue.insert(0, job)

    def result(self, d):
        with self.lock:
            w = self.waiting.get(str(d.get("id")))
            self.seen = time.time()
            if w and w["result"] is None:
                r = w["result"] = d.get("result") if isinstance(d.get("result"), dict) else {"ok": False, "stage": "after", "error": "回報格式不對"}
                if not r.get("ok"):            # 失敗的原因和當時的頁面狀態（不含對話內容）：沒記下來，事後就查不到
                    self._line(d.get("id"), f"失敗（{r.get('gate') or r.get('stage')}）：{str(r.get('error'))[:600]}")
                w["event"].set()

    def _line(self, jid, text):
        with open(self.dir / "ext.log", "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%m-%d %H:%M:%S} {jid} " + text.replace("\n", " ") + "\n")

    def log(self, d):
        w = self.waiting.get(str(d.get("id")))
        if w and str(d.get("text") or "").startswith("chat "):
            if w.get("on_chat"):
                w["on_chat"](chat_id("/app/" + str(d["text"])[5:]))
        elif w:
            self.seen = w["beat"] = time.time()
            if not str(d.get("text") or "").startswith("chars "):      # 停在哪一步：出問題時才查得到
                self._line(d.get("id"), str(d.get("text"))[:400])
            if w["on_log"]:
                w["on_log"](str(d.get("text") or "")[:200])

    # ---- Chrome ----
    def chrome_exe(self):
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
            p = Path(base or "?") / "Google/Chrome/Application/chrome.exe"
            if p.is_file():
                return str(p)
        raise WebError("offline", "找不到 Chrome。網頁版額度需要先安裝 Google Chrome。")

    def open_chrome(self, *urls):
        """沒給網址＝在背景用：開一個縮在工作列、不搶焦點的空白視窗。完全不開視窗的話 Chrome 會馬上結束。"""
        prof, si = self.dir / "chrome", None
        prof.mkdir(parents=True, exist_ok=True)
        if not urls and os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 7                     # SW_SHOWMINNOACTIVE
        subprocess.Popen([self.chrome_exe(), f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
                          "--disable-background-timer-throttling",
                          "--disable-backgrounding-occluded-windows", "--disable-features=CalculateNativeWinOcclusion",      # 被別的視窗蓋住時也要繼續更新
                          "--disk-cache-size=50000000", "--new-window", *(urls or ["about:blank"])], startupinfo=si,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)

    def show(self, i):
        """把這個副帳正在用的視窗叫到前面；沒有的話才另外開一個。"""
        try:
            if self.online() and self.job("show", 20, lane=self.lane(i)).get("shown"):
                return
        except WebError:
            pass
        self.open_chrome(self.url(self.slot(i)))

    def ensure_online(self):
        if self.online():
            return
        if not (self.dir / "chrome").is_dir():
            raise WebError("offline", "還沒設定網頁版帳號。請按左下角的帳號，先登入一個副帳。")
        # Chrome 開著、只是擴充功能睡著了（最多約 30 秒會醒）：等一下，不要多開一個視窗。Chrome 執行時才有這個檔
        end = time.time() + 35
        while (self.dir / "chrome" / "lockfile").exists() and time.time() < end:
            if self.online():
                return
            time.sleep(0.5)
        self.open_chrome()
        end = time.time() + 30
        while time.time() < end:
            if self.online():
                return
            time.sleep(0.5)
        raise WebError("offline", "Lumina 專用的 Chrome 沒有連上。請按左下角的帳號，確認擴充功能已經裝好。")

    def cancel(self, key):
        """使用者按了停止（key＝那次回答的編號）：還沒交出去的收回來；已經在做的，請網頁那邊也停下來。"""
        with self.cond:
            self.stopped.append(key)
            for jid, w in self.waiting.items():
                if w["key"] != key or w["stop_at"]:
                    continue
                w["stop_at"] = time.time()
                if any(q["id"] == jid for q in self.queue):
                    self.queue = [q for q in self.queue if q["id"] != jid]
                    w["result"] = {"ok": False, "stage": "before", "gate": "stopped", "error": "已停止"}
                    w["event"].set()
                else:
                    self.queue.insert(0, {"id": uuid.uuid4().hex[:12], "action": "stop", "target": jid, "lane": w.get("lane")})
            self.cond.notify_all()

    def _alive(self, key):
        if key and key in self.stopped:
            raise WebError("stopped", "已停止")

    def _free(self, i):
        """副帳 i 現在能不能動；None 是要獨佔。多帳號沒開時，全部只有一件。"""
        if i is None or not self.multi():
            return not self.using
        return i not in self.using

    def _enter(self, i, key=None, wait=None):
        """等輪到自己；排隊時按了停止就不用再等。wait 秒內輪不到回傳 False。"""
        end = None if wait is None else time.time() + wait
        with self.gate:
            self.alone += i is None                # 有人等著獨佔：後面來的先讓一下，不然永遠等不到空檔
            try:
                while not self._free(i) or (i is not None and self.alone):
                    self._alive(key)
                    if end and time.time() > end:
                        return False
                    self.gate.wait(0.5)
                self.using.add(-1 if i is None else i)
                return True
            finally:
                self.alone -= i is None

    def _leave(self, i):
        with self.gate:
            self.using.discard(-1 if i is None else i)
            self.gate.notify_all()

    def busy(self):
        return bool(self.using)

    def lane(self, i):
        """擴充功能用哪個視窗：同時進行時每個副帳一個，平常共用一個。"""
        name = f"s{i + 1}" if self.multi() else "main"
        self.lanes[name] = time.time()
        return name

    def close_idle(self, secs=300):
        """同時進行時多開的視窗，閒置一陣子就關掉，不要一直佔記憶體。"""
        for name, t in list(self.lanes.items()):
            if name != "main" and time.time() - t > secs and int(name[1:]) - 1 not in self.using and self.online():
                self.lanes.pop(name, None)
                try:
                    self.job("close", 20, lane=name)
                except WebError:
                    pass

    # ---- 這一次回答用哪個副帳（只有多帳號同時進行時才需要分配） ----
    def room(self, model=None):
        """現在最多能同時做幾件網頁版的工作。"""
        n = sum(self.usable(i) and (not model or self.has_model(i, model)) for i in range(SLOTS))
        return n if self.multi() else min(n, 1)

    def claim(self, key, model=None, email="", pin=None, wait=7000):
        """分配副帳：指定的 → 這段對話原本用的 → 照順序第一個空的。都在忙就等；沒有一個能用時回傳 None。"""
        end = time.time() + wait
        with self.gate:
            while True:
                mine = self.claims.get(key)
                if mine is not None and self.usable(mine):
                    return mine
                self.claims.pop(key, None)
                able = [i for i in range(SLOTS) if self.usable(i) and (not model or self.has_model(i, model)) and (pin is None or i == pin)]
                if not able:
                    return None
                able.sort(key=lambda i: (not email or self.slot(i)["email"] != email, i))
                taken = set(self.claims.values())
                # 對話原本的副帳還能用就等它：換帳號要把前文整包重送，更花額度
                first = able[:1] if email and self.slot(able[0])["email"] == email else able
                i = next((x for x in first if x not in taken), None)
                if i is not None:
                    self.claims[key] = i
                    return i
                self._alive(key)
                if time.time() > end:
                    return None
                self.gate.wait(0.5)

    def release(self, key):
        with self.gate:
            if self.claims.pop(key, None) is not None:
                self.gate.notify_all()

    def job(self, action, wait, on_log=None, key=None, on_chat=None, **kw):
        """交給擴充功能做一件事，等結果。逾時時分得出「還沒被拿走」和「拿走了但沒消息」。"""
        jid = uuid.uuid4().hex[:12]
        w = {"event": threading.Event(), "result": None, "on_log": on_log, "beat": time.time(), "key": key, "stop_at": 0, "on_chat": on_chat, "lane": kw.get("lane")}
        if not self.enabled():
            raise WebError("off", "網頁版在設定裡關掉了。")
        with self.cond:
            self._alive(key)
            self.waiting[jid] = w
            self.queue.append({"id": jid, "action": action, **kw})
            self.cond.notify_all()
        try:
            end = time.time() + wait
            while not w["event"].wait(0.5):
                with self.lock:
                    queued = any(q["id"] == jid for q in self.queue)
                    if queued and time.time() - self.seen > ALIVE:
                        self.queue = [q for q in self.queue if q["id"] != jid]
                        e = WebError("offline", "Lumina 專用的 Chrome 沒有回應，訊息還沒送出。")
                        e.unsent = True
                        raise e
                    if w["stop_at"] and time.time() - w["stop_at"] > 30:
                        raise WebError("stopped", "已停止（網頁那邊沒有回應，可能還在寫）")
                    if time.time() > end:
                        self.queue = [q for q in self.queue if q["id"] != jid]
                        raise WebError("offline" if queued else "uncertain", "等太久沒有結果。" + ("" if queued else "不確定有沒有送到，所以不會自動重送。"))
            r = w["result"]
        finally:
            self.waiting.pop(jid, None)
        if r.get("ok"):
            return r
        gate = str(r.get("gate") or "")
        kind = gate if gate in ("limit", "signed_out", "verify", "wrong_account", "no_model", "consent", "gone", "stopped") else \
            ("uncertain" if r.get("stage") == "after" else "before")
        raise WebError(kind, str(r.get("error") or "網頁操作失敗"))

    # ---- 帳號 ----
    def slot(self, i):
        return self.data["slots"][i] if isinstance(i, int) and 0 <= i < SLOTS else None

    def usable(self, i):
        s = self.slot(i)
        return bool(s and s.get("state", "ok") == "ok" and (s.get("limited_until") or 0) <= time.time())

    def next_slot(self, model=None):
        """目前這格之後、還能用的下一格（照順序，走到底再從頭找）；沒有就 None。"""
        for k in range(1, SLOTS):
            i = (self.data["current"] + k) % SLOTS
            if self.usable(i) and (not model or self.has_model(i, model)):
                return i
        return None

    def has_model(self, i, name):
        s, (base, lv) = self.slot(i) or {}, split_model(name)
        ms, lvs = s.get("models"), slot_levels(s)
        return (not ms or base in [m["name"].lower() for m in ms]) and (not lv or not lvs or lv in [x["id"] for x in lvs])

    def use(self, i):
        with self.lock:
            if not self.slot(i):
                raise WebError("no_account", "這一格還沒有登入。")
            self.data["current"] = i
            self.save()

    def remove(self, i):
        with self.lock:
            if self.slot(i):
                self.data["slots"][i] = None
                self.save()

    def url(self, s, path="/app"):
        return f"{HOME}/u/{int(s.get('u') or 0)}{path}"

    def scan(self, main_email="", into=None):
        """讀 Chrome 裡登入了哪些帳號：已經在格子裡的更新編號，新的放進指定的格子、再來是第一個空格。主帳不放進副帳的格子。"""
        self._enter(None)
        try:
            self.ensure_online()
            found = self.job("accounts", 300, lane="main")["accounts"]
        finally:
            self._leave(None)
        added = []
        with self.lock:
            slots, byid = self.data["slots"], {}
            for a in found:
                e = str(a.get("email") or "").lower()
                if not re.fullmatch(r"[\w.+-]+@[\w.-]+", e):
                    continue
                pic = self._avatar(e, a.get("avatar"))
                if e == main_email.lower():
                    self.data["main"] = {"email": e, "name": a.get("name") or "", "avatar": pic}
                    continue
                byid[e] = {"email": e, "name": str(a.get("name") or "")[:60], "avatar": pic, "u": int(a.get("u") or 0), "state": "ok"}
            for i, s in enumerate(slots):
                if s and s["email"] in byid:
                    slots[i] = {**s, **byid.pop(s["email"])}
                elif s:
                    s["state"] = "signed_out"
            for e, a in byid.items():
                order = ([into] if into is not None else []) + list(range(SLOTS))
                i = next((x for x in order if 0 <= x < SLOTS and slots[x] is None), None)
                if i is not None:
                    slots[i] = a
                    added.append(i)
            if not slots[self.data["current"]]:
                self.data["current"] = next((i for i, s in enumerate(slots) if s), 0)
            self.save()
        return {"found": len(found), "added": added}

    def _avatar(self, email, src):
        """把頭像（擴充功能讀好的 base64）存到本機，畫面就不用連到 Google。"""
        name = uuid.uuid5(uuid.NAMESPACE_URL, email).hex[:16] + ".img"
        f = self.dir / "avatars" / name
        try:
            data = src if isinstance(src, bytes) else base64.b64decode(str(src or ""), validate=True)
        except ValueError:
            data = b""
        if data.startswith((b"\x89PNG", b"\xff\xd8\xff", b"RIFF", b"GIF8")) and len(data) < 500_000:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(data)
        return name if f.exists() else ""

    def main_profile(self, email):
        """主帳的名字和頭像：Antigravity 不提供，所以從使用者平常的 Chrome 設定檔清單找同一個信箱的（只讀名稱和頭像這兩項）。"""
        email, cur = str(email or "").lower(), self.data.get("main") or {}
        if not email or (cur.get("email") == email and cur.get("avatar")):
            return cur
        base = Path(os.environ.get("LOCALAPPDATA") or "?") / "Google/Chrome/User Data"
        try:
            cache = json.loads((base / "Local State").read_text(encoding="utf-8"))["profile"]["info_cache"]
        except (OSError, ValueError, KeyError):
            return cur
        for k, v in cache.items():
            if str(v.get("user_name") or "").lower() != email:
                continue
            try:
                pic = (base / k / str(v.get("gaia_picture_file_name") or "?")).read_bytes()
            except OSError:
                pic = b""
            with self.lock:
                self.data["main"] = {"email": email, "name": str(v.get("gaia_name") or "")[:60], "avatar": self._avatar(email, pic)}
                self.save()
            break
        return self.data.get("main") or {}

    def refresh(self, i, models=True):
        """重抓一格的用量和模型。用量頁的原始文字存一份，Google 改版時才知道怎麼調整。"""
        s = self.slot(i)
        if not s:
            raise WebError("no_account", "這一格還沒有登入。")
        self._enter(i)
        try:
            self.ensure_online()
            raw = self._guard(i, lambda: self.job("usage", 90, url=self.url(s, "/usage"), fresh=True, email=s["email"], lane=self.lane(i)))
            (self.dir / f"usage_raw_{i + 1}.json").write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
            with self.lock:                        # 先存用量：後面讀模型失敗也不會白讀
                s["usage"] = {**parse_usage(raw), "at": time.time()}
                if max(s["usage"].get("h5", 100), s["usage"].get("week") or 0) < 100:
                    s.pop("limited_until", None)
                self.save()
            menu = self._guard(i, lambda: self.job("models", 90, url=self.url(s), email=s["email"], lane=self.lane(i))) if models else None
        finally:
            self._leave(i)
        with self.lock:
            if menu:
                got = parse_models(menu)
                if got:
                    s["models"] = got
                    s["levels"] = parse_levels(menu) or s.get("levels") or []      # 這次沒讀到選項：留著上次的，不要清掉
                    s["levels_raw"] = [x.get("text") for x in menu.get("levels") or []][:12]
                s["menu_raw"] = [x.get("text") for x in menu.get("items") or []][:20]
            self.save()
        return s

    def _guard(self, i, fn):
        """跑一件要用某一格帳號的事；遇到登出、上限就記在那一格上。編號跑掉（使用者重新登入過）時重新對一次再試，因為還沒送出。"""
        s = self.slot(i)
        try:
            return fn()
        except WebError as e:
            with self.lock:
                if e.kind == "limit":
                    s["limited_until"] = reset_time(str(e)) or time.time() + 5 * 3600
                    s["limit_text"] = str(e)[:120]
                elif e.kind in ("signed_out", "verify"):
                    s["state"] = e.kind
                self.save()
            raise

    # ---- 送訊息 ----
    def send(self, i, text, files, url, model, timeout=1200, on_log=None, key=None):
        """送一則訊息。帳號編號跑掉（使用者在 Chrome 裡登出又登入過）時重新對一次再送：那時還沒送出，重來是安全的。"""
        try:
            return self._send(i, text, files, url, model, timeout, on_log, key)
        except WebError as e:
            if getattr(e, "unsent", False):            # 剛好在這時候被關掉，還沒交出去：重新打開再送一次
                return self._send(i, text, files, url, model, timeout, on_log, key)
            if e.kind != "wrong_account":
                raise
        self.scan((self.data.get("main") or {}).get("email") or "")
        url = url and re.sub(r"/u/\d+/", f"/u/{(self.slot(i) or {}).get('u', 0)}/", url)
        return self._send(i, text, files, url, model, timeout, on_log, key)

    def _send(self, i, text, files, url, model, timeout, on_log, key):
        s = self.slot(i)
        if not s:
            raise WebError("no_account", "還沒有登入副帳。請按左下角的帳號登入。")
        if s.get("state", "ok") != "ok":
            raise WebError(s["state"], "這個副帳需要你處理：" + ("重新登入。" if s["state"] == "signed_out" else "Google 要求驗證，請打開 Chrome 完成。"))
        if (s.get("limited_until") or 0) > time.time():
            raise WebError("limit", s.get("limit_text") or "這個副帳的用量用完了")
        payload, total = [], 0
        for f in files or []:
            p = Path(f["path"] if isinstance(f, dict) else f)
            total += p.stat().st_size
            if total > MAX_TOTAL:
                raise WebError("before", f"附件加起來超過 {MAX_TOTAL // 1048576} MB，沒有送出。請分成幾次問。")
            if p.stat().st_size > MAX_FILE:
                raise WebError("before", f"{p.name} 超過 {MAX_FILE // 1048576} MB，沒辦法附到網頁版。")
            payload.append({"name": (f.get("name") if isinstance(f, dict) else None) or p.name,
                            "mime": mimetypes.guess_type(p.name)[0] or "text/plain", "size": p.stat().st_size, "b64": base64.b64encode(p.read_bytes()).decode()})
        if len(payload) > MAX_FILES:
            raise WebError("before", f"一則最多 {MAX_FILES} 個附件。")
        base, lv = split_model(model)
        m = next((x for x in s.get("models") or [] if model and x["name"].lower() == base), None)
        if model and not m:
            if s.get("models"):
                raise WebError("no_model", f"這個副帳沒有 {base.capitalize()}。")
            m = {"name": base.capitalize(), "text": base.capitalize()}
        if m and lv:
            level = next((x["name"] for x in slot_levels(s) if x["id"] == lv), None)
            if not level:
                raise WebError("no_model", "這個副帳沒有這個思考程度。請按左下角的帳號 →「重新讀取」。")
            m = {**m, "level": level, "levels": [x["name"] for x in slot_levels(s)]}
        self._enter(i, key)
        try:
            self.ensure_online()
            end = (self.last.get(i, 0) if self.multi() else self.last_send) + random.uniform(*GAP)
            while time.time() < end:
                self._alive(key)
                time.sleep(min(0.3, max(0.01, end - time.time())))
            started = time.time()
            if chat_id(url):
                self.note_chat(chat_id(url), s["email"])          # 接著用舊的：先更新時間，免得這時候被當成過期

            def go():
                return self.job("send", timeout + 420, on_log, url=url or self.url(s), fresh=False, email=s["email"], lane=self.lane(i),
                                key=key, on_chat=lambda c: self.note_chat(c, s["email"]), text=text, files=payload, model=m, timeout=timeout)
            try:
                r = self._guard(i, go)
            finally:
                self.last_send = self.last[i] = time.time()
                self._note({"slot": i + 1, "model": model, "chars": len(text), "files": len(payload), "secs": round(time.time() - started, 1)})
            self.note_chat(chat_id(r.get("url")), s["email"])
        finally:
            self._leave(i)
        if m and m["name"] not in str(r.get("model") or ""):          # 撞上限後 Google 可能換成較輕的模型
            r["model_changed"] = str(r.get("model") or "")[:80]
        return r

    def _note(self, row):
        with open(self.dir / "messages.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(time.time()), **row}, ensure_ascii=False) + "\n")

    # ---- 自己開的網頁對話：過期就刪 ----
    def _load_chats(self):
        """{對話編號: {"email", "t": 最後使用, "gone": 刪掉的時間, "tries": 失敗次數, "kept": 使用者自己接著用了}}"""
        try:
            d = json.loads((self.dir / "chats.json").read_text(encoding="utf-8"))
            return {k: v for k, v in d.items() if chat_id("/app/" + k) == k and isinstance(v, dict) and v.get("email")}
        except (OSError, ValueError, AttributeError):
            return {}

    def note_chat(self, cid, email):
        if cid:
            with self.lock:
                kept = (self.chats.get(cid) or {}).get("kept")
                self.chats[cid] = {"email": email, "t": round(time.time()), **({"kept": True} if kept else {})}
                self._write("chats.json", self.chats)

    def chat_gone(self, url):
        return bool((self.chats.get(chat_id(url)) or {}).get("gone"))

    def retry_stuck(self):
        with self.lock:
            for v in self.chats.values():
                v.pop("tries", None)

    def due(self, days=KEEP_DAYS):
        """可以刪的：我們開的、過期的、那個帳號還在格子裡而且登入著。舊的先刪。"""
        ok = {s["email"]: i for i, s in enumerate(self.data["slots"]) if s and s.get("state", "ok") == "ok"}
        with self.lock:
            rows = [(v["t"], k, ok[v["email"]]) for k, v in self.chats.items()
                    if not v.get("gone") and not v.get("kept") and v.get("tries", 0) < FORGET_TRIES and v["email"] in ok and time.time() - v["t"] > days * 86400]
        return [(k, i) for _, k, i in sorted(rows)]

    def forget(self, days=KEEP_DAYS, limit=FORGET_ONCE, wait=True):
        """到網頁上刪掉過期的對話。每一段都先核對帳號、編號、每一則都是 Lumina 送的才刪。回傳 {"deleted", "kept", "failed", "left"}。
        wait=False：有別的工作在用就先不做，等下一次。"""
        out = {"deleted": 0, "kept": 0, "failed": 0}
        for cid, i in self.due(days)[:limit]:
            if not self.enabled() or not self._enter(i, wait=60 if wait else 0.1):
                break
            try:
                s = self.slot(i)
                if not s or (cid, i) not in self.due(days):          # 等的時候又被用到了
                    continue
                self.ensure_online()
                r = self._guard(i, lambda: self.job("remove", 120, url=self.url(s, "/app/" + cid), email=s["email"], fresh=False, lane=self.lane(i)))
                done = r.get("done")
                with self.lock:
                    if done == "kept":                               # 使用者自己接著用了：以後都不管它
                        self.chats[cid]["kept"] = True
                    else:
                        self.chats[cid]["gone"] = round(time.time())
                    self._write("chats.json", self.chats)
                out["kept" if done == "kept" else "deleted"] += 1
            except WebError as e:
                out["failed"] += 1
                out["error"] = str(e)[:200]
                if e.kind in ("offline", "off", "signed_out", "verify", "wrong_account"):        # 不是這一段的問題：先停，不算它失敗
                    break
                with self.lock:
                    if cid in self.chats:
                        self.chats[cid]["tries"] = self.chats[cid].get("tries", 0) + 1
                        self._write("chats.json", self.chats)
            finally:
                self._leave(i)
            time.sleep(random.uniform(*GAP))
        return {**out, "left": len(self.due(days))}

    def tidy(self, alive):
        """清掉用不到的暫存。alive：還在（含回收區）的對話編號；一個都沒有時當成讀不到，不清對話。"""
        now, n = time.time(), 0

        def old(p, days):
            try:
                return now - p.stat().st_mtime > days * 86400
            except OSError:
                return False
        junk = [p for p in self.dir.glob("conversations/send/*") if old(p, KEEP_DAYS)] + [p for p in self.dir.glob("*.tmp") if old(p, 1)]
        if alive:
            junk += [p for p in self.dir.glob("conversations/*.json") if p.stem not in alive and old(p, 2)]
        for p in junk:
            try:
                p.unlink()
                n += 1
            except OSError:
                pass
        for f in (self.dir / "ext.log", self.dir / "messages.jsonl"):        # 紀錄太長：只留後半
            try:
                if f.stat().st_size > 1_000_000:
                    f.write_bytes(f.read_bytes()[-500_000:].split(b"\n", 1)[-1])
            except OSError:
                pass
        with self.lock:
            keep = {k: v for k, v in self.chats.items() if now - v.get("gone", now) < 60 * 86400}
            if len(keep) != len(self.chats):
                self.chats = keep
                self._write("chats.json", keep)
        return n

    # ---- 給畫面看的 ----
    def models(self):
        """模型選單的項目：至少有一格真的有的才列。"""
        names = []
        for s in self.data["slots"] if self.enabled() else []:
            for m in (s or {}).get("models") or []:
                for lv in [x["id"] for x in slot_levels(s)] or [""]:
                    if (m["name"], lv) not in names:
                        names.append((m["name"], lv))
        full = {n for n, lv in names if lv}
        return [{"id": model_id(n, lv), "name": f"{n}（網頁版）", "group": "Gemini 網頁版 · 副帳額度"} for n, lv in names if lv or n not in full]

    def state(self):
        with self.lock:
            def pub(i, s):
                if not s:
                    return {"slot": i + 1, "empty": True}
                lim = s.get("limited_until") or 0
                return {"slot": i + 1, "email": s["email"], "name": s.get("name") or "", "avatar": s.get("avatar") or "",
                        "state": s.get("state", "ok"), "limited_until": lim if lim > time.time() else 0, "usage": s.get("usage") or {},
                        "models": [m["name"] for m in s.get("models") or []], "current": i == self.data["current"],
                        "busy": i in self.using or i in self.claims.values()}
            return {"slots": [pub(i, s) for i, s in enumerate(self.data["slots"])], "online": self.online(),
                    "installed": bool(self.seen) or any(self.data["slots"]), "main": self.data.get("main") or {},
                    "next": (lambda n: None if n is None else n + 1)(self.next_slot()), "ext_dir": str(self.ext), "busy": self.busy(), "multi": bool(self.multi()), "max": SLOTS, "room": self.room(),
                    "on": bool(self.enabled()), "keep_days": KEEP_DAYS,
                    "chats": {"mine": sum(not v.get("gone") and not v.get("kept") for v in self.chats.values()),
                              "stuck": sum(not v.get("gone") and not v.get("kept") and v.get("tries", 0) >= FORGET_TRIES for v in self.chats.values())}}

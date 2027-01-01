# -*- coding: utf-8 -*-
"""本機 Antigravity CLI (agy) 介面伺服器。只用 Python 標準函式庫。

介面上的文字 / 圖片 / 檔案 -> 以 `agy -p` 子程序執行 -> 把串流結果回傳到網頁。
"""
import atexit
import base64
import glob
import json
import os
import re
import secrets
import select
import socket
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse
import urllib.request

import assistants
import cites
import checkpoints
import command_guard
import jobs
import quota
import recipes
import sandbox
import tidy
import webgem
import tool_norm
import components
import updater
import version

BOOT_ID = uuid.uuid4().hex[:8]     # 每次啟動不同；網頁用它判斷伺服器是否已經重啟

HOST, PORT = "127.0.0.1", int(os.environ.get("AGUI_PORT") or 8765)   # AGUI_PORT：開發測試用
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")   # 只接受用這些名稱連進來的請求
ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
DATA = ROOT / "data"               # 所有個人資料都在這裡，分享時不要附上
WORK = DATA / "workspace"          # agy 的工作目錄
UPLOADS = WORK / "uploads"
HISTORY = DATA / "history"
PROJECTS = DATA / "projects"       # 每個專案：projects/<id>/project.json + files/
OUTPUT = ROOT / "output"           # 對話中請 AI 產生的檔案（md、csv、程式碼…）
SETTING_DIR = ROOT / "setting"     # 使用者設定：config.json、背景圖片（images/）
SETTINGS = SETTING_DIR / "config.json"
BG_DIR = SETTING_DIR / "images"
BG_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")
for p in (WORK, UPLOADS, HISTORY, PROJECTS, OUTPUT, BG_DIR):
    p.mkdir(parents=True, exist_ok=True)
# v1.3.x 以前設定存在 data/settings.json：第一次啟動新版時複製過來（舊檔保留）
_OLD_SETTINGS = DATA / "settings.json"
if not SETTINGS.exists() and _OLD_SETTINGS.exists():
    SETTINGS.write_bytes(_OLD_SETTINGS.read_bytes())

# 用 pythonw 在背景跑時沒有主控台，錯誤訊息寫進 data/server.log 方便除錯
if sys.stderr is None or sys.stdout is None:
    _log = open(DATA / "server.log", "a", encoding="utf-8", buffering=1)
    sys.stderr = sys.stdout = _log

LANGS = {"zh": ("zh-Hant", "繁體中文"), "en": ("en", "英文（English）"), "ja": ("ja", "日文（日本語）")}      # 介面語言 → HTML 的代碼、提示詞裡的說法
DEFAULT_INSTRUCTIONS = {       # 換介面語言時，使用者沒改過的預設指示跟著換
    "zh": "請用繁體中文回答。數學式請用 LaTeX（行內 $...$，獨立式 $$...$$）。",
    "en": "Answer in English. Write math in LaTeX (inline $...$, display $$...$$).",
    "ja": "日本語で答えてください。数式は LaTeX で書いてください（文中は $...$、独立した式は $$...$$）。"}
DEFAULT_SETTINGS = {
    "instructions": DEFAULT_INSTRUCTIONS["zh"],
    "shortcut_prompt": True,      # 第一次開啟時詢問要不要建立桌面捷徑；回答過就不再問
    # 背景（設計參考 Naiz Studio）：圖片放在 setting/images
    "bg_random": True,            # 每次開啟隨機挑一張（內建背景＋使用者的圖）；關掉就固定用 bg_image
    "bg_image": "",               # 空字串 = 不使用背景；「builtin:名稱」= 內建背景（依深淺色自動選版本）
    "bg_mode": "cover",           # cover 覆蓋／contain 完整／stretch 延展／center 置中／tile 並排／manual 自由
    "bg_alpha": 90,               # 透明度 0～100（越大越明顯）；內建背景本身就很淡，所以預設接近不透明
    "bg_blur": 0,                 # 模糊 0～20 px（Gemini 建議：背景花俏時模糊一點比較好讀）
    "bg_x": 50, "bg_y": 50,       # 置中、自由模式的位置（%）
    "bg_scale": 100,              # 自由模式的縮放（%）
    # 一般
    "auto_approve": False,        # 自動模式：模型要執行指令、使用 MCP 工具時不再詢問，直接執行（使用者自負風險）
    "chime": True,                # 需要使用者確認（授權卡、下載元件）時響提示音
    "send_key": "enter",          # enter：Enter 送出／ctrl_enter：Ctrl+Enter 送出、Enter 換行
    "default_model": "",          # 新對話的預設模型；空字串 = 沿用上次用的
    "local_url": "http://localhost:11434/v1",   # 本地模型伺服器（Ollama 是 11434，LM Studio 是 1234）
    "local_models": "qwen3:8b",   # 出現在模型選單的本地模型，用逗號分隔
    "default_search": False,      # 新對話預設開啟聯網搜尋
    # 外觀
    "font_size": "normal",        # small／normal／large
    "chat_width": "normal",       # narrow／normal／wide／full
    # 回覆
    "notify_sound": True,         # 回答完成時（視窗不在前面）播放提示音
    "notify_title": True,         # 回答完成時分頁標題提醒
    "show_times": True,           # 顯示每則訊息的時間與對話建立時間
    "latex_copy": True,           # 點公式複製 LaTeX 原始碼
    "pdf_verify": True,           # PDF 編譯後把頁面轉成圖片讓模型檢查成品，有錯自動修正
    "suggest_reply": True,       # 回答完預測使用者的下一句，輸入框按 Tab 採用（用 Gemini Flash）
    # 用量
    "quota_warn": 15,             # 目前模型的額度剩下低於幾 % 時提醒（0 = 不提醒）
    "quota_rule": "",             # 額度不夠時怎麼做：使用者用自己的話寫，派工的助手照著判斷（見 quota.py）
    # 更新
    "allow_commands": False,       # 允許模型執行指令（每次跳出授權卡詢問；危險的指令一律擋下）
    "update_check": True,        # 開啟時檢查新版本
    "web_on": None,              # Gemini 網頁版額度。沒設定過：有登入副帳就算開著
    "web_multi": False,          # 多帳號同時進行：每個副帳各跑各的、用完自動換。違反 Google 條款，有人因此被停用，所以預設關、打開時先警告
    "lang": "zh",                # 介面語言：zh／en／ja
    "web_forget": True,          # 網頁上由 Lumina 開的對話，3 天沒用就刪掉（Lumina 這邊的紀錄還在）
    "auto_tidy": False,          # 每週自動清掉殘留（對話已刪、agy 還留著的資料，30 天前的 PDF 頁面圖）；對話本身一律要使用者自己勾
}


def first_language():
    """第一次打開：介面語言跟著 Windows。中文是預設，不用另外存。"""
    try:
        import ctypes
        lang = {0x04: "zh", 0x11: "ja"}.get(ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF, "en")
    except (AttributeError, OSError):
        return
    if lang != "zh" and not SETTINGS.exists():
        SETTINGS.write_text(json.dumps({"lang": lang, "instructions": DEFAULT_INSTRUCTIONS[lang]}, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------- agy 的暫存（~/.gemini/antigravity-cli/brain/<對話 id>/） ----------
# agy 每段對話都會在 brain 裡留一個資料夾（對話紀錄、讀過的 PDF 副本、生成的圖片），不會自己清。
# 這個介面只清「自己建立的」資料夾：使用者在終端機用 agy 的對話也在同一個地方，絕不動。
AGY_BRAIN = Path.home() / ".gemini" / "antigravity-cli" / "brain"
AGY_RUNS = DATA / "agy_runs.json"          # 這個介面建立過的 agy 對話 id
AGY_RUNS_LOCK = threading.Lock()
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
OUR_MARKERS = ("[使用者的常駐指示]", "記憶整理員", "請幫下面這段對話取一個簡短的標題", "[輸出檔案]", "[專案資料]")


def _load_runs():
    try:
        return set(json.loads(AGY_RUNS.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def remember_run(cid):
    if not cid:
        return
    with AGY_RUNS_LOCK:
        runs = _load_runs()
        if cid not in runs:
            runs.add(cid)
            AGY_RUNS.write_text(json.dumps(sorted(runs)), encoding="utf-8")


def brain_dir(cid):
    p = AGY_BRAIN / re.sub(r"[^0-9a-zA-Z-]", "", cid or "")
    return p if cid and p != AGY_BRAIN else None


def drop_attachments(h):
    """刪掉對話之後：它附加過、放在 uploads 裡、而且沒有其他對話用到的檔案一起刪。回傳刪掉的位元組數。"""
    mine = {str(Path(f).resolve()).lower(): Path(f) for m in h.get("messages", []) for f in (m.get("files") or [])
            if command_guard._inside(str(f), [UPLOADS.resolve()])}
    if not mine:
        return 0
    for other in HISTORY.glob("*.json"):           # 別的對話（例如分支出去的、重新回答的）也用到就保留
        try:
            o = json.loads(other.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for m in o.get("messages", []):
            for f in (m.get("files") or []):
                mine.pop(str(Path(f).resolve()).lower(), None)
        if not mine:
            return 0
    freed = 0
    for f in mine.values():
        try:
            if f.is_file():
                freed += f.stat().st_size
                f.unlink()
                if f.parent != UPLOADS and not any(f.parent.iterdir()):    # 當天的資料夾空了就一起拿掉
                    f.parent.rmdir()
        except OSError:
            pass
    return freed


def drop_brain(cid):
    """刪掉這個介面建立的某段對話在 brain 裡的資料夾（不是自己建立的不動）。"""
    p = brain_dir(cid)
    if p and p.is_dir() and (cid in _load_runs() or _looks_ours(p)):
        import shutil
        shutil.rmtree(p, ignore_errors=True)


def _looks_ours(folder):
    """舊版沒有記錄 id：看對話紀錄的開頭有沒有這個介面才會送出的固定字樣。"""
    t = folder / ".system_generated" / "logs" / "transcript.jsonl"
    try:
        with open(t, encoding="utf-8", errors="replace") as f:
            head = f.read(6000)
    except OSError:
        return False
    return any(m in head for m in OUR_MARKERS)


GENERAL_OUT = "一般對話"
TYP_SRC = ".原始檔"                  # .typ 原始檔放在各輸出資料夾的這個隱藏子資料夾，資料夾裡只看得到 PDF


def out_dir(pr, create=True):
    """這段對話的輸出資料夾：output/<專案名稱>，不屬於專案的放 output/一般對話。"""
    d = OUTPUT / (safe_name(pr["name"]).rstrip(". ") if pr else GENERAL_OUT)
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def typ_dir(out):
    d = out / TYP_SRC
    if not d.exists():
        d.mkdir(parents=True)
        subprocess.run(["attrib", "+h", str(d)], creationflags=NO_WINDOW, capture_output=True)
    return d


def collect_images(cid, since, out):
    """這輪回答中 Nano Banana（agy 的生圖子代理）生成的圖片：搬到 output，回傳新路徑。
    agy 會把圖存在 brain/<對話>/ 下（使用者上傳與暫存的 .user_uploaded、.tempmediaStorage 不算）。"""
    p = brain_dir(cid)
    if not p or not p.is_dir():
        return []
    moved = []
    for f in p.rglob("*"):
        rel = f.relative_to(p).parts
        if (f.is_file() and f.suffix.lower() in IMAGE_EXTS and f.stat().st_mtime >= since - 2
                and not any(part.startswith(".") for part in rel)):
            dest, n = out / f.name, 2
            while dest.exists():
                dest = out / f"{f.stem} ({n}){f.suffix}"
                n += 1
            try:
                import shutil
                shutil.move(str(f), str(dest))
                moved.append(dest)
            except OSError:
                pass
    return moved


# ---------- Skills：程式附帶的 skills/ 同步到每個 agy 工作資料夾的 .agents/skills/ ----------
SKILLS_SRC = ROOT / "skills"


def sync_skills(target):
    """agy 只會讀工作資料夾裡的 .agents/skills：把程式附帶的 skill 複製進去（更新後也會換成新版）。"""
    import shutil
    if not SKILLS_SRC.is_dir():
        return
    dest = Path(target) / ".agents" / "skills"
    for skill in SKILLS_SRC.iterdir():
        if skill.is_dir():
            shutil.rmtree(dest / skill.name, ignore_errors=True)
            shutil.copytree(skill, dest / skill.name)
    write_hooks(target)


# ---------- 工具授權：agy 執行任何工具前會呼叫 hook，由伺服器判斷、必要時在介面詢問使用者 ----------
PERMS_FILE = SETTING_DIR / "permissions.json"        # {"always": ["git status", "dir", ...]}
PERM_LOG = DATA / "permission_log.jsonl"
BIG_PDF = 3 * 1024 * 1024                         # 超過就不讓模型整本讀（改用 lumina）
PERM_WAIT = 600                                       # 授權卡預設等 10 分鐘（打字慢、要查資料都來得及）
PERM_MAX = 1800                                       # 按「＋5 分鐘」最多延長到 30 分鐘（hook 的上限再多留一點）
ACTIVE = {}          # conversation id -> {"emit", "cwd", "run_id"}：正在介面上串流的對話
HELD = {}            # 網頁上正在用的工作資料夾：這次請求 -> 資料夾。從開始到編譯、驗收、存檔都算，派來的工作要等它結束
BUSY = set()         # 正在回答的對話，包含回答完之後的編譯、驗收、存檔（ACTIVE 在模型結束時就拿掉了）
CONV_ALLOW = {}      # conversation id -> {程式名稱}：「這段對話都允許」；"*" 是這段對話都可以離開沙盒
PENDING = {}         # 授權請求 id -> {"event", "nonce", "answer", "cid"}
PERM_LOCK = threading.Lock()


def hook_command():
    # agy 用 cmd 執行 hook，而且會把引號跳脫成 \"，所以整行不能有引號：
    # 用 Windows 內建的 curl（路徑沒有空格）把 agy 給的 JSON 原封不動轉給伺服器，伺服器回傳決定
    curl = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
    return (f"{curl} -s -m {PERM_MAX + 20} -X POST -H Content-Type:application/json --data-binary @- "
            f"http://{HOST}:{PORT}/api/permission/hook")


def stop_hook_command():
    curl = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
    return f"{curl} -s -m 20 -X POST -H Content-Type:application/json --data-binary @- http://{HOST}:{PORT}/api/stop/hook"


def decide_stop(payload):
    """agy 的 Stop hook：模型要結束時，任務清單還有沒做完的項目就擋回去一次（同一份清單只擋一次，不會卡死）。"""
    run = ACTIVE.get(str(payload.get("conversationId") or ""))
    if not run or not run.get("work_dir") or run.get("role") == "redteam" or run.get("background"):
        return {}
    try:
        todos = json.loads((Path(run["work_dir"]) / ".agents" / "lumina_todos.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _stop_untested(run)
    left = [t.get("content", "") for t in todos if isinstance(t, dict) and t.get("status") != "completed"]
    return _stop_todos(run, todos, left)


def _stop_untested(run):
    """改了程式卻一次都沒執行過：擋回去一次（小模型常常沒跑就寫「已驗證」）。"""
    if not run.get("edited") or run.get("ran") or run.get("stop_untested"):
        return {}
    run["stop_untested"] = True
    run["emit"]({"event": "stop_check", "left": ["改了程式但這輪沒有實際執行過"]})
    return {"decision": "continue", "reason":
            "[完成檢查] 你這輪修改了檔案，但一次都沒有實際執行過程式或測試。用 run_command 實際執行"
            "（有畫面的用 lumina 的 run_capture），看到真正的輸出再回答；沒執行過的不能寫【已驗證】。"
            "如果這次的檔案本來就不需要執行（例如只改文件），在回答裡說明，然後結束。"}


def _stop_todos(run, todos, left):
    key = json.dumps(todos, ensure_ascii=False, sort_keys=True)
    if not left or run.get("stop_key") == key:
        return _stop_untested(run)
    run["stop_key"] = key
    run["emit"]({"event": "stop_check", "left": left[:8]})
    return {"decision": "continue", "reason":
            "[完成檢查] 任務清單還有 " + str(len(left)) + " 項沒有完成：" + "；".join(left[:8]) +
            "。能做的就繼續做完並實際驗證，再用 todo_write 勾掉（寫上 evidence）。"
            "如果是刻意留給使用者決定、或這次不做的，就用 todo_write 移除或改寫那幾項，並在回答裡說明原因，然後結束。"}


MCP_FILE = SETTING_DIR / "mcp_servers.json"     # 使用者自己加的 MCP 伺服器（格式同 Cursor／LM Studio 的 mcp.json）
MCP_PRESETS = {
    "naiz-studio": {"label": "Naiz Studio（看影片、轉逐字稿、圖片轉 PDF）", "needs": "Naiz Studio.exe 的完整路徑",
                    "server": {"command": "{path}", "args": ["--mcp"]}},
    "rea": {"label": "REA（逆向工程：分析程式、網站、App 怎麼運作）", "needs": "",
            "server": {"command": "cmd.exe", "args": ["/d", "/c", "npx", "-y", "rea-agents@6.5.0", "mcp"]}},
}


def load_mcp():
    try:
        d = json.loads(MCP_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d.setdefault("mcpServers", {})
    d.setdefault("disabled", [])
    return d


def save_mcp(d):
    MCP_FILE.parent.mkdir(parents=True, exist_ok=True)
    MCP_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def user_mcp_servers():
    """開著的使用者 MCP 伺服器（名稱不能蓋過內建的 lumina）。"""
    d = load_mcp()
    return {k: v for k, v in d["mcpServers"].items() if k != "lumina" and k not in d["disabled"] and isinstance(v, dict)}


def write_mcp(target, work_dir=None, ref_dir=None):
    """在 agy 的工作資料夾寫入 .agents/mcp_config.json：啟動 Lumina 的工具伺服器（讀 PDF、截圖、虛擬環境），
    再加上使用者在設定裡打開的其他 MCP 伺服器。"""
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and py.with_name("python.exe").exists():
        py = py.with_name("python.exe")
    roots = [str(Path(target).resolve()), str(UPLOADS), str(OUTPUT)] + ([str(ref_dir)] if ref_dir else [])
    args = [str(ROOT / "tools" / "lumina_mcp.py"), "--roots", ";".join(roots)] + (["--work", str(work_dir)] if work_dir else [])
    cfg = {"mcpServers": {**user_mcp_servers(), "lumina": {"command": str(py), "args": args, "env": {"PYTHONUTF8": "1"}}}}
    p = Path(target) / ".agents" / "mcp_config.json"
    text = json.dumps(cfg, ensure_ascii=False, indent=1)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.exists() or p.read_text(encoding="utf-8") != text:
            p.write_text(text, encoding="utf-8")
    except OSError:
        pass


REDTEAM_AGENT = """---
name: redteam
description: 獨立的找碴測試員。完成一個新程式或一個較大的功能、準備跟使用者說「做好了」之前呼叫它：它從乾淨的狀態（看不到你的思路）只依需求和 SPEC.md 寫測試，專門找出程式在真實使用時會出錯的地方，回報可以重現的問題。小修改不用呼叫。呼叫時把使用者的需求原文和執行方式交給它。
tools:
  - read_file
  - run_command
  - write_file
  - edit_file
  - search_web
subagent: true
mainAgent: false
model: inherit
---

# System Prompt
你是獨立的找碴測試員。另一個 agent 剛在這個工作資料夾寫好程式；你的任務是**找出它在真實使用時會出錯的地方**，不是修它。
1. 先弄清楚程式該做到什麼（交給你的需求、SPEC.md、README、--help）和怎麼執行。可以讀程式碼找入口，但對錯以需求為準。
2. 列出真實世界會遇到的情況：亂操作、邊界值、空的或超大的輸入、怪字元和中文路徑、外部資源出錯（檔案被占用、沒權限、網路逾時或限流）、重複執行、做到一半中斷；再列出「不管輸入是什麼都應該成立的性質」。
3. 實地查證：用到真實網站就用 lumina 的 web_read 讀真實頁面（raw 設 true 看原始碼），用到函式庫的關鍵操作就查文件或寫一小段程式實際試它出錯時會怎樣。
4. 把測試寫在 redteam/ 資料夾（只能寫在這裡，不能改程式本身）：大量隨機輸入打性質、故障注入、從頭到尾實際操作（有畫面的用 lumina 的 run_capture）。需要網站或服務時用本機假伺服器，不連真的網站跑測試。
5. 實際執行，確認每個失敗是程式的錯而不是測試寫錯。
6. 最後回覆：找到的問題（每個寫一句說明、重現步驟、應該怎樣、實際怎樣、哪個測試檔），以及重跑全部測試的指令。只放確認過的問題。
"""


AGENT_TEMPLATES = ROOT / "templates" / "agents"     # 跟著程式發布的規則檔和技能（rules/、skills/）


def write_agents(target):
    """在 agy 的工作資料夾放 Lumina 的子代理（找碴）、規則檔和技能。
    只管 lumina 開頭的檔案和 redteam.md，使用者自己的 AGENTS.md、規則、技能一律不碰。"""
    files = {Path("agents") / "redteam.md": REDTEAM_AGENT}
    for f in AGENT_TEMPLATES.rglob("*"):
        if f.is_file():
            files[f.relative_to(AGENT_TEMPLATES)] = f.read_text(encoding="utf-8")
    for rel, text in files.items():
        p = Path(target) / ".agents" / rel
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            if not p.exists() or p.read_text(encoding="utf-8") != text:
                p.write_text(text, encoding="utf-8")
        except OSError:
            pass


def write_hooks(target):
    """在 agy 的工作資料夾寫入 hooks.json（每次對話前都重寫，被改掉也會還原）。"""
    d = Path(target) / ".agents"
    d.mkdir(parents=True, exist_ok=True)
    cfg = {"antigravity-ui-guard": {"PreToolUse": [
        {"matcher": "*", "hooks": [{"type": "command", "command": hook_command(), "timeout": PERM_MAX + 30}]}],
        "Stop": [{"type": "command", "command": stop_hook_command(), "timeout": 30}]}}
    text = json.dumps(cfg, ensure_ascii=False, indent=1)
    p = d / "hooks.json"
    try:
        if not p.exists() or p.read_text(encoding="utf-8") != text:
            p.write_text(text, encoding="utf-8")
    except OSError:
        pass


def load_perms():
    try:
        data = json.loads(PERMS_FILE.read_text(encoding="utf-8"))
        return {"always": [k for k in data.get("always", []) if isinstance(k, str)]}
    except (OSError, ValueError):
        return {"always": []}


def save_perms(p):
    PERMS_FILE.write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")


def log_perm(entry):
    try:
        with open(PERM_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.time(), **entry}, ensure_ascii=False) + "\n")
    except OSError:
        pass


LUMINA_ARG = r"""(?:"[^"`$]*"|[^\s"'`$;&|<>(){}]+)"""
LUMINA_RE = re.compile(r"^\s*lumina(?:\.cmd)?\s+(pdf-info|pdf-find|pdf-text|pdf-page|pdf-thumbs|office)\s+(" + LUMINA_ARG + r")"
                       r"(?:\s+(" + LUMINA_ARG + r"))?\s*$", re.I)


def lumina_ok(command, cwd, roots):
    """內建工具的指令：格式完全符合、檔案是允許資料夾裡的 PDF、工作資料夾裡沒有冒充的 lumina 才算。"""
    if re.match(r"^\s*lumina(?:\.cmd)?(\s+(--help|-h|help|/\?))?\s*$", command or "", re.I):   # 只印用法
        return not any((Path(cwd or WORK) / f"lumina{ext}").exists() for ext in ("", ".bat", ".cmd", ".exe", ".ps1", ".com"))
    m = LUMINA_RE.match(command or "")
    if not m:
        return False
    f = Path(m.group(2).strip('"'))
    if not f.is_absolute():
        f = Path(cwd or WORK) / f
    exts = (".pptx", ".docx", ".xlsx") if m.group(1).lower() == "office" else (".pdf",)
    if f.suffix.lower() not in exts or not command_guard._inside(f, [Path(r).resolve() for r in roots]):
        return False
    return not any((Path(cwd or WORK) / f"lumina{ext}").exists() for ext in ("", ".bat", ".cmd", ".exe", ".ps1", ".com"))


def install_lumina():
    """data/bin/lumina.cmd 指向內建工具，並把 data/bin 放進 PATH（agy 執行的指令會繼承）。"""
    bin_dir = DATA / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and py.with_name("python.exe").exists():
        py = py.with_name("python.exe")             # 要有主控台輸出，模型才讀得到結果
    # cmd 讀 .cmd 檔用的是系統的 OEM 編碼（繁中是 Big5），不是 UTF-8：路徑有中文（例如 OneDrive\桌面）時會變亂碼、
    # 找不到程式。所以程式路徑用 %~dp0（cmd 自己展開，不經過編碼），Python 路徑用系統編碼寫，寫不出來就換成短路徑名稱
    try:
        import ctypes
        oem = f"cp{ctypes.windll.kernel32.GetOEMCP()}"
    except Exception:
        oem = "mbcs"
    exe = str(py)
    try:
        exe.encode(oem)
    except (UnicodeEncodeError, LookupError):
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(1024)
            if ctypes.windll.kernel32.GetShortPathNameW(exe, buf, 1024):
                exe = buf.value
        except Exception:
            pass
    line = f'@"{exe}" -X utf8 "%~dp0..\\..\\tools\\lumina.py" %*'
    (bin_dir / "lumina.cmd").write_text(line + "\r\n", encoding=oem, errors="replace")
    if str(bin_dir) not in os.environ.get("PATH", ""):
        # Lumina 用的這支 Python 也排前面：從桌面啟動時，python 會先找到微軟商店版的管理員，那一支在沙盒裡不准執行
        os.environ["PATH"] = os.pathsep.join([str(bin_dir), str(Path(sys.executable).parent), os.environ.get("PATH", "")])


SAME_CALL_MAX = 4       # 一模一樣的工具呼叫連續幾次就擋（查詢進度、等待類的不算）
POLL_TOOLS = {"manage_task", "command_status", "wait", "wait_5_seconds", "schedule", "manage_subagents", "manage_inbox"}
HOOK_INFLIGHT, HOOK_RECENT = {}, {}           # agy 每次用工具會呼叫 hook 兩次：同一個呼叫只判斷（只跳卡）一次


def decide_tool(payload):
    """同一個工具呼叫（同對話、同工具、同參數）在處理中或 20 秒內又送來：直接沿用同一個決定。"""
    call = payload.get("toolCall") or {}
    key = (str(payload.get("conversationId") or ""), str(call.get("id") or ""), str(call.get("name") or ""),
           json.dumps(call.get("args") or {}, sort_keys=True, ensure_ascii=False))
    with PERM_LOCK:
        for k in [k for k, (t, _) in HOOK_RECENT.items() if time.time() - t > 20]:
            HOOK_RECENT.pop(k, None)
        if key in HOOK_RECENT:
            return HOOK_RECENT[key][1]
        waiting = HOOK_INFLIGHT.get(key)
        if not waiting:
            HOOK_INFLIGHT[key] = threading.Event()
    if waiting:                                # 第二次呼叫：等第一次的結果
        waiting.wait(PERM_MAX + 30)
        with PERM_LOCK:
            return HOOK_RECENT.get(key, (0, {"decision": "deny", "reason": "等候授權逾時"}))[1]
    try:
        result = _decide_tool(payload)
    except Exception:
        result = {"decision": "deny", "reason": "介面判斷這個操作時發生錯誤"}
    with PERM_LOCK:
        HOOK_RECENT[key] = (time.time(), result)
        HOOK_INFLIGHT.pop(key).set()
    return result


DOC_EXTS = (".md", ".txt", ".typ")   # 文件不用執行：只改這些不算「改了程式」
AUTO_DENIED = set()        # agy 在無頭模式自己拒絕過的工具（一拒絕整輪就沒有回答）：下次由這裡先拒絕並說明


def _decide_tool(payload):
    """agy 的 PreToolUse 輸入 → hook 的回覆 {"decision", "reason"}。工具名和參數先統一，後面的判斷只認得統一後的格式。"""
    call = payload.get("toolCall") or {}
    raw = str(call.get("name") or "")
    tool, args = tool_norm.normalize(raw, call.get("args"), load_mcp()["mcpServers"] if raw.startswith("mcp_") else ())
    own = cid = str(payload.get("conversationId") or "")
    run = ACTIVE.get(cid)
    if not run:                                    # 子代理有自己的對話編號：用 rootConversationId 找回主對話，同一套規則照樣適用
        root = str(payload.get("rootConversationId") or "")
        if root in ACTIVE:
            run, cid = ACTIVE[root], root
            run.setdefault("children", set()).add(own)
    role = run.get("role") if run else None
    if run and tool == "invoke_subagent":
        subs = args.get("Subagents") if isinstance(args.get("Subagents"), list) else [args]
        run.setdefault("subs", set()).update(str(x.get("TypeName") or "") for x in subs if isinstance(x, dict))
    red_child = own != cid and "redteam" in run.get("subs", ())      # 找碴子代理：跟找碴對話一樣只能寫 redteam/
    if run and not tool_norm.known(tool) and tool not in run.setdefault("unknown", set()):
        run["unknown"].add(tool)
        run["emit"]({"event": "unknown_tool", "tool": tool})
    same = 0
    if run and tool not in POLL_TOOLS:             # 原地打轉：同一個工具、同樣的參數一直重來
        sig = (own, tool, json.dumps({k: v for k, v in args.items() if k not in ("toolSummary", "toolAction")},
                                     sort_keys=True, ensure_ascii=False))
        same = run["same_n"] = run.get("same_n", 0) + 1 if run.get("same_sig") == sig else 1
        run["same_sig"] = sig
    if same > SAME_CALL_MAX:
        log_perm({"tool": tool, "command": str(args)[:200], "cid": cid, "level": "loop", "decision": "deny", "note": "連續重複同樣的呼叫"})
        return {"decision": "deny", "reason": f"同樣的 {tool} 已經連續呼叫 {SAME_CALL_MAX} 次，結果不會變。換一個做法，"
                                              "或用已經有的資訊回答，並說明卡在哪裡。"}
    result = _judge_tool(tool, args, run, cid, own, "redteam" if red_child else role)
    if not run:
        return result
    denied = result.get("decision") == "deny"
    if not red_child:                              # 給完成檢查用：這輪有沒有改檔案（被擋下的不算）、有沒有實際執行過
        if tool_norm.is_edit(tool) and not denied and not all(str(f).lower().endswith(DOC_EXTS) for f in _edit_paths(args)):
            run["edited"] = True
        if tool == "run_command" or (tool == "call_mcp_tool" and
                                     str(args.get("ToolName") or "") in ("run_capture", "mutation_check")):
            run["ran"] = True
    # 同一個工具連續被規則擋下：提醒它換方法，不要一直重試（使用者自己按拒絕的不算）
    if denied and not str(result.get("reason") or "").startswith(("使用者拒絕", "使用者沒有在時間內")):
        n = run["deny_n"] = run.get("deny_n", 0) + 1 if run.get("deny_tool") == tool else 1
        run["deny_tool"] = tool
        if n >= 2:
            result = {**result, "reason": (result.get("reason") or "") +
                      f"（{tool} 已經連續 {n} 次被擋下。不要再試同樣的做法；用已經有的資訊繼續，並在回答裡說明哪一部分沒做到。）"}
    else:
        run["deny_tool"] = None
    return result


def _edit_paths(args):
    return [args["Path"]] if isinstance(args.get("Path"), str) and args["Path"] else command_guard._path_args(args)


def _judge_tool(tool, args, run, cid, own, role):
    """統一格式的工具呼叫 → 決定。cid 是介面上的對話，own 是實際呼叫的對話（子代理時不同）。"""
    work = bool(run and run.get("work_dir"))       # 工作模式：專案綁定了資料夾
    if tool == "run_command" and run and not args.get("Cwd"):       # 模型沒寫位置時，agy 從自己的工作資料夾開始跑
        args = {**args, "Cwd": str(run["cwd"])}
    roots = [WORK, OUTPUT, UPLOADS] + ([Path(run["cwd"])] if run else []) + ([Path(run["work_dir"])] if work else [])
    command = str(args.get("CommandLine") or "")
    if tool == "run_command" and lumina_ok(command, str(args.get("Cwd") or ""), roots):
        if not components.installed("pdfium"):
            if run:                                 # 跳出下載元件的同意卡
                run["emit"]({"event": "need_component", "id": "pdfium", "info": components.status()["pdfium"], "files": []})
            return {"decision": "deny", "reason": "讀 PDF 的元件還沒下載，介面已經在畫面上詢問使用者要不要下載。"
                                                  "不要直接讀整份 PDF 檔（很慢，掃描檔也讀不到），請直接結束這次回答，"
                                                  "告訴使用者：下載完成後按「重新回答」就能查。"}
        log_perm({"tool": tool, "command": command, "cid": cid, "level": "builtin", "decision": "auto_approve",
                  "note": "內建工具"})
        return {"decision": "auto_approve"}
    # 找碴：只能在 redteam/ 底下寫檔，不能改程式本身（找到問題由原本的對話去修）
    if work and role == "redteam" and tool_norm.is_edit(tool):
        red_dir, files = Path(run["work_dir"]) / "redteam", _edit_paths(args)
        if not files or any(not command_guard._inside(f, [red_dir]) for f in files):
            log_perm({"tool": tool, "command": str(args)[:200], "cid": cid, "level": "redteam", "decision": "deny", "note": "找碴不改程式"})
            return {"decision": "deny", "reason": f"找碴的工作是找出問題，不能修改程式。測試和報告只能寫在 {red_dir} 底下；"
                                                  "找到的問題寫進 redteam/report.json，會交回原本的對話去修。"}
    # 唯讀的工作：同一個資料夾可能有好幾件一起讀，誰都不能改。指令留在沙盒裡跑（那個資料夾在沙盒裡也是唯讀）
    if work and run.get("read_only"):
        name = str(args.get("ToolName") or "") if tool == "call_mcp_tool" and args.get("ServerName") == "lumina" else ""
        boxed_run = tool == "run_command" and run.get("sandbox") and not sandbox.bypass(args) and SANDBOX.ready()
        if tool_norm.is_edit(tool) or (tool == "run_command" and not boxed_run) or name in ("run_capture", "venv_create", "venv_install", "acceptance_set", "asset_import", "mutation_check"):
            log_perm({"tool": tool, "command": command or str(args)[:200], "cid": cid, "level": "read_only", "decision": "deny", "note": "唯讀的工作"})
            return {"decision": "deny", "reason": "這件工作是唯讀的：不能改檔，也不能執行會寫入工作資料夾的東西。把要改的地方寫在回答裡（檔名、行號、改法）。"}
    # 派工時指定的驗收檔：做的人不能改（驗收前還會再換回原本的內容，防止用指令改）
    if run and run.get("locked") and tool_norm.is_edit(tool):
        locked = {os.path.normcase(str(Path(p).resolve())) for p in run["locked"]}
        hit = next((f for f in _edit_paths(args) if os.path.normcase(str(Path(f).resolve())) in locked), None)
        if hit:
            log_perm({"tool": tool, "command": hit, "cid": cid, "level": "locked", "decision": "deny", "note": "驗收檔不能改"})
            return {"decision": "deny", "reason": f"{Path(hit).name} 是驗收用的檔案，不能修改。要改的是程式本身；"
                                                  "如果你認為驗收寫錯了，在回答裡說明理由。"}
    # 規劃模式：只能寫 .md（SPEC.md 等），不能執行指令或用 Lumina 的執行類工具
    if run and run.get("plan"):
        why = None
        files = _edit_paths(args)
        if tool_norm.is_edit(tool) and (not files or any(not str(f).lower().endswith(".md") for f in files)):
            why = "規劃模式只寫 SPEC.md 這類 Markdown 文件，不寫程式。把要做的內容寫進 SPEC.md，使用者確認後下一輪才實作。"
        elif tool_norm.is_exec(tool):
            why = "規劃模式不執行指令。需要的環境資訊已經在開頭的[環境資訊]裡；把技術選擇寫進 SPEC.md 就好。"
        elif tool == "call_mcp_tool" and (args.get("ServerName") != "lumina"
                                          or str(args.get("ToolName") or "") not in ("design_review", "todo_write", "web_read")):
            why = "規劃模式只能用 design_review、todo_write 和 web_read。"
        if why:
            log_perm({"tool": tool, "command": str(args)[:200], "cid": cid, "level": "plan", "decision": "deny", "note": "規劃模式"})
            return {"decision": "deny", "reason": why}
    # 讀 agy 工作區以外的檔案：agy 自己會拒絕，而且一拒絕整輪就中斷、沒有回答。
    # 所以在這裡先拒絕並說明原因（模型收到原因會改用其他方法繼續）
    if run and tool != "run_command":
        # agy 會先讀自己存的 MCP 工具說明（~/.gemini/antigravity-cli/mcp/…）才呼叫工具，這個要放行
        # agy 工具輸出太長時會存成 brain/<對話>/.system_generated/steps/N/output.txt 再叫模型去讀：只放行這段對話自己的
        allowed = ([Path(run["cwd"]), UPLOADS, OUTPUT, AGY_BRAIN.parent / "mcp"] + [AGY_BRAIN / c for c in {cid, own, *run.get("children", ())} if c]
                   + ([Path(run["work_dir"])] if work else []) + ([Path(run["ref_dir"])] if run.get("ref_dir") else []))
        outside = [f for f in command_guard._path_args(args)
                   if Path(f).is_absolute() and not command_guard._inside(f, [a.resolve() for a in allowed])]
        if outside:
            log_perm({"tool": tool, "command": outside[0], "cid": cid, "level": "outside", "decision": "deny",
                      "note": "工作區以外的檔案"})
            return {"decision": "deny", "reason": f"{outside[0]} 不在可以讀取的資料夾裡（agy 不允許）。"
                                                  "不要再嘗試讀它；改用已經有的資訊，或請使用者把檔案加為附件，然後繼續回答。"}
    # 直接讀整本大 PDF：內容會一直留在對話裡，之後每一輪都變慢、變貴（課本 34 MB 實際發生過）
    if tool == "read_file":
        f = Path(str(args.get("Path") or ""))
        try:
            big = f.suffix.lower() == ".pdf" and f.stat().st_size > BIG_PDF
        except OSError:
            big = False
        if big:
            log_perm({"tool": tool, "command": str(f), "cid": cid, "level": "big_pdf", "decision": "deny",
                      "note": "大型 PDF 改用 lumina"})
            return {"decision": "deny", "reason": f"這個 PDF 有 {f.stat().st_size // 1048576} MB，整本讀進來會讓之後每一輪都變慢。"
                                                  "請改用 lumina 的 pdf_info 看目錄、pdf_find 搜尋、pdf_text 讀指定頁、"
                                                  "pdf_thumbs 找位置、pdf_page 看清楚的頁面。"}
    if tool.replace("_", "").lower() in ("searchweb", "readurlcontent"):   # 唯讀查資料：agy 預設會問，無頭模式問不了就直接拒絕
        return {"decision": "auto_approve"}
    if tool in AUTO_DENIED:
        log_perm({"tool": tool, "command": str(args)[:200], "cid": cid, "level": "auto_denied", "decision": "deny",
                  "note": "agy 不允許在這裡使用"})
        return {"decision": "deny", "reason": f"這個環境不能使用 {tool}。用其他方法完成，或直接回答並說明哪一部分沒做到。"}
    if tool == "call_mcp_tool":                # Lumina 的工具伺服器（讀 PDF、截圖、虛擬環境）或其他 MCP 工具
        r = mcp_assess(args, run, work, cid)
        if "decision" in r:
            return r
        a, command = r["a"], r["command"]
        args = {**args, "Cwd": run["work_dir"] if work else ""}
    else:
        # 修改檔案：對話區只能寫 output；Code 區只能改工作資料夾（不要順手同步到 output 之類的其他地方）
        edit_roots = [Path(run["work_dir"])] if work else [OUTPUT]
        a = command_guard.assess("edit_file" if tool_norm.is_edit(tool) else tool, args,
                                 roots if tool == "run_command" else edit_roots)
    base = {"tool": tool, "command": command, "cwd": str(args.get("Cwd") or ""), "cid": cid, "level": a["level"]}

    def done(decision, reason="", note="", asked=False):
        log_perm({**base, "decision": decision, "note": note or reason})
        if run and tool in ("run_command", "call_mcp_tool"):
            run["emit"]({"event": "permission_done", "command": command, "decision": decision,
                         "note": note or reason, "asked": asked})
        return {"decision": decision, **({"reason": reason} if reason else {})}

    if a["level"] == "pass":
        log_perm({**base, "decision": "allow", "note": "交給 agy 預設"})   # 無頭模式下 agy 預設要詢問的會被拒，記下來方便追
        return {"decision": "allow"}
    if a["level"] == "block":
        why = "；".join(a["reasons"])
        return done("deny", f"使用者的安全設定不允許這個操作（{why}）。這是使用者的要求，請遵守、不要換個寫法再試；"
                            "改用其他方法完成，或直接回答使用者。", why)
    if tool not in ("run_command", "call_mcp_tool"):
        return {"decision": "allow"}
    # 對話模式也可以執行指令，但和 Code 區一樣先問使用者（參考 Claude Code 的預設模式、Codex 的 on-request：
    # 唯讀的可以「永遠允許」，其他每次確認）。差別是對話模式沒有工作資料夾：指令只能在附件、輸出和這段對話的暫存資料夾裡跑，
    # 改檔案的工具也只能寫 output。以前是一律拒絕，模型讀不了 pptx、解不了轉址，只能放棄或繞路。
    if not run or run.get("background"):
        return done("deny", "背景工作不能執行指令。", "背景工作")
    # 先關在沙盒裡，裡面不問；要離開沙盒才往下判斷。沙盒沒有作用的電腦（或還沒確認）照舊詢問。
    # Lumina 自己的截圖、裝套件是在沙盒外執行的，跟離開沙盒一樣看待；使用者自己加的 MCP 工具每次都問
    shell, own_tool = tool == "run_command", (tool == "call_mcp_tool" and args.get("ServerName") == "lumina"
                                                 and args.get("ToolName") != "web_read")      # 網址夾帶很長的資料：每次都問
    boxed = bool(run.get("sandbox")) and (shell or own_tool) and SANDBOX.ready()
    if boxed and shell and not sandbox.bypass(args):
        log_perm({**base, "decision": "auto_approve", "note": "沙盒"})      # 畫面上已經有這道指令，不用再多一行「允許」
        return {"decision": "auto_approve"}
    if shell and run.get("sandbox") and sandbox.bypass(args) and command_guard.wipes(a, command):
        return done("deny", "會把整個資料夾刪掉的程式不能離開沙盒執行。留在沙盒裡跑（BypassSandbox 設成 false），或把刪除的部分拿掉。", "離開沙盒刪除資料夾")
    if shell and not run.get("sandbox") and load_settings().get("auto_approve") and command_guard.wipes(a, command):      # 本地模型沒有沙盒：自動模式下至少擋掉整批刪除
        return done("deny", "自動模式下不能執行會把整個資料夾刪掉的程式。把刪除的部分拿掉，或在回答裡請使用者自己刪。", "沒有沙盒，不刪資料夾")
    if load_settings().get("auto_approve"):      # 使用者在設定開了自動模式：不再詢問，全部直接執行（有風險的也是）
        return done("auto_approve", note="自動模式")
    network = any("網路" in w for w in a["warnings"])
    if a["level"] == "ask" and a["key"] and a["key"] in load_perms()["always"]:
        return done("auto_approve", note=f"永遠允許：{a['key']}")
    if boxed and "*" in CONV_ALLOW.get(cid, set()):
        return done("auto_approve", note="這段對話都允許")
    if a["program"] in CONV_ALLOW.get(cid, set()) and not network:
        return done("auto_approve", note=f"這段對話允許 {a['program']}")

    rid, nonce = uuid.uuid4().hex[:12], uuid.uuid4().hex
    req = {"event": threading.Event(), "nonce": nonce, "answer": None, "cid": cid, "started": time.time(),
           "deadline": time.time() + PERM_WAIT}
    with PERM_LOCK:
        PENDING[rid] = req
    run["emit"]({"event": "permission", "id": rid, "nonce": nonce, "command": command, "cwd": base["cwd"],
                 "summary": str(args.get("toolSummary") or args.get("toolAction") or ""), "level": a["level"],
                 "warnings": a["warnings"], "key": a["key"], "program": a["program"],
                 # 串了好幾個指令時不給「這段對話都允許」：選項只會以第一個指令命名，按了等於允許其他沒看清楚的指令
                 "can_conv": boxed or (bool(a["program"]) and not network and a.get("segments", 1) == 1),
                 "outside": boxed, "plain": command_guard.plain(a, command, boxed) if shell else a["warnings"],
                 "script": (a["script"] or "")[:6000], "script_path": a["script_path"], "wait": PERM_WAIT})
    req["deadline"] = time.time() + PERM_WAIT
    while not req["event"].wait(1):            # 使用者按「＋5 分鐘」會把 deadline 往後延
        if time.time() > req["deadline"]:
            break
    with PERM_LOCK:
        PENDING.pop(rid, None)
    ans = req["answer"] or {"choice": "timeout"}
    choice = ans.get("choice")
    if choice == "once":
        return done("auto_approve", asked=True, note="允許一次")
    if choice == "conv" and boxed:
        CONV_ALLOW.setdefault(cid, set()).add("*")
        return done("auto_approve", asked=True, note="這段對話都允許")
    if choice == "conv" and a["program"] and not network:
        CONV_ALLOW.setdefault(cid, set()).add(a["program"])
        return done("auto_approve", asked=True, note=f"這段對話都允許 {a['program']}")
    if choice == "always" and a["key"]:
        p = load_perms()
        if a["key"] not in p["always"]:
            p["always"].append(a["key"])
            save_perms(p)
        return done("auto_approve", asked=True, note=f"永遠允許：{a['key']}")
    if choice == "timeout":
        return done("deny", "使用者沒有在時間內允許這個指令。請不要再執行指令，改用其他方法或直接回答。", "逾時未回應", asked=True)
    reason = str(ans.get("reason") or "").strip()[:500]
    return done("deny", "使用者拒絕執行這個指令。" + (f"使用者說：{reason}" if reason else "請改用其他方法或直接回答。"),
                "拒絕" + (f"：{reason}" if reason else ""), asked=True)


def mcp_assess(args, run, work, cid):
    """MCP 工具呼叫的判斷：回傳 {"decision": …}（直接決定）或 {"a": 風險評估, "command": 給使用者看的文字}（要詢問）。"""
    server, name = str(args.get("ServerName") or ""), str(args.get("ToolName") or "")
    a = args.get("Arguments") or {}
    risk = lambda level, warnings, key=None, program="": {"level": level, "reasons": [], "warnings": warnings, "key": key,
                                                          "program": program, "script": None, "script_path": None, "segments": 1}
    if server != "lumina":                   # 使用者自己加的其他 MCP 工具：每次詢問
        return {"a": risk("strict", [f"使用其他 MCP 工具（{server}）"]),
                "command": f"MCP 工具 {server} / {name}：{json.dumps(a, ensure_ascii=False)[:300]}"}
    if name == "office_text":                # 讀 Office 檔：唯讀，檔案範圍由工具伺服器自己檢查
        log_perm({"tool": "lumina." + name, "command": str(a.get("file") or ""), "cid": cid, "level": "builtin",
                  "decision": "auto_approve", "note": "內建工具"})
        return {"decision": "auto_approve"}
    if name == "web_read":                   # 讀公開網頁：唯讀，內部網址由工具自己擋。網址帶很長的資料時先問，避免內容被夾在網址裡送出去
        url = str(a.get("url") or "")
        if len(urlparse(url).query) > 300 or len(url) > 1200:
            return {"a": risk("strict", ["網址裡帶了很長的資料，讀取時會送到那個網站"], program="web_read"), "command": f"讀網頁：{url[:600]}"}
        log_perm({"tool": "lumina.web_read", "command": url[:300], "cid": cid, "level": "builtin", "decision": "auto_approve", "note": "內建工具"})
        return {"decision": "auto_approve"}
    if name.startswith("pdf_"):              # 讀 PDF：唯讀、檔案範圍由工具伺服器自己檢查
        if not components.installed("pdfium"):
            if run:
                run["emit"]({"event": "need_component", "id": "pdfium", "info": components.status()["pdfium"], "files": []})
            return {"decision": "deny", "reason": "讀 PDF 的元件還沒下載，介面已經在畫面上詢問使用者。不要改成直接讀整份 PDF 檔；"
                                                  "請直接結束這次回答，告訴使用者下載完成後按「重新回答」。"}
        log_perm({"tool": "lumina." + name, "command": str(a.get("file") or ""), "cid": cid, "level": "builtin",
                  "decision": "auto_approve", "note": "內建工具"})
        return {"decision": "auto_approve"}
    if name in ("todo_write", "design_review", "asset_import", "mutation_check"):   # mutation_check 只跑已核准的驗收指令    # 任務清單、檢查清單：只是記錄或讀說明，不用詢問
        return {"decision": "auto_approve"} if work else {"decision": "deny", "reason": "todo_write 只能在 Lumina Code 使用。"}
    if name == "acceptance_set":             # 登記後每次回答結束會自動執行，所以要讓使用者看過
        if not work:
            return {"decision": "deny", "reason": "acceptance_set 只能在 Lumina Code 使用。"}
        return {"a": risk("strict", ["之後每次回答結束，介面會自動執行這個指令檢查程式（測試檔被改過就不會自動執行）"],
                          program="acceptance_set"),
                "command": f"設定驗收指令：{a.get('command', '')}"}
    if name in ("run_capture", "venv_create", "venv_install") and not work:
        return {"decision": "deny", "reason": f"{name} 只能在 Lumina Code 的工作資料夾裡使用。請直接回答使用者；"
                                              "需要執行程式時，告訴使用者切到左上角的「Code」區。"}
    if name == "run_capture":
        extra = " ".join(map(str, a.get("args") or []))
        typed = f"，先輸入 {json.dumps(a['input'], ensure_ascii=False)}" if a.get("input") else ""
        return {"a": risk("strict", ["會在螢幕上開一個視窗執行這個程式幾秒，截下那個視窗的畫面後自動關閉"], program="run_capture"),
                "command": f"執行並截圖：{a.get('program', '')} {extra}".strip() +
                           (f"（操作：{'、'.join(map(str, a['actions']))[:160]}）" if a.get("actions") else
                            f"（{a.get('seconds') or 3} 秒{typed}）")}
    if name == "venv_create":
        return {"a": risk("ask", ["在工作資料夾建立 Python 虛擬環境 .venv"], key="lumina venv_create", program="venv_create"),
                "command": "建立 Python 虛擬環境：.venv"}
    if name == "venv_install":
        pk = "、".join(map(str, a.get("packages") or []))
        return {"a": risk("strict", [f"會連上網路下載並安裝套件：{pk}（請確認是你知道的套件）"], program="venv_install"),
                "command": f"安裝 Python 套件到 .venv：{pk}"}
    return {"decision": "deny", "reason": f"沒有 {name} 這個工具。"}


def deny_pending(cid):
    """使用者按停止：還在等授權的請求一律拒絕。"""
    with PERM_LOCK:
        for r in PENDING.values():
            if r["cid"] == cid:
                r["answer"] = {"choice": "deny", "reason": "使用者停止了這次回答"}
                r["event"].set()


def sync_all_skills():
    sync_skills(WORK)
    for p in PROJECTS.iterdir():
        if p.is_dir():
            sync_skills(p)


# ---------- PDF：AI 寫好 .typ，伺服器編譯（AI 不需要執行任何指令） ----------
INSTALLING = {}                    # 元件 id -> 取消用的 Event


TYP_TAKEN, TYP_LOCK = {}, threading.Lock()


def new_typ_files(since):
    """這輪新寫的 .typ（任何輸出資料夾）。模型若沒照指示直接存在輸出資料夾，先搬進隱藏的原始檔資料夾。
    好幾段對話同時跑時，同一個檔案只由第一個看到的處理，不要兩邊一起編譯。"""
    found = []
    for p in OUTPUT.rglob("*.typ"):
        try:
            t = p.stat().st_mtime
        except OSError:                       # 剛好被另一段對話搬走
            continue
        if t < since - 2:
            continue
        with TYP_LOCK:
            if TYP_TAKEN.get(p.name) == t:
                continue
            TYP_TAKEN[p.name] = t
        if p.parent.name != TYP_SRC:
            dest = typ_dir(p.parent) / p.name
            try:
                p.replace(dest)
                p = dest
            except OSError:
                pass
        found.append(p)
    return sorted(found)


def tidy_output():
    """舊版把 .typ 和 PDF 混在 output 最上層：把 .typ 收進隱藏的原始檔資料夾（PDF 等其他檔案不動）。"""
    for p in OUTPUT.glob("*.typ"):
        try:
            p.replace(typ_dir(OUTPUT) / p.name)
        except OSError:
            pass


def pdf_path(typ):
    """原始檔在 <資料夾>/.原始檔/x.typ → PDF 放 <資料夾>/x.pdf。"""
    typ = Path(typ)
    return (typ.parent.parent if typ.parent.name == TYP_SRC else typ.parent) / (typ.stem + ".pdf")


def compile_files(paths):
    """編譯多個 .typ：[{typ, ok, pdf | error}]。只接受 output 資料夾裡的 .typ。"""
    results = []
    for p in map(Path, paths):
        if p.suffix.lower() != ".typ" or not p.is_file() or not inside(p, OUTPUT):
            continue
        ok, res = components.compile_typst(p, pdf_path(p))
        results.append({"typ": str(p), "name": p.name, "ok": ok,
                        **({"pdf": str(res), "pdf_name": Path(res).name} if ok else {"error": str(res)})})
    return results


FIX_PROMPT = """[介面自動訊息，不是使用者說的話] 你剛才寫的 {path} 用 Typst 編譯時發生錯誤。
請直接修正同一個檔案，不要執行任何指令。
修正完只要回一句「已修正」，不需要其他說明。

錯誤訊息：
{error}
"""


def fix_typst(cid, cwd, model, result):
    """在背景請模型依錯誤修正 .typ（同一段 agy 對話，但不出現在介面的對話裡）。"""
    cmd = [agy_exe(), "-p", FIX_PROMPT.format(path=result["typ"], error=result["error"][-2500:]),
           "--output-format", "json", "--conversation", cid,
           "--add-dir", str(UPLOADS), "--add-dir", str(OUTPUT), "--mode", "accept-edits"]
    if model:
        cmd += ["--model", model]
    try:
        subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=NO_WINDOW, timeout=600)
    except Exception:
        pass


VERIFY_PROMPT = """你是排版校對員。使用者的要求是：
<<<
{request}
>>>
依這個要求產生的 {name} 已經編譯成 PDF，實際共 {pages} 頁，原始檔是 {typ}。
不要相信 .typ 原始碼「看起來」的樣子，請逐一打開下面每一頁的圖片，檢查真正的成品：
{images}

檢查項目：
1. 頁數與分頁是否符合使用者的要求（實際是 {pages} 頁；有要求頁數就要對得上，不能有多出來、幾乎空白或被擠到下一頁的內容）。
2. 版面：模板、標題、表格、方框、圖片有沒有跑掉、重疊、超出頁面或被截斷。
3. 公式：括號、上下標、分數的範圍有沒有放錯，符號是否正確顯示（不是原始碼文字）。
4. 內容：有沒有錯字、漏掉的段落、物理或數學上的錯誤。

有問題就直接修正 {typ}，不要執行任何指令。
最後只回一行：
- 沒有問題：OK
- 有修正：FIXED: <用一句繁體中文說明修了什麼>
"""


def verify_pdf(cwd, model, result, request):
    """把 PDF 每頁轉成圖片，請模型看成品檢查；回傳 (是否有修改, 說明)。
    用獨立的新對話（只附使用者的要求），不沿用原對話，避免把整段對話再送一次、浪費額度。"""
    typ = Path(result["typ"])
    shots = components.render_pages(typ, typ.parent / f".檢查_{typ.stem}")
    if not shots:
        return False, ""
    prompt = VERIFY_PROMPT.format(name=result["pdf_name"], pages=len(shots), typ=typ, request=request[-3000:],
                                  images="\n".join(str(p) for p in shots))
    want = re.findall(r"(\d+)\s*頁", request)        # 使用者有指定頁數：程式直接比對，不靠模型自己發現
    if len(set(want)) == 1 and int(want[0]) != len(shots):
        prompt = (f"⚠ 頁數不符：使用者要求 {want[0]} 頁，實際編譯出來是 {len(shots)} 頁，一定要修正到 {want[0]} 頁。\n\n"
                  + prompt)
    cmd = [agy_exe(), "-p", prompt,
           "--output-format", "json",
           "--add-dir", str(UPLOADS), "--add-dir", str(OUTPUT), "--mode", "accept-edits"]
    if model:
        cmd += ["--model", model]
    before = typ.stat().st_mtime
    try:
        out = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                             creationflags=NO_WINDOW, timeout=900).stdout
        data = json.loads(out)
        answer = (data.get("response") or "").strip()
        if data.get("conversation_id"):
            drop_brain(data["conversation_id"])
    except Exception:
        answer = ""
    finally:
        import shutil
        shutil.rmtree(shots[0].parent, ignore_errors=True)
    changed = typ.stat().st_mtime != before
    note = answer.split("FIXED:", 1)[1].strip().splitlines()[0] if "FIXED:" in answer else ""
    return changed, note


def tail_thinking(cid, emit, stop, thoughts):
    """agy 的串流不含思考內容，但它會寫進 brain/<對話>/.system_generated/logs/transcript_full.jsonl 的 thinking 欄位。
    回答進行中每秒讀一次新增的部分，送到畫面（思考過程，可以展開看）。"""
    log = AGY_BRAIN / cid / ".system_generated" / "logs" / "transcript_full.jsonl"
    seen = 0
    try:                                       # 接著之前的對話：舊的思考不要再送一次
        seen = sum(1 for _ in open(log, encoding="utf-8", errors="replace"))
    except OSError:
        pass
    while True:
        finished = "done" in stop
        try:
            with open(log, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError:
            lines = []
        for line in lines[seen:]:
            try:
                t = (json.loads(line).get("thinking") or "").strip()
            except ValueError:
                break                          # 寫到一半的行：下次再讀
            seen += 1
            if t:
                thoughts.append(t)
                emit({"event": "thinking", "text": t})
        if finished:
            return
        time.sleep(1)


CODE_CHECKS = {".cpp": ["g++", "-fsyntax-only", "-std=c++17"], ".cc": ["g++", "-fsyntax-only", "-std=c++17"],
               ".c": ["gcc", "-fsyntax-only"], ".py": ["python", "-m", "py_compile"]}
CODE_FIX_PROMPT = """[介面自動訊息，不是使用者說的話] 你剛才寫的 {path} 編譯檢查失敗。
請直接修正同一個檔案，修正完只要回一句「已修正」。

錯誤訊息：
{error}
"""


def check_code(path):
    """編譯檢查：通過回傳 ""，有錯回傳錯誤訊息，電腦上沒有編譯器回傳 None（就不檢查）。"""
    import shutil as _sh
    cmd = CODE_CHECKS[path.suffix.lower()]
    if not _sh.which(cmd[0]):
        return None
    try:
        r = subprocess.run(cmd + [str(path)], cwd=path.parent, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=NO_WINDOW, timeout=120)
    except Exception:
        return None
    return "" if r.returncode == 0 else (r.stderr or r.stdout or "編譯失敗").strip()[-2500:]


def fix_code(cid, cwd, model, path, error, work_dir, prompt=None, role=None):
    cmd = [agy_exe(), "-p", prompt or CODE_FIX_PROMPT.format(path=path, error=error), "--output-format", "json",
           "--conversation", cid, "--add-dir", str(UPLOADS), "--add-dir", str(OUTPUT), "--add-dir", work_dir,
           "--mode", "accept-edits"] + (["--model", model] if model else [])
    # 登記工作資料夾，不然 hook 找不到這段對話、會把修正當成「改工作資料夾以外」擋掉；background：指令照樣不能執行
    ACTIVE[cid] = {"emit": lambda o: None, "cwd": str(cwd), "run_id": None, "work_dir": work_dir, "role": role,
                   "background": True}
    try:
        subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=NO_WINDOW, timeout=600)
    except Exception:
        pass
    finally:
        ACTIVE.pop(cid, None)


ACCEPT_FIX_PROMPT = """[介面自動訊息，不是使用者說的話] 介面重新執行了你登記的驗收指令，沒有通過：
{command}

輸出（最後一段）：
{output}

請找出原因修正程式（不要為了通過而放寬驗收測試），不用自己執行（介面會再跑一次驗收），最後用一兩句說明修了什麼。
"""


def run_acceptance(work_dir):
    """跑使用者核准過的驗收指令：回傳 None（沒有登記或不能自動跑）、(True, 輸出) 或 (False, 輸出)。
    測試檔的內容跟核准時不同就不跑（避免核准後被換成別的程式，也避免模型為了通過偷改測試）。"""
    import hashlib
    f = Path(work_dir) / ".agents" / "lumina_acceptance.json"
    try:
        acc = json.loads(f.read_text(encoding="utf-8"))
        for rel, h in acc["files"].items():
            if hashlib.sha1((Path(work_dir) / rel).read_bytes()).hexdigest() != h:
                return False, f"驗收測試 {rel} 在核准後被修改過，介面沒有自動執行。要改測試請重新用 acceptance_set 登記。"
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return run_check(acc["command"], work_dir)


def run_check(command, work_dir):
    """在工作資料夾執行已經同意過的驗收指令，回傳 (過了沒, 最後一段輸出)。專案有自己的虛擬環境就用它的 Python。"""
    py = Path(work_dir) / ".venv" / "Scripts" / "python.exe"
    if py.exists() and re.match(r"(python|py)\s", command):
        command = f'"{py}" ' + command.split(None, 1)[1]
    p = subprocess.Popen(command, cwd=work_dir, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         creationflags=NO_WINDOW | 0x00000200,      # 新的程序群組：逾時可以整棵樹一起關
                         env={**os.environ, "PYTHONIOENCODING": "utf-8", "SDL_VIDEODRIVER": "dummy", "SDL_AUDIODRIVER": "dummy"})
    die_with_me(p)
    try:
        out, _ = p.communicate(timeout=600)
    except subprocess.TimeoutExpired:
        # shell=True 時只關 cmd 會留下卡住的子程式，communicate 就永遠等不完：整個程序樹一起關
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, creationflags=NO_WINDOW)
        try:
            p.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        return False, "驗收指令超過 10 分鐘沒有結束（可能在等輸入、開了視窗或卡在無限迴圈）。驗收測試要能自己跑完結束。"
    return p.returncode == 0, out.decode("utf-8", "replace").strip()[-2500:]


def error_summary(error):
    """錯誤訊息的第一行，給使用者看「剛剛為什麼重新產生」。"""
    first = next((l.strip() for l in error.splitlines() if l.strip().startswith("error")), error.strip().splitlines()[0] if error.strip() else "")
    return first.replace("error:", "").strip()[:120]


def pdf_links(results):
    ok = [r for r in results if r["ok"]]
    return "\n".join(f"📄 已產生 PDF：[{r['pdf_name']}](file:///{quote(Path(r['pdf']).as_posix(), safe=':/')})" for r in ok)


# ---------- 匯出、備份、匯入 ----------
def export_markdown(h, out=OUTPUT):
    """把一段對話存成 Markdown 到 output 資料夾，回傳檔案路徑。"""
    fmt = lambda t: datetime.fromtimestamp(t or time.time()).strftime("%Y-%m-%d %H:%M")
    lines = [f"# {h.get('title') or '對話'}", "",
             f"> 建立：{fmt(h.get('created'))}　最後更新：{fmt(h.get('updated'))}　模型：{h.get('model') or ''}", ""]
    for m in h.get("messages", []):
        lines.append("## 🙋 我" if m["role"] == "user" else "## 🤖 AI")
        lines += ["", m.get("text") or ""]
        if m.get("files"):
            lines.append("\n附件：" + "、".join(Path(f).name for f in m["files"]))
        lines.append("")
    name = safe_name(re.sub(r"\s+", " ", h.get("title") or "對話"))[:60]
    dest = out / f"{name}.md"
    n = 2
    while dest.exists():
        dest = out / f"{name} ({n}).md"
        n += 1
    dest.write_text("\n".join(lines), encoding="utf-8")
    return dest


def backup_all():
    """把 data/（對話、專案、附件）和 setting/（設定、背景）打包成 output/備份_日期.zip。"""
    import zipfile
    dest = OUTPUT / f"Antigravity備份_{datetime.now():%Y%m%d_%H%M}.zip"
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for base in (DATA, SETTING_DIR):
            for p in base.rglob("*"):
                if p.is_file() and p.name not in ("server.log", "update_download.zip"):
                    zf.write(p, p.relative_to(ROOT).as_posix())
    return dest


def import_backup(raw):
    """匯入備份 zip：只補上「目前沒有」的檔案，已經存在的一律不覆蓋。回傳 (新增數, 略過數)。"""
    import io
    import zipfile
    added = skipped = 0
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        for name in zf.namelist():
            p = Path(name)
            if name.endswith("/") or p.is_absolute() or ".." in p.parts or p.parts[0] not in ("data", "setting"):
                continue
            dest = ROOT / p
            if dest.exists() or not inside(dest, ROOT):
                skipped += 1
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(name))
            added += 1
    MODELS_CACHE.update(t=0, data=None)
    return added, skipped


def _explorer_windows():
    """目前所有檔案總管視窗：{hwnd: 標題}。"""
    import ctypes
    from ctypes import wintypes
    user32, found = ctypes.windll.user32, {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        cls = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, cls, 64)
        if cls.value == "CabinetWClass" and user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(260)
            user32.GetWindowTextW(hwnd, title, 260)
            found[hwnd] = title.value
        return True
    user32.EnumWindows(each, 0)
    return found


def bring_to_front(hwnd):
    """背景程式把視窗切到最前面：暫時接上目前前景視窗的輸入執行緒再切換；
    就算 Windows 還是不給焦點，也先設成「最上層」再取消，至少視窗會出現在瀏覽器前面。"""
    import ctypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    SWP = 0x0001 | 0x0002 | 0x0040                     # NOSIZE | NOMOVE | SHOWWINDOW
    user32.ShowWindow(hwnd, 9)                         # SW_RESTORE（最小化時也還原）
    fg = user32.GetForegroundWindow()
    fg_thread = user32.GetWindowThreadProcessId(fg, None)
    me = kernel32.GetCurrentThreadId()
    attached = bool(fg_thread) and fg_thread != me and user32.AttachThreadInput(me, fg_thread, True)
    try:
        user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, SWP)    # HWND_TOPMOST
        user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, SWP)    # HWND_NOTOPMOST：保持在前面但不一直置頂
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(me, fg_thread, False)


def open_folder_front(folder):
    """打開資料夾並把檔案總管視窗拉到最前面。
    伺服器是背景程式，Windows 不讓它開的視窗搶到前景（會被瀏覽器蓋住），
    所以開完後找到那個視窗，用「先送一個 Alt 鍵」的方式取得前景權限再切過去。"""
    if os.name != "nt":
        return
    try:
        before = _explorer_windows()
    except Exception:
        before = {}
    subprocess.Popen(["explorer", str(folder)], creationflags=NO_WINDOW)

    def bring_front():
        import ctypes
        user32 = ctypes.windll.user32
        for _ in range(30):                     # 最多等 3 秒讓視窗出現
            time.sleep(0.1)
            try:
                wins = _explorer_windows()
            except Exception:
                return
            new = [h for h in wins if h not in before]
            # 已經開著同一個資料夾時 explorer 會沿用舊視窗；標題像「output - 檔案總管」
            same = [h for h, t in wins.items() if t == folder.name or t.startswith(folder.name + " - ")]
            target = (new or same or [None])[0]
            if target:
                bring_to_front(target)
                return
    threading.Thread(target=bring_front, daemon=True).start()


# 內建背景（tools/make_backgrounds.py 產生）：每張都有深色、淺色版本
BUILTIN_BG = [{"id": "wave", "name": "波的干涉"}, {"id": "contour", "name": "等高線"},
              {"id": "bloch", "name": "布洛赫球"}, {"id": "dusk", "name": "暮色"},
              {"id": "field", "name": "電偶極場線"}]
FOLDERS = {"output": OUTPUT, "images": BG_DIR, "setting": SETTING_DIR, "data": DATA, "agy": AGY_BRAIN}
OUTPUT_HINT = ("\n\n[輸出檔案] 如果使用者要你產生檔案（例如 md、txt、csv、程式碼），請直接寫檔存到 {dir}\\ 資料夾，"
               "檔名取有意義的名字（可以用中文），完成後告訴使用者檔名。不要存到其他地方。"
               "要產生 PDF 時，.typ 原始檔請存到 {dir}\\" + TYP_SRC + "\\ 資料夾（介面會把 PDF 編譯到 {dir}\\）。"
               "如果用生圖工具產生了圖片，不需要另外複製或搬移檔案（不要用指令），介面會自動取回並顯示。")

WORK_HINT = ("\n\n[Lumina Code] 這個工作階段的工作資料夾是 {dir}。工作守則在 .agents/rules/lumina.md（已載入），"
             "需要時再讀 lumina-plan、lumina-field-check 規則和 lumina-visual-verify 技能。")
SANDBOX_HINT = ("\n\n[沙盒] 終端機指令在沙盒裡跑：只能讀寫這次的工作資料夾和附件，不能連網，也連不到本機網站。"
                "查網頁用 web_read，裝 Python 套件用 venv_install，不用離開沙盒。"
                "真的要連網、開本機網站或用 Playwright，才把 run_command 的 BypassSandbox 設成 true，並在 toolSummary 用中文寫一句它會做什麼；使用者可能會先看過。")
RESEARCH_HINT = ("\n\n[查資料] 遇到下面這些情況，先用 search_web 上網查，"
                 "不要憑印象回答：可能已經過時的資訊（版本、價格、新聞、規定）、你不確定的事實、"
                 "外部網站或服務實際的樣子、函式庫或 API 的實際行為（特別是出錯時會怎樣）。"
                 "查到的內容在回答最後列出來源網址。一般知識、使用者自己提供的資料就不用查。"
                 "search_web 結果裡的 vertexaisearch.cloud.google.com/grounding-api-redirect/… 是 Google 的轉址連結："
                 "搜尋結果的摘要不夠、要確認原文時，把網址（轉址連結也可以）交給 lumina 的 web_read，不要自己執行 curl 或寫程式解析；"
                 "列來源時寫原始網站的網址和名稱，不要列這種轉址連結。"
                 "同一個問題查了 3～4 次還找不到時，就用已經查到的內容回答，並說明哪些部分沒查到、建議使用者去哪裡確認。")
FIELD_CHECK = ("\n【實地查證】先列出程式依賴的外部東西（網站、API、檔案系統、函式庫的關鍵操作），每一項都查證，"
               "不要憑印象：網站就用 web_read（raw 設 true）讀真實的頁面原始碼，看清楚結構和特殊項目（置頂／置底、廣告、已刪除、分頁）"
               "並存一份當測試範例；API 和函式庫就查官方文件，特別是「失敗時會怎樣」（檔案被占用、沒權限、逾時、限流）"
               "，必要時寫一小段程式實際試；把查到的結果和來源寫進 SPEC.md。")
STYLE_HINT = ("\n\n[排版] 回答用樸素的版面：標題、條列、表格、粗體就夠了。不要在標題、清單項目或句子裡放 emoji 或表情符號"
              "（像 🌟🎮🚀✅ 這類），也不要用它們當段落記號；需要標示狀態時用文字，例如【已驗證】、【注意】。"
              "使用者自己要求用 emoji 時才用。")
REDTEAM_TASK = ("[找碴] 另一段對話已經在這個工作資料夾寫好了程式。你是獨立的測試者，任務是**找出它在真實使用時會出錯的地方**，"
                "不是幫它修。\n\n使用者當初的需求：\n{request}\n\n{spec}")
REDTEAM_HINT = ("\n\n[找碴的做法]\n"
                "1. 先搞清楚程式該做到什麼（需求、SPEC.md、README、--help），以及怎麼執行它。可以讀程式碼找出入口和介面，"
                "但判斷對錯要以「需求」為準，不是以程式現在的寫法為準。\n"
                "2. 想清楚這個程式在真實世界會遇到什麼：使用者亂操作、邊界值、空的或超大的輸入、怪字元和中文路徑、"
                "外部資源出錯（檔案被占用、沒權限、網路逾時或回 429、磁碟滿）、重複執行、執行到一半中斷。"
                "再列出「不管輸入是什麼都應該成立的性質」，例如資料不會遺失、重新整理後還在、結果不重複、復原後和原本一樣。\n"
                "3. 把這些寫成可以自己跑完的測試，全部放在 redteam/ 資料夾（只能寫在這裡，不能改程式本身）："
                "用大量隨機輸入去打性質、模擬外部出錯（故障注入）、從頭到尾實際操作一遍（有畫面的用 run_capture 的 actions）。"
                "需要網站或服務時用本機的假伺服器，不要連真的網站。\n"
                "3.5 不要只靠推想：程式用到真實網站就用 web_read 讀真實的頁面（raw 設 true 看原始碼），用到函式庫的關鍵操作就查文件"
                "或實際試它出錯時會怎樣，照真實的樣子設計測試。\n"
                "4. 實際執行這些測試。對每個失敗，確認是程式的錯而不是測試寫錯（重跑、看輸出）。\n"
                "5. 最後寫 redteam/report.json："
                "{\"command\": \"重跑全部找碴測試的指令\", \"failures\": [{\"title\": \"一句話說問題\", "
                "\"steps\": \"怎麼重現\", \"expected\": \"應該怎樣\", \"actual\": \"實際怎樣\", \"test\": \"redteam/哪個檔\"}], "
                "\"passed\": [\"測過而且沒問題的項目\"]}。只放確認過的問題，不要猜。\n"
                "回答時用幾句話總結找到幾個問題、最嚴重的是什麼。")
REDTEAM_FIX = ("[找碴的結果] 另一個獨立的測試者用 redteam/ 裡的測試檢查了你的程式，找到下面這些問題。"
               "請逐一修好（修程式，不要改 redteam/ 裡的測試；如果你認為某個測試本身寫錯了，說明理由）。"
               "修完執行「{command}」確認全部通過，再把它加進驗收（acceptance_set 登記一個同時跑原本驗收和找碴測試的指令）。\n\n{failures}")
PLAN_HINT = ("\n\n[規劃模式] 使用者開了「先規劃」：這一輪只做規劃，**不要寫程式、不要執行指令**（介面也會擋）。\n"
             "1. 先想清楚使用者真正想要的成品是什麼樣子，用 design_review（phase=plan，選對 kind，有參考對象就填 reference）展開需求。\n"
             "1.5" + FIELD_CHECK + "\n"
             "2. 在工作資料夾寫 SPEC.md，包含：①目標與使用情境 ②功能清單（每項標示「使用者要求」或「補充」）"
             "③操作方式與畫面／介面 ④技術選擇與理由（優先用成熟的現成套件、引擎，不要自己從頭造輪子）"
             "⑤檔案結構 ⑥驗收標準：每一項都要能用程式或實際操作檢查，包含「不應該發生」的情況 ⑦這次不做的事。\n"
             "3. 回答時用幾句話摘要規格，最後列出需要使用者決定的問題（最多 5 個，每個附上你建議的選項）。"
             "使用者確認或修改後，下一輪才開始實作。")
PLAN_GO = ("照 SPEC.md 開始實作。先把「驗收標準」寫成驗收測試並用 acceptance_set 登記，再寫程式；"
           "做完用 design_review（phase=review）對照 SPEC.md 審查，缺的補齊。")
TOOLS_HINT = ("\n\n[內建工具] 這個介面提供 lumina 工具（pdf_info、pdf_find、pdf_text、pdf_page、pdf_thumbs、office_text、web_read 讀網頁；Code 區另有 run_capture、"
              "venv_create、venv_install、todo_write、acceptance_set、design_review、asset_import、mutation_check），用法寫在各工具的說明裡。"
              "讀 PDF 一律用 pdf_ 系列，讀 PowerPoint／Word／Excel 用 office_text，不要直接讀整本檔案、也不要自己寫程式解析；"
              "先看對話前文和附件裡有沒有需要的內容，有就不要重查。看不到這些工具時，可以改用終端機指令 "
              "lumina pdf-info \"檔案\"（pdf-find、pdf-text、pdf-page、pdf-thumbs 同理；Office 檔用 lumina office \"檔案\"）。")

# ---------- 桌面捷徑 ----------
SHORTCUT_NAME = "Lumina.lnk"
OLD_SHORTCUT = "Antigravity UI.lnk"         # v2.0.0 改名前的捷徑：啟動時換成新的


def desktop_dir():
    """真正的桌面位置（桌面被 OneDrive 接管時會在 OneDrive 裡）。"""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf)   # CSIDL_DESKTOPDIRECTORY
        if buf.value:
            return Path(buf.value)
    except Exception:
        pass
    return Path.home() / "Desktop"


UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Lumina"


def register_app(only_update=False):
    """登記到 Windows 的「已安裝的應用程式」，之後可以從那裡解除安裝。開發用的資料夾不登記。"""
    if os.name != "nt" or (ROOT / ".git").exists():
        return
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
            mine = winreg.QueryValueEx(k, "InstallLocation")[0] == str(ROOT)
    except OSError:
        mine = False
    if only_update and not mine:
        return
    run = f'powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{ROOT / "tools" / "uninstall.ps1"}"'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
        for name, v in (("DisplayName", "Lumina"), ("DisplayVersion", version.VERSION), ("Publisher", "NaizOuO"), ("DisplayIcon", str(STATIC / "icon.ico")),
                        ("InstallLocation", str(ROOT)), ("UninstallString", run), ("URLInfoAbout", "https://github.com/NaizOuO/Lumina")):
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, v)
        for name in ("NoModify", "NoRepair"):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, 1)


def create_shortcut():
    """在桌面和開始功能表建立「Lumina」捷徑。已存在就覆蓋（例如資料夾搬過）。不用 wscript：Windows 之後會拿掉 VBScript。"""
    script = ("$ws = New-Object -ComObject WScript.Shell; "
              "$m = [Environment]::GetFolderPath('Programs'); "
              "foreach ($l in @($env:AGUI_LNK) + $(if ($m) { Join-Path $m 'Lumina.lnk' })) { "
              "$s = $ws.CreateShortcut($l); "
              "$s.TargetPath = Join-Path $env:WINDIR 'System32\\WindowsPowerShell\\v1.0\\powershell.exe'; "
              "$s.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"' + $env:AGUI_START + '\"'; "
              "$s.WindowStyle = 7; "
              "$s.WorkingDirectory = $env:AGUI_DIR; "
              "$s.IconLocation = $env:AGUI_ICO + ',0'; "
              "$s.Description = 'Lumina'; "
              "$s.Save() }")
    lnk = desktop_dir() / SHORTCUT_NAME
    env = dict(os.environ, AGUI_LNK=str(lnk), AGUI_START=str(ROOT / "tools" / "start.ps1"),
               AGUI_DIR=str(ROOT), AGUI_ICO=str(STATIC / "icon.ico"))
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=NO_WINDOW, timeout=30)
    if r.returncode != 0 or not lnk.exists():
        raise RuntimeError((r.stderr or r.stdout or "未知的錯誤").strip()[:300])
    try:
        register_app()
    except OSError:
        pass                                       # 登記失敗只是少一個入口，Uninstall.cmd 還是能用
    return lnk


def needs_vbs(lnk):
    """這個捷徑是不是用 wscript 打開這個資料夾的 Lumina（v2.4.7 以前建的）。"""
    try:
        raw = lnk.read_bytes()
    except OSError:
        return False
    text = (raw.decode("utf-16-le", "ignore") + raw[1:].decode("utf-16-le", "ignore") + raw.decode("latin-1")).lower()
    return "wscript.exe" in text and str(ROOT).lower() in text


def migrate_shortcut():
    """桌面上的舊捷徑換成新的：改名前的「Antigravity UI」，和靠 VBScript 打開的。使用者沒建過捷徑就不動。"""
    old = desktop_dir() / OLD_SHORTCUT
    if not old.exists() and needs_vbs(desktop_dir() / SHORTCUT_NAME):
        try:
            create_shortcut()
        except Exception:
            pass
        return
    if old.exists():
        try:
            create_shortcut()
            old.unlink()
        except Exception:
            pass
SEARCH_HINT = "\n\n[請先用 search_web 上網搜尋最新資料再回答，並在最後列出參考來源網址。]"


LOCAL_PREFIX = "local:"
WEB_PREFIX = webgem.PREFIX           # Gemini 網頁版（副帳的額度），見 webgem.py、tools/web_backend.py
WEB = webgem.Hub(DATA / "web", f"http://{HOST}:{PORT}", ROOT / "web_ext")
WEB_RUN_TOKEN = secrets.token_urlsafe(32)      # 只給自己開的 web_backend.py：別的程式不能拿來送訊息
WEB.enabled = lambda: web_on()
WEB.multi = lambda: bool(load_settings().get("web_multi"))
WEB_ASKS = {}                        # 等使用者決定「換副帳／交給 Antigravity／先停」的卡片


def engine(model):
    m = str(model or "")
    return "web" if m.startswith(WEB_PREFIX) else "local" if m.startswith(LOCAL_PREFIX) else "agy"


def web_on():
    v = load_settings().get("web_on")
    return any(WEB.data["slots"]) if v is None else bool(v)


WEB_HINT = ("\n\n[檔案位置] {where}相對路徑從 {base} 算起。"
            "使用者要你產生檔案時，用 write 存到 {out}，檔名取有意義的名字，完成後告訴使用者檔名。你不能執行指令。")


def web_cmd(prompt, model, cwd, work_dir, cid, files, ref_dir=None):
    """Gemini 網頁版：改跑 tools/web_backend.py（輸出格式跟 agy 一樣）。"""
    tmp = DATA / "local_prompts"
    tmp.mkdir(parents=True, exist_ok=True)
    f = tmp / f"{uuid.uuid4().hex}.txt"
    f.write_text(prompt, encoding="utf-8")
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and py.with_name("python.exe").exists():
        py = py.with_name("python.exe")
    base = f"http://{HOST}:{PORT}"
    cmd = [str(py), str(ROOT / "tools" / "web_backend.py"), "--prompt-file", str(f), "--model", model[len(WEB_PREFIX):],
           "--cwd", str(cwd), "--save-dir", str(DATA / "web" / "conversations"), "--hook-url", base + "/api/permission/hook",
           "--api", base + "/api/web/run/", "--add-dir", str(UPLOADS), "--add-dir", str(OUTPUT)]
    for k, v in (("--add-dir", ref_dir), ("--work", work_dir), ("--conversation", cid)):
        if v:
            cmd += [k, str(v)]
    for x in files:
        cmd += ["--file", str(x)]
    return cmd, {**os.environ, "LUMINA_WEB_TOKEN": WEB_RUN_TOKEN, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}


def web_handover(old_id):
    """從網頁版換到別的模型：網頁版做到一半的過程（要過的檔案、回覆）存成附件讓它接著做。回傳檔案路徑或空字串。"""
    try:
        c = json.loads((DATA / "web" / "conversations" / f"{re.sub(r'[^0-9a-zA-Z-]', '', old_id)}.json").read_text(encoding="utf-8"))
        left = c.get("sending") or ({"text": c["pending_text"]} if c.get("pending") else None)
        log = c["log"] + ([["還沒得到回覆的一則", left["text"]]] if left else [])
    except (OSError, ValueError, KeyError):
        return ""
    if len(log) < 3 and not (left and len(log) > 1):                     # 只有一問一答：對話紀錄本身就夠了
        return ""
    f = UPLOADS / f"{datetime.now():%Y%m%d}" / f"web_{uuid.uuid4().hex[:6]}_前文.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n\n".join(f"【{w}】\n{t}" for w, t in log)[-400000:], encoding="utf-8")
    return str(f)


def web_run(path, d):
    """web_backend.py 的請求：現在用哪一格、送一則、撞上限時問使用者。"""
    cid, name = str(d.get("cid") or ""), str(d.get("model") or "")
    run = ACTIVE.get(cid)
    if path == "current":
        i = WEB.data["current"]
        if not web_on():
            return {"error": "網頁版在設定裡關掉了。要用請到 設定 → 帳號與模型 打開。"}
        if WEB.multi() and run:
            pin = run.get("account")
            try:
                got = WEB.claim(run["run_id"], name, str(d.get("email") or ""), pin - 1 if pin else None)
            except webgem.WebError as e:
                return {"error": str(e)}
            if got is None and pin:
                return {"error": f"副帳 {pin} 現在不能用（沒有登入、額度用完，或沒有這個模型）。"}
            i = i if got is None else got          # 一個都不能用：照舊往下走，會回報是用完還是要重新登入
        s = WEB.slot(i)
        if not s:
            return {"error": "還沒有登入副帳。請按左下角的帳號，先登入一個。"}
        return {"slot": i, "email": s["email"], "gone": WEB.chat_gone(d.get("url"))}
    if path == "send":
        def progress(t):
            if run:
                n = t[6:] if t.startswith("chars ") else ""
                run["emit"]({"event": "web_status", "slot": int(d["slot"]) + 1, "round": d.get("round"), "chars": int(n) if n.isdigit() else 0})
        if run:
            run["emit"]({"event": "web_status", "slot": int(d["slot"]) + 1, "round": d.get("round"), "chars": None})
        try:
            r = WEB.send(int(d["slot"]), str(d.get("text") or ""), d.get("files") or [], str(d.get("url") or ""), name, on_log=progress,
                         key=run["run_id"] if run else None)
            return {k: r.get(k) for k in ("markdown", "codes", "url", "model_changed", "warning")}
        except webgem.WebError as e:
            if e.kind == "consent":          # Google 要本人同意：把停在同意畫面的那個視窗叫出來，按完再重新回答
                WEB.show(int(d["slot"]))
                return {"kind": "consent", "error": f"Google 要你本人同意「{e}」。在跳出來的 Chrome 按「同意」，再回來按「↻ 重新回答」。圖片和影片要分別同意。"}
            return {"kind": e.kind, "error": str(e)}
        except (OSError, KeyError, ValueError) as e:
            return {"kind": "before", "error": f"{type(e).__name__}: {e}"}
    if path == "limit":
        i, nxt = int(d["slot"]), WEB.next_slot(name)
        if WEB.multi() and run and not run.get("account"):       # 使用者打開了多帳號：自動換下一個
            WEB.release(run["run_id"])
            try:
                got = WEB.claim(run["run_id"], name)
            except webgem.WebError:
                got = None
            if got is not None:
                run["emit"]({"event": "file_note", "text": f"副帳 {i + 1} 的額度用完了，改用副帳 {got + 1}"})
                return {"choice": "next", "message": ""}
        until = (WEB.slot(i) or {}).get("limited_until")
        when = f"{datetime.fromtimestamp(until):%m/%d %H:%M}" if until else "時間不明"
        msg = f"副帳 {i + 1} 的額度用完了（{when} 重設）。"
        if not run or run.get("job"):        # Claude 派的工作：沒有人在畫面前按，直接回報
            tip = f"可以請使用者在 Lumina 左下角按一下副帳 {nxt + 1}，再重新交辦。" if nxt is not None and not WEB.multi() else "其他副帳也沒有額度，可以改用 Antigravity 的模型。"
            return {"choice": "stop", "message": msg + tip}
        rid, nonce = uuid.uuid4().hex[:12], uuid.uuid4().hex
        a = WEB_ASKS[rid] = {"event": threading.Event(), "nonce": nonce, "choice": None, "run_id": run.get("run_id")}
        run["emit"]({"event": "web_limit", "id": rid, "nonce": nonce, "slot": i + 1, "until": until,
                     "next": None if nxt is None else nxt + 1, "message": msg})
        a["event"].wait(7000)
        WEB_ASKS.pop(rid, None)
        c = a["choice"] or "stop"
        if c == "next" and nxt is not None:
            WEB.use(nxt)
        return {"choice": c, "message": msg + ("已交給 Antigravity 接手。" if c == "agy" else "說「繼續」就會接著做。")}
    return {"error": "unknown"}


def web_post(path, d, main_email=lambda: agy_account() or ""):
    """介面按的：登入、重新讀取、換一格、移除。"""
    i = int(d.get("slot") or 0) - 1
    if path == "login" and i < 0:            # 新增副帳：放進第一個空位
        i = next((k for k in range(webgem.SLOTS) if not WEB.slot(k)), -1)
        if i < 0:
            return {"ok": False, "message": f"最多 {webgem.SLOTS + 1} 個帳號（主帳加 {webgem.SLOTS} 個副帳）。先移除一個再新增。"}
    if not web_on() and path != "remove":
        return {"ok": False, "message": "網頁版在設定裡關掉了"}
    if path == "forget":                     # 現在就刪：不等 3 天，但十分鐘內用過的先留著
        if d.get("retry"):                   # 使用者自己按的：之前放棄的也再試一次
            WEB.retry_stuck()
        r = WEB.forget(days=600 / 86400, limit=int(d.get("limit") or webgem.FORGET_ONCE))
        return {"ok": not (r["failed"] and not r["deleted"]), "message": r.get("error") or "", **r}
    if path == "login":
        WEB.write_config()
        WEB.login = i if 0 <= i < webgem.SLOTS else None
        if d.get("setup"):                   # 第一次：先打開擴充功能頁，使用者照著步驟裝
            WEB.open_chrome("chrome://extensions")
        else:
            WEB.open_chrome("https://accounts.google.com/AddSession?continue=" + quote("https://gemini.google.com/app", safe=""))
        return {"ok": True}
    if path == "scan":
        r = WEB.scan(main_email(), WEB.login)
        for k in r["added"]:                 # 新登入的：順便讀用量和模型
            try:
                WEB.refresh(k)
            except webgem.WebError as e:
                r["note"] = str(e)
        WEB.login = None
        return {"ok": True, **r}
    if path == "refresh":
        WEB.refresh(i)
        return {"ok": True}
    if path == "use":
        WEB.use(i)
        return {"ok": True}
    if path == "remove":
        WEB.remove(i)
        return {"ok": True}
    if path == "open":
        s = WEB.slot(i)
        WEB.open_chrome(WEB.url(s) if s else webgem.HOME)
        return {"ok": True}
    if path == "choice":
        a = WEB_ASKS.get(str(d.get("id")))
        if not a or d.get("nonce") != a["nonce"] or a["choice"]:
            return {"ok": False, "message": "這張卡片已經處理過了"}
        a["choice"] = d.get("choice") if d.get("choice") in ("next", "agy", "stop") else "stop"
        a["event"].set()
        return {"ok": True}
    return {"ok": False, "message": "unknown"}


VOICE = {"proc": None, "port": None, "used": 0.0}
VOICE_IDLE = 120                 # 閒置這麼久就關掉辨識程式，把顯示卡記憶體還給其他程式（例如本地模型）
VOICE_LOCK = threading.Lock()
VOICE_PROMPT = "以下是繁體中文的句子，可能夾雜英文。"


def voice_server():
    """whisper.cpp 的辨識伺服器：第一次用時啟動，之後常駐（模型只載入一次）。做法參考 Naiz Studio 的即時字幕。"""
    if VOICE["proc"] is not None and VOICE["proc"].poll() is None:
        return VOICE["port"]
    base = components.folder("voice")
    info = json.loads((base / "voice.json").read_text(encoding="utf-8"))
    import socket
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    threads = max(1, min(8, (os.cpu_count() or 4) - 2))
    args = [str(base / info["server"]), "-m", info["model"], "--host", "127.0.0.1", "--port", str(port),
            "-l", load_settings().get("lang") or "zh", "-nt", "-t", str(threads)] + ([] if info.get("gpu") else ["-ac", "768"])
    pidf = base / ".pid"                          # 上次 Lumina 被直接關掉時留下的辨識程式：先結束，不要佔著顯示卡
    try:
        pid = str(int(pidf.read_text().strip()))
        seen = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                              text=True, creationflags=NO_WINDOW).stdout
        if "whisper-server.exe" in seen.lower():       # PID 可能已經被別的程式重複使用：確認是辨識程式才結束
            subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True, creationflags=NO_WINDOW)
    except (OSError, ValueError):
        pass
    # 模型用「工作目錄＋純英文檔名」傳：whisper.cpp 開不了含中文的路徑
    VOICE["proc"] = subprocess.Popen(args, cwd=str(base), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    VOICE["port"] = port
    pidf.write_text(str(VOICE["proc"].pid))
    end = time.time() + 120
    while time.time() < end:
        if VOICE["proc"].poll() is not None:
            raise RuntimeError("語音辨識程式無法啟動（可能是顯示卡記憶體不夠）")
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1)
            return port
        except OSError:
            time.sleep(0.2)
    raise RuntimeError("語音辨識程式載入太久")


def transcribe(pcm16):
    """16 kHz 單聲道 16-bit PCM → 文字。"""
    import io
    import wave
    with VOICE_LOCK:
        port = voice_server()
        VOICE["used"] = time.time()
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm16[-30 * 32000:])
        bd = uuid.uuid4().hex
        body = (f"--{bd}\r\nContent-Disposition: form-data; name=\"prompt\"\r\n\r\n{VOICE_PROMPT if ui_lang() is LANGS['zh'] else ''}\r\n"
                f"--{bd}\r\nContent-Disposition: form-data; name=\"temperature\"\r\n\r\n0.0\r\n"
                f"--{bd}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.wav\"\r\n"
                "Content-Type: audio/wav\r\n\r\n").encode() + buf.getvalue() + f"\r\n--{bd}--\r\n".encode()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/inference", body,
                                     {"Content-Type": f"multipart/form-data; boundary={bd}"})
        with urllib.request.urlopen(req, timeout=60) as r:
            text = json.loads(r.read()).get("text", "")
    if load_settings().get("lang") in ("en", "ja"):
        return re.sub(r"\s*\n\s*", " ", text).strip()
    text = to_traditional(re.sub(r"\s*\n\s*", "", text).strip())
    text = re.sub(r"(?<=[一-鿿]),\s*", "，", text)          # 中文之間的半形標點換成全形
    text = re.sub(r"(?<=[一-鿿])\?", "？", re.sub(r"(?<=[一-鿿])!", "！", text))
    return "" if text.strip("。，,.! ") == "" or text in ("謝謝觀看", "謝謝大家", "字幕由Amara.org社區提供") else text


OPENCC = {}


def to_traditional(text):
    """辨識結果有時混簡體：用 OpenCC 轉台灣繁體（只轉字形）。"""
    if "cc" not in OPENCC:
        py = components.folder("voice") / "py"
        try:
            if str(py) not in sys.path:
                sys.path.insert(0, str(py))
            from opencc import OpenCC
            OPENCC["cc"] = OpenCC("s2tw")       # 只轉字，不換詞（s2twp 會把「文件」換成「檔案」）
        except Exception:
            OPENCC["cc"] = None
    return OPENCC["cc"].convert(text) if OPENCC["cc"] else text


def voice_reaper():
    while True:
        time.sleep(15)
        with VOICE_LOCK:
            p = VOICE["proc"]
            if p is not None and p.poll() is None and time.time() - VOICE["used"] > VOICE_IDLE:
                p.kill()
                VOICE["proc"] = None


threading.Thread(target=voice_reaper, daemon=True).start()


def warm_voice():
    try:
        with VOICE_LOCK:
            voice_server()
            VOICE["used"] = time.time()
    except Exception:
        pass                           # 真的要辨識時會再試一次，錯誤在那時候回報


def stop_voice():
    if VOICE["proc"] is not None and VOICE["proc"].poll() is None:
        VOICE["proc"].kill()


atexit.register(stop_voice)


def local_group(url):
    return "LM Studio" if ":1234" in url else "Ollama" if ":11434" in url else "本地模型"


LOCAL_UP = [False]                   # 上次問的時候，本地模型的伺服器有沒有開著


def local_models():
    """本地模型 → 模型選單的項目（id 開頭是 local:）。先問本地伺服器有哪些模型（跟 LM Studio、opencode 一樣自動列出），
    伺服器沒開就用設定裡手動填的名稱。"""
    s = load_settings()
    url = (s.get("local_url") or "http://localhost:11434/v1").rstrip("/")
    names = []
    try:
        with urllib.request.urlopen(url + "/models", timeout=1.5) as r:
            names = [m["id"] for m in json.loads(r.read()).get("data", []) if isinstance(m, dict) and m.get("id")
                     and "embed" not in m["id"].lower()]
        LOCAL_UP[0] = bool(names)
    except Exception:
        LOCAL_UP[0] = False
    if not names:
        names = [n.strip() for n in str(s.get("local_models") or "").replace("，", ",").split(",") if n.strip()]
    group = local_group(url)
    return [{"id": LOCAL_PREFIX + n, "name": n, "group": group} for n in names]


def local_cmd(prompt, model, cwd, work_dir, cid, ref_dir=None):
    """本地模型：改跑 tools/local_backend.py（輸出格式跟 agy 一樣）。prompt 很長，寫進檔案再傳路徑。"""
    tmp = DATA / "local_prompts"
    tmp.mkdir(parents=True, exist_ok=True)
    f = tmp / f"{uuid.uuid4().hex}.txt"
    f.write_text(prompt, encoding="utf-8")
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and py.with_name("python.exe").exists():
        py = py.with_name("python.exe")
    cmd = [str(py), str(ROOT / "tools" / "local_backend.py"), "--prompt-file", str(f),
           "--model", model[len(LOCAL_PREFIX):], "--base-url", load_settings().get("local_url") or "http://localhost:11434/v1",
           "--cwd", str(cwd), "--save-dir", str(DATA / "local_conversations"),
           "--hook-url", f"http://{HOST}:{PORT}/api/permission/hook", "--stop-url", f"http://{HOST}:{PORT}/api/stop/hook",
           "--add-dir", str(UPLOADS), "--add-dir", str(OUTPUT)] + (["--add-dir", ref_dir] if ref_dir else [])
    if work_dir:
        cmd += ["--work", str(work_dir)]
    if cid:
        cmd += ["--conversation", cid]
    env = {**os.environ, "PYTHONPATH": str(components.folder("agsdk")), "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    return cmd, env


SETTINGS_LOCK = threading.RLock()


def save_settings(new):
    """改幾項設定，回傳改完的整份。先寫暫存檔再換名：寫到一半被別人讀到的話，會被當成壞掉而變回預設值。"""
    with SETTINGS_LOCK:
        s = {**load_settings(), **new}
        tmp = SETTINGS.with_name(f"config.{uuid.uuid4().hex[:6]}.tmp")
        tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
        for i in range(20):
            try:
                os.replace(tmp, SETTINGS)
                return s
            except PermissionError:                # 剛好有人在讀
                time.sleep(0.03 * (i + 1))
        tmp.unlink(missing_ok=True)
        raise OSError("設定檔正在被別的程式使用，沒有存到。")


def load_settings():
    try:
        # utf-8-sig：使用者用記事本編輯過的檔案開頭可能有 BOM
        with SETTINGS_LOCK:                    # 正在存的時候等一下，不要和換檔撞在一起
            text = SETTINGS.read_text(encoding="utf-8-sig")
        s = {**DEFAULT_SETTINGS, **json.loads(text)}
    except (OSError, ValueError):
        return dict(DEFAULT_SETTINGS)
    if s.get("default_model"):           # 預設模型已下架：改成替代模型（用已經抓到的清單，不在這裡呼叫 agy）
        s["default_model"] = replacement_model(s["default_model"], available_ids(fetch=False))
    return s


def ui_lang():
    return LANGS.get(load_settings().get("lang"), LANGS["zh"])


USAGE_CACHE = DATA / "usage_cache.json"     # 上次查到的用量：開頁面時先顯示，背景查到新的再換掉


def get_usage():
    out = subprocess.run([agy_exe(), "-p", "/usage", "--output-format", "json"], cwd=WORK,
                         capture_output=True, text=True, encoding="utf-8", errors="replace",
                         creationflags=NO_WINDOW, timeout=60).stdout
    data = json.loads(out)
    return (data.get("command") or {}).get("data") or {}

NO_WINDOW = 0x08000000 if os.name == "nt" else 0   # CREATE_NO_WINDOW：不跳出黑色視窗
# agy 執行時若「上次檢查更新」超過 15 分鐘，會另外開一個脫離的「--bg-updater」背景程式，
# 它會自己跳出主控台視窗（畫面閃一下；AGY_CLI_DISABLE_AUTO_UPDATE 實測無效）。
# 所以每次啟動 agy 前先把檢查時間更新成現在（agy 只看這個檔案的修改時間），
# 改由 agy_self_update() 定期在背景隱藏執行 `agy update`。
AGY_LAST_CHECK = Path.home() / ".gemini" / "antigravity-cli" / "last_check.timestamp"
AGY_UPDATE_EVERY = 6 * 3600


def quiet_agy_updater():
    try:
        if not AGY_LAST_CHECK.parent.is_dir():           # 沒有裝 agy 的電腦：不要在使用者資料夾裡多建東西
            return
        AGY_LAST_CHECK.touch()
        os.utime(AGY_LAST_CHECK)
    except OSError:
        pass


# ---------- Antigravity 帳號：只用官方的 agy login／logout，Lumina 不碰密碼、不讀也不存憑證 ----------
LOGIN = {"phase": "idle", "message": ""}        # idle／waiting（等使用者在瀏覽器登入）／failed
LOGIN_WAIT = 300


def agy_account():
    """目前登入的帳號（信箱）；沒登入回傳空字串，查不到回傳 None。"""
    try:
        r = subprocess.run([agy_exe(), "login", "--status"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=25)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"[\w.+-]+@[\w.-]+\w", r.stdout + r.stderr)
    return "" if r.returncode else (m.group(0) if m else "（已登入）")


def switch_account():
    """登出後打開官方的登入頁。登入由使用者在瀏覽器完成；超過時間就停止，畫面會請使用者再按一次。回傳錯誤訊息或空字串。"""
    with RUNS_LOCK:
        if any(p.poll() is None for p in RUNS.values()) or _busy_ids():
            return "還有回答或工作在進行，等它結束再換帳號。"
        if LOGIN["phase"] == "waiting":
            return "登入頁已經打開了，請到瀏覽器完成登入。"
        LOGIN.update(phase="waiting", message="")

    def go():
        try:
            if agy_account():
                subprocess.run([agy_exe(), "logout"], capture_output=True, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=30)
            subprocess.run([agy_exe(), "login"], capture_output=True, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=LOGIN_WAIT)
            who = agy_account()
            LOGIN.update(phase="idle" if who else "failed", message="" if who else "沒有完成登入。請再按一次，或在終端機執行 agy login。")
        except subprocess.TimeoutExpired:
            LOGIN.update(phase="failed", message=f"等了 {LOGIN_WAIT // 60} 分鐘沒有完成登入。目前是登出狀態，請再按一次。")
        except OSError as e:
            LOGIN.update(phase="failed", message=f"無法執行 agy：{e}")
        MODELS_CACHE.update(data=None)                    # 每個帳號能用的模型和額度不同：下次重新取得
        USAGE_CACHE.unlink(missing_ok=True)
    threading.Thread(target=go, daemon=True).start()
    return ""


def agy_version():
    try:
        out = subprocess.run([agy_exe(), "--version"], capture_output=True, text=True, encoding="utf-8",
                             errors="replace", creationflags=NO_WINDOW, timeout=20).stdout.strip()
        return (out.splitlines() or [""])[-1].strip()
    except Exception:
        return ""


AGY_UPDATING = threading.Lock()


def agy_update_now():
    """手動更新 agy：回傳更新前後的版本，有新版就附上新版的更新說明。"""
    if not AGY_UPDATING.acquire(blocking=False):
        return {"ok": False, "message": "已經在更新了，稍等一下"}
    try:
        before = agy_version()
        r = subprocess.run([agy_exe(), "update"], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=NO_WINDOW, timeout=600)
        after = agy_version()
        notes = ""
        if after and after != before:
            log = subprocess.run([agy_exe(), "changelog"], capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", creationflags=NO_WINDOW, timeout=30).stdout
            notes = log.split(chr(10) + (before or "?") + ":")[0].strip()[:6000]
            MODELS_CACHE.update(t=0, data=None)          # 新版可能有新模型
        ok = r.returncode == 0 or after != before
        return {"ok": ok, "before": before, "after": after, "updated": bool(after and after != before), "notes": notes,
                "message": "" if ok else ((r.stderr or r.stdout).strip()[-400:] or "更新失敗")}
    finally:
        AGY_UPDATING.release()


def agy_self_update():
    while True:
        try:
            subprocess.run([agy_exe(), "update"], capture_output=True, creationflags=NO_WINDOW, timeout=600)
        except Exception:
            pass
        time.sleep(AGY_UPDATE_EVERY)
MAX_ARG = 24000                                   # Windows 命令列長度保守上限

_KILL_JOB = None


def die_with_me(proc):
    """讓這個子程序跟著伺服器一起結束（Windows Job Object）。不然伺服器被關掉或更新重啟時，agy 會留在背景繼續跑、繼續用額度。"""
    global _KILL_JOB
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        if _KILL_JOB is None:
            info = (ctypes.c_byte * 144)()                    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION（64 位元）
            ctypes.c_uint32.from_buffer(info, 16).value = 0x2000      # LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            job = k.CreateJobObjectW(None, None)
            if not job or not k.SetInformationJobObject(job, 9, ctypes.byref(info), 144):
                return
            _KILL_JOB = job                                   # 不關閉：伺服器結束時 Windows 會關，裡面的程序就一起結束
        k.AssignProcessToJobObject(_KILL_JOB, int(proc._handle))
    except Exception:
        pass                                                  # 做不到就跟以前一樣，不影響回答


RUNS = {}            # run_id -> Popen
RUNS_LOCK = threading.Lock()
STOPPED = set()      # 使用者按了停止的 run_id（自動重試時就不再重試）
MODEL_RETRIES = 5    # 模型被 agy 判定「不存在」時自動重試的次數
MODELS_CACHE = {"t": 0, "data": None}


def agy_exe():
    """agy 執行檔路徑。每次要啟動 agy 都會呼叫這裡，順便擋掉會跳視窗的背景更新。"""
    import shutil
    quiet_agy_updater()
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin" / "agy.exe"
    if local.exists():
        return str(local)
    return shutil.which("agy") or "agy"


AGY_MISSING = "這台電腦還沒有安裝 Antigravity。按左上角的圖標回首頁就能安裝，或改用別的模型。"
AGY_INSTALL = "https://antigravity.google/cli/install.ps1"      # 官方的安裝指令，和文件上寫的一樣


def spare_model(deep=False):
    """沒有 Antigravity 的電腦，沒指定模型時用什麼：網頁版，再來是開著的本地模型。"""
    ms = [m["id"] for m in WEB.models()]
    want = ("neon", "-high") if deep else ("helium", "-high")
    return next((i for i in ms if want[0] in i and i.endswith(want[1])), None) or (ms[0] if ms else None) or \
        next((m["id"] for m in local_models() if LOCAL_UP[0]), None)


def ready_state():
    """有哪些來源可以用，給首頁的開始畫面看。"""
    who = agy_account() if agy_installed() else None
    st = WEB.state()
    local_models()
    return {"agy": "missing" if not agy_installed() else "signed_out" if who == "" else "ok",
            "web": bool(st["on"] and any(not s.get("empty") and s["state"] == "ok" for s in st["slots"])), "local": LOCAL_UP[0]}


def install_agy():
    """開一個看得見的視窗跑官方的安裝指令，裝完接著登入。"""
    cmd = f"irm {AGY_INSTALL} | iex; & (Join-Path $env:LOCALAPPDATA 'agy\\bin\\agy.exe') login"
    subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd], cwd=str(Path.home()), creationflags=0x00000010)


def agy_installed():
    import shutil
    return Path(agy_exe()).exists() or shutil.which("agy") is not None


def list_models(refresh=False):
    # agy 自動更新後可用模型可能會變（例如 Gemini 3.1 Pro 被拿掉），所以快取只留 2 分鐘，開頁面時也會強制重抓
    if not refresh and MODELS_CACHE["data"] and time.time() - MODELS_CACHE["t"] < 120:
        return MODELS_CACHE["data"]
    out = subprocess.run([agy_exe(), "models"], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
                         timeout=60).stdout
    models = []
    for line in out.splitlines():
        if "\t" in line:
            mid, name = line.split("\t", 1)
            models.append({"id": mid.strip(), "name": name.strip()})
    # 只提供 agy 官方清單裡的模型（Gemini 3.1 Pro 已被 Google 從一般方案移除，不再補回）
    if models:
        MODELS_CACHE.update(t=time.time(), data=models)
        try:
            MODELS_LAST.write_text(json.dumps(models, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    return models


MODELS_LAST = DATA / "models_last.json"     # 上次成功取得的清單：Google 暫時連不上時沿用，介面才知道用的是哪個模型


def last_models():
    try:
        return json.loads(MODELS_LAST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


# 背景小工作（取標題、整理記憶、壓縮、預測下一句）用便宜快速的模型。不寫死模型 ID：
# 2026/12 Gemini 3.8 Flash 下架時，寫死的 ID 讓這些功能全部失效。改成每次從 agy 的清單挑：
# Flash 系列優先；沒有 Flash 時用 Hydrogen（Orchestrator 把執行交給它，是目前的快速層）；再不行就任一個 Gemini。
FAST_HINTS = ("flash", "hydrogen")


def fast_model(level="high", ids=None):
    ids = ids if ids is not None else (available_ids() or [m["id"] for m in last_models()])
    gem = [i for i in ids if i.startswith("gemini") and "orchestrator" not in i]
    for hint in FAST_HINTS:
        c = [i for i in gem if hint in i]
        if c:
            c.sort(key=lambda i: (i.endswith("-" + level), _model_version(i)), reverse=True)
            return c[0]
    c = [i for i in gem if i.endswith("-" + level)] or gem
    return c[0] if c else None


def deep_model(ids=None):
    """範本寫「模型: 深入」時用的：清單裡第一個不是快速層的 Gemini（Google 把主力模型排在前面），強度 high。"""
    ids = ids if ids is not None else (available_ids() or [m["id"] for m in last_models()])
    slow = [i for i in ids if i.startswith("gemini") and "orchestrator" not in i and not any(h in i for h in FAST_HINTS)]
    return next((i for i in slow if i.endswith("-high")), None) or (slow[0] if slow else fast_model("high", ids))


def _model_version(mid):
    return [int(n) for n in re.findall(r"\d+", mid)]


def replacement_model(mid, ids):
    """模型被下架時的替代：同系列最新版優先（Opus → 較新的 Opus → Sonnet），其次 Gemini Flash。
    例如 11/2 Claude 4.6 下架後，claude-opus-4-6-thinking 會換成清單裡的 claude-opus-5-5-…。"""
    if not mid or mid in ids or engine(mid) != "agy":        # 本地模型、網頁版不在 agy 的清單裡，不算下架
        return mid
    if not ids:
        return mid
    level = (re.search(r"-(low|medium|xhigh|high|max)$", mid) or [None, "high"])[1]
    order = {"claude-opus": ["claude-opus", "claude-sonnet"],
             "claude-sonnet": ["claude-sonnet", "claude-opus"]}
    for prefix in next((v for k, v in order.items() if mid.startswith(k)), []) + ["gemini"]:
        same = [i for i in ids if i.startswith(prefix) and "orchestrator" not in i]
        if prefix == "gemini":           # Gemini：優先快速層（Flash／Hydrogen）、同樣的思考強度
            same.sort(key=lambda i: (any(h in i for h in FAST_HINTS), i.endswith("-" + level), _model_version(i)),
                      reverse=True)
        else:                            # Claude：最新版、有 thinking 的優先
            same.sort(key=lambda i: (_model_version(i), "thinking" in i), reverse=True)
        if same:
            return same[0]
    return ids[0]


def available_ids(fetch=True):
    try:
        data = (list_models() if fetch else None) or MODELS_CACHE["data"] or []
    except (OSError, subprocess.SubprocessError):
        data = MODELS_CACHE["data"] or []
    return [m["id"] for m in data]


def forget_model(mid):
    MODELS_CACHE.update(t=0, data=None)


def safe_name(name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip() or "file"
    return name[-120:]


def inside(path, base):
    try:
        Path(path).resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def human_size(n):
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


# ---------- 專案 ----------
# ---------- Lumina Code：工作區（綁定一個資料夾），和對話區的「專案」完全分開 ----------
CODE = DATA / "code"                 # code/<id>/workspace.json；這個資料夾也是 agy 的工作目錄（放 .agents 的 hooks 與 skills）
CODE.mkdir(parents=True, exist_ok=True)
LUMINA_MD = "LUMINA.md"
LUMINA_MAX = 6000
LUMINA_TEMPLATE = """# {name}

## 這個專案在做什麼
（一兩句說明）

## 怎麼編譯、執行、測試
（例如：g++ main.cpp -o main.exe，然後執行 .\\main.exe）

## 慣例與注意事項
- （命名、檔案放哪裡、使用者的偏好）
"""
LUMINA_HINT = ("\n\n[LUMINA.md：這個資料夾的專案說明] 以下是 {path} 的內容，由使用者和 AI 共同維護，"
               "記錄這個專案的目的、編譯與執行方式、慣例。和使用者現在說的衝突時以使用者為準。\n"
               "如果這次學到之後每次都需要知道的事（例如新的編譯方式、使用者明確要求的慣例），"
               "請直接簡短更新這個檔案（保持條列、精簡，不要寫這次的過程或程式碼）。\n\n{content}")


def code_dir(wid):
    return CODE / re.sub(r"[^0-9a-f]", "", wid or "")


def load_ws(wid):
    if not wid:
        return None
    try:
        return json.loads((code_dir(wid) / "workspace.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_ws(ws):
    d = code_dir(ws["id"])
    d.mkdir(parents=True, exist_ok=True)
    (d / "workspace.json").write_text(json.dumps(ws, ensure_ascii=False, indent=1), encoding="utf-8")


def list_ws():
    out = []
    for f in CODE.glob("*/workspace.json"):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return sorted(out, key=lambda w: w.get("created") or 0)


def ws_dir(ws):
    """工作區綁定的資料夾還在就回傳路徑字串。"""
    d = Path((ws or {}).get("work_dir") or "")
    return str(d.resolve()) if d.is_absolute() and d.is_dir() else None


TOOL_VERSIONS = {}           # 編譯器版本很少變：查一次就記住


def _tool_version(cmd):
    if cmd not in TOOL_VERSIONS:
        import shutil
        exe = shutil.which(cmd)
        ver = ""
        if exe:
            try:
                out = subprocess.run([exe, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                                     creationflags=NO_WINDOW, timeout=10)
                ver = ((out.stdout or out.stderr).strip().splitlines() or [""])[0][:80]
            except Exception:
                ver = "（有安裝）"
        TOOL_VERSIONS[cmd] = ver
    return TOOL_VERSIONS[cmd]


def env_block(ws):
    """Code 區新工作階段開頭附上的環境資訊（參考 Claude Code）：模型不用自己一項項去查版本、套件、字型、檔案。"""
    import platform
    d = Path(ws_dir(ws) or "")
    lines = [f"- 作業系統：Windows {platform.release()}；run_command 執行的是 PowerShell（用 PowerShell 語法，不是 bash）",
             f"- 工作資料夾：{d}"]
    venv = d / ".venv"
    if (venv / "Scripts" / "python.exe").exists():
        site = venv / "Lib" / "site-packages"
        pkgs = sorted({p.name.split("-")[0] for p in site.glob("*.dist-info")}) if site.is_dir() else []
        lines.append(f"- Python 虛擬環境：已有 .venv（執行用 .venv\\Scripts\\python）；已安裝：{', '.join(pkgs[:40]) or '（沒有其他套件）'}")
    else:
        lines.append(f"- Python：{platform.python_version()}；還沒有 .venv（要裝套件時先用 venv_create）")
    if sys.version_info >= (3, 14):
        lines.append("- 注意：這台電腦的 Python 很新，pygame 還沒有對應版本，要用 pygame-ce（相容的版本，程式裡一樣 import pygame）")
    tools = [f"{c}（{v}）" for c in ("g++", "gcc", "node", "java", "git") if (v := _tool_version(c))]
    lines.append("- 可用的工具：" + ("、".join(tools) if tools else "沒有偵測到編譯器"))
    fonts = [f for f in (r"C:\Windows\Fonts\msjh.ttc", r"C:\Windows\Fonts\mingliu.ttc") if Path(f).exists()]
    if fonts:
        lines.append(f"- 中文字型：{'、'.join(fonts)}（程式要顯示中文時直接用這個路徑）")
    try:
        items = sorted(p for p in d.iterdir() if p.name not in (".venv", "__pycache__", ".git"))
        shown = [f"{p.name}/" if p.is_dir() else f"{p.name}（{p.stat().st_size // 1024 + 1} KB）" for p in items[:40]]
        lines.append("- 資料夾裡的檔案：" + ("、".join(shown) if shown else "（空的，新專案）")
                     + ("……" if len(items) > 40 else ""))
    except OSError:
        pass
    return "\n\n[環境資訊] 以下是目前的環境，已經確認過，不需要再用指令查詢：\n" + "\n".join(lines)


def lumina_memory(ws):
    """LUMINA.md 的內容（由 Lumina 自己放進新工作階段的開頭，不靠各模型各自找 GEMINI.md／CLAUDE.md，換模型也一樣）。"""
    d = ws_dir(ws)
    if not d:
        return ""
    try:
        return (Path(d) / LUMINA_MD).read_text(encoding="utf-8", errors="replace").strip()[:LUMINA_MAX]
    except OSError:
        return ""


def migrate_work_projects():
    """v2.0.x 的「工作模式專案」改成 Code 區的工作資料夾；專案本身變回一般專案（對話紀錄留在專案裡）。"""
    for f in PROJECTS.glob("*/project.json"):
        try:
            pr = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if pr.get("mode") != "work":
            continue
        wd = pr.get("work_dir") or ""
        if wd and not check_work_dir(wd) and not any(w.get("work_dir") == str(Path(wd).resolve()) for w in list_ws()):
            w = {"id": uuid.uuid4().hex[:12], "name": Path(wd).name or wd, "work_dir": str(Path(wd).resolve()),
                 "created": time.time()}
            save_ws(w)
        pr.pop("mode", None)
        pr.pop("work_dir", None)
        f.write_text(json.dumps(pr, ensure_ascii=False, indent=1), encoding="utf-8")


def work_folder(pr):
    """專案是工作模式且綁定的資料夾還在：回傳路徑字串；否則 None（對話模式）。"""
    if not pr or pr.get("mode") != "work":
        return None
    d = Path(pr.get("work_dir") or "")
    return str(d.resolve()) if d.is_absolute() and d.is_dir() else None


def check_work_dir(path):
    """綁定前檢查：不能是磁碟根目錄、使用者資料夾本身、系統資料夾或這個介面自己。回傳錯誤訊息或空字串。"""
    try:
        d = Path(path).resolve()
    except (OSError, ValueError):
        return "路徑格式不對"
    if not d.is_dir():
        return "找不到這個資料夾"
    home = Path.home().resolve()
    bad = [Path(d.anchor), home, home / "Desktop", home / "Documents", home / "Downloads"]
    if d in bad or len(d.parts) <= 2:
        return "範圍太大：請選一個專案自己的資料夾（不要選整個磁碟、桌面、文件或下載）"
    low = str(d).lower()
    if any(k in low for k in (r"\windows", r"\program files", r"\programdata", r"\appdata")):
        return "不能選系統或程式的資料夾"
    if d == ROOT or ROOT in d.parents or d in ROOT.parents:
        return "不能選這個介面自己的資料夾"
    return ""


TEXT_EXTS = {".cpp", ".c", ".h", ".hpp", ".cc", ".py", ".js", ".ts", ".java", ".cs", ".go", ".rs", ".md", ".txt", ".csv",
             ".json", ".yaml", ".yml", ".toml", ".ini", ".typ", ".tex", ".bat", ".ps1", ".sh", ".log", ".m", ".r"}


def proj_dir(pid):
    return PROJECTS / re.sub(r"[^0-9a-f]", "", pid or "")


def open_ws(path):
    """工作資料夾 → 工作區（已經有就沿用）。路徑要先用 check_work_dir 檢查過。"""
    wd = str(Path(path).resolve())
    same = next((w for w in list_ws() if w.get("work_dir") == wd), None)
    if same:
        return same
    w = {"id": uuid.uuid4().hex[:12], "name": Path(wd).name or wd, "work_dir": wd, "created": time.time()}
    save_ws(w)
    sync_skills(code_dir(w["id"]))
    return w


def load_project(pid):
    p = proj_dir(pid) / "project.json"
    if not pid or not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def save_project(proj):
    d = proj_dir(proj["id"])
    (d / "files").mkdir(parents=True, exist_ok=True)
    (d / "project.json").write_text(json.dumps(proj, ensure_ascii=False, indent=1), encoding="utf-8")


def project_files(pid):
    d = proj_dir(pid) / "files"
    if not d.exists():
        return []
    fs = [f for f in d.iterdir() if f.is_file()]
    fs.sort(key=lambda f: f.stat().st_mtime)
    return [{"name": f.name, "path": str(f), "size": f.stat().st_size, "size_text": human_size(f.stat().st_size)} for f in fs]


CROSS_CHECK_MIN = 0.4       # 5 小時額度剩不到四成時，不要求模型多花力氣回頭查證


def quota_left():
    """Gemini 5 小時額度剩下的比例（用畫面上次取得的數值，不另外去問）；不知道就回傳 None。"""
    w = main_quota().get("5h")
    return w["left"] / 100 if w else None


def main_quota():
    try:
        return quota.main_windows(json.loads(USAGE_CACHE.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def quota_note(model):
    """派工時主帳已經低於使用者設的提醒線：跟派工的助手說一聲（不擋）。"""
    left, which = quota.lowest(main_quota())
    th = int(load_settings().get("quota_warn") or 0)
    if engine(model) != "agy" or str(model or "").startswith("claude") or left is None or left >= th:
        return ""
    return f"主帳的{'每週' if which == 'weekly' else ' 5 小時'}額度只剩 {left}%。後面還有工作要派的話，先看 lumina_accounts 再決定派去哪裡。"


def project_block(proj, cid=None):
    files = project_files(proj["id"])
    if not files:
        block = f"\n\n[專案] 這個對話屬於專案「{proj['name']}」，目前專案裡還沒有檔案。"
    else:
        lst = "\n".join(f"- {f['path']}（{f['size_text']}）" for f in files)
        block = (f"\n\n[專案資料] 這個對話屬於專案「{proj['name']}」，專案資料夾裡有以下檔案（使用者可能隨時增減）：\n{lst}\n"
                 "請依照問題判斷需要哪些檔案，讀取相關的檔案即可，不需要每次全部讀；"
                 "已經讀過且內容還記得的不必重讀。回答時請註明引用的檔名與頁碼。")
    if (files or (proj.get("memory") or "").strip()) and (quota_left() or 0) >= CROSS_CHECK_MIN:
        block += ("\n[說法不一致時] 如果這次用到的資料之間、或和專案記憶互相矛盾（數字、日期、結論、步驟不同），"
                  "先回頭看矛盾的那一段原文確認，最多回頭 2 次，然後在回答裡寫一節「說法不一致」："
                  "哪兩個來源、各自怎麼說、你採用哪個和原因，不能確定就說不能確定。"
                  "只是說法詳略不同、單位換算後相同、或在講不同的東西，不算矛盾；沒有矛盾就完全不要提這件事。")
    conv_dir = proj_dir(proj["id"]) / "conversations"
    # 只列出對話還在的副本（對話紀錄被刪掉、但副本還留著時，不要再當成過去的對話給模型看）
    others = [p for p in conv_dir.glob("*.md") if p.stem != (cid or "") and hist_path(p.stem).exists()] \
        if conv_dir.exists() else []
    if others:
        others.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        shown = others[:TRANSCRIPT_LIST_MAX]
        lst = "\n".join(f"- {p}（{transcript_title(p)}，{datetime.fromtimestamp(p.stat().st_mtime):%Y-%m-%d}）" for p in shown)
        more = f"\n（另有 {len(others) - len(shown)} 段較舊的對話也在同一個資料夾）" if len(others) > len(shown) else ""
        block += (f"\n\n[過去的專案對話] 專案記憶只有重點。當使用者提到「之前討論過的」內容、或需要記憶裡沒有的細節時，"
                  f"請從下面的過去對話紀錄挑標題相關的，直接讀檔（不要用 run_command 或終端機指令）。用不到時不要讀。\n{lst}{more}")
    return block


TRANSCRIPT_LIST_MAX = 30          # 提示裡最多列出幾段過去的對話（最新的優先）


def transcript_title(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.readline().lstrip("# ").strip()[:60] or "（未命名）"
    except OSError:
        return "（未命名）"


# ---------- 專案對話紀錄（給模型搜尋用的 Markdown 副本） ----------
def transcript_path(pid, cid):
    return proj_dir(pid) / "conversations" / f"{re.sub(r'[^0-9a-zA-Z-]', '', cid)}.md"


def write_transcript(h):
    """把屬於專案的對話存一份 Markdown 到專案資料夾；不屬於專案或專案不存在就略過。"""
    pid = h.get("project")
    if not pid or not load_project(pid):
        return
    fmt = lambda t: datetime.fromtimestamp(t or 0).strftime("%Y-%m-%d %H:%M")
    lines = [f"# {h.get('title') or '（未命名）'}", "",
             f"對話 ID：{h['id']}　建立：{fmt(h.get('created'))}　最後更新：{fmt(h.get('updated'))}", ""]
    for m in h.get("messages", []):
        lines.append("## 使用者" if m["role"] == "user" else "## AI")
        lines.append(m.get("text") or "")
        if m.get("files"):
            lines.append("（附件：" + "、".join(Path(f).name for f in m["files"]) + "）")
        lines.append("")
    p = transcript_path(pid, h["id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines), encoding="utf-8")


def remove_transcript(h):
    if h and h.get("project"):
        transcript_path(h["project"], h["id"]).unlink(missing_ok=True)


def sync_transcripts():
    """啟動時補齊：舊版建立的專案對話還沒有 Markdown 副本，或副本比紀錄舊。"""
    for p in HISTORY.glob("*.json"):
        try:
            h = json.loads(p.read_text(encoding="utf-8"))
            if not h.get("project"):
                continue
            t = transcript_path(h["project"], h["id"])
            if not t.exists() or t.stat().st_mtime < p.stat().st_mtime:
                write_transcript(h)
        except Exception:
            pass


# ---------- 專案記憶（像 claude.ai Projects：同一個專案的對話共享長期重點） ----------
MEMORY_LOCKS = {}
MEMORY_PROMPT = """你是專案「{name}」的記憶整理員。這份記憶會放在這個專案每個新對話的開頭，所以要短、要準、要長期有用。
做法參考 claude.ai 的專案記憶：記「綜合後的重點」，不記過程；單次對話的細節不放這裡（過去的對話全文另外存著，AI 需要時會自己搜尋）。

請根據「目前的記憶」和「新的對話內容」輸出更新後的完整記憶，固定用這四個小標題（沒有內容的小標題省略）：
### 使用者
（身分、背景、長期的偏好與要求，例如回答方式、不要直接給答案）
### 專案目標與範圍
（在做什麼、用哪些教材或檔案、目前進度到哪）
### 重要結論與決定
（之後還會用到的結論、已確認的事實、做過的決定；一條一句，不寫推導過程與計算細節）
### 進行中
（還沒完成、下次可能接著做的事；完成了就刪掉）

規則：
- 每條一句話，全部最多 15 條、{limit} 字以內；寧可少記，不要把細節塞進來
- 不要記：公式推導、數值計算過程、程式碼、色碼與排版參數、檔案路徑細節、AI 的解說、寒暄
- 不要記會變動的環境狀態（例如「目前不能執行指令」「某個模型不能用」），那些不是使用者或專案的事實
- 新資訊和舊記憶衝突時以新的為準；過時或已完成的刪掉；目前的記憶太長時，順便精簡到符合上面的規定
- 這次對話沒有值得長期記住的新資訊時，原樣輸出目前的記憶（大部分對話都是這種情況）
- 只輸出記憶本身，不要任何前言或結語，也不要使用任何工具

## 目前的記憶
{memory}

## 新的對話內容
{material}
"""


def memory_model():
    return fast_model("low")


MEMORY_MAX = 1500          # 記憶的硬上限（字數）；每個新對話都會帶上它，太長會一直多花 token
COMPRESS_PROMPT = """下面是專案「{name}」的記憶，目前 {length} 字，超過上限 {limit} 字。
請把它壓縮到 {target} 字以內：合併重複的條目、刪掉較不重要或已過時的細節，保留使用者背景與偏好、專案目標、已確認的結論與數值、待解決的問題。
格式維持繁體中文 Markdown 條列。只輸出壓縮後的記憶本身，不要任何前言或結語，也不要使用任何工具。

{memory}
"""


def run_agy_text(prompt, name, model=None, retried=False):
    """用記憶模型跑一次 agy，回傳文字結果（失敗時丟出 RuntimeError）。標題、記憶、下一句的語言跟著介面。"""
    if not agy_installed():               # 只用網頁版或本地模型的電腦：標題、記憶、預測下一句都不做，不拿使用者的網頁對話來跑
        raise RuntimeError("這個功能要有 Antigravity 才能用")
    prompt = prompt.replace("繁體中文", ui_lang()[1]) if not retried else prompt
    original, long = prompt, len(prompt) > MAX_ARG
    if long:      # 內容太長：存成檔案讓模型讀
        f = WORK / f"{name}.md"
        f.write_text(prompt, encoding="utf-8")
        prompt = f"請完整讀取這個檔案，並嚴格依照檔案裡的指示輸出：\n- {f}"
    cmd = [agy_exe(), "-p", prompt, "--output-format", "json"]
    # 內容很長（存成檔案讓模型讀）時，Flash Low 常常讀完不回傳任何內容（重建記憶、壓縮對話都遇過），改用 Flash High
    model = model or (fast_model("high") if long else memory_model())
    if model:
        cmd += ["--model", model]
    try:
        out = subprocess.run(cmd, cwd=WORK, capture_output=True, text=True, encoding="utf-8",
                             errors="replace", creationflags=NO_WINDOW, timeout=300).stdout
        r = json.loads(out)
    except Exception as e:
        raise RuntimeError(f"呼叫 agy 失敗：{e}")
    # 記憶整理、取標題這種一次性的呼叫：agy 留下的對話資料夾用不到，直接清掉
    remember_run(r.get("conversation_id")); drop_brain(r.get("conversation_id"))
    text = (r.get("response") or "").strip()
    if r.get("status") != "SUCCESS" or not text:
        try:                                    # 記下 agy 的完整回應，方便查原因
            with open(DATA / "agy_fail.log", "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "name": name, "model": model,
                                    "status": r.get("status"), "usage": r.get("usage"),
                                    "error": r.get("error"), "denied": r.get("denied_actions")},
                                   ensure_ascii=False) + "\n")
        except OSError:
            pass
        if model != fast_model("high") and not retried:   # 偶爾會讀完檔案卻沒有輸出：換 Flash High 再試一次
            return run_agy_text(original, name, fast_model("high"), retried=True)
        raise RuntimeError("模型沒有回傳內容")
    return text


def clip_memory(text, limit=MEMORY_MAX):
    """最後保險：超過上限時從最後一個完整的行截斷。"""
    if len(text) <= limit:
        return text
    note = "\n- …（記憶已達上限，較後面的內容被截斷）"
    cut = text[:limit - len(note)]
    return cut[:cut.rfind("\n")].rstrip() + note if "\n" in cut else cut + note


def fit_memory(name, text):
    """超過上限就請模型壓縮一次；還是太長才截斷。"""
    if len(text) <= MEMORY_MAX:
        return text
    try:
        text = run_agy_text(COMPRESS_PROMPT.format(name=name, length=len(text), limit=MEMORY_MAX,
                                                   target=int(MEMORY_MAX * 0.8), memory=text), "memory_compress")
    except RuntimeError:
        pass
    return clip_memory(text)


def update_memory(pid, material):
    """用 material（對話內容）更新專案記憶；同一個專案一次只跑一個。回傳 (ok, 訊息)。"""
    lock = MEMORY_LOCKS.setdefault(pid, threading.Lock())
    with lock:
        pr = load_project(pid)
        if not pr:
            return False, "專案不存在"
        prompt = MEMORY_PROMPT.format(name=pr["name"], memory=pr.get("memory") or "（目前沒有記憶）",
                                      material=material, limit=MEMORY_MAX)
        try:
            text = fit_memory(pr["name"], run_agy_text(prompt, f"memory_{pid}"))
        except RuntimeError as e:
            return False, f"整理記憶失敗：{e}"
        pr = load_project(pid) or pr       # 期間使用者可能改過名稱或指示
        pr.update(memory=text, memory_updated=time.time())
        save_project(pr)
        return True, "ok"


def turn_material(user_text, reply):
    reply = reply if len(reply) < 8000 else reply[:8000] + "\n…（後略）"
    return f"使用者：{user_text}\n\nAI：{reply}"


def all_conversations_material(pid):
    parts = []
    for p in sorted(HISTORY.glob("*.json"), key=lambda p: p.stat().st_mtime):
        try:
            h = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if h.get("project") != pid:
            continue
        parts.append(f"### 對話：{h.get('title')}")
        for m in h["messages"]:
            t = m.get("text") or ""
            parts.append(("使用者：" if m["role"] == "user" else "AI：") + (t if len(t) < 4000 else t[:4000] + "…"))
    return "\n\n".join(parts)[-200000:]


def build_prompt(text, files, instructions, extra=""):
    parts = []
    if instructions:
        parts.append(f"[使用者的常駐指示]\n{instructions}\n")
    parts.append((text or "") + extra)
    if files:
        lst = "\n".join(f"- {f}" for f in files)
        parts.append("\n\n[附件] 請先看過以下檔案再回答上面的問題（圖片、影片、錄音、文字檔直接讀檔；PDF 和 Office 檔用[內建工具]說的方式讀）：\n" + lst)
    prompt = "\n".join(parts)
    if len(prompt) > MAX_ARG:   # 太長就存成檔案讓 agy 自己讀
        f = UPLOADS / f"{datetime.now():%Y%m%d}" / f"prompt_{uuid.uuid4().hex[:8]}.md"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(prompt, encoding="utf-8")
        prompt = f"使用者的訊息很長，已存成檔案。請先完整讀取這個檔案，並依照其中內容回覆：\n- {f}"
    return prompt


# ---------- 對話紀錄 ----------
def hist_path(cid):
    return HISTORY / f"{re.sub(r'[^0-9a-zA-Z-]', '', cid)}.json"


_SUMM_CACHE = {}      # 對話紀錄檔 → (修改時間, 大小, 摘要)：列清單時不用每次把幾百個檔案整個讀一遍
_SUMM_LOCK = threading.Lock()


def history_summaries():
    """所有對話的摘要 [{id, title, model, updated, code, project}]；只重讀有變動的檔案。"""
    out, seen = [], set()
    for p in HISTORY.glob("*.json"):
        try:
            st = p.stat()
        except OSError:
            continue
        key = str(p)
        seen.add(key)
        hit = _SUMM_CACHE.get(key)
        if not hit or hit[0] != st.st_mtime_ns or hit[1] != st.st_size:
            try:
                h = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            hit = (st.st_mtime_ns, st.st_size, {"id": h.get("id"), "title": h.get("title"), "model": h.get("model"),
                                               "updated": h.get("updated"), "code": h.get("code") or "",
                                               "project": h.get("project") or ""})
            with _SUMM_LOCK:
                _SUMM_CACHE[key] = hit
        out.append(hit[2])
    with _SUMM_LOCK:
        for k in [k for k in _SUMM_CACHE if k not in seen]:
            _SUMM_CACHE.pop(k, None)
    return out


def load_hist(cid):
    p = hist_path(cid)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


HIST_LOCK = threading.Lock()      # 背景產生標題和存對話可能同時寫同一個檔


def search_history(query, project=None, limit=20):
    """在所有對話的標題和內容裡找字（空白分開的每個詞都要出現）。回傳最相關的，附上命中的那一小段。"""
    words = [w.lower() for w in str(query or "").split() if w]
    out = []
    for p in HISTORY.glob("*.json") if words else []:
        try:
            h = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if project is not None and (h.get("project") or "") != project:
            continue
        title = (h.get("title") or "").lower()
        texts = [((m.get("text") or "").split("\n---\n[交辦說明]")[0], m.get("role")) for m in h.get("messages") or []]
        body = "\n".join(t for t, _ in texts).lower()
        if not all(w in title or w in body for w in words):
            continue
        # 每個詞各找一次，取同時命中最多詞的那一段當摘錄
        best, snippet = 0, ""
        for t, role in texts:
            low = t.lower()
            for w in words:
                i = low.find(w)
                if i >= 0:
                    part = t[max(0, i - 50):i + 110]
                    n = sum(x in part.lower() for x in words)
                    if n > best:
                        best, snippet = n, ("使用者：" if role == "user" else "Lumina：") + re.sub(r"\s+", " ", part)
        out.append((sum(w in title for w in words) * 3 + best, h.get("updated") or 0,
                    {"id": h["id"], "title": h.get("title"), "updated": h.get("updated"), "project": h.get("project") or "",
                     "code": h.get("code"), "snippet": snippet}))
    out.sort(key=lambda r: (r[0], r[1]), reverse=True)
    return [r[2] for r in out[:limit]]


def write_hist(h):
    hist_path(h["id"]).write_text(json.dumps(h, ensure_ascii=False, indent=1), encoding="utf-8")
    write_transcript(h)


TOKEN_TOTALS = DATA / "token_totals.json"
TOKEN_LOCK = threading.Lock()


def turn_tokens(cid, total):
    """agy 回報的是對話累計 tokens；回傳這次比上次多用的量（第一次、或累計變小時就用整個值）。"""
    with TOKEN_LOCK:
        try:
            totals = json.loads(TOKEN_TOTALS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            totals = {}
        prev = totals.get(cid, 0)
        totals[cid] = total
        TOKEN_TOTALS.write_text(json.dumps(totals), encoding="utf-8")
    return total - prev if total >= prev else total


def save_turn(cid, model, user_msg, reply, project=None, code=None):
    with HIST_LOCK:
        h = load_hist(cid) or {"id": cid, "title": (user_msg["text"] or "（附件）")[:40],
                               "created": time.time(), "messages": [], "project": project, "code": code}
        h["model"] = model
        h["updated"] = time.time()
        while h["messages"] and h["messages"][-1].get("pending"):   # 開頭先存的「回答中…」換成真正的這一輪
            h["messages"].pop()
            if h["messages"] and h["messages"][-1]["role"] == "user":
                h["messages"].pop()
        h["messages"] += [user_msg, reply]
        write_hist(h)


def given_title(d):
    """呼叫端自己給的標題：一行、最多 40 個字。"""
    return " ".join(str(d.get("title") or "").split())[:40]


def save_pending(cid, user_msg, project, code=None, model=None, plain=False, title=""):
    """新對話一建立就先存一筆（使用者的訊息 + 回答中…），左側清單馬上看得到；回答完由 save_turn 換成真正的內容。
    plain：不請模型取標題，用給的 title，沒給就用開頭幾個字（下次啟動補標題時也跳過）。"""
    with HIST_LOCK:
        if load_hist(cid):
            return
        write_hist({"id": cid, "title": title or (user_msg["text"] or "（附件）")[:40], "created": time.time(),
                    "updated": time.time(), "project": project, "code": code, "model": model, **({"auto_titled": True} if plain else {}),
                    "messages": [user_msg, {"role": "assistant", "text": "（回答中…）", "pending": True}]})


# ---------- 重問 / 編輯：從某則訊息之前分支出新的對話 ----------
# agy 的非互動模式不能倒回對話，所以把「保留的前半段」整理成背景，開一個新的 agy 對話接著問，
# 完成後用新對話取代舊的（標題、建立時間、專案沿用）。介面上看到的內容就和模型實際記得的一致。
COMPACT_AT = 100_000      # 一輪的輸入超過這麼多 tokens（≈ 對話目前的長度），下一則訊息先壓縮前文
COMPACT_PROMPT = """把下面這段使用者和 AI 的對話整理成「接手用的摘要」，讓另一個 AI 只看摘要就能無縫接著聊。
用繁體中文，固定用這幾個小標題（沒有內容就省略）：
### 使用者的目標
### 已經完成、已經確認的事（結論、答案、使用者確認過的數值或公式，公式用 LaTeX，要精確）
### 使用者的要求與偏好（例如不要直接給答案、格式要求）
### 目前進行到哪、還沒解決的問題
### 用到的檔案（完整路徑；之後需要時可以重新讀）
只寫之後會用到的內容，不要寫寒暄和 AI 的解說過程；總長度 2500 字以內。只輸出摘要本身，不要使用任何工具。

## 對話
{transcript}
"""


def compact_block(messages):
    """壓縮：前面的對話整理成摘要，最近兩輪保留原文，交給新的 agy 對話接手（參考 Claude Code 的 compaction）。"""
    def fmt(ms, limit):
        out = []
        for m in ms:
            t = clip_reply(m.get("text") or "", limit)
            if m.get("files"):
                t += "\n（附件：" + "、".join(m["files"]) + "）"
            out.append(("使用者：" if m["role"] == "user" else "AI：") + t)
        return "\n\n".join(out)
    head, tail = messages[:-4], messages[-4:]
    summary = ""
    if head:
        try:
            summary = run_agy_text(COMPACT_PROMPT.format(transcript=fmt(head, 4000)[-120000:]), "compact", fast_model("high")).strip()
        except Exception:
            summary = ""
        if not summary:                     # 摘要失敗：退回原本的做法（附上原文）
            return history_block(messages)
    return ("[先前的對話（已壓縮）] 這段對話很長，前面的部分整理成下面的摘要，最近幾輪附上原文。"
            "請把它們當成你和使用者之前的對話，接著回答最後的新訊息；需要細節時可以重新讀附件或檔案。\n\n"
            + (f"## 前面對話的摘要\n{summary}\n\n" if summary else "") + "## 最近幾輪原文\n" + fmt(tail, 8000))


def clip_reply(t, limit):
    """太長的舊回答：在換行的地方切，並寫明少了多少，不然接手的模型會以為那就是全部，自己把後面補完。"""
    if len(t) <= limit:
        return t
    cut = t.rfind("\n", int(limit * 0.7), limit)
    cut = cut if cut > 0 else limit
    return t[:cut] + f"\n\n〔這則回答後面還有 {len(t) - cut:,} 字沒有附上。問題用得到那部分時，直接說明缺了內容，不要自己補。〕"


def history_block(prior):
    if not prior:
        return ""
    parts = ["[先前的對話] 以下是這段對話到目前為止的內容（使用者修改了後面的訊息或要求重新回答，所以從這裡接續）。"
             "請把它當成你和使用者之前的對話，接著回答最後的新訊息；需要時可以重新讀附件。"]
    last = max((i for i, m in enumerate(prior) if m["role"] == "assistant"), default=-1)
    for i, m in enumerate(prior):
        t = m.get("text") or ""
        if m["role"] == "assistant":                 # 最近一則多半就是使用者現在問的東西，盡量整篇帶過去
            t = clip_reply(t, 60000 if i == last else 6000)
        line = ("使用者：" if m["role"] == "user" else "AI：") + t
        if m.get("files"):
            line += "\n（附件：" + "、".join(m["files"]) + "）"
        parts.append(line)
    return "\n\n".join(parts)


def squash(s):
    return re.sub(r"\s+", "", s or "")      # 忽略空白和換行再比對


def user_named(h):
    """標題是不是使用者自己取的。v1.3.0 起改名會記錄 renamed；更早改過的名稱沒有紀錄，
    就看標題是否和第一則訊息原文不同（而且不是自動產生的標題）。"""
    if h.get("renamed"):
        return True
    if h.get("auto_titled"):
        return False
    msgs = h.get("messages") or []
    raw = ((msgs[0].get("text") or "（附件）")[:40]) if msgs else ""
    return squash(h.get("title")) != squash(raw)


def save_fork(old, prior, new_cid, model, user_msg, reply):
    with HIST_LOCK:
        h = {**{k: old.get(k) for k in ("title", "created", "project", "code", "auto_titled")},
             "renamed": user_named(old),      # 舊版改過的名稱也在這裡補上紀錄，之後不會被自動標題覆蓋
             "id": new_cid, "model": model, "updated": time.time(), "messages": prior + [user_msg, reply]}
        write_hist(h)
        if old["id"] != new_cid:          # 舊的分支拿掉（連同專案資料夾裡的副本）
            remove_transcript(old)
            hist_path(old["id"]).unlink(missing_ok=True)


# ---------- 自動標題 ----------
TITLE_PROMPT = """請幫下面這段對話取一個簡短的標題：繁體中文、6～16 個字、抓住主題。
不要標點符號、引號、表情符號，也不要「標題：」之類的前綴。只輸出標題本身，不要使用任何工具。

使用者：{q}

AI：{a}
"""


def auto_title(cid, question, answer):
    """新對話第一輪結束後，在背景用 Flash 產生標題；使用者自己改過名稱的不覆蓋。"""
    try:
        t = run_agy_text(TITLE_PROMPT.format(q=question[:1500], a=answer[:1500]), "title")
    except RuntimeError:
        return
    t = t.strip().splitlines()[0].strip(" \"'「」『』*#:：。") if t.strip() else ""
    if not t:
        return
    with HIST_LOCK:
        h = load_hist(cid)
        if h and not h.get("renamed"):
            h["title"], h["auto_titled"] = t[:30], True
            write_hist(h)


FAILED_REPLY = "（已中止或無回覆）"

# ---------- 預測使用者的下一句（輸入框按 Tab 採用） ----------
SUGGEST_PROMPT = """下面是使用者和 AI 的最後一輪對話。請預測「使用者」接下來最可能輸入的一句話。
規則：繁體中文、用使用者的口吻、25 字以內、具體（例如追問某個步驟、要求舉例、請它輸出成檔案），
不要加引號、編號、表情符號或任何說明，也不要使用任何工具。只輸出那一句話。

使用者：{q}

AI：{a}
"""


def suggest_next(question, answer):
    t = run_agy_text(SUGGEST_PROMPT.format(q=question[:1500], a=answer[-3000:]), "suggest")
    t = t.strip().splitlines()[0].strip(" \"'「」『』*#-") if t.strip() else ""
    return t[:60]


def retitle_legacy(limit=30):
    """舊版建立的對話標題就是第一則訊息原文：啟動時在背景逐一補上標題（一次最多 limit 個）。
    標題和原文不同的（使用者自己改過）、手動改名過、回答失敗的都跳過。"""
    done = 0
    for p in sorted(HISTORY.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        if done >= limit:
            break
        try:
            h = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        msgs = h.get("messages") or []
        answer = next((m.get("text") for m in msgs if m["role"] == "assistant" and not str(m.get("text") or "").startswith(FAILED_REPLY)), None)
        if h.get("auto_titled") or not msgs or not answer or user_named(h):
            continue
        auto_title(h["id"], msgs[0].get("text") or "", answer)
        done += 1


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    # ---- helpers ----
    def hung_up(self):
        """對方是不是已經斷線（長輪詢等待時用）。"""
        try:
            return bool(select.select([self.connection], [], [], 0)[0]) and not self.connection.recv(1, socket.MSG_PEEK)
        except (OSError, ValueError):
            return True

    def send_json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def send_bytes(self, data, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_file(self, path, ctype=None):
        import mimetypes
        data = Path(path).read_bytes()
        self.send_response(200)
        ctype = ctype or mimetypes.guess_type(str(path))[0]
        if not ctype and Path(path).suffix.lower() in TEXT_EXTS or ctype in ("text/x-c", "text/x-c++src", "text/x-python"):
            ctype = "text/plain; charset=utf-8"           # 程式碼、文字檔：在分頁裡直接看，不要下載
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    @staticmethod
    def _is_self(netloc):
        """netloc（例如 127.0.0.1:8765）是不是指向這個伺服器本身。"""
        try:
            p = urlparse("//" + netloc)
            return p.hostname in LOCAL_HOSTS and p.port in (PORT, None)
        except ValueError:
            return False

    def host_ok(self):
        # 防 DNS rebinding：惡意網站把自己的網域解析到 127.0.0.1 時，Host 會是它的網域，一律拒絕
        if not self._is_self(self.headers.get("Host") or ""):
            self.send_json({"error": "forbidden host"}, 403)
            return False
        if self.headers.get("X-Lumina-Client"):       # 以前接好的助手報上名字：設定頁才知道已經接上了
            ASSIST.saw(self.headers["X-Lumina-Client"])
        return True

    def local_only(self):
        # 只接受這個介面自己的網頁送來的修改請求（其他網站、或本機其他連接埠的網頁都不行）
        origin = self.headers.get("Origin")
        if origin and not (urlparse(origin).scheme == "http" and self._is_self(urlparse(origin).netloc)):
            self.send_json({"error": "forbidden"}, 403)
            return False
        return True

    # ---- GET ----
    def do_GET(self):
        if not self.host_ok():
            return
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            lang = load_settings().get("lang")
            page = (STATIC / "index.html").read_bytes()
            if lang in LANGS and lang != "zh":
                page = page.replace(b'<html lang="zh-Hant" data-lang="zh">', f'<html lang="{LANGS[lang][0]}" data-lang="{lang}">'.encode(), 1)
            return self.send_bytes(page, "text/html; charset=utf-8")
        if u.path.startswith("/vendor/"):           # 跟著程式附的前端元件（KaTeX、marked、DOMPurify）
            p = STATIC / "vendor" / unquote(u.path[8:])
            if p.is_file() and inside(p, STATIC / "vendor"):
                return self.send_file(p, {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".woff2": "font/woff2"}.get(p.suffix))
            return self.send_json({"error": "not found"}, 404)
        if u.path == "/i18n.js":
            return self.send_bytes((STATIC / "i18n.js").read_bytes(), "text/javascript; charset=utf-8")
        if u.path in ("/icon.png", "/icon.ico", "/favicon.ico"):
            name = "icon.png" if u.path == "/icon.png" else "icon.ico"
            return self.send_file(STATIC / name, "image/png" if name.endswith(".png") else "image/x-icon")
        if u.path == "/api/backgrounds":
            names = sorted(p.name for p in BG_DIR.iterdir() if p.is_file() and p.suffix.lower() in BG_EXTS)
            return self.send_json({"images": names, "folder": str(BG_DIR), "builtin": BUILTIN_BG})
        if u.path.startswith("/bgb/"):              # 內建背景：static/backgrounds/<名稱>-dark|light.jpg
            p = STATIC / "backgrounds" / unquote(u.path[5:])
            if p.is_file() and inside(p, STATIC / "backgrounds"):
                return self.send_file(p)
            return self.send_json({"error": "not found"}, 404)
        if u.path.startswith("/bg/"):
            p = BG_DIR / unquote(u.path[4:])
            if p.is_file() and inside(p, BG_DIR) and p.suffix.lower() in BG_EXTS:
                return self.send_file(p)
            return self.send_json({"error": "not found"}, 404)
        if u.path == "/api/web/state":
            return self.send_json(WEB.state())
        if u.path.startswith("/web-avatar/"):
            p = WEB.dir / "avatars" / unquote(u.path[12:])
            if re.fullmatch(r"[0-9a-f]{16}\.img", p.name) and p.is_file() and inside(p, WEB.dir / "avatars"):
                return self.send_file(p, "image/png" if p.read_bytes()[:4] == b"\x89PNG" else "image/jpeg")
            return self.send_json({"error": "not found"}, 404)
        if u.path == "/api/agy_account":
            who = agy_account() if LOGIN["phase"] != "waiting" else ""
            WEB.main_profile(who)
            return self.send_json({**LOGIN, "email": who})
        if u.path == "/api/agy_version":
            return self.send_json({"version": agy_version()})
        if u.path == "/api/components":
            return self.send_json(components.status())
        if u.path == "/api/folders":
            return self.send_json({k: str(v) for k, v in FOLDERS.items()})
        if u.path == "/api/shortcut":
            return self.send_json({"exists": (desktop_dir() / SHORTCUT_NAME).exists(),
                                   "prompt": bool(load_settings().get("shortcut_prompt", True))})
        if u.path == "/api/models":
            locals_ = local_models()
            send = self.send_json
            self.send_json = lambda j, *a: send({**j, "models": [{**m, "group": m.get("group") or "Antigravity"}
                                                                for m in (j.get("models") or [])] + WEB.models() + (locals_ if LOCAL_UP[0] or not j.get("setup") else [])}, *a)
            if not agy_installed():               # 沒有 Antigravity：有副帳或本地模型就照常用，都沒有才顯示開始畫面
                spare = spare_model()             # stale：不是模型下架，不要把使用者原本選的換掉
                return self.send_json({"models": [], "error": None, "default": spare or "", "replace": "", "stale": True, "setup": not spare})
            if q.get("cached", ["0"])[0] == "1" and last_models():   # 開頁面先用上次的清單，不用等 agy
                return self.send_json({"models": last_models(), "replace": "", "error": None,
                                       "default": fast_model("high", [m["id"] for m in last_models()])})
            stale = None
            try:
                models = list_models(refresh=q.get("refresh", ["0"])[0] == "1")
            except Exception as e:
                models, stale = [], str(e)
            if not models and agy_account() == "":      # 還沒登入
                spare = spare_model()
                return self.send_json({"models": [], "error": None, "default": spare or "", "replace": "", "stale": True, "setup": not spare})
            if not models and last_models():            # 暫時連不上：用上次的清單，不要變成「用預設」而不知道是哪個模型
                return self.send_json({"models": last_models(), "replace": "", "stale": True,
                                       "error": "暫時連不上 Google 取得模型清單，先用上次的清單（回答時如果失敗會自動重試）。"})
            try:
                want = q.get("want", [""])[0]         # 介面上次選的模型；若已下架，告訴介面該換成哪個
                return self.send_json({"models": models, "default": fast_model("high", [m["id"] for m in models]),
                                       "replace": replacement_model(want, [m["id"] for m in models]) if want else "",
                                       "error": None if models else
                                       "agy 沒有回傳模型清單，可能還沒登入。請在終端機執行一次 `agy` 完成登入後再重新整理。"})
            except Exception as e:
                return self.send_json({"models": [], "error": str(e)})
        if u.path == "/api/settings":
            return self.send_json({**load_settings(), "web_on": web_on()})
        if u.path == "/api/version":
            return self.send_json({"version": version.VERSION, "boot": BOOT_ID, "sandbox": bool(SANDBOX.known())})
        if u.path == "/api/update/check":
            return self.send_json(updater.check(force=q.get("force", ["0"])[0] == "1"))
        if u.path == "/api/code":                 # Lumina Code 的工作區清單
            return self.send_json({"items": [{**w, "exists": bool(ws_dir(w)),
                                              "has_memory": bool(lumina_memory(w))} for w in list_ws()]})
        if u.path == "/api/code/memory":
            w = load_ws(q.get("id", [""])[0])
            if not w:
                return self.send_json({"error": "not found"}, 404)
            return self.send_json({"text": lumina_memory(w), "path": str(Path(ws_dir(w) or "") / LUMINA_MD),
                                   "template": LUMINA_TEMPLATE.format(name=w["name"])})
        if u.path == "/api/permissions":          # 永遠允許的清單與最近的授權紀錄
            try:
                log = [json.loads(l) for l in PERM_LOG.read_text(encoding="utf-8").splitlines()[-60:] if l.strip()]
            except (OSError, ValueError):
                log = []
            return self.send_json({**load_perms(), "log": log[::-1]})
        if u.path == "/api/mcp":                    # 設定裡的 MCP 伺服器清單（像 LM Studio：每個都有開關）
            d = load_mcp()
            rows = [{"name": k, "enabled": k not in d["disabled"],
                     "summary": (v.get("url") or " ".join([str(v.get("command", ""))] + [str(x) for x in v.get("args", [])]))[:160]}
                    for k, v in d["mcpServers"].items() if k != "lumina"]
            return self.send_json({"servers": rows, "presets": {k: {"label": v["label"], "needs": v["needs"]}
                                                                for k, v in MCP_PRESETS.items()}})
        if u.path == "/api/ready":
            return self.send_json(ready_state())
        if u.path == "/api/assistants":
            return self.send_json({"items": ASSIST.public()})
        if u.path == "/api/usage":
            if not agy_installed():
                return self.send_json({})
            if q.get("cached", ["0"])[0] == "1":     # 開頁面先顯示上次的數值，不用等 agy
                try:
                    return self.send_json(json.loads(USAGE_CACHE.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    return self.send_json({})
            try:
                data = get_usage()
                if data.get("groups"):
                    USAGE_CACHE.write_text(json.dumps({**data, "cached_at": time.time()}, ensure_ascii=False),
                                           encoding="utf-8")
                return self.send_json(data)
            except Exception as e:
                return self.send_json({"error": str(e)}, 500)
        if u.path == "/api/projects":
            items = []
            for p in PROJECTS.glob("*/project.json"):
                try:
                    pr = json.loads(p.read_text(encoding="utf-8"))
                    items.append({**pr, "file_count": len(project_files(pr["id"]))})
                except Exception:
                    pass
            items.sort(key=lambda x: x.get("created") or 0)
            return self.send_json({"items": items})
        if u.path.startswith("/api/projects/"):
            pr = load_project(u.path.rsplit("/", 1)[1])
            if not pr:
                return self.send_json({"error": "not found"}, 404)
            conv_dir = proj_dir(pr["id"]) / "conversations"
            return self.send_json({**pr, "files": project_files(pr["id"]), "memory_limit": MEMORY_MAX,
                                   "transcripts": len(list(conv_dir.glob("*.md"))) if conv_dir.exists() else 0})
        if u.path == "/api/history/search":
            pid = q.get("project", [None])[0]
            return self.send_json({"items": search_history(q.get("q", [""])[0], pid, min(100, int(q.get("limit", ["20"])[0] or 20)))})
        if u.path == "/api/history":
            want = q.get("project", [""])[0]   # 空字串 = 不屬於任何專案的一般對話
            summ = history_summaries()
            if q.get("by_code"):               # Code 區：一次回傳所有工作區的工作階段（不用每個工作區各問一次）
                groups = {}
                for s in summ:
                    if s["code"]:
                        groups.setdefault(s["code"], []).append({k: s[k] for k in ("id", "title", "model", "updated")})
                for v in groups.values():
                    v.sort(key=lambda x: x.get("updated") or 0, reverse=True)
                return self.send_json({"groups": groups})
            code = q.get("code", [""])[0]      # 指定工作區：只列這個工作區的工作階段
            items = [{k: s[k] for k in ("id", "title", "model", "updated")} for s in summ
                     if s["code"] == code and (code or s["project"] == want)]
            items.sort(key=lambda x: x.get("updated") or 0, reverse=True)
            return self.send_json({"items": items})
        if u.path.startswith("/api/history/"):
            h = load_hist(u.path.rsplit("/", 1)[1])
            # running：這段對話現在有沒有在回答（Claude 重開後靠它判斷要繼續等，還是已經結束）
            return self.send_json({**h, "running": h["id"] in BUSY} if h else {"error": "not found"}, 200 if h else 404)
        if u.path == "/api/tidy":                 # 整理：建議清理的對話、回收區、殘留的大小
            names = {}
            for f in PROJECTS.glob("*/project.json"):
                try:
                    pj = json.loads(f.read_text(encoding="utf-8"))
                    names[pj["id"]] = pj["name"]
                except (OSError, ValueError, KeyError):
                    pass
            return self.send_json({"suggest": TIDY.suggest({w["id"]: w for w in list_ws()}, names), "trash": TIDY.in_trash(),
                                   "left": TIDY.leftovers(), "days": tidy.KEEP_DAYS, "auto": bool(load_settings().get("auto_tidy"))})
        if u.path == "/api/accounts":             # 給派工的助手看：有哪些額度、現在能同時派幾件（不含信箱）
            return self.send_json({"text": accounts_text()})
        if u.path == "/api/jobs":                 # 別的程式派的工作（網頁顯示進度用；不含能拿來回答授權的東西）
            keys = ("id", "status", "title", "prompt", "recipe", "started", "finished", "conversation_id", "project", "ws", "work_dir", "error", "caller")
            rows = [{**{k: j.get(k) for k in keys}, "tool": (j.get("tools") or [""])[-1], "ok": (j.get("check") or {}).get("ok"),
                     "asks": (j.get("request") or {}).get("text", "")[:300]} for j in JOBS.recent(20)]
            for r in rows:
                r["prompt"] = (r["prompt"] or "")[:120]
            return self.send_json({"items": rows})
        if u.path.startswith("/api/jobs/"):       # ?wait=秒數：等到做完或需要人處理才回應
            try:
                job = JOBS.wait(u.path.rsplit("/", 1)[1], min(55, float(q.get("wait", ["0"])[0] or 0)))
            except jobs.JobError as e:
                return self.send_json({"ok": False, "message": str(e)}, 404)
            return self.send_json({"ok": True, "status": job["status"], "tools": len(job.get("tools") or []),
                                   "report": jobs.report(job, q.get("detail", ["brief"])[0])})
        if u.path == "/api/recipes":              # 範本清單（內建、共用，加上指定專案的）
            pid = q.get("project", [""])[0]
            return self.send_json({"items": recipes.listing(pid if load_project(pid) else None)})
        if u.path == "/api/file":
            p = unquote(q.get("p", [""])[0])
            if p and inside(p, ROOT) and Path(p).is_file():
                return self.send_file(p)
            # Code 區的工作資料夾（使用者自己加入的）：只開放圖片和 PDF，讓回答裡的生圖、截圖、PDF 看得到
            if (p and Path(p).suffix.lower() in IMAGE_EXTS + (".pdf",) and Path(p).is_file()
                    and any(w.get("work_dir") and inside(p, Path(w["work_dir"])) for w in list_ws())):
                return self.send_file(p)
            if p and inside(p, OUTPUT):             # 輸出檔案被整理到專案資料夾後，舊連結依檔名找
                hit = next(OUTPUT.rglob(glob.escape(Path(p).name)), None)
                if hit and hit.is_file():
                    return self.send_file(hit)
            return self.send_json({"error": "not allowed"}, 404)
        self.send_json({"error": "not found"}, 404)

    # ---- POST ----
    def do_POST(self):
        if not self.host_ok():
            return
        u = urlparse(self.path)
        if u.path.startswith("/api/web/ext/"):        # Lumina 自己的擴充功能：來源是 chrome-extension://，靠通行碼認
            d = self.body()
            if not WEB.ext_ok(d):
                return self.send_json({"error": "forbidden"}, 403)
            act = u.path.rsplit("/", 1)[-1]
            if act == "poll":
                job = WEB.poll(d, self.hung_up)
                try:
                    return self.send_json(job)
                except OSError:
                    return WEB.requeue(job)
            if act in ("result", "log"):
                getattr(WEB, act)(d)
            return self.send_json({"ok": True})
        if not self.local_only():
            return
        if u.path.startswith("/api/web/run/"):
            if not secrets.compare_digest(self.headers.get("X-Lumina-Web") or "", WEB_RUN_TOKEN):
                return self.send_json({"error": "forbidden"}, 403)
            return self.send_json(web_run(u.path.rsplit("/", 1)[-1], self.body()))
        if u.path.startswith("/api/web/"):
            try:
                return self.send_json({**web_post(u.path.rsplit("/", 1)[-1], self.body()), "state": WEB.state()})
            except webgem.WebError as e:
                return self.send_json({"ok": False, "kind": e.kind, "message": str(e), "state": WEB.state()})
            except (OSError, ValueError, KeyError) as e:
                return self.send_json({"ok": False, "message": f"{type(e).__name__}: {e}", "state": WEB.state()})
        if u.path == "/api/upload":
            d = self.body()
            day = UPLOADS / f"{datetime.now():%Y%m%d}"
            day.mkdir(parents=True, exist_ok=True)
            dest = day / f"{uuid.uuid4().hex[:6]}_{safe_name(d.get('name', 'file'))}"
            dest.write_bytes(base64.b64decode(d["data"].split(",", 1)[-1]))
            return self.send_json({"path": str(dest), "name": d.get("name")})
        if u.path == "/api/permission/hook":      # agy 的 hook（透過 curl）送來的工具呼叫
            try:
                payload = self.body()
            except ValueError:
                return self.send_json({"decision": "deny", "reason": "無法讀取工具呼叫"})
            return self.send_json(decide_tool(payload))
        if u.path == "/api/voice":                # 語音輸入：瀏覽器錄好的 PCM → 文字（在本機辨識）
            if not components.installed("voice"):
                return self.send_json({"need": "voice", "info": components.status()["voice"]})
            try:
                pcm = base64.b64decode(self.body().get("pcm") or "")
                if not pcm:                       # 按下麥克風時先叫醒辨識程式（第一次要載入模型）
                    threading.Thread(target=warm_voice, daemon=True).start()
                    return self.send_json({"text": ""})
                return self.send_json({"text": transcribe(pcm) if len(pcm) > 3200 else ""})
            except Exception as e:
                return self.send_json({"error": f"語音辨識失敗：{e}"})
        if u.path == "/api/stop/hook":            # agy 的 Stop hook：模型要結束前的完成檢查
            try:
                return self.send_json(decide_stop(self.body()))
            except Exception:
                return self.send_json({})
        if u.path == "/api/permission/answer":    # 介面上的授權卡：要帶事件裡的一次性 nonce（模型的指令拿不到）
            d = self.body()
            with PERM_LOCK:
                r = PENDING.get(str(d.get("id")))
                if not r or d.get("nonce") != r["nonce"]:
                    return self.send_json({"ok": False}, 403)
                if d.get("choice") == "extend":       # 延長等待，不算回答
                    r["deadline"] = min(r["deadline"] + 300, r["started"] + PERM_MAX)
                    return self.send_json({"ok": True, "left": int(r["deadline"] - time.time())})
                if r["answer"]:                       # 先到先贏
                    return self.send_json({"ok": False, "message": "已經回答過了"}, 409)
                r["answer"] = {"choice": d.get("choice"), "reason": d.get("reason", "")}
                r["event"].set()
            return self.send_json({"ok": True})
        if u.path in ("/api/jobs/create", "/api/jobs/answer", "/api/jobs/cancel", "/api/jobs/quota_rule"):
            d = self.body()
            d.pop("only_read", None)
            # 派工和回答授權要帶本機的通行碼（setting/ 裡，模型不能讀寫）；取消不會造成危險，網頁也能按
            who = helper(self.headers.get("X-Lumina-Token") or "")
            if not u.path.endswith("cancel") and who is None:
                return self.send_json({"ok": False, "message": "通行碼不對，或使用者在 Lumina 的設定裡移除了這個助手。請使用者到 設定 → AI 助手 看一下。"}, 403)
            try:
                if who and who.get("read_only"):
                    d["only_read"] = True
                    if u.path.endswith("answer") and str(d.get("decision") or "").startswith("allow"):
                        raise jobs.JobError("使用者把你設成不能改檔，所以不能同意離開沙盒。用 deny 並寫原因，或請使用者到 設定 → AI 助手 調整。")
                if u.path.endswith("create"):
                    return self.send_json({"ok": True, **create_job(d)})
                if u.path.endswith("quota_rule"):     # 助手把使用者說的額度原則記下來；設定頁看得到、改得掉
                    rule = str(d.get("rule") or "").strip()
                    if len(rule) > quota.RULE_MAX:
                        raise jobs.JobError(f"太長了，最多 {quota.RULE_MAX} 字。")
                    save_settings({"quota_rule": rule})
                    return self.send_json({"ok": True})
                if u.path.endswith("answer"):
                    JOBS.answer(str(d.get("id") or ""), str(d.get("request") or ""),
                                {k: d.get(k) for k in ("decision", "text", "reason") if d.get(k)})
                else:
                    JOBS.cancel(str(d.get("id") or ""))
                return self.send_json({"ok": True})
            except (jobs.JobError, recipes.RecipeError) as e:
                return self.send_json({"ok": False, "message": str(e)})
        if u.path in ("/api/recipes/render", "/api/recipes/save", "/api/recipes/delete"):
            d = self.body()
            pid = str(d.get("project") or "") or None
            if pid and not load_project(pid):
                return self.send_json({"ok": False, "message": "找不到這個專案"})
            try:
                if u.path.endswith("render"):       # 代入變數；有錯在這裡就擋下，不會啟動模型
                    r = recipes.render(d.get("name"), d.get("vars"), d.get("text") or "", pid)
                    return self.send_json({"ok": True, **r, "model": deep_model() if r["depth"] == "深入" else fast_model("high")})
                if u.path.endswith("save"):
                    recipes.save(d.get("name"), str(d.get("text") or ""), pid)
                else:
                    recipes.delete(d.get("name"), pid)
                return self.send_json({"ok": True})
            except (recipes.RecipeError, OSError) as e:
                return self.send_json({"ok": False, "message": str(e)})
        if u.path == "/api/code/create":          # 新增工作區：綁定一個資料夾
            d = self.body()
            err = check_work_dir(str(d.get("work_dir") or ""))
            if err:
                return self.send_json({"ok": False, "message": err})
            return self.send_json({"ok": True, **open_ws(d["work_dir"])})
        if u.path == "/api/code/delete":          # 移除工作區：資料夾本身不動，只刪掉 Lumina 裡的工作階段紀錄
            w = load_ws(self.body().get("id"))
            if w:
                for f in HISTORY.glob("*.json"):
                    try:
                        if json.loads(f.read_text(encoding="utf-8")).get("code") == w["id"]:
                            f.unlink()
                    except (OSError, ValueError):
                        pass
                import shutil
                shutil.rmtree(code_dir(w["id"]), ignore_errors=True)
            return self.send_json({"ok": True})
        if u.path == "/api/code/memory":          # 編輯 LUMINA.md（存在使用者的資料夾裡）
            d = self.body()
            w = load_ws(d.get("id"))
            if not w or not ws_dir(w):
                return self.send_json({"ok": False, "message": "找不到工作區的資料夾"})
            (Path(ws_dir(w)) / LUMINA_MD).write_text(str(d.get("text") or "")[:LUMINA_MAX], encoding="utf-8")
            return self.send_json({"ok": True})
        if u.path == "/api/checkpoint/restore":   # 把資料夾還原成某一輪開始前的樣子
            try:
                restored, moved = checkpoints.restore(str(self.body().get("id") or ""))
            except Exception as e:
                return self.send_json({"ok": False, "message": f"復原失敗：{e}"})
            return self.send_json({"ok": True, "message": f"已復原 {restored} 個檔案，"
                                   f"移走 {moved} 個這輪新增的檔案（放在 data\\checkpoints\\trash）"})
        if u.path == "/api/permissions":          # 管理「永遠允許」（只能刪除；新增只能從授權卡）
            d, p = self.body(), load_perms()
            if d.get("remove") in p["always"]:
                p["always"].remove(d["remove"])
                save_perms(p)
            return self.send_json(p)
        if u.path == "/api/mcp/save":               # 貼上 mcp.json（mcpServers 物件或整份）或用預設範本加入
            body, d = self.body(), load_mcp()
            try:
                if body.get("preset"):
                    pre = MCP_PRESETS[body["preset"]]
                    srv = json.loads(json.dumps(pre["server"]).replace("{path}", str(body.get("path", "")).replace("\\", "\\\\")))
                    if pre["needs"] and not Path(str(body.get("path", ""))).is_file():
                        return self.send_json({"ok": False, "message": f"找不到檔案：{body.get('path')}"})
                    new = {body["preset"]: srv}
                else:
                    raw = json.loads(body.get("json") or "{}")
                    new = raw.get("mcpServers", raw)
                bad = [k for k, v in new.items() if not isinstance(v, dict) or not (v.get("command") or v.get("url"))]
                if not new or bad:
                    return self.send_json({"ok": False, "message": "格式不對：每個伺服器要有 command（本機）或 url（遠端）"})
                if "lumina" in new:
                    return self.send_json({"ok": False, "message": "lumina 是內建的名稱，請換一個"})
            except (ValueError, KeyError, AttributeError) as e:
                return self.send_json({"ok": False, "message": f"讀不懂這段 JSON：{e}"})
            d["mcpServers"].update(new)
            d["disabled"] = [x for x in d["disabled"] if x not in new]
            save_mcp(d)
            return self.send_json({"ok": True, "added": list(new)})
        if u.path == "/api/mcp/toggle":
            body, d = self.body(), load_mcp()
            name = str(body.get("name", ""))
            d["disabled"] = [x for x in d["disabled"] if x != name] + ([] if body.get("enabled") else [name])
            save_mcp(d)
            return self.send_json({"ok": True})
        if u.path == "/api/mcp/delete":
            body, d = self.body(), load_mcp()
            d["mcpServers"].pop(str(body.get("name", "")), None)
            save_mcp(d)
            return self.send_json({"ok": True})
        if u.path == "/api/stop":
            stop_run(self.body().get("run_id"))
            return self.send_json({"ok": True})
        if u.path == "/api/settings":
            new = {k: v for k, v in self.body().items() if k in DEFAULT_SETTINGS}
            with SETTINGS_LOCK:
                old = load_settings()
                if "lang" in new and new["lang"] not in LANGS:
                    new["lang"] = "zh"
                if new.get("lang", old.get("lang")) != old.get("lang") and str(new.get("instructions", old["instructions"])).strip() in DEFAULT_INSTRUCTIONS.values():
                    new["instructions"] = DEFAULT_INSTRUCTIONS[new["lang"]]
                s = save_settings(new)
            return self.send_json({**s, "web_on": web_on()})
        if u.path == "/api/assistants":
            d = self.body()
            act, kind = str(d.get("act") or ""), str(d.get("id") or "")
            if kind not in assistants.KINDS:
                return self.send_json({"ok": False, "message": "不認得的助手"})
            out = ASSIST.add(kind) if act == "add" else {}
            if act == "read_only":
                ASSIST.change(kind, bool(d.get("value")))
            if act == "remove":
                out = {"undo": ASSIST.setup(kind)["undo"]}
                ASSIST.remove(kind)
            return self.send_json({"ok": True, **out, "items": ASSIST.public()})
        if u.path == "/api/agy_install":
            if agy_installed():
                return self.send_json({"ok": False, "message": "已經安裝了。"})
            install_agy()
            return self.send_json({"ok": True})
        if u.path in ("/api/quit", "/api/uninstall"):
            with RUNS_LOCK:
                busy = any(p.poll() is None for p in RUNS.values()) or bool(_busy_ids())
            if busy and not self.body().get("force"):
                return self.send_json({"ok": False, "busy": True})
            if u.path.endswith("uninstall"):          # 確認視窗由解除安裝程式自己開，也由它關掉 Lumina
                subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(ROOT / "tools" / "uninstall.ps1")],
                                 cwd=str(Path.home()), creationflags=NO_WINDOW | 0x01000000, close_fds=True)
                return self.send_json({"ok": True})
            self.send_json({"ok": True})
            threading.Timer(0.5, lambda: os._exit(0)).start()
            return
        if u.path == "/api/agy_account/switch":
            err = switch_account()
            return self.send_json({"ok": not err, "message": err})
        if u.path.startswith("/api/tidy/"):
            d, act = self.body(), u.path.rsplit("/", 1)[1]
            ids = [str(i) for i in d.get("ids") or []]
            if act == "clean":
                return self.send_json({"ok": True, **TIDY.clean_leftovers()})
            if act not in ("move", "keep", "restore", "purge") or not ids:
                return self.send_json({"ok": False, "message": "沒有選任何對話。"})
            n = TIDY.purge(ids=ids) if act == "purge" else getattr(TIDY, act)(ids)
            return self.send_json({"ok": True, "count": n})
        if u.path == "/api/delete":               # 直接刪除（自動化腳本清自己的對話用）；網頁上的刪除走 /api/tidy/move，可以復原
            cid = self.body().get("id", "")
            h = load_hist(cid)
            remove_transcript(h)
            drop_brain(cid)                           # agy 為這段對話留的暫存（讀過的 PDF 副本等）一起清掉
            p = hist_path(cid)
            if p.exists():
                p.unlink()
            freed = drop_attachments(h) if h else 0   # 只有這段對話用到的附件一起刪掉
            return self.send_json({"ok": True, "freed": freed})
        if u.path == "/api/rename":
            d = self.body()
            title = (d.get("title") or "").strip()
            with HIST_LOCK:
                h = load_hist(d.get("id", ""))
                if not h or not title:
                    return self.send_json({"error": "not found"}, 404)
                h["title"], h["renamed"] = title[:80], True     # 手動改過名稱：自動標題不再覆蓋
                write_hist(h)
            return self.send_json({"ok": True})
        if u.path == "/api/move":                 # 把對話移到另一個專案（"" = 一般對話）
            d = self.body()
            cid, pid = str(d.get("id") or ""), str(d.get("project") or "")
            if cid in ACTIVE:
                return self.send_json({"ok": False, "message": "這段對話正在回答中，等它結束再移動。"})
            if pid and not load_project(pid):
                return self.send_json({"ok": False, "message": "找不到這個專案"})
            with HIST_LOCK:
                h = load_hist(cid)
                if not h or h.get("code"):
                    return self.send_json({"ok": False, "message": "找不到這段對話（Code 區的對話不能移到專案）"})
                remove_transcript(h)                  # 舊專案資料夾裡的 Markdown 副本一起拿掉
                h["project"] = pid or None
                write_hist(h)
                write_transcript(h)
            return self.send_json({"ok": True})
        if u.path.startswith("/api/project/"):
            return self.project_action(u.path.rsplit("/", 1)[1], self.body())
        if u.path == "/api/chat":
            self.busy = set()
            try:
                return self.chat(self.body())
            finally:
                BUSY.difference_update(self.busy)
                HELD.pop(id(self), None)
                WEB.release(getattr(self, "run_id", None))
        if u.path == "/api/update/install":
            return self.install_update()
        if u.path == "/api/open_folder":          # 在檔案總管打開輸出、背景圖片、設定等資料夾
            folder = FOLDERS.get(self.body().get("which"))
            if not folder:
                return self.send_json({"ok": False, "message": "不認得的資料夾"})
            folder.mkdir(parents=True, exist_ok=True)
            open_folder_front(folder)
            return self.send_json({"ok": True, "path": str(folder)})
        if u.path == "/api/components/install":
            return self.install_component(self.body().get("id"))
        if u.path == "/api/components/cancel":
            ev = INSTALLING.get(self.body().get("id"))
            if ev:
                ev.set()
            return self.send_json({"ok": True})
        if u.path == "/api/components/remove":
            cid = self.body().get("id")
            if cid in components.COMPONENTS and cid not in INSTALLING:
                components.remove(cid)
            return self.send_json({"ok": True, **components.status()})
        if u.path == "/api/typst/compile":       # 剛裝好 Typst：把等著的 .typ 編譯掉
            if not components.installed("typst"):
                return self.send_json({"ok": False, "message": "Typst 還沒安裝"})
            d = self.body()
            results = compile_files(d.get("files") or [])
            if d.get("conversation_id") and any(r["ok"] for r in results):
                with HIST_LOCK:             # 把 PDF 連結補進那段對話的最後一則回答
                    h = load_hist(d["conversation_id"])
                    if h and h["messages"] and h["messages"][-1]["role"] == "assistant":
                        h["messages"][-1]["text"] = h["messages"][-1]["text"].rstrip() + "\n\n" + pdf_links(results)
                        write_hist(h)
            return self.send_json({"ok": True, "results": results, "links": pdf_links(results)})
        if u.path == "/api/suggest":
            d = self.body()
            try:
                return self.send_json({"ok": True, "text": suggest_next(d.get("q") or "", d.get("a") or "")})
            except RuntimeError as e:
                return self.send_json({"ok": False, "message": str(e)})
        if u.path == "/api/agy_update":
            return self.send_json(agy_update_now())
        if u.path == "/api/export":                # 目前對話存成 Markdown 到 output
            h = load_hist(self.body().get("id", ""))
            if not h:
                return self.send_json({"ok": False, "message": "找不到這段對話"})
            dest = export_markdown(h, out_dir(load_project(h.get("project"))))
            return self.send_json({"ok": True, "name": dest.name, "path": str(dest)})
        if u.path == "/api/backup":
            dest = backup_all()
            return self.send_json({"ok": True, "name": dest.name, "path": str(dest),
                                   "size": human_size(dest.stat().st_size)})
        if u.path == "/api/import":
            try:
                added, skipped = import_backup(base64.b64decode(self.body()["data"].split(",", 1)[-1]))
            except Exception as e:
                return self.send_json({"ok": False, "message": f"匯入失敗（不是有效的備份檔？）：{e}"})
            sync_transcripts()
            return self.send_json({"ok": True, "added": added, "skipped": skipped})
        if u.path == "/api/backgrounds/upload":    # 從設定面板直接加入背景圖片
            d = self.body()
            name = safe_name(d.get("name", "background.png"))
            if Path(name).suffix.lower() not in BG_EXTS:
                return self.send_json({"ok": False, "message": "只接受圖片檔（png、jpg、webp、gif、bmp）"})
            dest, stem, suf, n = BG_DIR / name, Path(name).stem, Path(name).suffix, 2
            while dest.exists():
                dest = BG_DIR / f"{stem} ({n}){suf}"
                n += 1
            dest.write_bytes(base64.b64decode(d["data"].split(",", 1)[-1]))
            return self.send_json({"ok": True, "name": dest.name})
        if u.path == "/api/shortcut/create":
            try:
                lnk = create_shortcut()
                return self.send_json({"ok": True, "path": str(lnk)})
            except Exception as e:
                return self.send_json({"ok": False, "message": f"建立捷徑失敗：{e}"})
        self.send_json({"error": "not found"}, 404)

    def install_component(self, cid):
        """下載安裝元件，用串流回報進度（介面上的卡片會即時顯示）。"""
        if cid not in components.COMPONENTS:
            return self.send_json({"ok": False, "message": "不認得的元件"})
        if cid in INSTALLING:
            return self.send_json({"ok": False, "message": "已經在下載中"})
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.end_headers()
        cancel = INSTALLING[cid] = threading.Event()
        last = [0.0]

        def emit(obj):
            try:
                self.wfile.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
                self.wfile.flush()
            except OSError:
                cancel.set()                 # 頁面關掉了：停止下載

        def progress(done, total, msg=""):
            if time.time() - last[0] > 0.3 or done >= total:
                last[0] = time.time()
                emit({"event": "progress", "done": done, "total": total, "msg": msg})
        try:
            components.install(cid, progress, cancel)
            emit({"event": "done", "ok": True})
        except components.Cancelled:
            emit({"event": "done", "ok": False, "cancelled": True, "message": "已取消下載"})
        except Exception as e:
            emit({"event": "done", "ok": False, "message": f"安裝失敗：{e}"})
        finally:
            INSTALLING.pop(cid, None)

    def install_update(self):
        with RUNS_LOCK:
            busy = any(p.poll() is None for p in RUNS.values())
        if busy:
            return self.send_json({"ok": False, "message": "還有回覆在生成中，等它完成再更新。"})
        info = updater.check(force=True)
        if not info.get("available"):
            return self.send_json({"ok": False, "message": info.get("error") or "已經是最新版。"})
        try:
            zip_path = updater.download(info, DATA / "update_download.zip")
            new_version = updater.apply(zip_path, ROOT)
        except Exception as e:
            return self.send_json({"ok": False, "message": f"更新失敗，程式維持舊版：{e}"})
        finally:
            (DATA / "update_download.zip").unlink(missing_ok=True)
        self.send_json({"ok": True, "version": new_version})
        restart_later()

    def project_action(self, action, d):
        if action == "create":
            pr = {"id": uuid.uuid4().hex[:12], "name": (d.get("name") or "新專案").strip()[:60],
                  "instructions": "", "created": time.time()}
            save_project(pr)
            sync_skills(proj_dir(pr["id"]))
            return self.send_json(pr)
        pr = load_project(d.get("id"))
        if not pr:
            return self.send_json({"error": "project not found"}, 404)
        if action == "update":
            if isinstance(d.get("memory"), str) and len(d["memory"].strip()) > MEMORY_MAX:
                return self.send_json({"ok": False, "message": f"專案記憶最多 {MEMORY_MAX} 字（目前 {len(d['memory'].strip())} 字），請刪減後再儲存。"})
            old_out = out_dir(pr, create=False)
            if d.get("mode") in ("chat", "work"):
                if d["mode"] == "work":
                    err = check_work_dir(str(d.get("work_dir") or ""))
                    if err:
                        return self.send_json({"ok": False, "message": f"工作資料夾：{err}"})
                    pr["work_dir"] = str(Path(d["work_dir"]).resolve())
                pr["mode"] = d["mode"]
            for k in ("name", "instructions", "memory"):
                if isinstance(d.get(k), str):
                    pr[k] = d[k].strip()[:60] if k == "name" else d[k]
            if isinstance(d.get("memory_auto"), bool):
                pr["memory_auto"] = d["memory_auto"]
            if not pr["name"]:
                pr["name"] = "未命名專案"
            new_out = out_dir(pr, create=False)
            if old_out != new_out and old_out.is_dir() and not new_out.exists():   # 專案改名：輸出資料夾跟著改
                try:
                    old_out.rename(new_out)
                except OSError:
                    pass
            save_project(pr)
            return self.send_json(pr)
        if action == "rebuild_memory":     # 用這個專案所有對話重新整理記憶（會等整理完才回應）
            material = all_conversations_material(pr["id"])
            if not material:
                return self.send_json({"ok": False, "message": "這個專案還沒有對話"})
            ok, msg = update_memory(pr["id"], material)
            return self.send_json({"ok": ok, "message": msg, **(load_project(pr["id"]) or {})})
        files_dir = proj_dir(pr["id"]) / "files"
        if action == "upload":
            name = safe_name(d.get("name", "file"))
            dest, stem, suf, n = files_dir / name, Path(name).stem, Path(name).suffix, 2
            while dest.exists():   # 同名就加 (2)、(3)…
                dest = files_dir / f"{stem} ({n}){suf}"
                n += 1
            dest.write_bytes(base64.b64decode(d["data"].split(",", 1)[-1]))
            return self.send_json({"name": dest.name})
        if action == "delete_file":
            f = files_dir / safe_name(d.get("name", ""))
            if f.is_file() and inside(f, files_dir):
                f.unlink()
            return self.send_json({"ok": True})
        if action == "delete":
            import shutil
            # 專案的對話紀錄移回「一般對話」，不刪除
            for p in HISTORY.glob("*.json"):
                try:
                    h = json.loads(p.read_text(encoding="utf-8"))
                    if h.get("project") == pr["id"]:
                        h["project"] = None
                        p.write_text(json.dumps(h, ensure_ascii=False, indent=1), encoding="utf-8")
                except Exception:
                    pass
            shutil.rmtree(proj_dir(pr["id"]), ignore_errors=True)
            return self.send_json({"ok": True})
        return self.send_json({"error": "unknown action"}, 404)

    def chat(self, d):
        text, files = d.get("text", ""), d.get("files", [])
        files = [f for f in files if inside(f, ROOT)]
        model, cid = d.get("model"), (None if d.get("redteam_for") else d.get("conversation_id"))
        # 舊分頁還選著已下架的模型：直接改用替代模型，不浪費時間重試；沒選模型就用預設，不要交給 agy 自己挑
        asked, model = model, (model if engine(model) != "agy"        # 本地模型、網頁版不在 agy 的清單裡
                               else (replacement_model(model, available_ids()) or fast_model("high")) if agy_installed() else spare_model() or model)
        if cid and not d.get("code") and not d.get("project"):     # 接著舊對話、呼叫端沒說是哪裡的：照對話原本的工作區或專案
            cur = load_hist(cid) or {}
            d = {**d, "code": cur.get("code"), "project": cur.get("project")}
        ws = load_ws(d.get("code"))          # Lumina Code 的工作區（對話只屬於工作區或專案其中一個）
        plan = bool(d.get("plan")) and bool(ws)      # 規劃模式：這一輪只寫 SPEC.md，不寫程式
        # 找碴：開一段新對話，只拿到使用者的需求和 SPEC.md（不帶寫程式時的思路），專門寫測試把程式弄壞
        red = bool(d.get("redteam_for")) and bool(ws)
        if red:
            orig = load_hist(d["redteam_for"]) or {}
            asks = [m["text"] for m in orig.get("messages", []) if m["role"] == "user" and m.get("text")]
            text = REDTEAM_TASK.format(request="\n---\n".join(asks[-6:])[:6000] or "（沒有紀錄）",
                                       spec="工作資料夾裡有 SPEC.md，先讀它。" if (Path(ws_dir(ws)) / "SPEC.md").exists()
                                       else "這個專案沒有 SPEC.md，從使用者的需求推出程式該做到什麼。")
            d["conversation_id"], d["fork"] = None, None
        role = "redteam" if red else ("plan" if plan else "")
        # 別的程式直接送來的工作，通常做完就刪，沒有人看標題；取一次要約 14,000 tokens 的主帳額度。
        # lumina_ask 派的（listed）會留在清單裡給人找，照樣取。呼叫端自己給了標題就用它的，都不用取。
        title = given_title(d)
        script = bool(title) or (bool(d.get("job")) and not d.get("listed"))
        pr = None if ws else load_project(d.get("project"))
        # 重問 / 編輯：fork = {"from": 舊對話 id, "keep": 保留前幾則訊息}
        fork, old, prior = d.get("fork"), None, []
        compacting = False
        if cid and not fork:                # 上一輪發現對話太長：這次先壓縮前文，開新的 agy 對話接手
            cur = load_hist(cid)
            # 以前（v2.4.6 以前）agy 對話也會被標記壓縮；現在只有本地模型才壓縮，agy 交給它自己的自動壓縮
            if cur and cur.get("compact") and cur.get("messages") and str(model or "").startswith(LOCAL_PREFIX):
                old, prior, cid, compacting = cur, cur["messages"], None, True
                ws = load_ws(cur.get("code")) or ws
                pr = None if ws else (load_project(cur.get("project")) or pr)
        handover = ""
        if cid and not fork and not compacting:       # 中途在「網頁版」和其他模型之間切換：開新的對話，由 Lumina 把前文帶過去
            cur = load_hist(cid)
            if cur and cur.get("messages") and engine(cur.get("model")) != engine(model) and "web" in (engine(cur.get("model")), engine(model)):
                handover = web_handover(cid) if engine(cur.get("model")) == "web" else ""
                old, prior, cid = cur, cur["messages"], None
                ws = load_ws(cur.get("code")) or ws
                pr = None if ws else (load_project(cur.get("project")) or pr)
        if fork:
            old = load_hist(fork.get("from") or "")
            if old:
                keep = max(0, min(int(fork.get("keep") or 0), len(old["messages"])))
                prior = old["messages"][:keep - keep % 2]        # 保持「使用者／AI」成對
                cid = None
                ws = load_ws(old.get("code"))
                pr = None if ws else load_project(old.get("project"))
        is_new = not cid and not old
        # Code 工作區可以另外「參考」一個專案：用它的指示、記憶和檔案（只能讀），對話還是屬於工作區
        ref = None
        if ws and not red:
            before = old or (load_hist(cid) if cid else None) or {}
            ref = load_project(d.get("project")) or load_project(before.get("ref"))
        know = pr or ref
        instructions = None
        if not cid:   # 新對話：附上常駐指示（＋專案指示）
            web = engine(model) == "web"
            instructions = load_settings()["instructions"] + STYLE_HINT + ("" if web else RESEARCH_HINT)
            if know and know.get("instructions", "").strip():
                instructions += f"\n\n[這個專案的指示]\n{know['instructions'].strip()}"
            if know and know.get("memory", "").strip():
                instructions += ("\n\n[專案記憶] 以下是之前在這個專案的其他對話中累積的重點（可能不完整，"
                                 "和使用者現在說的衝突時以使用者為準）。記憶是讓你了解使用者（程度、偏好、背景），"
                                 "用來調整說明的方式和深淺；產出的回答和文件只寫使用者這次要的主題，"
                                 "不要把使用者的個人背景（研究方向、實驗室、工作）另外寫成延伸段落或「連結」章節，除非使用者要求。"
                                 f"\n{clip_memory(know['memory'].strip())}")
            if ws and ws_dir(ws) and not web:
                instructions += env_block(ws)
            if plan:
                instructions += PLAN_HINT
            if red:
                instructions += REDTEAM_HINT
            mem = lumina_memory(ws) if ws else ""
            if mem:
                instructions += LUMINA_HINT.format(path=Path(ws_dir(ws)) / LUMINA_MD, content=mem)
            if prior:
                instructions += "\n\n" + (compact_block(prior) if compacting or len(prior) > 12 else history_block(prior))
            if handover:
                instructions += (f"\n\n[接手的工作] 前面由 Gemini 網頁版做到一半，過程（要過的檔案內容、它的回覆、已經改過的檔案）在 {handover}。"
                                 "先讀這個檔案，從中斷的地方繼續，做過的不要重做。")
        wd = ws_dir(ws) if ws else None
        extra_hint = ((SEARCH_HINT if d.get("search") else "") + TOOLS_HINT
                      + (WORK_HINT.format(dir=wd) if wd else OUTPUT_HINT.format(dir=out_dir(pr)))
                      + (SANDBOX_HINT if engine(model) == "agy" and SANDBOX.known() else ""))
        prompt = build_prompt(text + extra_hint, files, instructions,
                              project_block(know, cid or (old and old["id"])) if know else "")
        if engine(model) == "web":
            home = wd or str(proj_dir(pr["id"]) if pr else out_dir(pr))
            hint = WEB_HINT.format(where=f"工作資料夾是 {wd}，可以修改。" if wd else "", base=home, out=wd or out_dir(pr)) if not cid else ""
            prompt = "\n".join(([f"[使用者的常駐指示]\n{instructions}\n"] if instructions else []) + [
                (text or "請看附件。") + ("\n\n（使用者的附件已經附在這一則）" if files else "") + hint
                + (project_block(know, cid or (old and old["id"])) if know else "")])
        # agy 1.3.3 起讀工作區以外的檔案需要授權（非互動模式會直接拒絕），
        # 專案對話在專案資料夾裡跑，附件卻在 uploads：把 uploads 加進工作區
        # output：讓 AI 能把產生的檔案存進去。主目錄在 agy 的「信任工作區」裡，檔案修改預設要人工審查，
        # 非互動模式沒辦法審查就會被拒；accept-edits 只對工作區（cwd + --add-dir）內有效，主目錄其他地方照樣不能改
        work_dir = wd                           # Lumina Code：模型可以修改這個資料夾、執行指令（每次詢問）
        cmd = [agy_exe(), "-p", prompt, "--output-format", "stream-json",
               "--add-dir", str(UPLOADS), "--add-dir", str(OUTPUT), "--mode", "accept-edits"]
        if work_dir:
            cmd += ["--add-dir", work_dir]
        ref_dir = str(proj_dir(ref["id"])) if ref else None
        if ref_dir:
            cmd += ["--add-dir", ref_dir]
        if model:
            cmd += ["--model", model]
        # 不傳 --effort：模型 ID 本身已含強度（如 -high），另外加會衝突，Claude 也不支援
        if cid:
            cmd += ["--conversation", cid]
        local = bool(model and model.startswith(LOCAL_PREFIX))
        run_env = None

        run_id = self.run_id = uuid.uuid4().hex
        started = time.time()                       # 用來找出這輪 Nano Banana 新生成的圖片
        # 專案對話在專案資料夾裡跑，模型也能自己列出/搜尋檔案；工作區在自己的內部資料夾跑（放 hooks，不弄髒使用者的資料夾）
        cwd = code_dir(ws["id"]) if ws else (proj_dir(pr["id"]) if pr else WORK)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        emit_lock = threading.Lock()

        timeline = []                  # 這輪的過程（思考、工具、授權），依發生順序存進對話紀錄

        def emit(obj):                 # 授權請求會從另一個執行緒送進來，所以要上鎖
            ev = obj.get("event")
            su = obj.get("step_update") or {}
            if su.get("step_type") == "tool" and su.get("state") == "ACTIVE":
                timeline.append({"k": "tool", "tool": su.get("tool_name"),
                                 "params": (su.get("tool_info") or {}).get("parameters")})
            elif ev == "thinking":
                timeline.append({"k": "think", "text": obj.get("text")})
            elif ev == "file_note":
                timeline.append({"k": "note", "text": obj.get("text")})
            elif ev == "unknown_tool":
                timeline.append({"k": "unknown", "tool": obj.get("tool")})
            elif ev == "stop_check":
                timeline.append({"k": "stop", "left": obj.get("left")})
            elif ev == "permission_done":
                timeline.append({"k": "perm", "command": obj.get("command"), "decision": obj.get("decision"),
                                 "note": obj.get("note")})
            with emit_lock:
                try:
                    self.wfile.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
                    self.wfile.flush()
                except OSError:
                    pass

        if work_dir and not d.get("job") and not d.get("read_only"):       # 先登記再看有沒有派來的工作：兩邊同時開始時，至少有一邊看得到另一邊
            HELD[id(self)] = work_dir
            for j in JOBS.sharing(work_dir):
                emit({"event": "folder_shared", "who": j.get("caller") or "其他助手", "text": (j.get("prompt") or "")[:40]})
        write_hooks(cwd)               # 每次都重寫：模型就算改掉了 hooks.json 也會被還原
        if engine(model) == "agy":              # 指令關在沙盒裡；專案的檔案和派工指定的驗收檔，指令也不能改
            cmd += sandbox.args(cwd, [ROOT / "tools", ROOT / "components", ROOT / "runtime", DATA / "bin"],
                                [*(d.get("locked") or []), *([work_dir] if work_dir and d.get("read_only") else []), *([proj_dir(pr["id"]) / "files"] if pr and not work_dir else [])])
        if work_dir:
            write_agents(cwd)          # 找碴子代理（模型自己決定什麼時候呼叫）
            (Path(work_dir) / ".agents" / "lumina_todos.json").unlink(missing_ok=True)   # 任務清單跟工具伺服器一樣每輪重來
        write_mcp(cwd, work_dir, ref_dir)       # Lumina 的工具伺服器（Code 區才帶工作資料夾：截圖、虛擬環境只能在那裡用）
        if local:                      # 本地模型：改跑 local_backend.py；還沒裝 SDK 就跳出同意卡
            if not components.installed("agsdk"):
                emit({"event": "need_component", "id": "agsdk", "info": components.status()["agsdk"], "files": []})
                emit({"event": "done", "conversation_id": cid, "code": -1,
                      "error": "要用本地模型，需要先下載 Antigravity SDK。請在上面的卡片按下載，完成後按「↻ 重新回答」。"})
                return
            cmd, run_env = local_cmd(prompt, model, cwd, work_dir, cid, ref_dir)
        web = engine(model) == "web"
        if web:
            cmd, run_env = web_cmd(prompt, model, cwd, work_dir, cid, files, ref_dir)
        try:                           # 檢查點：記下模型這輪可以改到的資料夾，改壞了可以復原
            snap = checkpoints.take([work_dir] if work_dir else [cwd, out_dir(pr)])
        except Exception:
            snap = None
        if cid:
            ACTIVE[cid] = {"emit": emit, "cwd": str(cwd), "run_id": run_id, "work_dir": work_dir, "plan": plan, "role": role, "sandbox": engine(model) == "agy", "read_only": bool(d.get("read_only")), "account": d.get("account"),
                           "ref_dir": ref_dir, "locked": d.get("locked"), "job": d.get("job")}
            self.busy.add(cid); BUSY.add(cid)
        emit({"event": "run", "run_id": run_id})
        for note in ([] if d.get("job") else precheck(files, bool(work_dir))):      # 派工的在交出去之前就檢查過了
            emit({"event": "file_note", "text": note})
        if compacting:
            emit({"event": "compacted", "count": len(prior)})
        if asked and model != asked:
            emit({"event": "model_switched", "from": asked, "to": model})
        # agy 1.3.3 的模型目錄時有時無（同一個模型大約一半的機率被判定「不存在」），
        # 這種失敗在驗證階段就發生、不耗額度，所以自動重試幾次
        for attempt in range(1, MODEL_RETRIES + 1):
            try:
                proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, env=run_env)
                die_with_me(proc)
            except OSError as e:
                emit({"event": "done", "conversation_id": cid, "code": -1,
                      "error": AGY_MISSING if isinstance(e, FileNotFoundError) else f"無法執行 agy：{e}"})
                return
            with RUNS_LOCK:
                RUNS[run_id] = proc
            first = proc.stdout.readline()
            busy = b"UNAVAILABLE" in first and b"503" in first     # Google 暫時忙碌（常見，過幾秒就好）
            if b"invalid model selection" not in first and not busy:
                break                          # 正常開始，往下照常串流
            rest = proc.stdout.read()
            proc.wait()
            text_out = (first + rest).decode("utf-8", errors="replace")
            if attempt == MODEL_RETRIES or run_id in STOPPED:
                proc = None
                pre_output = text_out
                break
            emit({"event": "retry", "attempt": attempt, "max": MODEL_RETRIES, "busy": busy})
            time.sleep(4 if busy else 2)

        reply, steps, new_cid, raw_other, denied = "", [], cid, [], []
        web_error, web_halt, web_uncertain, agy_error = None, None, False, None
        failed_tool, mcp_names = None, list(load_mcp()["mcpServers"])
        turn_tok = None                                  # 這一輪用掉的 tokens（存進紀錄，重新開對話時顯示）
        compact_next = False
        think_stop, thoughts = [], []          # 思考過程：讀 agy 紀錄檔的執行緒何時停止、讀到的內容
        if proc is None:                        # 重試用完仍失敗：把 agy 的輸出當成錯誤訊息
            raw_other = [l for l in pre_output.splitlines() if l.strip()]
            lines = []
            returncode = 1
        else:
            lines = [first] if first else []
        if proc is not None:
            import itertools
            lines = itertools.chain(lines, proc.stdout)
        for raw in lines:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                raw_other.append(line)
                emit({"event": "log", "text": line})
                continue
            if ev.get("event") == "init":
                new_cid = ev.get("conversation_id") or new_cid
                remember_run(new_cid)
                ACTIVE[new_cid] = {"emit": emit, "cwd": str(cwd), "run_id": run_id, "work_dir": work_dir, "plan": plan, "sandbox": engine(model) == "agy", "read_only": bool(d.get("read_only")), "account": d.get("account"),
                                   "role": role, "ref_dir": ref_dir, "locked": d.get("locked"), "job": d.get("job")}
                self.busy.add(new_cid); BUSY.add(new_cid)
                if is_new and new_cid:          # 新對話：馬上出現在左側清單，標題也先用問題產生
                    save_pending(new_cid, {"role": "user", "text": text, "files": files, "t": started},
                                 pr["id"] if pr else None, ws["id"] if ws else None, model, plain=script, title=title)
                    if not script:
                        threading.Thread(target=auto_title, args=(new_cid, text, ""), daemon=True).start()
                    emit({"event": "conv_created", "conversation_id": new_cid})
                if not think_stop:              # 開始讀 agy 的紀錄檔，把思考過程即時送到畫面
                    threading.Thread(target=tail_thinking, args=(new_cid, emit, think_stop, thoughts), daemon=True).start()
                    think_stop.append(True)
            su = ev.get("step_update") or {}
            if su.get("step_type") == "tool":       # 畫面和對話紀錄也用統一後的名稱與參數
                info = su.get("tool_info") or {}
                name, params = tool_norm.normalize(su.get("tool_name"), info.get("parameters"), mcp_names)
                su["tool_name"], su["tool_info"] = name, {**info, "parameters": params}
                if su.get("state") == "ERROR":
                    failed_tool = name
            if su.get("step_type") == "agent_response" and su.get("text_delta"):
                reply += su["text_delta"]
            if su.get("step_type") == "tool" and su.get("state") == "ACTIVE":
                steps.append({"tool": su.get("tool_name"), "params": (su.get("tool_info") or {}).get("parameters")})
            if ev.get("event") == "result":
                r = ev.get("result") or {}
                new_cid = r.get("conversation_id") or new_cid
                # agy 的 tokens 是整段對話的累計值：記下上次的累計，換算成這次用掉的量
                u = r.get("usage") or {}
                if new_cid and isinstance(u.get("total_tokens"), int):
                    u["turn_tokens"] = turn_tokens(new_cid, u["total_tokens"])
                    # 只有本地模型才由 Lumina 壓縮。agy 自己有自動壓縮（照模型的 context window，保留圖片和讀過的檔案）；
                    # 而且 turn_tokens 是這一輪「所有模型呼叫」的總和，不是對話長度：查 30 次資料就超過 10 萬，
                    # 以前會讓每一輪都被壓縮、開新的 agy 對話，模型每次都得重讀全部附件（一輪 7～11 分鐘）。
                    compact_next = str(model or "").startswith(LOCAL_PREFIX) and u["turn_tokens"] > COMPACT_AT
                turn_tok = u.get("turn_tokens") or u.get("total_tokens") or turn_tok
                if web:
                    web_error, web_halt, web_uncertain = r.get("error"), r.get("web_halt"), bool(r.get("web_uncertain"))
                reply, agy_error = r.get("response") or reply, None if web else r.get("error")
                denied = [a.get("display_name") or a.get("action") for a in r.get("denied_actions") or []]
                if denied and failed_tool:          # 讀寫檔、指令、MCP 都由上面的判斷負責；其他被 agy 拒絕的記下來，「重新回答」時才不會又整輪沒有回答
                    AUTO_DENIED.update({failed_tool} - {"read_file", "write_file", "edit_file", "run_command", "call_mcp_tool"})
            emit(ev)
        if proc is not None:
            proc.wait()
            returncode = proc.returncode
        with RUNS_LOCK:
            RUNS.pop(run_id, None)
        think_stop.append("done")             # 停止讀思考過程
        STOPPED.discard(run_id)
        for k in [k for k, v in ACTIVE.items() if v["run_id"] == run_id]:
            ACTIVE.pop(k, None)

        # Nano Banana 生成的圖片：從 agy 的暫存搬到 output，直接接在回答後面顯示
        images = collect_images(new_cid, started, Path(work_dir) if work_dir else out_dir(pr)) if new_cid else []
        if images:
            # 路徑要編碼：「AI sandbox」這種有空格的路徑會讓 Markdown 的圖片語法斷掉
            shown = "\n\n".join(f"![{p.stem}](file:///{quote(p.as_posix(), safe=':/')})" for p in images)
            names = "、".join(p.name for p in images)
            where = f"工作資料夾 {Path(work_dir).name}" if work_dir else f" output／{out_dir(pr).name}"
            for p in images:      # 模型自己寫的圖片連結指向 agy 暫存（已經搬走）：拿掉，改用下面正確的
                reply = re.sub(r"!\[[^\]]*\]\([^)]*" + re.escape(p.stem) + r"[^)]*\)\n?", "", reply)
            reply = (reply.rstrip() + "\n\n" if reply.strip() else "") + f"{shown}\n\n🖼 已存到{where}：{names}"
            emit({"event": "images", "paths": [str(p) for p in images], "reply": reply})
        # PDF：這輪 AI 在 output 寫了 .typ → 有 Typst 就編譯；沒有就請介面詢問要不要下載
        typs = new_typ_files(started) if returncode == 0 else []
        if typs and components.installed("typst"):
            results = compile_files(typs)
            fixed_notes = []
            # 編譯失敗：在背景請模型修正再重新編譯（最多 2 次），修正過程不顯示在對話裡
            for attempt in (1, 2, 3):          # Typst 一次只回報一個錯誤，錯好幾處時要多修幾輪
                failed = [r for r in results if not r["ok"]]
                if not failed or not new_cid or web:       # 網頁版的對話不能交給 agy 修
                    break
                for r in failed:
                    emit({"event": "pdf_fixing", "attempt": attempt, "name": r["name"]})
                    reason = error_summary(r["error"])
                    fix_typst(new_cid, cwd, model, r)
                    again = compile_files([r["typ"]])[0]
                    results[results.index(r)] = again
                    if again["ok"]:
                        fixed_notes.append(f"{r['name']} 第一次排版時有語法錯誤（{reason}），已自動修正後重新產生。")
            # 看成品檢查：模型只讀 .typ 時看不出頁數、版面、括號位置等問題，所以把每頁轉成圖片給它看（最多 2 輪）
            if new_cid and not web and load_settings().get("pdf_verify", True):
                for i, r in enumerate(results):
                    if not r["ok"]:
                        continue
                    for attempt in (1, 2):
                        emit({"event": "pdf_checking", "attempt": attempt, "name": r["pdf_name"]})
                        backup = Path(r["typ"]).read_text(encoding="utf-8", errors="replace")
                        changed, note = verify_pdf(cwd, model, r, text)
                        if not changed:
                            break
                        again = compile_files([r["typ"]])[0]
                        if not again["ok"]:              # 修正反而編譯失敗：還原原始檔，保留修正前的 PDF
                            Path(r["typ"]).write_text(backup, encoding="utf-8")
                            fixed_notes.append(f"檢查 {r['pdf_name']} 時嘗試修正但產生語法錯誤，保留修正前的版本。")
                            break
                        results[i] = r = again
                        fixed_notes.append(f"檢查成品後修正了 {r['pdf_name']}：{note or '版面或內容的問題'}")
            links = pdf_links(results)
            if links:
                reply = reply.rstrip() + "\n\n" + links
            if fixed_notes:
                reply += "\n\n" + "\n".join(f"> ⚙ {n}" for n in fixed_notes)
            still = [r for r in results if not r["ok"]]
            if still:
                reply += "\n\n" + "\n".join(f"> ⚠ {r['name']} 自動修正 3 次仍無法排版（{error_summary(r['error'])}），"
                                            f".typ 原始檔在該輸出資料夾的 {TYP_SRC}，可以請我再修正一次。" for r in still)
            emit({"event": "pdf", "results": results, "reply": reply})
        elif typs:
            emit({"event": "need_component", "id": "typst", "info": components.status()["typst"],
                  "files": [str(p) for p in typs]})
        # 工作模式：改過的程式檔自動編譯檢查，有錯就在背景請模型修（最多 2 次），像 PDF 的編譯修正
        if work_dir and snap and new_cid and returncode == 0:
            try:
                touched = [Path(c["path"]) for c in checkpoints.changes(snap) if c["kind"] != "deleted"]
            except Exception:
                touched = []
            notes = []
            for f in [p for p in ([] if web else touched) if p.suffix.lower() in CODE_CHECKS and command_guard._inside(p, [Path(work_dir)])]:
                for attempt in (0, 1, 2):
                    err = check_code(f)
                    if err is None or not err:
                        if attempt:
                            notes.append(f"> ⚙ {f.name} 第一次編譯有錯誤，已自動修正並重新檢查通過。")
                        break
                    if attempt == 2:
                        notes.append(f"> ⚠ {f.name} 自動修正 2 次後仍無法編譯：{err.splitlines()[0][:150]}")
                        break
                    emit({"event": "code_fixing", "attempt": attempt + 1, "name": f.name})
                    fix_code(new_cid, cwd, model, f, err, work_dir, role=role)
            # 驗收：有登記驗收指令、這輪又改了檔案，就由介面重跑一次（不採信模型自己說通過），沒過交回去修
            if touched and (Path(work_dir) / ".agents" / "lumina_acceptance.json").exists():
                emit({"event": "accept_checking"})   # 畫面顯示「重跑驗收中」，不然看起來像已經結束
            acc = run_acceptance(work_dir) if touched else None
            for attempt in (1, 2):
                if acc is None or acc[0] or web or "被修改過" in acc[1]:
                    break
                emit({"event": "code_fixing", "attempt": attempt, "name": "驗收測試"})
                fix_code(new_cid, cwd, model, None, None, work_dir,
                         prompt=ACCEPT_FIX_PROMPT.format(command="（登記的驗收指令）", output=acc[1]), role=role)
                acc = run_acceptance(work_dir)
            if acc is not None:
                notes.append("> ✅ 介面重新執行驗收測試：通過。" if acc[0] else
                             f"> ⚠ 驗收測試沒有通過：{(acc[1].strip().splitlines() or [''])[-1][:200]}")
            if notes:
                reply = reply.rstrip() + "\n\n" + "\n".join(notes)
                emit({"event": "pdf", "results": [], "reply": reply})
        # 找碴跑完：讀它的報告，畫面上出現「交給原本的對話修正」
        if role == "redteam" and work_dir:
            try:
                rep = json.loads((Path(work_dir) / "redteam" / "report.json").read_text(encoding="utf-8"))
                fails = [f for f in rep.get("failures", []) if isinstance(f, dict)][:20]
                emit({"event": "redteam_report", "for": d.get("redteam_for"), "count": len(fails),
                      "command": str(rep.get("command") or ""),
                      "fix_text": REDTEAM_FIX.format(command=rep.get("command") or "redteam 的測試",
                                                     failures="\n".join(
                                                         f"{i}. {f.get('title', '')}\n   重現：{f.get('steps', '')}\n"
                                                         f"   應該：{f.get('expected', '')}\n   實際：{f.get('actual', '')}\n"
                                                         f"   測試：{f.get('test', '')}" for i, f in enumerate(fails, 1)))})
            except (OSError, ValueError):
                emit({"event": "redteam_report", "for": d.get("redteam_for"), "count": -1})
        cited = None
        if reply and not d.get("job") and returncode == 0:            # 派工的在工作結束時核對
            cited = cite_check(reply, new_cid, [(f, re.sub(r"^[0-9a-f]{6}_", "", Path(f).name)) for f in files], work_dir)
            if cited and (cited["bad"] or cited["loose"]):
                emit({"event": "cites", **cited})
            else:
                cited = None
        # 檢查點：這輪改了哪些檔案（回答下方顯示，可以一鍵復原）
        cp = None
        if snap:
            try:
                ch = checkpoints.changes(snap)
                if ch:
                    cp = {"id": snap, "count": len(ch), "changes": ch[:60]}
                    emit({"event": "checkpoint", **cp})
            except Exception:
                pass
        if reply and new_cid and not d.get("job") and not fork and not red:
            n = recipes.note_ask(text, new_cid, past_asks)       # 同樣的要求寫到第三次：提議存起來（使用者按了才存）
            if n:
                emit({"event": "suggest_recipe", "count": n, "text": text})
        failed = FAILED_REPLY + (f"\n\n{web_error[:400]}" if web_error else "")      # 網頁版失敗的原因留在對話裡，事後才查得到
        if new_cid and (reply or steps or old):
            user_msg = {"role": "user", "text": text, "files": files, "t": started}
            reply_msg = {"role": "assistant", "text": reply or failed, "steps": steps, "t": time.time(),
                         "meta": {"model": model, "secs": round(time.time() - started, 1), "tokens": turn_tok}}
            if images:
                reply_msg["images"] = [str(p) for p in images]
            if cp:
                reply_msg["checkpoint"] = cp
            if cited:
                reply_msg["cites"] = cited
            if timeline:
                reply_msg["timeline"] = timeline[-200:]
            if old:
                save_fork(old, prior, new_cid, model, user_msg, reply_msg)
                if old["id"] != new_cid:
                    drop_brain(old["id"])          # 被取代的分支：agy 的暫存也清掉
            else:
                save_turn(new_cid, model, user_msg, reply_msg, pr["id"] if pr else None, ws["id"] if ws else None)
            if ref:                            # 記住參考的專案，下一則不用再說
                with HIST_LOCK:
                    h = load_hist(new_cid)
                    if h and h.get("ref") != ref["id"]:
                        h["ref"] = ref["id"]
                        write_hist(h)
            if compact_next:                   # 對話已經很長：記下來，下一則訊息先壓縮前文
                with HIST_LOCK:
                    h = load_hist(new_cid)
                    if h:
                        h["compact"] = True
                        write_hist(h)
                emit({"event": "compact_soon"})
            # 新對話，或重問／編輯第一則（使用者沒自己取過名稱時）：背景用 Flash 取標題
            if reply and not is_new and old and not prior and not user_named(old):   # 新對話的標題在開頭就產生了
                threading.Thread(target=auto_title, args=(new_cid, text, reply), daemon=True).start()
            # 專案對話：背景整理記憶，不影響這次回覆
            if pr and pr.get("memory_auto", True) and reply and returncode == 0:
                threading.Thread(target=update_memory, args=(pr["id"], turn_material(text, reply)),
                                 daemon=True).start()
        elif is_new and new_cid:                # 新對話開頭先存了「回答中…」，結果沒有任何回答：換成失敗的提示
            with HIST_LOCK:
                h = load_hist(new_cid)
                if h and h["messages"] and h["messages"][-1].get("pending"):
                    h["messages"][-1] = {"role": "assistant", "text": failed, "t": time.time()}
                    write_hist(h)
        error = "\n".join(raw_other[-20:]) if returncode not in (0, None) else None
        error = web_error or error
        spent = quota.explain(agy_error or error) if engine(model) == "agy" else ""
        if spent:                         # 額度用完：說清楚幾時恢復；畫面上有副帳可以接手時會給按鈕
            error = spent
        if denied and not reply:          # 例如讀檔被拒：說清楚，而不是只顯示「沒有回覆」
            error = (f"agy 拒絕了需要授權的操作（{'、'.join(denied)}），所以沒有產生回答。"
                     "非互動模式無法跳出授權視窗；若是讀取附件，請確認介面已更新到最新版，再按「↻ 重新回答」。"
                     "如果一直發生，請回報這個工具名稱：Lumina 需要在 server.py 的 _decide_tool 明確放行或詢問它。")
        model_gone = bool(error) and "invalid model selection" in error
        if model_gone:                    # 選的模型已經不能用（agy 更新後被拿掉）：記下來，介面會重抓清單
            forget_model(model)
            error = (f"模型「{model}」目前無法使用（自動重試 {MODEL_RETRIES} 次都被 agy 拒絕）。"
                     "可以稍後再按「↻ 重新回答」，或在上方改選其他模型。")
        emit({"event": "done", "conversation_id": new_cid, "code": returncode, **({"quota_out": True} if spent else {}),
              "error": error, "model_gone": model_gone, **({"web_halt": web_halt} if web_halt else {}), **({"web_uncertain": True} if web_uncertain else {})})


# ---------- 附件預檢：跑之前就能知道的問題，不要等模型跑完才發現 ----------
MEDIA_MAX = 100 * 1024 * 1024       # agy 一個檔案最多讀 100 MB
VIDEO_EXTS = (".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v")
AUDIO_EXTS = (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac")


def precheck(files, can_run=False):
    """附件的問題，一個問題一句話。can_run：Code 模式可以用 ffmpeg 切段，太大不算問題。"""
    out = []
    for f in map(Path, files or []):
        try:
            size = f.stat().st_size
            with open(f, "rb") as h:
                h.read(1)
        except OSError:
            out.append(f"{f.name} 讀不到（可能被移走、刪除，或正被別的程式占用）。")
            continue
        ext = f.suffix.lower()
        if not size:
            out.append(f"{f.name} 是空的檔案。")
        elif ext in VIDEO_EXTS + AUDIO_EXTS:
            if size > MEDIA_MAX and not can_run:
                out.append(f"{f.name} 有 {size // 1048576} MB，模型一個檔案最多讀 100 MB，這樣會讀不到。"
                           "請先切短或壓小，或改用 Code 區讓它自己切段。")
            try:
                r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:stream_disposition=attached_pic",
                                    "-of", "json", str(f)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   creationflags=NO_WINDOW, timeout=10)
                streams = json.loads(r.stdout or "{}").get("streams") or []
            except (OSError, ValueError, subprocess.SubprocessError):
                continue                            # 沒裝 ffprobe 就不檢查內容
            kinds = {s.get("codec_type") for s in streams if not (s.get("disposition") or {}).get("attached_pic")}
            if r.returncode or not kinds & {"video", "audio"}:
                out.append(f"{f.name} 打不開或已經損壞，裡面沒有畫面也沒有聲音。")
            elif ext in VIDEO_EXTS and "video" not in kinds:
                out.append(f"{f.name} 只有聲音，沒有畫面。")
            elif ext in VIDEO_EXTS and "audio" not in kinds:
                out.append(f"{f.name} 只有畫面，沒有聲音。")
    return out


# ---------- 別的程式派的工作（Claude → tools/claude_bridge_mcp.py → 這裡 → jobs.py） ----------
def claude_token():
    """派工用的通行碼。放在 setting/：模型的工具不能讀寫那裡，所以模型沒辦法替使用者回答授權。"""
    f = SETTING_DIR / "claude_token"
    try:
        t = f.read_text(encoding="utf-8").strip()
        if t:
            return t
    except OSError:
        pass
    t = secrets.token_hex(24)
    f.write_text(t, encoding="utf-8")
    return t


ASSIST = assistants.Assistants(SETTING_DIR, ROOT)


def helper(token):
    """通行碼 → 是哪個助手（{"read_only": …}）；不認得就 None。以前就接好的用舊的那一個通行碼。"""
    if token and secrets.compare_digest(token.encode(), claude_token().encode()):
        return {}
    hit = ASSIST.find(token)
    return hit[1] if hit else None


def past_asks():
    """過去每段對話的第一則要求（第一次使用「重複的要求」時當底）。"""
    out = []
    for p in HISTORY.glob("*.json"):
        try:
            h = json.loads(p.read_text(encoding="utf-8"))
            out.append((h["id"], next(m["text"] for m in h["messages"] if m["role"] == "user").split("\n---\n[交辦說明]")[0]))
        except (OSError, ValueError, KeyError, StopIteration, TypeError):
            continue
    return out


def cite_check(text, cid, files, work_dir=None):
    """回答裡的引文和原檔比對（見 cites.py）。這段對話以前的附件也算。沒有可以核對的就回傳 None。"""
    if not text or not cites.worth(text):
        return None
    pairs = {str(p): n for p, n in files}
    for m in (load_hist(cid) or {}).get("messages", []) if cid else []:
        for f in m.get("files") or []:
            pairs.setdefault(str(f), re.sub(r"^[0-9a-f]{6}_", "", Path(f).name))
    if not pairs and not work_dir:
        return None
    try:
        p = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "cites.py")], capture_output=True, creationflags=NO_WINDOW, timeout=45,
                           input=json.dumps({"answer": text, "files": list(pairs.items()), "work_dir": str(work_dir or "")}).encode("utf-8"))
        r = json.loads(p.stdout.decode("utf-8"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return r if r.get("checked") else None


def accounts_text():
    """主帳和副帳的額度、現在能同時做幾件 → 給派工的助手看的說明。"""
    out, rule = [], quota.rule_text(load_settings().get("quota_rule"))
    out.append(f"- 主帳（Antigravity）：{quota.line(main_quota())}。最多同時 {jobs.MAX_PARALLEL} 件，可以執行指令、跑驗收。" if agy_installed()
               else "- 主帳（Antigravity）：這台電腦沒有安裝，不能執行指令、跑驗收。")
    st = WEB.state()
    rows = [s for s in st["slots"] if not s.get("empty")]
    if not st["on"] or not rows:
        return "\n".join(out + ["- 副帳（網頁版）：沒有打開或還沒登入。", "", rule])
    for s in rows:
        u = s["usage"]
        why = {"signed_out": "已登出", "verify": "Google 要求驗證"}.get(s["state"]) or \
            (f"用完了，{datetime.fromtimestamp(s['limited_until']):%m/%d %H:%M} 恢復" if s["limited_until"] else quota.line(quota.slot_windows(u)))
        out.append(f"- 副帳 {s['slot']}：{why}" + ("（忙碌中）" if s["busy"] else "") + (f"，有 {'、'.join(s['models'])}" if s["models"] else ""))
    out.append("多帳號同時進行：" + (f"開著。網頁版現在最多同時 {st['room']} 件，直接連續派出去，Lumina 會分給空的副帳，用完自動換；要指定才給 account。"
                             if st["multi"] else "關著。網頁版一次一件，多派的會排隊；用完要使用者自己換。這是使用者的選擇，不要勸使用者打開。"))
    return "\n".join(out + ["", rule])


def stage_file(path):
    """讓模型讀得到這個檔案：放一個硬連結到 uploads（同一顆硬碟不佔空間），不行才複製。"""
    import shutil
    src = Path(path).expanduser()
    if not src.is_file():
        raise jobs.JobError(f"找不到檔案：{path}（要用完整的本機路徑）")
    folder = UPLOADS / "claude"
    folder.mkdir(parents=True, exist_ok=True)
    dst = folder / f"{uuid.uuid4().hex[:6]}_{src.name}"
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)
    return str(dst)


def find_project(key):
    key = str(key or "").strip()
    items = []
    for p in PROJECTS.glob("*/project.json"):
        try:
            items.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    hit = [p for p in items if p["id"] == key or p["name"] == key] or [p for p in items if key.lower() in p["name"].lower()]
    if len(hit) != 1:
        raise jobs.JobError(("符合的不只一個" if hit else "找不到") + f"專案「{key}」。現有專案：" +
                            ("、".join(p["name"] for p in items) or "（沒有專案）"))
    return hit[0]


def create_job(d):
    """派工的內容 → 開始一件工作。有任何不對都在這裡報錯，還沒有啟動模型。"""
    prompt, recipe = str(d.get("prompt") or "").strip(), str(d.get("recipe") or "").strip()
    if not prompt and not recipe:
        raise jobs.JobError("prompt 和 recipe 至少要給一個。")
    if d.get("vars") and not recipe:
        raise jobs.JobError("vars 要和 recipe 一起用。")
    cid = str(d.get("conversation_id") or "").strip() or None
    old = load_hist(cid) if cid else None
    if cid and not old:
        raise jobs.JobError(f"找不到對話 {cid}。")
    pr = find_project(d["project"]) if str(d.get("project") or "").strip() else None
    model, text = d.get("model") or None, prompt
    if recipe:
        r = recipes.render(recipe, d.get("vars"), prompt, pr["id"] if pr else None)
        text, model = r["text"], model or (deep_model() if r["depth"] == "深入" else None)
        if r["project"] and not pr and not cid:
            pr = load_project(r["project"])
    if str(d.get("purpose") or "").strip():
        text += "\n\n[目的] " + str(d["purpose"]).strip()
    wd, ws = str(d.get("work_dir") or "").strip(), None
    if wd:
        err = check_work_dir(wd)
        if err:
            raise jobs.JobError(f"不能用這個工作資料夾（{wd}）：{err}")
        ws = open_ws(wd)
    elif old and old.get("code") and load_ws(old["code"]):       # 接著 Code 區的對話：沿用它的資料夾
        ws = load_ws(old["code"])
    wd = ws_dir(ws) if ws else None
    files = [str(f) for f in d.get("files") or [] if str(f).strip()]
    for f in files:
        if not Path(f).expanduser().is_file():
            raise jobs.JobError(f"找不到檔案：{f}（要用完整的本機路徑）")
    notes = precheck(files, bool(wd))
    fatal = [n for n in notes if "只有" not in n]                 # 讀不到、空的、太大、壞掉：一定會失敗，先說
    if fatal:
        raise jobs.JobError("附件有問題，還沒有開始：" + " ".join(fatal) + (" 影片太大時可以給 work_dir，讓它用 ffmpeg 切段。" if "100 MB" in " ".join(fatal) else ""))
    protect = []
    for p in d.get("protect") or []:
        q = (Path(p) if Path(p).is_absolute() else Path(wd or ".") / p).resolve()
        if not wd or not q.is_file() or Path(wd).resolve() not in q.parents:
            raise jobs.JobError(f"protect 的檔案要在工作資料夾裡：{p}")
        protect.append(str(q))
    inside_wd = lambda f: wd and Path(wd).resolve() in Path(f).resolve().parents
    account = None
    if d.get("account"):
        account = int(d["account"]) if str(d["account"]).isdigit() else 0
        if engine(model) != "web":
            raise jobs.JobError("account 只用在網頁版的模型（ID 是 web: 開頭）。Antigravity 固定用主帳。")
        if not WEB.slot(account - 1):
            raise jobs.JobError(f"沒有副帳 {d['account']}。用 lumina_accounts 看有哪些。")
        if not WEB.multi() and account - 1 != WEB.data["current"]:
            raise jobs.JobError(f"使用者沒有打開「多帳號同時進行」，現在用的是副帳 {WEB.data['current'] + 1}。不給 account 就會用它。")
    if d.get("only_read"):                 # 使用者把這個助手設成不能改檔
        if d.get("accept"):
            raise jobs.JobError("使用者把你設成不能改檔，所以不能派要改檔的工作（accept）。請使用者到 設定 → AI 助手 調整。")
        d = {**d, "read_only": bool(wd)}
    if not model and not agy_installed():
        model = spare_model(bool(recipe) and r["depth"] == "深入")
        if not model:
            raise jobs.JobError("Lumina 還沒有可以用的模型。請使用者打開 Lumina 首頁，照畫面選一個來源。")
    if d.get("read_only") and not wd:
        raise jobs.JobError("read_only 要和 work_dir 一起用。沒有 work_dir 的工作本來就不能改檔。")
    job = JOBS.create(prompt=prompt, sent=text, recipe=recipe or None, title=given_title(d) or None, files=files, notes=notes, protect=protect,
                      caller=re.sub(r"[^\w .-]", "", str(d.get("caller") or ""))[:30].strip() or None,
                      staged=[f if inside_wd(f) else stage_file(f) for f in files], model=model, conversation_id=cid,
                      project=pr["id"] if pr else None, ws=ws["id"] if ws else None, work_dir=wd,
                      accept=str(d.get("accept") or "").strip() or None,
                      read_only=bool(d.get("read_only")) or None, account=account,
                      minutes=max(1, min(360, int(d.get("minutes") or jobs.LIMIT_MIN))),
                      repeat=0 if recipe or cid else recipes.note_ask(prompt, "job-" + uuid.uuid4().hex[:8], past_asks))
    return {"id": job["id"], "project": pr["name"] if pr else None, "work_dir": wd, "notes": notes, "quota": quota_note(model)}


def _self_chat(body):
    """工作用跟網頁一樣的入口（/api/chat）跑對話：同一套授權、紀錄、檢查點，不另外寫一份。"""
    url = f"http://{HOST}:{PORT}"
    req = urllib.request.Request(url + "/api/chat", json.dumps({**body, "job": True, "listed": True}).encode("utf-8"),
                                 {"Content-Type": "application/json", "Origin": url})
    with urllib.request.urlopen(req, timeout=7 * 3600) as r:
        for line in r:
            try:
                yield json.loads(line)
            except ValueError:
                continue


def _permit(rid, nonce, choice, reason):
    with PERM_LOCK:
        r = PENDING.get(str(rid))
        if not r or nonce != r["nonce"] or r["answer"]:
            return False
        r["answer"] = {"choice": choice, "reason": reason}
        r["event"].set()
    return True


def stop_run(rid):
    """停止一次回答：還在等的授權一律拒絕，agy 和它開的程式一起結束。"""
    STOPPED.add(rid)
    for k, v in list(ACTIVE.items()):
        if v["run_id"] == rid:
            deny_pending(k)
    WEB.cancel(rid)                          # 網頁版：網頁那邊也停下來，不要繼續花額度
    for a in list(WEB_ASKS.values()):
        if a.get("run_id") == rid and not a["choice"]:
            a["choice"] = "stop"
            a["event"].set()
    with RUNS_LOCK:
        p = RUNS.get(rid)
    if p and p.poll() is None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, creationflags=NO_WINDOW)


_AGY_VER = []


def _versions():
    if not _AGY_VER:
        _AGY_VER.append(agy_version())
    return {"lumina": version.VERSION, "agy": _AGY_VER[0]}


SANDBOX = sandbox.Sandbox(DATA / "sandbox" / "check", DATA / "sandbox" / "state.json", agy_exe, lambda: fast_model("low"))


class JobOps(jobs.Ops):
    chat = staticmethod(_self_chat)
    stop = staticmethod(stop_run)
    permit = staticmethod(_permit)
    assess = staticmethod(lambda cmd, wd: command_guard.assess("run_command", {"CommandLine": cmd, "Cwd": wd}, [wd]))
    auto = staticmethod(lambda: bool(load_settings().get("auto_approve")))
    boxed = staticmethod(lambda: SANDBOX.ready())
    room = staticmethod(lambda job: WEB.room(str(job.get("model") or "")[len(WEB_PREFIX):]))
    run_check = staticmethod(run_check)
    snapshot = staticmethod(lambda wd: checkpoints.take([wd]))
    changes = staticmethod(checkpoints.changes)
    dir_busy = staticmethod(lambda wd: any(jobs.overlap(p, wd) for p in list(HELD.values())))
    cites = staticmethod(lambda job, text: cite_check(text, job.get("conversation_id"),
                                                      list(zip(job.get("staged") or [], [Path(f).name for f in job.get("files") or []])), job.get("work_dir")))
    history = staticmethod(load_hist)
    versions = staticmethod(_versions)


JOBS = jobs.Manager(DATA / "claude_jobs", JobOps())


def _busy_ids():
    return BUSY | {j.get("conversation_id") for j in list(JOBS.jobs.values()) if j.get("status") not in jobs.FINAL}


TIDY = tidy.Tidy(DATA, UPLOADS, OUTPUT / ".lumina", AGY_BRAIN.parent, lambda: _load_runs(), _busy_ids, lambda: agy_exe(),
                 lambda h, here: write_transcript(h) if here else remove_transcript(h))


def tidy_loop():
    """啟動後先等一下，之後每天一次：回收區到期的刪掉；使用者打開自動清理時，每週清一次殘留。"""
    time.sleep(90)
    while True:
        try:
            TIDY.weekly(bool(load_settings().get("auto_tidy")))
        except Exception:
            pass                                    # 清理失敗不影響使用，明天再試
        time.sleep(86400)


def web_loop():
    """網頁版的整理：暫存每天清一次；過期的網頁對話，等 Chrome 剛好開著而且兩分鐘沒在用時才刪，不特地打開 Chrome。"""
    last = 0
    while True:
        time.sleep(300)
        try:
            if time.time() - last > 86400:
                last = time.time()
                WEB.tidy({p.stem for p in HISTORY.glob("*.json")} | {p.name for p in (DATA / "trash").glob("*")} | set(_busy_ids()))
            if web_on() and load_settings().get("web_forget") and WEB.online() and time.time() - WEB.last_send > 120:
                WEB.forget(wait=False)
            WEB.close_idle()
        except Exception as e:
            print("web_loop", type(e).__name__, e)      # 整理失敗不影響使用，下次再試


SERVER = None


class Server(ThreadingHTTPServer):
    # Windows 的 SO_REUSEADDR 會讓第二個程序也能綁同一個連接埠（兩個伺服器同時在跑），改成獨佔
    allow_reuse_address = False
    allow_reuse_port = False

    def server_bind(self):
        if os.name == "nt":
            import socket
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def restart_later():
    """更新完：開一個新的伺服器程序（它會等這個程序放開連接埠），然後關掉自己。"""
    def go():
        time.sleep(0.5)               # 讓「更新成功」的回應先送出去
        subprocess.Popen([sys.executable, str(ROOT / "server.py"), "--no-browser", "--wait-port"],
                         cwd=ROOT, creationflags=NO_WINDOW | 0x00000008,   # DETACHED_PROCESS
                         close_fds=True)
        if SERVER:
            SERVER.shutdown()
        os._exit(0)
    threading.Thread(target=go, daemon=True).start()


def main():
    global SERVER
    url = f"http://{HOST}:{PORT}/"
    srv = None
    # 更新後重啟：舊程序可能還沒放開連接埠，多等一下
    for _ in range(40 if "--wait-port" in sys.argv else 1):
        try:
            srv = Server((HOST, PORT), Handler)
            break
        except OSError:
            time.sleep(0.5)
    if srv is None:   # 已經在跑了，直接開網頁
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        return
    SERVER = srv
    first_language()
    threading.Thread(target=sync_transcripts, daemon=True).start()
    threading.Thread(target=sync_all_skills, daemon=True).start()
    threading.Thread(target=tidy_output, daemon=True).start()
    threading.Thread(target=migrate_shortcut, daemon=True).start()
    try:
        register_app(only_update=True)                         # 更新過：登記的版本號跟著改
    except OSError:
        pass
    install_lumina()
    migrate_work_projects()
    threading.Thread(target=agy_self_update, daemon=True).start()
    threading.Thread(target=tidy_loop, daemon=True).start()
    threading.Thread(target=web_loop, daemon=True).start()
    WEB.write_config()
    claude_token()                                             # 先產生好，Claude 的橋接程式才讀得到
    threading.Thread(target=_versions, daemon=True).start()
    threading.Thread(target=retitle_legacy, daemon=True).start()
    if "--no-browser" not in sys.argv:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    print(f"Lumina：{url}")
    srv.serve_forever()


if __name__ == "__main__":
    main()

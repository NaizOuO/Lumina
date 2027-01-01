"""讓 Claude、Codex 和其他 AI 助手把工作交給 Lumina：MCP 伺服器，透過 Lumina 的介面伺服器（http://127.0.0.1:8765）
請 Gemini 做事，例如看很長的影片、讀大量檔案，只把整理好的結果交回給 Claude。

用法（Claude 桌面版的 claude_desktop_config.json；其他工具的設定寫在 agents/ 裡）：
    "lumina": {"command": "<python.exe>", "args": ["<Lumina 資料夾>/tools/claude_bridge_mcp.py"]}

設計：
- 這支只轉接。工作由 Lumina 伺服器管（jobs.py）：狀態、授權、反問、驗收、結果都在那邊，
  所以 Claude 關掉、重開、換一個視窗，拿 job_id 回來都接得上，包含正在等授權的。
- 長工作不能讓 Claude 一直卡在一次工具呼叫裡，所以分兩步：lumina_ask 交出去（馬上回傳編號），lumina_result 再來拿。
- 交出去的對話會出現在 Lumina 的對話清單，使用者看得到完整過程。
- 派工和回答授權要帶 setting/ 裡的通行碼，每個助手各自一個（--as 代號，見 assistants.py）；模型的工具讀不到那個資料夾，沒辦法替使用者回答授權。
"""

import json
import re
import shutil
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import assistants  # noqa: E402
import model_guide  # noqa: E402
import recipes  # noqa: E402

API = f"http://127.0.0.1:{int(os.environ.get('AGUI_PORT') or 8765)}"      # AGUI_PORT：開發測試用
HDR = {"Content-Type": "application/json", "Origin": API}
CLIENT = {"name": ""}     # 連進來的是哪個 AI 助手（initialize 時會說）


def hdr():
    """每個要求都帶著。沒有代號（以前接好的）才報名字，讓 Lumina 的設定頁知道已經接上了。"""
    name = re.sub(r"[^A-Za-z0-9_. -]", "", CLIENT["name"])[:60]
    return {**HDR, **({"X-Lumina-Client": name} if name and "--as" not in sys.argv else {})}


def hello():
    try:
        urllib.request.urlopen(urllib.request.Request(API + "/api/version", headers=hdr()), timeout=3).close()
    except (urllib.error.URLError, OSError, ValueError):
        pass                                          # Lumina 沒開：之後用到時再報


def caller():
    """派工的是誰：寫進工作紀錄，Lumina 網頁和給模型的交辦說明都會用到。"""
    n = CLIENT["name"].lower()
    return ("Claude Code" if "claude-code" in n else "Claude" if "claude" in n or "local-agent-mode" in n else "Codex" if "codex" in n else
            CLIENT["name"][:30] or "另一個 AI 助手")


def waits():
    """(預設, 上限) 等待秒數。
    - LUMINA_WAIT：設定檔自己寫明能等多久（Codex 把 tool_timeout_sec 調長時一起設）。
    - Claude Code：超過 2 分鐘的呼叫會移到背景、完成時再通知，可以一次等到好。
    - Claude 桌面版的一般對話：能等多久沒有實測過，預設 50 秒，可以自己調長。
    - 其他（Codex 的工具逾時預設 60 秒）：鎖在 50 秒，免得還沒回報就被切斷。"""
    try:
        own = int(os.environ.get("LUMINA_WAIT") or 0)
    except ValueError:
        own = 0
    if own > 0:
        return (min(own, 1800),) * 2
    who = caller()
    return (600, 1800) if who == "Claude Code" else (50, 600) if who == "Claude" else (50, 50)


def tools():
    """工具說明。範本清單直接寫在參數說明裡，Claude 不用多呼叫一次就知道有哪些。"""
    try:
        names = "；".join(recipes.usage(r) for r in recipes.everywhere() if not r["error"])[:1500]
    except OSError:
        names = ""
    text = lambda d, **k: {"type": "string", "description": d, **k}
    num = lambda d: {"type": "integer", "description": d}
    paths = lambda d: {"type": "array", "items": {"type": "string"}, "description": d}
    default, top = waits()
    # 標明哪些只是讀資料：Codex 這類助手會照這個決定要不要先問使用者。
    # 有沙盒時，授權由助手依交辦的範圍決定；沒有沙盒的電腦，回答授權標成有風險，讓助手自己的介面也攔一次
    try:
        boxed = bool(get("/api/version", 3).get("sandbox"))
    except Exception:
        boxed = False
    read = {"lumina_result", "lumina_accounts", "lumina_projects", "lumina_conversations", "lumina_read", "lumina_models"}
    T = lambda name, desc, props, *need: {"name": name, "description": desc, "inputSchema": {
        "type": "object", "properties": props, "required": list(need)},
        "annotations": {"readOnlyHint": name in read, "destructiveHint": name == "lumina_approve" and not boxed, "openWorldHint": name == "lumina_ask"}}
    return [
        T("lumina_ask", "把工作交給 Lumina：長影片、錄音、大 PDF、大量檔案、要先讀很多才能摘要的工作。"
          "也能派它寫程式：給 work_dir 和 accept，做完由程式重跑驗收，沒過會自己修。"
          "回傳 job_id，再用 lumina_result 拿結果。有合適的 recipe 就只給 recipe、vars、files，不用重寫要求。",
          {"prompt": text("要做什麼，越具體越好。prompt 和 recipe 至少給一個；用 recipe 時只寫這次額外的要求"),
           "recipe": text("範本名稱。括號裡是變數，有 * 的必填，其他可以不給。" + (f"現有：{names}" if names else "目前沒有範本")),
           "vars": {"type": "object", "description": "範本的變數，例如 {\"問題\": \"…\"}", "additionalProperties": {"type": "string"}},
           "purpose": text("結果要拿來做什麼，一句話"),
           "title": text("對話標題，6～16 字。開新對話時都給，不然要另外花額度取"),
           "files": paths("本機檔案的完整路徑"),
           "conversation_id": text("接著之前的對話追問（lumina_result 會給），專案和資料夾會沿用"),
           "project": text("專案名稱或 id：帶上它的指示、記憶和檔案（只能讀）"),
           "work_dir": text("要改檔或執行指令時，填工作資料夾的完整路徑。影片超過 100 MB 也要給（填影片所在的資料夾，影片照樣放在 files），它才能切段"),
           "accept": text("驗收指令，在 work_dir 裡執行，例如 python test.py，結束碼 0 算通過。直接填就好，會在沙盒外由程式執行；指令裡的測試檔 Lumina 不能改"),
           "read_only": {"type": "boolean", "description": "只讀 work_dir、不改檔（審查、找問題、整理）。同一個資料夾的唯讀工作可以同時跑好幾件；會改檔的一次只有一件"},
           "account": num("只用在 web: 開頭的模型：指定第幾個副帳，通常不用給"),
           "protect": paths("工作資料夾裡其他不准改的檔案"),
           "model": text("通常不用給。要挑時先看 lumina_models，它會說每個適合做什麼")}),
        T("lumina_result", "拿 lumina_ask 的結果；還沒好會回報進度，再呼叫一次就好。你重開過也拿得到。"
          "長的回答先給摘要、標題行號和全文路徑，需要細節再讀那個檔案的對應行。",
          {"job_id": text("lumina_ask 給的編號"), "wait_seconds": num(f"最多等幾秒，預設 {default}，上限 {top}"),
           "detail": text("brief（預設）或 full（整份全文；讀不到本機檔案時用）", enum=["brief", "full"])}, "job_id"),
        T("lumina_reply", "回答 Lumina 的反問（lumina_result 回報「需要回答」時）。確定知道就直接回答，不確定就先問使用者。",
          {"job_id": text("工作編號"), "answer": text("答案"), "request_id": text("lumina_result 給的問題編號")}, "job_id", "answer"),
        T("lumina_cancel", "取消還沒做完的工作。", {"job_id": text("工作編號")}, "job_id"),
        T("lumina_approve", "回答 Lumina 的授權詢問（lumina_result 回報「等待授權」時）。照 lumina_result 寫的做：說由你決定的，"
          "依使用者交辦的範圍判斷；說要先問使用者的，使用者明確同意才用 allow。",
          {"job_id": text("工作編號"), "decision": text("allow 這一次；allow_all 這件工作後面同樣的都允許；deny 拒絕",
                                                 enum=["allow", "allow_all", "deny"]),
           "request_id": text("lumina_result 給的詢問編號"), "reason": text("拒絕的原因（會告訴模型）")}, "job_id", "decision"),
        T("lumina_accounts", "看主帳和每個副帳剩多少額度、幾時恢復、現在能同時派幾件，和使用者定的額度原則。派大工作、一次派很多件、用網頁版模型之前先看。", {}),
        T("lumina_quota_rule", "記下使用者怎麼分配額度（例如「主帳每週剩不到三成時，審稿和整理改用副帳，不用問我」）。"
          "使用者明確說以後都這樣做才用，寫他的意思，不要自己加條件；會蓋掉原本的，所以先看 lumina_accounts 現在寫什麼。",
          {"rule": text("完整的原則；空字串 = 清掉")}, "rule"),
        T("lumina_projects", "列出 Lumina 的專案；給 name 時回傳那個專案的指示、記憶和檔案清單。",
          {"name": text("專案名稱或 id（可省略）")}),
        T("lumina_conversations", "找使用者以前在 Lumina 討論過什麼：給 search 會搜所有對話的標題和內容（包含各專案），附上命中的那一段。"
          "不給 search 就依時間列出。找到後用 lumina_read 讀內容，或把編號帶進 lumina_ask 接著問。",
          {"search": text("要找的字，多個詞用空白分開，每個都要出現；找不到就換少一點、短一點的詞"),
           "project": text("只看某個專案（名稱或 id）；不填時，搜尋會找全部，列出則只列一般對話"), "limit": num("最多幾筆，預設 20")}),
        T("lumina_read", "讀某段對話的內容。預設只讀最後 6 則，長回答會截斷。",
          {"conversation_id": text("對話編號"), "last": num("讀最後幾則，預設 6；0 = 全部"),
           "max_chars": num("每則最多幾個字，預設 4000")}, "conversation_id"),
        T("lumina_project_add_file", "把本機檔案加進專案的檔案區，之後在這個專案裡都讀得到。",
          {"project": text("專案名稱或 id"), "files": paths("本機檔案的完整路徑")}, "project", "files"),
        T("lumina_move", "把一段對話移到另一個專案。使用者要求整理對話時才用。",
          {"conversation_id": text("對話編號"), "project": text("專案名稱或 id；空字串 = 一般對話")}, "conversation_id", "project"),
        T("lumina_models", "現在可以用的模型，和每個適合做什麼、花多少額度、怎麼選。", {}),
    ]


class ToolError(Exception):
    pass


def post(path, data, timeout=30):
    return urllib.request.urlopen(urllib.request.Request(API + path, json.dumps(data).encode("utf-8"), hdr()), timeout=timeout)


def get(path, timeout=30):
    return json.loads(urllib.request.urlopen(urllib.request.Request(API + path, headers=hdr()), timeout=timeout).read())


def alive():
    try:
        get("/api/version", timeout=3)
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def token():
    return assistants.token_for(ROOT, sys.argv)


def send_job(action, data, timeout=60):
    """對工作做一件事（create、answer、cancel）。不成功就把 Lumina 說的原因交給派工的助手。"""
    need_alive()
    req = urllib.request.Request(f"{API}/api/jobs/{action}", json.dumps(data).encode("utf-8"), {**hdr(), "X-Lumina-Token": token()})
    try:
        r = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ToolError("正在跑的 Lumina 是舊版，還不支援這個功能。請使用者重新啟動 Lumina。")
        try:
            r = json.loads(e.read())
        except ValueError:
            r = {"message": f"HTTP {e.code}"}
    if not r.get("ok"):
        raise ToolError(str(r.get("message") or "Lumina 沒有說明原因。"))
    return r


def t_ask(a):
    keys = ("prompt", "recipe", "vars", "purpose", "title", "files", "conversation_id", "project", "work_dir", "accept", "protect", "model", "read_only", "account")
    r = send_job("create", {**{k: a[k] for k in keys if a.get(k)}, "caller": caller()})
    where = "、".join(([f"工作資料夾 {r['work_dir']}{'，唯讀' if a.get('read_only') else ''}"] if r.get("work_dir") else []) +
                     ([f"專案「{r['project']}」"] if r.get("project") else [])) or \
        ("接續原本的對話" if a.get("conversation_id") else "只讀，不能改檔案")
    return (f"已交給 Lumina，工作編號：{r['id']}（{where}" + (f"，範本「{a['recipe']}」" if a.get("recipe") else "") + "）。"
            + "".join(f"\n附件提醒：{n}" for n in r.get("notes") or []) + (f"\n額度提醒：{r['quota']}\n" if r.get("quota") else "") + "用 lumina_result 拿結果。")


def t_result(a, progress=lambda *_: None):
    jid = str(a.get("job_id") or "")
    default, top = waits()
    wait = a.get("wait_seconds")
    wait = max(0, min(top, int(default if wait is None else wait)))
    detail = "full" if a.get("detail") == "full" else "brief"
    begin, lost = time.time(), 0
    while True:
        left = wait - (time.time() - begin)
        try:
            # 一次最多等 10 秒：中間可以送進度通知，對方才不會以為卡住
            r = get(f"/api/jobs/{urllib.request.quote(jid)}?wait={max(0, min(10, left)):.0f}&detail={detail}", timeout=40)
            lost = 0
        except urllib.error.HTTPError as e:
            try:
                why = json.loads(e.read()).get("message")
            except ValueError:
                why = None
            raise ToolError(why or f"Lumina 回應錯誤（HTTP {e.code}）。")
        except (OSError, ValueError):            # Lumina 剛好在重新啟動：等一下再試，不要馬上放棄
            lost += 1
            if lost > 5:
                need_alive()
                raise ToolError("Lumina 沒有回應，請稍後再用同一個 job_id 試一次。")
            time.sleep(2)
            continue
        if r["status"] not in ("queued", "running", "verifying") or time.time() - begin >= wait:
            break
        progress(time.time() - begin, wait, f"Lumina 處理中，已用 {r.get('tools', 0)} 次工具")
    if r["status"] == "failed":
        raise ToolError(r["report"])
    return r["report"]


def t_approve(a):
    if a.get("decision") not in ("allow", "allow_all", "deny"):
        raise ToolError("decision 要是 allow、allow_all 或 deny。")
    send_job("answer", {"id": a.get("job_id"), "request": a.get("request_id"), "decision": a["decision"], "reason": a.get("reason")})
    return f"已回答：{a['decision']}。用 lumina_result 繼續拿結果。"


def t_reply(a):
    send_job("answer", {"id": a.get("job_id"), "request": a.get("request_id"), "text": a.get("answer")})
    return "已回答，Lumina 會接著做。用 lumina_result 拿結果。"


def t_cancel(a):
    send_job("cancel", {"id": a.get("job_id")})
    return "已取消。"


def need_alive():
    if not alive():
        raise ToolError("Lumina 沒有開著。請使用者打開 Lumina 後再試。")


def find_project(key):
    need_alive()
    key = str(key).strip()
    items = get("/api/projects").get("items") or []
    hit = [p for p in items if p["id"] == key or p["name"] == key] or \
          [p for p in items if key.lower() in p["name"].lower()]
    if len(hit) != 1:
        names = "、".join(p["name"] for p in items) or "（沒有專案）"
        raise ToolError(("找不到" if not hit else "符合的不只一個：") + f"專案「{key}」。現有專案：{names}")
    return hit[0]


def when(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else "?"


def t_projects(a):
    need_alive()
    if str(a.get("name") or "").strip():
        pr = find_project(a["name"])
        d = get("/api/projects/" + pr["id"])
        files = "\n".join(f"- {f['name']}（{f['size_text']}）" for f in d.get("files") or []) or "（沒有檔案）"
        return (f"# {d['name']}（id {d['id']}）\n\n## 專案指示\n{d.get('instructions') or '（沒有）'}\n\n"
                f"## 專案記憶（Lumina 從過去對話整理的重點）\n{d.get('memory') or '（還沒有）'}\n\n## 檔案\n{files}")
    items = get("/api/projects").get("items") or []
    return "\n".join(f"- {p['name']}（id {p['id']}）：檔案 {p.get('file_count', 0)} 個"
                     + ("，有專案記憶" if (p.get("memory") or "").strip() else "") for p in items) or "（沒有專案）"


def t_conversations(a):
    need_alive()
    pid = find_project(a["project"])["id"] if str(a.get("project") or "").strip() else ""
    kw, limit = str(a.get("search") or "").strip(), max(1, min(100, int(a.get("limit") or 20)))
    if kw:
        items = get("/api/history/search?q=" + urllib.request.quote(kw) + f"&limit={limit}" +
                    ("&project=" + urllib.request.quote(pid) if pid else "")).get("items") or []
        names = {p["id"]: p["name"] for p in get("/api/projects").get("items") or []}
        return "\n".join(f"- {x.get('title') or '（未命名）'}｜{names.get(x['project'], 'Code' if x.get('code') else '一般對話')}｜"
                         f"{when(x.get('updated'))}｜conversation_id {x['id']}\n  …{x['snippet']}…" for x in items) or \
            f"（所有對話裡都沒有同時出現「{kw}」的。換少一點或短一點的詞再試。）"
    items = (get("/api/history?project=" + urllib.request.quote(pid)).get("items") or [])[:limit]
    return "\n".join(f"- {x.get('title') or '（未命名）'}｜conversation_id {x['id']}｜{when(x.get('updated'))}"
                     for x in items) or "（沒有符合的對話）"


def t_read(a):
    need_alive()
    cid = str(a.get("conversation_id") or "")
    try:
        h = get("/api/history/" + urllib.request.quote(cid))
    except urllib.error.HTTPError:
        raise ToolError(f"找不到對話 {cid}。")
    msgs = h.get("messages") or []
    last, cap = int(a.get("last") if a.get("last") is not None else 6), max(200, int(a.get("max_chars") or 4000))
    shown = msgs[-last:] if last > 0 else msgs
    out = [f"# {h.get('title') or '（未命名）'}（共 {len(msgs)} 則，顯示最後 {len(shown)} 則）"]
    for m in shown:
        text = m.get("text") or ""
        files = "、".join(Path(f).name for f in m.get("files") or [])
        out.append(f"\n## {'使用者' if m['role'] == 'user' else 'Lumina'}（{when(m.get('t'))}）"
                   + (f"\n附件：{files}" if files else "") + "\n"
                   + (text[:cap] + f"\n…（後面還有 {len(text) - cap} 字）" if len(text) > cap else text))
    return "\n".join(out)


def t_add_file(a):
    pr = find_project(a.get("project") or "")
    dest_dir = ROOT / "data" / "projects" / pr["id"] / "files"
    dest_dir.mkdir(parents=True, exist_ok=True)
    added = []
    for f in a.get("files") or []:
        src = Path(str(f)).expanduser()
        if not src.is_file():
            raise ToolError(f"找不到檔案：{f}")
        dest, n = dest_dir / src.name, 2
        while dest.exists():
            dest, n = dest_dir / f"{src.stem} ({n}){src.suffix}", n + 1
        shutil.copy2(src, dest)
        added.append(dest.name)
    return f"已加進專案「{pr['name']}」：" + "、".join(added)


def t_move(a):
    need_alive()
    pid = find_project(a["project"])["id"] if str(a.get("project") or "").strip() else ""
    r = json.loads(post("/api/move", {"id": a.get("conversation_id"), "project": pid}).read())
    if not r.get("ok"):
        raise ToolError(r.get("message") or "移動失敗")
    return "已移動。"


def t_accounts(a):
    need_alive()
    try:
        return get("/api/accounts")["text"]
    except urllib.error.HTTPError:
        raise ToolError("正在跑的 Lumina 是舊版，還不支援這個功能。請使用者重新啟動 Lumina。")


def t_quota_rule(a):
    send_job("quota_rule", {"rule": a.get("rule")})
    return "已記下來，使用者在 Lumina 的設定 → 帳號與模型看得到。" if str(a.get("rule") or "").strip() else "已清掉。"


def t_models(a):
    if not alive():
        raise ToolError("Lumina 沒有開著。請使用者打開 Lumina 後再試。")
    models = get("/api/models?cached=1").get("models") or []
    return model_guide.text([m["id"] for m in models]) or "（取不到模型清單）"


CALLS = {"lumina_ask": t_ask, "lumina_result": t_result, "lumina_approve": t_approve, "lumina_reply": t_reply, "lumina_cancel": t_cancel, "lumina_models": t_models, "lumina_accounts": t_accounts, "lumina_quota_rule": t_quota_rule,
         "lumina_projects": t_projects, "lumina_conversations": t_conversations, "lumina_read": t_read,
         "lumina_project_add_file": t_add_file, "lumina_move": t_move}
# Codex 建議前 512 個字自己就能看懂；Claude Code 整段都會看到。細節放在 agents/ 和 lumina_models，不要全塞在這裡
INSTRUCTIONS = (
    "Lumina 是使用者電腦上的 Gemini，用使用者在 Gemini 那邊的額度，不用你的。"
    "交給它：長影片、錄音、大 PDF、很多檔案、查資料、審稿、第二意見、寫好驗收方式的程式實作。"
    "自己做：小修改、需要你判斷或和使用者討論的事。"
    "用法：lumina_ask 交出去拿到 job_id，再用 lumina_result 拿結果；還沒好就再呼叫一次，不要重派。"
    "說清楚要什麼和拿來做什麼；有合適的 recipe 就只給範本名稱、變數、檔案。同一份內容追問帶 conversation_id，換題目就開新的。"
    "回報「等待授權」：照裡面寫的，由你依交辦範圍決定，或先問使用者，再用 lumina_approve。回報「需要回答」：確定才答，不確定問使用者。"
    "狀態是「不確定有沒有送出」時不要重送，請使用者看過。結果由你查證、整理後再回答使用者。\n"
    "要挑模型先看 lumina_models；派大工作或一次派很多件先看 lumina_accounts，照裡面的額度原則決定派去哪裡。一個檔案最多 100 MB，影片更大時給 work_dir 讓它切段。"
    "長影片不要用會把畫面和逐字稿整個塞進你對話的工具。"
    "使用者提到以前在 Lumina 討論過的事：lumina_conversations、lumina_read、lumina_projects。"
    f"第一次用、或要派寫程式的工作前，先讀 {ROOT / 'agents' / 'general.md'}（Claude 另有 claude.md，Codex 另有 codex.md，在同一個資料夾）。")
OUT_LOCK = threading.Lock()


def send(msg):
    with OUT_LOCK:
        sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def handle(msg):
    mid, p = msg.get("id"), msg.get("params") or {}
    try:
        fn = CALLS.get(p.get("name", ""))
        if fn is None:
            raise ToolError(f"沒有這個工具：{p.get('name')}")
        token = (p.get("_meta") or {}).get("progressToken")
        if fn is t_result and token is not None:
            note = lambda done, total, msg_: send({"jsonrpc": "2.0", "method": "notifications/progress", "params": {
                "progressToken": token, "progress": round(done), "total": total, "message": msg_}})
            text, err = t_result(p.get("arguments") or {}, note), False
        else:
            text, err = fn(p.get("arguments") or {}), False
    except ToolError as e:
        text, err = str(e), True
    except Exception as e:
        text, err = f"工具執行失敗：{type(e).__name__}: {e}", True
    send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": err}})


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        mid, method = msg.get("id"), msg.get("method")
        if method == "initialize":
            CLIENT["name"] = str(((msg.get("params") or {}).get("clientInfo") or {}).get("name") or "")
            threading.Thread(target=hello, daemon=True).start()
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": (msg.get("params") or {}).get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}}, "serverInfo": {"name": "lumina", "version": "1.0"},
                "instructions": INSTRUCTIONS}})
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": mid, "result": {"tools": tools()}})
        elif method == "tools/call":          # 每個呼叫各自一條執行緒：等結果時不會擋住其他呼叫
            threading.Thread(target=handle, args=(msg,), daemon=True).start()
        elif mid is not None:
            send({"jsonrpc": "2.0", "id": mid, "result": {}})


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""額度：主帳（Antigravity）和副帳（網頁版）還剩多少、照平均的速度該剩多少、使用者自己定的用法。

這裡只整理事實，不決定要不要換帳號。要不要換，由派工的助手照「使用者的原則」和這次工作的大小判斷，
原則沒寫到的才問使用者。所以程式裡沒有「剩幾 % 就換」這種數字。
"""
import re
import time
from datetime import datetime

LENGTH = {"5h": 5 * 3600, "weekly": 7 * 86400}
RULE_MAX = 600
NO_LEFT = re.compile(r"quota (?:reached|exceeded)|RESOURCE_EXHAUSTED|exhausted your (?:capacity|quota)", re.I)
RESET_IN = re.compile(r"resets? in\s+((?:\d+\s*[dhms]\s*)+)", re.I)


def stamp(iso):
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def span(sec):
    sec = max(0, int(sec))
    d, h, m = sec // 86400, sec % 86400 // 3600, sec % 3600 // 60
    return f"{d} 天 {h} 小時" if d else f"{h} 小時 {m} 分" if h else f"{max(1, m)} 分鐘"


def even(window, reset, now=None):
    """從頭到尾平均用的話，現在該剩幾 %。不知道就 None。"""
    now = now or time.time()
    return None if not reset or reset <= now or window not in LENGTH else min(100, round(100 * (reset - now) / LENGTH[window]))


def main_windows(usage, now=None):
    """agy 回傳的用量 → Gemini 那一組 {"5h": {"left", "reset"}, "weekly": …}。過了重置時間就當作恢復了。"""
    now, out = now or time.time(), {}
    g = next((x for x in (usage or {}).get("groups") or [] if "gemini" in str(x.get("name")).lower()), None)
    for b in (g or {}).get("buckets") or []:
        if b.get("window") in LENGTH and b.get("remaining_fraction") is not None:
            reset = stamp(b.get("reset_time")) if b.get("reset_time") else None
            out[b["window"]] = {"left": 100, "reset": None} if reset and reset <= now else {"left": round(b["remaining_fraction"] * 100), "reset": reset}
    return out


def slot_windows(u, now=None):
    now, out = now or time.time(), {}
    for w, k in (("5h", "h5"), ("weekly", "week")):
        if u.get(k) is not None:
            reset = u.get(k + "_reset")
            out[w] = {"left": 100, "reset": None} if reset and reset <= now else {"left": max(0, round(100 - u[k])), "reset": reset}
    return out


def line(ws, now=None):
    now, out = now or time.time(), []
    for w, name in (("5h", "5 小時"), ("weekly", "每週")):
        if w not in ws:
            continue
        left, reset = ws[w]["left"], ws[w]["reset"]
        e = even(w, reset, now) if w == "weekly" else None
        more = "，".join(x for x in (f"{span(reset - now)}後恢復" if reset and left < 100 else "", f"平均用的話現在該剩 {e}%" if e is not None and left < 100 else "") if x)
        out.append(f"{name}剩 {left}%" + (f"（{more}）" if more else ""))
    return "、".join(out) or "用量不明"


def lowest(ws):
    """最緊的那一段：(剩幾 %, 哪一段)；不知道就 (None, None)。"""
    return min(((v["left"], k) for k, v in ws.items()), default=(None, None))


def rule_text(rule):
    """給派工的助手看：使用者怎麼決定用哪裡的額度。"""
    rule = str(rule or "").strip()
    if rule:
        return ("使用者的額度原則：" + rule + "\n"
                "照這個原則，配合上面的數字和這次工作的大小決定用哪裡。原則已經說到的就照做，不用再問；"
                "沒說到、或照做會讓品質差很多時才問使用者，問的時候講清楚剩多少、幾時恢復、你建議哪一個。同一件事問過一次就不要再問。")
    return ("使用者還沒有定額度原則。夠用就照常派。你判斷這次的工作會讓額度撐不到恢復時，先問使用者要怎麼做"
            "（講清楚剩多少、幾時恢復、有哪些選擇、你建議哪一個）。使用者說以後都這樣做時，用 lumina_quota_rule 把他的意思記下來。")


def explain(error, now=None):
    """agy 說額度用完了 → 看得懂的說明；不是這種錯誤就回傳空字串。"""
    if not NO_LEFT.search(str(error or "")):
        return ""
    now, m = now or time.time(), RESET_IN.search(str(error))
    sec = sum(int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u.lower()] for n, u in re.findall(r"(\d+)\s*([dhms])", m.group(1), re.I)) if m else 0
    return "主帳的額度用完了" + (f"，{datetime.fromtimestamp(now + sec):%m/%d %H:%M} 恢復" if sec else "") + "。"

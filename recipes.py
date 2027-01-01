# -*- coding: utf-8 -*-
"""範本：把常用的交辦寫成一個檔案，之後只要給名稱和變數。網頁和 Claude 的橋接程式共用這個模組。

一個範本就是一個 Markdown 檔（檔名就是範本名稱）：

    ---
    說明: 一句話說明什麼時候用
    模型: 快速
    變數.問題: 必填；冒號後面是給人看的說明
    預設.範圍: 完整影片
    ---
    提示詞……{{問題}}……{{範圍}}

- 模型：快速／深入（可省略，預設快速）。不寫模型名稱，因為 Google 會下架模型。
- 變數.X 一定要給；預設.X 可以不給，冒號後面就是預設值。
- 不認得的欄位、沒宣告的 {{變數}}、宣告了沒用到的變數，都直接報錯，不默默略過。

同名時：專案的 > 使用者共用的 > 內建的。
"""
import json
import re
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILTIN = ROOT / "templates" / "recipes"
SHARED = ROOT / "setting" / "recipes"
PROJECTS = ROOT / "data" / "projects"
DEPTHS = ("快速", "深入")
MAX_SIZE = 20_000
_VAR = re.compile(r"\{\{\s*([^{}\n]*?)\s*\}\}")


class RecipeError(ValueError):
    """訊息會直接給使用者或模型看。"""


def check_name(name):
    name = str(name or "").strip()
    if not name or len(name) > 40 or name.startswith(".") or re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or name.endswith("."):
        raise RecipeError('範本名稱要 1～40 個字，而且不能有 \\ / : * ? " < > |，也不能用句點開頭或結尾。')
    return name


def _project_dir(pid):
    pid = re.sub(r"[^0-9a-f]", "", str(pid or ""))
    return PROJECTS / pid / "recipes" if pid else None


def parse(text):
    """檔案內容 → {"desc", "depth", "vars": [{"name", "required", "hint", "default"}], "body"}。格式不對就丟 RecipeError。"""
    lines = str(text or "").lstrip("\ufeff").replace("\r\n", "\n").split("\n")
    if lines[0].strip() != "---" or "---" not in [x.strip() for x in lines[1:]]:
        raise RecipeError("範本開頭要有一段用 --- 包起來的欄位（說明、模型、變數）。")
    end = next(i for i, x in enumerate(lines) if i and x.strip() == "---")
    out = {"desc": "", "depth": "快速", "vars": [], "body": "\n".join(lines[end + 1:]).strip()}
    seen = set()
    for n, line in enumerate(lines[1:end], 2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"\s*([^:：]+?)\s*[:：]\s*(.*?)\s*$", line)
        if not m:
            raise RecipeError(f"第 {n} 行看不懂：「{line.strip()}」。每行要寫成「欄位: 值」。")
        key, value = m.group(1), m.group(2)
        if key in seen:
            raise RecipeError(f"第 {n} 行的「{key}」重複了。")
        seen.add(key)
        kind, dot, var = key.partition(".")
        if key == "說明":
            out["desc"] = value
        elif key == "模型":
            if value not in DEPTHS:
                raise RecipeError(f"「模型」只能是 {'、'.join(DEPTHS)}，現在是「{value}」。")
            out["depth"] = value
        elif dot and kind in ("變數", "預設") and var.strip():
            var = var.strip()
            if any(v["name"] == var for v in out["vars"]):
                raise RecipeError(f"變數「{var}」宣告了兩次。")
            need = kind == "變數"
            out["vars"].append({"name": var, "required": need, "hint": value if need else "", "default": None if need else value})
        else:
            raise RecipeError(f"第 {n} 行有不認得的欄位「{key}」。可以用：說明、模型、變數.名稱、預設.名稱。")
    if not out["body"]:
        raise RecipeError("範本沒有內容。")
    used, declared = set(_VAR.findall(out["body"])), {v["name"] for v in out["vars"]}
    if used - declared:
        raise RecipeError("內容用到沒有宣告的變數：" + "、".join("{{%s}}" % x for x in sorted(used - declared)) +
                          "。請在開頭加上「變數.名稱: 說明」，或檢查有沒有打錯字。")
    if declared - used:
        raise RecipeError("宣告了但內容沒用到的變數：" + "、".join(sorted(declared - used)) + "。")
    return out


def _load(path, source, pid=None):
    item = {"name": path.stem, "source": source, "project": pid}
    try:
        text = path.read_text(encoding="utf-8-sig")
        item["text"] = text
        item.update(parse(text), error=None)
    except (OSError, UnicodeDecodeError) as e:
        item.update(error=f"讀不到檔案：{e}", desc="", vars=[], depth="快速", text=item.get("text", ""))
    except RecipeError as e:
        item.update(error=str(e), desc="", vars=[], depth="快速")
    return item


def listing(pid=None):
    """可以用的範本（同名只留優先的那個）。壞掉的也列出來並附原因，使用者才知道要修哪裡。"""
    found = {}
    for folder, source in ((BUILTIN, "內建"), (SHARED, "共用"), (_project_dir(pid), "專案")):
        if folder and folder.is_dir():
            for f in sorted(folder.glob("*.md")):
                found[f.stem] = {**_load(f, source, pid if source == "專案" else None),
                                 "overrides": f.stem in found}
    return sorted(found.values(), key=lambda r: ({"專案": 0, "共用": 1, "內建": 2}[r["source"]], r["name"]))


def everywhere():
    """所有專案的範本加上共用、內建（給 Claude 的工具說明用）。"""
    out = listing()
    for d in sorted(PROJECTS.glob("*/recipes")) if PROJECTS.is_dir() else []:
        out += [r for r in listing(d.parent.name) if r["source"] == "專案"]
    return out


def find(name, pid=None):
    """找範本。沒指定專案、共用和內建也沒有時，看看是不是某一個專案的範本。"""
    name = check_name(name)
    hit = next((r for r in listing(pid) if r["name"] == name), None)
    if not hit and not pid:
        owned = [r for r in everywhere() if r["name"] == name]
        if len(owned) > 1:
            raise RecipeError(f"有 {len(owned)} 個專案都有「{name}」這個範本，請指定專案。")
        hit = owned[0] if owned else None
    if not hit:
        names = "、".join(r["name"] for r in (listing(pid) if pid else everywhere())) or "（還沒有範本）"
        raise RecipeError(f"找不到範本「{name}」。現有的範本：{names}")
    if hit["error"]:
        raise RecipeError(f"範本「{name}」有錯，還不能用：{hit['error']}")
    return hit


def usage(r):
    """一行說明：名稱（必填變數*、可省略的變數）：用途。"""
    vs = "、".join(v["name"] + ("*" if v["required"] else "") for v in r["vars"])
    return f"{r['name']}" + (f"（{vs}）" if vs else "") + (f"：{r['desc']}" if r["desc"] else "")


def render(name, values=None, text="", pid=None):
    """代入變數。回傳 {"text", "depth", "project"}；缺必填變數或給了不存在的變數就報錯（這時還沒有啟動模型）。"""
    r = find(name, pid)
    if values is not None and not isinstance(values, dict):
        raise RecipeError("變數要用「名稱: 值」的格式給。")
    values = {str(k).strip(): ("\n".join(map(str, v)) if isinstance(v, list) else str(v)).strip()
              for k, v in (values or {}).items() if v is not None}
    names = [v["name"] for v in r["vars"]]
    extra = [k for k in values if k not in names]
    missing = [v["name"] for v in r["vars"] if v["required"] and not values.get(v["name"])]
    if extra or missing:
        raise RecipeError(f"範本「{r['name']}」" + "；".join(
            (["沒有這些變數：" + "、".join(extra)] if extra else []) +
            (["還缺：" + "、".join(missing)] if missing else [])) + f"。用法：{usage(r)}（* 是必填）")
    full = {v["name"]: values.get(v["name"]) or v["default"] or "" for v in r["vars"]}
    body = _VAR.sub(lambda m: full[m.group(1)], r["body"])         # 只代入一次：值裡面剛好有 {{ }} 也不會再展開
    text = str(text or "").strip()
    return {"text": body + (f"\n\n## 這次另外要做的\n{text}" if text else ""), "depth": r["depth"],
            "project": r["project"], "name": r["name"]}


# ---------- 重複的要求：同樣的話寫到第三次，就提議存成範本 ----------
ASKS = ROOT / "data" / "asks.json"
_ASKS_LOCK = threading.Lock()


def _keys(text):
    """把要求拆成一句一句（太短的不算），比對時不管標點和空白。"""
    parts = (re.sub(r"[\W_]+", "", x) for x in re.split(r"[\n。；;！？!?]", str(text or "")))
    return {x for x in parts if len(x) >= 10}


def _overlap(a, b):
    """a 有多少比例（依字數）也出現在 b。"""
    total = sum(map(len, a))
    return sum(map(len, a & b)) / total if total else 0


def note_ask(text, cid, known=None):
    """記下一則要求，回傳這是第幾次出現差不多的（同一段對話只算一次）。不值得提議時回傳 0：
    太短、已經有差不多的範本、或之前提議過了。known：第一次使用時，拿過去的 [(對話編號, 內容)] 當底。"""
    keys = _keys(text)
    if sum(map(len, keys)) < 60 or len(keys) < 2:
        return 0
    with _ASKS_LOCK:
        try:
            rows = json.loads(ASKS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rows = [{"cid": c, "keys": sorted(k)} for c, t in (known() if known else []) if len(k := _keys(t)) >= 2]
        like = [r for r in rows if r["cid"] != cid and _overlap(keys, set(r["keys"])) >= 0.6]
        count = len({r["cid"] for r in like}) + 1
        told = any(r.get("told") for r in like)
        covered = any(_overlap(keys, _keys(r.get("text"))) >= 0.6 for r in everywhere())
        suggest = count >= 3 and not told and not covered
        if not any(r["cid"] == cid and _overlap(keys, set(r["keys"])) >= 0.6 for r in rows):
            rows.append({"cid": cid, "keys": sorted(keys), **({"told": True} if suggest else {})})
        try:
            ASKS.parent.mkdir(parents=True, exist_ok=True)
            ASKS.write_text(json.dumps(rows[-400:], ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    return count if suggest else 0


def save(name, text, pid=None):
    name = check_name(name)
    if len(text) > MAX_SIZE:
        raise RecipeError(f"範本太長（最多 {MAX_SIZE:,} 字）。")
    parse(text)
    folder = _project_dir(pid) or SHARED
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"{name}.tmp"
    tmp.write_text(text.replace("\r\n", "\n"), encoding="utf-8")
    tmp.replace(folder / f"{name}.md")


def delete(name, pid=None):
    """只刪使用者自己的；內建的刪不掉（刪掉同名的共用範本，就會回到內建版）。"""
    f = (_project_dir(pid) or SHARED) / f"{check_name(name)}.md"
    if not f.is_file():
        raise RecipeError(f"找不到「{name}」，或它是內建的範本（內建的不能刪）。")
    f.unlink()

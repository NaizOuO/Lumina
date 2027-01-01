# -*- coding: utf-8 -*-
"""引文核對：回答裡附了出處的原話、行號、頁碼，由程式拿去和原檔比對。不用模型，也不花額度。

只管「核對得了」的：
- 附了出處（時間點、頁碼、行號、檔名）的引號內容 → 原檔有沒有這句、位置對不對、數字一不一樣
- 檔名:行號 → 檔案有沒有那一行；PDF 第幾頁 → 有沒有超出總頁數
影片、錄音、圖片、掃描的 PDF 沒有文字可以比，不猜，直接說沒核對。沒附出處的引號多半是名詞或強調，不算引文。

單獨跑一個程序（python cites.py，從 stdin 讀 JSON）：PDFium 不能好幾個執行緒一起用，讀大檔卡住時也能直接關掉。
"""
import json
import re
import sys
import time
import unicodedata
from bisect import bisect_right
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent
TEXT_EXT = {".txt", ".md", ".mdx", ".srt", ".vtt", ".json", ".jsonl", ".csv", ".tsv", ".log", ".html", ".css", ".js", ".mjs", ".ts", ".tsx", ".jsx",
            ".py", ".ps1", ".bat", ".sh", ".c", ".h", ".cpp", ".hpp", ".cs", ".java", ".go", ".rs", ".rb", ".php", ".sql", ".xml", ".yaml", ".yml",
            ".toml", ".ini", ".typ", ".tex"}
MAX_BYTES, MAX_PAGES, BUDGET = 8_000_000, 600, 25
CLOSE, LOOSE = 0.78, 0.4     # 像到 CLOSE：當作同一句（模型常順手修掉語音辨識的錯字）；在 LOOSE 以上：改寫過；更低：找不到
T_SLACK, L_SLACK = 75, 4     # 時間點差幾秒、行號差幾行以內算對

TIME = re.compile(r"(?<![\d:.])(?:(\d{1,2}):)?(\d{1,3}):([0-5]\d)(?![\d:])")
PAGE = re.compile(r"第\s*(\d{1,4})\s*頁|(?<![A-Za-z])[pP]\.?\s?(\d{1,4})(?![\d.]*[A-Za-z%])")
LINE = re.compile(r"第\s*(\d{1,6})\s*行|(?<![A-Za-z0-9])L(\d{1,6})\b")
FILE = re.compile(r"([^\s`「」()（）\[\]<>|*：，、。\"']+\.[A-Za-z0-9]{1,5})(?:#L|:|：)(\d{1,6})(?!\d|:\d)")
QUOTE = re.compile(r"「([^「」\n]{4,400})」|『([^『』\n]{4,400})』|“([^“”\n]{6,400})”|(?<![\w=])\"([^\"\n]{8,400})\"(?!\w)")
LINK = re.compile(r"\]\([^()\s]*?([^/()\s]+?)(?:#L(\d+)[^()\s]*)?\)")       # [文字](路徑#L12-L30)
# 這些字後面的引號不是在引原檔，而是在說「沒有這句」或建議改成什麼
NOT_QUOTE = re.compile(r"(未提|沒提|沒有|未有|並無|不是|而非|改成|改為|改寫|應為|應寫|建議|補上|補充|新增|例如|所謂|誤[稱寫標植]?|漏|捏造|自創)[^「」『』“”]{0,10}$")
GAP = re.compile(r"…+|\.{3,}|⋯+|[（(](?:中略|略)[）)]|\[\.*\]")


def norm(s):
    return "".join(c for c in unicodedata.normalize("NFKC", s).lower() if c.isalnum())


def digits(s):
    """只留數字（中文數字也算），用來比「數字有沒有一樣」。十、百這種位數字拿掉：10 和十都當成 1。"""
    s = s.translate(str.maketrans("一二兩三四五六七八九", "1223456789"))
    return re.sub(r"\D", "", re.sub(r"(?<!\d)[十百千萬]", "1", s)).replace("0", "")


def new_numbers(q, around):
    """引文裡有、原檔那一段附近卻沒有的數字。"""
    have = digits(around)
    return [d for d in re.findall(r"\d+", q) if d not in around and digits(d) not in have]


def same_words(a, b):
    """拿掉數字以後是不是同一句。"""
    from difflib import SequenceMatcher
    a, b = (re.sub(r"\d+", "", x) for x in (a, b))
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.85


def cjk(s):
    return sum("\u3040" <= c <= "\u9fff" for c in s) / max(1, len(s))


class Source:
    """一個原檔：接成一長串只剩文字的字串，另外記每一段在原檔的位置（行號、頁碼、秒數）。"""

    def __init__(self, path, name=None):
        self.path, self.name = Path(path), name or Path(path).name
        self.kind, self.total, self.why = None, 0, None
        self.starts, self.where, parts, n = [], [], [], 0
        for at, text in self._units():
            t = norm(text)
            if t:
                self.starts.append(n); self.where.append(at); parts.append(t)
                n += len(t)
        self.text = "".join(parts)
        self.cjk = cjk(self.text[:20000])
        if not self.text and not self.why:
            self.why = "沒有文字"
        self.grams = None

    def _units(self):
        ext = self.path.suffix.lower()
        if ext == ".pdf":
            yield from self._pdf()
        elif ext in TEXT_EXT:
            try:
                if self.path.stat().st_size > MAX_BYTES:
                    self.why = "檔案太大"
                    return
                raw = self.path.read_bytes()
            except OSError:
                self.why = "讀不到"
                return
            text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "replace")
            lines = text.splitlines()
            self.total = len(lines)
            if ext in (".srt", ".vtt"):
                self.kind, now = "time", 0
                for l in lines:
                    m = re.match(r"\s*(?:(\d+):)?(\d+):(\d+)[,.]\d+\s*-->", l)
                    if m:
                        now = int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3])
                    elif l.strip() and not l.strip().isdigit():
                        yield now, l
            else:
                self.kind = "line"
                yield from enumerate(lines, 1)
        else:
            self.why = "沒有文字可以比"

    def _pdf(self):
        sys.path[:0] = [str(ROOT / "components" / "pdfium"), str(ROOT / "tools")]
        try:
            import pypdfium2 as pdfium
            from lumina import page_text
            doc = pdfium.PdfDocument(str(self.path))
        except Exception:
            self.why = "讀不到"
            return
        try:
            self.kind, self.total, blank = "page", len(doc), 0
            for i in range(min(self.total, MAX_PAGES)):
                t = page_text(doc, i)
                blank += len(t.strip()) < 30
                yield i + 1, t
            if blank > self.total * 0.5 or self.total > MAX_PAGES:       # 掃描檔、太長的書：找不到不代表沒有
                self.why = "大部分是圖片" if self.total <= MAX_PAGES else "頁數太多"
        finally:
            doc.close()

    def at(self, pos):
        return self.where[bisect_right(self.starts, pos) - 1]

    def exact(self, q):
        out, i = [], self.text.find(q)
        while i >= 0 and len(out) < 50:
            out.append(self.at(i))
            i = self.text.find(q, i + 1)
        return out

    def close(self, q):
        """最像的一段：(相似度, 位置, 那段文字, 連同前後幾個字)。用三個字的片段投票找大概位置，再仔細比。"""
        from difflib import SequenceMatcher
        if self.grams is None:
            self.grams = {}
            for i in range(len(self.text) - 2):
                self.grams.setdefault(self.text[i:i + 3], []).append(i)
        votes = Counter()
        for i in range(len(q) - 2):
            hits = self.grams.get(q[i:i + 3], ())
            if len(hits) < 400:                       # 到處都有的片段沒有幫助
                for p in hits:
                    votes[(p - i) // 12] += 1
        best = (0, None, "", "")
        for b, _ in votes.most_common(4):
            a = max(0, b * 12 - 6)
            seg = self.text[a:a + len(q) + 24]
            sm = SequenceMatcher(None, q, seg, autojunk=False)
            blocks = [m for m in sm.get_matching_blocks() if m.size > 1]
            if not blocks:
                continue
            lo, hi = blocks[0].b, blocks[-1].b + blocks[-1].size
            hit = sum(m.size for m in blocks)
            r = hit / max(len(q), hi - lo)            # 引文有多少在原檔裡：只有前半句一樣不能算同一句
            if r > best[0] and hi - lo >= len(q) * 0.5:
                best = (r, self.at(a + lo), seg[lo:max(hi, lo + len(q))], self.text[max(0, a + lo - 8):a + hi + 8])
        return best


def secs(m):
    return int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3])


def say(kind, v):
    return f"{v // 60:02d}:{v % 60:02d}" if kind == "time" else f"第 {v} 頁" if kind == "page" else f"第 {v} 行"


def refs(line):
    """一行裡所有的出處：[(種類, 值, 開始, 結束, 檔名或 None)]。"""
    out = [("time", secs(m), m.start(), m.end(), None) for m in TIME.finditer(line)]
    out += [("page", int(m[1] or m[2]), m.start(), m.end(), None) for m in PAGE.finditer(line)]
    out += [("line", int(m[1] or m[2]), m.start(), m.end(), None) for m in LINE.finditer(line)]
    return out + [("line", int(m[2]), m.start(), m.end(), Path(m[1]).name.lower()) for m in FILE.finditer(line)]


def beside(line, a, b, where):
    """緊貼著引號的出處：前面 14 個字、後面 8 個字以內，中間沒有隔著別的句子或引號。一段時間（12:34–12:50）兩個都算。"""
    out = []
    for r in where:
        gap = line[r[3]:a] if r[3] <= a else line[b:r[2]] if r[2] >= b else None
        if gap is None:
            continue
        gap = TIME.sub("", gap) if r[0] == "time" else gap
        if len(gap) <= (14 if r[3] <= a else 8) and not re.search(r"[。；;，,「」『』“”]", gap):
            out.append(r)
    return out


def check(answer, files, find=None):
    """回答 + 原檔 → {"checked", "ok", "bad": [{"line", "text", "why"}], "skipped": [檔名（原因）]}。
    files：[(路徑, 顯示名稱)]；find(名稱) → 回答裡提到、但沒附上的檔案的路徑（工作資料夾裡的）。"""
    t0, src, skipped = time.time(), [], []
    for path, name in files:
        if time.time() - t0 > BUDGET:
            skipped.append(f"{name}（時間不夠）")
            continue
        s = Source(path, name)
        if s.why:
            skipped.append(f"{s.name}（{s.why}）")
        if s.text:
            src.append(s)
    byname = {k.lower(): s for s in src for k in (s.name, s.path.name)}      # 附件另存過，檔名前面會多一段編號
    res = {"checked": 0, "ok": 0, "bad": [], "loose": [], "skipped": skipped}
    partial = bool(skipped)                # 有檔案沒辦法比：「找不到」可能只是在那個檔案裡，不能說是錯的
    off_page, fence = [], False

    def bad(n, text, why, **k):
        res["bad"].append({"line": n, "text": text[:80], "why": why, **k})

    for n, line in enumerate(answer.splitlines(), 1):
        if line.lstrip().startswith("```"):
            fence = not fence
        if fence:
            continue
        cited = [(unquote(m[1]), int(m[2]), unquote(m[1]) + ":" + m[2]) for m in LINK.finditer(line) if m[2]]
        line = LINK.sub("]", line)                        # 連結的網址不是內容，裡面的數字會干擾
        cited += [(m[1], int(m[2]), m[0]) for m in FILE.finditer(line)]
        for name, v, shown in cited:                      # 檔名:行號
            s = byname.get(Path(name).name.lower())
            if not s and find:
                p = find(name)
                if p:
                    s = Source(p)
                    byname[s.name.lower()] = s
                    if s.text:
                        src.append(s)
            if s and s.kind == "line":
                res["checked"] += 1
                if v > s.total:
                    bad(n, shown, f"這個檔案只有 {s.total} 行")
                else:
                    res["ok"] += 1
        pdfs = [s for s in src if s.kind == "page"]
        if len(pdfs) == 1 and len(src) == 1 and not partial:             # 只有一份 PDF 時，頁碼一定是指它
            for kind, v, *_ in refs(line):
                if kind == "page" and v > pdfs[0].total:
                    res["checked"] += 1
                    bad(n, f"第 {v} 頁", f"這份 PDF 只有 {pdfs[0].total} 頁")
        if not src:
            continue
        where = refs(line)
        kinds = Counter(s.kind for s in src)
        for m in QUOTE.finditer(line):
            near = [r for r in beside(line, m.start(), m.end(), where) if r[0] in kinds]
            if not near or NOT_QUOTE.search(line[:m.start()]):
                continue
            raw = next(g for g in m.groups() if g)
            parts = [p for p in (norm(x) for x in GAP.split(raw)) if len(p) >= 8]
            if not parts:
                continue
            mine = cjk("".join(parts))
            same = [x for x in src if abs(x.cjk - mine) < 0.6]
            if len(same) < len(src) and not any(look(same, p) for p in parts):       # 英文原檔、中文引文：翻譯過的，沒辦法逐字比
                continue
            got = [look(src, p) for p in parts]
            if partial and any(g is None or g[3] < CLOSE for g in got):
                continue
            res["checked"] += 1
            lost = [i for i, g in enumerate(got) if g is None]
            if lost:
                bad(n, raw, "找不到這句" if len(lost) == len(got) else "有一段找不到")
                continue
            worst = min(got, key=lambda g: g[3])
            wrong = [d for p, g in zip(parts, got) if g[2] is not None for d in new_numbers(p, g[4])]
            if wrong and not all(same_words(p, g[2]) for p, g in zip(parts, got) if g[2] is not None):
                worst = (*worst[:3], 0)                   # 連字都不太一樣：是改寫，不是只有數字錯
            elif wrong:
                worst = (*worst[:3], 1)
            if worst[3] < CLOSE:                          # 有寫出處、加了引號，但不是原句
                res["loose"].append({"line": n, "text": raw[:80], "why": f"原檔是「{worst[2][:60]}」", "at": say(worst[0].kind, worst[1][0])})
                continue
            s, spots, seg, alike, _ = got[0]
            if wrong:
                bad(n, raw, f"數字 {'、'.join(wrong[:3])} 和原檔不同，原檔是「{next(g[2] for g in got if g[2])[:60]}」", at=say(s.kind, spots[0]))
                continue
            want = [r[1] for r in near if r[0] == s.kind and (byname.get(r[4]) is s if r[4] else kinds[s.kind] == 1)]
            slack = {"time": T_SLACK, "line": L_SLACK, "page": 1}[s.kind]
            if want and alike >= 0.9 and not any(abs(v - p) <= slack or (s.kind == "time" and min(want) - slack <= p <= max(want) + slack) for v in want for p in spots):
                v = min(want, key=lambda v: abs(v - spots[0]))
                item = (n, raw, f"有這句，但位置在{say(s.kind, spots[0])}，不是{say(s.kind, v)}")
                if s.kind == "page":
                    off_page.append((spots[0] - v, item))
                else:
                    bad(*item)
                    continue
            else:
                res["ok"] += 1
    # 書上印的頁碼和 PDF 的第幾頁常差固定幾頁：大家都差一樣多，就是用了印刷頁碼，不算錯
    common = Counter(k for k, _ in off_page).most_common(1)
    for k, item in off_page:
        if common[0][1] >= 2 and k == common[0][0]:
            res["ok"] += 1
        else:
            bad(*item)
    res["bad"].sort(key=lambda b: b["line"])
    return res


def look(src, q):
    """(原檔, [位置], 相近時的原文或 None, 相似度, 前後文)；找不到回傳 None。"""
    for s in src:
        hit = s.exact(q)
        if hit:
            return s, hit, None, 1, ""
    best, where = (0, None, "", ""), None
    for s in src:
        c = s.close(q)
        if c[0] > best[0]:
            best, where = c, s
    return (where, [best[1]], best[2], best[0], best[3]) if best[0] >= LOOSE else None


def worth(text):
    """回答裡有沒有可能核對得了的東西。沒有就不用另外開程序。"""
    return bool(FILE.search(text) or LINK.search(text) or PAGE.search(text) or (QUOTE.search(text) and (TIME.search(text) or LINE.search(text))))


def note(res, limit=5):
    """核對結果 → 給派工的人看的幾行字。沒有可以核對的就不寫。"""
    if not res or not res.get("checked"):
        return ""
    bad = res["bad"]
    loose = res.get("loose") or []
    head = f"引文核對（程式比對原檔）：{res['checked']} 處，{res['ok']} 處相符"
    head += (f"，{len(loose)} 處加了引號但不是原句" if loose else "") + (f"，{len(bad)} 處對不上" if bad else "") + ("：" if bad or loose else "。")
    rows = [f"- 全文第 {b['line']} 行「{b['text']}」：{b['why']}" for b in bad[:limit]]
    if len(bad) > limit:
        rows.append(f"- …對不上的還有 {len(bad) - limit} 處")
    rows += [f"- 全文第 {b['line']} 行「{b['text']}」不是原句，{b['why']}（{b['at']}）" for b in loose[:3]]
    if res.get("skipped"):
        rows.append("- 沒辦法比對：" + "、".join(res["skipped"][:6]))
    return "\n".join([head] + rows)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    d = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    root = Path(d["work_dir"]).resolve() if d.get("work_dir") else None

    def find(name):
        try:
            p = (root / name).resolve() if root else None
            return p if p and p.is_file() and root in p.parents else None
        except (OSError, ValueError):
            return None
    print(json.dumps(check(d["answer"], [tuple(x) for x in d["files"]], find), ensure_ascii=False))

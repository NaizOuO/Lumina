# -*- coding: utf-8 -*-
"""介面翻譯的檢查：index.html 裡每一句中文都要在 static/i18n.js 有英文和日文，佔位符要一樣；再用 node 跑幾句看組得對不對。

    python -X utf8 dev/i18n_test.py            改了介面文字就跑；漏掉的會列出來
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CJK = re.compile(r"[\u3400-\u9fff]")
fails, count = [], 0


def check(label, got, want=True):
    global count
    count += 1
    if got != want:
        fails.append(f"{label}：得到 {str(got)[:300]!r}，應該是 {want!r}")


def literals(js):
    """JS 裡的字串與樣板字串；樣板裡的 ${…} 換成 {0}、{1}…"""
    i, n, prev = 0, len(js), ""
    while i < n:
        c = js[i]
        if js.startswith("//", i):
            i = js.find("\n", i)
            if i < 0:
                return
            continue
        if js.startswith("/*", i):
            i = js.index("*/", i) + 2
            continue
        if c == "/" and (prev in "(,=:[!&|?{};" or js[max(0, i - 7):i].endswith("return ")):      # 正規表示式
            j, box = i + 1, False
            while js[j] != "/" or box:
                if js[j] == "\\":
                    j += 1
                elif js[j] in "[]":
                    box = js[j] == "["
                j += 1
            i, prev = j + 1, "/"
            continue
        if c in "\"'":
            j = i + 1
            while js[j] != c:
                j += 2 if js[j] == "\\" else 1
            yield js[i + 1:j]
            i, prev = j + 1, c
            continue
        if c == "`":
            j, buf, k = i + 1, "", 0
            while js[j] != "`":
                if js[j] == "\\":
                    buf += js[j:j + 2]
                    j += 2
                elif js.startswith("${", j):
                    e = end_of(js, j + 2)
                    yield from literals(js[j + 2:e])
                    buf += "{%d}" % k
                    k, j = k + 1, e + 1
                else:
                    buf += js[j]
                    j += 1
            yield buf
            i, prev = j + 1, "`"
            continue
        if not c.isspace():
            prev = c
        i += 1


def end_of(js, e):
    """${ 後面對應的 } 在哪裡。"""
    depth = 1
    while True:
        c = js[e]
        if c in "\"'":
            e += 1
            while js[e] != c:
                e += 2 if js[e] == "\\" else 1
        elif c == "`":
            e += 1
            while js[e] != "`":
                e = end_of(js, e + 2) + 1 if js.startswith("${", e) else e + (2 if js[e] == "\\" else 1)
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if not depth:
                return e
        e += 1


flat = lambda s: re.sub(r"\s+", " ", s.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&").replace("&nbsp;", " ")).strip()


def pieces(t):
    """一段 HTML（或純文字）會顯示出來的每一句。"""
    yield from re.findall(r'(?:title|placeholder|aria-label)=\\?"([^"]*?)\\?"', t)
    yield from re.split(r"<[^>]*>", t)


html = (ROOT / "static/index.html").read_text(encoding="utf-8")
body = html[html.index("<body"):]
used = set()
for t in pieces(re.sub(r"<script.*?</script>|<!--.*?-->", "", body, flags=re.S)):
    used.add(flat(t))
for sc in re.findall(r"<script>(.*?)</script>", html, re.S):
    for lit in literals(sc):
        if CJK.search(lit):
            used.update(flat(p.replace("\\n", "\n")) for p in pieces(lit))
used = {u for u in used if CJK.search(u)}

src = (ROOT / "static/i18n.js").read_text(encoding="utf-8")
rows = [json.loads(l.rstrip(",")) for l in src.splitlines() if l.startswith('["')]
have = {flat(r[0]) for r in rows}
missing = sorted(used - have)
check("介面上的每一句都有翻譯", missing, [])
hold = lambda s: sorted(re.findall(r"\{\w+\}", s))
check("每一列都是中、英、日三欄", [r[0] for r in rows if len(r) != 3 or not all(x.strip() for x in r)], [])
check("佔位符一樣", [r[0] for r in rows if not hold(r[0]) == hold(r[1]) == hold(r[2])], [])
KEEP = ("說明", "模型", "變數", "預設", "啟動", "中文", "日本語", "主題", "範圍", "快速", "名稱", "全部")      # 範本欄位和檔名：程式只認中文
bare = lambda s: re.sub("|".join(KEEP), "", s)
check("英文裡沒有留下中文", [r[1] for r in rows if CJK.search(bare(r[1]))], [])
check("沒有重複的列", len(have), len({r[0] for r in rows}))

if shutil.which("node"):
    CASES = {"en": {"派來的工作 · 2 件進行中": "Assigned jobs · 2 running", "副帳 1 · 剩 77%": "Extra account 1 · 77% left", "  設定 ": "  Settings ",
                    "刪除專案「設定」？\n\n專案裡上傳的 3 個檔案會被刪除，對話會留下來，移到專案外面。":
                        "Delete project \"設定\"?\n\nThe 3 uploaded file(s) in this project will be deleted. Chats will be kept and moved outside the project.",
                    "早安，今天想研究什麼？": "Good morning. What are you working on today?", "沒有翻過的句子": "沒有翻過的句子", "Hello": "Hello",
                    "會連上網路：arxiv.org": "Will access the network: arxiv.org"},
             "ja": {"派來的工作 · 2 件進行中": "依頼された作業 · 2 件が実行中", "今天": "今日"}}
    for lang, cases in CASES.items():
        js = ("globalThis.window=globalThis;globalThis.document={documentElement:{dataset:{lang:%s}}};globalThis.NodeFilter={};"
              "globalThis.MutationObserver=class{observe(){}};for(const k of ['alert','confirm','prompt'])globalThis[k]=()=>0;%s;"
              "console.log(JSON.stringify(%s.map(x=>T(x))))") % (json.dumps(lang), src, json.dumps(list(cases), ensure_ascii=False))
        p = subprocess.run(["node", "-"], input=js.encode("utf-8"), capture_output=True)
        got = json.loads(p.stdout.decode("utf-8") or "[]") or p.stderr.decode("utf-8", "replace")[-300:]
        for (k, want), g in zip(cases.items(), got if isinstance(got, list) else [got] * len(cases)):
            check(f"{lang} {k!r}", g, want)

for f in fails:
    print("✗", f)
for m in missing:
    print("   漏：", json.dumps(m, ensure_ascii=False))
print(f"{count} 項檢查，{len(fails)} 項失敗（{len(rows)} 句）")
sys.exit(bool(fails))

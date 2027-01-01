# -*- coding: utf-8 -*-
"""引文核對的測試：不連網、不用模型。發布前必跑。

    python -X utf8 dev/cites_test.py
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import cites  # noqa: E402

fails, count = [], 0


def check(label, got, want=True):
    global count
    count += 1
    if got != want:
        fails.append(f"{label}：得到 {str(got)[:300]!r}，應該是 {want!r}")


tmp = tempfile.TemporaryDirectory(prefix="lumina_cites_")
T = Path(tmp.name)
rows = [(65, "今天先講均線的基本概念"), (605, "這個雖然有突破 可是季線趨勢向下"), (609, "所以突破反而就是一個賣點"), (1325, "停損設在三十六塊八 大概是百分之五"),
        (1500, "年線在 240 天 這個是最長的"), (2410, "如果你不賣 好 等到這根黑K棒 那你也要賣")]
ts = lambda s: f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d},000"
(T / "課.srt").write_text("\n".join(f"{i}\n{ts(s)} --> {ts(s + 4)}\n{t}\n" for i, (s, t) in enumerate(rows, 1)), encoding="utf-8")
(T / "a.py").write_text("\n".join(f"x{i} = {i}" for i in range(1, 51)), encoding="utf-8")
(T / "筆記.md").write_text("\n".join(["# 標題", "", "每件工作最多重做兩次，之後交給人看。", ""] + ["無關的一行"] * 20 + ["同一個資料夾同時只能有一件工作"]), encoding="utf-8")
(T / "en.md").write_text("The reviewer is a separate agent with a narrower job.\n" * 3, encoding="utf-8")
(T / "片.mp4").write_bytes(b"0")
srt, py, md, en, mp4 = ((str(T / n), n) for n in ("課.srt", "a.py", "筆記.md", "en.md", "片.mp4"))


def one(text, *files, find=None):
    r = cites.check(text, list(files), find)
    return r["checked"], r["ok"], [b["why"] for b in r["bad"]], len(r["loose"])


# ---- 對的不能誤報 ----
check("原句加時間點", one("老師說「所以突破反而就是一個賣點」（10:09）", srt), (1, 1, [], 0))
check("標點、空白不同也算同一句", one("10:05「這個雖然有突破，可是，季線趨勢向下」", srt), (1, 1, [], 0))
check("跨好幾句", one("10:05–10:12「這個雖然有突破，可是季線趨勢向下，所以突破反而就是一個賣點」", srt), (1, 1, [], 0))
check("中間省略", one("「這個雖然有突破可是季線……突破反而就是一個賣點」（10:05）", srt), (1, 1, [], 0))
check("模型修掉錯字", one("10:09「所以突破反倒就是一個賣點」", srt), (1, 1, [], 0))
check("中文數字和阿拉伯數字", one("25:00「年線在二四〇天，這個是最長的」".replace("二四〇", "240"), srt), (1, 1, [], 0))
check("沒附出處的引號不管", one("這就是所謂的「多頭排列加上量能放大」。", srt), (0, 0, [], 0))
check("說沒有這句的不管", one("10:09 未提「均線糾結之後一定會噴出」", srt), (0, 0, [], 0))
check("建議改寫的不管", one("p.3 建議改成「均線糾結之後一定會噴出」", srt), (0, 0, [], 0))
check("程式碼區塊不管", one("```\n10:09「均線糾結之後一定會噴出大漲」\n```", srt), (0, 0, [], 0))
check("英文原檔、中文引文不比", one("第 1 行「審查者是另一個工作範圍比較小的代理」", en), (0, 0, [], 0))
check("行號差一點點", one("第 5 行「每件工作最多重做兩次，之後交給人看」", md), (1, 1, [], 0))
check("檔名加行號", one("問題在 a.py:20，另外看 `a.py:50`", py), (2, 2, [], 0))
check("網址、時間不會被當成檔名行號", one("http://127.0.0.1:8765 和 12:30:05", py), (0, 0, [], 0))

# ---- 錯的要抓到 ----
check("編出來的話", one("老師在 10:09「均線糾結之後一定會噴出大漲」", srt), (1, 0, ["找不到這句"], 0))
check("時間點寫錯", one("「所以突破反而就是一個賣點」（30:20）", srt)[2], ["有這句，但位置在10:09，不是30:20"])
check("行號寫錯", one("第 20 行「每件工作最多重做兩次，之後交給人看」", md)[2], ["有這句，但位置在第 3 行，不是第 20 行"])
check("數字改掉", one("25:00「年線在 120 天，這個是最長的」", srt)[2][0][:6], "數字 120")
check("超過檔案行數", one("見 a.py:80", py), (1, 0, ["這個檔案只有 50 行"], 0))
check("連結裡的行號", one("[a.py](file:///C:/x/a.py#L99)", py)[2], ["這個檔案只有 50 行"])
check("改寫過的分開列", one("10:05「雖然有突破，不過因為季線的趨勢還是向下」", srt)[2:], ([], 1))
check("前半句對、後半句換掉", one("第 3 行「每件工作最多重做兩次，之後直接自動送出去」", md)[2:], ([], 1))
check("時間地點換掉", one("10:09「所以突破反而就是一個買進的訊號」", srt)[1:], (0, [], 1))
check("一段是真的、一段是編的", one("「所以突破反而就是一個賣點……月線翻揚才能加碼買進」（10:09）", srt)[2], ["有一段找不到"])

# ---- 沒辦法比的不能亂說 ----
r = cites.check("01:05「完全沒有出現過的一句話喔」", [srt, mp4])
check("有影片沒辦法比時，找不到不算錯", (r["checked"], r["bad"], r["skipped"]), (0, [], ["片.mp4（沒有文字可以比）"]))
check("有影片時，找得到的照樣核對", one("10:09「所以突破反而就是一個賣點」", srt, mp4), (1, 1, [], 0))
check("附件不見了", cites.check("x", [(str(T / "沒有.md"), "沒有.md")])["skipped"], ["沒有.md（讀不到）"])

# ---- 附件另存過的檔名、工作資料夾裡的檔案 ----
staged = T / "ab12cd_a.py"
staged.write_bytes((T / "a.py").read_bytes())
check("附件的兩種檔名都認得", one("a.py:60 和 ab12cd_a.py:70", (str(staged), "a.py"))[2], ["這個檔案只有 50 行"] * 2)
run = lambda answer, **k: json.loads(subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "cites.py")], capture_output=True,
                                                    input=json.dumps({"answer": answer, "files": [], "work_dir": str(T), **k}).encode()).stdout.decode("utf-8"))
check("工作資料夾裡的檔案", [b["why"] for b in run("a.py:77")["bad"]], ["這個檔案只有 50 行"])
check("不讀工作資料夾以外的", run("../secret.py:77 和 C:/Windows/win.ini:9999")["checked"], 0)

# ---- PDF ----
try:
    sys.path[:0] = [str(ROOT / "components" / "pdfium")]
    import pypdfium2  # noqa: F401
    text = [f"Page {i} talks about topic number {i * 11} and the moving average rule {w}." for i, w in
            enumerate(("alpha", "bravo", "charlie", "delta", "echo", "foxtrot"), 1)]
    objs = ["<</Type/Catalog/Pages 2 0 R>>", f"<</Type/Pages/Count 6/Kids[{' '.join(f'{4 + 2 * i} 0 R' for i in range(6))}]>>", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    for i, t in enumerate(text):
        s = f"BT /F1 12 Tf 50 700 Td ({t}) Tj ET"
        objs += [f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Resources<</Font<</F1 3 0 R>>>>/Contents {5 + 2 * i} 0 R>>", f"<</Length {len(s)}>>stream\n{s}\nendstream"]
    out, pos = "%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        pos.append(len(out)); out += f"{i} 0 obj\n{o}\nendobj\n"
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{p:010d} 00000 n \n" for p in pos) + f"trailer<</Size {len(objs) + 1}/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF"
    (T / "b.pdf").write_bytes(out.encode("latin-1"))
    pdf = (str(T / "b.pdf"), "b.pdf")
    check("PDF 原句", one('p.3 "talks about topic number 33 and the moving average"', pdf), (1, 1, [], 0))
    check("PDF 頁碼寫錯", one('p.6 "talks about topic number 11 and the moving average rule alpha"', pdf)[2], ["有這句，但位置在第 1 頁，不是第 6 頁"])
    check("超過總頁數", one("詳見第 9 頁", pdf)[2], ["這份 PDF 只有 6 頁"])
    check("印刷頁碼差固定幾頁不算錯", one('p.4 "topic number 11 and the moving average rule alpha"\np.5 "topic number 22 and the moving average rule bravo"', pdf), (2, 2, [], 0))
except ImportError:
    print("沒有 PDFium 元件，跳過 PDF 的項目")

# ---- 回報的文字 ----
check("沒有可以核對的就不寫", cites.note({"checked": 0, "ok": 0, "bad": [], "loose": [], "skipped": []}), "")
check("都對就一行", cites.note(cites.check("「所以突破反而就是一個賣點」（10:09）", [srt])), "引文核對（程式比對原檔）：1 處，1 處相符。")
n = cites.note(cites.check("「所以突破反而就是一個賣點」（30:20）", [srt]))
check("有錯寫清楚哪一行", all(x in n for x in ("1 處對不上", "全文第 1 行", "10:09")), True)
check("值不值得核對", [cites.worth(x) for x in ("你好", "「一二三四五六」", "a.py:3", "第 3 頁", "10:09「一二三四」")], [False, False, True, True, True])

for f in fails:
    print("✗", f)
print(f"{count} 項檢查，{len(fails)} 項失敗")
tmp.cleanup()
sys.exit(bool(fails))

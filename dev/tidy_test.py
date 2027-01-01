# -*- coding: utf-8 -*-
"""整理與清理的測試（全部在暫存資料夾裡，不碰使用者的資料，也不執行 agy）。發布前必跑。

    python -X utf8 dev/tidy_test.py
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import tidy     # noqa: E402

fails, count = [], 0


def check(label, got, want=True):
    global count
    count += 1
    if got != want:
        fails.append(f"{label}：得到 {got!r}，應該是 {want!r}")


tmp = tempfile.TemporaryDirectory(prefix="lumina_tidy_")
T = Path(tmp.name).resolve()
D, U, I, A = T / "data", T / "data/uploads", T / "images", T / "agy"
for d in (D / "history", U, I, A / "conversations", A / "brain", T / "work"):
    d.mkdir(parents=True)
NOW, DAY, OURS, BUSY, CALLS, SEEN = time.time(), 86400, set(), set(), [], []
t = tidy.Tidy(D, U, I, A, lambda: OURS, lambda: BUSY, lambda: "agy", lambda h, here: SEEN.append((h["id"], here)))
real_run = tidy.subprocess.run


def fake_run(cmd, **k):
    CALLS.append(cmd)
    for i in cmd[4:]:
        (A / "conversations" / f"{i}.db").unlink(missing_ok=True)


tidy.subprocess.run = fake_run
uid = lambda n: f"{n:08x}-0000-0000-0000-000000000000"
ids = {}


def conv(name, text, answer="答案", days=0, turns=1, files=(), **k):
    i = ids[name] = uid(len(ids) + 1)
    ms = []
    for n in range(turns):
        ms += [{"role": "user", "text": text if not n else "接著問", "files": list(files) if not n else []}, {"role": "assistant", "text": answer}]
    (D / "history" / f"{i}.json").write_text(json.dumps({"id": i, "title": name, "updated": NOW - days * DAY, "messages": ms, **k}), encoding="utf-8")
    OURS.add(i)
    db = A / "conversations" / f"{i}.db"
    db.write_bytes(b"x" * 1000)
    (A / "brain" / i).mkdir()
    return i


C = "\n\n---\n[交辦說明] 這件工作是 Claude 交給你的，結果會交回給 Claude"
WS = {"w1": {"id": "w1", "name": "我的專題", "work_dir": str(T / "work")}, "w2": {"id": "w2", "name": "test-game", "work_dir": str(T / "work")},
      "w3": {"id": "w3", "name": "搬走的", "work_dir": str(T / "nope")}}
conv("使用者問題", "想問薛丁格方程式的分離常數", days=400)
conv("使用者長對話", "幫我整理作業", days=400, turns=8)
conv("使用者談測試", "測試物理的學生要怎麼準備考試？我想知道方法", days=90)
conv("測試一", "測試：請回報目前模式")
conv("測試二", "v2.4.3 發布前測試：請只回覆「收到」。")
conv("測試三", "【階段3測試】這份論文的主要結論")
conv("沒回答", "課本第三章的題目", answer="（已中止或無回覆）", days=3)
conv("剛剛沒回答", "課本第三章的題目", answer="")
conv("派工舊", "分析這支影片" + C, days=40)
conv("派工查文獻", "請上網搜尋論文，整理角色記憶的做法" + C, days=90)
conv("派工新", "分析那支影片" + C, days=5)
conv("派工但使用者接著聊", "分析影片" + C, days=40, turns=5)
for n in range(4):
    conv(f"例行{n}", "這是一支盤後分析影片的候選停留畫面總覽圖，請挑出不該保留的格子。第" + str(n), days=10)
conv("專題", "寫程式", days=100, code="w1")
conv("舊遊戲測試", "寫遊戲", days=60, code="w2")
conv("新遊戲測試", "寫遊戲", days=10, code="w2")
conv("資料夾不在", "寫程式", days=1, code="w3")
conv("工作區移除", "寫程式", days=1, code="gone")
S = {r["title"]: r for r in t.suggest(WS)}
check("使用者自己問的不建議", [n for n in ("使用者問題", "使用者長對話", "使用者談測試", "派工查文獻", "派工但使用者接著聊", "專題") if n in S], [])
check("測試和沒回答：確定", [S.get(n, {}).get("sure") for n in ("測試一", "測試二", "測試三", "沒回答")], [True] * 4)
check("其他只是建議", [S.get(n, {}).get("sure") for n in ("派工舊", "例行0", "例行3", "舊遊戲測試", "資料夾不在", "工作區移除")], [False] * 6)
check("還新的不建議", [n for n in ("剛剛沒回答", "派工新", "新遊戲測試") if n in S], [])

# 保留、人工挑選、正在回答
t.keep([ids["測試一"]])
m = t.marks(); m["suggest"] = {ids["專題"]: "人工挑的"}; t._save_marks(m)
BUSY.add(ids["測試二"])
S = {r["title"]: r for r in t.suggest(WS)}
check("按保留就不再建議", "測試一" in S, False)
check("人工挑選的會出現", S["專題"]["reason"], "人工挑的")
check("正在回答的不建議", "測試二" in S, False)
check("正在回答的移不走", t.move([ids["測試二"]]), 0)
BUSY.clear()

# 移走、附件、復原
(U / "a.pdf").write_bytes(b"1"); (U / "shared.pdf").write_bytes(b"2"); (T / "outside.pdf").write_bytes(b"3")
x = conv("有附件", "看這份", files=[str(U / "a.pdf"), str(U / "shared.pdf"), str(T / "outside.pdf")])
y = conv("共用附件", "看這份", files=[str(U / "shared.pdf")])
check("移到回收區", t.move([x, x, "../../etc", "nope"]), 1)
check("只移走自己用到的附件", ((U / "a.pdf").exists(), (U / "shared.pdf").exists(), (T / "outside.pdf").exists()), (False, True, True))
check("對話從清單消失、專案副本同步", ((D / "history" / f"{x}.json").exists(), SEEN[-1]), (False, (x, False)))
check("回收區看得到", [(r["title"], r["left"]) for r in t.in_trash()], [("有附件", 30)])
check("agy 的資料先留著，復原後才能接著聊", (A / "conversations" / f"{x}.db").exists())
check("回收區的不算殘留", x in [i for i, _ in t._orphans()], False)
check("復原", (t.restore([x]), (D / "history" / f"{x}.json").exists(), (U / "a.pdf").read_bytes(), t.in_trash()), (1, True, b"1", []))
check("特地復原的不再建議", x in t.marks()["keep"])
check("復原後專案副本也回來", SEEN[-1], (x, True))

# 到期才刪
t.move([x, y])
meta = D / "trash" / x / "meta.json"
meta.write_text(json.dumps({**json.loads(meta.read_text(encoding="utf-8")), "t": NOW - 31 * DAY}), encoding="utf-8")
t.weekly(False)
check("到期的刪掉，沒到期的留著", [r["id"] for r in t.in_trash()], [y])
check("用 agy 官方指令刪，而且只刪那一段", CALLS, [["agy", "conversations", "clean", "--yes", x]])
check("暫存資料夾一起刪", ((A / "brain" / x).exists(), (A / "brain" / y).exists()), (False, True))
big = D / "trash" / y / "files" / "大.bin"
big.parent.mkdir(exist_ok=True)
big.write_bytes(b"0" * 5000)
check("看得到佔多少", t.in_trash()[0]["size"] > 5000)
with open(big, "rb"):                                 # 檔案正被占用（只有 Windows 會擋）
    n = t.purge(ids=[y])
    check("刪不乾淨的留在清單裡，不會變成看不到的殘留", (n, [r["id"] for r in t.in_trash()]), (0, [y]) if sys.platform == "win32" else (1, []))
check("指定的可以馬上永久刪除", (t.purge(ids=[y]), t.in_trash()), (1, []))

# 殘留
def orphan(n, days, ours=True):
    i = uid(1000 + n)
    p = A / "conversations" / f"{i}.db"
    p.write_bytes(b"x" * 2048)
    os.utime(p, (NOW - days * DAY,) * 2)
    if ours:
        OURS.add(i)
    return i
o1, o2, o3 = orphan(1, 9), orphan(2, 0.5), orphan(3, 99, ours=False)
for name, days in (("old.png", 40), ("new.png", 5), ("note.txt", 90)):
    (I / name).write_bytes(b"x" * 100); os.utime(I / name, (NOW - days * DAY,) * 2)
L = t.leftovers()
check("只算 Lumina 建立、放了幾天、對話不在的", (L["agy"]["count"], L["agy"]["size"], L["images"]["count"]), (1, 2048, 1))
CALLS.clear(); t.weekly(False)
check("沒打開自動清理就不清殘留", (CALLS, (I / "old.png").exists()), ([], True))
t.weekly(True)
db = lambda i: (A / "conversations" / f"{i}.db").exists()
check("清掉的是對的", (db(o1), db(o2), db(o3), (I / "old.png").exists(), (I / "new.png").exists(), (I / "note.txt").exists()), (False, True, True, False, True, True))
check("還在的對話，agy 資料都沒動", all(db(p.stem) for p in (D / "history").glob("*.json")))
orphan(4, 9); CALLS.clear(); t.weekly(True)
check("一週只清一次", CALLS, [])
check("壞掉的檔案不影響", ((D / "history" / "bad.json").write_text("{", encoding="utf-8"), bool(t.suggest(WS)))[1])

tidy.subprocess.run = real_run
tmp.cleanup()
print(f"{count} 項檢查，{len(fails)} 項失敗")
for x in fails:
    print("  ✗", x)
sys.exit(1 if fails else 0)

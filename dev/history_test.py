# -*- coding: utf-8 -*-
"""前文怎麼帶到新的對話：太長時要說少了什麼，不能默默砍掉。

    python -X utf8 dev/history_test.py
"""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402

fails, count = [], 0


def check(label, got, want=True):
    global count
    count += 1
    if got != want:
        fails.append(f"{label}：得到 {str(got)[:300]!r}，應該是 {want!r}")


line = "這是一行內容，湊到一定的長度。\n"
long = "## 第一節\n" + line * 1000 + "## 最後一節\n結論"           # 約 16,000 字，跟 2027-01-01 被砍掉的那則一樣長
u = lambda t: {"role": "user", "text": t}
a = lambda t: {"role": "assistant", "text": t}
h = server.history_block([u("問"), a(long)])
check("最近一則回答整篇帶過去", "## 最後一節\n結論" in h and "沒有附上" not in h)
h = server.history_block([u("一"), a(long), u("二"), a("短")])
check("更早的太長就切，寫明少了多少", ("沒有附上" in h, "不要自己補" in h, "最後一節" in h), (True, True, False))
cut = h.split("〔")[0].rstrip()
check("切在一行的結尾", cut.endswith("湊到一定的長度。"))
check("短的不動", server.clip_reply("短", 100), "短")
check("沒有換行也切得了", server.clip_reply("字" * 300, 100).startswith("字" * 100 + "\n\n〔"))
for f in fails:
    print("✗", f)
print(f"{count} 項檢查，{len(fails)} 項失敗")
sys.exit(bool(fails))

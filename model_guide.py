"""模型選擇說明：每個模型適合做什麼、花多少額度。給派工的 AI 助手（lumina_models）和 agents/ 的文件用，只寫在這一份。

照「系列」寫，不寫死完整 ID：Google 會換版本、下架模型，清單以 agy 當下回報的為準。
費用：Google API 每百萬 tokens 的輸入／輸出美元（2026-12-31 查）。Antigravity 沒有公布各模型怎麼扣額度，只說照 token 成本算，這裡拿 API 價格當比例參考。
依據：Google 的模型頁、2026-12-31 同題比較（paper/筆記/11）。改這裡之前先看新的證據，不要憑印象。
"""
import re

# (系列, 比對 ID, 適合, 不適合或要注意, 相對花費)
FAMILIES = [
    ("Carbon", r"carbon", "發想和找別人沒想到的角度、架構討論、最難的推理與審查、要它反駁你", "最慢、最貴。先把範圍縮小再問，不要拿來整理或抽資料", "約 2.7 倍"),
    ("Neon", r"neon", "預設選擇：審稿、找錯、長文件與影片的判斷、大部分寫程式", "只是抽資料或逐段記錄時用不到這麼好的", "約 2 倍"),
    ("Hydrogen", r"hydrogen", "照規格寫程式、重複修改、跑測試、逐段整理、格式轉換", "要自己判斷方向的題目，先給清楚的規格", "1 倍"),
    ("Helium", r"helium", "最快：短任務、一次派很多件、抽資料、分類、初步篩選", "重要結論再用 Neon 或自己查證", "1 倍"),
    ("Orchestrator", r"orchestrator", "大型寫程式工作：強的模型規劃、快的模型動手", "短任務和討論不需要", "看規劃與執行各用多少"),
    ("Claude（Antigravity 附的）", r"^claude", "要和 Gemini 不同的第二意見", "獨立而且很少的額度，使用者同意才用；你自己就是 Claude 時沒有必要", "另一個額度池"),
    ("網頁版", r"^web:", "Antigravity 額度不夠、或想省給別的工作時：審稿、第二意見、改幾個文字檔", "不能執行指令、不能跑驗收、單檔 100 MB、附件最多 30 個，不能指定影片的畫質和每秒幾格。平常一次一件；使用者打開「多帳號同時進行」時可以一次派好幾件，先看 lumina_accounts。使用者指定、額度原則這樣說、或多帳號已經打開時才用", "用副帳的額度"),
    ("本地模型", r"^local:", "不能離開這台電腦的內容、簡單的抽取和分類", "能力差很多，不要拿來判斷；使用者指定才用", "不花額度"),
]
LEVELS = ("思考程度寫在 ID 最後：low 抽取、格式轉換；medium 一般工作；high 審查、除錯、困難推理；xhigh 只留給 high 做不好的。"
          "先調高程度，還不行再換更強的系列。")
PICK = ("1. 沒有特別理由就不要給 model，Lumina 會用預設的；範本已經寫好用哪一級，也不用再指定。\n"
        "2. 要指定時：\n"
        "   - 要點子、要別的角度、要被反駁 → Carbon，medium 就夠\n"
        "   - 要找錯、要判斷、寫程式但規格還不完整 → Neon，high\n"
        "   - 規格和驗收都寫好了、量大 → Hydrogen，medium\n"
        "   - 要快、要很多件、抽資料或分類 → Helium，low\n"
        "3. 使用者指定的優先，不要自己換掉。")


def family(mid):
    order = sorted(FAMILIES, key=lambda f: f[1] not in (r"^web:", r"^local:", r"orchestrator", r"^claude"))      # 「web:neon」是網頁版，不是 Neon
    return next((f[0] for f in order if re.search(f[1], mid)), "")


def text(ids):
    """現在有的模型 → 給助手看的說明。沒有的系列不列；不認得的新模型照樣列出 ID。"""
    if not ids:
        return ""
    by = {}
    for i in ids:
        by.setdefault(family(i), []).append(i)
    out = ["# 怎麼選", PICK, LEVELS, "", "# 現在可以用的"]
    for name, _, good, bad, cost in FAMILIES:
        if by.get(name):
            out.append(f"## {name}（花費：{cost}）\n適合：{good}\n注意：{bad}\nID：{'、'.join(by[name])}")
    if by.get(""):
        out.append("## 其他（還沒有說明）\nID：" + "、".join(by[""]))
    return "\n".join(out)

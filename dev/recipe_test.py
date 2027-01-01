# -*- coding: utf-8 -*-
"""範本的測試（不連網、不啟動 agy、不碰使用者的資料），發布前必跑。工作與派工見 job_test.py。

    python -X utf8 dev/recipe_test.py
"""
import json
import re
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import recipes                       # noqa: E402
import claude_bridge_mcp as bridge   # noqa: E402
bridge.API = "http://127.0.0.1:1"            # 測試不能連到正在用的 Lumina

fails, count = [], 0


def check(label, got, want=True):
    global count
    count += 1
    if got != want:
        fails.append(f"{label}：得到 {got!r}，應該是 {want!r}")


def error(fn, *a, **k):
    try:
        fn(*a, **k)
    except recipes.RecipeError as e:
        return str(e)
    return ""


HEAD = "---\n說明: 測試\n變數.題目: 要問什麼\n預設.範圍: 全部\n---\n"
tmp = tempfile.TemporaryDirectory(prefix="lumina_recipe_")
T = Path(tmp.name)
recipes.SHARED, recipes.PROJECTS = T / "shared", T / "projects"
P1, P2 = "aaa111", "bbb222"

# ---- 內建範本都要能用 ----
for r in recipes.listing():
    check(f"內建範本 {r['name']} 沒有錯", r["error"], None)
    check(f"內建範本 {r['name']} 有說明", bool(r["desc"]))
import release                       # noqa: E402
for f in (ROOT / "templates" / "recipes").glob("*.md"):
    check(f"release.py 有打包 {f.name}", f"templates/recipes/{f.name}" in release.PROGRAM_FILES)

# ---- 格式錯誤要講清楚 ----
for label, text, part in (
        ("沒有開頭欄位", "你好", "---"), ("不認得的欄位", "---\n模組: 快速\n---\nx", "不認得的欄位"),
        ("模型寫錯", "---\n模型: gemini-9\n---\nx", "只能是"), ("沒宣告的變數", "---\n說明: a\n---\n{{題木}}", "題木"),
        ("宣告沒用到", "---\n變數.a: x\n---\nx", "沒用到"), ("宣告兩次", "---\n變數.a: x\n預設.a: x\n---\n{{a}}", "兩次"),
        ("沒內容", "---\n說明: a\n---\n", "沒有內容"), ("欄位沒有冒號", "---\n說明\n---\nx", "看不懂")):
    check(f"格式：{label}", part in error(recipes.save, "x", text))
for bad in ("", "../x", "a/b", "a\\b", "a:b", ".x", "x.", "很" * 41):
    check(f"名稱不能是 {bad!r}", bool(error(recipes.save, bad, HEAD + "{{題目}}{{範圍}}")))
check("錯的範本不會存下來", recipes.SHARED.exists() and any(recipes.SHARED.iterdir()), False)

# ---- 代入 ----
recipes.save("問答", HEAD + "問：{{題目}}（{{ 範圍 }}）")
check("代入與預設值", recipes.render("問答", {"題目": "甲"})["text"], "問：甲（全部）")
check("值裡的 {{ }} 不再展開", recipes.render("問答", {"題目": "{{範圍}}"})["text"], "問：{{範圍}}（全部）")
check("清單會換行接起來", recipes.render("問答", {"題目": ["甲", "乙"]})["text"], "問：甲\n乙（全部）")
check("額外要求接在後面", recipes.render("問答", {"題目": "甲"}, "再短一點")["text"].endswith("再短一點"))
check("缺必填", "還缺：題目" in error(recipes.render, "問答", {}))
check("變數打錯字", "沒有這些變數：題木" in error(recipes.render, "問答", {"題木": "甲", "題目": "x"}))
check("找不到範本會列出現有的", "問答" in error(recipes.render, "沒有這個"))

# ---- 優先順序與專案 ----
recipes.save("審稿", HEAD + "我的{{題目}}{{範圍}}")
check("共用的蓋過內建的", next(r for r in recipes.listing() if r["name"] == "審稿")["source"], "共用")
recipes.delete("審稿")
check("刪掉後回到內建的", next(r for r in recipes.listing() if r["name"] == "審稿")["source"], "內建")
check("內建的不能刪", bool(error(recipes.delete, "審稿")))
recipes.save("專用", HEAD + "{{題目}}{{範圍}}", P1)
check("沒指定專案也找得到", recipes.render("專用", {"題目": "x"})["project"], P1)
check("別的專案的看不到", bool(error(recipes.render, "專用", {"題目": "x"}, "", P2)))
recipes.save("專用", HEAD + "{{題目}}{{範圍}}", P2)
check("兩個專案同名要求指定", "請指定專案" in error(recipes.render, "專用", {"題目": "x"}))
recipes.delete("專用", P2)
(recipes.SHARED / "壞的.md").write_text("---\n亂寫\n---\nx", encoding="utf-8")
check("壞掉的範本列出原因", bool(next(r for r in recipes.listing() if r["name"] == "壞的")["error"]))
check("壞掉的範本不能用", "還不能用" in error(recipes.render, "壞的"))



# ---- 同樣的要求寫到第三次才提議，而且只提議一次 ----
recipes.ASKS = T / "asks.json"
LONG = "請把這份會議記錄整理成三個部分：決議事項、待辦事項、還沒談定的問題。每一項都要寫負責人和日期。沒有寫到負責人的請標出來。最後用一句話總結這次會議。{}"
check("第一次不提議", recipes.note_ask(LONG.format("九月的會議"), "c1"), 0)
check("同一段對話重複不算", recipes.note_ask(LONG.format("九月的會議"), "c1"), 0)
check("第二次不提議", recipes.note_ask(LONG.format("十月的會議"), "c2"), 0)
check("第三次提議", recipes.note_ask(LONG.format("十一月的會議"), "c3"), 3)
check("第四次不再煩", recipes.note_ask(LONG.format("十二月的會議"), "c4"), 0)
check("短句不算", [recipes.note_ask("繼續，謝謝", f"s{i}") for i in range(4)], [0] * 4)
check("不同的要求不混在一起", recipes.note_ask("幫我寫一支程式，讀取資料夾裡所有的圖片並縮小到一半。完成後把原本的檔案備份到另外一個資料夾。過程要顯示目前進度和剩下的張數。", "c9"), 0)
body = recipes.listing()[-1]["text"].split("---", 2)[2]
check("已經有範本的不提議", [recipes.note_ask(body, f"r{i}") for i in range(4)], [0] * 4)
recipes.ASKS = T / "asks2.json"
check("第一次使用時會看過去的對話", recipes.note_ask(LONG.format("現在"), "n1", lambda: [("a", LONG.format("一")), ("b", LONG.format("二"))]), 3)

# ---- 橋接程式的說明 ----
bridge.CLIENT["name"] = "claude-ai"
check("桌面版維持短等待", bridge.waits()[0], 50)
bridge.CLIENT["name"] = "claude-code"
check("Claude Code 用長等待", bridge.waits()[0], 600)
bridge.CLIENT["name"] = "codex-mcp-client"
check("Codex 的工具逾時預設 60 秒，不能等超過", bridge.waits(), (50, 50))
bridge.os.environ["LUMINA_WAIT"] = "600"
check("設定檔寫明能等多久就照它", bridge.waits(), (600, 600))
del bridge.os.environ["LUMINA_WAIT"]
bridge.CLIENT["name"] = "some-agent"
check("不認得的助手：照最短的，名稱照它自己說的", (bridge.waits(), bridge.caller()), ((50, 50), "some-agent"))
bridge.CLIENT["name"] = "claude-code"
real_get, bridge.get = bridge.get, lambda *a, **k: {"sandbox": True}
check("有沙盒：回答授權不用另外攔", any(t["annotations"]["destructiveHint"] for t in bridge.tools()), False)
bridge.get = lambda *a, **k: 1 / 0
notes = {t["name"]: t.pop("annotations") for t in bridge.tools()}
bridge.get = real_get
check("只有讀資料的工具標成唯讀", {k for k, v in notes.items() if v["readOnlyHint"]},
      {"lumina_result", "lumina_accounts", "lumina_projects", "lumina_conversations", "lumina_read", "lumina_models"})
check("沒有沙盒或問不到：回答授權標成有風險", [k for k, v in notes.items() if v["destructiveHint"]], ["lumina_approve"])
check("連線說明前 512 字講完重點", all(x in bridge.INSTRUCTIONS[:512] for x in ("lumina_ask", "lumina_result", "先問使用者", "不要重送")))
import model_guide                       # noqa: E402
fam = model_guide.family
check("模型分對系列", [fam(x) for x in ("gemini-4-carbon-high", "gemini-pro-orchestrator", "gemini-pro-orchestrator-neon", "web:neon-high", "local:qwen3:8b",
                                      "claude-opus-5-5-low", "gemini-helium-low", "gemini-9-xenon")],
      ["Carbon", "Orchestrator", "Orchestrator", "網頁版", "本地模型", "Claude（Antigravity 附的）", "Helium", ""])
g = model_guide.text(["gemini-4-neon-high", "gemini-9-xenon"])
check("只列現在有的，不認得的也列出來", ("## Neon" in g, "## Carbon" in g, "gemini-9-xenon" in g), (True, False, True))
docs = {n: (ROOT / "agents" / f"{n}.md").read_text(encoding="utf-8") for n in ("general", "claude", "codex")}
check("文件裡選模型的說法和程式同一份", model_guide.PICK in docs["general"])
check("文件提到的工具都真的有", {w for d in docs.values() for w in re.findall(r"lumina_[a-z_]+", d)} - set(bridge.CALLS), set())
check("文件有進發布清單", [n for n in docs if f"agents/{n}.md" not in (ROOT / "release.py").read_text(encoding="utf-8")], [])
desc = json.dumps([{k: v for k, v in t.items() if k != "annotations"} for t in bridge.tools()], ensure_ascii=False)
check("工具說明有列出範本", "問答（題目*、範圍）" in desc)
check("壞掉的範本不列進說明", "壞的" in desc, False)
check("每個工具都有對應的程式", {t["name"] for t in bridge.tools()}, set(bridge.CALLS))
check("工具說明不超過 5,400 字（範本清單另計）", len(desc) - sum(len(recipes.usage(r)) for r in recipes.everywhere()) < 5400)

tmp.cleanup()
print(f"{count} 項檢查，{len(fails)} 項失敗")
for x in fails:
    print("  ✗", x)
sys.exit(1 if fails else 0)

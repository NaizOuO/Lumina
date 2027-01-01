---
name: lumina
description: 把工作交給使用者電腦上的 Lumina（Gemini，用 Antigravity 額度）。長影片、錄音、大 PDF、很多檔案、審稿、第二意見、發想、有驗收方式的程式實作時使用；使用者說「交給 Lumina」「叫 carbon」「讓 Gemini 看」或提到以前在 Lumina 討論過的事時也使用。
---

# Claude 怎麼用 Lumina

共通的規則在 Lumina 資料夾的 `agents/general.md`（什麼時候派、狀態怎麼處理、怎麼寫交辦、怎麼選模型），完整路徑寫在 lumina 工具伺服器的說明裡。第一次用先讀那份。這裡只寫 Claude 不一樣的地方。

## Claude Code

- **等結果**：`lumina_result` 一次最多等 10 分鐘。超過 2 分鐘會自動移到背景，完成時會通知你，不用反覆查。等的時候先做別的事。
- **派多件**：互不相關的，在同一則訊息裡一次派出去。最多同時跑 4 件，其餘自動排隊。
- **讀全文**：全文是本機檔案。先看摘要和標題行號，用 Read 的 `offset`、`limit` 讀需要的那幾段，不要整份讀進來。
- **和子代理的分別**：要讀影片、聲音、大量文件，或要不同模型的看法，用 Lumina。要用到你這段對話的內容、或要改這個專案裡彼此相關的檔案，自己做。
- **第二意見**：不要再選 Lumina 裡的 Claude 模型，那和你是同一家。要不同的看法就用 Gemini。
- **查證**：它附的行號、網址、數字，要寫進結論的先自己打開看過。它會把嚴重程度說得太重，也會把推論寫成事實。

## Claude 桌面版的一般對話

- `lumina_result` 一次等約 50 秒，沒好就再呼叫。
- 讀不到本機檔案時用 `detail=full`。

## 授權

多數時候不會問。要離開沙盒時由你決定，標準在 `general.md` 的「授權」。

使用者嫌 `lumina_approve` 一直跳確認，可以自己把它加進允許清單。電腦沒有沙盒的不要加，那時候每次都要使用者看過。

## 安裝（使用者做一次）

Claude Code，在終端機執行（路徑換成自己的）：

```powershell
claude mcp add lumina --scope user --env PYTHONUTF8=1 -- "C:\路徑\python.exe" "C:\路徑\Lumina\tools\claude_bridge_mcp.py"
```

桌面版寫在 `claude_desktop_config.json` 的 `mcpServers`，再重開：

```json
"lumina": {
  "command": "C:\\路徑\\python.exe",
  "args": ["C:\\路徑\\Lumina\\tools\\claude_bridge_mcp.py"],
  "env": {"PYTHONUTF8": "1"}
}
```

設定檔位置：Microsoft Store 版在 `%LOCALAPPDATA%\Claude-Data\claude_<一串字>\`，一般安裝版在 `%APPDATA%\Claude\`。

想讓 Claude 自己知道什麼時候用，把這個檔案存成 `~/.claude/skills/lumina/SKILL.md`。不要整份貼進 `CLAUDE.md`：那裡的內容每次對話都會載入。

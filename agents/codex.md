---
name: lumina
description: 把工作交給使用者電腦上的 Lumina（Gemini，用 Antigravity 額度）。長影片、錄音、大 PDF、很多檔案、審稿、第二意見、發想、有驗收方式的程式實作時使用；使用者說「交給 Lumina」「叫 carbon」「讓 Gemini 看」或提到以前在 Lumina 討論過的事時也使用。不用於小修改和你已經讀過的檔案。
---

# Codex／GPT 怎麼用 Lumina

共通的規則在 Lumina 資料夾的 `agents/general.md`（什麼時候派、狀態怎麼處理、怎麼寫交辦、怎麼選模型），完整路徑寫在 lumina 工具伺服器的說明裡。第一次用先讀那份。這裡只寫 Codex 不一樣的地方。

## 每次照這個順序

1. 判斷要不要派。小修改、已經讀過的檔案：自己做。
2. `lumina_ask`，記下 `job_id`。
3. 做不相關的事，或直接 `lumina_result`。
4. 回「還沒好」：用**同一個** `job_id` 再呼叫。工具逾時也一樣，工作還在 Lumina 那邊繼續跑，不要重派。
5. 完成：查證關鍵的行號和數字，再繼續你的工作。

停下來問使用者的情況只有三種：等待授權、你不確定答案的「需要回答」、不確定有沒有送出。

## 和 Claude 不同的地方

- **等待時間**：Codex 的工具逾時預設 60 秒，所以沒有另外設定時，`lumina_result` 一次最多等 50 秒。照下面的安裝設定，可以一次等 10 分鐘。
- **沒有完成通知**：Codex 的文件沒有提到工具會移到背景。要同時做幾件，就先連續 `lumina_ask`，最後再一件一件拿結果。
- **授權**：全自動模式也一樣，`lumina_approve` 要使用者親自同意。下面的設定會讓 Codex 每次都先問。
- **讀全文**：全文存在 Lumina 的資料夾，通常在你的工作區外面。讀不到就用 `detail=full`，不要為了讀它去放寬沙盒。
- **沙盒管不到 Lumina**：它在自己的程序裡工作，權限由 Lumina 管。你在唯讀模式時，不要用 `work_dir` 派它改檔，等於繞過使用者的設定。
- **同一個資料夾**：派它改某個資料夾時，你先不要改同一個資料夾，等結果回來再動。

## 安裝（使用者做一次）

加進 `~/.codex/config.toml`（路徑換成自己的）。Codex CLI、IDE 外掛和 ChatGPT 桌面版共用這一份；ChatGPT 網頁版接不到本機工具。

```toml
[mcp_servers.lumina]
command = 'C:\路徑\python.exe'
args = ['C:\路徑\Lumina\tools\claude_bridge_mcp.py']
tool_timeout_sec = 660

[mcp_servers.lumina.env]
PYTHONUTF8 = "1"
LUMINA_WAIT = "600"

[mcp_servers.lumina.tools.lumina_approve]
approval_mode = "prompt"
```

`LUMINA_WAIT` 要比 `tool_timeout_sec` 小。設好重開後，`lumina_result` 說明裡的等待上限會跟著變成 600 秒。

想讓 Codex 自己知道什麼時候用，把這個檔案存成 `~/.agents/skills/lumina/SKILL.md`，之後也可以用 `$lumina` 直接叫它。不用寫進 `AGENTS.md`。

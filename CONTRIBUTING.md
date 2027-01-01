# 參與開發 / Contributing

Issues and pull requests in Chinese, English or Japanese are welcome.

## 回報問題

先看 [README 的「打不開時」](README.md#打不開時)。開 Issue 時照範本填，附上 `data\server.log` 最後幾行，貼之前拿掉個人資料。安全問題看 [SECURITY.md](SECURITY.md)。

## 改程式

需要 Windows、Python 3.10 以上；跑翻譯和擴充功能的測試要有 Node.js。

```powershell
git clone https://github.com/NaizOuO/Lumina
cd Lumina
python server.py
```

- 執行時只用 Python 標準函式庫。要加套件請先開 Issue 討論。
- 改功能前先開 Issue，說清楚誰會遇到、現在怎麼不方便。
- 介面文字寫繁體中文，同時在 `static/i18n.js` 補英文和日文。文字只寫使用者要做決定或動作的事。
- 不接受：把訂閱的登入憑證拿給別的程式用、預設打開多帳號、繞過驗證碼或 Google 的同意畫面。

## 測試

不連網、不花額度，也不會動到你的資料：

```powershell
Get-ChildItem dev\*_test.py | ForEach-Object { python -X utf8 $_.FullName }
```

送 PR 後 GitHub 會在 Windows 上再跑一次。

## 檔案

| 檔案 | 做什麼 |
|---|---|
| `server.py` | 本機伺服器、對話流程、授權 |
| `static/index.html` | 整個介面 |
| `jobs.py`、`tools/claude_bridge_mcp.py` | 其他 AI 助手派來的工作 |
| `webgem.py`、`tools/web_backend.py`、`web_ext/` | Gemini 網頁版 |
| `tools/local_backend.py` | 本地模型 |
| `sandbox.py`、`command_guard.py` | 沙盒和指令檢查 |
| `quota.py`、`assistants.py` | 額度、助手的通行碼 |
| `updater.py`、`release.py` | 更新、發布 |

新增的程式檔要加進 `release.py` 的 `PROGRAM_FILES`，不然使用者更新後會缺檔案。

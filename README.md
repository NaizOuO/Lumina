# Lumina

在自己的電腦上用 Gemini 的網頁介面。把你在 Gemini 那邊的額度集中在一個地方用：聊天、讀 PDF 和影片、整理專案資料、寫程式，也能讓 Claude、Codex 把工作交給它。

[English](#english) · [日本語](#日本語)

## 需要什麼

- Windows 10 或 11（64 位元）
- 下面至少一個來源，第一次打開時會帶你設定：

| 來源 | 能做什麼 | 需要 |
|---|---|---|
| **Antigravity**（建議） | 讀寫檔案、執行程式、看影片、聽錄音、生圖 | Google 帳號 |
| **Gemini 網頁版** | 聊天、讀檔、改文字檔。不能執行程式，單檔最多 100 MB | Google 帳號、Chrome |
| **本地模型** | 聊天和簡單的工作，不用網路 | [Ollama](https://ollama.com) 或 [LM Studio](https://lmstudio.ai) |

不用先裝 Python。電腦上沒有的話，Lumina 會問你要不要下載一份，只放在它自己的資料夾。

## 安裝

**方法一：下載壓縮檔**

1. 到 [Releases](https://github.com/NaizOuO/Lumina/releases/latest) 下載 `Lumina-v….zip`。
2. 在檔案上按右鍵 →「內容」，勾選最下面的「解除封鎖」，按確定。沒看到這個選項就跳過。
3. 解壓縮到你要放的地方，例如 `文件\Lumina`。不要放在 `Program Files`，那裡不能寫入。
4. 雙擊 `Lumina.cmd`。

**方法二：一行指令**

打開 PowerShell，貼上：

```powershell
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/NaizOuO/Lumina/main/install.ps1 | iex"
```

會下載最新版，核對檢查碼，裝到 `%LOCALAPPDATA%\Programs\Lumina`，然後打開。兩種方法都不需要系統管理員權限。

**跳出「Windows 已保護您的電腦」**：Lumina 是個人做的，沒有購買數位簽章，所以 Windows 不認得。程式碼都在這個網頁上可以看。確定要用的話，按「其他資訊」→「仍要執行」。

## 第一次打開

瀏覽器會打開 http://127.0.0.1:8765 ，這個網址只有你自己的電腦連得到。照畫面選一個來源就能開始：

- **Antigravity**：按「安裝」會跑 Google 官方的安裝指令，裝完在瀏覽器登入 Google。
- **Gemini 網頁版**：照畫面在 Chrome 加入 Lumina 的擴充功能，再登入帳號。**Google 的條款不允許用程式操作網頁版，不要用重要的帳號。**
- **本地模型**：先打開 Ollama 或 LM Studio，再到設定填模型名稱。

之後從桌面或開始功能表的捷徑打開。要關掉：設定 → 關於 →「關閉 Lumina」。只關網頁的話，它還會在背景執行。

## 更新

有新版時左上角的版本號會變成橘色，按下去就會更新並重新打開。你的對話、專案、設定不會被動到；更新失敗會自動換回舊版。

## 解除安裝

Windows 設定 → 應用程式 → 已安裝的應用程式 → Lumina →「解除安裝」。沒有列在那裡的話，雙擊 Lumina 資料夾裡的 `Uninstall.cmd`。

預設會留下你的對話、專案、輸出檔案和設定；要一起刪就勾選，會移到資源回收筒。

這些是分開裝的，要自己移除：

- **Antigravity CLI**：程式在 `%LOCALAPPDATA%\agy`，它自己的對話紀錄在 `%USERPROFILE%\.gemini`。其他程式也在用的話不要刪。
- **Chrome 擴充功能**：到 `chrome://extensions` 移除「Lumina」。
- **Claude、Codex 的設定**：拿掉裡面的 `lumina`。

## 主要功能

- **專案**：放進多份 PDF，提問時會自己挑檔案讀並註明頁碼。對話的重點會整理成專案記憶，新對話也記得。
- **Code**：選一個資料夾讓它寫程式。指令在沙盒裡執行，要離開沙盒才問你；每一輪都能復原。
- **輸出檔案**：說「輸出成 PDF」或「存成 md」，檔案在右上角的「輸出」。
- **範本**：常用的交辦存起來，下次填空就好。
- **引文核對**：回答附了原話和頁碼時，程式會和原檔比對，對不上的會標出來。
- **額度**：右上角是已用的比例和恢復時間，主帳、副帳一起看。快用完時會提醒，可以改用另一個帳號。
- **語言**：設定 → 一般，有中文、English、日本語。

## 副帳和多帳號（選用，預設關閉）

設定 → 帳號與模型，打開「使用 Gemini 網頁版的額度」後，按左下角的帳號 →「新增副帳」。主帳加副帳最多 10 個，平常一次用一個，用完由你決定換哪一個。

Gemini 網頁的顯示語言請用中文或英文。日文有支援，但還沒有用真的日文帳號試過；其他語言認不出按鈕和用量。

### Lumina 的 Chrome 視窗

用副帳時，工作列會多一個縮小的 Chrome 視窗，Lumina 在裡面操作 Gemini 網頁。它和你平常用的 Chrome 分開。

| 你想做的 | 怎麼做 |
|---|---|
| 看它做到哪裡 | 直接點開來看，看完縮小就好。Lumina 會繼續用同一個視窗 |
| 自己也想問 Gemini | 在你平常的 Chrome 問。在這個視窗打字的話，Lumina 會把它留給你，自己另開一個 |
| 關掉 | 沒有工作時可以關，下次要用會自己打開。工作到一半關掉，那一則會中斷 |
| Google 要求同意 | 第一次傳圖片、第一次傳影片各會問一次。視窗會自己跳出來，按「同意」後回 Lumina 按「↻ 重新回答」 |
| 出現好幾個 | 多的放著不用，會自己關掉：縮小的約 5 分鐘，開著的約 30 分鐘。對話不會被刪 |

### 多帳號同時進行

「多帳號同時進行」會讓每個副帳同時工作。**Google 不允許用多個帳號繞過額度限制，有人整個帳號因此被停用，主帳也可能受影響。** 要不要開由你決定。

「額度不夠時」可以用自己的話寫怎麼分配，例如「主帳每週快用完時，審稿改用副帳，不用問我」。接上的 AI 助手會照著判斷，沒寫到的才問你。

## 讓 Claude、Codex 使用 Lumina

設定 → AI 助手，選你用的助手，把產生的內容貼過去。每個助手可以分開設成不能改檔，也可以單獨移除。

給助手看的說明：[Claude](agents/claude.md)、[Codex](agents/codex.md)、[其他](agents/general.md)。

## 檔案放在哪裡

全部在 Lumina 自己的資料夾：

| 資料夾 | 內容 |
|---|---|
| `data` | 對話、專案、附件、紀錄檔 |
| `output` | AI 產生的檔案 |
| `setting` | 設定、背景圖片、自己的範本 |
| `components`、`runtime` | 同意後才下載的元件和 Python |

換電腦：把整個資料夾複製過去就好；或在 設定 → 資料 建立備份，到新電腦匯入。

你的訊息和附件會送到你選的來源（Google，或本機的模型）。Lumina 沒有自己的伺服器，只會連到 GitHub 檢查更新，可以在設定關掉。

## 打不開時

| 情況 | 怎麼做 |
|---|---|
| 雙擊後沒有反應 | 等 20 秒，再用瀏覽器打開 http://127.0.0.1:8765 |
| 跳出「Lumina 沒有成功啟動」 | 視窗裡有原因，完整紀錄在 `data\server.log` |
| 被「智慧型應用程式控制」擋下 | 照安裝的第 2 步解除封鎖，重新解壓縮；或改用方法二 |
| 還沒登入、取不到模型 | 按左下角的帳號登入 |
| 搬過資料夾，捷徑失效 | 雙擊 `Lumina.cmd`，到 設定 → 關於 重新建立捷徑 |

還是不行就到 [Issues](https://github.com/NaizOuO/Lumina/issues) 回報，附上 `data\server.log` 最後幾行。貼之前先看過，把個人資料拿掉。

## 開發

看 [CONTRIBUTING.md](CONTRIBUTING.md)。更新紀錄在 [CHANGELOG.md](CHANGELOG.md)，安全問題看 [SECURITY.md](SECURITY.md)，用到的第三方元件看 [THIRD_PARTY.md](THIRD_PARTY.md)。

## 授權

[MIT](LICENSE)。Lumina 是個人做的，和 Google、Anthropic、OpenAI 沒有關係。

---

## English

Lumina is a local web interface for Gemini on Windows 10/11. It uses the quota you already have in Antigravity, Gemini web, or a local model.

**Install:** download the zip from [Releases](https://github.com/NaizOuO/Lumina/releases/latest), right-click it → Properties → **Unblock**, extract it, and double-click `Lumina.cmd`. Or run this in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/NaizOuO/Lumina/main/install.ps1 | iex"
```

Python is not required; Lumina offers to download its own copy. The app is not code-signed, so Windows may show a SmartScreen warning. On first start, choose a source and sign in. Automating Gemini web is against Google's terms, so don't use an important account for it.

**Update:** click the orange version number. **Uninstall:** Windows Settings → Apps → Lumina, or run `Uninstall.cmd`. Your chats and files are kept unless you tick the box. **Language:** Settings → General. For Gemini web, set the Gemini site itself to English or Chinese; Japanese is supported but untested, and other languages are not recognized.

**The extra Chrome window:** Lumina works in its own minimized Chrome window. You can open it to watch and minimize it again; just don't type in it or close it while a job is running. When Google asks for your consent, it comes to the front: click "Agree", then "↻ Regenerate" in Lumina.

## 日本語

Lumina は Windows 10/11 で動く、Gemini 用のローカル Web 画面です。Antigravity、Gemini ウェブ版、ローカルモデルの使用枠をそのまま使います。

**インストール：** [Releases](https://github.com/NaizOuO/Lumina/releases/latest) から zip をダウンロードし、右クリック →「プロパティ」→「許可する」にチェックを入れてから展開し、`Lumina.cmd` をダブルクリックします。上の PowerShell コマンドでもインストールできます。

Python は不要です（必要なら Lumina が専用のものをダウンロードします）。コード署名がないため、SmartScreen の警告が出ることがあります。初回起動時に使うものを選んでログインします。Gemini ウェブ版の自動操作は Google の規約で禁止されているため、重要なアカウントは使わないでください。

**更新：** オレンジ色のバージョン番号をクリック。**アンインストール：** Windows の「設定」→「アプリ」→ Lumina、または `Uninstall.cmd`。会話とファイルは、チェックを入れない限り残ります。

**追加の Chrome ウィンドウ：** Lumina は専用の最小化された Chrome ウィンドウで作業します。開いて様子を見て、また最小化しても問題ありません。作業中は、そこに入力したり閉じたりしないでください。Google が同意を求めると前面に出るので、「同意」を押してから Lumina で「↻ 再回答」を押します。

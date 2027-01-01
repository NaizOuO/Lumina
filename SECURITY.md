# 安全性 / Security

## 回報問題

發現安全漏洞時，請**不要**開公開的 Issue。到 [Security → Report a vulnerability](https://github.com/NaizOuO/Lumina/security/advisories/new) 私下回報，寫清楚版本、怎麼重現、會造成什麼影響。

Please report vulnerabilities privately through the link above, not in a public issue.

只有最新版會修安全問題。

## Lumina 怎麼保護你的電腦

- **只有本機連得到**：伺服器只聽 `127.0.0.1`，會檢查 `Host` 和 `Origin`，別的網站不能偷偷送指令。
- **指令在沙盒裡跑**：用 Antigravity 時，模型的指令只碰得到這次的工作資料夾，不能連網。第一次用時會真的測一次，確定擋得住才算數。要離開沙盒會先問你，除非你開了自動模式。
- **救不回來的刪除一律擋掉**，自動模式也一樣。
- **登入**：Antigravity 用官方指令登入，Lumina 不讀也不存密碼和憑證。網頁版的登入在 `data/web/chrome` 這個 Chrome 設定檔裡，不要把 `data` 資料夾給別人。

## 已知的限制

- **本地模型沒有沙盒**。一般情況每道指令都會問你；開了自動模式就會直接執行，只擋明顯危險的。
- **驗收指令在沙盒外執行**，會跑到模型寫的程式。
- 同一台電腦、同一個 Windows 帳號下的其他程式，可以連到 Lumina 的網址，也讀得到它的檔案。
- 黑名單不可能完整。不要用自動模式處理來路不明的檔案。
- 程式沒有數位簽章。請只從 [Releases](https://github.com/NaizOuO/Lumina/releases) 下載。

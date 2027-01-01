# 解除安裝 Lumina：刪掉程式、下載的元件、捷徑和 Windows 的登記。對話、專案、輸出檔案和設定預設留著。
# 這個檔案要存成 UTF-8（含 BOM）。-Quiet 給測試用：不問；-All 連個人資料一起移到資源回收筒。
param([switch]$Quiet, [switch]$All)
$ErrorActionPreference = 'Stop'
# 從 PowerShell 7 裡打開時，會帶著 7 的模組路徑，這裡（Windows 內建的 5.1）會載入錯的模組
if ($PSVersionTable.PSEdition -ne 'Core') { $env:PSModulePath = [Environment]::GetEnvironmentVariable('PSModulePath', 'Machine') }
$Root = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot)).TrimEnd('\')
# 直接看 Windows 的顯示語言：主控台是 UTF-8 時，Get-UICulture 會變成英文
$Lang = "$(@((Get-ItemProperty 'HKCU:\Control Panel\Desktop' -ErrorAction SilentlyContinue).PreferredUILanguages)[0])".Split('-')[0]
if (-not $Lang) { $Lang = (Get-UICulture).TwoLetterISOLanguageName }
$Key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Lumina'
function Say($zh, $en, $ja) { if ($Lang -eq 'zh') { $zh } elseif ($Lang -eq 'ja') { $ja } else { $en } }
Add-Type -AssemblyName System.Windows.Forms, System.Drawing, Microsoft.VisualBasic
[System.Windows.Forms.Application]::EnableVisualStyles()
function Show-Message($text, $icon = 'Information') {
  if ($Quiet) { Write-Output $text } else { [void][System.Windows.Forms.MessageBox]::Show($text, 'Lumina', 'OK', $icon) }
}

$manifest = Join-Path $Root 'manifest.json'
if (@('manifest.json', 'server.py', 'version.py') | Where-Object { -not (Test-Path -LiteralPath (Join-Path $Root $_)) }) {
  Show-Message (Say "這裡不像 Lumina 的資料夾，沒有刪除任何東西。`n$Root" "This does not look like the Lumina folder. Nothing was removed.`n$Root" "Lumina のフォルダーではないようです。何も削除していません。`n$Root") 'Warning'
  exit 1
}
if (Test-Path -LiteralPath (Join-Path $Root '.git')) {
  Show-Message (Say '這是開發用的資料夾（有 .git），不會自動刪除。' 'This is a development folder (it has .git), so it will not be removed automatically.' '開発用フォルダー（.git あり）のため、自動では削除しません。') 'Warning'
  exit 1
}

if (-not $Quiet) {
  $f = New-Object System.Windows.Forms.Form -Property @{Text = (Say '解除安裝 Lumina' 'Uninstall Lumina' 'Lumina のアンインストール'); ClientSize = '470,190'; StartPosition = 'CenterScreen'; FormBorderStyle = 'FixedDialog'; MaximizeBox = $false; MinimizeBox = $false; TopMost = $true; Font = (New-Object System.Drawing.Font 'Microsoft JhengHei UI', 10) }
  $t = New-Object System.Windows.Forms.Label -Property @{Left = 18; Top = 16; Width = 434; Height = 62; Text = (Say "要從這台電腦移除 Lumina 嗎？`n$Root" "Remove Lumina from this PC?`n$Root" "この PC から Lumina を削除しますか？`n$Root") }
  $c = New-Object System.Windows.Forms.CheckBox -Property @{Left = 20; Top = 84; Width = 434; Height = 46; Text = (Say '對話、專案、輸出檔案和設定也一起刪（移到資源回收筒）' 'Also delete my chats, projects, output files and settings (moved to the Recycle Bin)' '会話、プロジェクト、出力ファイル、設定も削除する（ごみ箱へ移動）') }
  $ok = New-Object System.Windows.Forms.Button -Property @{Left = 258; Top = 144; Width = 94; Height = 30; Text = (Say '移除' 'Remove' '削除'); DialogResult = 'OK' }
  $no = New-Object System.Windows.Forms.Button -Property @{Left = 358; Top = 144; Width = 94; Height = 30; Text = (Say '取消' 'Cancel' 'キャンセル'); DialogResult = 'Cancel' }
  $f.Controls.AddRange(@($t, $c, $ok, $no)); $f.CancelButton = $no
  if ($f.ShowDialog() -ne 'OK') { exit 0 }
  $All = $c.Checked; $f.Dispose()
}

Set-Location ([IO.Path]::GetTempPath())
$left = @()

# 1. 關掉這個資料夾的 Lumina（別的程式不動）
$server = Join-Path $Root 'server.py'
Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf($server, [StringComparison]::OrdinalIgnoreCase) -ge 0 } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
# Lumina 專用的 Chrome（副帳登入在裡面）也關掉，不然登入資料被鎖住刪不掉。使用者平常用的 Chrome 不是這個設定檔，不會動到
$profile1 = Join-Path $Root 'data\web\chrome'
Get-CimInstance Win32_Process -Filter "Name='chrome.exe'" | Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf("--user-data-dir=$profile1", [StringComparison]::OrdinalIgnoreCase) -ge 0 } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Milliseconds 1500

# 2. 程式檔：照清單刪，不在清單上的（使用者自己放的）不動
$files = @((Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json).files.PSObject.Properties.Name) + 'web_ext/config.js', 'manifest.json'
foreach ($r in $files) {
  $x = [IO.Path]::GetFullPath((Join-Path $Root $r))
  if ($x.StartsWith($Root + '\', [StringComparison]::OrdinalIgnoreCase) -and (Test-Path -LiteralPath $x)) {
    try { Remove-Item -LiteralPath $x -Force } catch { $left += $x }
  }
}
# 下載或自動產生的：Lumina 的 Python、元件、更新暫存
foreach ($d in 'runtime', 'components', 'update', '__pycache__', 'tools\__pycache__') {
  $x = Join-Path $Root $d
  if (Test-Path -LiteralPath $x) { try { Remove-Item -LiteralPath $x -Recurse -Force } catch { $left += $x } }
}

# 3. 個人資料：有勾才刪，移到資源回收筒
$personal = 'data', 'output', 'setting'
if ($All) {
  foreach ($d in $personal) {
    $x = Join-Path $Root $d
    if (Test-Path -LiteralPath $x) { try { [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($x, 'OnlyErrorDialogs', 'SendToRecycleBin') } catch { $left += $x } }
  }
}
# 空的資料夾由裡到外收掉，有剩東西的留著
Get-ChildItem -LiteralPath $Root -Directory -Recurse -Force -ErrorAction SilentlyContinue |
  Where-Object { $personal -notcontains $_.FullName.Substring($Root.Length + 1).Split('\')[0] } | Sort-Object { $_.FullName.Length } -Descending |
  ForEach-Object { if (-not @(Get-ChildItem -LiteralPath $_.FullName -Force).Count) { Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue } }
if (-not @(Get-ChildItem -LiteralPath $Root -Force -ErrorAction SilentlyContinue).Count) { Remove-Item -LiteralPath $Root -Force -ErrorAction SilentlyContinue }

# 4. 捷徑與登記：只拿掉指向這個資料夾的
$ws = New-Object -ComObject WScript.Shell
foreach ($d in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')) | Where-Object { $_ }) {
  foreach ($n in 'Lumina.lnk', 'Antigravity UI.lnk') {
    $l = Join-Path $d $n
    if (-not (Test-Path -LiteralPath $l)) { continue }
    $s = $ws.CreateShortcut($l)
    if ("$($s.Arguments) $($s.WorkingDirectory)".IndexOf($Root, [StringComparison]::OrdinalIgnoreCase) -ge 0) { Remove-Item -LiteralPath $l -Force }
  }
}
if ((Test-Path $Key) -and ((Get-ItemProperty $Key).InstallLocation -eq $Root)) { Remove-Item $Key -Recurse -Force }

$msg = Say '已經移除 Lumina。' 'Lumina has been removed.' 'Lumina を削除しました。'
if (-not $All -and (Test-Path -LiteralPath $Root)) { $msg += "`n`n" + (Say "你的資料留在：`n$Root" "Your data is still in:`n$Root" "データはここに残っています：`n$Root") }
if ($left.Count) { $msg += "`n`n" + (Say '這些刪不掉，可能正在使用：' 'These could not be removed (possibly in use):' '次は削除できませんでした（使用中の可能性）：') + "`n" + (($left | Select-Object -First 6) -join "`n") }
$msg += "`n`n" + (Say '這些要自己移除：Antigravity CLI（它在 %USERPROFILE%\.gemini 另外存了一份對話）、Chrome 的 Lumina 擴充功能（chrome://extensions）、加進 Claude 或 Codex 的設定。' `
  'Remove these yourself: Antigravity CLI (it keeps its own copy of chats in %USERPROFILE%\.gemini), the Lumina extension in Chrome (chrome://extensions), and any settings you added to Claude or Codex.' `
  '次は手動で削除してください：Antigravity CLI（%USERPROFILE%\.gemini に会話のコピーがあります）、Chrome の Lumina 拡張機能（chrome://extensions）、Claude や Codex に追加した設定。')
Show-Message $msg

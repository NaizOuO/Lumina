# 啟動 Lumina：已經開著就打開網頁；沒有 Python 就先問要不要下載一份，只放在 Lumina 的資料夾裡。
# Lumina.cmd、啟動.vbs、桌面捷徑都是執行這一支。這個檔案要存成 UTF-8（含 BOM），Windows PowerShell 才讀得到中文。
param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
# 從 PowerShell 7 裡打開時，會帶著 7 的模組路徑，這裡（Windows 內建的 5.1）會載入錯的模組
if ($PSVersionTable.PSEdition -ne 'Core') { $env:PSModulePath = [Environment]::GetEnvironmentVariable('PSModulePath', 'Machine') }
$Root = Split-Path -Parent $PSScriptRoot
$Port = if ($env:AGUI_PORT) { $env:AGUI_PORT } else { '8765' }
$Url = "http://127.0.0.1:$Port/"
# 直接看 Windows 的顯示語言：主控台是 UTF-8 時，Get-UICulture 會變成英文
$Lang = "$(@((Get-ItemProperty 'HKCU:\Control Panel\Desktop' -ErrorAction SilentlyContinue).PreferredUILanguages)[0])".Split('-')[0]
if (-not $Lang) { $Lang = (Get-UICulture).TwoLetterISOLanguageName }

# Python 官方放在 NuGet 的版本：免安裝、不改系統設定，含 pip 和 venv。版本和檢查碼固定
$PyVersion = '3.14.7'
$PyUrl = "https://api.nuget.org/v3-flatcontainer/python/$PyVersion/python.$PyVersion.nupkg"
$PySha512 = '317ded435ffcace7c744dff1b093c49044b3ec02ddab5761475e84f9b985aea28291717ed3d42c8b01d6dd93aaf6ea93434493c1882df7650853d13a98c29382'

function Say($zh, $en, $ja) { if ($Lang -eq 'zh') { $zh } elseif ($Lang -eq 'ja') { $ja } else { $en } }
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
function Show-Message($text, $buttons = 'OK', $icon = 'Information') {
  $owner = New-Object System.Windows.Forms.Form -Property @{TopMost = $true; ShowInTaskbar = $false }
  try { [System.Windows.Forms.MessageBox]::Show($owner, $text, 'Lumina', $buttons, $icon) } finally { $owner.Dispose() }
}

function Test-Up {
  try {
    $r = [Net.HttpWebRequest]::Create($Url + 'api/version'); $r.Timeout = 1500; $r.Proxy = $null
    $s = $r.GetResponse(); $ok = [int]$s.StatusCode -eq 200; $s.Close(); $ok
  } catch { $false }
}

# 要 Python 3.10 以上，而且是 Windows 官方版（MSYS2 那種路徑格式不同）
function Test-Python($exe) {
  if (-not $exe -or -not (Test-Path -LiteralPath $exe)) { return $false }
  try {
    $i = New-Object Diagnostics.ProcessStartInfo $exe, '-I -c "import sys,ssl,ctypes,winreg;sys.exit(0 if sys.version_info>=(3,10) and ''MSC'' in sys.version else 3)"'
    $i.UseShellExecute = $false; $i.CreateNoWindow = $true
    $p = [Diagnostics.Process]::Start($i)
    if (-not $p.WaitForExit(15000)) { $p.Kill(); return $false }
    $p.ExitCode -eq 0
  } catch { $false }
}

# 先用 Lumina 自己的，再用電腦上安裝的（安裝時沒有勾 Add to PATH 也找得到），最後才是 PATH 裡的
function Find-Python {
  $list = @(Join-Path $Root 'runtime\python.exe')
  if (-not $env:LUMINA_OWN_PYTHON) {
    foreach ($hive in 'HKCU:\Software\Python\PythonCore', 'HKLM:\Software\Python\PythonCore') {
      if (-not (Test-Path $hive)) { continue }
      $tags = Get-ChildItem $hive -ErrorAction SilentlyContinue | Sort-Object { try { [version]($_.PSChildName -replace '[^\d.].*$', '') } catch { [version]'0.0' } } -Descending
      foreach ($t in $tags) {
        $k = Get-Item (Join-Path $t.PSPath 'InstallPath') -ErrorAction SilentlyContinue
        if ($k) { $list += $k.GetValue('ExecutablePath'); if ($k.GetValue('')) { $list += Join-Path $k.GetValue('') 'python.exe' } }
      }
    }
    $list += @(Get-Command python.exe -All -ErrorAction SilentlyContinue | ForEach-Object Source)
  }
  foreach ($p in ($list | Where-Object { $_ } | Select-Object -Unique)) { if (Test-Python $p) { return $p } }
}

function Get-OwnPython {
  $ask = Say "Lumina 需要 Python，這台電腦沒有找到。`n`n要下載嗎？約 15 MB，Python 官方版本，只放在 Lumina 的資料夾。" `
             "Lumina needs Python, and none was found on this PC.`n`nDownload it? About 15 MB, the official Python build, kept inside the Lumina folder." `
             "Lumina には Python が必要ですが、この PC に見つかりませんでした。`n`nダウンロードしますか？約 15 MB、公式の Python で、Lumina のフォルダーにだけ置かれます。"
  if ((Show-Message $ask 'YesNo' 'Question') -ne 'Yes') { return $null }
  Install-OwnPython $PyUrl $PySha512
}

function Install-OwnPython($from, $sha512) {
  $form = New-Object System.Windows.Forms.Form -Property @{Text = 'Lumina'; Width = 420; Height = 130; StartPosition = 'CenterScreen'; FormBorderStyle = 'FixedDialog'; MaximizeBox = $false; MinimizeBox = $false }
  $label = New-Object System.Windows.Forms.Label -Property @{Text = (Say '下載 Python 中…' 'Downloading Python…' 'Python をダウンロード中…'); Left = 16; Top = 14; Width = 370 }
  $bar = New-Object System.Windows.Forms.ProgressBar -Property @{Left = 16; Top = 42; Width = 372; Height = 20; Maximum = 100 }
  $form.Controls.AddRange(@($label, $bar))
  $script:stopped = $false; $form.Add_FormClosing({ $script:stopped = $true }); $form.Show()
  $zip = Join-Path $Root 'runtime.download'; $tmp = Join-Path $Root 'runtime.new'; $own = Join-Path $Root 'runtime'
  try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $res = [Net.WebRequest]::Create($from).GetResponse(); $total = [Math]::Max(1, $res.ContentLength)
    $in = $res.GetResponseStream(); $out = [IO.File]::Create($zip)
    try {
      $buf = New-Object byte[] 65536; $done = 0
      while (($n = $in.Read($buf, 0, $buf.Length)) -gt 0) {
        $out.Write($buf, 0, $n); $done += $n
        $bar.Value = [Math]::Min(100, [int](100 * $done / $total)); [System.Windows.Forms.Application]::DoEvents()
        if ($script:stopped) { return $null }
      }
    } finally { $out.Close(); $in.Close(); $res.Close() }
    if ((Get-FileHash -LiteralPath $zip -Algorithm SHA512).Hash -ne $sha512) { throw (Say '下載的檔案不完整，請再試一次。' 'The download is incomplete. Please try again.' 'ダウンロードしたファイルが不完全です。もう一度お試しください。') }
    $label.Text = Say '解開檔案中…' 'Unpacking…' '展開中…'; [System.Windows.Forms.Application]::DoEvents()
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $z = [IO.Compression.ZipFile]::OpenRead($zip)
    try {
      $base = [IO.Path]::GetFullPath($tmp) + '\'; $k = 0
      foreach ($e in $z.Entries) {
        $name = [Uri]::UnescapeDataString($e.FullName)
        if (-not $name.StartsWith('tools/') -or $name.EndsWith('/')) { continue }
        $to = [IO.Path]::GetFullPath((Join-Path $tmp $name.Substring(6)))
        if (-not $to.StartsWith($base, [StringComparison]::OrdinalIgnoreCase)) { throw "zip: $name" }
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($to))
        [IO.Compression.ZipFileExtensions]::ExtractToFile($e, $to, $true)
        if (++$k % 40 -eq 0) { [System.Windows.Forms.Application]::DoEvents() }
      }
    } finally { $z.Dispose() }
    if (Test-Path -LiteralPath $own) { Remove-Item -LiteralPath $own -Recurse -Force }
    Move-Item -LiteralPath $tmp -Destination $own
    $exe = Join-Path $own 'python.exe'
    if (-not (Test-Python $exe)) { throw (Say '下載的 Python 沒辦法執行。' 'The downloaded Python could not run.' 'ダウンロードした Python を実行できませんでした。') }
    $exe
  } finally {
    $form.Dispose()
    Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
  }
}

function Start-Lumina {
  if (Test-Up) { if (-not $NoBrowser) { Start-Process $Url }; return $true }
  # 從網路下載的檔案帶著「來自網際網路」的記號，每次開都會跳警告：只拿掉 Lumina 自己程式檔的
  $mark = Join-Path $Root 'manifest.json'
  if ((Test-Path -LiteralPath $mark) -and (Get-Item -LiteralPath $mark -Stream Zone.Identifier -ErrorAction SilentlyContinue)) {
    $names = @((Get-Content -LiteralPath $mark -Raw -Encoding UTF8 | ConvertFrom-Json).files.PSObject.Properties.Name) + 'manifest.json'
    $names | ForEach-Object { Unblock-File -LiteralPath (Join-Path $Root $_) -ErrorAction SilentlyContinue }
  }
  $py = Find-Python
  if (-not $py) { $py = Get-OwnPython }
  if (-not $py) { return $false }
  $w = Join-Path (Split-Path -Parent $py) 'pythonw.exe'
  if (-not (Test-Path -LiteralPath $w)) { $w = $py }
  $i = New-Object Diagnostics.ProcessStartInfo $w, ('"' + (Join-Path $Root 'server.py') + '"' + $(if ($NoBrowser) { ' --no-browser' }))
  $i.WorkingDirectory = $Root; $i.UseShellExecute = $false; $i.CreateNoWindow = $true
  $p = [Diagnostics.Process]::Start($i)
  for ($k = 0; $k -lt 60; $k++) {
    Start-Sleep -Milliseconds 500
    if (Test-Up) { return $true }              # 伺服器起來後會自己打開瀏覽器
    if ($p.HasExited) { break }
  }
  $log = Join-Path $Root 'data\server.log'
  $tail = if (Test-Path -LiteralPath $log) { (Get-Content -LiteralPath $log -Tail 4 -Encoding UTF8) -join "`n" } else { '' }
  [void](Show-Message ((Say "Lumina 沒有成功啟動。`n`n紀錄檔：$log" "Lumina could not start.`n`nLog file: $log" "Lumina を起動できませんでした。`n`nログ：$log") + "`n`n$tail") 'OK' 'Warning')
  $false
}

if ($MyInvocation.InvocationName -eq '.') { return }      # 測試時用「. start.ps1」只載入函式
try { if (Start-Lumina) { exit 0 } else { exit 1 } }
catch {
  [void](Show-Message ((Say 'Lumina 沒有成功啟動。' 'Lumina could not start.' 'Lumina を起動できませんでした。') + "`n`n$($_.Exception.Message)") 'OK' 'Warning')
  exit 1
}

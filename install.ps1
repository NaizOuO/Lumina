# Installs the latest Lumina into %LOCALAPPDATA%\Programs\Lumina and starts it. No administrator rights needed.
#   powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/NaizOuO/Lumina/main/install.ps1 | iex"
# LUMINA_DIR: another folder. LUMINA_ZIP: a zip you already downloaded. LUMINA_NO_START=1: do not open it.
& {
  # Started from PowerShell 7, Windows PowerShell would load PowerShell 7's modules and fail.
  if ($PSVersionTable.PSEdition -ne 'Core') { $env:PSModulePath = [Environment]::GetEnvironmentVariable('PSModulePath', 'Machine') }
  $ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
  $dir = if ($env:LUMINA_DIR) { $env:LUMINA_DIR } else { Join-Path $env:LOCALAPPDATA 'Programs\Lumina' }
  if (Test-Path -LiteralPath (Join-Path $dir 'server.py')) { Write-Host "Lumina is already installed: $dir" }
  else {
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ('lumina-' + [guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory $tmp)
    try {
      $zip = Join-Path $tmp 'lumina.zip'
      if ($env:LUMINA_ZIP) { Copy-Item -LiteralPath $env:LUMINA_ZIP $zip }
      else {
        $rel = Invoke-RestMethod 'https://api.github.com/repos/NaizOuO/Lumina/releases/latest' -Headers @{'User-Agent' = 'Lumina' }
        $a = $rel.assets | Where-Object { $_.name -like 'Lumina-*.zip' } | Select-Object -First 1
        if (-not $a) { throw 'No download found in the latest release.' }
        Write-Host "Downloading Lumina $($rel.tag_name) ..."
        Invoke-WebRequest $a.browser_download_url -OutFile $zip -UseBasicParsing
        if (-not $a.digest -or (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne ($a.digest -replace '^sha256:', '')) {
          throw 'The download is incomplete (checksum mismatch). Please try again.'
        }
      }
      Expand-Archive -LiteralPath $zip -DestinationPath $tmp
      # Copy next to the target first: an interrupted copy must not look like a finished install.
      $new = "$dir.installing"
      if (Test-Path -LiteralPath $new) { Remove-Item -LiteralPath $new -Recurse -Force }
      [void](New-Item -ItemType Directory -Force (Split-Path -Parent $dir))
      Copy-Item -LiteralPath (Join-Path $tmp 'Lumina') -Destination $new -Recurse
      if (Test-Path -LiteralPath $dir) {
        # A folder left by an earlier uninstall: keep its data, add the program files.
        foreach ($f in Get-ChildItem -LiteralPath $new -Force | Sort-Object { $_.Name -eq 'server.py' }) { Copy-Item -LiteralPath $f.FullName -Destination $dir -Recurse -Force }
        Remove-Item -LiteralPath $new -Recurse -Force
      } else { Move-Item -LiteralPath $new -Destination $dir }
      Write-Host "Installed: $dir"
    } finally { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
  }
  if (-not $env:LUMINA_NO_START) {
    $start = Join-Path $dir 'tools\start.ps1'
    Start-Process powershell.exe -WindowStyle Hidden -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$start`""
  }
}

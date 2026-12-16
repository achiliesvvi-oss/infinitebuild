# Run by the Start-menu "InfiniteBuild" shortcut that InfiniteBuild-Setup.exe creates.
#   Set up already -> start the tray app (from ~\.infinitebuild-venv, which updates itself)
#   First open     -> run the installer shipped with this signed setup in a visible window; it
#                     downloads the newest release only if its checksum (and provenance) match
$Venv = if ($env:INFINITEBUILD_VENV) { $env:INFINITEBUILD_VENV } else { Join-Path $HOME ".infinitebuild-venv" }
$Pyw = Join-Path $Venv "Scripts\pythonw.exe"
if (Test-Path $Pyw) {
  & $Pyw -c "import infinitebuild" 2>$null
  if ($LASTEXITCODE -eq 0) {
    Start-Process -FilePath $Pyw -ArgumentList "-m", "infinitebuild.winapp" -WorkingDirectory $HOME
    exit 0
  }
}
$Installer = Join-Path $PSScriptRoot "install.ps1"
Start-Process powershell -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-NoExit", "-Command",
  "Write-Host 'Setting up InfiniteBuild. The first time takes 15-20 minutes (mostly downloading Android).'; & '$($Installer.Replace("'", "''"))'"

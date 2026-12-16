# The `infinitebuild` command that Scoop installs. It is a front door:
#   infinitebuild setup   downloads the newest verified release (checksum + build provenance) and
#                         sets up Java, the Android SDK, emulators and the tray app
#   infinitebuild <cmd>   runs the managed app in ~\.infinitebuild-venv, which updates itself
$ErrorActionPreference = "Stop"
$Venv = if ($env:INFINITEBUILD_VENV) { $env:INFINITEBUILD_VENV } else { Join-Path $HOME ".infinitebuild-venv" }
$Exe = Join-Path $Venv "Scripts\infinitebuild.exe"
$Installer = Join-Path (Split-Path $PSScriptRoot -Parent) "install.ps1"
$cmd = if ($args.Count -gt 0) { [string]$args[0] } else { "" }

if ($cmd -eq "setup") {
  for ($i = 1; $i -lt $args.Count; $i++) {
    if ($args[$i] -eq "--devices" -and $i + 1 -lt $args.Count) { $env:INFINITEBUILD_DEVICES = [string]$args[$i + 1]; $i++ }
    elseif ([string]$args[$i] -like "--devices=*") { $env:INFINITEBUILD_DEVICES = ([string]$args[$i]).Split("=", 2)[1] }
    else { Write-Host "unknown option: $($args[$i])"; exit 2 }
  }
  & powershell -NoProfile -ExecutionPolicy Bypass -File $Installer
  exit $LASTEXITCODE
}
if ($cmd -eq "where") {
  Write-Host "this command: Scoop front door ($PSScriptRoot)"
  if (Test-Path $Exe) { Write-Host "managed app:  $Exe" } else { Write-Host "managed app:  not set up yet - run: infinitebuild setup" }
  exit 0
}
if (Test-Path $Exe) {
  $env:INFINITEBUILD_NO_HANDOFF = "1"
  & $Exe @args
  exit $LASTEXITCODE
}
Write-Host "InfiniteBuild isn't set up yet. Run:  infinitebuild setup"
exit 1

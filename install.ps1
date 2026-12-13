# InfiniteBuild installer for Windows. Paste into PowerShell:
#   irm https://raw.githubusercontent.com/achiliesvvi-oss/infinitebuild/main/install.ps1 | iex
# Downloads the latest release to %USERPROFILE%\InfiniteBuild, installs what's missing (Python, Java,
# Android tools), creates the emulators and adds InfiniteBuild to the Start menu and desktop.
# Running it again updates InfiniteBuild and skips everything already installed.
$ErrorActionPreference = "Stop"
$Repo = if ($env:INFINITEBUILD_REPO) { $env:INFINITEBUILD_REPO } else { "achiliesvvi-oss/infinitebuild" }
$Api = if ($env:INFINITEBUILD_GITHUB_API) { $env:INFINITEBUILD_GITHUB_API } else { "https://api.github.com" }
$Root = if ($env:INFINITEBUILD_INSTALL_ROOT) { $env:INFINITEBUILD_INSTALL_ROOT } else { Join-Path $HOME "InfiniteBuild" }
$Devices = if ($env:INFINITEBUILD_DEVICES) { $env:INFINITEBUILD_DEVICES } else { "4" }
function Say($m) { Write-Host "`n==> $m" -ForegroundColor Magenta }

Say "Finding the latest InfiniteBuild"
$Version = "main"
$Url = "https://codeload.github.com/$Repo/zip/refs/heads/main"
try {
  $rel = Invoke-RestMethod -Headers @{ Accept = "application/vnd.github+json" } "$Api/repos/$Repo/releases/latest"
  if ($rel.tag_name) { $Version = $rel.tag_name.TrimStart("v"); $Url = $rel.zipball_url }
} catch { Write-Host "no release published yet; installing the main branch" }
$Dest = Join-Path $Root "versions\$Version"
if ($Version -eq "main" -or -not (Test-Path (Join-Path $Dest "pyproject.toml"))) {
  Write-Host "downloading $Version"
  $tmp = Join-Path ([IO.Path]::GetTempPath()) ("ib-" + [guid]::NewGuid())
  New-Item -ItemType Directory -Force $tmp | Out-Null
  Invoke-WebRequest $Url -OutFile "$tmp\src.zip" -UseBasicParsing
  Expand-Archive "$tmp\src.zip" "$tmp\x" -Force
  $top = Get-ChildItem "$tmp\x" -Directory | Select-Object -First 1
  New-Item -ItemType Directory -Force (Join-Path $Root "versions") | Out-Null
  if (Test-Path $Dest) { Remove-Item -Recurse -Force $Dest }
  Move-Item $top.FullName $Dest
  Remove-Item -Recurse -Force $tmp
}
# "current" points at the active version (a junction needs no admin rights)
$Current = Join-Path $Root "current"
if (Test-Path $Current) { cmd /c rmdir "$Current" | Out-Null }
cmd /c mklink /J "$Current" "$Dest" | Out-Null
Write-Host "InfiniteBuild $Version is in $Root"

# the rest is the same script people run from a source folder
$env:INFINITEBUILD_RELEASE_INSTALL = "1"
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Dest "scripts\start_windows.ps1") -Devices $Devices

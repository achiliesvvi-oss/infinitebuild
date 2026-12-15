# InfiniteBuild installer for Windows. Read it first, then run it in PowerShell:
#   irm https://raw.githubusercontent.com/achiliesvvi-oss/infinitebuild/main/install.ps1 -OutFile install.ps1
#   notepad install.ps1; powershell -ExecutionPolicy Bypass -File install.ps1
# Pin a version with $env:INFINITEBUILD_VERSION; the download must match the release's SHA256.
# Downloads the latest release to %USERPROFILE%\InfiniteBuild, installs what's missing (Python, Java,
# Android tools), creates the emulators and adds InfiniteBuild to the Start menu and desktop.
# Running it again updates InfiniteBuild and skips everything already installed.
$ErrorActionPreference = "Stop"
$Repo = if ($env:INFINITEBUILD_REPO) { $env:INFINITEBUILD_REPO } else { "achiliesvvi-oss/infinitebuild" }
$Api = if ($env:INFINITEBUILD_GITHUB_API) { $env:INFINITEBUILD_GITHUB_API } else { "https://api.github.com" }
$Root = if ($env:INFINITEBUILD_INSTALL_ROOT) { $env:INFINITEBUILD_INSTALL_ROOT } else { Join-Path $HOME "InfiniteBuild" }
$Devices = if ($env:INFINITEBUILD_DEVICES) { $env:INFINITEBUILD_DEVICES } else { "4" }
function Say($m) { Write-Host "`n==> $m" -ForegroundColor Magenta }

Say "Finding InfiniteBuild"
$tagUrl = if ($env:INFINITEBUILD_VERSION) { "$Api/repos/$Repo/releases/tags/v$($env:INFINITEBUILD_VERSION.TrimStart('v'))" } else { "$Api/repos/$Repo/releases/latest" }
$rel = Invoke-RestMethod -Headers @{ Accept = "application/vnd.github+json" } $tagUrl
$Version = $rel.tag_name.TrimStart("v")
$asset = $rel.assets | Where-Object { $_.name -eq "infinitebuild-$Version.tar.gz" } | Select-Object -First 1
$sums = $rel.assets | Where-Object { $_.name -eq "SHA256SUMS" } | Select-Object -First 1
$Dest = Join-Path $Root "versions\$Version"
if (-not (Test-Path (Join-Path $Dest "pyproject.toml"))) {
  if (-not $asset -or -not $sums) {
    if ($env:INFINITEBUILD_ALLOW_UNVERIFIED -ne "1") { throw "release $Version has no verified download yet; not installing" }
  }
  Write-Host "downloading $Version"
  $tmp = Join-Path ([IO.Path]::GetTempPath()) ("ib-" + [guid]::NewGuid())
  New-Item -ItemType Directory -Force $tmp | Out-Null
  $url = if ($asset) { $asset.browser_download_url } else { $rel.tarball_url }
  Invoke-WebRequest $url -OutFile "$tmp\src.tgz" -UseBasicParsing
  if ($sums) {
    $want = $env:INFINITEBUILD_SHA256
    if (-not $want) {
      $line = (Invoke-WebRequest $sums.browser_download_url -UseBasicParsing).Content -split "`n" | Where-Object { $_ -match "infinitebuild-$Version.tar.gz" } | Select-Object -First 1
      $want = ($line -split "\s+")[0]
    }
    $got = (Get-FileHash "$tmp\src.tgz" -Algorithm SHA256).Hash.ToLower()
    if (-not $want -or $got -ne $want.ToLower()) { throw "checksum mismatch ($got); not installing" }
    Write-Host "checksum ok $got"
    if (Get-Command gh -ErrorAction SilentlyContinue) {
      gh attestation verify "$tmp\src.tgz" --repo $Repo --signer-workflow "$Repo/.github/workflows/release.yml" *> $null
      if ($LASTEXITCODE -eq 0) { Write-Host "built by $Repo's release workflow (provenance verified)" }
      elseif ($env:INFINITEBUILD_ALLOW_UNSIGNED -eq "1") { Write-Host "provenance not verified; installing because INFINITEBUILD_ALLOW_UNSIGNED=1" -ForegroundColor Yellow }
      else { throw "build provenance couldn't be verified (gh attestation verify); not installing. Set INFINITEBUILD_ALLOW_UNSIGNED=1 to install anyway." }
    }
  } else { Write-Host "WARNING: installing $Version WITHOUT verification" -ForegroundColor Yellow }
  New-Item -ItemType Directory -Force "$tmp\x" | Out-Null
  tar -xzf "$tmp\src.tgz" -C "$tmp\x"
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

# InfiniteBuild on Windows (x64 or ARM): installs what's missing, creates one emulator image, saves
# the fast-boot snapshot, starts the devices and opens the app.
#   powershell -ExecutionPolicy Bypass -File scripts\start_windows.ps1            # 4 phones
#   powershell -ExecutionPolicy Bypass -File scripts\start_windows.ps1 -Devices 2 -DeviceType tablet
param([int]$Devices = 4, [string]$DeviceType = "phone")
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # Invoke-WebRequest is far faster without the progress bar
$Here = Split-Path -Parent $PSScriptRoot
$IbHome = Join-Path $HOME ".infinitebuild"
$Venv = Join-Path $HOME ".infinitebuild-venv"
$Sdk = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { Join-Path $env:LOCALAPPDATA "Android\Sdk" }
$Arm = $env:PROCESSOR_ARCHITECTURE -eq "ARM64"
$Abi = if ($Arm) { "arm64-v8a" } else { "x86_64" }
$Image = "system-images;android-34;google_apis;$Abi"
function Say($m) { Write-Host "`n==> $m" -ForegroundColor Magenta }
New-Item -ItemType Directory -Force $IbHome | Out-Null

Say "1/6 Python"
$Py = $null
foreach ($c in @("py -3.12", "py -3.13", "py -3.11", "python")) {
  try {
    $exe = (& cmd /c "$c -c ""import sys;print(sys.executable if sys.version_info>=(3,10) else '')"" 2>nul").Trim()
    if ($exe -and (Test-Path $exe) -and ($exe -notmatch "WindowsApps")) { $Py = $exe; break }
  } catch {}
}
if (-not $Py) {
  Write-Host "Python 3.10+ not found; installing Python 3.12 with uv (no admin needed)..."
  if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    $env:Path = "$HOME\.local\bin;$env:Path"
  }
  uv python install 3.12
  $Py = (uv python find 3.12).Trim()
}
Write-Host "using $Py"
if (-not (Test-Path "$Venv\Scripts\python.exe")) { & $Py -m venv $Venv }
$VPy = "$Venv\Scripts\python.exe"
& $VPy -m pip install -q --upgrade pip
if ($env:INFINITEBUILD_RELEASE_INSTALL) { & $VPy -m pip install -q "$Here[windows]" }   # a release: updates itself
else { & $VPy -m pip install -q -e "$Here[windows]" }                                 # a source folder
& $VPy -m playwright install chromium | Out-Null
if (-not (Test-Path "$HOME\.infinitebuild-mitm\Scripts\mitmdump.exe")) {
  & $Py -m venv "$HOME\.infinitebuild-mitm"
  & "$HOME\.infinitebuild-mitm\Scripts\python.exe" -m pip install -q --upgrade pip
  & "$HOME\.infinitebuild-mitm\Scripts\python.exe" -m pip install -q mitmproxy
}
$IB = "$Venv\Scripts\infinitebuild.exe"
Write-Host "iOS simulators need a Mac; on Windows you get Android, Sunmi/POS, real Android phones and browsers."

Say "2/6 Java and Android tools"
$Jdk = Join-Path $IbHome "jdk"
$Java = Get-ChildItem $Jdk -Filter java.exe -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $Java) {
  Write-Host "downloading Java 17 (Eclipse Temurin)..."
  $arch = if ($Arm) { "aarch64" } else { "x64" }
  Invoke-WebRequest "https://api.adoptium.net/v3/binary/latest/17/ga/windows/$arch/jdk/hotspot/normal/eclipse" -OutFile "$IbHome\jdk.zip" -UseBasicParsing
  Expand-Archive "$IbHome\jdk.zip" $Jdk -Force; Remove-Item "$IbHome\jdk.zip"
  $Java = Get-ChildItem $Jdk -Filter java.exe -Recurse | Select-Object -First 1
}
$env:JAVA_HOME = Split-Path -Parent (Split-Path -Parent $Java.FullName)
$env:Path = "$env:JAVA_HOME\bin;$env:Path"
$SdkManager = Join-Path $Sdk "cmdline-tools\latest\bin\sdkmanager.bat"
if (-not (Test-Path $SdkManager)) {
  Write-Host "downloading the Android command-line tools..."
  $list = (Invoke-WebRequest "https://dl.google.com/android/repository/repository2-3.xml" -UseBasicParsing).Content
  $zip = ([regex]::Matches($list, "commandlinetools-win-(\d+)_latest\.zip") | Sort-Object { [int]$_.Groups[1].Value } | Select-Object -Last 1).Value
  if (-not $zip) { throw "couldn't find the Android command-line tools download" }
  New-Item -ItemType Directory -Force (Join-Path $Sdk "cmdline-tools") | Out-Null
  Invoke-WebRequest "https://dl.google.com/android/repository/$zip" -OutFile "$IbHome\clt.zip" -UseBasicParsing
  Expand-Archive "$IbHome\clt.zip" "$IbHome\clt" -Force; Remove-Item "$IbHome\clt.zip"
  if (Test-Path (Join-Path $Sdk "cmdline-tools\latest")) { Remove-Item -Recurse -Force (Join-Path $Sdk "cmdline-tools\latest") }
  Move-Item "$IbHome\clt\cmdline-tools" (Join-Path $Sdk "cmdline-tools\latest"); Remove-Item -Recurse "$IbHome\clt"
}
$env:ANDROID_HOME = $Sdk; $env:ANDROID_SDK_ROOT = $Sdk
Write-Host "Downloading the Android emulator and system image (~1.5 GB); this can take 5-15 minutes."
$yes = ("y`n" * 30)
$yes | & $SdkManager --sdk_root="$Sdk" --licenses | Out-Null
$yes | & $SdkManager --sdk_root="$Sdk" "platform-tools" "emulator" $Image
$Adb = Join-Path $Sdk "platform-tools\adb.exe"
$Emu = Join-Path $Sdk "emulator\emulator.exe"
if (-not (Test-Path $Emu) -or -not (Test-Path $Adb)) { throw "Android SDK packages did not install (see messages above)" }
$env:Path = "$Sdk\platform-tools;$Sdk\emulator;$env:Path"
$env:INFINITEBUILD_ADB = $Adb; $env:INFINITEBUILD_BACKEND = "avd"

# the emulator needs Windows' hypervisor to run at a usable speed
$accel = (& $Emu -accel-check 2>&1 | Out-String)
if ($accel -notmatch "is installed and usable") {
  Write-Host "`nThe Android emulator needs 'Windows Hypervisor Platform' turned on (one time, then restart Windows)." -ForegroundColor Yellow
  $a = Read-Host "Turn it on now? Windows will ask for admin permission [Y/n]"
  if ($a -notmatch "^[nN]") {
    Start-Process powershell -Verb RunAs -Wait -ArgumentList "-NoProfile -Command Enable-WindowsOptionalFeature -Online -FeatureName HypervisorPlatform -All -NoRestart"
    Write-Host "Done. Restart Windows, then run this installer again to finish." -ForegroundColor Yellow
    exit 0
  }
  Write-Host "Continuing without it; emulators will be very slow or may not start."
}

Say "3/6 Emulator image 'fleet'"
$AvdManager = Join-Path $Sdk "cmdline-tools\latest\bin\avdmanager.bat"
if (-not ((& $Emu -list-avds) -contains "fleet")) {
  "no" | & $AvdManager create avd -n fleet -k $Image -d pixel_7 --force
}

Say "4/6 Fast-boot snapshot (first time only, ~2-4 min)"
if (-not (Test-Path "$HOME\.android\avd\fleet.avd\snapshots\fleet-ready")) { & $IB prepare --avd fleet }
else { Write-Host "snapshot already saved" }

Say "5/6 Starting $Devices x $DeviceType"
$running = (& $Adb devices | Select-String "^emulator-.*device$").Count
if ($running -ge $Devices) { Write-Host "$running emulators already running" }
else { & $IB up "${DeviceType}:$($Devices - $running)" --backend avd }
& $IB status

Say "6/6 InfiniteBuild app"
$envjson = @{ ANDROID_HOME = $Sdk; ANDROID_SDK_ROOT = $Sdk; JAVA_HOME = $env:JAVA_HOME; INFINITEBUILD_ADB = $Adb;
              INFINITEBUILD_BACKEND = "avd"; PATH_PREPEND = @("$env:JAVA_HOME\bin", "$Sdk\platform-tools", "$Sdk\emulator") }
$envjson | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $IbHome "env.json")
& $VPy -c "from infinitebuild.images import load_config, save_config; c=load_config(); save_config(autostart=c.get('autostart', '${DeviceType}:$Devices'))"
& $VPy -c "from infinitebuild.winapp import make_shortcuts; [print('shortcut:', s) for s in make_shortcuts()]"
setx INFINITEBUILD_MCP_RUNNER "$VPy" | Out-Null    # Claude Code's plugin starts InfiniteBuild with this Python
Start-Process "$Venv\Scripts\pythonw.exe" -ArgumentList "-m infinitebuild.winapp"
Write-Host "`nInfiniteBuild is installed: open it from the Start menu or the desktop shortcut."
if (Get-Command claude -ErrorAction SilentlyContinue) {
  $a = Read-Host "Add InfiniteBuild to Claude Code? Claude will ask before using its tools; nothing is pre-approved. [Y/n]"
  if ($a -notmatch "^[nN]") { & $IB connect-claude --approve none }
  Write-Host "In a project, to let Claude drive emulators without asking each time:  $IB connect-claude"
} else { Write-Host "Using Claude Code? Run:  $IB connect-claude" }
if (Get-Command codex -ErrorAction SilentlyContinue) {
  $a = Read-Host "Add InfiniteBuild to OpenAI Codex too? [Y/n]"
  if ($a -notmatch "^[nN]") { & $IB connect-codex }
} else { Write-Host "Using OpenAI Codex? Run:  $IB connect-codex" }

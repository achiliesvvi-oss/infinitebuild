; InfiniteBuild-Setup.exe: a small, signed installer. It adds a Start-menu shortcut and the
; `infinitebuild` command, then (on first open) runs install.ps1, which downloads the newest
; release only if its checksum and build provenance match. No admin rights needed.
; Build:  ISCC /DAppVersion=0.8.5 scripts\windows\infinitebuild.iss
#ifndef AppVersion
  #error Pass /DAppVersion=X.Y.Z
#endif

[Setup]
AppId={{7B2D6E2A-3C55-4B8E-9A61-1F0C4E7D2B90}
AppName=InfiniteBuild
AppVersion={#AppVersion}
AppPublisher=The InfiniteBuild Authors
AppPublisherURL=https://github.com/achiliesvvi-oss/infinitebuild
AppSupportURL=https://github.com/achiliesvvi-oss/infinitebuild/issues
DefaultDirName={localappdata}\Programs\InfiniteBuild
DefaultGroupName=InfiniteBuild
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist
OutputBaseFilename=InfiniteBuild-Setup-{#AppVersion}
SetupIconFile=..\..\dist\InfiniteBuild.ico
UninstallDisplayIcon={app}\InfiniteBuild.ico
LicenseFile=..\..\LICENSE
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ChangesEnvironment=yes
ArchitecturesInstallIn64BitMode=x64compatible arm64

[Files]
Source: "..\..\install.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "launch.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\frontdoor.ps1"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "infinitebuild.cmd"; DestDir: "{app}\bin"; Flags: ignoreversion
Source: "..\..\dist\InfiniteBuild.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\InfiniteBuild"; Filename: "powershell.exe"; \
  Parameters: "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File ""{app}\launch.ps1"""; \
  IconFilename: "{app}\InfiniteBuild.ico"; WorkingDir: "{%USERPROFILE}"
Name: "{userdesktop}\InfiniteBuild"; Filename: "powershell.exe"; \
  Parameters: "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File ""{app}\launch.ps1"""; \
  IconFilename: "{app}\InfiniteBuild.ico"; WorkingDir: "{%USERPROFILE}"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Put InfiniteBuild on the desktop"

[Registry]
; adds {app}\bin to your user PATH (once) so `infinitebuild` works in any terminal
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; \
  ValueData: "{olddata};{app}\bin"; Check: NeedsAddPath(ExpandConstant('{app}\bin'))

[Run]
Filename: "powershell.exe"; \
  Parameters: "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File ""{app}\launch.ps1"""; \
  Description: "Set up InfiniteBuild now (15-20 minutes the first time)"; Flags: postinstall nowait skipifsilent

[Code]
function NeedsAddPath(Dir: string): Boolean;
var
  Path: string;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Path) then
  begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + Uppercase(Dir) + ';', ';' + Uppercase(Path) + ';') = 0;
end;

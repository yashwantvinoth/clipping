; Inno Setup script: builds ZofaxClipping-Setup.exe from the PyInstaller output in dist\ZofaxClipping.
; Installs per-user (no admin prompt). Your data (clips, accounts) lives in %LOCALAPPDATA%\ZofaxClipping
; and is kept on uninstall.
#define AppVersion GetEnv("CLIPPER_VERSION")
#if AppVersion == ""
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6B1E7C1E-2F4A-4C8B-9E0B-3C1A7D5E9F21}
AppName=ZofaxClipping
AppVersion={#AppVersion}
AppPublisher=ZofaxClipping
DefaultDirName={localappdata}\Programs\ZofaxClipping
DefaultGroupName=ZofaxClipping
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=ZofaxClipping-Setup-{#AppVersion}
AppVerName=ZofaxClipping {#AppVersion}
VersionInfoVersion={#AppVersion}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\ZofaxClipping.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "Start ZofaxClipping when Windows starts (recommended, so new uploads get clipped)"; GroupDescription: "Startup:"

[Files]
Source: "..\dist\ZofaxClipping\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\ZofaxClipping"; Filename: "{app}\ZofaxClipping.exe"
Name: "{group}\Uninstall ZofaxClipping"; Filename: "{uninstallexe}"
Name: "{userdesktop}\ZofaxClipping"; Filename: "{app}\ZofaxClipping.exe"; Tasks: desktopicon

[Registry]
; Remove the startup entry left by the app's earlier name, so the old version can't start at login.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "Clipper"; Flags: deletevalue dontcreatekey
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "ZofaxClipping"; ValueData: """{app}\ZofaxClipping.exe"" --minimized"; Flags: uninsdeletevalue; Tasks: startup

[InstallDelete]
; The app's earlier name
Type: files; Name: "{app}\Clipper.exe"

[Run]
Filename: "{app}\ZofaxClipping.exe"; Description: "Open ZofaxClipping now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{cmd}"; Parameters: "/C taskkill /IM ZofaxClipping.exe /F"; Flags: runhidden; RunOnceId: "KillZofaxClipping"

[Code]
// Close any running copy (including the old "Clipper") before installing, so files can be replaced.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Exec(ExpandConstant('{cmd}'), '/C taskkill /F /IM Clipper.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Exec(ExpandConstant('{cmd}'), '/C taskkill /F /IM ZofaxClipping.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Sleep(800);
  Result := '';
end;

; Inno Setup script: builds Clipper-Setup.exe from the PyInstaller output in dist\Clipper.
; Installs per-user (no admin prompt). Your data (clips, accounts) lives in %LOCALAPPDATA%\Clipper
; and is kept on uninstall.
#define AppVersion GetEnv("CLIPPER_VERSION")
#if AppVersion == ""
  #define AppVersion "2.0.0"
#endif

[Setup]
AppId={{6B1E7C1E-2F4A-4C8B-9E0B-3C1A7D5E9F21}
AppName=Clipper
AppVersion={#AppVersion}
AppPublisher=Clipper
DefaultDirName={localappdata}\Programs\Clipper
DefaultGroupName=Clipper
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Clipper-Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\Clipper.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "Start Clipper when Windows starts (recommended, so new uploads get clipped)"; GroupDescription: "Startup:"

[Files]
Source: "..\dist\Clipper\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Clipper"; Filename: "{app}\Clipper.exe"
Name: "{group}\Uninstall Clipper"; Filename: "{uninstallexe}"
Name: "{userdesktop}\Clipper"; Filename: "{app}\Clipper.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Clipper"; ValueData: """{app}\Clipper.exe"" --minimized"; Flags: uninsdeletevalue; Tasks: startup

[Run]
Filename: "{app}\Clipper.exe"; Description: "Open Clipper now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{cmd}"; Parameters: "/C taskkill /IM Clipper.exe /F"; Flags: runhidden; RunOnceId: "KillClipper"

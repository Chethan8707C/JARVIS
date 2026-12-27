; Inno Setup 6 script for One-Click J.A.R.V.I.S. Windows Installer
#define MyAppName "J.A.R.V.I.S."
#define MyAppVersion "2.7.0"
#define MyAppPublisher "Stark HUD Assistant"
#define MyAppExeName "JARVIS.exe"

[Setup]
AppId={{7D5E84D2-31A4-482B-9A3C-6E938D74C1B2}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\JARVIS
DefaultGroupName=JARVIS
AllowNoIcons=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=JarvisSetup
SetupIconFile=..\assets\jarvis.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a Desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked
Name: "autostart"; Description: "Start J.A.R.V.I.S. silently in taskbar tray on Windows login"; GroupDescription: "Startup:"

[Files]
Source: "..\dist\JARVIS\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\JARVIS"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall JARVIS"; Filename: "{uninstallexe}"
Name: "{userdesktop}\JARVIS"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "JARVIS_Assistant"; ValueData: """{app}\{#MyAppExeName}"" --tray"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch J.A.R.V.I.S. now"; Flags: nowait postinstall skipifsilent

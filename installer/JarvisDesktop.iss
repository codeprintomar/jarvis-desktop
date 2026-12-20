; Jarvis - Windows installer
; Asks where to install (D:\Jarvis by default) and needs no administrator rights.
; Settings, memory and the log live in %APPDATA%\Jarvis, outside this folder,
; so installing a new version can never touch them.

#define MyAppName "Jarvis"
#define MyAppVersion "1.5.10"
#define MyAppExeName "Jarvis.exe"

[Setup]
AppId={{7C4F1B62-9E1D-4E2A-9F5B-2A6C7D8E9F10}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=CodePrint
DefaultDirName=D:\Jarvis
DisableDirPage=no
UsePreviousAppDir=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist
OutputBaseFilename=JarvisSetup
SetupIconFile=..\assets\icon.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#MyAppExeName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: checkedonce

[Files]
Source: "..\dist\Jarvis\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Run Jarvis now"; Flags: nowait postinstall skipifsilent

; Nothing under [UninstallDelete]: the owner's settings, memory and log live in
; %APPDATA%\Jarvis now, and an install, an upgrade or an uninstall must never
; delete them. The old copies that an earlier version left next to the exe are
; copied across automatically on first run and then left alone too.

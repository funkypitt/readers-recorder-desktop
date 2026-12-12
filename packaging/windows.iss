; The Windows installer of Reader's Recorder (Inno Setup 6). Built by the workflow:
;   iscc /DVersion=1.0.0 /DSource=..\dist\Readers Recorder /DOut=..\out packaging\windows.iss
; Installs for the current user, without asking for administrator rights.

#ifndef Version
  #define Version "0.0.0"
#endif
#ifndef Source
  #define Source "..\dist\Readers Recorder"
#endif
#ifndef Out
  #define Out "..\out"
#endif

[Setup]
AppId={{54E052B6-4BAE-453D-BAD0-487B74BF2F0D}
AppName=Reader's Recorder
AppVersion={#Version}
AppPublisher=Pierre Gallaz
AppPublisherURL=https://github.com/funkypitt/readers-recorder-desktop
DefaultDirName={autopf}\Readers Recorder
DefaultGroupName=Reader's Recorder
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#Out}
OutputBaseFilename=readers-recorder_{#Version}_windows_x64_setup
SetupIconFile=readers-recorder.ico
UninstallDisplayIcon={app}\Readers Recorder.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
InfoBeforeFile=windows-before.txt

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "pt"; MessagesFile: "compiler:Languages\Portuguese.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Reader's Recorder"; Filename: "{app}\Readers Recorder.exe"
Name: "{autodesktop}\Reader's Recorder"; Filename: "{app}\Readers Recorder.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Readers Recorder.exe"; Description: "{cm:LaunchProgram,Reader's Recorder}"; Flags: nowait postinstall skipifsilent

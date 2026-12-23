; Inno Setup script for the Windows installer of ReefKit Launcher.
; Built by scripts/build_windows.ps1, which passes AppVersion, OutputBaseName, SourceDir and OutputDir.
; Saved as UTF-8 with BOM so that Inno Setup reads the French messages correctly.

#ifndef AppVersion
  #error AppVersion must be defined: run scripts/build_windows.ps1
#endif
#ifndef OutputBaseName
  #error OutputBaseName must be defined: run scripts/build_windows.ps1
#endif

#define AppName "ReefKit"
#define AppExe "ReefKit.exe"

[Setup]
; Never change AppId: Windows uses it to recognise updates and the uninstaller.
AppId={{7FC9E222-77EC-40C3-B5AC-4D40F7765988}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=AoHane
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\ReefKit
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Current user, no administrator rights (same rule as every ReefKit application).
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
SetupIconFile=reefkit.ico
LicenseFile=..\LICENSE
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
OutputDir={#OutputDir}
OutputBaseFilename={#OutputBaseName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; A running launcher holds its own files: Setup asks to close it (never forced).
CloseApplications=yes

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
french.ToolsGroup=Assistants IA :
english.ToolsGroup=AI assistants:
french.ToolsTask=Installer ReefKit Tools au premier lancement (téléchargé depuis Internet)
english.ToolsTask=Install ReefKit Tools at first launch (downloaded from the Internet)

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
; Ticked by default, and only offered on a first installation: an update never brings back a removed tool.
Name: "reefkittools"; Description: "{cm:ToolsTask}"; GroupDescription: "{cm:ToolsGroup}"; Check: IsFirstInstall

[Registry]
; Read and erased by the launcher at its next start, which downloads the tool with its usual verification.
Root: HKCU; Subkey: "Software\BlueShrimp\ReefKit"; ValueType: string; ValueName: "InstallTools"; ValueData: "1"; Flags: uninsdeletevalue uninsdeletekeyifempty; Tasks: reefkittools

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "BlueShrimp.ReefKit"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "BlueShrimp.ReefKit"; Tasks: desktopicon

[Run]
; Through Explorer: a program started by Setup inherits its RedirectionGuard and could not follow the junctions that
; give the tools a permanent path (core/stable_path.py).
Filename: "{win}\explorer.exe"; Parameters: """{app}\{#AppExe}"""; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[Code]
var
  FirstInstall: Boolean;

function InitializeSetup: Boolean;
var
  Key: String;
begin
  Key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{7FC9E222-77EC-40C3-B5AC-4D40F7765988}_is1';
  FirstInstall := not (RegKeyExists(HKCU, Key) or RegKeyExists(HKLM, Key));
  Result := True;
end;

function IsFirstInstall: Boolean;
begin
  Result := FirstInstall;
end;

// Uninstalling removes the "start with Windows" entry the launcher may have created.
// %LOCALAPPDATA%\ReefKit (settings, cache and the applications ReefKit installed) is kept on purpose.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'ReefKit');
end;

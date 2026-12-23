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

[Messages]
; The page of the applications: Inno's own component list and disk space label, reworded.
french.WizardSelectComponents=Applications à installer
english.WizardSelectComponents=Applications to install
french.SelectComponentsDesc=Quelles applications BlueShrimp voulez-vous avec ReefKit ?
english.SelectComponentsDesc=Which BlueShrimp applications do you want with ReefKit?
french.SelectComponentsLabel2=ReefKit télécharge les applications cochées depuis Internet à son premier lancement. Les tailles sont approximatives.
english.SelectComponentsLabel2=ReefKit downloads the ticked applications from the Internet at its first launch. Sizes are approximate.
french.ComponentsDiskSpaceMBLabel=La sélection actuelle demande environ [mb] Mo d'espace disque.
english.ComponentsDiskSpaceMBLabel=The current selection needs about [mb] MB of disk space.
french.ComponentsDiskSpaceGBLabel=La sélection actuelle demande environ [gb] Go d'espace disque.
english.ComponentsDiskSpaceGBLabel=The current selection needs about [gb] GB of disk space.

[CustomMessages]
french.ShrimpItApp=Shrimp'It : compression et agrandissement d'images
english.ShrimpItApp=Shrimp'It: image compression and upscaling
french.MantaLayersApp=Manta Layers : éditeur d'images à calques
english.MantaLayersApp=Manta Layers: layered image editor
french.CoralPickApp=CoralPick : pipette de couleurs
english.CoralPickApp=CoralPick: colour picker
french.ToolsApp=ReefKit Tools : connexion aux assistants IA
english.ToolsApp=ReefKit Tools: connection to AI assistants
french.AlreadyInstalled=déjà installé
english.AlreadyInstalled=already installed

[Types]
; A single custom type: the list is free to tick and Inno shows no drop-down.
Name: "custom"; Description: "custom"; Flags: iscustom

[Components]
; Only offered on a first installation: an update never brings back a removed application.
; Sizes are approximate installed sizes, frozen when the installer is built.
Name: "shrimpit"; Description: "{cm:ShrimpItApp}"; ExtraDiskSpaceRequired: 190000000; Check: IsFirstInstall
Name: "mantalayers"; Description: "{cm:MantaLayersApp}"; ExtraDiskSpaceRequired: 106000000; Check: IsFirstInstall
Name: "coralpick"; Description: "{cm:CoralPickApp}"; ExtraDiskSpaceRequired: 85000000; Check: IsFirstInstall
Name: "reefkittools"; Description: "{cm:ToolsApp}"; Types: custom; ExtraDiskSpaceRequired: 24000000; Check: IsFirstInstall

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Registry]
; Read and erased by the launcher at its next start, which downloads each application with its usual verification.
; The check is repeated here: on an update Inno restores the components ticked the first time.
Root: HKCU; Subkey: "Software\BlueShrimp\ReefKit"; ValueType: string; ValueName: "Install-shrimpit"; ValueData: "1"; Flags: uninsdeletevalue uninsdeletekeyifempty; Components: shrimpit; Check: IsFirstInstall
Root: HKCU; Subkey: "Software\BlueShrimp\ReefKit"; ValueType: string; ValueName: "Install-manta-layers"; ValueData: "1"; Flags: uninsdeletevalue uninsdeletekeyifempty; Components: mantalayers; Check: IsFirstInstall
Root: HKCU; Subkey: "Software\BlueShrimp\ReefKit"; ValueType: string; ValueName: "Install-coralpick"; ValueData: "1"; Flags: uninsdeletevalue uninsdeletekeyifempty; Components: coralpick; Check: IsFirstInstall
Root: HKCU; Subkey: "Software\BlueShrimp\ReefKit"; ValueType: string; ValueName: "InstallTools"; ValueData: "1"; Flags: uninsdeletevalue uninsdeletekeyifempty; Components: reefkittools; Check: IsFirstInstall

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

// A portable copy ReefKit keeps after its uninstallation. The executable must be there: a failed installation
// leaves an empty versions folder behind.
function HasPortableCopy(Id, Exe: String): Boolean;
var
  Root: String;
  Found: TFindRec;
begin
  Result := False;
  Root := ExpandConstant('{localappdata}\ReefKit\Apps\') + Id + '\versions\';
  if FindFirst(Root + '*', Found) then
  try
    repeat
      Result := FileExists(Root + Found.Name + '\' + Exe);
    until Result or not FindNext(Found);
  finally
    FindClose(Found);
  end;
end;

// The portable copy, then the same places as core/detection.py (catalog.json).
function IsInstalled(Id, AppId, Folder, Exe: String): Boolean;
var
  Key, Location: String;
begin
  Result := HasPortableCopy(Id, Exe);
  if Result or (AppId = '') then
    Exit;
  Key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\' + AppId + '_is1';
  if RegQueryStringValue(HKCU, Key, 'InstallLocation', Location) or
     RegQueryStringValue(HKLM, Key, 'InstallLocation', Location) then
    Result := FileExists(AddBackslash(RemoveQuotes(Location)) + Exe);
  Result := Result or FileExists(ExpandConstant('{localappdata}\Programs\') + Folder + '\' + Exe);
end;

// An installed application is shown as such and cannot be ticked. Index is the position in [Components].
procedure MarkIfInstalled(Index: Integer; Id, AppId, Folder, Exe: String);
begin
  // ItemEnabled: already marked when the user comes back to the page.
  if not (WizardForm.ComponentsList.ItemEnabled[Index] and IsInstalled(Id, AppId, Folder, Exe)) then
    Exit;
  WizardForm.ComponentsList.Checked[Index] := False;
  WizardForm.ComponentsList.ItemEnabled[Index] := False;
  // In the caption: Inno rewrites the size column each time a box changes.
  WizardForm.ComponentsList.ItemCaption[Index] :=
    WizardForm.ComponentsList.ItemCaption[Index] + ' (' + ExpandConstant('{cm:AlreadyInstalled}') + ')';
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID <> wpSelectComponents then
    Exit;
  MarkIfInstalled(0, 'shrimpit', '{4EA00032-3707-4362-B2D3-699D21C4FA44}', 'Shrimpit', 'ShrimpIt.exe');
  MarkIfInstalled(1, 'manta-layers', '{A45B9C86-92FC-4E16-816E-068F492BA26A}', 'Manta Layers', 'MantaLayers.exe');
  MarkIfInstalled(2, 'coralpick', '{E2EF4EFE-3639-4EBC-84D7-753BD385D9AF}', 'CoralPick', 'CoralPick.exe');
  MarkIfInstalled(3, 'reefkit-tools', '', '', 'reefkit-tools.exe');
  // Recomputes the disk space label after the boxes changed by code.
  WizardForm.ComponentsList.OnClickCheck(WizardForm.ComponentsList);
end;

// Uninstalling removes the "start with Windows" entry the launcher may have created.
// %LOCALAPPDATA%\ReefKit (settings, cache and the applications ReefKit installed) is kept on purpose.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'ReefKit');
end;

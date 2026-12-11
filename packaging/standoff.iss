; Inno Setup script for the Windows installer (standoff-windows-setup.exe).
;
; Build (after `pyinstaller standoff.spec --noconfirm` made dist\standoff):
;   iscc /DAppVersion=0.2.1 packaging\standoff.iss
; The release workflow does this and passes the version from the tag (pyproject.toml on a
; manual run).

#ifndef AppVersion
  #define AppVersion "0.0.0-dev"
#endif
#define MyAppName "Standoff"
#define MyExeName "standoff.exe"

[Setup]
; Fixed for this game forever: it is how Windows (and a newer installer) recognizes the install.
AppId={{C2AC36CC-9B25-4B02-9074-3C56D9BB44A1}
AppName={#MyAppName}
AppVersion={#AppVersion}
AppPublisher=VectorViolet
; Installs for all users into Program Files by default (the setup asks for admin rights); its
; dialog also offers "only for me", which installs per-user ({autopf} then maps to the user's
; Programs folder).
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\standoff
; Always show the folder page, so players can pick e.g. C:\Games.
DisableDirPage=no
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\{#MyExeName}
OutputDir=..\installer-out
OutputBaseFilename=standoff-windows-setup
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
; The game is English only.
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; An update must not leave files the new build no longer ships (old DLLs would sit beside the
; new ones). Settings are in %APPDATA%, not here. Builds before this installer kept them in
; _internal\saves, so installing over an old unzipped folder deletes those (only window mode
; and volumes; the CHANGELOG says so).
; Only where our own exe already is, so a folder the player picked that holds something else
; (say C:\Games with another game's _internal) is never wiped.
Type: filesandordirs; Name: "{app}\_internal"; Check: IsOurInstall

[Files]
; The whole PyInstaller onedir output, including _internal.
Source: "..\dist\standoff\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

; The uninstaller removes only what the installer put in the install folder (and the shortcuts).
; The settings live in %APPDATA%\VectorViolet\standoff\saves, outside this folder, so they stay
; after an uninstall or an update: nothing here touches them.

[Code]
// True when the chosen folder already holds a Standoff install (an update or a reinstall).
function IsOurInstall: Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\{#MyExeName}'));
end;

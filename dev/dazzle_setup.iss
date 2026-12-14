; dazzle_setup.iss - Inno Setup script for the dazzle Windows installer.
; Consumes the PyInstaller output at dist\dazzle-win (built by
; .github/workflows/build-windows.yml) and produces dist\dazzle-setup.exe.
;
; Installs per-user to %LOCALAPPDATA%\Programs\dazzle (no admin/UAC),
; which is writable by the app - so the existing FROZEN PATH POLICY
; in constants.py (settings.json, visualizations/, screenshots/ beside
; the exe) keeps working unchanged.
;
; Build locally with:
;   iscc dazzle_setup.iss
; Or with a version override (as CI does):
;   iscc /DAppVersion=v1.2.3 dazzle_setup.iss
; (Inno Setup 6 from https://jrsoftware.org/isdl.php)

; Version: CI passes /DAppVersion=<version> with any leading "v"
; already stripped (done in PowerShell - ISPP's string toolkit is
; minimal; do tag surgery in the shell, not here). Local builds
; default to this:
#ifndef AppVersion
#define AppVersion "1.0.0-alpha"
#endif

#define MyAppVersion AppVersion

#define MyAppName "dazzle"
#define MyAppPublisher "dazzle"
#define MyAppExeName "dazzle.exe"

[Setup]
; NOTE: regenerate this GUID once (Tools > Generate GUID in Inno
; Setup's IDE) and never change it again - it is the identity upgrades
; are matched against. The value below is a placeholder-style unique
; string, not a valid GUID; replace it before the first stable release.
AppId={{6BA6C73A-7A3B-42DE-83BD-53B1AFE36C84}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
; per-user install: PrivilegesRequiredOverridesAllowed lets the
; installer be run as admin anyway, but defaults to no UAC prompt.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist
OutputBaseFilename=dazzle-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#MyAppName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; \
    GroupDescription: "{cm:AdditionalIcons}"

[Files]
; Ship the whole PyInstaller COLLECT output.
Source: "..\dist\dazzle-win\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
// Preserve user scene files across upgrades. visualizations/ mixes
// bundled builtins with user saves (VisLibrary.refresh seeds any
// missing builtin), so Inno's default copy semantics could keep stale
// builtins or clobber user files. Policy: back up ALL user *.json
// files before copy, restore after, delete the backup. Uses only real
// ISPP/Inno builtins (FindFirst/FileCopy/DelTree) - DirCopy is NOT an
// Inno function. Backup runs at ssInstall (before file copy); restore
// runs in DeinitializeSetup (after the copy phase has finished).
procedure CurStepChanged(CurStep: TSetupStep);
var
  Src, Backup, F: String;
  FindRec: TFindRec;
begin
  if CurStep <> ssInstall then
    Exit;
  Src := ExpandConstant('{app}\visualizations');
  Backup := ExpandConstant('{app}\visualizations_backup');
  if not DirExists(Src) or DirExists(Backup) then
    Exit;
  ForceDirectories(Backup);
  if FindFirst(Src + '\*.json', FindRec) then
  try
    repeat
      if FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY = 0 then
      begin
        F := Backup + '\' + FindRec.Name;
        FileCopy(Src + '\' + FindRec.Name, F, False);
      end;
    until not FindNext(FindRec);
  finally
    FindClose(FindRec);
  end;
end;

procedure DeinitializeSetup();
var
  Src, Backup: String;
  FindRec: TFindRec;
begin
  Backup := ExpandConstant('{app}\visualizations_backup');
  if not DirExists(Backup) then
    Exit;
  Src := ExpandConstant('{app}\visualizations');
  if not DirExists(Src) then
    ForceDirectories(Src);
  if FindFirst(Backup + '\*.json', FindRec) then
  try
    repeat
      if FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY = 0 then
        FileCopy(Backup + '\' + FindRec.Name, Src + '\' + FindRec.Name, False);
    until not FindNext(FindRec);
  finally
    FindClose(FindRec);
  end;
  DelTree(Backup, True, True, True);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    Exit;  // default behaviour removes app files; visualizations\ is
           // app-owned and seeded on every launch, so removing it is
           // correct - user keeps screenshots/exports only by copying
           // them out first. (Documented in the README.)
end;

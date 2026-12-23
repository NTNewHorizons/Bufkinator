; Inno Setup. Build with: iscc /DVersion=1.0.0 packaging\installer.iss
; Expects dist\Bufkinator.exe. Installs for the current user, without admin rights.

#ifndef Version
  #error Pass the version: /DVersion=1.0.0
#endif

[Setup]
AppId={{6B1F0C5E-6F0B-4C57-9A53-0F7D5C3B8E21}
AppName=Bufkinator
AppVersion={#Version}
AppPublisher=NTNewHorizons
AppPublisherURL=https://github.com/NTNewHorizons/Bufkinator
DefaultDirName={autopf}\Bufkinator
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ChangesEnvironment=yes
SourceDir=..
OutputDir=dist
OutputBaseFilename=Bufkinator-{#Version}-setup
UninstallDisplayIcon={app}\Bufkinator.exe
WizardStyle=modern
SolidCompression=yes

[Tasks]
Name: path; Description: "Add to PATH, so that ""bufkinator"" works in a terminal"
Name: desktop; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "dist\Bufkinator.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Bufkinator"; Filename: "{app}\Bufkinator.exe"
Name: "{autodesktop}\Bufkinator"; Filename: "{app}\Bufkinator.exe"; Tasks: desktop

[Run]
Filename: "{app}\Bufkinator.exe"; Description: "Start Bufkinator"; Flags: nowait postinstall skipifsilent

[Code]
const
  EnvironmentKey = 'Environment';

{ Take our folder out of the user's PATH, and put it at the end if Add is set.
  Every other entry stays as it is. }
procedure SetPath(Add: Boolean);
var
  Old, New, Entry, Rest: String;
  Split: Integer;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, EnvironmentKey, 'Path', Old) then
  begin
    { Never replace a PATH that exists but could not be read. }
    if RegValueExists(HKEY_CURRENT_USER, EnvironmentKey, 'Path') then
      Exit;
    Old := '';
  end;
  New := '';
  Rest := Old;
  while Rest <> '' do
  begin
    Split := Pos(';', Rest);
    if Split = 0 then
      Split := Length(Rest) + 1;
    Entry := Copy(Rest, 1, Split - 1);
    Delete(Rest, 1, Split);
    if (Entry <> '') and (CompareText(RemoveBackslash(Entry), ExpandConstant('{app}')) <> 0) then
      New := New + Entry + ';';
  end;
  if Add then
    New := New + ExpandConstant('{app}') + ';';
  if New <> Old then
    RegWriteExpandStringValue(HKEY_CURRENT_USER, EnvironmentKey, 'Path', New);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    SetPath(WizardIsTaskSelected('path'));
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    SetPath(False);
end;

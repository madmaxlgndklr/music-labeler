; Inno Setup script for Music Labeler.
; Compile with: ISCC.exe installer.iss   (after running build.bat)
; Produces Output\MusicLabeler-Setup-<version>.exe

#define AppName "Music Labeler"
#define AppVersion "1.0.2"
#define AppPublisher "madmaxlgndklr"
#define AppURL "https://github.com/madmaxlgndklr/music-labeler"
#define GuiExe "CDTagger.exe"

[Setup]
AppId={{9E2B7C41-6E2A-4E7B-9D3C-1A2B3C4D5E6F}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
DefaultDirName={autopf}\MusicLabeler
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=Output
OutputBaseFilename=MusicLabeler-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "addtopath"; Description: "Add the 'cdtag' command-line tool to my PATH"; GroupDescription: "Command line:"; Flags: unchecked

[Files]
; GUI is a PyInstaller one-folder build (avoids the antivirus false positives
; that one-file self-extracting exes trigger). Ship the whole folder.
Source: "..\..\dist\CDTagger\CDTagger.exe";  DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\dist\CDTagger\_internal\*";   DestDir: "{app}\_internal"; \
  Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\..\dist\cdtag.exe";              DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\README.md";                   DestDir: "{app}"; Flags: ignoreversion isreadme

[Icons]
Name: "{group}\CD Tagger";                       Filename: "{app}\{#GuiExe}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\CD Tagger";                 Filename: "{app}\{#GuiExe}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; \
  ValueData: "{olddata};{app}"; Tasks: addtopath; Check: NeedsAddPath('{app}')

[Run]
Filename: "{app}\{#GuiExe}"; Description: "{cm:LaunchProgram,CD Tagger}"; \
  Flags: nowait postinstall skipifsilent

[Code]
function NeedsAddPath(Param: string): Boolean;
var
  OrigPath: string;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', OrigPath) then
  begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + ExpandConstant(Param) + ';', ';' + OrigPath + ';') = 0;
end;

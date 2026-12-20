; Inno Setup script for the AI Template Studio extension of Cutroom Local. Compiled by build_template_studio.py:
;   ISCC.exe /DAppVersion=x.y.z /DSourceDir=<build\template-studio> /DOutputDir=<dist> installer\template-studio.iss
; The extension is a folder of Python files that Cutroom loads from its data folder:
;   %LOCALAPPDATA%\Cutroom Local\extensions\template-studio
; Setup finds Cutroom Local (its data folder or its installed program) and copies the package there; uninstall
; removes that folder and nothing else (the extension's own data under extensions-data stays unless removed in
; Cutroom's Manage Extensions). After installing, enable the extension once in Extensions > Manage Extensions.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\build\template-studio"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
AppId={{8C2D5E11-7A4F-4C0B-9E2A-TEMPLATESTUDIO}
AppName=Cutroom Template Studio
AppVersion={#AppVersion}
AppVerName=Cutroom Template Studio {#AppVersion}
AppPublisher=Cutroom Local
DefaultDirName={localappdata}\Cutroom Local\extensions\template-studio
DisableDirPage=yes
DisableProgramGroupPage=yes
DirExistsWarning=no
OutputDir={#OutputDir}
OutputBaseFilename=CutroomTemplateStudio-Setup-{#AppVersion}
SetupIconFile=cutroom.ico
UninstallDisplayName=Cutroom Template Studio (extension)
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Messages]
FinishedLabel=Cutroom Template Studio is installed. Start Cutroom Local and enable it once in Extensions > Manage Extensions; the Template Studio panel is then in the Window menu and the Graphics workspace.

[Code]
{ Cutroom Local is found by its data folder (created at its first start) or by its installed program. }
function CutroomFound(): Boolean;
begin
  Result := DirExists(ExpandConstant('{localappdata}\Cutroom Local'))
    or FileExists(ExpandConstant('{autopf}\Cutroom Local\Cutroom Local.exe'))
    or FileExists(ExpandConstant('{localappdata}\Programs\Cutroom Local\Cutroom Local.exe'))
    or RegKeyExists(HKA, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{6F0C7E7A-3B0B-4B7C-9D55-CUTROOMLOCAL}_is1');
end;

function InitializeSetup(): Boolean;
begin
  Result := True;
  if not CutroomFound() then
  begin
    Result := MsgBox('Cutroom Local was not found on this PC. Install Cutroom Local first (CutroomLocal-Setup-x.y.z.exe), '
      + 'then run this installer again.' + #13#10#13#10 + 'Install the extension anyway into '
      + ExpandConstant('{localappdata}\Cutroom Local\extensions') + '?', mbConfirmation, MB_YESNO) = IDYES;
  end;
end;

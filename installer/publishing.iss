; Inno Setup script for the Publishing extension ("Publish") of Cutroom Local. Compiled by build_publishing.py:
;   ISCC.exe /DAppVersion=x.y.z /DSourceDir=<build\publishing> /DOutputDir=<dist> installer\publishing.iss
; The extension is a folder of Python files that Cutroom loads from its data folder:
;   %LOCALAPPDATA%\Cutroom Local\extensions\publishing
; Setup finds Cutroom Local (its data folder or its installed program) and copies the package there; uninstall
; removes that folder and nothing else (the extension's own data under extensions-data - the publish queue, the
; exports, the sign-ins and app keys - stays unless removed in Cutroom's Manage Extensions). After installing, enable
; the extension once in Extensions > Manage Extensions.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\build\publishing"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
AppId={{8C2D5E11-7A4F-4C0B-9E2A-PUBLISHING01}
AppName=Cutroom Publish
AppVersion={#AppVersion}
AppVerName=Cutroom Publish {#AppVersion}
AppPublisher=Cutroom Local
DefaultDirName={localappdata}\Cutroom Local\extensions\publishing
DisableDirPage=yes
DisableProgramGroupPage=yes
DirExistsWarning=no
OutputDir={#OutputDir}
OutputBaseFilename=CutroomPublishing-Setup-{#AppVersion}
SetupIconFile=cutroom.ico
UninstallDisplayName=Cutroom Publish (extension)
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
FinishedLabel=Cutroom Publish is installed. Start Cutroom Local and enable it once in Extensions > Manage Extensions; the Publish panel is then in the Window menu. Enter your own YouTube and TikTok app keys under Accounts in the panel; until the platforms approve your app, uploads stay private and the folder package is there to post by hand.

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

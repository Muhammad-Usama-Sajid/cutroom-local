; Inno Setup script for the Asset Hub extension of Cutroom Local. Compiled by build_asset_hub.py:
;   ISCC.exe /DAppVersion=x.y.z /DSourceDir=<build\asset-hub> /DOutputDir=<dist> installer\asset-hub.iss
; The extension is a folder of Python files, templates and samples that Cutroom loads from its data folder:
;   %LOCALAPPDATA%\Cutroom Local\extensions\asset-hub
; Setup finds Cutroom Local (its data folder or its installed program) and copies the package there; uninstall
; removes that folder and nothing else (the extension's own data under extensions-data - downloads, keys,
; settings - stays unless removed in Cutroom's Manage Extensions). After installing, enable the extension once in
; Extensions > Manage Extensions.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\build\asset-hub"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
AppId={{8C2D5E11-7A4F-4C0B-9E2A-ASSETHUB0001}
AppName=Cutroom Asset Hub
AppVersion={#AppVersion}
AppVerName=Cutroom Asset Hub {#AppVersion}
AppPublisher=Cutroom Local
DefaultDirName={localappdata}\Cutroom Local\extensions\asset-hub
DisableDirPage=yes
DisableProgramGroupPage=yes
DirExistsWarning=no
OutputDir={#OutputDir}
OutputBaseFilename=CutroomAssetHub-Setup-{#AppVersion}
SetupIconFile=cutroom.ico
UninstallDisplayName=Cutroom Asset Hub (extension)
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
FinishedLabel=Cutroom Asset Hub is installed. Start Cutroom Local and enable it once in Extensions > Manage Extensions; the Asset Hub panel is then in the Window menu and the Graphics workspace. Enter the free keys of the online sources under Keys... in the panel.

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

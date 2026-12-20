; Inno Setup script for Cutroom Local. Compiled by build_installer.py with:
;   ISCC.exe /DAppVersion=x.y.z /DSourceDir=<dist\Cutroom Local> /DOutputDir=<dist> installer\cutroom.iss
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\Cutroom Local"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
AppId={{6F0C7E7A-3B0B-4B7C-9D55-CUTROOMLOCAL}
AppName=Cutroom Local
AppVersion={#AppVersion}
AppVerName=Cutroom Local {#AppVersion}
AppPublisher=Cutroom Local
DefaultDirName={autopf}\Cutroom Local
DefaultGroupName=Cutroom Local
DisableProgramGroupPage=yes
OutputDir={#OutputDir}
OutputBaseFilename=CutroomLocal-Setup-{#AppVersion}
SetupIconFile=cutroom.ico
UninstallDisplayIcon={app}\Cutroom Local.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequiredOverridesAllowed=dialog
ChangesAssociations=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Cutroom Local"; Filename: "{app}\Cutroom Local.exe"
Name: "{group}\Uninstall Cutroom Local"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Cutroom Local"; Filename: "{app}\Cutroom Local.exe"; Tasks: desktopicon

[Registry]
Root: HKA; Subkey: "Software\Classes\.cutroom.json"; ValueType: string; ValueName: ""; ValueData: "CutroomLocal.Project"; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\CutroomLocal.Project"; ValueType: string; ValueName: ""; ValueData: "Cutroom Local project"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\CutroomLocal.Project\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\Cutroom Local.exe,0"
Root: HKA; Subkey: "Software\Classes\CutroomLocal.Project\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\Cutroom Local.exe"" ""%1"""

[Run]
Filename: "{app}\Cutroom Local.exe"; Description: "{cm:LaunchProgram,Cutroom Local}"; Flags: nowait postinstall skipifsilent

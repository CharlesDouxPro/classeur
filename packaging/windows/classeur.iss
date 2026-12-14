; Installeur Windows de classeur (Inno Setup 6), appelé par packaging/build.py :
;   iscc /DAppVersion=0.1.0 /DSourceDir=dist\classeur /DOutputDir=dist /DOutputName=… /DIconFile=… classeur.iss
; Installation pour l'utilisateur seul (pas de droits administrateur), compression LZMA2,
; désinstallation propre. La licence et le journal (%APPDATA%\classeur) restent après une désinstallation.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "classeur"
#define AppPublisher "classeur"
#define AppExe "classeur.exe"

[Setup]
; Identifiant fixe : ne jamais le changer, sinon les mises à jour s'installent à côté
AppId={{12F9685D-0195-4A2B-A55F-BE79ADE1529F}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename={#OutputName}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
CloseApplications=yes

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

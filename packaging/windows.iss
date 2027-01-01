#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef OutputName
  #define OutputName "RoleTenon-setup"
#endif
#ifndef AppNumericVersion
  #define AppNumericVersion "1.0.0"
#endif
[Setup]
AppId={{69F579AC-249D-47FC-86B9-CEAE8C881E66}
AppName=RoleTenon
AppVersion={#AppVersion}
VersionInfoVersion={#AppNumericVersion}
VersionInfoProductName=RoleTenon
VersionInfoProductVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\CareerWorkspacePublic
DefaultGroupName=RoleTenon
OutputDir=..\dist
OutputBaseFilename={#OutputName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2
SolidCompression=yes
CloseApplications=yes
SetupIconFile=..\build\spec\RoleTenon.ico
UninstallDisplayIcon={app}\CareerWorkspace.exe
[Files]
Source: "..\dist\CareerWorkspace\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\RoleTenon"; Filename: "{app}\CareerWorkspace.exe"
[InstallDelete]
Type: files; Name: "{group}\Career Workspace.lnk"
Type: files; Name: "{userprograms}\Career Workspace\Career Workspace.lnk"
[Run]
Filename: "{app}\CareerWorkspace.exe"; Description: "Open RoleTenon"; Flags: nowait postinstall skipifsilent

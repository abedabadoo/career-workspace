#ifndef AppVersion
  #define AppVersion "0.0.8"
#endif
#ifndef OutputName
  #define OutputName "CareerWorkspace-setup"
#endif
#ifndef AppNumericVersion
  #define AppNumericVersion "0.0.8"
#endif
[Setup]
AppId={{69F579AC-249D-47FC-86B9-CEAE8C881E66}
AppName=Career Workspace
AppVersion={#AppVersion}
VersionInfoVersion={#AppNumericVersion}
VersionInfoProductName=Career Workspace
VersionInfoProductVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\CareerWorkspacePublic
DefaultGroupName=Career Workspace
OutputDir=..\dist
OutputBaseFilename={#OutputName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2
SolidCompression=yes
CloseApplications=yes
UninstallDisplayIcon={app}\CareerWorkspace.exe
[Files]
Source: "..\dist\CareerWorkspace\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\Career Workspace"; Filename: "{app}\CareerWorkspace.exe"
[Run]
Filename: "{app}\CareerWorkspace.exe"; Description: "Open Career Workspace"; Flags: nowait postinstall skipifsilent

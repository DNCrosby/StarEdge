; The Windows installer: one Setup.exe with StarEdge in it, and OCR to tick.
; Compile it through installer.py, which writes files.iss (what goes where).
; Installs for the current user, without administrator rights.
#define Url "https://github.com/DNCrosby/StarEdge"

[Setup]
AppId={{7D0C4E1B-5B0E-4E1C-9A53-2F6B8C1E57A4}
AppName=StarEdge
AppVersion={#Version}
AppPublisher=StarEdge
AppPublisherURL={#Url}
AppSupportURL={#Url}/issues
VersionInfoVersion={#Version}
DefaultDirName={autopf}\StarEdge
DefaultGroupName=StarEdge
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
SetupIconFile={#Icon}
UninstallDisplayIcon={app}\StarEdge.exe
OutputDir={#Out}
OutputBaseFilename={#Name}
Compression=lzma2/max
SolidCompression=yes
; an update closes the StarEdge that's running first
CloseApplications=force
RestartApplications=no

[Types]
Name: "full"; Description: "StarEdge with screen reading (OCR)"
Name: "compact"; Description: "StarEdge without screen reading"
Name: "custom"; Description: "Choose"; Flags: iscustom

[Components]
Name: "main"; Description: "StarEdge"; Types: full compact custom; Flags: fixed
Name: "ocr"; Description: "Screen reading (OCR): scan signatures, mining readout, player counts, contract payouts"; Types: full

[Tasks]
Name: "desktop"; Description: "Shortcut on the desktop"; Flags: unchecked
Name: "startup"; Description: "Start StarEdge with Windows, in the tray"; Flags: unchecked

[InstallDelete]
; the last version's libraries, and OCR's when it's no longer ticked
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\licenses"
Type: files; Name: "{autodesktop}\StarEdge.lnk"; Tasks: not desktop
Type: files; Name: "{userstartup}\StarEdge.lnk"; Tasks: not startup

#include Files

[Icons]
Name: "{autoprograms}\StarEdge"; Filename: "{app}\StarEdge.exe"
Name: "{autodesktop}\StarEdge"; Filename: "{app}\StarEdge.exe"; Tasks: desktop
Name: "{userstartup}\StarEdge"; Filename: "{app}\StarEdge.exe"; Parameters: "--hidden"; Tasks: startup

[Run]
; ticked now and not last time: switch it on in StarEdge's options as well
Filename: "{app}\StarEdge.exe"; Parameters: "set ocr on"; Components: ocr; Check: OcrIsNew; StatusMsg: "Turning on screen reading..."
Filename: "{app}\StarEdge.exe"; Description: "Start StarEdge"; Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM StarEdge.exe"; Flags: runhidden; RunOnceId: "stop"

[Code]
var
  HadOcr: Boolean;

function InitializeSetup: Boolean;
begin
  HadOcr := GetPreviousData('ocr', 'no') = 'yes';
  Result := True;
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  if WizardIsComponentSelected('ocr') then
    SetPreviousData(PreviousDataKey, 'ocr', 'yes')
  else
    SetPreviousData(PreviousDataKey, 'ocr', 'no');
end;

function OcrIsNew: Boolean;
begin
  Result := not HadOcr;
end;

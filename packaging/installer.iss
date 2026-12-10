; Inno Setup 6 script for Client Assistant.   Build with packaging\build.ps1
; Consent (brief Phase 6 and section 14):
;   - The consent text (docs\CONSENT.md) is shown and must be accepted before anything is installed.
;   - Silent installs are refused, because they would skip the consent page.
;   - The acceptance, time and version are written to consent.json. The app refuses to run without
;     it and writes it to each user's audit log on their first start.

#define AppName "Client Assistant"
#define AppVersion "0.1.0"
#define AppExe "ClientAssistant.exe"

[Setup]
AppId={{6B0E3B1E-4C1D-4F6A-9C64-0C1A57A11A51}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Client Assistant project
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
; Admin install: the allowlist in {app}\config cannot then be changed from the client's account.
PrivilegesRequired=admin
LicenseFile=..\docs\CONSENT.md
OutputDir=output
OutputBaseFilename=ClientAssistant-Setup-{#AppVersion}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
SetupIconFile=ClientAssistant.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
CloseApplications=yes
VersionInfoVersion={#AppVersion}
; ---- Code signing placeholder (see README "Signing"). Never sign a release with a test certificate.
; SignTool=ownersign $f
; SignedUninstaller=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
LicenseLabel3=Please read what Client Assistant can and cannot do, what it records and how to stop it. You must accept to continue.
LicenseAccepted=I &accept. I own this computer or have the owner's permission.
LicenseNotAccepted=I do &not accept

[Tasks]
Name: "startlogin"; Description: "Start Client Assistant when I sign in"; Flags: unchecked

[Dirs]
; Models are shared by all users and downloaded on first run, so users may write here.
Name: "{commonappdata}\ClientAssistant\models"; Permissions: users-modify

[Files]
Source: "..\dist\ClientAssistant\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; A "models" folder next to the setup program is copied, so no download is needed (offline install).
Source: "{src}\models\*"; DestDir: "{commonappdata}\ClientAssistant\models"; Flags: external recursesubdirs createallsubdirs skipifsourcedoesntexist

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"

[Run]
Filename: "{app}\{#AppExe}"; Description: "Start {#AppName} now"; Flags: postinstall nowait skipifsilent runasoriginaluser

[UninstallDelete]
Type: files; Name: "{commonappdata}\ClientAssistant\consent.json"

[Code]
function InitializeSetup(): Boolean;
begin
  Result := not WizardSilent;
  if not Result then
    Log('Refused: a silent install would skip the consent step.');
end;

function JsonBool(Value: Boolean): String;
begin
  if Value then Result := 'true' else Result := 'false';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Record_: String;
begin
  if CurStep = ssPostInstall then
  begin
    Record_ := '{"accepted": true, ' +
      '"time": "' + GetDateTimeString('yyyy-mm-dd"T"hh:nn:ss', '-', ':') + '", ' +
      '"time_zone": "local", ' +
      '"version": "{#AppVersion}", ' +
      '"start_with_login": ' + JsonBool(WizardIsTaskSelected('startlogin')) + '}';
    ForceDirectories(ExpandConstant('{commonappdata}\ClientAssistant'));
    if not SaveStringToFile(ExpandConstant('{commonappdata}\ClientAssistant\consent.json'), Record_, False) then
      RaiseException('Could not record consent.');
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'ClientAssistant');
    if SuppressibleMsgBox('Also delete the activity log (audit) and settings for this user?' + #13#10 +
        'Choose No to keep them.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
      DelTree(ExpandConstant('{localappdata}\ClientAssistant'), True, True, True);
    if SuppressibleMsgBox('Also delete the downloaded voice and language models (about 1.5 GB)?' + #13#10 +
        'Choose No to keep them.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
      DelTree(ExpandConstant('{commonappdata}\ClientAssistant\models'), True, True, True);
  end;
end;

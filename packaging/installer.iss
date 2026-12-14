#ifndef Payload
  #error Payload directory must be specified
#endif
#ifndef Output
  #error Output directory must be specified
#endif
#include "vendor_hash.iss"

[Setup]
AppId={{7E53C144-BC6A-4A78-B163-9B791AC4A7A0}
AppName=Blackwhale RVCv2 Client
AppVersion=3.1.3
AppPublisher=Studio Blackwhale
AppCopyright=© 2026 Studio Blackwhale · MIT-licensed code
DefaultDirName={autopf}\Blackwhale RVCv2 Client
DefaultGroupName=Blackwhale RVCv2 Client
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#Output}
OutputBaseFilename=Blackwhale-RVCv2-Client-3.1.3-Setup
SetupIconFile={#Payload}\rvc_ui_layout_prototype\app_icon_outlined.ico
UninstallDisplayIcon={app}\BlackwhaleRVC.exe
VersionInfoDescription=Blackwhale RVCv2 Client Setup
VersionInfoProductName=Blackwhale RVCv2 Client
VersionInfoVersion=3.1.3.0
Compression=lzma2/fast
SolidCompression=yes
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=8
LZMADictionarySize=32768
WizardStyle=modern
WizardSizePercent=110
LicenseFile={#Payload}\COPYRIGHT-NOTICE.txt
CloseApplications=no
RestartApplications=no
AppMutex=BlackwhaleRVCv2Client
Uninstallable=yes
DisableDirPage=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"

[CustomMessages]
english.VirtualAudio=Virtual audio
english.CableTask=Set up VB-CABLE (install only if missing, use Blackwhale device display names)
english.AliasTask=Change device display names
english.DesktopTask=Create a desktop shortcut
english.OpenClient=Open Blackwhale RVCv2 Client
korean.VirtualAudio=가상 오디오
korean.CableTask=VB-CABLE 설정 (없을 때만 설치하고 장치 표시 이름을 Blackwhale로 변경)
korean.AliasTask=장치 표시명 변경
korean.DesktopTask=바탕 화면에 바로가기 만들기
korean.OpenClient=Blackwhale RVCv2 Client 실행
japanese.VirtualAudio=仮想オーディオ
japanese.CableTask=VB-CABLE を設定（未インストールの場合のみインストールし、デバイスの表示名を Blackwhale に変更）
japanese.AliasTask=デバイスの表示名を変更
japanese.DesktopTask=デスクトップにショートカットを作成
japanese.OpenClient=Blackwhale RVCv2 Client を起動

[Tasks]
Name: "vbcable"; Description: "{cm:CableTask}"; GroupDescription: "{cm:VirtualAudio}"
Name: "cablealias"; Description: "{cm:AliasTask}"; GroupDescription: "{cm:VirtualAudio}"
Name: "desktopicon"; Description: "{cm:DesktopTask}"; Flags: unchecked

[Files]
#ifdef UninstallUI
Source: "{#UninstallUI}"; DestDir: "{app}"; DestName: "Uninstall.exe"; Flags: ignoreversion
#endif
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "__pycache__\*,*.pyc,\.env,\configs"
Source: "{#Payload}\configs\*"; DestDir: "{app}\configs"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "*.json,__pycache__\*,*.pyc"
Source: "{#Payload}\.env"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "{#Payload}\configs\*.json"; DestDir: "{app}\configs"; Flags: onlyifdoesntexist uninsneveruninstall recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Blackwhale RVCv2 Client"; Filename: "{app}\BlackwhaleRVC.exe"; WorkingDir: "{app}"; IconFilename: "{app}\rvc_ui_layout_prototype\app_icon_outlined.ico"; AppUserModelID: "NewRVCv2.RealtimeClient.Custom"
Name: "{autodesktop}\Blackwhale RVCv2 Client"; Filename: "{app}\BlackwhaleRVC.exe"; WorkingDir: "{app}"; IconFilename: "{app}\rvc_ui_layout_prototype\app_icon_outlined.ico"; AppUserModelID: "NewRVCv2.RealtimeClient.Custom"; Tasks: desktopicon

[Run]
Filename: "{app}\BlackwhaleRVC.exe"; Description: "{cm:OpenClient}"; Flags: nowait postinstall skipifsilent; Check: CanLaunch

[UninstallDelete]
Type: files; Name: "{app}\audio-setup-pending"
Type: files; Name: "{app}\user-data-location.txt"
Type: files; Name: "{app}\install-language.json"
Type: files; Name: "{app}\uninstall-engine.txt"

[Code]
var
  DriverRestart: Boolean;
  AudioProblem: Boolean;
  ReportPath: String;
  DefaultsPath: String;
  CleanUserData: Boolean;
  CancelEvent: LongWord;
  ProgressWindow: LongWord;

function OpenEvent(Access: LongWord; Inherit: Boolean; Name: String): LongWord;
  external 'OpenEventW@kernel32.dll stdcall';
function WaitForSingleObject(Handle: LongWord; Milliseconds: LongWord): LongWord;
  external 'WaitForSingleObject@kernel32.dll stdcall';
function CloseHandle(Handle: LongWord): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';
function PostMessage(Window: LongWord; Msg: LongWord; WParam, LParam: LongWord): Boolean;
  external 'PostMessageW@user32.dll stdcall';
function SetWindowPos(Window, InsertAfter: LongWord; X, Y, Width, Height: Integer; Flags: LongWord): Boolean;
  external 'SetWindowPos@user32.dll stdcall';
function GetWindowLong(Window: LongWord; Index: Integer): Longint;
  external 'GetWindowLongW@user32.dll stdcall';
function SetWindowLong(Window: LongWord; Index: Integer; Value: Longint): Longint;
  external 'SetWindowLongW@user32.dll stdcall';

function ManagedSetup: Boolean;
begin
  Result := ExpandConstant('{param:MANAGED|0}') = '1';
end;

procedure InitializeWizard;
var EventName: String;
begin
  WizardForm.Caption := 'Blackwhale RVCv2 Client v.3.1.3';
  WizardForm.NextButton.Default := False;
  WizardForm.BackButton.Default := False;
  WizardForm.CancelButton.Default := False;
  if ManagedSetup then begin
    // No activation or extra taskbar item, including cooperative cancellation.
    SetWindowLong(WizardForm.Handle, -20, GetWindowLong(WizardForm.Handle, -20) or $08000080);
    EventName := ExpandConstant('{param:CANCELEVENT|}');
    if Pos('Global\BlackwhaleSetupCancel-', EventName) = 1 then
      CancelEvent := OpenEvent($00100000, False, EventName);
    Log('Managed cancellation event handle: ' + IntToStr(CancelEvent));
    ProgressWindow := StrToIntDef(ExpandConstant('{param:PROGRESSHWND|0}'), 0);
  end;
end;

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  if ManagedSetup then begin
    Cancel := True;
    Confirm := False;
  end;
end;

procedure CurInstallProgressChanged(CurProgress, MaxProgress: Integer);
begin
  if ProgressWindow <> 0 then PostMessage(ProgressWindow, $8029, CurProgress, MaxProgress);
  if (CancelEvent <> 0) and (WaitForSingleObject(CancelEvent, 0) = 0) then
  begin
    Log('Managed cancellation requested; rolling back.');
    // Inno's normal rollback handler requires a visible/enabled wizard even
    // in silent mode. Expose it only off-screen, without activation, for the
    // synchronous handler call. Never kill the engine or delete installed data.
    SetWindowPos(WizardForm.Handle, 0, -32000, -32000, 0, 0, $0015);
    WizardForm.Visible := True;
    WizardForm.CancelButton.OnClick(WizardForm.CancelButton);
    WizardForm.Visible := False;
  end;
end;

procedure DeinitializeSetup;
begin
  if CancelEvent <> 0 then CloseHandle(CancelEvent);
end;

function Helper(Action: String; Extra: String): Integer;
var ResultCode: Integer; Args: String;
begin
  Args := '-B "' + ExpandConstant('{app}\tools\cable_setup.py') + '" ' + Action +
    ' --report "' + ReportPath + '" ' + Extra;
  if not Exec(ExpandConstant('{app}\BlackwhaleRVC.exe'), Args, ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Result := -1
  else
    Result := ResultCode;
end;

procedure PendingAudio(MessageText: String);
begin
  AudioProblem := True;
  SaveStringToFile(ExpandConstant('{app}\audio-setup-pending'), 'pending', False);
  Log(MessageText);
  if not WizardSilent then
    MsgBox(MessageText + #13#10 + 'The client is installed. Driver detection will be checked once on the next launch. See details below.' + #13#10 + 'Details: ' + ReportPath, mbInformation, MB_OK);
end;

procedure ConfigureAudio;
var Code: Integer; Installer: String; ResultCode: Integer; Details: AnsiString;
begin
  DeleteFile(ExpandConstant('{app}\audio-setup-pending'));
  if not WizardIsTaskSelected('vbcable') and not WizardIsTaskSelected('cablealias') then begin
    // An explicit opt-out also cancels a previous incomplete automatic retry.
    DeleteFile(ExpandConstant('{app}\audio-setup-pending'));
    Exit;
  end;
  ForceDirectories(ExpandConstant('{localappdata}\NewRVCv2 Realtime Client\logs'));
  ReportPath := ExpandConstant('{localappdata}\NewRVCv2 Realtime Client\logs\audio-setup.json');
  DefaultsPath := ExpandConstant('{app}\audio-defaults-before-install.json');
  Code := Helper('inspect', '');
  if (Code <> 0) and (Code <> 10) then begin
    PendingAudio('Audio device detection failed. No driver was installed or removed.');
    Exit;
  end;
  if Code = 10 then begin
    if not WizardIsTaskSelected('vbcable') then begin
      PendingAudio('VB-CABLE is not installed. No display names were changed.');
      Exit;
    end;
    Installer := ExpandConstant('{app}\vendor\VB-CABLE\VBCABLE_Setup_x64.exe');
    if CompareText(GetSHA256OfFile(Installer), '{#CableSetupSHA256}') <> 0 then begin
      PendingAudio('VB-CABLE installer verification failed. No driver was installed.');
      Exit;
    end;
    if Helper('save-defaults', '--defaults "' + DefaultsPath + '"') <> 0 then begin
      PendingAudio('Could not preserve the current Windows default audio devices. No driver was installed.');
      Exit;
    end;
    // Driver elevation is separate; the client and settings remain in the original user's context.
    if not ShellExec('runas', Installer, '-i -h', ExtractFileDir(Installer), SW_HIDE, ewWaitUntilTerminated, ResultCode) then begin
      DeleteFile(DefaultsPath);
      PendingAudio('VB-CABLE installation was cancelled or could not start.');
      Exit;
    end;
    Log('VB-CABLE vendor installer exit code: ' + IntToStr(ResultCode));
    DriverRestart := True;
    // Do not trust exit status alone and never retry by uninstalling an existing cable.
    Code := Helper('inspect', '');
    if Helper('restore-defaults', '--defaults "' + DefaultsPath + '"') <> 0 then
      Log('Default device restoration is pending; the original snapshot is retained.');
    if Code <> 0 then begin
      PendingAudio('VB-CABLE is not ready. Restart Windows and launch the client to retry detection.');
      Exit;
    end;
  end;
  if FileExists(DefaultsPath) then begin
    if Helper('restore-defaults', '--defaults "' + DefaultsPath + '"') <> 0 then begin
      PendingAudio('Windows default audio device restoration is incomplete. The original snapshot has been retained.');
      Exit;
    end;
  end;
  if Helper('verify', '') <> 0 then begin
    PendingAudio('VB-CABLE 장치가 준비되지 않았습니다. 새 드라이버 설치 후에는 재부팅하고, 기존 장치는 Windows 소리 설정에서 활성화 여부를 확인하세요.');
    Exit;
  end;
  if WizardIsTaskSelected('cablealias') and (Helper('alias', '') <> 0) then begin
    // Optional branding failure does not mean the driver installation failed.
    DeleteFile(ExpandConstant('{app}\audio-setup-pending'));
    Log('Optional audio naming did not complete. See ' + ReportPath);
    LoadStringFromFile(ReportPath, Details);
    if not WizardSilent then
      MsgBox('VB-CABLE 장치 이름 설정을 완료하지 못했습니다. 드라이버 설치 실패와는 별개입니다.' + #13#10 +
        '기존 CABLE 이름으로 사용할 수 있습니다. 관리자 승인을 취소했다면 이름은 변경하지 않습니다.' + #13#10 +
        '상세 원인: ' + UTF8Decode(Details) + #13#10 + ReportPath, mbInformation, MB_OK);
    Exit;
  end;
  if DriverRestart then
    SaveStringToFile(ExpandConstant('{app}\audio-setup-pending'), 'pending', False)
  else begin
    DeleteFile(ExpandConstant('{app}\audio-setup-pending'));
    DeleteFile(DefaultsPath);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var Language: String;
begin
#ifdef UninstallUI
  if CurStep = ssDone then begin
    // Inno has finished writing its uninstall registration by this point.
    // QuietUninstallString remains the original unattended engine command.
    SaveStringToFile(ExpandConstant('{app}\uninstall-engine.txt'),
      ExtractFileName(ExpandConstant('{uninstallexe}')), False);
    RegWriteStringValue(HKA,
      ExpandConstant('Software\Microsoft\Windows\CurrentVersion\Uninstall\{#SetupSetting("AppId")}_is1'),
      'UninstallString', '"' + ExpandConstant('{app}\Uninstall.exe') + '"');
  end;
#endif
  if CurStep = ssPostInstall then begin
    Language := ExpandConstant('{param:CLIENTLANG|en_US}');
    if (Language <> 'en_US') and (Language <> 'ko_KR') and (Language <> 'ja_JP') and
       (Language <> 'zh_CN') and (Language <> 'zh_TW') then Language := 'en_US';
    SaveStringToFile(ExpandConstant('{app}\install-language.json'),
      '{"language":"' + Language + '"}', False);
    if not IsAdminInstallMode then
      SaveStringToFile(ExpandConstant('{app}\user-data-location.txt'),
        UTF8Encode(ExpandConstant('{localappdata}\NewRVCv2 Realtime Client')), False)
    else
      DeleteFile(ExpandConstant('{app}\user-data-location.txt'));
    // Managed setup applies audio/user preferences in the original user process.
    if not ManagedSetup then ConfigureAudio;
  end;
end;

function NeedRestart(): Boolean;
begin
  Result := DriverRestart;
end;

function CanLaunch(): Boolean;
begin
  Result := not DriverRestart and not AudioProblem;
end;

function InitializeUninstall(): Boolean;
var Form: TSetupForm; Check: TNewCheckBox; Info: TNewStaticText; Proceed, Cancel: TNewButton; I: Integer;
begin
  Result := True;
  CleanUserData := False;
  if UninstallSilent then begin
    for I := 1 to ParamCount do
      if CompareText(ParamStr(I), '/CLEANUSERDATA') = 0 then CleanUserData := True;
    Exit;
  end;
  Form := CreateCustomForm(ScaleX(500), ScaleY(175), False, False);
  try
    Form.Caption := 'Blackwhale RVCv2 제거';
    Info := TNewStaticText.Create(Form);
    Info.Parent := Form;
    Info.SetBounds(ScaleX(16), ScaleY(16), ScaleX(468), ScaleY(50));
    Info.AutoSize := False;
    Info.WordWrap := True;
    Info.Caption := '프로그램을 제거합니다. VB-CABLE 드라이버와 사용자 모델·녹음 파일은 유지합니다.';
    Check := TNewCheckBox.Create(Form);
    Check.Parent := Form;
    Check.SetBounds(ScaleX(16), ScaleY(72), ScaleX(468), ScaleY(28));
    Check.Caption := '설정·프리셋·로그·캐시·복구 기록도 삭제';
    Check.Checked := not IsAdminInstallMode;
    Proceed := TNewButton.Create(Form);
    Proceed.Parent := Form;
    Proceed.SetBounds(ScaleX(288), ScaleY(124), ScaleX(90), ScaleY(28));
    Proceed.Caption := '계속';
    Proceed.ModalResult := mrOk;
    Proceed.Default := False;
    Cancel := TNewButton.Create(Form);
    Cancel.Parent := Form;
    Cancel.SetBounds(ScaleX(390), ScaleY(124), ScaleX(90), ScaleY(28));
    Cancel.Caption := '취소';
    Cancel.ModalResult := mrCancel;
    Cancel.Cancel := True;
    Result := Form.ShowModal = mrOk;
    CleanUserData := Result and Check.Checked;
  finally
    Form.Free;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var Code: Integer; DataPath: AnsiString; Args: String;
begin
  if (CurUninstallStep = usUninstall) and CleanUserData then begin
    if not LoadStringFromFile(ExpandConstant('{app}\user-data-location.txt'), DataPath) then
      DataPath := UTF8Encode(ExpandConstant('{localappdata}\NewRVCv2 Realtime Client'));
    Args := '-B "' + ExpandConstant('{app}\tools\clean_uninstall.py') +
      '" --root "' + ExpandConstant('{app}') + '" --data "' + Trim(UTF8Decode(DataPath)) + '"';
    if not Exec(ExpandConstant('{app}\BlackwhaleRVC.exe'), Args, ExpandConstant('{app}'),
      SW_HIDE, ewWaitUntilTerminated, Code) then
      RaiseException('설정 정리를 시작하지 못했습니다. 제거를 중단합니다.');
    if Code <> 0 then
      RaiseException('설정 정리를 완료하지 못했습니다. 실행 중인 RVC와 파일 접근 권한을 확인하세요. 정리 항목을 해제하면 프로그램만 제거할 수 있습니다.');
  end;
end;

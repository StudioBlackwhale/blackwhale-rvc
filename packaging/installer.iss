#ifndef Payload
  #error Payload directory must be specified
#endif
#ifndef Output
  #error Output directory must be specified
#endif
#ifdef AutoUpgrade
  #ifndef UpgradeInputs
    #error AutoUpgrade requires the verified previous and current manifests
  #endif
#endif
#include "vendor_hash.iss"

[Setup]
AppId={{7E53C144-BC6A-4A78-B163-9B791AC4A7A0}
AppName=Blackwhale RVCv2 Client
AppVersion=4.0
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
OutputBaseFilename=Blackwhale-RVCv2-Client-4.0-Setup
SetupIconFile={#Payload}\rvc_ui_layout_prototype\app_icon_outlined.ico
UninstallDisplayIcon={app}\BlackwhaleRVC.exe
VersionInfoDescription=Blackwhale RVCv2 Client Setup
VersionInfoProductName=Blackwhale RVCv2 Client
VersionInfoVersion=4.0.0.0
#ifdef SingleSlice
DiskSpanning=yes
DiskSliceSize=max
#endif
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
SetupMutex=Global\BlackwhaleRVCv2Setup-4.0
Uninstallable=yes
DisableDirPage=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"

[CustomMessages]
english.ExistingInstall=Setup cannot safely use this folder. Check the installed version, location and installation scope.
korean.ExistingInstall=기존 설치를 덮어쓸 수 없습니다. 기존 파일은 보존하고 설치 버전과 폴더를 확인하세요.
japanese.ExistingInstall=既存のインストールは上書きできません。バージョンとフォルダーを確認してください。
#ifdef AutoUpgrade
english.UpgradeLabel=Update 3.1.3 to 4.0
korean.UpgradeLabel=3.1.3에서 4.0으로 업데이트
japanese.UpgradeLabel=3.1.3 から 4.0 に更新
english.InstalledVersion=Version 4.0 is already registered. Setup will not overwrite it.
korean.InstalledVersion=4.0이 이미 설치되어 있어 덮어쓰지 않습니다.
japanese.InstalledVersion=4.0 は既にインストールされているため上書きしません。
english.PendingDriver=Launch the existing client to finish pending audio setup before updating.
korean.PendingDriver=기존 프로그램을 실행해 보류된 오디오 설정을 마친 뒤 업데이트하세요.
japanese.PendingDriver=更新前に既存のアプリを起動し、保留中のオーディオ設定を完了してください。
english.CleanupPending=Version 4.0 is installed. Some files from the previous version could not be removed. Keep the recovery folder.
korean.CleanupPending=4.0 설치를 완료했습니다. 이전 버전의 일부 파일을 지우지 못했습니다. 복구 폴더를 보존해 주세요.
japanese.CleanupPending=4.0 をインストールしました。古いファイルの一部を削除できませんでした。復旧フォルダーを保持してください。
#endif
english.UninstallBlocked=Remove the Chatterbox add-on first. If an update was interrupted, rerun the same installer to finish recovery before removing the client.
korean.UninstallBlocked=Chatterbox 추가팩을 먼저 제거하세요. 업데이트가 중단됐다면 같은 설치 파일로 복구를 마친 뒤 본체를 제거하세요.
japanese.UninstallBlocked=Chatterbox アドオンを先に削除してください。更新が中断された場合は同じインストーラーで復旧後に削除してください。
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
#ifdef UpgradeInputs
  #include UpgradeInputs + "\files.iss"
#endif
#ifdef UninstallUI
Source: "{#UninstallUI}"; DestDir: "{app}"; DestName: "Uninstall.exe"; Flags: ignoreversion
#endif
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "__pycache__\*,*.pyc,\.env,\configs"
Source: "{#Payload}\configs\*"; DestDir: "{app}\configs"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "*.json,__pycache__\*,*.pyc"
Source: "{#Payload}\.env"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "{#Payload}\configs\*.json"; DestDir: "{app}\configs"; Flags: onlyifdoesntexist uninsneveruninstall recursesubdirs createallsubdirs

#ifdef UpgradeInputs
; Last file acts as a barrier before native shortcut and registry writes.
Source: "{#UpgradeInputs}\python314._pth"; DestDir: "{tmp}"; DestName: "bw-files-complete"; Flags: ignoreversion deleteafterinstall; AfterInstall: VerifyMigration
#endif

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
#ifdef UpgradeInputs
  MigrationRoot: String;
  MigrationActive, MigrationVerified, MigrationFailed, NativeInstallFinished: Boolean;
#ifdef AutoUpgrade
  CleanupPending, ShowUpgrade: Boolean;
  ReinstallRoot: String;
#endif
#endif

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

#ifdef AutoUpgrade
function PathAttributes(Name: String): LongWord;
  external 'GetFileAttributesW@kernel32.dll stdcall';

function SafeRegisteredFolder(const Folder: String): Boolean;
var Current, Parent: String; Attributes: LongWord;
begin
  Result := False;
  if (Length(Folder) <= 3) or (Copy(Folder, 2, 2) <> ':\') or
     (Pos('"', Folder) > 0) or (CompareText(ExpandFileName(Folder), Folder) <> 0) then Exit;
  Current := Folder;
  while Length(Current) > 3 do begin
    Attributes := PathAttributes(Current);
    // Invalid attributes, non-directories and reparse points all fail closed.
    if (Attributes and $410) <> $10 then Exit;
    Parent := ExtractFileDir(Current);
    if Length(Parent) >= Length(Current) then Exit;
    Current := Parent;
  end;
  Result := True;
end;

function OtherScopePresent(const Key: String): Boolean;
begin
  if IsAdminInstallMode then Result := RegKeyExists(HKCU, Key)
  else Result := RegKeyExists(HKLM, Key);
end;

function RegisteredUpgrade(const Folder, ExpectedVersion: String): Boolean;
var Key, Registered, Version: String;
begin
  Result := False;
  Key := ExpandConstant('Software\Microsoft\Windows\CurrentVersion\Uninstall\{#SetupSetting("AppId")}_is1');
  // In all-users mode use only the machine record, never a per-user destination.
  if OtherScopePresent(Key) then Exit;
  if not RegQueryStringValue(HKA, Key, 'DisplayVersion', Version) then Exit;
  if not RegQueryStringValue(HKA, Key, 'InstallLocation', Registered) then Exit;
  if (Version <> ExpectedVersion) or
     (CompareText(RemoveBackslashUnlessRoot(Registered), Folder) <> 0) then Exit;
  Result := SafeRegisteredFolder(Folder);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := ShowUpgrade and ((PageID = wpSelectDir) or (PageID = wpSelectTasks));
end;
#endif

procedure InitializeWizard;
var EventName: String;
begin
  WizardForm.Caption := 'Blackwhale RVCv2 Client v.4.0';
#ifdef AutoUpgrade
  ShowUpgrade := RegisteredUpgrade(RemoveBackslashUnlessRoot(WizardForm.DirEdit.Text), '3.1.3');
  if ShowUpgrade then begin
    WizardForm.Caption := 'Blackwhale RVCv2 Client - ' + CustomMessage('UpgradeLabel');
    WizardForm.DirEdit.ReadOnly := True;
  end;
#endif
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
  if ManagedSetup
#ifdef UpgradeInputs
    or MigrationFailed
#endif
  then begin
    Cancel := True;
    Confirm := False;
  end;
end;

procedure CancelInstallation;
begin
    // Inno's normal rollback handler requires a visible/enabled wizard even
    // in silent mode. Expose it only off-screen, without activation, for the
    // synchronous handler call. Never kill the engine or delete installed data.
    SetWindowPos(WizardForm.Handle, 0, -32000, -32000, 0, 0, $0015);
    WizardForm.Visible := True;
    WizardForm.CancelButton.OnClick(WizardForm.CancelButton);
    WizardForm.Visible := False;
end;

procedure CurInstallProgressChanged(CurProgress, MaxProgress: Integer);
begin
  if ProgressWindow <> 0 then PostMessage(ProgressWindow, $8029, CurProgress, MaxProgress);
  if (CancelEvent <> 0) and (WaitForSingleObject(CancelEvent, 0) = 0) then
  begin
    Log('Managed cancellation requested. Rolling back.');
    CancelInstallation;
  end;
end;

function HasOnlySettings(const Folder, Section: String): Boolean;
var F: TFindRec; Name: String;
begin
  // Inno preserves .env and JSON in configs, including v1, v2 and inuse.
  // Reinstalling after removal must not require users to delete those files.
  Result := False;
  if not FindFirst(AddBackslash(Folder) + '*', F) then Exit;
  try
    repeat
      Name := Lowercase(F.Name);
      if (Name <> '.') and (Name <> '..') then begin
        if (F.Attributes and $400) <> 0 then Exit;
        if (F.Attributes and $10) <> 0 then begin
          if Section = '' then begin
            if Name <> 'configs' then Exit;
          end else if (Section = 'configs') or (Section = 'inuse') then begin
            if (Name <> 'v1') and (Name <> 'v2') and
               not ((Section = 'configs') and (Name = 'inuse')) then Exit;
          end else Exit;
          if not HasOnlySettings(AddBackslash(Folder) + F.Name, Name) then Exit;
        end else if Section = '' then begin
          if Name <> '.env' then Exit;
        end else if ExtractFileExt(Name) <> '.json' then Exit;
      end;
    until not FindNext(F);
  finally
    FindClose(F);
  end;
  Result := True;
end;

function IsFreshTarget(const Folder: String): Boolean;
begin
  Result := False;
  if FileExists(Folder) then Exit;
  if not DirExists(Folder) then begin Result := True; Exit; end;
#ifdef AutoUpgrade
  if not SafeRegisteredFolder(Folder) then Exit;
#endif
  Result := HasOnlySettings(Folder, '');
end;

#ifdef UpgradeInputs
#ifndef AutoUpgrade
function IsSmokeRoot(const Folder, ExpectedVersion: String): Boolean;
var Key, Registered, Version, Token: String; Marker: AnsiString; I: Integer;
begin
  Result := False;
  if IsAdminInstallMode or not WizardSilent or ManagedSetup then Exit;
  if ExpandConstant('{param:BWUPGRADETRIAL|0}') <> '1' then Exit;
  if CompareText(ExtractFileName(Folder), 'upgrade-smoke') <> 0 then Exit;
  Token := ExpandConstant('{param:BWSMOKETOKEN|}');
  if Length(Token) <> 32 then Exit;
  for I := 1 to 32 do
    if Pos(Token[I], '0123456789abcdef') = 0 then Exit;
  if not LoadStringFromFile(Folder + '.smoke-token', Marker) then Exit;
  if String(Marker) <> Token then Exit;
  Key := ExpandConstant('Software\Microsoft\Windows\CurrentVersion\Uninstall\{#SetupSetting("AppId")}_is1');
  if not RegQueryStringValue(HKCU, Key, 'InstallLocation', Registered) then Exit;
  if not RegQueryStringValue(HKCU, Key, 'DisplayVersion', Version) then Exit;
  Result := (Version = ExpectedVersion) and
    (CompareText(RemoveBackslashUnlessRoot(Registered), Folder) = 0);
end;
#endif

function MigrationRegistration(const ExpectedVersion: String): Boolean;
begin
#ifdef AutoUpgrade
  Result := RegisteredUpgrade(MigrationRoot, ExpectedVersion);
#else
  Result := IsSmokeRoot(MigrationRoot, ExpectedVersion);
#endif
end;
#endif

#ifdef AutoUpgrade
procedure ResumeRegisteredUpgrade(const Folder: String); forward;
#endif

function PrepareToInstall(var NeedsRestart: Boolean): String;
var Key, Folder: String;
begin
  Result := CustomMessage('ExistingInstall');
  Key := ExpandConstant('Software\Microsoft\Windows\CurrentVersion\Uninstall\{#SetupSetting("AppId")}_is1');
  Folder := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
#ifdef UpgradeInputs
  MigrationRoot := '';
#ifdef AutoUpgrade
  ReinstallRoot := '';
  // The wrapper can require a specific action. Recheck the registration in
  // the engine after elevation and again immediately before moving old files.
  if OtherScopePresent(Key) then Exit;
  if ExpandConstant('{param:BWUPGRADETRIAL|0}') <> '0' then Exit;
  if (ExpandConstant('{param:BWUPDATE|auto}') <> 'auto') and
     (ExpandConstant('{param:BWUPDATE|auto}') <> '1') and
     (ExpandConstant('{param:BWUPDATE|auto}') <> '0') then Exit;
#else
  if not RegKeyExists(HKA, Key) then Exit;
#endif
#else
  if ExpandConstant('{param:BWUPDATE|0}') <> '0' then Exit;
#endif
  if RegKeyExists(HKA, Key) then begin
#ifdef UpgradeInputs
#ifdef AutoUpgrade
    if RegisteredUpgrade(Folder, '4.0') then begin
      // This branch NEVER returns an empty result. Inno must not copy a payload
      // over an installed 4.0. The wrapper authenticates the separate result.
      Result := CustomMessage('InstalledVersion');
      if ManagedSetup and WizardSilent and (ExpandConstant('{param:BWUPDATE|auto}') = '1') and
         (ExpandConstant('{param:BWRESUME|0}') = '1') then ResumeRegisteredUpgrade(Folder);
      Exit;
    end;
    if ExpandConstant('{param:BWRESUME|0}') <> '0' then Exit;
    if ExpandConstant('{param:BWUPDATE|auto}') = '0' then Exit;
    if not RegisteredUpgrade(Folder, '3.1.3') then Exit;
    if FileExists(Folder + '\audio-setup-pending') then begin
      Result := CustomMessage('PendingDriver');
      Exit;
    end;
#else
    // The opt-in smoke engine stays restricted to its disposable account.
    if not IsSmokeRoot(Folder, '3.1.3') then Exit;
    if WizardIsTaskSelected('vbcable') or WizardIsTaskSelected('cablealias') then Exit;
#endif
    // A stopped move may already have relocated the old runtime and launcher.
    // The embedded helper checks the journal, both manifests and ALL old files.
#ifdef AutoUpgrade
    if not FileExists(Folder + '.upgrade-4.0\state.json') then
#endif
      if not FileExists(Folder + '\BlackwhaleRVC.exe') or
         not FileExists(Folder + '\runtime\python39.dll') or
         not FileExists(Folder + '\runtime-dml\python39.dll') then Exit;
    if FileExists(Folder + '\rvc-build.json') or
       FileExists(Folder + '\BlackwhaleRVC-Dev.exe') or DirExists(Folder + '\.git') then Exit;
    MigrationRoot := Folder;
    Log('Registered 3.1.3 installation selected for a verified in-place upgrade.');
    Result := '';
#endif
    Exit;
  end;
  // An accidental retry after a failed or interrupted migration must not be
  // treated as a clean install, even when the directory now looks empty.
#ifdef AutoUpgrade
  if ExpandConstant('{param:BWRESUME|0}') <> '0' then Exit;
  if ShowUpgrade or (ExpandConstant('{param:BWUPDATE|auto}') = '1') then Exit;
  // A prior successful update can leave a small journal after uninstallation.
  // It must be authenticated by the embedded helper even for an empty folder.
  if FileExists(Folder + '.upgrade-4.0') then Exit;
  if DirExists(Folder + '.upgrade-4.0') then ReinstallRoot := Folder;
#else
  if DirExists(Folder + '.upgrade-4.0') then Exit;
#endif
  if ExpandConstant('{param:BWUPGRADETRIAL|0}') = '1' then Exit;
  if IsFreshTarget(Folder) then Result := '';
end;


#ifdef UpgradeInputs
function MigrationExec(const Args: String): Boolean;
var Code: Integer; HelperDir: String;
begin
  HelperDir := ExpandConstant('{tmp}\bw-migration');
  Code := -1;
  // This interpreter is extracted from setup, independent of the existing app.
  Result := ExecAndLogOutput(HelperDir + '\python.exe', '-I -S -B -X utf8 ' + Args,
    HelperDir, SW_HIDE, ewWaitUntilTerminated, Code, nil);
  Result := Result and (Code = 0);
  Log('Migration helper returned ' + IntToStr(Code));
end;

function MigrateAt(const Action, Folder: String): Boolean;
var Args: String;
begin
  Log('Migration phase ' + Action);
  Args := 'upgrade_migration.py ' + Action + ' --root "' +
    Folder + '" --previous-manifest previous.json --manifest current.json';
#ifdef UninstallUI
  Args := Args + ' --uninstall-sha256 {#GetSHA256OfFile(UninstallUI)}';
#endif
#ifdef AutoUpgrade
  if Action = 'prepare' then Args := Args + ' --registered-313';
#endif
  Result := MigrationExec(Args);
end;

function Migrate(const Action: String): Boolean;
begin
  Result := MigrateAt(Action, MigrationRoot);
end;

procedure ExtractMigrationHost;
begin
  if (CancelEvent <> 0) and (WaitForSingleObject(CancelEvent, 0) = 0) then Abort;
  if ExtractTemporaryFiles('{tmp}\bw-migration\*') <> {#BWUpgradeFileCount} then Abort;
end;

#ifdef AutoUpgrade
procedure ResumeRegisteredUpgrade(const Folder: String);
begin
  if not RegisteredUpgrade(Folder, '4.0') or
     not SafeRegisteredFolder(Folder + '.upgrade-4.0') or
     not FileExists(Folder + '.upgrade-4.0\state.json') then Exit;
  ExtractMigrationHost;
  if not RegisteredUpgrade(Folder, '4.0') then Exit;
  if ProgressWindow <> 0 then PostMessage(ProgressWindow, $802A, 0, 0);
  if (CancelEvent <> 0) and (WaitForSingleObject(CancelEvent, 0) = 0) then Exit;
  if MigrateAt('resume', Folder) and RegisteredUpgrade(Folder, '4.0') then Log('BW-RESUME-OK');
end;

procedure CheckFreshInstall;
var Folder, Key: String;
begin
  Folder := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  Key := ExpandConstant('Software\Microsoft\Windows\CurrentVersion\Uninstall\{#SetupSetting("AppId")}_is1');
  if RegKeyExists(HKA, Key) or OtherScopePresent(Key) then Abort;
  if ReinstallRoot <> '' then begin
    if CompareText(ReinstallRoot, Folder) <> 0 then Abort;
    if not IsFreshTarget(Folder) then Abort;
    ExtractMigrationHost;
    if not MigrateAt('verify-clean', Folder) then Abort;
    if not IsFreshTarget(Folder) then Abort;
  end else if DirExists(Folder + '.upgrade-4.0') or FileExists(Folder + '.upgrade-4.0') then Abort;
end;
#endif

procedure PrepareMigration;
begin
  if not MigrationRegistration('3.1.3') or
     (CompareText(MigrationRoot, RemoveBackslashUnlessRoot(ExpandConstant('{app}'))) <> 0) then Abort;
  ExtractMigrationHost;
  // prepare validates both manifests and all previous files before moving.
  if not Migrate('prepare') then Abort;
  MigrationActive := True;
#ifdef AutoUpgrade
  // The preflight can take time on large runtimes. Recheck just before copying.
  if not MigrationRegistration('3.1.3') then Abort;
#endif
  if (CancelEvent <> 0) and (WaitForSingleObject(CancelEvent, 0) = 0) then Abort;
end;

procedure VerifyMigration;
#ifndef AutoUpgrade
var Lines: TArrayOfString; I: Integer;
#endif
begin
  if not MigrationActive then Exit;
  Log('Verifying 4.0 files before completing the upgrade');
  MigrationVerified := MigrationExec(
    'verify_installed.py "' + MigrationRoot + '" current.json installed.json "' +
    MigrationRoot + '.upgrade-4.0\preserved.json" --previous-manifest previous.json --layout unified');
  // The smoke harness keeps the audit in its private log. Normal upgrades
  // do not copy local file names or hashes from the report into setup logs.
#ifndef AutoUpgrade
  if LoadStringsFromFile(ExpandConstant('{tmp}\bw-migration\installed.json'), Lines) then begin
    for I := 0 to GetArrayLength(Lines) - 1 do Log('BW-AUDIT ' + Lines[I]);
  end;
#endif
  // Last opportunity to cancel while Inno still owns the native rollback.
  if ProgressWindow <> 0 then PostMessage(ProgressWindow, $802A, 0, 0);
  if MigrationVerified and (CancelEvent <> 0) and
     (WaitForSingleObject(CancelEvent, 0) = 0) then begin
    Log('Managed cancellation requested. Rolling back.');
    CancelInstallation;
    Exit;
  end;
  if not MigrationVerified then begin
    MigrationFailed := True;
    // Reuse the synchronous native cancellation path while the install
    // transaction is still copying files, before icons and registration.
    Log('Verification failed. Requesting native cancellation.');
    CancelInstallation;
  end;
end;

procedure FinishMigration;
begin
  if not MigrationVerified or not MigrationActive then Exit;
  if not MigrationRegistration('4.0') then Exit;
  if not Migrate('commit') then Exit;
  // No automatic rollback is valid after this point, including cleanup errors.
  MigrationActive := False;
  MigrationFailed := False;
#ifdef AutoUpgrade
  CleanupPending := True;
  try
    if MigrationRegistration('4.0') then CleanupPending := not Migrate('cleanup');
  except
    Log('Could not finish cleaning up 3.1.3. ' + GetExceptionMessage);
  end;
  if CleanupPending then begin
    Log(CustomMessage('CleanupPending'));
    if not WizardSilent then MsgBox(CustomMessage('CleanupPending'), mbInformation, MB_OK);
  end;
#endif
end;

function GetCustomSetupExitCode: Integer;
begin
  Result := 0;
#ifdef AutoUpgrade
  if CleanupPending then Result := 32;
#endif
  if MigrationActive or MigrationFailed then Result := 31;
end;
#endif

procedure DeinitializeSetup;
begin
#ifdef UpgradeInputs
  // Inno's delete/rollback stage must finish before we restore the old tree.
  if MigrationActive then begin
    // Once Inno has completed, its registry and uninstall metadata belong to
    // 4.0. Never put 3.1.3 files under the new registration.
    if NativeInstallFinished or not MigrationRegistration('3.1.3') then
      Log('Registration no longer belongs to version 3.1.3. Retaining the transaction.')
    else if not Migrate('rollback') then
      Log('Restoration incomplete. Retain both trees for recovery.')
    else Log('BW-ROLLBACK-OK');
  end;
#endif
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
#ifdef UpgradeInputs
#ifdef AutoUpgrade
  if (CurStep = ssInstall) and (MigrationRoot = '') then CheckFreshInstall;
#endif
  if MigrationRoot <> '' then begin
    if CurStep = ssInstall then begin
      try
        PrepareMigration;
      except
        Log('Could not prepare migration. ' + GetExceptionMessage);
        Abort;
      end;
    end;
    if CurStep = ssPostInstall then begin
      NativeInstallFinished := True;
      MigrationFailed := True;
      FinishMigration;
    end;
    if (CurStep = ssDone) and MigrationActive and NativeInstallFinished and MigrationVerified then
      FinishMigration;
    if MigrationFailed then Exit;
  end;
#endif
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
#ifdef AutoUpgrade
    // Leave language, profile paths, device names and drivers unchanged.
    if MigrationRoot <> '' then Exit;
#endif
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
#ifdef UpgradeInputs
  Result := Result and not MigrationActive and not MigrationFailed;
#ifdef AutoUpgrade
  if IsAdminInstallMode and (MigrationRoot <> '') then Result := False;
#endif
#endif
end;

function AddonRegisteredAt(Scope: Integer; const Folder: String): Boolean;
var Registered, Key: String;
begin
  Key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{7DB2B20A-BF24-446B-BF80-AF368B586BA9}_is1';
  Result := RegKeyExists(Scope, Key);
  if Result and RegQueryStringValue(Scope, Key, 'InstallLocation', Registered) then
    Result := (Registered = '') or (CompareText(RemoveBackslashUnlessRoot(Registered), Folder) = 0);
end;

function RemovalBlocked: Boolean;
var Folder, Journal: String; Data: AnsiString;
begin
  Result := True;
  Folder := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  if AddonRegisteredAt(HKCU64, Folder) or AddonRegisteredAt(HKLM64, Folder) or
     DirExists(Folder + '\Blackwhale-Chatterbox-Uninstall') then Exit;
  Journal := Folder + '.upgrade-4.0';
  if FileExists(Journal) then Exit;
  if DirExists(Journal) then begin
#ifdef AutoUpgrade
    if not SafeRegisteredFolder(Journal) or
       ((PathAttributes(Journal + '\state.json') and $410) <> 0) then Exit;
#endif
    // JSON is produced by the upgrade helper (single line, sorted keys).
    if not LoadStringFromFile(Journal + '\state.json', Data) then Exit;
    if (Length(Data) > 16384) or (Pos('"phase": "committed"', String(Data)) = 0) or
       (Pos('"cleanup_complete": true', String(Data)) = 0) then Exit;
  end;
  Result := False;
end;

function InitializeUninstall(): Boolean;
var Form: TSetupForm; Check: TNewCheckBox; Info: TNewStaticText; Proceed, Cancel: TNewButton; I: Integer;
begin
  Result := True;
  CleanUserData := False;
  if RemovalBlocked then begin
    Result := False;
    if not UninstallSilent then MsgBox(CustomMessage('UninstallBlocked'), mbError, MB_OK);
    Exit;
  end;
  if UninstallSilent then begin
    for I := 1 to ParamCount do
      if CompareText(ParamStr(I), '/CLEANUSERDATA') = 0 then begin
        if IsAdminInstallMode then begin Result := False; Exit; end;
        CleanUserData := True;
      end;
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
    Check.Checked := False;
    Check.Enabled := not IsAdminInstallMode;
    if IsAdminInstallMode then Check.Caption := '전체 사용자 설치에서는 각 사용자 프로필을 보존합니다.';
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
    CleanUserData := Result and Check.Checked and not IsAdminInstallMode;
  finally
    Form.Free;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var Code: Integer; DataPath: AnsiString; Args: String;
begin
  if (CurUninstallStep = usUninstall) and RemovalBlocked then RaiseException(CustomMessage('UninstallBlocked'));
  if (CurUninstallStep = usUninstall) and CleanUserData then begin
    if IsAdminInstallMode then RaiseException('Machine-wide uninstall preserves user profiles.');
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

#ifndef Input
#error Input is required
#endif
#ifndef Payload
#error Payload is required
#endif
#ifndef Output
#error Output is required
#endif
[Setup]
AppId={{7DB2B20A-BF24-446B-BF80-AF368B586BA9}
AppName=Blackwhale RVCv2 Client - Chatterbox
AppPublisher=Studio Blackwhale
AppVersion=4.0
VersionInfoVersion=4.0.0.0
VersionInfoDescription=Blackwhale RVCv2 Client - Chatterbox Add-on
DefaultDirName={code:CoreDir}
DisableDirPage=yes
DirExistsWarning=no
UsePreviousAppDir=no
UsePreviousPrivileges=no
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
AppMutex=BlackwhaleRVCv2Client
CloseApplications=no
RestartApplications=no
Uninstallable=yes
UninstallFilesDir={app}\Blackwhale-Chatterbox-Uninstall
UninstallDisplayName=Blackwhale RVCv2 Client - Chatterbox 4.0
SetupIconFile={#Payload}\rvc_ui_layout_prototype\app_icon_outlined.ico
LicenseFile={#Payload}\COPYRIGHT-NOTICE.txt
OutputDir={#Output}
OutputBaseFilename=Blackwhale-RVCv2-Client-4.0-Chatterbox-Setup
Compression=lzma2/fast
SolidCompression=yes
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=8
LZMADictionarySize=32768
WizardStyle=modern
ShowLanguageDialog=no
DisableWelcomePage=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"

[CustomMessages]
english.RequireCore=Install the matching Blackwhale RVCv2 Client 4.0 Core first. Check its installation folder and close the client.
korean.RequireCore=Blackwhale RVCv2 Client 4.0 본체를 먼저 설치하세요. 설치 위치와 버전을 확인하고 클라이언트를 종료하세요.
japanese.RequireCore=Blackwhale RVCv2 Client 4.0 本体を先にインストールしてください。インストール先とバージョンを確認し、本体を終了してください。
english.Conflict=Chatterbox or conflicting files are already present. The complete client already includes Chatterbox. No files will be replaced.
korean.Conflict=Chatterbox 또는 같은 위치에 다른 파일이 있습니다. 통합판은 이미 Chatterbox를 포함합니다. 기존 파일을 덮어쓰지 않습니다.
japanese.Conflict=Chatterbox または同じ場所に他のファイルがあります。統合版には Chatterbox が含まれています。既存ファイルは上書きしません。
english.Intro=This adds offline multilingual text synthesis and the Text to RVC menu to the installed 4.0 Core.%n%nClose the client before continuing. If you later remove both applications, uninstall Chatterbox first.
korean.Intro=설치된 4.0 본체에 오프라인 다국어 음성 합성과 Text to RVC 메뉴를 추가합니다.%n%n진행하기 전에 클라이언트를 종료하세요. 나중에 모두 제거할 경우 Chatterbox부터 제거하세요.
japanese.Intro=インストール済みの 4.0 本体にオフライン多言語音声合成と Text to RVC メニューを追加します。%n%n続行する前に本体を終了してください。両方を削除する場合は Chatterbox を先にアンインストールしてください。
english.Failed=Could not verify the add-on. Canceling installation.
korean.Failed=추가팩 파일 검증에 실패해 설치를 취소합니다.
japanese.Failed=追加ファイルを検証できないためインストールを中止します。
english.Cancelled=Administrator approval was not granted.
korean.Cancelled=관리자 승인이 완료되지 않았습니다.
japanese.Cancelled=管理者の承認が完了しませんでした。

english.Recovery=The Core update is still running or requires recovery. Close the client and finish the Core update before adding Chatterbox. Keep the recovery folder.
korean.Recovery=본체 업데이트가 진행 중이거나 복구가 필요합니다. 클라이언트를 종료하고 본체 업데이트를 마친 뒤 추가팩을 설치하세요. 복구 폴더는 보관하세요.
japanese.Recovery=本体の更新中または復旧が必要です。クライアントを終了し、本体の更新を完了してから追加パックを実行してください。復旧フォルダーは残してください。

[Files]
#include Input + "\files.iss"

[Code]
const
  CoreKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{7E53C144-BC6A-4A78-B163-9B791AC4A7A0}_is1';
  AddKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{7DB2B20A-BF24-446B-BF80-AF368B586BA9}_is1';
var
  Root: String;
  VerifiedCount: Integer;
  Failed: Boolean;

function Attr(Name: String): LongWord;
  external 'GetFileAttributesW@kernel32.dll stdcall';

function SafeDirectory(const Folder: String; AllowMissing: Boolean): Boolean;
var Cur, Parent: String; Bits: LongWord;
begin
  Result := False;
  if (Length(Folder) <= 3) or (Copy(Folder, 2, 2) <> ':\') or
     (Pos('"', Folder) > 0) or (Pos('/', Folder) > 0) or
     (Pos(':', Copy(Folder, 3, Length(Folder))) <> 0) or
     (CompareText(ExpandFileName(Folder), Folder) <> 0) then Exit;
  Cur := Folder;
  while Length(Cur) > 3 do begin
    if (Cur[Length(Cur)] = '.') or (Cur[Length(Cur)] = ' ') then Exit;
    Bits := Attr(Cur);
    if (Bits = $FFFFFFFF) and AllowMissing then begin
      if DirExists(Cur) or FileExists(Cur) then Exit;
    end else if (Bits and $410) <> $10 then Exit;
    Parent := ExtractFileDir(Cur);
    if Length(Parent) >= Length(Cur) then Exit;
    Cur := Parent;
  end;
  Result := (Attr(Cur) and $410) = $10;
end;

function Absent(const Path: String): Boolean;
begin
  Result := (Attr(Path) = $FFFFFFFF) and not (DirExists(Path) or FileExists(Path));
end;

function HashOK(const Folder, RelativeName, Digest: String): Boolean;
var F: String;
begin
  Result := False;
  F := Folder + '\' + RelativeName;
  if (Attr(F) and $410) <> 0 then Exit;
  if not SafeDirectory(ExtractFileDir(F), False) then Exit;
  try
    Result := CompareText(GetSHA256OfFile(F), Digest) = 0;
  except
    Result := False;
  end;
end;

function UpgradeSettled(const Folder: String): Boolean;
var Journal, F, Data: String; Raw: AnsiString; Code: Integer; Info: TFindRec;
begin
  Result := False;
  if CheckForMutexes('Global\BlackwhaleRVCv2Setup-4.0') then Exit;
  Journal := Folder + '.upgrade-4.0';
  if Attr(Journal) = $FFFFFFFF then begin
    Code := DLLGetLastError;
    Result := (Code = 2) or (Code = 3);
    Exit;
  end;
  if not SafeDirectory(Journal, False) then Exit;
  F := Journal + '\state.json';
  if not FindFirst(F, Info) then Exit;
  try
    if ((Info.Attributes and $410) <> 0) or (Info.SizeHigh <> 0) or (Info.SizeLow <= 0) or (Info.SizeLow > 16384) then Exit;
  finally
    FindClose(Info);
  end;
  if not LoadStringFromFile(F, Raw) then Exit;
  // The core migration helper writes a flat, sorted JSON object. This is an
  // extra readiness gate. File and registry checks still apply independently.
  Data := Trim(String(Raw));
  Result := (Copy(Data, 1, 1) = '{') and (Copy(Data, Length(Data), 1) = '}') and
    (Pos('"phase": "committed"', Data) > 0) and
    (Pos('"cleanup_complete": true', Data) > 0);
end;

function CoreOK(const Folder: String): Boolean;
begin
  Result := False;
  if not SafeDirectory(Folder, False) then Exit;
  if not SafeDirectory(Folder + '\runtime\Lib\site-packages', False) or
     not SafeDirectory(Folder + '\assets', False) or
     not SafeDirectory(Folder + '\licenses', False) then Exit;
  if not Absent(Folder + '\rvc-build.json') or
     not Absent(Folder + '\BlackwhaleRVC-Dev.exe') or
     not Absent(Folder + '\runtime-dml') then Exit;
  #include Input + "\core.iss"
  Result := True;
end;

function ReadCore(var Folder: String; var Machine: Boolean): Boolean;
var Key: Integer; V: String;
begin
  Result := False;
  Machine := RegKeyExists(HKLM64, CoreKey);
  if Machine = RegKeyExists(HKCU64, CoreKey) then Exit;
  if Machine then Key := HKLM64 else Key := HKCU64;
  if not RegQueryStringValue(Key, CoreKey, 'DisplayVersion', V) or (V <> '4.0') then Exit;
  if not RegQueryStringValue(Key, CoreKey, 'InstallLocation', Folder) then Exit;
  Folder := RemoveBackslashUnlessRoot(Folder);
  Result := CoreOK(Folder);
end;

function Vacant(const Folder: String): Boolean;
begin
  Result := False;
  if RegKeyExists(HKLM64, AddKey) or RegKeyExists(HKCU64, AddKey) then Exit;
  if not Absent(Folder + '\Blackwhale-Chatterbox-Uninstall') then Exit;
  #include Input + "\free.iss"
  Result := True;
end;

function CoreDir(Param: String): String;
begin
  Result := Root;
end;

function InitializeSetup(): Boolean;
var Machine: Boolean; Code: Integer;
begin
  Result := False;
  if not ReadCore(Root, Machine) then begin
    SuppressibleMsgBox(CustomMessage('RequireCore'), mbError, MB_OK, IDOK);
    Exit;
  end;
  if not UpgradeSettled(Root) then begin
    SuppressibleMsgBox(CustomMessage('Recovery'), mbError, MB_OK, IDOK);
    Exit;
  end;
  if not Vacant(Root) then begin
    SuppressibleMsgBox(CustomMessage('Conflict'), mbError, MB_OK, IDOK);
    Exit;
  end;
  if Machine <> IsAdminInstallMode then begin
    // Only a verified all-users installation can trigger elevation. No path or
    // other user-supplied command-line arguments are forwarded to the new process.
    if Machine and not WizardSilent and (ExpandConstant('{param:SWITCHED|0}') = '0') then begin
      if not ShellExec('runas', ExpandConstant('{srcexe}'), '/ALLUSERS /SWITCHED=1 /LANG=' + ActiveLanguage,
           '', SW_SHOWNORMAL, ewNoWait, Code) then
        SuppressibleMsgBox(CustomMessage('Cancelled'), mbError, MB_OK, IDOK);
    end else
      SuppressibleMsgBox(CustomMessage('RequireCore'), mbError, MB_OK, IDOK);
    Exit;
  end;
  Result := True;
end;

procedure InitializeWizard;
begin
  WizardForm.WelcomeLabel2.Caption := CustomMessage('Intro') + #13#10#13#10 + Root;
end;

function RegistrationMatches: Boolean;
var Machine: Boolean; Folder: String;
begin
  Result := ReadCore(Folder, Machine) and (Machine = IsAdminInstallMode) and
    (CompareText(Folder, Root) = 0) and
    (CompareText(RemoveBackslashUnlessRoot(ExpandConstant('{app}')), Root) = 0);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := CustomMessage('RequireCore');
  if not RegistrationMatches then Exit;
  Result := CustomMessage('Recovery');
  if not UpgradeSettled(Root) then Exit;
  Result := CustomMessage('Conflict');
  if not Vacant(Root) then Exit;
  Result := '';
end;

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  if Failed then begin
    Cancel := True;
    Confirm := False;
  end;
end;

procedure StopCopy;
begin
  if Failed then Abort;
  Failed := True;
  SuppressibleMsgBox(CustomMessage('Failed'), mbError, MB_OK, IDOK);
  WizardForm.CancelButton.OnClick(WizardForm.CancelButton);
  Abort;
end;

procedure BeforeCopy(const RelativeName: String);
var F: String;
begin
  F := Root + '\' + RelativeName;
  if Failed or not Absent(F) or not SafeDirectory(ExtractFileDir(F), True) then StopCopy;
end;

procedure VerifyCopy(const RelativeName, Digest: String);
begin
  if Failed or not HashOK(Root, RelativeName, Digest) then StopCopy;
  VerifiedCount := VerifiedCount + 1;
end;

procedure FinishFiles;
begin
  if Failed or (VerifiedCount <> 978) or not RegistrationMatches or not UpgradeSettled(Root) then StopCopy;
end;

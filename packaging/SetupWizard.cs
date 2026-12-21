using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Drawing;
using System.Windows.Forms;
using System.Diagnostics;
using System.Reflection;
using System.Globalization;
using System.Threading;
using System.Threading.Tasks;
using System.Security.Cryptography;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Runtime.InteropServices;
using System.Collections.Generic;
using System.IO.Pipes;
using System.ComponentModel;
using System.Web.Script.Serialization;

[assembly: AssemblyTitle("Blackwhale RVCv2 Client Setup")]
[assembly: AssemblyDescription("Blackwhale RVCv2 Client Setup")]
[assembly: AssemblyProduct("Blackwhale RVCv2 Client")]
[assembly: AssemblyCompany("Studio Blackwhale")]
[assembly: AssemblyCopyright("© 2026 Studio Blackwhale · MIT-licensed code")]
[assembly: AssemblyVersion("4.0.0.0")]
[assembly: AssemblyFileVersion("4.0.0.0")]

// A non-elevated, single-window UI. The Inno engine alone performs elevated
// machine installation. User preferences and endpoint snapshots stay in the
// original user's context, including when UAC uses a different admin account.
sealed class QuietButton : Button {
    public override void NotifyDefault(bool value) { base.NotifyDefault(false); }
}

sealed class AudioSetupFailure : Exception {
    public readonly string Code;
    public AudioSetupFailure(string code,string detail) : base(detail) {Code=code;}
}

static class AudioSetupText {
    static readonly Dictionary<string,Dictionary<string,string>> Messages=Load();
    static Dictionary<string,Dictionary<string,string>> Load() {
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("audio_setup_messages.json"))
        using(var reader=new StreamReader(stream,Encoding.UTF8))
            return new JavaScriptSerializer().Deserialize<Dictionary<string,Dictionary<string,string>>>(reader.ReadToEnd());
    }
    public static IEnumerable<string> Codes { get { return Messages.Keys.Where(x=>x!="log"); } }
    public static string Format(string code,int language,string report) {
        var locale=SetupText.Codes[language];
        var text=code!="log"&&Messages.ContainsKey(code??"")?Messages[code]:Messages["failed"];
        return text[locale]+"\r\n"+Messages["log"][locale].Replace("{path}",report);
    }
    public static string CodeFromReport(string path) {
        try {
            var report=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(path,Encoding.UTF8));
            object code;
            return report!=null&&report.TryGetValue("error_code",out code)?Convert.ToString(code):"failed";
        } catch {return "failed";}
    }
}

// Use the same text origin at every font size instead of GDI's varying glyph padding.
sealed class AlignedLabel : Label {
    protected override void OnPaint(PaintEventArgs e) {
        TextRenderer.DrawText(e.Graphics,Text,Font,ClientRectangle,ForeColor,
            TextFormatFlags.NoPadding|TextFormatFlags.Left|TextFormatFlags.Top|TextFormatFlags.WordBreak|TextFormatFlags.NoPrefix);
    }
}

static class SetupText {
    public static readonly string[] Codes={"en_US","ko_KR","ja_JP","zh_CN","zh_TW"};
    public static readonly string[] Names={"English","한국어","日本語","简体中文","繁體中文"};
    public static int Detect(string culture) {
        culture=(culture??"").Replace('_','-').ToLowerInvariant();
        if(culture=="ko" || culture.StartsWith("ko-")) return 1;
        if(culture=="ja" || culture.StartsWith("ja-")) return 2;
        if(culture=="zh" || culture.StartsWith("zh-"))
            return culture.Contains("hant")||culture.EndsWith("-tw")||culture.EndsWith("-hk")||culture.EndsWith("-mo") ? 4 : 3;
        return 0;
    }
    // Every visible wizard string is selected in-place; no wizard restarts.
    static readonly Dictionary<string,string[]> Values=new Dictionary<string,string[]> {
        {"update",new[]{"Update","업데이트","更新","更新","更新"}},
        {"updateTitle",new[]{"Update to version 4.0","4.0으로 업데이트","4.0 に更新","更新至 4.0","更新至 4.0"}},
        {"detected",new[]{"Current version {0}","현재 버전 {0}","現在のバージョン {0}","当前版本 {0}","目前版本 {0}"}},
        {"keep",new[]{"Your settings, models and audio devices will be kept.","설정, 모델, 오디오 장치는 유지됩니다.","設定、モデル、オーディオデバイスは保持されます。","将保留设置、模型和音频设备。","將保留設定、模型和音訊裝置。"}},
        {"updating",new[]{"Updating","업데이트 중","更新中","正在更新","正在更新"}},
        {"updated",new[]{"Update complete","업데이트 완료","更新完了","更新完成","更新完成"}},
        {"updateFiles",new[]{"Checking and replacing program files…","프로그램 파일 확인 및 교체 중","プログラムファイルの確認・置換中","正在检查并替换程序文件","正在檢查並取代程式檔案"}},
        {"recovery",new[]{"Finish the interrupted update","중단된 업데이트 복구","中断した更新の復旧","恢复中断的更新","恢復中斷的更新"}},
        {"recoverHint",new[]{"Use the same installer and keep the recovery folder.","중단 당시와 같은 설치 파일을 사용하고 복구 폴더를 보존하세요.","中断時と同じインストーラーを使用し、復旧フォルダーを残してください。","请使用中断时的安装程序，并保留恢复文件夹。","請使用中斷時的安裝程式，並保留復原資料夾。"}},
        {"finalizing",new[]{"Finalizing the update. Cancellation is no longer available.","업데이트를 마무리하고 있습니다. 이 단계에서는 취소할 수 없습니다.","更新の完了処理中です。この段階では中止できません。","正在完成更新。此时无法取消。","正在完成更新。此時無法取消。"}},
        {"pendingAudio",new[]{"Open the installed client to finish audio setup before updating.","기존 클라이언트를 열어 보류된 오디오 설정을 마친 후 업데이트하세요.","現在のアプリでオーディオの設定を完了してから更新してください。","请先启动原客户端完成音频设置。","請先啟動原用戶端完成音訊設定。"}},
        {"occupied",new[]{"Check the destination folder and the setup log. If old files remain after uninstall, keep them and choose a new empty folder.","설치 경로와 로그를 확인하세요. 제거 후 기존 파일이 남아 있다면 보존하고 새 빈 폴더를 선택하세요.","インストール先とログを確認してください。古いファイルが残る場合は保管し、新しい空フォルダーを選択してください。","请检查安装目录和日志。如有旧文件请保留，另选空目录。","請檢查安裝目錄和日誌。如有舊檔案請保留，另選空目錄。"}},
        {"updateFailure",new[]{"Update could not finish. Check the setup log before retrying.","업데이트를 완료하지 못했습니다. 다시 시도하기 전에 설치 로그를 확인해 주세요.","更新できませんでした。再試行の前にログを確認してください。","更新未完成，请检查安装日志后重试。","更新未完成，請檢查安裝記錄後重試。"}},
        {"cleanup",new[]{"Update installed. Some old files were kept for review. See the setup log.","업데이트를 설치했습니다. 확인이 필요한 구버전 파일을 남겨 두었습니다. 설치 로그를 확인해 주세요.","更新しました。一部の旧ファイルを保持しました。ログを確認してください。","更新已安装。部分旧文件已保留，请检查安装日志。","更新已安裝。部分舊檔案已保留，請檢查安裝記錄。"}},
        {"removalIncomplete",new[]{"Setup could not verify the removal entry. Keep the setup log and recovery files.","제거 프로그램 등록을 확인하지 못했습니다. 설치 로그와 복구 파일을 보존하세요.","アンインストール情報を確認できませんでした。セットアップログと復旧ファイルを保持してください。","无法验证卸载信息。请保留安装日志和恢复文件。","無法驗證解除安裝資訊。請保留安裝記錄和復原檔案。"}},
        {"currentVersion",new[]{"Version 4.0 is already installed.","이미 4.0이 설치되어 있습니다.","4.0 はインストール済みです。","已安装 4.0。","已安裝 4.0。"}},
        {"wrongVersion",new[]{"Could not verify a supported installation. Check the version, folder and installed files.","기존 설치를 확인할 수 없습니다. 지원 버전과 설치 위치, 프로그램 파일을 확인해 주세요.","既存のインストールを確認できません。対応バージョン、場所とファイルを確認してください。","无法验证现有安装。请检查支持的版本、安装位置和文件。","無法驗證現有安裝。請檢查支援的版本、安裝位置和檔案。"}},
        {"conflict",new[]{"Two installations found. Check the current-user and all-users registrations before updating.","현재 사용자용과 전체 사용자용 설치가 모두 감지됐습니다. 설치 등록을 확인해 주세요.","ユーザー用と全員用の両方が登録されています。登録を確認してください。","检测到当前用户和所有用户两个安装，请检查注册信息。","偵測到目前使用者和所有使用者兩個安裝，請檢查註冊資訊。"}},
#if ONLINE_SETUP
        {"missingSlice",new[]{"Setup data did not pass verification. Restore the correct installation data and try again.","설치 데이터가 일치하지 않습니다. 정상적인 설치 데이터로 다시 시도하세요.","インストールデータが一致しません。正しいデータで再試行してください。","安装数据校验失败。请恢复正确的安装数据后重试。","安裝資料驗證失敗。請還原正確的安裝資料後重試。"}},
#else
        {"missingSlice",new[]{"Extract the complete ZIP and keep the EXE and BIN together. Download again if verification fails.","ZIP을 모두 풀고 EXE와 BIN 파일을 같은 폴더에 두세요. 검증이 실패하면 다시 내려받으세요.","ZIP をすべて展開し、EXE と BIN を同じフォルダーに置いてください。検証に失敗したら再ダウンロードしてください。","请完整解压 ZIP，将 EXE 和 BIN 放在同一文件夹。验证失败时请重新下载。","請完整解壓縮 ZIP，將 EXE 和 BIN 放在同一資料夾。驗證失敗時請重新下載。"}},
#endif
        {"tempSpace",new[]{"Temporary drive {0} also needs {1} GB free.","임시 파일용으로 {0} 드라이브에 {1}GB가 추가로 필요합니다.","一時ファイル用に {0} に別途 {1} GB 必要です。","临时文件还需要 {0} 上有 {1} GB 空间。","暫存檔還需要 {0} 上有 {1} GB 空間。"}},
        {"setup",new[]{"Setup","설치","セットアップ","安装","安裝"}},
        {"language",new[]{"Language","언어","言語","语言","語言"}},
        {"scope",new[]{"Install for","설치 대상","インストール対象","安装范围","安裝範圍"}},
        {"user",new[]{"Only me","현재 사용자","現在のユーザー","仅当前用户","僅目前使用者"}},
        {"all",new[]{"All users","전체 사용자","すべてのユーザー","所有用户","所有使用者"}},
        {"admin",new[]{"Administrator approval required.","관리자 승인이 필요합니다.","管理者の承認が必要です。","需要管理员批准。","需要系統管理員核准。"}},
        {"next",new[]{"Next","다음","次へ","下一步","下一步"}},
        {"back",new[]{"Back","뒤로","戻る","上一步","上一步"}},
        {"cancel",new[]{"Cancel","취소","キャンセル","取消","取消"}},
        {"cancelTitle",new[]{"Confirm cancellation","취소 확인","キャンセルの確認","确认取消","確認取消"}},
        {"license",new[]{"License agreement","라이선스 계약","ライセンス契約","许可协议","授權合約"}},
        {"agree",new[]{"I accept the agreement","계약에 동의합니다","契約に同意します","我同意协议","我同意合約"}},
        {"location",new[]{"Install location","설치 위치","インストール先","安装位置","安裝位置"}},
        {"browse",new[]{"Browse…","찾아보기…","参照…","浏览…","瀏覽…"}},
        {"space",new[]{"At least {0} GB of free space is required.","최소 {0}GB의 여유 공간이 필요합니다.","最低 {0} GB の空き容量が必要です。","至少需要 {0} GB 可用空间。","至少需要 {0} GB 可用空間。"}},
        {"options",new[]{"Installation options","설치 옵션","インストール設定","安装选项","安裝選項"}},
        {"cable",new[]{"Install virtual audio cable (VB-Cable)","가상 오디오 케이블(VB-Cable) 설치","仮想オーディオケーブル (VB-Cable) をインストール","安装虚拟音频线缆 (VB-Cable)","安裝虛擬音訊線纜 (VB-Cable)"}},
        {"cableNotice",new[]{"VB-CABLE is Donationware provided by VB-Audio Software. https://www.vb-cable.com\r\nIf you find it useful, you can support the developer by donating or purchasing a license.","VB-CABLE은 VB-Audio Software가 제공하는 Donationware입니다. https://www.vb-cable.com\r\n유용하게 사용했다면 기부 또는 라이선스 구매로 개발사를 지원할 수 있습니다.","VB-CABLE は VB-Audio Software が提供する Donationware です。https://www.vb-cable.com\r\n役に立った場合は、寄付またはライセンス購入で開発元を支援できます。","VB-CABLE 是 VB-Audio Software 提供的 Donationware。https://www.vb-cable.com\r\n如果您觉得有用，可以通过捐款或购买许可证支持开发者。","VB-CABLE 是 VB-Audio Software 提供的 Donationware。https://www.vb-cable.com\r\n如果您覺得有用，可以透過捐款或購買授權支持開發者。"}},
        {"rename",new[]{"Change virtual audio cable display names","가상 오디오 케이블 표시명 변경","仮想オーディオケーブルの表示名を変更","更改虚拟音频线缆显示名称","變更虛擬音訊線纜顯示名稱"}},
        {"desktop",new[]{"Create a desktop shortcut","바탕 화면에 바로가기 만들기","デスクトップにショートカットを作成","创建桌面快捷方式","建立桌面捷徑"}},
        {"install",new[]{"Install","설치","インストール","安装","安裝"}},
        {"working",new[]{"Installing","설치 중","インストール中","正在安装","正在安裝"}},
        {"approval",new[]{"Waiting for administrator approval…","관리자 승인 대기 중","管理者の承認待ち","正在等待管理员批准","正在等候系統管理員核准"}},
        {"extract",new[]{"Verifying setup files…","설치 파일 확인 중","インストールファイルを確認中","正在验证安装文件","正在驗證安裝檔案"}},
        {"files",new[]{"Installing program files…","프로그램 파일 설치 중","プログラムファイルをインストール中","正在安装程序文件","正在安裝程式檔案"}},
        {"preferences",new[]{"Applying language and audio settings…","언어 및 오디오 설정 적용 중","言語とオーディオ設定を適用中","正在应用语言和音频设置","正在套用語言及音訊設定"}},
        {"done",new[]{"Installation complete","설치 완료","インストール完了","安装完成","安裝完成"}},
        {"open",new[]{"Open Blackwhale RVCv2 Client","Blackwhale RVCv2 Client 실행","Blackwhale RVCv2 Client を起動","启动 Blackwhale RVCv2 Client","啟動 Blackwhale RVCv2 Client"}},
        {"finish",new[]{"Finish","마침","完了","完成","完成"}},
        {"error",new[]{"Setup could not finish","설치를 완료하지 못했습니다","セットアップを完了できませんでした","未能完成安装","未能完成安裝"}},
        {"warning",new[]{"Installed — check options","설치 완료 · 옵션 확인 필요","インストール完了 · 設定の確認","安装完成 · 请检查选项","安裝完成 · 請檢查選項"}},
        {"cancelUpdate",new[]{"Cancel the update?","업데이트를 취소하시겠습니까?","更新を中止しますか？","要取消更新吗？","要取消更新嗎？"}},
        {"cancelQuestion",new[]{"Cancel setup?","설치를 취소하시겠습니까?","セットアップを中止しますか？","要取消安装吗？","要取消安裝嗎？"}},
        {"yes",new[]{"Yes","예","はい","是","是"}},
        {"no",new[]{"No","아니요","いいえ","否","否"}},
        {"cancelling",new[]{"Cancelling and rolling back…","설치를 취소하고 변경 내용을 되돌리고 있습니다…","中止して変更を元に戻しています…","正在取消并回滚…","正在取消並復原變更…"}},
        {"cancelled",new[]{"Installation cancelled","설치 취소됨","インストールを中止しました","安装已取消","安裝已取消"}},
        {"pathError",new[]{"Choose a local, absolute folder path, not a drive root.","드라이브 루트가 아닌 로컬 폴더의 전체 경로를 선택하세요.","ドライブ直下ではなく、ローカルフォルダーの絶対パスを選択してください。","请选择本地文件夹的绝对路径，不要选择驱动器根目录。","請選擇本機資料夾的完整路徑，不要選擇磁碟機根目錄。"}},
        {"running",new[]{"Close RVC completely, including its tray icon, before installing.","설치 전에 RVC를 트레이까지 완전히 종료해 주세요.","インストール前に RVC をトレイからも完全に終了してください。","安装前请从系统托盘完全退出 RVC。","安裝前請從系統匣完全結束 RVC。"}},
        {"audioWarning",new[]{"The client is installed, but some audio options need attention. See the details below.","프로그램은 설치됐지만 일부 오디오 옵션을 완료하지 못했습니다. 아래 내용을 확인해 주세요.","プログラムはインストールされましたが、一部のオーディオ設定が未完了です。以下を確認してください。","程序已安装，但部分音频选项未完成。请查看以下详细信息。","程式已安裝，但部分音訊選項尚未完成。請查看下方詳細資訊。"}},
        {"renameFailure",new[]{"Could not change the virtual audio cable names.\r\nCheck the device names before retrying.\r\nDiagnostic log: {0}","가상 오디오 케이블 표시명을 변경하지 못했습니다.\r\n장치 이름을 확인한 뒤 다시 시도해 주세요.\r\n진단 기록: {0}","仮想オーディオケーブルの表示名を変更できませんでした。\r\nデバイス名を確認してから再試行してください。\r\n診断ログ：{0}","未能更改虚拟音频线缆的显示名称。\r\n请检查设备名称后重试。\r\n诊断日志：{0}","無法變更虛擬音訊線纜的顯示名稱。\r\n請檢查裝置名稱後重試。\r\n診斷記錄：{0}"}},
        {"reboot",new[]{"Restart Windows before using the newly installed audio driver.","새 오디오 드라이버를 사용하기 전에 Windows를 재시작해 주세요.","新しいオーディオドライバーを使用する前に Windows を再起動してください。","使用新安装的音频驱动前，请重新启动 Windows。","使用新安裝的音訊驅動程式前，請重新啟動 Windows。"}},
        {"details",new[]{"Details","상세 내용","詳細","详细信息","詳細資訊"}},
        {"disk",new[]{"There is not enough free disk space.","디스크 여유 공간이 부족합니다.","ディスクの空き容量が不足しています。","磁盘可用空间不足。","磁碟可用空間不足。"}},
        {"restartApp",new[]{"Close the running client before applying the installer language.","설치 언어를 적용하려면 실행 중인 클라이언트를 종료해 주세요.","インストール言語を適用する前にクライアントを終了してください。","应用安装语言前请关闭正在运行的客户端。","套用安裝語言前請關閉正在執行的用戶端。"}}
    };
    public static string Get(string key,int language) { return Values[key][language]; }
    public static IEnumerable<string> Keys { get { return Values.Keys; } }
}

// Read the same 64-bit uninstall record used by Inno. Treat any conflicting or
// unusable registration as a stop condition instead of offering a second copy.
sealed class InstalledClient {
    const string UninstallKey=@"Software\Microsoft\Windows\CurrentVersion\Uninstall\{7E53C144-BC6A-4A78-B163-9B791AC4A7A0}_is1";
    internal static readonly string[] UpgradeVersions={"1.1.0","1.1.1","1.1.2","2.0.0","3.0.0","3.0.1","3.1.1","3.1.2","3.1.3"};
    public string Folder,Problem,SourceVersion;
    public bool Machine,Desktop,Resume,Recover;
    // Pure classification only. The embedded migration host must still verify
    // the registration, manifests, journal and every file before any move.
    internal static string JournalPhase(string folder,string json) {
        var d=new JavaScriptSerializer{MaxJsonLength=16384}.Deserialize<Dictionary<string,object>>(json);
        object root,phase,clean;
        if(d==null||!d.TryGetValue("root",out root)||!String.Equals(root as string,folder,StringComparison.OrdinalIgnoreCase)
           ||!d.TryGetValue("phase",out phase))return "";
        if((phase as string)=="committed"&&d.TryGetValue("cleanup_complete",out clean)&&true.Equals(clean))return "done";
        return phase as string??"";
    }
    static string ReadJournal(string folder) {
        string journal=folder+".upgrade-4.0",path=Path.Combine(journal,"state.json");
        if(!Directory.Exists(journal)||!File.Exists(path))return "";
        if((File.GetAttributes(journal)&FileAttributes.ReparsePoint)!=0||
           (File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0||new FileInfo(path).Length>16384)return "";
        return JournalPhase(folder,File.ReadAllText(path,Encoding.UTF8));
    }
    internal static bool IsRestorable(string phase) {
        return phase=="preparing"||phase=="prepared"||phase=="rolling_back";
    }
    internal static bool IsResumable(string phase) {
        return phase=="prepared"||phase=="committed";
    }
    internal static bool CleanupFinished(string folder) {
        return SafeRoot(folder)&&ReadJournal(folder)=="done";
    }
    static bool SafeRoot(string folder) {
        if(!Directory.Exists(folder)||File.Exists(Path.Combine(folder,"rvc-build.json"))||
            File.Exists(Path.Combine(folder,"BlackwhaleRVC-Dev.exe"))||Directory.Exists(Path.Combine(folder,".git")))return false;
        for(var dir=new DirectoryInfo(folder);dir!=null;dir=dir.Parent)
            if((dir.Attributes&FileAttributes.ReparsePoint)!=0)return false;
        return true;
    }
    // The journal is committed before Inno's final ssDone notification. A
    // stopped installer may still have to publish the custom removal entry.
    static bool PlainFile(string path) {
        return File.Exists(path)&&(File.GetAttributes(path)&FileAttributes.ReparsePoint)==0;
    }
    internal static bool RemovalReady(string folder,string command,string quiet) {
        string wrapper=Path.Combine(folder,"Uninstall.exe");
        if(!String.Equals(command,"\""+wrapper+"\"",StringComparison.OrdinalIgnoreCase)||!PlainFile(wrapper))return false;
        string marker=Path.Combine(folder,"uninstall-engine.txt");
        if(!PlainFile(marker)||new FileInfo(marker).Length>64)return false;
        string name=File.ReadAllText(marker).Trim();
        if(!System.Text.RegularExpressions.Regex.IsMatch(name,@"\Aunins[0-9]+\.exe\z",System.Text.RegularExpressions.RegexOptions.IgnoreCase))return false;
        string engine=Path.Combine(folder,name);
        if(!PlainFile(engine)||!PlainFile(Path.ChangeExtension(engine,".dat")))return false;
        // Inno writes the native engine here even when the interactive
        // command uses our UI. Both must refer to this same installation.
        return String.Equals(quiet,"\""+engine+"\" /SILENT",StringComparison.OrdinalIgnoreCase);
    }
    static bool RemovalReady(string folder,Microsoft.Win32.RegistryKey key) {
        return RemovalReady(folder,key.GetValue("UninstallString") as string,key.GetValue("QuietUninstallString") as string);
    }
    internal static bool RemovalRegistered(string folder,bool machine) {
        var hive=machine?Microsoft.Win32.RegistryHive.LocalMachine:Microsoft.Win32.RegistryHive.CurrentUser;
        using(var root=Microsoft.Win32.RegistryKey.OpenBaseKey(hive,Microsoft.Win32.RegistryView.Registry64))
        using(var key=root.OpenSubKey(UninstallKey,false)) {
            return key!=null&&SafeRoot(folder)&&(key.GetValue("DisplayVersion") as string)=="4.0"&&
                String.Equals(folder,((key.GetValue("InstallLocation") as string)??"").TrimEnd('\\'),StringComparison.OrdinalIgnoreCase)&&
                RemovalReady(folder,key);
        }
    }
    static InstalledClient ReadScope(Microsoft.Win32.RegistryHive hive) {
        using(var root=Microsoft.Win32.RegistryKey.OpenBaseKey(hive,Microsoft.Win32.RegistryView.Registry64))
        using(var key=root.OpenSubKey(UninstallKey,false)){
            if(key==null)return null;
            string version=key.GetValue("DisplayVersion") as string;
            string path=key.GetValue("InstallLocation") as string;
            string tasks=key.GetValue("Inno Setup: Selected Tasks") as string;
            bool machine=hive==Microsoft.Win32.RegistryHive.LocalMachine;
            var record=ValidatePath(machine,path,version,tasks,SafeRoot,true);
            if(record.Problem!=null)return record;
            string phase=ReadJournal(record.Folder);
            if(version=="4.0"){
                bool repair=phase=="done"&&!RemovalReady(record.Folder,key);
                if(!IsResumable(phase)&&!repair)return new InstalledClient{Problem="currentVersion"};
                record.Resume=true;
            }else if(IsRestorable(phase))record.Recover=true;
            else if(!MatchesLauncher(record.Folder,version))return new InstalledClient{Problem="wrongVersion"};
            return record;
        }
    }
    static bool MatchesLauncher(string folder,string version) {
        string exe=Path.Combine(folder,"BlackwhaleRVC.exe");
        if(!Directory.Exists(folder)||!File.Exists(exe)||File.Exists(Path.Combine(folder,"rvc-build.json")))return false;
        for(var dir=new DirectoryInfo(folder);dir!=null;dir=dir.Parent)
            if((dir.Attributes&FileAttributes.ReparsePoint)!=0)return false;
        if((File.GetAttributes(exe)&FileAttributes.ReparsePoint)!=0)return false;
        var vi=FileVersionInfo.GetVersionInfo(exe);
        var fileVersion=new Version(vi.FileMajorPart,vi.FileMinorPart,vi.FileBuildPart,vi.FilePrivatePart);
        return fileVersion.ToString()==version+".0";
    }
    internal static InstalledClient Validate(bool machine,string path,string version,string tasks,Func<string,bool> matches) {
        return ValidatePath(machine,path,version,tasks,matches,false);
    }
    static InstalledClient ValidatePath(bool machine,string path,string version,string tasks,Func<string,bool> matches,bool checkJournal) {
        if((version=="4.0"&&!checkJournal)||version=="4.0.0.0")return new InstalledClient {Problem="currentVersion"};
        var blocked=new InstalledClient {Problem="wrongVersion"};
        if((version!="4.0"&&!UpgradeVersions.Contains(version))||String.IsNullOrWhiteSpace(path)||path.Length<4||path.Length>151||
           !Char.IsLetter(path[0])||path[1]!=':'||path[2]!='\\'||path.IndexOfAny(new[]{'"','\r','\n'})>=0)return blocked;
        string full=Path.GetFullPath(path).TrimEnd('\\');
        if(full.Length<=3||full.Length>150||!String.Equals(path.TrimEnd('\\'),full,StringComparison.OrdinalIgnoreCase)||!matches(full))return blocked;
        return new InstalledClient { Machine=machine, Folder=full, SourceVersion=version,
            Desktop=(tasks??"").Split(',').Any(t=>String.Equals(t.Trim(),"desktopicon",StringComparison.OrdinalIgnoreCase)) };
    }
    internal static InstalledClient Select(InstalledClient user,InstalledClient machine) {
        return user!=null&&machine!=null?new InstalledClient {Problem="conflict"}:user??machine;
    }
    public static InstalledClient Detect() {
#if AUTO_UPGRADE
        try {return Select(ReadScope(Microsoft.Win32.RegistryHive.CurrentUser),ReadScope(Microsoft.Win32.RegistryHive.LocalMachine));}
        catch(Exception){return new InstalledClient {Problem="wrongVersion"};}
#else
        return null;
#endif
    }
    public static bool Unchanged(InstalledClient expected,InstalledClient actual) {
        if(expected==null||actual==null)return expected==actual;
        return expected.Problem==null&&actual.Problem==null&&expected.Machine==actual.Machine&&
            expected.SourceVersion==actual.SourceVersion&&expected.Resume==actual.Resume&&expected.Recover==actual.Recover&&
            String.Equals(expected.Folder,actual.Folder,StringComparison.OrdinalIgnoreCase);
    }
}

sealed class SetupWizard : Form {
    const string Product="Blackwhale RVCv2 Client";
    const string CableWebsite="https://www.vb-cable.com";
    const long RequiredSpace=SetupPayloadInfo.RequiredBytes;
    readonly Color Ink=Color.FromArgb(31,47,74), Muted=Color.FromArgb(81,98,121), Border=Color.FromArgb(214,222,234);
    Panel body,footer; Label heading,subheading,footerStatus; PictureBox logo;
    QuietButton back,next,cancel; ComboBox languages; RadioButton current,all;
    TextBox folder; CheckBox agreement,cable,rename,desktop,launch;
    LinkLabel cableNotice;
    ProgressBar progress; Label progressText; int page,lang;
    bool allUsers,accepted,installCable=true,aliasCable=true,desktopShortcut,changing,busy,cancelRequested,finished,allowClose,postInstall;
    string destination,session,diagnostic=""; EventWaitHandle cancellation;
    Process engine; Image character,sadCharacter;
    Process adminWorker;NamedPipeServerStream adminPipe;BinaryReader adminReader;BinaryWriter adminWriter;
    readonly JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=65536};
    bool restart,installed;
    readonly InstalledClient previous;
    bool UpdateMode {get{return previous!=null&&previous.Problem==null;}}
    bool Blocked {get{return previous!=null&&previous.Problem!=null;}}
    bool ResumeOnly {get{return UpdateMode&&previous.Resume;}}
    bool RepairMode {get{return UpdateMode&&(previous.Resume||previous.Recover);}}
    void CheckPendingAudio(){
        if(!UpdateMode||RepairMode)return;
        var data=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"NewRVCv2 Realtime Client");
        if(File.Exists(Path.Combine(data,"audio-setup-pending"))||File.Exists(Path.Combine(destination,"audio-setup-pending")))
            throw new Exception(T("pendingAudio"));
    }
    // The update flow needs less vertical space than the fresh install options.
    // Keep a single height while navigating, including retry and recovery.
    int CompactBy {get{return UpdateMode?88:0;}}
    const int CaptionColor=35,CaptionTextColor=36; // DWMWA_CAPTION_COLOR / TEXT_COLOR
    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd,int attribute,ref int value,int size);
    static void MatchCaption(Form window) {
        bool accessible=SystemInformation.HighContrast;
        int background=accessible? -1:ColorTranslator.ToWin32(window.BackColor);
        int text=accessible? -1:ColorTranslator.ToWin32(window.ForeColor);
        try {
            // Older DWM versions return E_INVALIDARG and keep the native caption.
            if(DwmSetWindowAttribute(window.Handle,CaptionColor,ref background,sizeof(int))>=0)
                DwmSetWindowAttribute(window.Handle,CaptionTextColor,ref text,sizeof(int));
        }catch(DllNotFoundException){}catch(EntryPointNotFoundException){}
    }
    static void UseMatchingCaption(Form window) {
        window.HandleCreated+=(s,e)=>MatchCaption(window);
        window.SystemColorsChanged+=(s,e)=>{if(window.IsHandleCreated)MatchCaption(window);};
    }
    public SetupWizard() : this(InstalledClient.Detect()) {}
    SetupWizard(InstalledClient registration) {
        previous=registration;
        lang=SetupText.Detect(CultureInfo.CurrentUICulture.Name);
        AutoScaleMode=AutoScaleMode.Dpi; AutoScaleDimensions=new SizeF(96,96);
        ClientSize=new Size(800,570-CompactBy); MinimumSize=Size; MaximumSize=Size;
        FormBorderStyle=FormBorderStyle.FixedSingle; MaximizeBox=false; StartPosition=FormStartPosition.CenterScreen;
        Font=new Font("Segoe UI",10); BackColor=Color.White; ForeColor=Ink;
        UseMatchingCaption(this);
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("character.png")) character=new Bitmap(stream);
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("character-sad.png")) sadCharacter=new Bitmap(stream);
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("app.ico")) Icon=new Icon(stream);
        heading=new AlignedLabel{Bounds=new Rectangle(32,28,642,36),Font=new Font(Font.FontFamily,19,FontStyle.Bold),ForeColor=Ink}; Controls.Add(heading);
        subheading=new AlignedLabel{Bounds=new Rectangle(32,78,650,50),ForeColor=Muted}; Controls.Add(subheading);
        logo=new PictureBox{Image=character,SizeMode=PictureBoxSizeMode.Zoom,Bounds=new Rectangle(700,20,64,70)}; Controls.Add(logo);
        body=new Panel{Bounds=new Rectangle(32,132,736,352),Anchor=AnchorStyles.Top|AnchorStyles.Left|AnchorStyles.Right}; Controls.Add(body);
        footer=new Panel{Dock=DockStyle.Bottom,Height=68,BackColor=Color.FromArgb(247,249,252)}; Controls.Add(footer);
        footer.Paint+=(s,e)=>e.Graphics.DrawLine(new Pen(Border),0,0,footer.Width,0);
        footerStatus=new Label{Bounds=new Rectangle(32,20,340,35),Font=new Font(Font.FontFamily,9),ForeColor=Muted}; footer.Controls.Add(footerStatus);
        back=ButtonAt(footer,412,15,108,38,()=>Navigate(-1)); next=ButtonAt(footer,532,15,108,38,()=>Navigate(1));
        cancel=ButtonAt(footer,652,15,116,38,()=>RequestCancel());
        next.BackColor=Ink; next.ForeColor=Color.White; next.FlatAppearance.MouseOverBackColor=Color.FromArgb(53,72,105);next.FlatAppearance.MouseDownBackColor=Color.FromArgb(78,100,139);
        next.EnabledChanged+=(s,e)=>{
            next.BackColor=next.Enabled?Ink:Color.FromArgb(185,199,218);
            next.FlatAppearance.BorderColor=next.Enabled?Ink:Color.FromArgb(185,199,218);
        };
        FormClosing+=(s,e)=>{if(!allowClose&&!finished){e.Cancel=true;RequestCancel();}};
        destination=DefaultPath(false);
        if(UpdateMode){
            allUsers=previous.Machine;destination=previous.Folder;desktopShortcut=previous.Desktop;
            installCable=aliasCable=false;
        }
        Render();
    }
    string T(string k) {return SetupText.Get(k,lang);}
    static string DefaultPath(bool machine) {return Path.Combine(machine?Environment.GetEnvironmentVariable("ProgramW6432")??Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles):Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Programs"),Product);}
    static string ProductDestination(string selectedFolder) {
        var full=Path.GetFullPath(selectedFolder);
        var trimmed=full.TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar);
        return String.Equals(Path.GetFileName(trimmed),Product,StringComparison.OrdinalIgnoreCase)
            ? trimmed : Path.Combine(full,Product);
    }
    QuietButton ButtonAt(Control parent,int x,int y,int w,int h,Action action) {
        var b=new QuietButton{Bounds=new Rectangle(x,y,w,h),FlatStyle=FlatStyle.Flat,BackColor=Color.White,ForeColor=Ink,UseVisualStyleBackColor=false};
        b.FlatAppearance.BorderColor=Border;b.FlatAppearance.MouseOverBackColor=Color.FromArgb(232,238,247);b.FlatAppearance.MouseDownBackColor=Color.FromArgb(199,213,233);
        b.Click+=(s,e)=>action();parent.Controls.Add(b);return b;
    }
    Label LabelAt(Control parent,string text,int x,int y,int w,int h,bool bold=false) {
        var l=new AlignedLabel{Text=text,Bounds=new Rectangle(x,y,w,h),ForeColor=Ink,Font=new Font(Font.FontFamily,10,bold?FontStyle.Bold:FontStyle.Regular)};parent.Controls.Add(l);return l;
    }
    CheckBox CheckAt(string text,int y,bool value) {
        var c=new CheckBox{Text=text,Bounds=new Rectangle(4,y,700,36),Checked=value,AutoSize=false};body.Controls.Add(c);return c;
    }
    void SavePage() {
        if(previous!=null){if(page==1&&agreement!=null)accepted=agreement.Checked;return;}
        if(page==0&&all!=null)allUsers=all.Checked;
        if(page==1&&agreement!=null)accepted=agreement.Checked;
        if(page==2&&folder!=null)destination=folder.Text.Trim();
        if(page==2&&cable!=null){installCable=cable.Checked;aliasCable=rename.Checked;desktopShortcut=desktop.Checked;}
    }
    void Render() {
        SuspendLayout(); changing=true;
        Font=new Font(new[]{"Segoe UI","Malgun Gothic","Yu Gothic UI","Microsoft YaHei UI","Microsoft JhengHei UI"}[lang],10);
        heading.Font=new Font(Font.FontFamily,19,FontStyle.Bold);
        footerStatus.Font=new Font(Font.FontFamily,9);
        while(body.Controls.Count>0)body.Controls[0].Dispose();
        body.Bounds=new Rectangle(32,132,736,352-CompactBy);body.Visible=true;logo.Bounds=new Rectangle(700,20,64,70);
        heading.Bounds=new Rectangle(32,28,642,36);subheading.Visible=true;subheading.Text="";
        Text=Product+" v.4.0 — "+T(UpdateMode?"update":"setup");
        back.Text=T("back");next.Text=T(page==2?(UpdateMode?"update":"install"):page==6?"finish":"next");cancel.Text=T("cancel");
        next.Left=page==6?cancel.Left:532;
        back.Visible=page>0&&page<=2;next.Visible=page!=5;cancel.Visible=page!=6;next.Enabled=true;
        footerStatus.Text=page<=2?(page+1)+" / 3":"";
        if(page==0) {
            heading.Visible=false;subheading.Visible=false;
            body.Bounds=UpdateMode?new Rectangle(300,104,468,228):new Rectangle(300,70,468,400);
            logo.Bounds=new Rectangle(50,120-CompactBy/2,208,270);
            LabelAt(body,"Blackwhale RVCv2",0,4,450,42,true).Font=new Font(Font.FontFamily,22,FontStyle.Bold);
            LabelAt(body,UpdateMode?(RepairMode?T("recovery"):previous.SourceVersion+"  →  4.0")+"    ·    "+T(allUsers?"all":"user"):"Client v.4.0",0,47,450,30).ForeColor=Muted;
            LabelAt(body,T("language"),0,106,440,30);
            languages=new ComboBox{Bounds=new Rectangle(0,143,410,35),DropDownStyle=ComboBoxStyle.DropDownList,IntegralHeight=true,Font=new Font(Font.FontFamily,11)};
            foreach(string name in SetupText.Names)languages.Items.Add(name);
            languages.SelectedIndex=lang;languages.SelectedIndexChanged+=(s,e)=>{if(!changing){SavePage();lang=languages.SelectedIndex;Render();}};body.Controls.Add(languages);
            if(Blocked){
                LabelAt(body,T(previous.Problem),0,212,448,140,true);
                next.Enabled=false;footerStatus.Text="";
            }else if(!UpdateMode){
                LabelAt(body,T("scope"),0,214,440,30,true);
                current=new RadioButton{Text=T("user"),Bounds=new Rectangle(0,254,190,32),Checked=!allUsers};
                all=new RadioButton{Text=T("all"),Bounds=new Rectangle(205,254,230,32),Checked=allUsers};
                body.Controls.Add(current);body.Controls.Add(all);
                var admin=LabelAt(body,T("admin"),0,302,435,65);
                admin.ForeColor=Muted;admin.Visible=allUsers;
                all.CheckedChanged+=(s,e)=>{
                    if(changing)return;
                    allUsers=all.Checked;admin.Visible=allUsers;destination=DefaultPath(allUsers);
                };
            }
        } else {
            heading.Visible=true;
            heading.Text=T(page==1?"license":page==2?"options":page==5?"working":"done");
            if(UpdateMode) {
                if(page==2)heading.Text=T(RepairMode?"recovery":"updateTitle");
                if(page==5)heading.Text=T("updating");
            }
            if(page==1) {
                subheading.Visible=false;body.Bounds=new Rectangle(32,104,736,380-CompactBy);
                // The native text-box scrollbar can paint outside its own border.
                // A separate enclosing frame contains both the text and scrollbar.
                var licenseFrame=new Panel{Name="licenseFrame",Bounds=new Rectangle(0,0,736,316-CompactBy),BorderStyle=BorderStyle.FixedSingle,Padding=new Padding(6,5,2,5),BackColor=Color.FromArgb(248,250,253)};
                var license=new TextBox{Multiline=true,ReadOnly=true,ScrollBars=ScrollBars.Vertical,Dock=DockStyle.Fill,BackColor=licenseFrame.BackColor,Font=new Font(Font.FontFamily,9),BorderStyle=BorderStyle.None};
                using(var reader=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("license.txt"),Encoding.UTF8))license.Text=reader.ReadToEnd().Replace("\r\n","\n").Replace("\n","\r\n");
                licenseFrame.Controls.Add(license);body.Controls.Add(licenseFrame);agreement=CheckAt(T("agree"),336-CompactBy,accepted);
                agreement.Width=agreement.GetPreferredSize(Size.Empty).Width;
                agreement.Left=body.ClientSize.Width-agreement.Width;
                agreement.CheckedChanged+=(s,e)=>next.Enabled=agreement.Checked;next.Enabled=accepted;
            } else if(page==2&&UpdateMode) {
                subheading.Text=String.Format(T("detected"),previous.SourceVersion)+"   ·   "+T(allUsers?"all":"user");
                LabelAt(body,T("location"),0,6,736,30,true);
                folder=new TextBox{Text=destination,ReadOnly=true,Bounds=new Rectangle(0,42,736,34),Font=new Font(Font.FontFamily,11)};body.Controls.Add(folder);
                LabelAt(body,T(RepairMode?"recoverHint":"keep"),0,104,736,64);
                var space=LabelAt(body,SpaceNotice(),0,0,736,48);
                space.Name="updateSpace";space.ForeColor=Muted;
                var flags=TextFormatFlags.NoPadding|TextFormatFlags.WordBreak|TextFormatFlags.NoPrefix;
                space.Height=Math.Max(space.Font.Height,TextRenderer.MeasureText(space.Text,space.Font,new Size(space.Width,Int32.MaxValue),flags).Height);
                space.Top=body.Height-space.Height-10;
                if(allUsers)LabelAt(body,T("admin"),0,space.Top-40,736,36).ForeColor=Muted;
            } else if(page==2) {
                // Three decisions on one page. Keep the path close to Install.
                subheading.Visible=false;body.Bounds=new Rectangle(32,108,736,376);
                cable=CheckAt(T("cable"),0,installCable);rename=CheckAt(T("rename"),48,aliasCable);desktop=CheckAt(T("desktop"),96,desktopShortcut);
                cableNotice=new LinkLabel{Text=T("cableNotice"),Bounds=new Rectangle(28,144,708,42),Font=new Font(Font.FontFamily,9),ForeColor=Muted,LinkColor=Ink,ActiveLinkColor=Ink,LinkBehavior=LinkBehavior.HoverUnderline,UseMnemonic=false,Visible=cable.Checked};
                cableNotice.Links.Clear();cableNotice.Links.Add(cableNotice.Text.IndexOf(CableWebsite,StringComparison.Ordinal),CableWebsite.Length,CableWebsite);
                cableNotice.LinkClicked+=(s,e)=>{try{Process.Start(new ProcessStartInfo(CableWebsite){UseShellExecute=true});}catch(Exception ex){ShowNotice(ex.Message);}};
                body.Controls.Add(cableNotice);
                var optionDivider=new Panel{Name="optionDivider",Bounds=new Rectangle(0,cable.Checked?210:194,736,1),BackColor=Border};body.Controls.Add(optionDivider);
                cable.CheckedChanged+=(s,e)=>{cableNotice.Visible=cable.Checked;optionDivider.Top=cable.Checked?210:194;};
                LabelAt(body,T("location"),0,228,736,28,true);
                folder=new TextBox{Text=destination,Bounds=new Rectangle(0,266,590,32),Font=new Font(Font.FontFamily,11)};body.Controls.Add(folder);
                var browse=ButtonAt(body,608,260,128,38,()=>{using(var d=new FolderBrowserDialog()){d.SelectedPath=folder.Text;d.Description=T("location");if(d.ShowDialog(this)==DialogResult.OK)folder.Text=ProductDestination(d.SelectedPath);}});browse.Text=T("browse");
#if ONLINE_SETUP
                var sizes=LabelAt(body,SpaceNotice(),0,318,736,58);
                sizes.ForeColor=Muted;
                folder.TextChanged+=(sender,e)=>{
                    if(changing||folder==null||folder.IsDisposed||sizes.IsDisposed)return;
                    string proposed=folder.Text.Trim();
                    if(proposed.Length>=3&&proposed[1]==':'&&proposed[2]=='\\')
                        sizes.Text=OnlineSetup.Space(proposed,allUsers,ResumeOnly,lang);
                };
#else
                LabelAt(body,SpaceNotice(),0,318,736,58).ForeColor=Muted;
#endif
            } else if(page==5) {
                progress=new ProgressBar{Bounds=new Rectangle(0,143-CompactBy*3/4,736,22),Maximum=1000};body.Controls.Add(progress);
                progressText=LabelAt(body,T("extract"),0,201-CompactBy*3/4,736,60);progressText.ForeColor=Muted;
            } else {
                heading.Text=T(diagnostic.Length>0?(installed?"warning":"error"):cancelRequested?"cancelled":"done");
#if ONLINE_SETUP
                if(onlineInterrupted && cancelRequested && diagnostic.Length==0)
                    subheading.Text=OnlineSetup.L("stopped",lang);
#endif
                if(UpdateMode&&installed&&diagnostic.Length==0)heading.Text=T("updated");
                if(diagnostic.Length>0){var details=new TextBox{Multiline=true,ReadOnly=true,ScrollBars=ScrollBars.Vertical,Bounds=new Rectangle(0,0,736,236),Text=diagnostic};body.Controls.Add(details);}
                else if(restart)LabelAt(body,T("reboot"),0,0,736,70);
                else if(installed&&!cancelRequested){
                    int center=footer.Top/2;
                    logo.Bounds=new Rectangle(50,center-135,208,270);
                    heading.Bounds=new Rectangle(300,center-52,468,44);
                    subheading.Visible=false;
                    body.Bounds=new Rectangle(296,center+8,472,60);
                    launch=CheckAt(T("open"),0,true);launch.Width=body.Width-launch.Left;
                }
            }
        }
        changing=false;ResumeLayout(true);
    }
    string SpaceNotice(){
#if ONLINE_SETUP
        return OnlineSetup.Space(destination,allUsers,ResumeOnly,lang);
#else
        string text=String.Format(T("space"),SetupPayloadInfo.RequiredGB);
#if SINGLE_SLICE
        text+="\r\n"+String.Format(T("tempSpace"),Path.GetPathRoot(allUsers?Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles):Path.GetTempPath()).TrimEnd('\\'),SetupPayloadInfo.TempGB);
#endif
        return text;
#endif
    }
    void Navigate(int direction) {
        if(Blocked)return;
        if(page==6){if(launch!=null&&launch.Checked)Process.Start(new ProcessStartInfo(Path.Combine(destination,"BlackwhaleRVC.exe")){WorkingDirectory=destination,UseShellExecute=true});allowClose=true;Close();return;}
        SavePage();if(direction>0&&page==1&&!accepted)return;
        if(direction>0&&page==2){try{
            try{destination=SetupAdmin.Destination(destination);}catch(ArgumentException){throw new Exception(T("pathError"));}
            if(!InstalledClient.Unchanged(previous,InstalledClient.Detect()))throw new Exception(T("wrongVersion"));
#if SINGLE_SLICE && !ONLINE_SETUP
            ValidateSlice(Application.ExecutablePath,T);
#endif
            CheckPendingAudio();
            var drive=new DriveInfo(Path.GetPathRoot(destination));if(!ResumeOnly&&drive.AvailableFreeSpace<RequiredSpace)throw new Exception(T("disk"));
        }catch(Exception ex){ShowNotice(ex.Message);return;}}
        if(direction>0&&page==2){StartInstall();return;}
        page+=direction;Render();
    }
    Form CreateCancelDialog() {
        var dialog=new Form{Text=T("cancelTitle"),ClientSize=new Size(580,242),StartPosition=FormStartPosition.CenterParent,FormBorderStyle=FormBorderStyle.FixedDialog,MaximizeBox=false,MinimizeBox=false,ShowInTaskbar=false,Font=Font,BackColor=Color.White,Icon=Icon};
        UseMatchingCaption(dialog);
        dialog.Controls.Add(new PictureBox{Image=sadCharacter,SizeMode=PictureBoxSizeMode.Zoom,Bounds=new Rectangle(24,18,156,156)});
        LabelAt(dialog,T(UpdateMode?"cancelUpdate":"cancelQuestion"),204,82,352,60,true);
        var buttons=new Panel{Bounds=new Rectangle(0,190,580,52),BackColor=Color.FromArgb(247,249,252)};dialog.Controls.Add(buttons);
        var yes=ButtonAt(buttons,328,8,104,36,()=>dialog.DialogResult=DialogResult.Yes);yes.Text=T("yes");
        var no=ButtonAt(buttons,444,8,112,36,()=>dialog.DialogResult=DialogResult.No);no.Text=T("no");
        return dialog;
    }
    bool AskCancel() {
        using(var dialog=CreateCancelDialog())return dialog.ShowDialog(this)==DialogResult.Yes;
    }
    void ShowNotice(string message) {
        using(var dialog=new Form{Text=Product,ClientSize=new Size(540,240),StartPosition=FormStartPosition.CenterParent,FormBorderStyle=FormBorderStyle.FixedDialog,MaximizeBox=false,MinimizeBox=false,ShowInTaskbar=false,Font=Font,BackColor=Color.White}){
            UseMatchingCaption(dialog);
            LabelAt(dialog,message,24,24,492,140);var b=ButtonAt(dialog,400,180,116,38,()=>dialog.Close());b.Text=T("finish");dialog.ShowDialog(this);
        }
    }
    void RequestCancel() {
        if(postInstall)return;
        // ShowDialog pumps messages. The engine may finish or close the
        // cancellation window while this dialog is open.
#if ONLINE_SETUP
        if(onlinePrompt||cancelRequested)return;
        onlinePrompt=true;
        try {if(!AskCancel()||postInstall||finished)return;} finally {onlinePrompt=false;}
#else
        if(cancelRequested||!AskCancel()||postInstall||finished)return;
#endif
        if(!busy){allowClose=true;Close();return;}
#if ONLINE_SETUP
        if(onlineCancel!=null)onlineCancel.Cancel();
#endif
        cancelRequested=true;if(cancellation!=null)cancellation.Set();cancel.Enabled=false;if(progressText!=null)progressText.Text=T("cancelling");
    }
    void SetStatus(string key,int value) { if(IsDisposed||!IsHandleCreated)return;BeginInvoke((Action)(()=>{if(!cancelRequested)progressText.Text=T(key);progress.Value=Math.Max(0,Math.Min(1000,value));})); }
    protected override void WndProc(ref Message m) {
        if(m.Msg==0x802A&&progress!=null&&busy&&UpdateMode){
            postInstall=true;cancel.Enabled=false;progressText.Text=T("finalizing");
        }
        if(m.Msg==0x8029 && progress!=null && busy){long total=m.LParam.ToInt64();if(total>0)progress.Value=Math.Max(180,Math.Min(900,180+(int)(720.0*m.WParam.ToInt64()/total)));}
        base.WndProc(ref m);
    }
    static string Quote(string s){return SetupAdmin.Quote(s);}
#if ONLINE_SETUP
    QuietButton onlineRetry;
    bool onlinePrompt,onlineInterrupted;
    CancellationTokenSource onlineCancel;
    void OnlineRetry() {
        if(busy||finished||cancelRequested||page!=5)return;
        StartInstall();
    }
    async Task<bool> PrepareOnline() {
        page=5;
        Render();
        progressText.Text=OnlineSetup.L("prepare",lang);
        var current=new CancellationTokenSource();
        onlineCancel=current;
        var clock=Stopwatch.StartNew();
        long last=-500;
        Exception error=null;
        try {
          try {
            await Task.Run(()=>OnlineSetup.Prepare(destination,allUsers,ResumeOnly,lang,(text,done)=>{
                long now=clock.ElapsedMilliseconds;
                if(now-last<140 && done<SetupPayloadInfo.SliceBytes)return;
                last=now;
                BeginInvoke((Action)(()=>{
                    if(onlineCancel!=current||cancelRequested||progress==null||progress.IsDisposed)return;
                    int value=(int)(1000L*done/SetupPayloadInfo.SliceBytes);
                    progress.Value=Math.Max(0,Math.Min(1000,value));
                    progressText.Text=text+"    "+(value/10)+"%";
                    footerStatus.Text=OnlineSetup.FormatSize(done)+" / "+OnlineSetup.Size();
                }));
            },current.Token));
            // A modal cancellation prompt pumps UI messages. Never start or elevate behind it.
            while(onlinePrompt)await Task.Delay(75);
            current.Token.ThrowIfCancellationRequested();
            if(!InstalledClient.Unchanged(previous,InstalledClient.Detect()))throw new IOException(T("wrongVersion"));
            CheckPendingAudio();
            try {using(var running=Mutex.OpenExisting("BlackwhaleRVCv2Client"))throw new IOException(T("running"));}
            catch(WaitHandleCannotBeOpenedException){}
            catch(UnauthorizedAccessException){throw new IOException(T("running"));}
            progress.Value=1000;
            progressText.Text=OnlineSetup.L("cached",lang);
            footerStatus.Text="";
            return true;
          } catch(Exception ex) {error=ex;}
            while(onlinePrompt)await Task.Delay(75);
            OnlineSetup.Release(false);
            busy=false;
            if(cancelRequested||current.IsCancellationRequested||error is OperationCanceledException) {
                onlineInterrupted=true;finished=true;cancelRequested=true;page=6;Render();return false;
            }
            heading.Text=OnlineSetup.L("paused",lang);
            subheading.Text=OnlineSetup.L(error.Message==T("running")?"closeClient":"recover",lang);
            cancel.Enabled=true;
            string message=error.Message;
            bool known=message==T("wrongVersion")||message==T("pendingAudio")||message==T("disk")||message==T("running");
            if(!known && !(lang==1 && error is Blackwhale.DownloadError)) {
                var http=System.Text.RegularExpressions.Regex.Match(message,@"HTTP [0-9]{3}");
                message=http.Success?http.Value:error.GetType().Name;
            }
            progressText.Text=message;
            onlineRetry=ButtonAt(body,0,280-CompactBy*3/4,180,40,OnlineRetry);
            onlineRetry.Name="onlineRetry";
            onlineRetry.Text=OnlineSetup.L("retry",lang);
            onlineRetry.Focus();
            return false;
        } finally {
            onlineCancel=null;
            current.Dispose();
        }
    }
    int ReadWorkerResult(string command) {
        if(command!="prepare")return adminReader.ReadInt32();
        try {return OnlineSetup.ReadResponse(adminReader,adminWriter);}
        catch {DisposeTransport(adminPipe);throw;}
    }
#endif

    async void StartInstall() {
#if PREVIEW
        ShowNotice("PREVIEW — installation and audio changes are disabled.");return;
#else
        try {using(var mutex=Mutex.OpenExisting("BlackwhaleRVCv2Client")){ShowNotice(T("running"));return;}} catch(WaitHandleCannotBeOpenedException){}
        catch(UnauthorizedAccessException){ShowNotice(T("running"));return;}
        // Online transfers stay in the original user session. Approval is
        // requested only after the data is ready, before protected operations.
        if(busy)return;
        busy=true;back.Enabled=false;next.Enabled=false;
#if ONLINE_SETUP
        if(!await PrepareOnline())return;
#endif
        if(allUsers||installCable||aliasCable)footerStatus.Text=T("approval");
        try { await Task.Run((Action)Install); }
        catch(OperationCanceledException){cancelRequested=true;}
        catch(Exception ex){diagnostic=ex.Message;}
        finally {
            busy=false;postInstall=false;finished=true;StopAdmin();if(engine!=null)engine.Dispose();if(cancellation!=null)cancellation.Dispose();
#if ONLINE_SETUP
            OnlineSetup.Release(installed);
#endif
            // Only our unique, verified extraction directory is disposable.
            if(session!=null&&Path.GetFileName(session).StartsWith("Blackwhale-Setup-"))try{Directory.Delete(session,true);}catch(IOException){}catch(UnauthorizedAccessException){}
            page=6;Render();
        }
#endif
    }
    void Install() {
        session=Path.Combine(Path.GetTempPath(),"Blackwhale-Setup-"+Guid.NewGuid().ToString("N"));
        var security=new DirectorySecurity();security.SetAccessRuleProtection(true,false);
        foreach(var sid in new[]{WindowsIdentity.GetCurrent().User,new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid,null),new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null)})
            security.AddAccessRule(new FileSystemAccessRule(sid,FileSystemRights.FullControl,InheritanceFlags.ContainerInherit|InheritanceFlags.ObjectInherit,PropagationFlags.None,AccessControlType.Allow));
        Directory.CreateDirectory(session,security);
        string payload=Path.Combine(session,"engine.exe");
#if SINGLE_SLICE
        payload=Path.Combine(session,"Blackwhale-RVCv2-Client-4.0-Setup.exe");
#endif
        string eventName="Global\\BlackwhaleSetupCancel-"+Guid.NewGuid().ToString("N");
        var eventSecurity=new EventWaitHandleSecurity();
        eventSecurity.AddAccessRule(new EventWaitHandleAccessRule(WindowsIdentity.GetCurrent().User,EventWaitHandleRights.FullControl,AccessControlType.Allow));
        eventSecurity.AddAccessRule(new EventWaitHandleAccessRule(new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid,null),EventWaitHandleRights.Synchronize,AccessControlType.Allow));
        bool created;cancellation=new EventWaitHandle(false,EventResetMode.ManualReset,eventName,out created,eventSecurity);
        if(cancelRequested){cancellation.Set();throw new OperationCanceledException();}
        string hwnd=Invoke((Func<string>)(()=>unchecked((uint)Handle.ToInt64()).ToString(CultureInfo.InvariantCulture))) as string;
        // Approval happens before copying/verifying the multi-GB engine.
        if(allUsers||installCable||aliasCable)StartAdmin(eventName,hwnd);
        if(cancelRequested)throw new OperationCanceledException();
        Invoke((Action)(()=>{page=5;Render();}));
        if(allUsers)AdminCall("prepare","");
        else ExtractEngine(payload);
        if(cancelRequested)throw new OperationCanceledException();
        if(!InstalledClient.Unchanged(previous,InstalledClient.Detect()))throw new Exception(T("wrongVersion"));
        CheckPendingAudio();
        string engineLog=Path.Combine(session,"engine.log");
        string args="/VERYSILENT /SUPPRESSMSGBOXES /SP- /NORESTART /RESTARTEXITCODE=3010 /MANAGED=1 /BWUPDATE="+(UpdateMode?"1":"0")+" /BWRESUME="+(ResumeOnly?"1":"0")+" /CLIENTLANG="+SetupText.Codes[lang]+" /CANCELEVENT="+eventName+" /PROGRESSHWND="+hwnd+" /PROGRESSPID="+Process.GetCurrentProcess().Id.ToString(CultureInfo.InvariantCulture)+" /LOG="+Quote(engineLog)+
            " /DIR="+Quote(destination)+" /TASKS="+Quote(desktopShortcut?"desktopicon":"")+(allUsers?" /ALLUSERS":" /CURRENTUSER");
        SetStatus(UpdateMode?"updateFiles":"files",180);
#if SINGLE_SLICE
        using(var lockedSlice=allUsers?null:new FileStream(SlicePath(payload),FileMode.Open,FileAccess.Read,FileShare.Read))
#endif
        using(var locked=allUsers?null:new FileStream(payload,FileMode.Open,FileAccess.Read,FileShare.Read)) {
            int exitCode;
            if(allUsers){
                exitCode=AdminCall("engine","");
                // Never trust a pre-existing or partial copy as recovery evidence.
                if(!adminLogComplete)engineLog=null;
            }
            else{
                var start=new ProcessStartInfo(payload,args){WorkingDirectory=session,UseShellExecute=false,CreateNoWindow=true,WindowStyle=ProcessWindowStyle.Hidden};
                engine=Process.Start(start);engine.WaitForExit();exitCode=engine.ExitCode;
            }
            string logDir=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"NewRVCv2 Realtime Client","logs");
            string savedLog=Path.Combine(logDir,"installer-"+DateTime.Now.ToString("yyyyMMdd-HHmmss")+".log");
            try{
                Directory.CreateDirectory(logDir);
                if(File.Exists(engineLog))File.Copy(engineLog,savedLog,true);else savedLog="";
            }catch(IOException){savedLog="";}catch(UnauthorizedAccessException){savedLog="";}
            if(ResumeOnly){
                // PrepareToInstall deliberately returns a non-empty result (7).
                // No normal file copy, shortcuts or registration can follow.
                if(exitCode!=7||!EngineReported(engineLog,"BW-RESUME-OK")||
                   !InstalledClient.CleanupFinished(destination))
                    throw new Exception(T("updateFailure")+"\r\n"+T("recoverHint")+"\r\n"+savedLog);
            }
            else if(exitCode==33)throw new Exception(T("removalIncomplete")+"\r\n"+savedLog);
            else if(UpdateMode&&exitCode==32)diagnostic=T("cleanup")+"\r\n"+savedLog;
            else if(exitCode!=0&&exitCode!=3010){
                if(cancelRequested&&exitCode!=31&&(!UpdateMode||EngineReported(engineLog,"BW-ROLLBACK-OK")))
                    throw new OperationCanceledException();
                throw new Exception((UpdateMode?T("updateFailure")+"\r\n"+T("recoverHint"):T("occupied"))+" ("+exitCode+")\r\n"+savedLog);
            }
            if(!InstalledClient.RemovalRegistered(destination,allUsers))
                throw new Exception(T("removalIncomplete")+"\r\n"+savedLog);
            restart=exitCode==3010;
        }
        // Commit completed: cancellation must no longer promise to undo files.
        installed=true;postInstall=true;cancelRequested=false;BeginInvoke((Action)(()=>cancel.Enabled=false));
        if(UpdateMode){SetStatus("updated",1000);return;}
        SetStatus("preferences",930);
        string data=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"NewRVCv2 Realtime Client");
        Directory.CreateDirectory(Path.Combine(data,"logs"));
        string report=Path.Combine(data,"logs","installer-preferences.json");
        int code=RunHelper("setup_preferences.py","--language "+SetupText.Codes[lang]+" --report "+Quote(report));
        if(code!=0)diagnostic=T("restartApp")+"\r\n"+ReadReport(report);
        if(installCable||aliasCable) {try{ConfigureAudio(data);}catch(Exception ex){
            string log=Path.Combine(data,"logs","installer-audio-errors.log");
            File.AppendAllText(log,DateTime.Now.ToString("o")+"\r\n"+ex.ToString()+"\r\n",Encoding.UTF8);
            var failure=ex as AudioSetupFailure;
            string reason=failure!=null?failure.Code:ex is UnauthorizedAccessException?"access_denied":ex is TimeoutException?"timeout":"failed";
            diagnostic+=(diagnostic.Length>0?"\r\n":"")+T("audioWarning")+"\r\n"+AudioSetupText.Format(reason,lang,log);
        }}
        SetStatus("done",1000);
    }
    int RunHelper(string script,string args) {
        var start=new ProcessStartInfo(Path.Combine(destination,"BlackwhaleRVC.exe"),"-B "+Quote(Path.Combine(destination,"tools",script))+" "+args){WorkingDirectory=destination,UseShellExecute=false,CreateNoWindow=true,RedirectStandardError=true,RedirectStandardOutput=true};
        bool relay=script=="cable_setup.py"&&args.StartsWith("alias ");
        if(relay){if(adminWriter==null)throw new Exception("Audio setup was not approved at installation start");start.EnvironmentVariables["BLACKWHALE_SETUP_APPROVAL_DIR"]=session;}
        using(var p=Process.Start(start)){
            var stderr=p.StandardError.ReadToEndAsync();var stdout=p.StandardOutput.ReadToEndAsync();
            while(!p.WaitForExit(50))if(relay)RelayAudioRequests();
            string errors=stderr.Result;string output=stdout.Result;
            if(p.ExitCode!=0||errors.Length>0){string logs=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"NewRVCv2 Realtime Client","logs");Directory.CreateDirectory(logs);File.AppendAllText(Path.Combine(logs,"installer-helper-errors.log"),DateTime.Now.ToString("o")+" "+script+" "+args+" exit="+p.ExitCode+"\r\n"+errors+output+"\r\n");}
            return p.ExitCode;
        }
    }
    [DllImport("kernel32.dll",SetLastError=true)]static extern bool GetNamedPipeClientProcessId(IntPtr pipe,out uint pid);
    void StartAdmin(string cancelEvent,string hwnd){
        // Elevate the same signed image. Never unpack a new executable into the
        // user's temporary area for a privileged launch.
        string worker=Assembly.GetExecutingAssembly().Location;
        string pipeName="BlackwhaleSetup-"+Guid.NewGuid().ToString("N"),token=Guid.NewGuid().ToString("N");
        var security=new PipeSecurity();security.SetAccessRuleProtection(true,false);
        security.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.NetworkSid,null),PipeAccessRights.FullControl,AccessControlType.Deny));
        foreach(var sid in new[]{WindowsIdentity.GetCurrent().User,new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid,null),new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null)})security.AddAccessRule(new PipeAccessRule(sid,PipeAccessRights.FullControl,AccessControlType.Allow));
        adminPipe=new NamedPipeServerStream(pipeName,PipeDirection.InOut,1,PipeTransmissionMode.Byte,PipeOptions.Asynchronous,4096,4096,security);
        string args="--approved-worker "+pipeName+" "+Process.GetCurrentProcess().Id.ToString(CultureInfo.InvariantCulture)+" "+token;
        try{
            using(File.OpenRead(worker)){
                adminWorker=Process.Start(new ProcessStartInfo(worker,args){
                    Verb="runas",UseShellExecute=true,WindowStyle=ProcessWindowStyle.Hidden,WorkingDirectory=Environment.SystemDirectory
                });
            }
        }
        catch(Win32Exception ex){if(ex.NativeErrorCode==1223)throw new OperationCanceledException();throw;}
        var pending=adminPipe.BeginWaitForConnection(null,null);var clock=Stopwatch.StartNew();
        while(!pending.AsyncWaitHandle.WaitOne(100)){if(adminWorker.HasExited||clock.Elapsed.TotalSeconds>35)throw new Exception("Approved setup worker failed to connect");}
        adminPipe.EndWaitForConnection(pending);pending.AsyncWaitHandle.Close();uint pid;
        if(!GetNamedPipeClientProcessId(adminPipe.SafePipeHandle.DangerousGetHandle(),out pid)||pid!=adminWorker.Id)throw new Exception("Unexpected setup worker");
        adminReader=new BinaryReader(adminPipe,Encoding.UTF8,true);adminWriter=new BinaryWriter(adminPipe,Encoding.UTF8,true);
        if(adminReader.ReadString()!=token)throw new Exception("Invalid setup handshake");
        AdminCall("configure",json.Serialize(new{destination=destination,machine=allUsers,update=UpdateMode,resume=ResumeOnly,cable=installCable,alias=aliasCable,desktop=desktopShortcut,language=SetupText.Codes[lang],cancelEvent=cancelEvent,hwnd=hwnd}));
    }
    int AdminCall(string command,string payload){
        if(adminWorker==null||adminWorker.HasExited)throw new Exception("Approved setup worker is no longer available");
        adminWriter.Write(command);adminWriter.Write(payload);adminWriter.Flush();
#if ONLINE_SETUP
        int code=ReadWorkerResult(command);
#else
        int code=adminReader.ReadInt32();
#endif
        while(command=="prepare"&&code==SetupAdmin.ExtractProgress){
            SetStatus("extract",adminReader.ReadInt32());
#if ONLINE_SETUP
            code=ReadWorkerResult(command);
#else
            code=adminReader.ReadInt32();
#endif
        }
        string error=adminReader.ReadString();
        if(error.Length>0)throw new Exception(error);
        if(command=="prepare"&&code==SetupAdmin.ExtractCancelled)throw new OperationCanceledException();
        if(command=="engine")adminLogComplete=ReceiveEngineLog();
        return code;
    }
    bool adminLogComplete;
    bool ReceiveEngineLog(){
        try{
            return DrainEngineLog(adminReader,()=>new FileStream(Path.Combine(session,"engine.log"),
                FileMode.CreateNew,FileAccess.Write,FileShare.None));
        }catch{
            // A malformed or incomplete frame must stop this session immediately.
            DisposeTransport(adminPipe);
            throw;
        }
    }
    // A diagnostic copy can fail after the engine committed. Drain the whole
    // frame so the next audio request or quit still sees the right response.
    // Read errors are transport failures and must propagate to the caller.
    static bool DrainEngineLog(BinaryReader reader,Func<Stream> openOutput){
        long left=reader.ReadInt64();
        if(left<0)throw new InvalidDataException("Invalid installer log length");
        if(left==0)return false;
        Stream output=null;
        bool complete=true;
        try{
            try{output=openOutput();}
            catch(IOException){complete=false;}
            catch(UnauthorizedAccessException){complete=false;}
            catch(System.Security.SecurityException){complete=false;}
            byte[] buffer=new byte[65536];
            while(left>0){
                int count=reader.Read(buffer,0,(int)Math.Min(left,buffer.Length));
                if(count<=0)throw new EndOfStreamException();
                left-=count;
                if(!complete)continue;
                try{output.Write(buffer,0,count);}
                catch(IOException){complete=false;}
                catch(UnauthorizedAccessException){complete=false;}
                catch(System.Security.SecurityException){complete=false;}
            }
        }finally{
            if(output!=null){
                try{output.Dispose();}
                catch(IOException){complete=false;}
                catch(UnauthorizedAccessException){complete=false;}
                catch(System.Security.SecurityException){complete=false;}
            }
        }
        return complete;
    }
    void RelayAudioRequests(){
        foreach(string request in Directory.GetFiles(session,"audio-admin-*.json")){
            if(request.EndsWith(".result.json",StringComparison.OrdinalIgnoreCase))continue;
            string result=Path.ChangeExtension(request,".result.json");if(File.Exists(result))continue;
            string response;
            try{if(new FileInfo(request).Length>65536)throw new Exception("Audio request is too large");AdminCall("rename",File.ReadAllText(request,Encoding.UTF8));response=json.Serialize(new{status="ok"});}
            catch(Exception ex){response=json.Serialize(new{status="error",error=ex.ToString()});}
            File.WriteAllText(result+".pending",response,new UTF8Encoding(false));File.Move(result+".pending",result);
        }
    }
    static void DisposeTransport(IDisposable resource){
        if(resource==null)return;
        try{resource.Dispose();}
        catch(IOException){}catch(ObjectDisposedException){}
    }
    void StopAdmin(){
        try{if(adminWriter!=null&&adminWorker!=null&&adminPipe.IsConnected&&!adminWorker.HasExited)AdminCall("quit","");}catch{}
        // BinaryWriter flushes on disposal, even if a broken pipe was closed
        // already. Release the remaining resources and always return to the UI.
        DisposeTransport(adminReader);
        DisposeTransport(adminWriter);
        DisposeTransport(adminPipe);
        if(adminWorker!=null){
            try{adminWorker.WaitForExit(5000);}
            catch(InvalidOperationException){}catch(Win32Exception){}
            finally{DisposeTransport(adminWorker);}
        }
    }
    static bool EngineReported(string path,string marker){
        if(!File.Exists(path))return false;
        return File.ReadLines(path,Encoding.UTF8).Any(line=>line.EndsWith("   "+marker,StringComparison.Ordinal));
    }
    static string ReadReport(string path) {return File.Exists(path)?File.ReadAllText(path,Encoding.UTF8):path;}
    static AudioSetupFailure AudioReportFailure(string path) {
        return new AudioSetupFailure(AudioSetupText.CodeFromReport(path),ReadReport(path));
    }
    void ConfigureAudio(string data) {
        string report=Path.Combine(data,"logs","audio-setup.json"),defaults=Path.Combine(data,"audio-defaults-before-install.json"),pending=Path.Combine(data,"audio-setup-pending");
        Func<string,int> helper=action=>RunHelper("cable_setup.py",action+" --report "+Quote(report)+(action.EndsWith("defaults")?" --defaults "+Quote(defaults):""));
        int code=helper("inspect");if(code!=0&&code!=10)throw AudioReportFailure(report);
        if(code==10) {
            if(!installCable)throw new AudioSetupFailure("not_installed","VB-CABLE is not installed. Device display names were not changed.");
            string vendor=Path.Combine(destination,"vendor","VB-CABLE","VBCABLE_Setup_x64.exe");
            using(var input=File.OpenRead(vendor))using(var sha=SHA256.Create()){
                string actual=BitConverter.ToString(sha.ComputeHash(input)).Replace("-","");
                using(var r=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("vendor.sha256")))if(actual!=r.ReadToEnd().Trim())throw new AudioSetupFailure("integrity","VB-CABLE verification failed.");
            }
            if(File.Exists(defaults)){if(helper("restore-defaults")!=0)throw AudioReportFailure(report);File.Delete(defaults);}
            if(helper("save-defaults")!=0)throw AudioReportFailure(report);
            File.WriteAllText(pending,"pending",Encoding.UTF8);
            try {
                AdminCall("vendor","");restart=true;
            } finally {if(helper("restore-defaults")==0)File.Delete(defaults);}
            if(helper("inspect")!=0)throw new AudioSetupFailure("not_ready",ReadReport(report));
        }
        if(File.Exists(defaults)){if(helper("restore-defaults")!=0)throw AudioReportFailure(report);File.Delete(defaults);}
        if(helper("verify")!=0)throw AudioReportFailure(report);
        // Keep the complete property/HRESULT/rollback diagnostics in the report;
        // do not dump escaped JSON and nested stack traces into the wizard.
        if(aliasCable&&helper("alias")!=0)throw AudioReportFailure(report);
        if(File.Exists(pending))File.Delete(pending);
    }
#if SINGLE_SLICE
    static string SlicePath(string engine) {
        return Path.Combine(Path.GetDirectoryName(engine),"Blackwhale-RVCv2-Client-4.0-Setup-1.bin");
    }
    static void ValidateSlice(string executable,Func<string,string> T){
        var data=new FileInfo(SlicePath(executable));
        if(!data.Exists||data.Length!=SetupPayloadInfo.SliceBytes||
           (data.Attributes&FileAttributes.ReparsePoint)!=0)throw new Exception(T("missingSlice"));
    }
    static void CopySlice(string executable,string destinationFile,Func<string,string> T,Func<bool> cancelled,Action<int> report){
#if !ONLINE_SETUP
        ValidateSlice(executable,T);
#endif
        string expected;
        using(var text=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("slice.sha256")))expected=text.ReadToEnd().Trim();
#if !ONLINE_SETUP
        using(var input=File.OpenRead(SlicePath(executable)))
#endif
        using(var target=new FileStream(SlicePath(destinationFile),FileMode.CreateNew,FileAccess.Write,FileShare.None))
#if ONLINE_SETUP
        using(var hash=new SHA256CryptoServiceProvider()){
            long total=SetupPayloadInfo.SliceBytes,done=0;var buffer=new byte[1048576];
#else
        using(var hash=SHA256.Create()){
            long total=input.Length,done=0;var buffer=new byte[1048576];
#endif
            if(total!=SetupPayloadInfo.SliceBytes)throw new Exception(T("missingSlice"));
            while(done<total){
                if(cancelled())throw new OperationCanceledException();
#if ONLINE_SETUP
                int n=OnlineSetup.ReadBlock(buffer,(int)Math.Min(total-done,buffer.Length));
#else
                int n=input.Read(buffer,0,(int)Math.Min(total-done,buffer.Length));
#endif
                if(n==0)throw new EndOfStreamException();
                target.Write(buffer,0,n);hash.TransformBlock(buffer,0,n,null,0);done+=n;
                report(10+(int)(done*170/total));
            }
            hash.TransformFinalBlock(new byte[0],0,0);
            if(BitConverter.ToString(hash.Hash).Replace("-","")!=expected)throw new Exception(T("missingSlice"));
        }
    }
#endif
    void ExtractEngine(string destinationFile) {
        ExtractEngineFrom(Application.ExecutablePath,destinationFile);
    }
    void ExtractEngineFrom(string executable,string destinationFile) {
        ExtractPackage(executable,destinationFile,destination,ResumeOnly,T,()=>cancelRequested,value=>SetStatus("extract",value));
    }
    static void ExtractApproved(string output,string target,bool resume,string language,Func<bool> cancelled,Action<int> report){
        int index=Array.IndexOf(SetupText.Codes,language);
        ExtractPackage(Assembly.GetExecutingAssembly().Location,output,target,resume,key=>SetupText.Get(key,index),cancelled,report);
    }
    static void ExtractPackage(string executable,string destinationFile,string destination,bool resume,Func<string,string> T,Func<bool> cancelled,Action<int> report) {
        using(var source=File.OpenRead(executable))using(var reader=new BinaryReader(source)){
            long footer=FindPayloadFooter(source,reader);
            source.Position=footer+16;
            long offset=reader.ReadInt64(),length=reader.ReadInt64();byte[] digest=reader.ReadBytes(32);
            if(offset<4096||length<=0||length>footer||offset!=footer-length)throw new Exception("Installer payload is invalid.");
#if !PREVIEW
            using(var expected=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("engine.sha256")))
                if(BitConverter.ToString(digest).Replace("-","")!=expected.ReadToEnd().Trim())throw new InvalidDataException("Installer component verification failed");
#endif
            long temporaryRequired=length+104857600L;
#if SINGLE_SLICE
#if !ONLINE_SETUP
            ValidateSlice(executable,T);
#endif
            temporaryRequired+=SetupPayloadInfo.SliceBytes;
            const int engineProgress=10;
#else
            const int engineProgress=180;
#endif
            if(!resume&&String.Equals(Path.GetPathRoot(destinationFile),Path.GetPathRoot(destination),StringComparison.OrdinalIgnoreCase))temporaryRequired+=RequiredSpace;
            if(new DriveInfo(Path.GetPathRoot(destinationFile)).AvailableFreeSpace<temporaryRequired)throw new Exception(T("disk"));
            source.Position=offset;long done=0;var buffer=new byte[1048576];
            using(var output=new FileStream(destinationFile,FileMode.CreateNew,FileAccess.Write,FileShare.None))using(var hash=SHA256.Create()){
                while(done<length){if(cancelled())throw new OperationCanceledException();int n=source.Read(buffer,0,(int)Math.Min(buffer.Length,length-done));if(n==0)throw new EndOfStreamException();output.Write(buffer,0,n);hash.TransformBlock(buffer,0,n,null,0);done+=n;report((int)(done*engineProgress/length));}
                hash.TransformFinalBlock(new byte[0],0,0);if(!hash.Hash.SequenceEqual(digest))throw new Exception("Installer integrity check failed. Download the installer again.");
            }
        }
#if SINGLE_SLICE
        CopySlice(executable,destinationFile,T,cancelled,report);
#endif
    }
    static long FindPayloadFooter(Stream source,BinaryReader reader) {
        if(source.Length<256)throw new Exception("Installer payload is missing.");
        source.Position=0;
        if(reader.ReadUInt16()!=0x5a4d)throw new Exception("Invalid executable header.");
        source.Position=0x3c;long pe=reader.ReadUInt32();
        if(pe>source.Length-152)throw new Exception("Invalid executable header.");
        source.Position=pe;
        if(reader.ReadUInt32()!=0x4550)throw new Exception("Invalid executable header.");
        source.Position=pe+24;ushort kind=reader.ReadUInt16();
        if(kind!=0x10b&&kind!=0x20b)throw new Exception("Invalid executable format.");
        source.Position=pe+24+(kind==0x20b?112:96)+32;
        long certificate=reader.ReadUInt32(),certificateSize=reader.ReadUInt32();
        long end=source.Length;
        if(certificate!=0||certificateSize!=0){
            if(certificate<256||certificateSize<8||certificate+certificateSize!=source.Length)throw new Exception("Invalid signature boundary.");
            end=certificate;
        }
        // Authenticode appends its certificate after up to seven alignment bytes.
        for(int padding=0;padding<=7;padding++){
            long footer=end-padding-64;
            if(footer<256)continue;
            source.Position=footer;
            if(Encoding.ASCII.GetString(reader.ReadBytes(16))!="BWSETUP-PAYLOAD1")continue;
            source.Position=end-padding;
            bool zero=true;for(int i=0;i<padding;i++)if(reader.ReadByte()!=0)zero=false;
            if(zero)return footer;
        }
        throw new Exception("Installer payload is invalid.");
    }
#if PREVIEW
    static void Assert(bool condition,string message) {if(!condition)throw new Exception(message);}
    static void TestUpdates(){
        string root=Path.Combine(Path.GetTempPath(),"업데이트 시험");
        var user=InstalledClient.Validate(false,root+"\\","3.1.3","vbcable,desktopicon",path=>path==root);
        var machine=InstalledClient.Validate(true,root,"3.1.3","",path=>true);
        Assert(InstalledClient.Select(null,null)==null,"No existing installation");
        Assert(InstalledClient.Select(user,machine).Problem=="conflict","Block duplicate registrations");
        Assert(InstalledClient.Validate(false,root,"4.0",null,path=>true).Problem=="currentVersion","Block same version");
        Assert(InstalledClient.Validate(false,root,"3.1.3",null,path=>false).Problem!=null,"Block missing app");
        foreach(string ver in InstalledClient.UpgradeVersions){
            var found=InstalledClient.Validate(false,root,ver,null,path=>true);
            Assert(found.Problem==null&&found.SourceVersion==ver,"Accept known version "+ver);
            Assert(InstalledClient.Unchanged(user,found)==(ver==user.SourceVersion),"Reject version changes");
        }
        foreach(string other in new[]{"3.1.0","1.10.1-rc2","3.1.4",null,"","0.0.0"})
            Assert(InstalledClient.Validate(false,root,other,null,path=>true).Problem!=null,"Block other versions");
        foreach(string malformed in new[]{"",null,@"C:\",@"\\server\app",@"C:\app\..\test","relative"})
            Assert(InstalledClient.Validate(false,malformed,"3.1.3",null,path=>true).Problem!=null,"Untrusted path");
        Assert(!InstalledClient.Unchanged(user,machine)&&!InstalledClient.Unchanged(null,user)&&!InstalledClient.Unchanged(user,null),"Scope and registration changes");
        Assert(!InstalledClient.Unchanged(user,InstalledClient.Validate(false,root+"x","3.1.3",null,path=>true)),"Folder changes");
        foreach(var entry in new[]{user,machine})using(var w=new SetupWizard(entry)){
            for(int language=0;language<5;language++){
                w.page=0;w.lang=language;w.accepted=false;w.Render();
                Assert(w.UpdateMode&&w.allUsers==entry.Machine&&w.destination==root,"Original scope and directory");
                Assert(w.current==null&&w.all==null,"No change of scope");
                Assert(w.body.Controls.OfType<Label>().Count(c=>c.Text.Contains(entry.SourceVersion))==1,"One source version on welcome page");
                w.Navigate(1);Assert(!w.next.Enabled,"License still required");w.agreement.Checked=true;w.Navigate(1);
                Assert(w.next.Text==w.T("update")&&w.folder.ReadOnly&&w.folder.Text==root,"Update confirmation");
                Assert(!w.installCable&&!w.aliasCable&&w.cable==null&&w.desktopShortcut==entry.Desktop,"No cable changes");
                w.Navigate(-1);w.Navigate(1);Assert(w.destination==root,"Keep path after back");
                w.page=5;w.Render();Assert(w.heading.Text==w.T("updating"),"Update status");
                w.installed=true;w.page=6;w.Render();Assert(w.heading.Text==w.T("updated"),"Update completion");
            }
        }
        using(var blocked=new SetupWizard(InstalledClient.Select(user,machine))){
            blocked.Navigate(1);Assert(!blocked.next.Enabled&&blocked.page==0,"Prevent duplicate installation");
        }
    }
    void TestPages() {
        Assert(RequiredSpace>SetupPayloadInfo.PayloadBytes,"Space check must include the full payload and headroom");
        Assert(SetupPayloadInfo.RequiredGB==(RequiredSpace/1000000000.0).ToString("0.0",CultureInfo.InvariantCulture),"Displayed space must match the actual check");
        for(int l=0;l<5;l++) {
            lang=l;page=0;allUsers=false;accepted=false;destination=DefaultPath(false);Render();
            Assert(languages.Items.Cast<string>().SequenceEqual(SetupText.Names),"Language names must not include recommendations");
            Assert(body.Controls.OfType<Label>().All(x=>x.Left==languages.Left)&&current.Left==languages.Left,"First page alignment");
            all.Checked=true;Assert(destination==DefaultPath(true),"All-users destination");
            current.Checked=true;Assert(destination==DefaultPath(false),"Current-user destination");
            Navigate(1);Assert(page==1&&!next.Enabled,"Agreement must be required");
            Assert(next.BackColor==Color.FromArgb(185,199,218),"Disabled button must be blue-gray");
            Assert(agreement.Right==body.ClientSize.Width,"Agreement must be right-aligned");
            Assert(!subheading.Visible&&body.Top>=logo.Bottom,"License is clear of the header");
            var frame=(Panel)body.Controls["licenseFrame"];
            var license=frame.Controls.OfType<TextBox>().Single();
            Assert(frame.Right==agreement.Right&&frame.BorderStyle==BorderStyle.FixedSingle,"Shared license/agreement right edge");
            Assert(license.BorderStyle==BorderStyle.None&&license.Dock==DockStyle.Fill&&license.ScrollBars==ScrollBars.Vertical,"Scrollbar enclosed by outer frame");
            Navigate(1);Assert(page==1,"Cannot skip agreement");
            agreement.Checked=true;Assert(next.Enabled&&next.BackColor==Ink,"Enabled button color");
            Navigate(1);Assert(page==2&&next.Text==T("install"),"Install directly from combined options page");
            Assert(cable.Checked&&rename.Checked&&!desktop.Checked,"Default options");
            var divider=body.Controls["optionDivider"];
            Assert(cableNotice.Text==T("cableNotice")&&cableNotice.Links.Count==1&&Equals(cableNotice.Links[0].LinkData,CableWebsite),"Donationware notice and official source");
            Assert(cableNotice.Top>=desktop.Bottom&&cableNotice.Bottom<divider.Top&&divider.Top<folder.Top,"Donationware notice fits below options");
            Assert(TextRenderer.MeasureText(cableNotice.Text,cableNotice.Font,new Size(cableNotice.Width,Int32.MaxValue),TextFormatFlags.WordBreak).Height<=cableNotice.Height,"Donationware notice text fits");
            for(int toggle=0;toggle<3;toggle++) {
                cable.Checked=false;Assert(!cableNotice.Visible&&divider.Top==194,"Unchecked cable hides notice");
                cable.Checked=true;Assert(cableNotice.Visible==body.Visible&&divider.Top==210,"Checked cable restores notice");
            }
            Assert(cable.Top<folder.Top&&rename.Top<folder.Top&&desktop.Top<folder.Top,"Tasks above folder");
            Assert(folder.Bottom<body.Height&&desktop.Bottom<folder.Top,"Combined layout bounds");
            cable.Checked=false;rename.Checked=false;desktop.Checked=true;folder.Text=Path.Combine(DefaultPath(false),"Custom");
            string custom=folder.Text;Navigate(-1);Assert(page==1,"Back to license");Navigate(1);
            Assert(page==2&&!cable.Checked&&!rename.Checked&&desktop.Checked&&folder.Text==custom,"Options survive navigation");
            Assert(!cableNotice.Visible&&body.Controls["optionDivider"].Top==194,"Deselected notice stays hidden after navigation");
            SavePage();Assert(!installCable&&!aliasCable&&desktopShortcut&&destination==custom,"Installer gets current options");
            using(var d=CreateCancelDialog()) {
                Assert(d.Text==T("cancelTitle")&&d.AcceptButton==null,"Cancel title / no mouse snap default");
                Assert(d.Controls.OfType<PictureBox>().Single().Image==sadCharacter,"Sad character resource");
                Assert(d.Controls.OfType<Label>().All(x=>x.Left==204&&x.Right<=d.ClientSize.Width),"Cancel text layout");
            }
            installCable=true;aliasCable=true;desktopShortcut=false;
            page=5;Render();
            Assert(progressText.Top==201&&progressText.Top>progress.Bottom,"Status below progress bar");
            Assert(!body.Controls.OfType<Label>().Any(x=>x.Text==T("admin")),"No administrator notice during install");
            installed=true;diagnostic="";restart=false;cancelRequested=false;page=6;Render();
            Assert(next.Left==cancel.Left&&!cancel.Visible,"Finish occupies rightmost slot");
            Assert(launch!=null&&launch.Right<=body.Width&&launch.Bottom<=body.Height&&body.Top>=heading.Bottom&&body.Bottom<footer.Top,"Launch checkbox fits below completion title");
        }
    }
    public void CapturePreview(string output,int language,int targetPage,bool machine,bool accept=true,bool useCable=true) {
        if(targetPage==6){installed=true;diagnostic="";restart=false;cancelRequested=false;}
        lang=language;allUsers=machine;destination=DefaultPath(machine);accepted=accept;installCable=useCable;page=targetPage;Render();
        if(page==5){progressText.Text=T("files");progress.Value=350;}
        Show();Application.DoEvents();
        if(page==2)Assert(cableNotice.Visible==useCable,"Rendered donationware notice visibility");
        using(var bmp=new Bitmap(Width,Height)){DrawToBitmap(bmp,new Rectangle(0,0,Width,Height));bmp.Save(output);}
    }
    public void CaptureCancel(string output,int language) {
        lang=language;page=0;Render();
        using(var dialog=CreateCancelDialog()) {
            dialog.Show();Application.DoEvents();
            using(var bmp=new Bitmap(dialog.Width,dialog.Height)){dialog.DrawToBitmap(bmp,new Rectangle(0,0,dialog.Width,dialog.Height));bmp.Save(output);}
            dialog.Close();
        }
    }
#endif
    [STAThread] static void Main(string[] args) {
#if !PREVIEW
        if(args.Length>0&&args[0]=="--approved-worker"){
            Environment.ExitCode=SetupAdmin.RunApproved(args,ExtractApproved);
            return;
        }
#endif
        Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
#if PREVIEW
        if(args.Length==2&&args[0]=="--probe-registration"){
            using(var w=new SetupWizard()){
                var registered=w.previous;
                File.WriteAllText(args[1],w.json.Serialize(new {update=w.UpdateMode,
                    blocked=w.Blocked, machine=w.allUsers, registered=registered!=null,
                    path_matches=registered!=null&&registered.Folder==w.destination,
                    audio=w.installCable||w.aliasCable}));
            }
            return;
        }
        if(args.Length==3&&args[0]=="--verify-payload"){
            try{using(var w=new SetupWizard())w.ExtractEngineFrom(args[1],args[2]);}
            catch(Exception error){File.WriteAllText(args[2]+".error.txt",error.GetType().FullName+"\n"+error.Message+"\n"+error.StackTrace);Environment.ExitCode=1;}
            return;
        }
        if(args.Length>0&&args[0]=="--capture") {Directory.CreateDirectory(args[1]);using(var w=new SetupWizard(null)){
            for(int l=0;l<5;l++) {
                for(int p=0;p<3;p++)w.CapturePreview(Path.Combine(args[1],SetupText.Codes[l]+"-"+p+".png"),l,p,false);
                w.CapturePreview(Path.Combine(args[1],SetupText.Codes[l]+"-cable-off.png"),l,2,false,true,false);
                w.CapturePreview(Path.Combine(args[1],SetupText.Codes[l]+"-license-disabled.png"),l,1,false,false);
                w.CaptureCancel(Path.Combine(args[1],SetupText.Codes[l]+"-cancel.png"),l);
                w.CapturePreview(Path.Combine(args[1],SetupText.Codes[l]+"-installing.png"),l,5,false);
                w.CapturePreview(Path.Combine(args[1],SetupText.Codes[l]+"-finished.png"),l,6,false);
            }
            w.CapturePreview(Path.Combine(args[1],"all-users.png"),1,2,true);
        }return;}
        if(args.Length>0&&args[0]=="--self-test") {
            foreach(var code in AudioSetupText.Codes)for(int l=0;l<5;l++) {
                string message=AudioSetupText.Format(code,l,"test-log.json");
                Assert(!String.IsNullOrWhiteSpace(message)&&message.Contains("test-log.json")&&!message.Contains("{path}"),"Audio error localization: "+code);
            }
            for(int l=0;l<5;l++)Assert(AudioSetupText.Format("unknown-code",l,"log")==AudioSetupText.Format("failed",l,"log"),"Unknown audio code fallback");
            foreach(var parent in new[]{@"D:\",@"D:\Tools\앱",@"D:\Folder with spaces\"}) {
                var expected=Path.Combine(parent,Product);
                Assert(ProductDestination(parent)==expected,"Browse appends product folder");
                Assert(ProductDestination(expected)==expected,"Product folder is not duplicated");
                Assert(ProductDestination(expected+"\\")==expected,"Trailing separator is safe");
            }
            Assert(ProductDestination(@"D:\BLACKWHALE RVCv2 CLIENT")==@"D:\BLACKWHALE RVCv2 CLIENT","Product folder case-insensitive");
            if(SetupText.Detect("ko-KR")!=1||SetupText.Detect("ja-JP")!=2||SetupText.Detect("zh-Hans")!=3||SetupText.Detect("zh-HK")!=4||SetupText.Detect("fr-FR")!=0||SetupText.Detect(null)!=0)throw new Exception("Language detection failed");
            foreach(var k in SetupText.Keys)for(int l=0;l<5;l++)if(String.IsNullOrWhiteSpace(SetupText.Get(k,l)))throw new Exception("Missing translation");
            if(!DefaultPath(true).StartsWith(Environment.GetEnvironmentVariable("ProgramW6432"))||!DefaultPath(false).StartsWith(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData)))throw new Exception("Scope path failed");
            using(var w=new SetupWizard(null))w.TestPages();TestUpdates();return;
        }
#endif
        Application.Run(new SetupWizard());
    }
}

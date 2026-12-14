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
[assembly: AssemblyVersion("3.1.3.0")]
[assembly: AssemblyFileVersion("3.1.3.0")]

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
        {"setup",new[]{"Setup","설치","セットアップ","安装","安裝"}},
        {"language",new[]{"Choose your language","언어를 선택하세요","言語を選択してください","请选择语言","請選擇語言"}},
        {"scope",new[]{"Install for","설치 대상","インストール対象","安装范围","安裝範圍"}},
        {"user",new[]{"Only me","현재 사용자","現在のユーザー","仅当前用户","僅目前使用者"}},
        {"all",new[]{"All users","전체 사용자","すべてのユーザー","所有用户","所有使用者"}},
        {"admin",new[]{"All users requires Windows administrator approval.","전체 사용자 설치에는 Windows 관리자 승인이 필요합니다.","すべてのユーザーへのインストールには管理者の承認が必要です。","为所有用户安装需要 Windows 管理员批准。","為所有使用者安裝需要 Windows 管理員核准。"}},
        {"next",new[]{"Next","다음","次へ","下一步","下一步"}},
        {"back",new[]{"Back","뒤로","戻る","上一步","上一步"}},
        {"cancel",new[]{"Cancel","취소","キャンセル","取消","取消"}},
        {"cancelTitle",new[]{"Confirm cancellation","설치 취소 확인","インストール中止の確認","确认取消安装","確認取消安裝"}},
        {"license",new[]{"License agreement","라이선스 계약","ライセンス契約","许可协议","授權合約"}},
        {"agreeHint",new[]{"You must accept the agreement before continuing.","계속하기 전에 계약 조건에 동의해야 합니다.","続行するには契約条件に同意する必要があります。","继续之前，您必须同意协议条款。","繼續之前，您必須同意合約條款。"}},
        {"agree",new[]{"I accept the agreement","계약에 동의합니다","契約に同意します","我同意协议","我同意合約"}},
        {"location",new[]{"Destination folder","대상 위치 선택","インストール先","选择目标位置","選擇目標位置"}},
        {"folder",new[]{"Install in the following folder:","다음 폴더에 설치합니다:","次のフォルダーにインストールします：","安装到以下文件夹：","安裝到以下資料夾："}},
        {"browse",new[]{"Browse…","찾아보기…","参照…","浏览…","瀏覽…"}},
        {"space",new[]{"At least {0} GB of free space is required.","최소 {0}GB의 여유 공간이 필요합니다.","最低 {0} GB の空き容量が必要です。","至少需要 {0} GB 可用空间。","至少需要 {0} GB 可用空間。"}},
        {"tasks",new[]{"Additional tasks","추가 작업 선택","追加タスク","选择附加任务","選擇附加工作"}},
        {"options",new[]{"Installation options","설치 옵션","インストール設定","安装选项","安裝選項"}},
        {"cable",new[]{"Install virtual audio cable (VB-Cable)","가상 오디오 케이블(VB-Cable) 설치","仮想オーディオケーブル (VB-Cable) をインストール","安装虚拟音频线缆 (VB-Cable)","安裝虛擬音訊線纜 (VB-Cable)"}},
        {"cableNotice",new[]{"VB-CABLE is Donationware provided by VB-Audio Software. https://www.vb-cable.com\r\nIf you find it useful, you can support the developer by donating or purchasing a license.","VB-CABLE은 VB-Audio Software가 제공하는 Donationware입니다. https://www.vb-cable.com\r\n유용하게 사용했다면 기부 또는 라이선스 구매로 개발사를 지원할 수 있습니다.","VB-CABLE は VB-Audio Software が提供する Donationware です。https://www.vb-cable.com\r\n役に立った場合は、寄付またはライセンス購入で開発元を支援できます。","VB-CABLE 是 VB-Audio Software 提供的 Donationware。https://www.vb-cable.com\r\n如果您觉得有用，可以通过捐款或购买许可证支持开发者。","VB-CABLE 是 VB-Audio Software 提供的 Donationware。https://www.vb-cable.com\r\n如果您覺得有用，可以透過捐款或購買授權支持開發者。"}},
        {"rename",new[]{"Change virtual audio cable display names","가상 오디오 케이블 표시명 변경","仮想オーディオケーブルの表示名を変更","更改虚拟音频线缆显示名称","變更虛擬音訊線纜顯示名稱"}},
        {"desktop",new[]{"Create a desktop shortcut","바탕 화면에 바로가기 만들기","デスクトップにショートカットを作成","创建桌面快捷方式","建立桌面捷徑"}},
        {"install",new[]{"Install","설치","インストール","安装","安裝"}},
        {"working",new[]{"Installing","설치 중","インストール中","正在安装","正在安裝"}},
        {"approval",new[]{"Waiting for administrator approval…","관리자 승인을 기다리고 있습니다…","管理者の承認を待っています…","正在等待管理员批准…","正在等待管理員核准…"}},
        {"extract",new[]{"Preparing and verifying installation files…","설치 파일을 준비하고 검증하고 있습니다…","インストールファイルを準備・検証しています…","正在准备并验证安装文件…","正在準備並驗證安裝檔案…"}},
        {"files",new[]{"Installing the program.","프로그램을 설치하고 있습니다.","プログラムをインストールしています。","正在安装程序。","正在安裝程式。"}},
        {"preferences",new[]{"Applying language and audio options…","언어와 오디오 옵션을 적용하고 있습니다…","言語とオーディオ設定を適用しています…","正在应用语言和音频选项…","正在套用語言與音訊選項…"}},
        {"done",new[]{"Installation complete","설치 완료","インストール完了","安装完成","安裝完成"}},
        {"doneHint",new[]{"Blackwhale RVCv2 Client is ready.","Blackwhale RVCv2 Client 설치를 완료했습니다.","Blackwhale RVCv2 Client のインストールが完了しました。","Blackwhale RVCv2 Client 已安装完成。","Blackwhale RVCv2 Client 已安裝完成。"}},
        {"open",new[]{"Open Blackwhale RVCv2 Client","Blackwhale RVCv2 Client 실행","Blackwhale RVCv2 Client を起動","启动 Blackwhale RVCv2 Client","啟動 Blackwhale RVCv2 Client"}},
        {"finish",new[]{"Finish","마침","完了","完成","完成"}},
        {"error",new[]{"Setup could not finish","설치를 완료하지 못했습니다","セットアップを完了できませんでした","未能完成安装","未能完成安裝"}},
        {"warning",new[]{"Installed — check options","설치 완료 · 옵션 확인 필요","インストール完了 · 設定の確認","安装完成 · 请检查选项","安裝完成 · 請檢查選項"}},
        {"cancelQuestion",new[]{"Cancel setup?\nInstallation will not be completed.","설치를 취소하시겠습니까?\n설치가 완료되지 않습니다.","セットアップを中止しますか？\nインストールは完了しません。","要取消安装吗？\n安装将不会完成。","要取消安裝嗎？\n安裝將不會完成。"}},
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
    public SetupWizard() {
        lang=SetupText.Detect(CultureInfo.CurrentUICulture.Name);
        AutoScaleMode=AutoScaleMode.Dpi; AutoScaleDimensions=new SizeF(96,96);
        ClientSize=new Size(800,570); MinimumSize=Size; MaximumSize=Size;
        FormBorderStyle=FormBorderStyle.FixedSingle; MaximizeBox=false; StartPosition=FormStartPosition.CenterScreen;
        Font=new Font("Segoe UI",10); BackColor=Color.White; ForeColor=Ink;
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
        destination=DefaultPath(false); Render();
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
        body.Bounds=new Rectangle(32,132,736,352);body.Visible=true;logo.Bounds=new Rectangle(700,20,64,70);
        heading.Bounds=new Rectangle(32,28,642,36);subheading.Visible=true;subheading.Text="";
        Text=Product+" v.3.1.3 — "+T("setup");
        back.Text=T("back");next.Text=T(page==2?"install":page==6?"finish":"next");cancel.Text=T("cancel");
        next.Left=page==6?cancel.Left:532;
        back.Visible=page>0&&page<=2;next.Visible=page!=5;cancel.Visible=page!=6;next.Enabled=true;
        footerStatus.Text=page<=2?(page+1)+" / 3":"";
        if(page==0) {
            heading.Visible=false;subheading.Visible=false;body.Bounds=new Rectangle(300,70,468,400);logo.Bounds=new Rectangle(50,120,208,270);
            LabelAt(body,"Blackwhale RVCv2",0,4,450,38,true).Font=new Font(Font.FontFamily,22,FontStyle.Bold);
            LabelAt(body,"Client v.3.1.3",0,47,450,30).ForeColor=Muted;
            LabelAt(body,T("language"),0,106,440,30);
            languages=new ComboBox{Bounds=new Rectangle(0,143,410,35),DropDownStyle=ComboBoxStyle.DropDownList,IntegralHeight=true,Font=new Font(Font.FontFamily,11)};
            foreach(string name in SetupText.Names)languages.Items.Add(name);
            languages.SelectedIndex=lang;languages.SelectedIndexChanged+=(s,e)=>{if(!changing){SavePage();lang=languages.SelectedIndex;Render();}};body.Controls.Add(languages);
            LabelAt(body,T("scope"),0,214,440,30,true);
            current=new RadioButton{Text=T("user"),Bounds=new Rectangle(0,254,190,32),Checked=!allUsers};
            all=new RadioButton{Text=T("all"),Bounds=new Rectangle(205,254,230,32),Checked=allUsers};
            all.CheckedChanged+=(s,e)=>{if(!changing){allUsers=all.Checked;destination=DefaultPath(allUsers);}};
            body.Controls.Add(current);body.Controls.Add(all);LabelAt(body,T("admin"),0,302,435,65).ForeColor=Muted;
        } else {
            heading.Visible=true;
            heading.Text=T(page==1?"license":page==2?"options":page==5?"working":"done");
            if(page==1) {
                subheading.Text=T("agreeHint");
                // The native text-box scrollbar can paint outside its own border.
                // A separate enclosing frame contains both the text and scrollbar.
                var licenseFrame=new Panel{Name="licenseFrame",Bounds=new Rectangle(0,0,736,288),BorderStyle=BorderStyle.FixedSingle,Padding=new Padding(6,5,2,5),BackColor=Color.FromArgb(248,250,253)};
                var license=new TextBox{Multiline=true,ReadOnly=true,ScrollBars=ScrollBars.Vertical,Dock=DockStyle.Fill,BackColor=licenseFrame.BackColor,Font=new Font(Font.FontFamily,9),BorderStyle=BorderStyle.None};
                using(var reader=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("license.txt"),Encoding.UTF8))license.Text=reader.ReadToEnd().Replace("\r\n","\n").Replace("\n","\r\n");
                licenseFrame.Controls.Add(license);body.Controls.Add(licenseFrame);agreement=CheckAt(T("agree"),308,accepted);
                agreement.Width=agreement.GetPreferredSize(Size.Empty).Width;
                agreement.Left=body.ClientSize.Width-agreement.Width;
                agreement.CheckedChanged+=(s,e)=>next.Enabled=agreement.Checked;next.Enabled=accepted;
            } else if(page==2) {
                // Three decisions on one page. Keep the path close to Install.
                subheading.Visible=false;body.Bounds=new Rectangle(32,108,736,376);
                LabelAt(body,T("tasks"),0,0,736,28,true);
                cable=CheckAt(T("cable"),34,installCable);rename=CheckAt(T("rename"),78,aliasCable);desktop=CheckAt(T("desktop"),122,desktopShortcut);
                cableNotice=new LinkLabel{Text=T("cableNotice"),Bounds=new Rectangle(28,160,708,42),Font=new Font(Font.FontFamily,9),ForeColor=Muted,LinkColor=Ink,ActiveLinkColor=Ink,LinkBehavior=LinkBehavior.HoverUnderline,UseMnemonic=false,Visible=cable.Checked};
                cableNotice.Links.Clear();cableNotice.Links.Add(cableNotice.Text.IndexOf(CableWebsite,StringComparison.Ordinal),CableWebsite.Length,CableWebsite);
                cableNotice.LinkClicked+=(s,e)=>{try{Process.Start(new ProcessStartInfo(CableWebsite){UseShellExecute=true});}catch(Exception ex){ShowNotice(ex.Message);}};
                body.Controls.Add(cableNotice);
                var optionDivider=new Panel{Name="optionDivider",Bounds=new Rectangle(0,cable.Checked?210:194,736,1),BackColor=Border};body.Controls.Add(optionDivider);
                cable.CheckedChanged+=(s,e)=>{cableNotice.Visible=cable.Checked;optionDivider.Top=cable.Checked?210:194;};
                LabelAt(body,T("location"),0,219,736,28,true);
                LabelAt(body,T("folder"),0,260,736,24);
                folder=new TextBox{Text=destination,Bounds=new Rectangle(0,295,590,32),Font=new Font(Font.FontFamily,11)};body.Controls.Add(folder);
                var browse=ButtonAt(body,608,289,128,38,()=>{using(var d=new FolderBrowserDialog()){d.SelectedPath=folder.Text;d.Description=T("location");if(d.ShowDialog(this)==DialogResult.OK)folder.Text=ProductDestination(d.SelectedPath);}});browse.Text=T("browse");
                LabelAt(body,String.Format(T("space"),SetupPayloadInfo.RequiredGB),0,342,736,27).ForeColor=Muted;
            } else if(page==5) {
                progress=new ProgressBar{Bounds=new Rectangle(0,143,736,22),Maximum=1000};body.Controls.Add(progress);
                progressText=LabelAt(body,T("extract"),0,201,736,60);progressText.ForeColor=Muted;
            } else {
                heading.Text=T(diagnostic.Length>0?(installed?"warning":"error"):cancelRequested?"cancelled":"done");
                subheading.Text=installed?T("doneHint"):"";
                if(diagnostic.Length>0){var details=new TextBox{Multiline=true,ReadOnly=true,ScrollBars=ScrollBars.Vertical,Bounds=new Rectangle(0,0,736,236),Text=diagnostic};body.Controls.Add(details);}
                else if(restart)LabelAt(body,T("reboot"),0,0,736,70);
                if(!cancelRequested&&diagnostic.Length==0&&!restart)launch=CheckAt(T("open"),315,true);
            }
        }
        changing=false;ResumeLayout(true);
    }
    void Navigate(int direction) {
        if(page==6){if(launch!=null&&launch.Checked)Process.Start(new ProcessStartInfo(Path.Combine(destination,"BlackwhaleRVC.exe")){WorkingDirectory=destination,UseShellExecute=true});allowClose=true;Close();return;}
        SavePage();if(direction>0&&page==1&&!accepted)return;
        if(direction>0&&page==2){try{
            destination=Path.GetFullPath(destination);if(!Path.IsPathRooted(destination)||destination.StartsWith("\\\\")||destination.TrimEnd('\\')==Path.GetPathRoot(destination).TrimEnd('\\')||destination.Contains('"')||destination.Length>150)throw new Exception(T("pathError"));
            if(File.Exists(Path.Combine(destination,"rvc-build.json")))throw new Exception("This is a development installation. Choose a separate folder.");
            var drive=new DriveInfo(Path.GetPathRoot(destination));if(drive.AvailableFreeSpace<RequiredSpace)throw new Exception(T("disk"));
        }catch(Exception ex){ShowNotice(ex.Message);return;}}
        if(direction>0&&page==2){StartInstall();return;}
        page+=direction;Render();
    }
    Form CreateCancelDialog() {
        var dialog=new Form{Text=T("cancelTitle"),ClientSize=new Size(580,242),StartPosition=FormStartPosition.CenterParent,FormBorderStyle=FormBorderStyle.FixedDialog,MaximizeBox=false,MinimizeBox=false,ShowInTaskbar=false,Font=Font,BackColor=Color.White,Icon=Icon};
        dialog.Controls.Add(new PictureBox{Image=sadCharacter,SizeMode=PictureBoxSizeMode.Zoom,Bounds=new Rectangle(24,18,156,156)});
        string[] lines=T("cancelQuestion").Split('\n');
        LabelAt(dialog,lines[0],204,66,352,30,true);
        LabelAt(dialog,lines[1],204,108,352,30).ForeColor=Muted;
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
            LabelAt(dialog,message,24,24,492,140);var b=ButtonAt(dialog,400,180,116,38,()=>dialog.Close());b.Text=T("finish");dialog.ShowDialog(this);
        }
    }
    void RequestCancel() {
        if(postInstall)return;
        if(cancelRequested||!AskCancel())return;
        if(!busy){allowClose=true;Close();return;}
        cancelRequested=true;if(cancellation!=null)cancellation.Set();cancel.Enabled=false;if(progressText!=null)progressText.Text=T("cancelling");
    }
    void SetStatus(string key,int value) { if(IsDisposed||!IsHandleCreated)return;BeginInvoke((Action)(()=>{if(!cancelRequested)progressText.Text=T(key);progress.Value=Math.Max(0,Math.Min(1000,value));})); }
    protected override void WndProc(ref Message m) {
        if(m.Msg==0x8029 && progress!=null && busy){long total=m.LParam.ToInt64();if(total>0)progress.Value=Math.Max(180,Math.Min(900,180+(int)(720.0*m.WParam.ToInt64()/total)));}
        base.WndProc(ref m);
    }
    static string Quote(string s){return "\""+s.Replace("\"","")+"\"";}
    async void StartInstall() {
#if PREVIEW
        ShowNotice("PREVIEW — installation and audio changes are disabled.");return;
#else
        try {using(var mutex=Mutex.OpenExisting("BlackwhaleRVCv2Client")){ShowNotice(T("running"));return;}} catch(WaitHandleCannotBeOpenedException){}
        catch(UnauthorizedAccessException){ShowNotice(T("running"));return;}
        // Remain on the options page during approval; the installation progress
        // page appears only after consent, not while asking the user to approve.
        busy=true;back.Enabled=false;next.Enabled=false;
        if(allUsers||installCable||aliasCable)footerStatus.Text=T("approval");
        try { await Task.Run((Action)Install); }
        catch(OperationCanceledException){cancelRequested=true;}
        catch(Exception ex){diagnostic=ex.Message;}
        finally {
            busy=false;postInstall=false;finished=true;StopAdmin();if(engine!=null)engine.Dispose();if(cancellation!=null)cancellation.Dispose();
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
        string eventName="Global\\BlackwhaleSetupCancel-"+Guid.NewGuid().ToString("N");
        var eventSecurity=new EventWaitHandleSecurity();
        eventSecurity.AddAccessRule(new EventWaitHandleAccessRule(WindowsIdentity.GetCurrent().User,EventWaitHandleRights.FullControl,AccessControlType.Allow));
        eventSecurity.AddAccessRule(new EventWaitHandleAccessRule(new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid,null),EventWaitHandleRights.Synchronize,AccessControlType.Allow));
        bool created;cancellation=new EventWaitHandle(false,EventResetMode.ManualReset,eventName,out created,eventSecurity);
        if(cancelRequested){cancellation.Set();throw new OperationCanceledException();}
        string hwnd=Invoke((Func<string>)(()=>Handle.ToInt64().ToString(CultureInfo.InvariantCulture))) as string;
        // Approval happens before copying/verifying the multi-GB engine.
        if(allUsers||installCable||aliasCable)StartAdmin(eventName,hwnd);
        if(cancelRequested)throw new OperationCanceledException();
        Invoke((Action)(()=>{page=5;Render();}));
        ExtractEngine(payload);
        if(cancelRequested)throw new OperationCanceledException();
        string engineLog=Path.Combine(session,"engine.log");
        string args="/VERYSILENT /SUPPRESSMSGBOXES /SP- /NORESTART /RESTARTEXITCODE=3010 /MANAGED=1 /CLIENTLANG="+SetupText.Codes[lang]+" /CANCELEVENT="+eventName+" /PROGRESSHWND="+hwnd+" /LOG="+Quote(engineLog)+
            " /DIR="+Quote(destination)+" /TASKS="+Quote(desktopShortcut?"desktopicon":"")+(allUsers?" /ALLUSERS":" /CURRENTUSER");
        SetStatus("files",180);
        using(var locked=new FileStream(payload,FileMode.Open,FileAccess.Read,FileShare.Read)) {
            int exitCode;
            if(allUsers)exitCode=AdminCall("engine","");
            else{
                var start=new ProcessStartInfo(payload,args){WorkingDirectory=session,UseShellExecute=false,CreateNoWindow=true,WindowStyle=ProcessWindowStyle.Hidden};
                engine=Process.Start(start);engine.WaitForExit();exitCode=engine.ExitCode;
            }
            string logDir=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"NewRVCv2 Realtime Client","logs");Directory.CreateDirectory(logDir);
            if(File.Exists(engineLog))File.Copy(engineLog,Path.Combine(logDir,"installer-"+DateTime.Now.ToString("yyyyMMdd-HHmmss")+".log"),true);
            if(exitCode!=0&&exitCode!=3010){if(cancelRequested)throw new OperationCanceledException();throw new Exception("Installation engine exit code: "+exitCode);}
            restart=exitCode==3010;
        }
        // Commit completed: cancellation must no longer promise to undo files.
        installed=true;postInstall=true;cancelRequested=false;BeginInvoke((Action)(()=>cancel.Enabled=false));SetStatus("preferences",930);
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
        string worker=Path.Combine(session,"Blackwhale RVCv2 Client Setup.exe");
        using(var input=Assembly.GetExecutingAssembly().GetManifestResourceStream("setup-admin.exe"))using(var output=new FileStream(worker,FileMode.CreateNew,FileAccess.Write,FileShare.None))input.CopyTo(output);
        string pipeName="BlackwhaleSetup-"+Guid.NewGuid().ToString("N"),token=Guid.NewGuid().ToString("N");
        var security=new PipeSecurity();security.SetAccessRuleProtection(true,false);
        security.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.NetworkSid,null),PipeAccessRights.FullControl,AccessControlType.Deny));
        foreach(var sid in new[]{WindowsIdentity.GetCurrent().User,new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid,null),new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null)})security.AddAccessRule(new PipeAccessRule(sid,PipeAccessRights.FullControl,AccessControlType.Allow));
        adminPipe=new NamedPipeServerStream(pipeName,PipeDirection.InOut,1,PipeTransmissionMode.Byte,PipeOptions.Asynchronous,4096,4096,security);
        try{adminWorker=Process.Start(new ProcessStartInfo(worker,pipeName+" "+Process.GetCurrentProcess().Id+" "+token){Verb="runas",UseShellExecute=true,WindowStyle=ProcessWindowStyle.Hidden,WorkingDirectory=session});}
        catch(Win32Exception ex){if(ex.NativeErrorCode==1223)throw new OperationCanceledException();throw;}
        var pending=adminPipe.BeginWaitForConnection(null,null);var clock=Stopwatch.StartNew();
        while(!pending.AsyncWaitHandle.WaitOne(100)){if(adminWorker.HasExited||clock.Elapsed.TotalSeconds>35)throw new Exception("Approved setup worker failed to connect");}
        adminPipe.EndWaitForConnection(pending);pending.AsyncWaitHandle.Close();uint pid;
        if(!GetNamedPipeClientProcessId(adminPipe.SafePipeHandle.DangerousGetHandle(),out pid)||pid!=adminWorker.Id)throw new Exception("Unexpected setup worker");
        adminReader=new BinaryReader(adminPipe,Encoding.UTF8,true);adminWriter=new BinaryWriter(adminPipe,Encoding.UTF8,true);
        if(adminReader.ReadString()!=token)throw new Exception("Invalid setup handshake");
        AdminCall("configure",json.Serialize(new{destination=destination,machine=allUsers,cable=installCable,alias=aliasCable,desktop=desktopShortcut,language=SetupText.Codes[lang],cancelEvent=cancelEvent,hwnd=hwnd}));
    }
    int AdminCall(string command,string payload){
        if(adminWorker==null||adminWorker.HasExited)throw new Exception("Approved setup worker is no longer available");
        adminWriter.Write(command);adminWriter.Write(payload);adminWriter.Flush();int code=adminReader.ReadInt32();string error=adminReader.ReadString();
        if(error.Length>0)throw new Exception(error);return code;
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
    void StopAdmin(){
        try{if(adminWriter!=null&&adminWorker!=null&&!adminWorker.HasExited)AdminCall("quit","");}catch{}
        if(adminReader!=null)adminReader.Dispose();if(adminWriter!=null)adminWriter.Dispose();if(adminPipe!=null)adminPipe.Dispose();
        if(adminWorker!=null){adminWorker.WaitForExit(5000);adminWorker.Dispose();}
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
    void ExtractEngine(string destinationFile) {
        ExtractEngineFrom(Application.ExecutablePath,destinationFile);
    }
    void ExtractEngineFrom(string executable,string destinationFile) {
        using(var source=File.OpenRead(executable))using(var reader=new BinaryReader(source)){
            long footer=FindPayloadFooter(source,reader);
            source.Position=footer+16;
            long offset=reader.ReadInt64(),length=reader.ReadInt64();byte[] digest=reader.ReadBytes(32);
            if(offset<4096||length<=0||length>footer||offset!=footer-length)throw new Exception("Installer payload is invalid.");
            long temporaryRequired=length+104857600L;
            if(String.Equals(Path.GetPathRoot(destinationFile),Path.GetPathRoot(destination),StringComparison.OrdinalIgnoreCase))temporaryRequired+=RequiredSpace;
            if(new DriveInfo(Path.GetPathRoot(destinationFile)).AvailableFreeSpace<temporaryRequired)throw new Exception(T("disk"));
            source.Position=offset;long done=0;var buffer=new byte[1048576];
            using(var output=new FileStream(destinationFile,FileMode.CreateNew,FileAccess.Write,FileShare.None))using(var hash=SHA256.Create()){
                while(done<length){if(cancelRequested)throw new OperationCanceledException();int n=source.Read(buffer,0,(int)Math.Min(buffer.Length,length-done));if(n==0)throw new EndOfStreamException();output.Write(buffer,0,n);hash.TransformBlock(buffer,0,n,null,0);done+=n;SetStatus("extract",(int)(done*180/length));}
                hash.TransformFinalBlock(new byte[0],0,0);if(!hash.Hash.SequenceEqual(digest))throw new Exception("Installer integrity check failed. Download the installer again.");
            }
        }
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
            Assert(launch!=null&&launch.Top==315&&launch.Bottom<=body.Height,"Launch checkbox lower but inside body");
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
        Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
#if PREVIEW
        if(args.Length==3&&args[0]=="--verify-payload"){
            try{using(var w=new SetupWizard())w.ExtractEngineFrom(args[1],args[2]);}
            catch(Exception error){File.WriteAllText(args[2]+".error.txt",error.GetType().FullName+"\n"+error.Message+"\n"+error.StackTrace);Environment.ExitCode=1;}
            return;
        }
        if(args.Length>0&&args[0]=="--capture") {Directory.CreateDirectory(args[1]);using(var w=new SetupWizard()){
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
            using(var w=new SetupWizard())w.TestPages();return;
        }
#endif
        Application.Run(new SetupWizard());
    }
}

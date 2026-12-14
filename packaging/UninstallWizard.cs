using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;
[assembly: AssemblyTitle("Blackwhale RVCv2 Client Uninstall")]
[assembly: AssemblyProduct("Blackwhale RVCv2 Client")]
[assembly: AssemblyCopyright("© 2026 Studio Blackwhale · MIT-licensed code")]
[assembly: AssemblyVersion("3.1.3.0")]

// Interactive entry point only. Inno's QuietUninstallString remains available
// for managed deployments. Never change the user's global SnapToDefault setting.
sealed class QuietUninstallButton : Button {
    public override void NotifyDefault(bool value) { base.NotifyDefault(false); }
}
sealed class UninstallWizard : Form {
    readonly string root;
    readonly bool korean=System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName=="ko";
    readonly Label message=new Label();
    readonly CheckBox clean=new CheckBox();
    readonly QuietUninstallButton proceed=new QuietUninstallButton(),cancel=new QuietUninstallButton();
    readonly ProgressBar progress=new ProgressBar();
    bool running;
    string T(string ko,string en) { return korean?ko:en; }
    public UninstallWizard(string installRoot) {
        root=installRoot; Text="Blackwhale RVCv2 Client — "+T("제거","Uninstall");
        ClientSize=new Size(600,270); Font=new Font("Segoe UI",10);
        StartPosition=FormStartPosition.CenterScreen; FormBorderStyle=FormBorderStyle.FixedDialog;
        MaximizeBox=false; MinimizeBox=false; BackColor=Color.White;
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("app.ico")) Icon=new Icon(stream);
        message.SetBounds(26,26,548,88);
        message.Text=T("Blackwhale RVCv2 Client를 제거하시겠습니까?\n\nVB-CABLE 드라이버와 사용자 모델·녹음 파일은 유지합니다.","Remove Blackwhale RVCv2 Client?\n\nVB-CABLE, user models and recordings will be kept.");
        clean.SetBounds(26,126,548,32); clean.Text=T("설정·프리셋·로그·캐시·복구 기록도 삭제","Also remove settings, presets, logs, caches and recovery records");
        clean.Checked=File.Exists(Path.Combine(root,"user-data-location.txt"));
        progress.SetBounds(26,165,548,18);progress.Style=ProgressBarStyle.Marquee;progress.Visible=false;
        proceed.SetBounds(350,214,106,34);proceed.Text=T("제거","Uninstall");
        cancel.SetBounds(468,214,106,34);cancel.Text=T("취소","Cancel");
        proceed.Click+=async(s,e)=>await Remove();cancel.Click+=(s,e)=>Close();
        Controls.AddRange(new Control[]{message,clean,progress,proceed,cancel});
        // No AcceptButton/default button, including the completion/error state.
        ActiveControl=clean;
        FormClosing+=(s,e)=>{if(running)e.Cancel=true;};
    }
    static string Arguments(bool removeSettings,string log) {
        return "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG=\""+log+"\""+(removeSettings?" /CLEANUSERDATA":"");
    }
    static string Engine(string installRoot) {
        string marker=Path.Combine(installRoot,"uninstall-engine.txt");
        if(!File.Exists(marker))throw new FileNotFoundException("Uninstall engine information is missing.");
        string name=File.ReadAllText(marker).Trim();
        if(!System.Text.RegularExpressions.Regex.IsMatch(name,@"\Aunins[0-9]+\.exe\z",System.Text.RegularExpressions.RegexOptions.IgnoreCase))
            throw new InvalidDataException("Invalid uninstall engine name.");
        string path=Path.Combine(installRoot,name);
        if(!File.Exists(path))throw new FileNotFoundException("Uninstall engine is missing.");
        return path;
    }
    async Task Remove() {
        running=true;proceed.Enabled=false;cancel.Enabled=false;clean.Enabled=false;progress.Visible=true;
        bool removeSettings=clean.Checked;
        string log=Path.Combine(Path.GetTempPath(),"Blackwhale-Uninstall-"+Guid.NewGuid().ToString("N")+".log");
        message.Text=T("프로그램을 제거하고 있습니다.","Removing the program…");
        try {
            int code=await Task.Run(()=>{
                var start=new ProcessStartInfo(Engine(root),Arguments(removeSettings,log));
                start.UseShellExecute=true;start.WindowStyle=ProcessWindowStyle.Hidden;
                // Inno requests elevation itself if this was an all-users install.
                using(var process=Process.Start(start)){process.WaitForExit();return process.ExitCode;}
            });
            if(code!=0)throw new Exception(T("제거가 취소되었거나 완료되지 않았습니다. 실행 중인 RVC를 종료한 뒤 다시 시도해 주세요.","Removal was cancelled or did not finish. Close any running RVC client and try again."));
            message.Text=T("제거 작업이 완료되었습니다.\n\n사용 중이던 파일이 남아 있다면 Windows를 다시 시작한 후 정리됩니다.","Removal has finished.\n\nIf any files were in use, they will be removed after restarting Windows.");
        } catch(Exception ex) {
            message.SetBounds(26,26,548,166);
            message.Text=ex.Message+"\n\n"+T("상세 로그: ","Details: ")+log;
        } finally {
            running=false;progress.Visible=false;clean.Visible=false;proceed.Visible=false;
            cancel.Text=T("닫기","Close");cancel.Enabled=true;
        }
    }
    [STAThread] static void Main(string[] args) {
        Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
#if TEST
        if(args.Length==1&&args[0]=="--self-test") {
            if(!Arguments(true,@"E:\test log.txt").Contains(" /CLEANUSERDATA"))throw new Exception("Missing explicit cleanup flag");
            if(Arguments(false,@"E:\test.log").Contains("CLEANUSERDATA"))throw new Exception("Unexpected settings cleanup");
            using(var form=new UninstallWizard(@"E:\nonexistent-fixture")) {
                if(form.AcceptButton!=null||form.clean.Checked)throw new Exception("Unsafe defaults");
            }
            return;
        }
#endif
        if(args.Length==2&&args[0]=="--worker") {
            string root=Path.GetFullPath(args[1]);
            Application.Run(new UninstallWizard(root));return;
        }
        // Release our installed executable before Inno deletes it. The small,
        // disposable copy stays in the user's temp directory, not the app tree.
        string source=Assembly.GetExecutingAssembly().Location;
        string installRoot=Path.GetDirectoryName(source);
        string scratch=Path.Combine(Path.GetTempPath(),"Blackwhale-Uninstall-"+Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(scratch);
        string worker=Path.Combine(scratch,"Blackwhale Uninstall.exe");
        File.Copy(source,worker,false);
        using(var child=Process.Start(new ProcessStartInfo(worker,"--worker \""+installRoot+"\""){UseShellExecute=false,CreateNoWindow=true})){}
    }
}

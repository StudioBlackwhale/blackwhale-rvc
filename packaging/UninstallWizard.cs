using System;
using System.Diagnostics;
using Microsoft.Win32;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;
[assembly: AssemblyTitle("Blackwhale RVCv2 Client Uninstall")]
[assembly: AssemblyProduct("Blackwhale RVCv2 Client")]
[assembly: AssemblyCopyright("© 2026 Studio Blackwhale · MIT-licensed code")]
[assembly: AssemblyVersion("4.0.0.0")]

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
    const string CoreId = "{7E53C144-BC6A-4A78-B163-9B791AC4A7A0}";
    const string AddonId = "{7DB2B20A-BF24-446B-BF80-AF368B586BA9}";
    static string RegistrationPath(RegistryHive hive, string id) {
        using (var registry = RegistryKey.OpenBaseKey(hive, RegistryView.Registry64))
        using (var key = registry.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\" + id + "_is1")) {
            // Distinguish an absent registration from a key missing the path.
            return key == null ? null : (key.GetValue("InstallLocation", "") as string ?? "");
        }
    }
    static bool Same(string left, string right) {
        return !String.IsNullOrWhiteSpace(left) && !String.IsNullOrWhiteSpace(right) &&
            String.Equals(left.TrimEnd('\\'),right.TrimEnd('\\'),StringComparison.OrdinalIgnoreCase);
    }
    static bool UserScope(string install, string user, string machine, string marker, string profile) {
        return machine == null && Same(user,install) && Same(marker,profile);
    }
    bool AllowClean() {
        try {
            string marker = Path.Combine(root, "user-data-location.txt");
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (String.IsNullOrEmpty(local) || !File.Exists(marker) ||
                (File.GetAttributes(marker) & FileAttributes.ReparsePoint) != 0 ||
                new FileInfo(marker).Length > 32768) return false;
            return UserScope(root, RegistrationPath(RegistryHive.CurrentUser,CoreId),
                RegistrationPath(RegistryHive.LocalMachine,CoreId), File.ReadAllText(marker).Trim(),
                Path.Combine(local, "NewRVCv2 Realtime Client"));
        } catch (Exception) { return false; }  // Preserve data when scope cannot be verified.
    }
    [DataContract]
    sealed class UpgradeState {
        [DataMember(Name="root",IsRequired=true)] public string Root { get; set; }
        [DataMember(Name="phase",IsRequired=true)] public string Phase { get; set; }
        [DataMember(Name="cleanup_complete",IsRequired=true)] public bool Cleaned { get; set; }
    }
    static bool Completed(Stream input, string install) {
        if(input.Length == 0 || input.Length > 16384) return false;
        var state = (UpgradeState)new DataContractJsonSerializer(typeof(UpgradeState)).ReadObject(input);
        return state != null && Same(state.Root, install) && state.Phase == "committed" && state.Cleaned;
    }
    static bool UpgradeComplete(string install) {
        string folder = install + ".upgrade-4.0";
        FileAttributes attr;
        try { attr = File.GetAttributes(folder); }
        catch(FileNotFoundException) { return true; }
        catch(DirectoryNotFoundException) { return true; }
        const FileAttributes mask = FileAttributes.Directory | FileAttributes.ReparsePoint;
        if ((attr & mask) != FileAttributes.Directory) return false;
        string path = Path.Combine(folder, "state.json");
        if ((File.GetAttributes(path) & mask) != 0) return false;
        using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete))
            return Completed(stream, install);
    }
    string BlockReason() {
        try {
            if (Same(root,RegistrationPath(RegistryHive.CurrentUser,AddonId)) ||
                Same(root,RegistrationPath(RegistryHive.LocalMachine,AddonId)))
                return T("Windows 설정의 설치된 앱에서 Blackwhale RVCv2 Client - Chatterbox 4.0 추가팩을 먼저 제거하세요. 그 뒤 본체를 제거할 수 있습니다.",
                         "In Windows Settings, uninstall Blackwhale RVCv2 Client - Chatterbox 4.0 before removing the main program.");
        } catch (Exception) {
            return T("추가팩 등록 정보를 확인할 수 없어 제거를 중단했습니다.",
                     "Removal stopped because the add-on registration could not be verified.");
        }
        try { if (UpgradeComplete(root)) return ""; }
        catch (Exception) { /* Missing or damaged state must not allow removal. */ }
        return T("업데이트 정리 완료를 확인할 수 없습니다. 복구 폴더를 보존하고 같은 4.0 설치 파일로 업데이트를 마친 뒤 제거하세요.",
                 "Upgrade cleanup could not be verified. Keep the recovery folder and complete the update with the same 4.0 installer before uninstalling.");
    }

    public UninstallWizard(string installRoot) {
        root=installRoot; Text="Blackwhale RVCv2 Client — "+T("제거","Uninstall");
        ClientSize=new Size(600,270); Font=new Font("Segoe UI",10);
        StartPosition=FormStartPosition.CenterScreen; FormBorderStyle=FormBorderStyle.FixedDialog;
        MaximizeBox=false; MinimizeBox=false; BackColor=Color.White;
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("app.ico")) Icon=new Icon(stream);
        message.SetBounds(26,20,548,132);
        string blocked = BlockReason();
        bool allowClean = blocked.Length == 0 && AllowClean();
        message.Text = blocked.Length != 0 ? blocked :
            T("Blackwhale RVCv2 Client를 제거하시겠습니까?\n\nVB-CABLE 드라이버, 사용자 모델, 녹음 파일 및 설치 폴더 옆의 업데이트 복구 자료는 유지합니다.",
              "Remove Blackwhale RVCv2 Client?\n\nVB-CABLE, models, recordings and upgrade backups beside the installation folder will be kept.") +
            (allowClean ? "" : T("\n현재 계정의 단독 설치로 확인되지 않아 설정도 유지합니다.",
                                 "\nSettings are kept unless a per-user installation can be verified."));
        clean.SetBounds(26,154,548,36);
        clean.Text=T("이 계정의 앱 설정·프리셋·로그·캐시·설정 백업도 삭제",
                     "Also delete this user's settings, presets, logs, caches and settings backups");
        clean.Visible=allowClean;clean.Checked=false;
        progress.SetBounds(26,170,548,18);progress.Style=ProgressBarStyle.Marquee;progress.Visible=false;
        proceed.Visible=blocked.Length==0;
        proceed.SetBounds(350,214,106,34);proceed.Text=T("제거","Uninstall");
        cancel.SetBounds(468,214,106,34);cancel.Text=T("취소","Cancel");
        proceed.Click+=async(s,e)=>await Remove();cancel.Click+=(s,e)=>Close();
        Controls.AddRange(new Control[]{message,clean,progress,proceed,cancel});
        // No AcceptButton/default button, including the completion/error state.
        ActiveControl=allowClean ? (Control)clean : cancel;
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
        string blocked=BlockReason();
        if(blocked.Length!=0 || (clean.Checked && !AllowClean())) {
            message.Text=blocked.Length!=0 ? blocked : T("설치 범위가 달라져 제거를 중단했습니다.","The installation scope changed. Removal stopped.");
            clean.Visible=proceed.Visible=false;
            return;
        }
        running=true;proceed.Enabled=false;cancel.Enabled=false;clean.Visible=false;progress.Visible=true;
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
    const string ScratchPrefix = "Blackwhale-Uninstall-";
    const string WorkerName = "Blackwhale Uninstall.exe";
    const string SessionKey = "BLACKWHALE_UNINSTALL_SESSION";
    static string ScratchDirectory(Guid id) {
        return Path.Combine(Path.GetTempPath(), ScratchPrefix + id.ToString("N"));
    }

    // Windows locks the running image. A short-lived system process waits for
    // this worker to exit. Never interpolate paths, remove recursively, or
    // sweep other sessions. A blocked cleanup must not prevent uninstallation.
    const string CleanupScript = @"
$ErrorActionPreference = 'Stop'
if ($env:BLACKWHALE_UNINSTALL_SESSION -cnotmatch '\A[0-9a-f]{32}\z') { exit 1 }
try {
    $owner = [Diagnostics.Process]::GetProcessById([int]$env:BLACKWHALE_UNINSTALL_OWNER)
    if (!$owner.WaitForExit(10000)) { exit 1 }
} catch [ArgumentException] { }
$dir = [IO.Path]::Combine([IO.Path]::GetTempPath(), '" + ScratchPrefix + @"' + $env:BLACKWHALE_UNINSTALL_SESSION)
$file = [IO.Path]::Combine($dir, '" + WorkerName + @"')
if ([IO.File]::GetAttributes($dir) -band [IO.FileAttributes]::ReparsePoint) { exit 1 }
if ([IO.File]::GetAttributes($file) -band [IO.FileAttributes]::ReparsePoint) { exit 1 }
$sha = [Security.Cryptography.SHA256]::Create()
$stream = [IO.File]::Open($file, 'Open', 'Read', 'Read, Delete')
try {
    $hash = [BitConverter]::ToString($sha.ComputeHash($stream))
    if ($hash -cne $env:BLACKWHALE_UNINSTALL_HASH) { exit 1 }
    [IO.File]::Delete($file)
} finally { $stream.Dispose(); $sha.Dispose() }
[IO.Directory]::Delete($dir, $false)
";
    static void ScheduleCleanup() {
        try {
            Guid id;
            if(!Guid.TryParseExact(Environment.GetEnvironmentVariable(SessionKey),"N",out id))return;
            string file=Assembly.GetExecutingAssembly().Location;
            if(!Same(file,Path.Combine(ScratchDirectory(id),WorkerName)))return;
            string system=Environment.SystemDirectory;
            var start=new ProcessStartInfo(Path.Combine(system,@"WindowsPowerShell\v1.0\powershell.exe"),
                "-NoProfile -NonInteractive -WindowStyle Hidden -Command \""+CleanupScript+"\""){
                WorkingDirectory=system, UseShellExecute=false, CreateNoWindow=true
            };
            start.EnvironmentVariables[SessionKey]=id.ToString("N");
            using(var owner=Process.GetCurrentProcess())
                start.EnvironmentVariables["BLACKWHALE_UNINSTALL_OWNER"]=owner.Id.ToString();
            using(var sha=System.Security.Cryptography.SHA256.Create())
            using(var stream=File.OpenRead(file))
                start.EnvironmentVariables["BLACKWHALE_UNINSTALL_HASH"]=BitConverter.ToString(sha.ComputeHash(stream));
            using(Process.Start(start)){}
        } catch(Exception ex) { Trace.TraceWarning("Uninstall cleanup unavailable: "+ex.Message); }
    }

    [STAThread] static void Main(string[] args) {
        Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
#if TEST
        if(args.Length==1&&args[0]=="--self-test") {
            if(!Arguments(true,@"E:\test log.txt").Contains(" /CLEANUSERDATA"))throw new Exception("Missing explicit cleanup flag");
            if(Arguments(false,@"E:\test.log").Contains("CLEANUSERDATA"))throw new Exception("Unexpected settings cleanup");
            string path=@"E:\QA\RVC", profile=@"E:\QA\User";
            if(!UserScope(path,path+"\\",null,profile,profile) ||
                UserScope(path,null,path,profile,profile) || UserScope(path,path,path,profile,profile) ||
                UserScope(path,path,null,"other",profile) || UserScope(path,null,null,profile,profile))
                throw new Exception("Cleanup must match the current user and user scope");
            foreach (bool ok in new [] { false, true }) {
                string json="{\"root\":\"test\",\"phase\":\"committed\",\"cleanup_complete\":"+(ok?"true":"false")+"}";
                using(var stream=new MemoryStream(System.Text.Encoding.UTF8.GetBytes(json))) {
                    if(Completed(stream,"test")!=ok)throw new Exception("Cleanup state mismatch");
                    stream.Position=0;
                    if(Completed(stream,"another"))throw new Exception("Wrong root");
                }
            }
            using(var form=new UninstallWizard(AppDomain.CurrentDomain.BaseDirectory)) {
                if(form.AcceptButton!=null||form.clean.Checked)throw new Exception("Unsafe defaults");
            }
            return;
        }
#endif
        if(args.Length==2&&args[0]=="--worker") {
            try {
                string root=Path.GetFullPath(args[1]);
                using(var form=new UninstallWizard(root))Application.Run(form);
            } finally { ScheduleCleanup(); }
            return;
        }
        // Release the installed executable before Inno deletes it.
        string source=Assembly.GetExecutingAssembly().Location;
        string installRoot=Path.GetDirectoryName(source);
        Guid id=Guid.NewGuid();
        string scratch=ScratchDirectory(id);
        string worker=Path.Combine(scratch,WorkerName);
        Directory.CreateDirectory(scratch);
        bool copied=false;
        try {
            File.Copy(source,worker,false);
            copied=true;
            var start=new ProcessStartInfo(worker,"--worker \""+installRoot+"\""){
                WorkingDirectory=Environment.SystemDirectory, UseShellExecute=false, CreateNoWindow=true
            };
            start.EnvironmentVariables[SessionKey]=id.ToString("N");
            using(Process.Start(start)){}
        } catch {
            try {
                if((File.GetAttributes(scratch) & FileAttributes.ReparsePoint)==0) {
                    if(copied)File.Delete(worker);
                    Directory.Delete(scratch,false);
                }
            } catch(IOException){} catch(UnauthorizedAccessException){}
            throw;
        }
    }
}

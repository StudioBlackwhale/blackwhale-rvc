using System;
using System.IO;
using System.IO.Pipes;
using System.Text;
using System.Diagnostics;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Collections.Generic;
using System.Globalization;
using System.Threading;
using System.Web.Script.Serialization;

// Only explicitly localized notices may cross the worker boundary as UI text.
// System exceptions and stack traces are kept in the diagnostic log.
class SetupNotice : IOException {
    internal const string Marker="BW-NOTICE:";
    internal SetupNotice(string text):base(text){}
    internal SetupNotice(string text,Exception inner):base(text,inner){}
}

// Compiled into the signed setup frontend. No admin EXE is extracted into user TEMP.
// A private pipe permits one setup, one vendor install, and bounded name changes.
static class SetupAdmin {
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool GetNamedPipeServerProcessId(IntPtr pipe,out uint pid);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool SetDefaultDllDirectories(uint flags);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd,out uint pid);
    static readonly JavaScriptSerializer Json=new JavaScriptSerializer{MaxJsonLength=65536};
    static readonly CultureInfo Invariant=CultureInfo.InvariantCulture;
    internal static readonly string[] LanguageCodes={"en_US","ko_KR","ja_JP","zh_CN","zh_TW","es_ES","pt_BR","ru_RU","fr_FR","de_DE"};
    internal static string EngineLanguage(string code){
        // The three original Inno language names remain valid for older scripts.
        switch(code){
            case "en_US": return "english";
            case "ko_KR": return "korean";
            case "ja_JP": return "japanese";
            default:
                if(Array.IndexOf(LanguageCodes,code)<0)throw new ArgumentException("Invalid language");
                return code;
        }
    }
    internal const int ExtractProgress=-101,ExtractCancelled=-102;
    internal static string Quote(string value){
        if(value==null || value.IndexOfAny(new[]{'"','\r','\n','\0'})>=0 || value.EndsWith("\\",StringComparison.Ordinal))
            throw new ArgumentException("Invalid setup argument");
        return "\""+value+"\"";
    }
    static string Resource(string name){using(var r=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream(name)))return r.ReadToEnd().Trim();}
    static string Required(Dictionary<string,object> d,string key){object v;if(!d.TryGetValue(key,out v)||!(v is string))throw new Exception("Missing "+key);return (string)v;}
    static bool Flag(Dictionary<string,object> d,string key){
        object v;
        if(!d.TryGetValue(key,out v)||!(v is bool))throw new ArgumentException("Invalid setup flag: "+key);
        return (bool)v;
    }
    static bool NamedGuid(string value,string prefix){
        Guid id;
        return value!=null && value.Length==prefix.Length+32 && value.StartsWith(prefix,StringComparison.Ordinal) &&
            Guid.TryParseExact(value.Substring(prefix.Length),"N",out id);
    }
    internal static string Destination(string path){
        if(String.IsNullOrWhiteSpace(path)||path.Length<3||path[1]!=':'||(path[2]!='\\'&&path[2]!='/')||
                path.IndexOf(':',2)>=0)throw new ArgumentException("Invalid installation destination");
        string full=Path.GetFullPath(path).TrimEnd('\\');
        if(full.Length<3||full.Length>150||File.Exists(Path.Combine(full,"rvc-build.json")))
            throw new ArgumentException("Invalid installation destination");
        Quote(full);
        return full;
    }
    static void CheckDirectory(string path){
        for(var dir=new DirectoryInfo(path);dir!=null;dir=dir.Parent)
            if(dir.Exists && (dir.Attributes&FileAttributes.ReparsePoint)!=0)
                throw new IOException("Setup directory must not use a reparse point");
    }
    static uint Window(string value,int parentId){
        uint hwnd,pid;
        if(!uint.TryParse(value,NumberStyles.None,Invariant,out hwnd)||hwnd==0||
                GetWindowThreadProcessId(new IntPtr(unchecked((int)hwnd)),out pid)==0||pid!=(uint)parentId)
            throw new ArgumentException("Invalid setup window");
        return hwnd;
    }
    static void CheckConfiguration(Dictionary<string,object> config,int parentId){
        if(config==null||config.Count!=10)throw new ArgumentException("Invalid setup configuration");
        string destination=Destination(Required(config,"destination"));
        if(Flag(config,"machine"))CheckDirectory(destination);
        Flag(config,"desktop");Flag(config,"alias");Flag(config,"cable");
        if(Flag(config,"resume")&&!Flag(config,"update"))throw new Exception("Invalid recovery options");
        if(Flag(config,"update")&&(!Flag(config,"machine")||Flag(config,"cable")||Flag(config,"alias")))throw new Exception("Invalid update options");
        if(Array.IndexOf(LanguageCodes,Required(config,"language"))<0)
            throw new ArgumentException("Invalid language");
        if(!NamedGuid(Required(config,"cancelEvent"),@"Global\BlackwhaleSetupCancel-"))
            throw new ArgumentException("Invalid cancel event");
        Window(Required(config,"hwnd"),parentId);
        config["destination"]=destination;
    }

    // Use the OS program-files volume and a fresh ACL without the medium-integrity
    // user's SID. Neither logs nor executables are created via caller-supplied paths.
    sealed class PrivateStage : IDisposable {
        public readonly string Root;
        public PrivateStage(){
            string parent=Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            if(String.IsNullOrEmpty(parent)||!Directory.Exists(parent))throw new IOException("Missing Program Files directory");
            CheckDirectory(parent);
            var acl=new DirectorySecurity();
            acl.SetAccessRuleProtection(true,false);
            acl.SetOwner(new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid,null));
            foreach(var sid in new[]{WellKnownSidType.BuiltinAdministratorsSid,WellKnownSidType.LocalSystemSid})
                acl.AddAccessRule(new FileSystemAccessRule(new SecurityIdentifier(sid,null),FileSystemRights.FullControl,
                    InheritanceFlags.ContainerInherit|InheritanceFlags.ObjectInherit,PropagationFlags.None,AccessControlType.Allow));
            string folder=Path.Combine(parent,"Blackwhale-Setup-"+Guid.NewGuid().ToString("N"));
            if(Directory.Exists(folder))throw new IOException("Setup directory already exists");
            Directory.CreateDirectory(folder,acl);
            CheckDirectory(folder);
            Root=folder;
        }
        public void Dispose(){
            try{CheckDirectory(Root);Directory.Delete(Root,true);}
            catch(IOException){}catch(UnauthorizedAccessException){}
        }
    }
    static int Run(string path,string args,string stage){
        string temp=Path.Combine(stage,"temp");
        Directory.CreateDirectory(temp);
        var info=new ProcessStartInfo(path,args){WorkingDirectory=Path.GetDirectoryName(path),UseShellExecute=false,CreateNoWindow=true,WindowStyle=ProcessWindowStyle.Hidden};
        info.EnvironmentVariables["TEMP"]=info.EnvironmentVariables["TMP"]=temp;
        info.EnvironmentVariables["PATH"]=Environment.SystemDirectory+";"+Environment.GetFolderPath(Environment.SpecialFolder.Windows);
        using(var p=Process.Start(info)){p.WaitForExit();return p.ExitCode;}
    }
    static string ComponentPath(string folder,string name){
        if(String.IsNullOrEmpty(name)||Path.IsPathRooted(name)||name.IndexOf(':')>=0)
            throw new InvalidDataException("Invalid vendor component path");
        string path=Path.GetFullPath(Path.Combine(folder,name));
        if(!path.StartsWith(folder+"\\",StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("Vendor component is outside package");
        return path;
    }
    static int InstallVendor(string target){
        const string exe="VBCABLE_Setup_x64.exe";
        string source=Path.Combine(target,"vendor","VB-CABLE");
        var files=Json.Deserialize<Dictionary<string,string>>(Resource("vendor-files.json"));
        if(files==null||!files.ContainsKey(exe)||files[exe]!=Resource("vendor.sha256"))
            throw new InvalidDataException("Missing driver package");
        using(var stage=new PrivateStage()){
            string vendor=Path.Combine(stage.Root,"VB-CABLE");
            foreach(var entry in files){
                string src=ComponentPath(source,entry.Key),dst=ComponentPath(vendor,entry.Key);
                CheckDirectory(Path.GetDirectoryName(src));
                if((File.GetAttributes(src)&FileAttributes.ReparsePoint)!=0)throw new IOException("Invalid driver component");
                Directory.CreateDirectory(Path.GetDirectoryName(dst));
                // Only bundled files enter the private directory. Verify the actual
                // copy to be run and leave unrelated files at the source untouched.
                using(var input=File.OpenRead(src))
                using(var output=new FileStream(dst,FileMode.CreateNew,FileAccess.ReadWrite,FileShare.None))
                using(var sha=SHA256.Create()){
                    input.CopyTo(output);output.Position=0;
                    if(BitConverter.ToString(sha.ComputeHash(output)).Replace("-","")!=entry.Value)
                        throw new InvalidDataException("Driver component verification failed");
                }
            }
            return Run(Path.Combine(vendor,exe),"-i -h",stage.Root);
        }
    }
#if SINGLE_SLICE
    const string EngineName="Blackwhale-RVCv2-Client-4.0-Setup.exe";
#else
    const string EngineName="engine.exe";
#endif
    static int InstallEngine(Dictionary<string,object> config,int parentId,PrivateStage stage){
        string target=Destination(Required(config,"destination"));
        CheckDirectory(target);
        string cancel=Required(config,"cancelEvent"),language=Required(config,"language");
        string hwnd=Window(Required(config,"hwnd"),parentId).ToString(Invariant);
        string engine=Path.Combine(stage.Root,EngineName);
        string args="/VERYSILENT /SUPPRESSMSGBOXES /SP- /NORESTART /RESTARTEXITCODE=3010 /MANAGED=1 /ALLUSERS"+
            " /BWUPDATE="+(Flag(config,"update")?"1":"0")+" /BWRESUME="+(Flag(config,"resume")?"1":"0")+
            " /LANG="+EngineLanguage(language)+" /CLIENTLANG="+language+" /CANCELEVENT="+Quote(cancel)+" /PROGRESSHWND="+hwnd+
            " /PROGRESSPID="+parentId.ToString(Invariant)+" /LOG="+Quote(Path.Combine(stage.Root,"engine.log"))+
            " /DIR="+Quote(target)+" /TASKS="+Quote(Flag(config,"desktop")?"desktopicon":"");
#if SINGLE_SLICE
        using(File.OpenRead(Path.Combine(stage.Root,"Blackwhale-RVCv2-Client-4.0-Setup-1.bin")))
#endif
        using(File.OpenRead(engine))return Run(engine,args,stage.Root);
    }
    static void SendLog(BinaryWriter writer,PrivateStage stage){
        string path=Path.Combine(stage.Root,"engine.log");
        if(!File.Exists(path)){writer.Write(0L);return;}
        using(var log=File.OpenRead(path)){
            writer.Write(log.Length);
            log.CopyTo(writer.BaseStream);
        }
    }

    // Staging runs only after the named pipe and original setup process have
    // been verified. The extractor is application code, never a path from IPC.
    internal static int RunApproved(string[] args,Action<string,string,bool,string,Func<bool>,Action<int>> extract){
        int parentId;
        if(args.Length!=4||args[0]!="--approved-worker"||!NamedGuid(args[1],"BlackwhaleSetup-")||
            !int.TryParse(args[2],NumberStyles.None,Invariant,out parentId)||parentId<=0||!NamedGuid(args[3],""))return 2;
        try{
            if(!new WindowsPrincipal(WindowsIdentity.GetCurrent()).IsInRole(WindowsBuiltInRole.Administrator))return 1;
            if(!SetDefaultDllDirectories(0x800))return 1; // LOAD_LIBRARY_SEARCH_SYSTEM32
            using(var pipe=new NamedPipeClientStream(".",args[1],PipeDirection.InOut,PipeOptions.None,TokenImpersonationLevel.Identification)){
                pipe.Connect(30000);
                uint server;
                if(!GetNamedPipeServerProcessId(pipe.SafePipeHandle.DangerousGetHandle(),out server)||server!=parentId)return 1;
                using(var parent=Process.GetProcessById(parentId))
                using(var reader=new BinaryReader(pipe,Encoding.UTF8,true))
                using(var writer=new BinaryWriter(pipe,Encoding.UTF8,true)){
                    if(parent.HasExited||!String.Equals(parent.MainModule.FileName,Assembly.GetExecutingAssembly().Location,StringComparison.OrdinalIgnoreCase))return 1;
                    writer.Write(args[3]);writer.Flush();
                    return Serve(reader,writer,parent,extract);
                }
            }
        }catch{return 1;}
    }
    static int Serve(BinaryReader reader,BinaryWriter writer,Process parent,
            Action<string,string,bool,string,Func<bool>,Action<int>> extract){
        Dictionary<string,object> config=null;
        Dictionary<string,Endpoint> originalNames=null;
        PrivateStage stage=null;
        bool prepared=false,engineUsed=false,vendorUsed=false;
        try{
            for(int operations=0;operations<32&&!parent.HasExited;operations++){
                string command=reader.ReadString(),payload=reader.ReadString();
                if(payload.Length>65536)throw new InvalidDataException("Request too large");
                int code=0;string error="";
                try{
                    if(command=="quit"){writer.Write(0);writer.Write("");writer.Flush();return 0;}
                    if(command=="configure"){
                        if(config!=null)throw new Exception("Already configured");
                        var candidate=Json.Deserialize<Dictionary<string,object>>(payload);
                        CheckConfiguration(candidate,parent.Id);
                        config=candidate;
                    }else{
                        if(config==null)throw new Exception("Not configured");
                        if(Flag(config,"update")&&command!="engine"&&command!="prepare")throw new Exception("Updates keep current audio settings");
                        string target=Required(config,"destination");
                        if(command=="prepare"){
                            if(!Flag(config,"machine")||stage!=null)throw new Exception("Extraction not allowed");
#if ONLINE_SETUP
                            OnlineSetup.SetWorker(reader,writer);
#endif
                            stage=new PrivateStage();
                            using(var cancel=EventWaitHandle.OpenExisting(Required(config,"cancelEvent"),EventWaitHandleRights.Synchronize)){
                                int last=-1;
                                extract(Path.Combine(stage.Root,EngineName),target,Flag(config,"resume"),Required(config,"language"),
                                    ()=>cancel.WaitOne(0)||parent.HasExited,
                                    value=>{if(last==value)return;last=value;writer.Write(ExtractProgress);writer.Write(value);writer.Flush();});
                            }
                            prepared=true;
                        }else if(command=="engine"){
                            if(!prepared||engineUsed)throw new Exception("Engine operation not allowed");
                            engineUsed=true;
                            code=InstallEngine(config,parent.Id,stage);
                        }else if(command=="vendor"){
                            if(!Flag(config,"cable")||vendorUsed)throw new Exception("Driver operation not allowed");
                            vendorUsed=true;
                            code=InstallVendor(target);
                        }else if(command=="rename"){
                            if(!Flag(config,"alias"))throw new Exception("Name changes not selected");
                            var api=new WindowsEndpoints();
                            if(originalNames==null)originalNames=api.List();
                            Rename(Json.Deserialize<List<Change>>(payload),api,originalNames);
                        }else throw new Exception("Unknown setup operation");
                    }
                }catch(OperationCanceledException){code=ExtractCancelled;}
                catch(SetupNotice notice){code=1;error=SetupNotice.Marker+notice.Message;}
                catch(Exception ex){code=1;error=command=="prepare"?ex.Message:ex.ToString();}
                writer.Write(code);writer.Write(error);
                if(command=="engine"&&error.Length==0)SendLog(writer,stage);
                writer.Flush();
            }
            return 1;
        }finally{if(stage!=null)stage.Dispose();}
    }
#if TEST
    static int Main(string[] args){
        if(args.Length!=1||args[0]!="--self-test")return 2;
        SelfTest();
        return 0;
    }
#endif
    public sealed class Endpoint { public string id,name,description,adapter; }
    public sealed class Change {
        public string id {get;set;}
        public string name {get;set;}
        public string description {get;set;}
        public string new_name {get;set;}
        public string new_description {get;set;}
    }
    public interface IEndpoints { Dictionary<string,Endpoint> List();void Set(string id,string name,string description); }
    public static void Rename(List<Change> changes,IEndpoints api,Dictionary<string,Endpoint> originals=null){
        if(changes==null||changes.Count==0||changes.Count>16)throw new Exception("Invalid audio transaction");
        var before=api.List();var ids=new HashSet<string>();
        foreach(var item in changes){
            Endpoint e;if(item.id==null||!ids.Add(item.id)||!before.TryGetValue(item.id,out e)||e.adapter!="VB-Audio Virtual Cable")throw new Exception("Only distinct VB-CABLE endpoints may be changed");
            if(e.name!=item.name||e.description!=item.description)throw new Exception("Audio names changed before approval");
            bool alias=Array.IndexOf(new[]{"Blackwhale Mic","Blackwhale Output","Blackwhale 16ch"},item.new_name)>=0&&item.new_description==item.new_name;
            Endpoint original;
            bool restore=originals!=null&&originals.TryGetValue(item.id,out original)&&original.adapter=="VB-Audio Virtual Cable"&&item.new_name==original.name&&item.new_description==original.description;
            if(!alias&&!restore)throw new Exception("Invalid target audio name");
        }
        var attempted=new List<Change>();
        try{
            foreach(var item in changes){attempted.Add(item);api.Set(item.id,item.new_name,item.new_description);}
            var after=api.List();foreach(var item in changes){Endpoint e;if(!after.TryGetValue(item.id,out e)||e.adapter!="VB-Audio Virtual Cable"||e.description!=item.new_description)throw new Exception("Windows did not confirm audio descriptions");}
        }catch(Exception failure){
            var errors=new List<string>();for(int i=attempted.Count-1;i>=0;i--)try{
                var item=attempted[i];Endpoint current;
                if(!api.List().TryGetValue(item.id,out current)||current.adapter!="VB-Audio Virtual Cable")throw new Exception("Rollback endpoint missing or replaced");
                if(current.description==item.description)continue;
                if(current.description!=item.new_description)throw new Exception("Concurrent audio edit; rollback did not overwrite it");
                api.Set(item.id,item.name,item.description);
                if(!api.List().TryGetValue(item.id,out current)||current.adapter!="VB-Audio Virtual Cable"||current.description!=item.description)throw new Exception("Rollback readback failed");
            }catch(Exception rollback){errors.Add(rollback.Message);}
            throw new Exception(failure.Message+(errors.Count>0?"; rollback: "+String.Join("; ",errors):""),failure);
        }
    }
    // Uses the same Windows endpoint/property API as windows_audio_endpoints.py.
    // No audio stream is opened, and no registry ownership/permissions are changed.
    public sealed class WindowsEndpoints:IEndpoints {
        [StructLayout(LayoutKind.Sequential)] struct Key{public Guid fmtid;public uint pid;public Key(string id,uint p){fmtid=new Guid(id);pid=p;}}
        [StructLayout(LayoutKind.Explicit,Size=24)] struct Variant{[FieldOffset(0)]public ushort vt;[FieldOffset(8)]public IntPtr value;}
        [DllImport("ole32.dll")] static extern int CoCreateInstance(ref Guid cls,IntPtr outer,uint context,ref Guid iid,out IntPtr result);
        [DllImport("ole32.dll")] static extern int PropVariantClear(ref Variant value);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate uint ReleaseFn(IntPtr self);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int EnumFn(IntPtr self,int flow,uint mask,out IntPtr result);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int CountFn(IntPtr self,out uint count);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int ItemFn(IntPtr self,uint index,out IntPtr item);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int StoreFn(IntPtr self,uint access,out IntPtr store);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int IdFn(IntPtr self,out IntPtr id);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int GetFn(IntPtr self,ref Key key,out Variant value);
        [UnmanagedFunctionPointer(CallingConvention.StdCall,CharSet=CharSet.Unicode)] delegate int SetFn(IntPtr self,[MarshalAs(UnmanagedType.LPWStr)]string id,int endpoint,ref Key key,ref Variant value);
        static T Method<T>(IntPtr p,int slot)where T:class{return Marshal.GetDelegateForFunctionPointer(Marshal.ReadIntPtr(Marshal.ReadIntPtr(p),slot*IntPtr.Size),typeof(T)) as T;}
        static void Check(int hr){Marshal.ThrowExceptionForHR(hr);}
        static void Release(IntPtr p){if(p!=IntPtr.Zero)Method<ReleaseFn>(p,2)(p);}
        static IntPtr Create(string cls,string iid){Guid a=new Guid(cls),b=new Guid(iid);IntPtr p;Check(CoCreateInstance(ref a,IntPtr.Zero,1,ref b,out p));return p;}
        static string Property(IntPtr store,string fmt,uint pid){Key key=new Key(fmt,pid);Variant value;Check(Method<GetFn>(store,5)(store,ref key,out value));try{return value.vt==31?Marshal.PtrToStringUni(value.value):null;}finally{PropVariantClear(ref value);}}
        public Dictionary<string,Endpoint> List(){
            var result=new Dictionary<string,Endpoint>();IntPtr enumerator=Create("bcde0395-e52f-467c-8e3d-c4579291692e","a95664d2-9614-4f35-a746-de8db63617e6");
            try{for(int flow=0;flow<2;flow++){
                IntPtr collection;Check(Method<EnumFn>(enumerator,3)(enumerator,flow,11,out collection));
                try{uint count;Check(Method<CountFn>(collection,3)(collection,out count));for(uint i=0;i<count;i++){
                    IntPtr device=IntPtr.Zero,store=IntPtr.Zero,id=IntPtr.Zero;
                    try{Check(Method<ItemFn>(collection,4)(collection,i,out device));Check(Method<StoreFn>(device,4)(device,0,out store));Check(Method<IdFn>(device,5)(device,out id));
                        var e=new Endpoint{id=Marshal.PtrToStringUni(id),name=Property(store,"a45c254e-df1c-4efd-8020-67d146a850e0",14),description=Property(store,"a45c254e-df1c-4efd-8020-67d146a850e0",2),adapter=Property(store,"026e516e-b814-414b-83cd-856d6fef4822",2)};result.Add(e.id,e);
                    }finally{if(id!=IntPtr.Zero)Marshal.FreeCoTaskMem(id);Release(store);Release(device);}
                }}finally{Release(collection);}
            }}finally{Release(enumerator);}return result;
        }
        public void Set(string id,string name,string description){
            IntPtr policy=Create("870af99c-171d-4f9e-af0d-e63df40c2bc9","f8679f50-850a-41cf-9c72-430f290290c8");
            try{foreach(uint pid in new uint[]{2}){
                // Property 14 is derived by Windows; never write or compare it
                // to the bare requested description.
                var key=new Key("a45c254e-df1c-4efd-8020-67d146a850e0",pid);var value=new Variant{vt=31,value=Marshal.StringToCoTaskMemUni(description)};
                try{
                    int hr=Method<SetFn>(policy,12)(policy,id,0,ref key,ref value);
                    if(hr<0)throw new Exception("operation=SetPropertyValue; property="+pid+"; endpoint="+id+"; administrator="+new WindowsPrincipal(WindowsIdentity.GetCurrent()).IsInRole(WindowsBuiltInRole.Administrator)+"; HRESULT=0x"+hr.ToString("X8"),Marshal.GetExceptionForHR(hr));
                }finally{PropVariantClear(ref value);}
            }}finally{Release(policy);}
        }
    }
#if TEST
    sealed class Fake:IEndpoints{
        public Dictionary<string,Endpoint> Items=new Dictionary<string,Endpoint>{{"cable",new Endpoint{id="cable",adapter="VB-Audio Virtual Cable",name="old",description="old"}}};
        public int Calls;public bool Fail,Deny,Derived;
        public Dictionary<string,Endpoint> List(){return Items;}
        public void Set(string id,string name,string description){Calls++;if(Deny)throw new Exception("Denied before mutation");Items[id].name=Derived?description+" (VB-Audio Virtual Cable)":name;Items[id].description=description;if(Fail&&Calls==1)throw new Exception("Injected failure");}
    }
    static void SelfTest(){
        if(!NamedGuid(@"Global\BlackwhaleSetupCancel-"+Guid.NewGuid().ToString("N"),@"Global\BlackwhaleSetupCancel-")||
           NamedGuid(@"Global\BlackwhaleSetupCancel-invalid",@"Global\BlackwhaleSetupCancel-"))throw new Exception("Session validation failed");
        foreach(string value in new[]{"a\r","b\n","c\0","d\"","e\\"}){
            bool rejected=false;try{Quote(value);}catch(ArgumentException){rejected=true;}
            if(!rejected)throw new Exception("Argument policy failed");
        }
        if(Destination(@"C:\Blackwhale test\")!=@"C:\Blackwhale test")throw new Exception("Destination normalization failed");
        if(Quote("")!="\"\"")throw new Exception("Empty task list not supported");
        var wrongAlias=new Change{id="cable",name="old",description="old",new_name="Unapproved",new_description="Unapproved"};
        var noChange=new Fake();
        try{Rename(new List<Change>{wrongAlias},noChange);}catch{}
        if(noChange.Calls!=0)throw new Exception("Unapproved alias changed");
        var decoded=Json.Deserialize<List<Change>>("[{\"id\":\"cable\",\"new_name\":\"Blackwhale Mic\",\"state\":1}]");
        if(decoded.Count!=1||decoded[0].id!="cable"||decoded[0].new_name!="Blackwhale Mic")throw new Exception("Invalid audio message decoding");
        var c=new Change{id="cable",name="old",description="old",new_name="Blackwhale Output",new_description="Blackwhale Output"};
        var f=new Fake();
        try{Rename(new List<Change>{c,c},f);}catch{}
        if(f.Calls!=0)throw new Exception("Duplicate endpoint accepted");
        Rename(new List<Change>{c},f);if(f.Items["cable"].name!=c.new_name)throw new Exception("Rename failed");
        f=new Fake{Fail=true};try{Rename(new List<Change>{c},f);throw new Exception("Expected error");}catch{if(f.Calls!=2||f.Items["cable"].name!="old")throw new Exception("Rollback failed");}
        f=new Fake{Deny=true};bool denied=false;try{Rename(new List<Change>{c},f);}catch(Exception ex){denied=true;if(ex.Message.Contains("rollback:"))throw new Exception("False rollback failure");}if(!denied||f.Calls!=1)throw new Exception("Rejected write retried during rollback");
        f=new Fake{Derived=true};Rename(new List<Change>{c},f);if(f.Items["cable"].description!=c.new_description)throw new Exception("Derived name rejected");
        var originals=new Dictionary<string,Endpoint>{{"cable",new Endpoint{id="cable",adapter="VB-Audio Virtual Cable",name="old",description="old"}}};
        var restore=new Change{id="cable",name=f.Items["cable"].name,description=c.new_description,new_name="old",new_description="old"};Rename(new List<Change>{restore},f,originals);if(f.Items["cable"].description!="old")throw new Exception("Approved restoration failed");
        f=new Fake();f.Items["cable"].adapter="Other device";try{Rename(new List<Change>{c},f);}catch{}if(f.Calls!=0)throw new Exception("Wrong device changed");
        f=new Fake();c.name="stale";try{Rename(new List<Change>{c},f);}catch{}if(f.Calls!=0)throw new Exception("Stale name changed");
        f=new Fake();try{Rename(new List<Change>(),f);}catch{}if(f.Calls!=0)throw new Exception("Empty transaction changed device");
    }
#endif
}

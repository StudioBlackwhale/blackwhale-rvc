using System;
using System.IO;
using System.IO.Pipes;
using System.Text;
using System.Diagnostics;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Collections.Generic;
using System.Web.Script.Serialization;

[assembly: AssemblyTitle("Blackwhale RVCv2 Client Setup")]
[assembly: AssemblyDescription("Blackwhale RVCv2 Client Setup")]
[assembly: AssemblyProduct("Blackwhale RVCv2 Client")]
[assembly: AssemblyCompany("Studio Blackwhale")]
[assembly: AssemblyCopyright("© 2026 Studio Blackwhale · MIT-licensed code")]
[assembly: AssemblyVersion("4.0.0.0")]

// One approval, one connection, bounded operations. Never accepts a shell command,
// arbitrary executable, Python script or registry path from the unelevated UI.
static class SetupAdmin {
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool GetNamedPipeServerProcessId(IntPtr pipe,out uint pid);
    static readonly JavaScriptSerializer Json=new JavaScriptSerializer{MaxJsonLength=65536};
    static string Quote(string value){if(value.Contains("\"")||value.Contains("\n"))throw new Exception("Invalid argument");return "\""+value+"\"";}
    static string Resource(string name){using(var r=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream(name)))return r.ReadToEnd().Trim();}
    static string Required(Dictionary<string,object> d,string key){object v;if(!d.TryGetValue(key,out v)||!(v is string))throw new Exception("Missing "+key);return (string)v;}
    static bool Flag(Dictionary<string,object> d,string key){object v;return d.TryGetValue(key,out v)&&v is bool&&(bool)v;}
    static string Destination(string path){
        string full=Path.GetFullPath(path);
        if(!Path.IsPathRooted(path)||full.StartsWith("\\\\")||full.TrimEnd('\\')==Path.GetPathRoot(full).TrimEnd('\\')||full.Length>150||File.Exists(Path.Combine(full,"rvc-build.json")))throw new Exception("Invalid installation destination");
        Quote(full);return full;
    }
    static FileStream Verified(string path,string hashResource){
        var file=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read);
        try{using(var sha=SHA256.Create())if(BitConverter.ToString(sha.ComputeHash(file)).Replace("-","")!=Resource(hashResource))throw new Exception("Installer component verification failed");return file;}
        catch{file.Dispose();throw;}
    }
    static int Run(string path,string args){
        using(var p=Process.Start(new ProcessStartInfo(path,args){WorkingDirectory=Path.GetDirectoryName(path),UseShellExecute=false,CreateNoWindow=true,WindowStyle=ProcessWindowStyle.Hidden})){p.WaitForExit();return p.ExitCode;}
    }
    [STAThread] static int Main(string[] args){
#if TEST
        if(args.Length==1&&args[0]=="--self-test"){SelfTest();return 0;}
        if(args.Length==1&&args[0]=="--inspect"){foreach(var e in new WindowsEndpoints().List().Values)Console.WriteLine(e.id+" "+e.name);return 0;}
#endif
        if(args.Length!=3||!args[0].StartsWith("BlackwhaleSetup-"))return 2;
        try{
#if !TEST
            if(!new WindowsPrincipal(WindowsIdentity.GetCurrent()).IsInRole(WindowsBuiltInRole.Administrator))throw new Exception("Administrator approval is required");
#endif
            int parentId=int.Parse(args[1]);string token=args[2];
            using(var pipe=new NamedPipeClientStream(".",args[0],PipeDirection.InOut,PipeOptions.None,TokenImpersonationLevel.Identification)){
                pipe.Connect(30000);uint server;
                if(!GetNamedPipeServerProcessId(pipe.SafePipeHandle.DangerousGetHandle(),out server)||server!=parentId)throw new Exception("Unexpected setup process");
                using(var reader=new BinaryReader(pipe,Encoding.UTF8,true))using(var writer=new BinaryWriter(pipe,Encoding.UTF8,true)){
                    writer.Write(token);writer.Flush();
                    string target=null;Dictionary<string,object> config=null;bool engineUsed=false,vendorUsed=false;int operations=0;
                    Dictionary<string,Endpoint> originalNames=null;
                    while(operations++<32){
                        string command=reader.ReadString(),payload=reader.ReadString();if(payload.Length>65536)throw new Exception("Request too large");
                        int code=0;string error="";
                        try{
                            if(command=="quit"){writer.Write(0);writer.Write("");writer.Flush();return 0;}
                            if(command=="configure"){
                                if(config!=null)throw new Exception("Already configured");
                                config=Json.Deserialize<Dictionary<string,object>>(payload);target=Destination(Required(config,"destination"));
                                if(Flag(config,"resume")&&!Flag(config,"update"))throw new Exception("Invalid recovery options");
                                if(Flag(config,"update")&&(!Flag(config,"machine")||Flag(config,"cable")||Flag(config,"alias")))throw new Exception("Invalid update options");
                            }else{
                                if(config==null)throw new Exception("Not configured");
                                if(Flag(config,"update")&&command!="engine")throw new Exception("Updates keep current audio settings");
                                string directory=Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
                                if(command=="engine"){
                                    if(!Flag(config,"machine")||engineUsed)throw new Exception("Engine operation not allowed");engineUsed=true;
                                    string language=Required(config,"language");if(Array.IndexOf(new[]{"en_US","ko_KR","ja_JP","zh_CN","zh_TW"},language)<0)throw new Exception("Invalid language");
                                    string cancel=Required(config,"cancelEvent");if(!cancel.StartsWith("Global\\BlackwhaleSetupCancel-")||cancel.Length>100)throw new Exception("Invalid cancel event");
                                    long hwnd=long.Parse(Required(config,"hwnd"));
                                    string engine=Path.Combine(directory,"engine.exe");
#if SINGLE_SLICE
                                    engine=Path.Combine(directory,"Blackwhale-RVCv2-Client-4.0-Setup.exe");
                                    using(Verified(Path.Combine(directory,"Blackwhale-RVCv2-Client-4.0-Setup-1.bin"),"slice.sha256"))
#endif
                                    using(Verified(engine,"engine.sha256"))code=Run(engine,"/VERYSILENT /SUPPRESSMSGBOXES /SP- /NORESTART /RESTARTEXITCODE=3010 /MANAGED=1 /ALLUSERS /BWUPDATE="+(Flag(config,"update")?"1":"0")+" /BWRESUME="+(Flag(config,"resume")?"1":"0")+" /CLIENTLANG="+language+" /CANCELEVENT="+Quote(cancel)+" /PROGRESSHWND="+hwnd+" /LOG="+Quote(Path.Combine(directory,"engine.log"))+" /DIR="+Quote(target)+" /TASKS="+Quote(Flag(config,"desktop")?"desktopicon":""));
                                }else if(command=="vendor"){
                                    if(!Flag(config,"cable")||vendorUsed)throw new Exception("Driver operation not allowed");vendorUsed=true;
                                    string vendor=Path.Combine(target,"vendor","VB-CABLE","VBCABLE_Setup_x64.exe");
                                    using(Verified(vendor,"vendor.sha256"))code=Run(vendor,"-i -h");
                                }else if(command=="rename"){
                                    if(!Flag(config,"alias"))throw new Exception("Name changes not selected");
                                    var api=new WindowsEndpoints();
                                    if(originalNames==null)originalNames=api.List();
                                    Rename(Json.Deserialize<List<Change>>(payload),api,originalNames);
                                }else throw new Exception("Unknown setup operation");
                            }
                        }catch(Exception ex){code=1;error=ex.ToString();}
                        writer.Write(code);writer.Write(error);writer.Flush();
                    }
                }
            }
        }catch{ return 1; }
        return 0;
    }
    public sealed class Endpoint { public string id,name,description,adapter; }
    public sealed class Change { public string id,name,description,new_name,new_description; }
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
        var c=new Change{id="cable",name="old",description="old",new_name="Blackwhale Output",new_description="Blackwhale Output"};
        var f=new Fake();Rename(new List<Change>{c},f);if(f.Items["cable"].name!=c.new_name)throw new Exception("Rename failed");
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

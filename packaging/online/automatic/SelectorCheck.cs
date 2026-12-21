using System;
using System.IO;
using System.Reflection;
using System.Text;

internal static class SelectorCheck {
    static void Check(bool value) {
        if (!value) throw new Exception("Selector test failed");
    }

    static void CheckOfflineFallback(string label, Blackwhale.DownloadFile file) {
        string home=Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location),
                                 "media-"+Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(home);
        string assets=Path.Combine(home,"assets"), cache=Path.Combine(home,"cache");
        Directory.CreateDirectory(assets);
        Directory.CreateDirectory(cache);
        string part=Path.Combine(assets,Path.GetFileName(new Uri(file.parts[0].url).AbsolutePath));
        string local=Path.Combine(home,OnlineSetup.SliceName);
        var storage=new Blackwhale.Storage(cache);
        string saved=storage.PathOf(file), partial=storage.TempOf(file);
        string bad=new String('X',label.Length);
        int failures=0;
        Action<string> verify=which=>{
            try {
                OnlineSetup.Prepare(home,false,false,0,(t,x)=>{},System.Threading.CancellationToken.None);
                byte[] data=new byte[label.Length];
                OnlineSetup.ReadBlock(data,data.Length);
                if(Encoding.ASCII.GetString(data)!=label)throw new InvalidDataException("unexpected payload");
                Console.WriteLine("PASS "+which+" "+label);
            } catch(Exception e) {
                Console.WriteLine("FAIL "+which+" "+label+" "+e.GetType().Name+" "+e.Message);
                failures++;
            } finally {OnlineSetup.Release(false);}
        };
        OnlineTestPaths.Home=home;
        OnlineTestPaths.Cache=cache;
        File.WriteAllText(local,bad,Encoding.ASCII);
        File.WriteAllText(part,label,Encoding.ASCII);
        verify("invalid adjacent file, valid parts");
        Check(File.ReadAllText(local)==bad);
        File.WriteAllText(part,bad,Encoding.ASCII);
        File.WriteAllText(saved,label,Encoding.ASCII);
        verify("invalid media, valid cache");
        Check(File.ReadAllText(part)==bad);
        File.Delete(local);File.Delete(part);File.Delete(saved);
        File.WriteAllText(partial,label+"extra",Encoding.ASCII);
        verify("oversized partial, valid prefix");
        Check(failures==0);
        Check(!File.Exists(partial) && File.ReadAllText(saved)==label);
    }

    public static void Run() {
        Check(SetupDisplay.IsNvidia(@"PCI\VEN_10DE&DEV_2704&SUBSYS_12341028&REV_A1\4&1234E&0&0008"));
        Check(SetupDisplay.IsNvidia(@"pci\ven_10de&dev_1b80\phy"));
        foreach (string value in new []{null, "", @"PCI\VEN_10DE&DEV_1\0",
                    @"PCI\VEN_1002&DEV_2704\0", @"PCI\VEN_8086&DEV_2704\0", "NVIDIA GeForce",
                    @"USB\VEN_10DE&DEV_2704\0", @"ROOT\VEN_10DE&DEV_2704\0",
                    @"PCI\VEN_10DE0&DEV_2704\0", @"PCI\VEN_10DE&DEV_2704"}) {
            Check(!SetupDisplay.IsNvidia(value));
        }
        bool gpu=SetupDisplay.HasNvidia();
        string label=gpu?"cuda":"cpu";
        Check(SetupPayloadInfo.Handshake("test")=="test."+(gpu?CudaPayload.SliceHash:CpuPayload.SliceHash));
        Check(SetupPayloadInfo.SliceBytes==(gpu?CudaPayload.SliceBytes:CpuPayload.SliceBytes));
        Check(SetupPayloadInfo.RequiredBytes==(gpu?CudaPayload.RequiredBytes:CpuPayload.RequiredBytes));
        using(var r=SetupPayloadInfo.OpenWrapper()) Check(r.ReadByte()==77);
        using(var r=new StreamReader(SetupPayloadInfo.Resource("license.txt"))) Check(r.ReadToEnd()==label);
        SetupPayloadInfo.CheckDevice();
        var catalog=typeof(OnlineSetup).GetMethod("ReadCatalog",BindingFlags.Static|BindingFlags.NonPublic);
        Check(catalog!=null);
        var parsed=(Blackwhale.Catalog)catalog.Invoke(null,null);
        Check(parsed.packages[0].files[0].size==SetupPayloadInfo.SliceBytes);
        // Drive the existing private extraction routine on non-executable test data.
        string home=Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location),
                                 Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(home);
        string part=Path.Combine(home,"fixture.txt"), output=Path.Combine(home,"engine.txt");
        File.WriteAllBytes(part,Encoding.ASCII.GetBytes(label));
        OnlineSetup.OpenSource(new[]{part});
        try {
            var extract=typeof(SetupWizard).GetMethod("ExtractPackage",BindingFlags.Static|BindingFlags.NonPublic);
            extract.Invoke(null,new object[]{"unused",output,home,false,new Func<string,string>(x=>x),
                new Func<bool>(()=>false),new Action<int>(x=>{})});
            Check(File.ReadAllText(Path.Combine(home,OnlineSetup.SliceName))==label);
            Check(File.ReadAllText(output)==String.Concat(System.Linq.Enumerable.Repeat(label,4096)));
        } finally {OnlineSetup.Release(false);}
        CheckOfflineFallback(label,parsed.packages[0].files[0]);
        Console.WriteLine("Selected "+label+" with matching catalog, image, handshake and hashes.");
    }
}

internal static class OnlineTestPaths { internal static string Home,Cache; }

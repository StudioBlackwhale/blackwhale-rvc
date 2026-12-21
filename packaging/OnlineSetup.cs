#if ONLINE_SETUP
#if !SINGLE_SLICE
#error Online setup requires a single Inno data slice
#endif
using System;
using System.IO;
using System.Net;
using System.Text;
using System.Linq;
using System.Reflection;
using System.Globalization;
using System.Collections.Generic;
using System.Threading;
using System.Security.Cryptography;
using Blackwhale;

// Only the normal, unelevated frontend can access the network. The administrator
// worker accepts exactly one fixed-length byte stream, never a cache path or URL.
static class OnlineSetup
{
    internal const string SliceName="Blackwhale-RVCv2-Client-4.0-Setup-1.bin";
    const int BlockSize=1048576;
    const int RequestBlock=-103;
    [ThreadStatic] static BinaryReader workerInput;
    [ThreadStatic] static BinaryWriter workerOutput;
    static readonly List<FileStream> sources=new List<FileStream>();
    static int position;
    static long sent;
    static string ownedCache;
    static byte[] frame;
    static Blackwhale.DownloadFile ownedFile;

    internal static void SetWorker(BinaryReader input,BinaryWriter output) {
        workerInput=input; workerOutput=output;
    }
    internal static void OpenSource(string[] paths) {
        if(sources.Count!=0 || workerInput!=null)throw new InvalidOperationException();
        long sum=0;
        try {
            foreach(string path in paths) {
                if((File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0)throw new InvalidDataException();
                var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read,BlockSize,FileOptions.SequentialScan);
                sources.Add(stream);
                sum=checked(sum+stream.Length);
            }
            if(sum!=SetupPayloadInfo.SliceBytes)throw new InvalidDataException();
            position=0;sent=0;
        } catch { Release(false);throw; }
    }
    internal static void Release(bool success) {
        foreach(var stream in sources)stream.Dispose();
        sources.Clear();position=0;sent=0;frame=null;
        if(success && ownedCache!=null && ownedFile!=null) {
            // Never delete adjacent offline media or recurse through a user directory.
            try {
                string path=new Storage(ownedCache).PathOf(ownedFile);
                if(new FileInfo(path).Length==ownedFile.size)File.Delete(path);
                Directory.Delete(ownedCache,false);
            } catch(IOException){} catch(UnauthorizedAccessException){} catch(DownloadError){}
        }
        ownedCache=null;ownedFile=null;
    }
    static void Fill(byte[] buffer,int count) {
        int n=0;
        while(n<count) {
            if(position>=sources.Count)throw new EndOfStreamException();
            int got=sources[position].Read(buffer,n,count-n);
            if(got==0) {position++;continue;}
            n+=got;
        }
    }
    internal static int ReadBlock(byte[] buffer,int count) {
        if(count<=0||count>BlockSize||count>buffer.Length)throw new InvalidDataException();
        if(workerInput==null) { Fill(buffer,count); return count; }
        workerOutput.Write(RequestBlock);
        workerOutput.Write(count);
        workerOutput.Flush();
        int filled=0;
        while(filled<count) {
            int got=workerInput.Read(buffer,filled,count-filled);
            if(got<=0)throw new EndOfStreamException();
            filled+=got;
        }
        return filled;
    }
    internal static int ReadResponse(BinaryReader reader,BinaryWriter writer) {
        int value;
        while((value=reader.ReadInt32())==RequestBlock) {
            int requested=reader.ReadInt32();
            if(requested<=0||requested!=Math.Min((long)BlockSize,SetupPayloadInfo.SliceBytes-sent))
                throw new InvalidDataException("Invalid installer block size");
            if(frame==null)frame=new byte[BlockSize];
            Fill(frame,requested);
            writer.Write(frame,0,requested);writer.Flush();
            sent+=requested;
        }
        return value;
    }
    internal static string CacheFor(string digest) {
        string basePath=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        if(String.IsNullOrEmpty(basePath))throw new InvalidDataException();
        return Path.Combine(basePath,"StudioBlackwhale","SetupCache",digest.Substring(0,24));
    }
    static Catalog ReadCatalog() {
        var data=Catalog.Load(null);
        if(data.packages.Length!=1||data.packages[0].files.Length!=1)throw new InvalidDataException();
        var file=data.packages[0].files[0];
        if(file.path!=SliceName||file.size!=SetupPayloadInfo.SliceBytes||file.extract.Length!=0)throw new InvalidDataException();
        using(var input=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("slice.sha256")))
            if(!String.Equals(input.ReadToEnd().Trim(),file.sha256,StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Unexpected data identity");
        return data;
    }
    // Matching media can travel beside this very same setup for offline use.
    static string[] Media(DownloadFile file) {
        string home=Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
        string adjacent=Path.Combine(home,SliceName);
        if(File.Exists(adjacent)&&new FileInfo(adjacent).Length==file.size)return new[]{adjacent};
        var result=new List<string>();
        foreach(var part in file.parts) {
            string name=Path.GetFileName(new Uri(part.url).AbsolutePath);
            if(!name.EndsWith("-"+part.sha256+".part",StringComparison.Ordinal))return null;
            Catalog.CheckName(name);
            string path=Path.Combine(home,"assets",name);
            if(!File.Exists(path)||new FileInfo(path).Length!=part.size)return null;
            result.Add(path);
        }
        return result.ToArray();
    }

    static long StageBytes { get {return SetupPayloadInfo.SliceBytes+128L*1024*1024;} }
    static Dictionary<string,long> Required(string destination,bool machine,bool resume,DownloadFile file,bool media) {
        var volumes=new Dictionary<string,long>(StringComparer.OrdinalIgnoreCase);
        Action<string,long> reserve=(folder,bytes)=>{
            string drive=Path.GetPathRoot(folder);
            long prior;volumes.TryGetValue(drive,out prior);volumes[drive]=checked(prior+bytes);
        };
        if(!resume)reserve(destination,SetupPayloadInfo.RequiredBytes);
        reserve(machine?Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles):Path.GetTempPath(),StageBytes);
        if(!media) {
            string folder=CacheFor(file.sha256);
            var store=new Storage(folder);
            string saved=store.PathOf(file),partial=store.TempOf(file);
            long have=File.Exists(saved)?new FileInfo(saved).Length:(File.Exists(partial)?new FileInfo(partial).Length:0);
            reserve(folder,file.size-Math.Min(have,file.size));
        }
        return volumes;
    }
    internal static string Space(string destination,bool machine,bool resume,int lang) {
        try {
            var file=ReadCatalog().packages[0].files[0];
            bool media=Media(file)!=null;
            var bytes=Required(destination,machine,resume,file,media);
            var needs=bytes.Select(p=>p.Key.TrimEnd('\\')+" "+(Math.Ceiling(p.Value/100000000.0)/10).ToString("0.0",CultureInfo.InvariantCulture)+" GB");
            string space=String.Join("   ",needs);
            return media?String.Format(L("offlineSize",lang),space):String.Format(L("onlineSize",lang),Size(),space);
        } catch { return L("checkPath",lang); }
    }
    internal static string FormatSize(long bytes) {
        if(bytes<1000000)return bytes.ToString("N0",CultureInfo.InvariantCulture)+" B";
        if(bytes<1000000000)return (bytes/1000000.0).ToString("0.00",CultureInfo.InvariantCulture)+" MB";
        return (bytes/1000000000.0).ToString("0.00",CultureInfo.InvariantCulture)+" GB";
    }
    internal static string Size() {return FormatSize(SetupPayloadInfo.SliceBytes);}

    internal static void Prepare(string destination,bool machine,bool resume,int lang,
        Action<string,long> report,CancellationToken token) {
        if(workerInput!=null)throw new InvalidOperationException();
        token.ThrowIfCancellationRequested();
        var plan=ReadCatalog();
        var file=plan.packages[0].files[0];
        string[] media=Media(file);
        var volumes=Required(destination,machine,resume,file,media!=null);
        foreach(var volume in volumes) {
            token.ThrowIfCancellationRequested();
            if(new DriveInfo(volume.Key).AvailableFreeSpace<volume.Value)
                throw new IOException(SetupText.Get("disk",lang));
        }
        if(media!=null) {
            report(L("media",lang),0);
            OpenSource(media);
            // The outer CopySlice verifies the entire concatenation before starting Inno.
            return;
        }
        string cache=CacheFor(file.sha256);
        var storage=new Storage(cache);
        ServicePointManager.SecurityProtocol=SecurityProtocolType.Tls12;
        // Only this immutable, digest-specific cache file can ever be refreshed.
        string saved=storage.PathOf(file);
        if(File.Exists(saved)) {
            bool valid=false;
            using(var input=File.OpenRead(saved))
            using(var digest=new SHA256CryptoServiceProvider()) {
                if(input.Length==file.size) {
                    var bytes=new byte[BlockSize];
                    int read;
                    while((read=input.Read(bytes,0,bytes.Length))>0) {
                        token.ThrowIfCancellationRequested();
                        digest.TransformBlock(bytes,0,read,null,0);
                        report(L("verify",lang),input.Position);
                    }
                    digest.TransformFinalBlock(bytes,0,0);
                    valid=String.Equals(BitConverter.ToString(digest.Hash).Replace("-",""),file.sha256,StringComparison.OrdinalIgnoreCase);
                }
            }
            if(!valid)File.Delete(storage.PathOf(file));
        }
        if(!File.Exists(saved)) {
            report(L("transfer",lang),0);
            Runner.Run(cache,plan.packages,p=>{
                string stage=p.Status.Contains("확인")?"verify":p.Status.Contains("연결")?"reconnect":"transfer";
                report(L(stage,lang),p.Done);
            },token);
        }
        token.ThrowIfCancellationRequested();
        OpenSource(new[]{saved});ownedCache=cache;ownedFile=file;
    }

    static readonly Dictionary<string,string[]> Strings=new Dictionary<string,string[]> {
        {"onlineSize",new[]{"Download {0}    •    Space required  {1}","다운로드 {0}    ·    필요 공간  {1}","ダウンロード {0}    ·    必要容量  {1}","下载 {0}    ·    所需空间  {1}","下載 {0}    ·    所需空間  {1}"}},
        {"offlineSize",new[]{"Space required  {0}","필요 공간  {0}","必要容量  {0}","所需空间  {0}","所需空間  {0}"}},
        {"checkPath",new[]{"Check your installation and temporary folders.","설치 경로와 임시 폴더를 확인하세요.","インストール先と一時フォルダーを確認してください。","请检查安装和临时文件夹。","請檢查安裝和暫存資料夾。"}},
        {"prepare",new[]{"Preparing installation files","설치 파일 준비 중","インストールファイルの準備中","正在准备安装文件","正在準備安裝檔案"}},
        {"transfer",new[]{"Downloading installation data","설치 데이터 다운로드 중","インストールデータをダウンロード中","正在下载安装数据","正在下載安裝資料"}},
        {"verify",new[]{"Verifying installation data","설치 데이터 확인 중","インストールデータを確認中","正在验证安装数据","正在驗證安裝資料"}},
        {"media",new[]{"Using local installation data","로컬 설치 데이터 사용 중","ローカルのインストールデータを使用中","正在使用本地安装数据","正在使用本機安裝資料"}},
        {"retry",new[]{"Retry","다시 시도","再試行","重试","重試"}},
        {"reconnect",new[]{"Reconnecting","다시 연결 중","再接続中","正在重新连接","正在重新連線"}},
        {"paused",new[]{"Setup files could not be prepared","설치 파일을 준비하지 못했습니다","インストールファイルを準備できませんでした","无法准备安装文件","無法準備安裝檔案"}},
        {"stopped",new[]{"Open this setup again to resume the download.","이 설치 프로그램을 다시 열면 중단한 부분부터 이어받을 수 있습니다.","再度セットアップを実行するとダウンロードを再開できます。","再次打开此安装程序即可继续下载。","再次開啟這個安裝程式即可繼續下載。"}},
        {"closeClient",new[]{"Close RVC and retry. Setup will reuse the downloaded data.","RVC를 종료한 뒤 다시 시도하세요. 받은 데이터는 그대로 사용합니다.","RVC を終了して再試行してください。取得済みのデータを再利用します。","请关闭 RVC 后重试。将重新使用已下载的数据。","請關閉 RVC 後重試。將重複使用已下載的資料。"}},
        {"recover",new[]{"Check connection and disk space, then retry. Setup will reuse saved data.","네트워크와 여유 공간을 확인하고 다시 시도하세요. 받은 데이터는 이어서 사용합니다.","接続と空き容量を確認し、再試行してください。保存済みのデータを再利用します。","请检查网络和磁盘空间后重试。将重复使用已保存的数据。","請檢查網路和磁碟空間後重試。將重複使用已儲存的資料。"}},
        {"cached",new[]{"Ready to install","설치 준비 완료","インストールの準備完了","准备安装","準備安裝"}}
    };
    internal static string L(string name,int language){return Strings[name][language];}
}
#endif
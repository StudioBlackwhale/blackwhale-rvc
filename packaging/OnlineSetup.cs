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
    static IEnumerable<string[]> Media(DownloadFile file) {
        string home=Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
        string adjacent=Path.Combine(home,SliceName);
        if(File.Exists(adjacent))yield return new[]{adjacent};
        var result=new List<string>();
        foreach(var part in file.parts) {
            string name=Path.GetFileName(new Uri(part.url).AbsolutePath);
            if(!name.EndsWith("-"+part.sha256+".part",StringComparison.Ordinal))yield break;
            Catalog.CheckName(name);
            string path=Path.Combine(home,"assets",name);
            if(!File.Exists(path))yield break;
            result.Add(path);
        }
        yield return result.ToArray();
    }

    // A stale adjacent file must not mask good split media or the resume cache.
    // Keep the verified handles open. CopySlice still verifies the bytes it receives.
    static bool Matches(IEnumerable<FileStream> inputs,DownloadFile file,Action<long> report,CancellationToken token) {
        long done=0;
        var bytes=new byte[BlockSize];
        using(var digest=new SHA256CryptoServiceProvider()) {
            foreach(var input in inputs) {
                int n;
                while((n=input.Read(bytes,0,bytes.Length))>0) {
                    token.ThrowIfCancellationRequested();
                    digest.TransformBlock(bytes,0,n,null,0);
                    done+=n;report(done);
                }
                input.Position=0;
            }
            digest.TransformFinalBlock(bytes,0,0);
            return done==file.size && String.Equals(BitConverter.ToString(digest.Hash).Replace("-",""),
                file.sha256,StringComparison.OrdinalIgnoreCase);
        }
    }
    static bool OpenMatchingMedia(DownloadFile file,Action<long> report,CancellationToken token) {
        foreach(string[] paths in Media(file)) {
            token.ThrowIfCancellationRequested();
            bool ok=false;
            try {
                OpenSource(paths);
                if(Matches(sources,file,report,token)) {ok=true;return true;}
            } catch(InvalidDataException) {
            } catch(IOException) {
            } catch(UnauthorizedAccessException) {
            } finally {if(!ok)Release(false);}
        }
        return false;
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
        Catalog plan;
        try {plan=ReadCatalog();}
        catch(InvalidDataException){throw DownloadError.InvalidCatalog();}
        catch(ArgumentException){throw DownloadError.InvalidCatalog();}
        catch(InvalidOperationException){throw DownloadError.InvalidCatalog();}
        var file=plan.packages[0].files[0];
        bool media=OpenMatchingMedia(file,done=>report(L("verify",lang),done),token);
        var volumes=Required(destination,machine,resume,file,media);
        foreach(var volume in volumes) {
            token.ThrowIfCancellationRequested();
            SetupSpaceException.Require(volume.Key,volume.Value,key=>SetupText.Get(key,lang));
        }
        if(media) {
            report(L("media",lang),file.size);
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
                valid=input.Length==file.size && Matches(new[]{input},file,done=>report(L("verify",lang),done),token);
            if(!valid)File.Delete(storage.PathOf(file));
        }
        if(!File.Exists(saved)) {
            // Only repair a digest-specific setup partial, after the ordinary
            // hard-link and reparse-point checks. Runner verifies every prefix.
            string partial=storage.TempOf(file);
            if(File.Exists(partial) && new FileInfo(partial).Length>file.size)
                using(storage.OpenStage(file,true)) {}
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
        {"prepare",new[]{"Preparing installation files","설치 파일 준비 중","インストールファイルの準備中","正在准备安装文件","正在準備安裝檔案","Preparando los archivos de instalación","Preparando os arquivos de instalação","Подготовка установочных файлов","Préparation des fichiers d’installation","Installationsdateien werden vorbereitet"}},
        {"transfer",new[]{"Downloading installation data","설치 데이터 다운로드 중","インストールデータをダウンロード中","正在下载安装数据","正在下載安裝資料","Descargando los datos de instalación","Baixando os dados de instalação","Загрузка установочных данных","Téléchargement des données d’installation","Installationsdaten werden heruntergeladen"}},
        {"verify",new[]{"Verifying installation data","설치 데이터 확인 중","インストールデータを確認中","正在验证安装数据","正在驗證安裝資料","Verificando los datos de instalación","Verificando os dados de instalação","Проверка установочных данных","Vérification des données d’installation","Installationsdaten werden geprüft"}},
        {"media",new[]{"Using local installation data","로컬 설치 데이터 사용 중","ローカルのインストールデータを使用中","正在使用本地安装数据","正在使用本機安裝資料","Usando los datos de instalación locales","Usando os dados de instalação locais","Используются локальные установочные данные","Utilisation des données d’installation locales","Lokale Installationsdaten werden verwendet"}},
        {"retry",new[]{"Retry","다시 시도","再試行","重试","重試","Reintentar","Tentar novamente","Повторить","Réessayer","Erneut versuchen"}},
        {"reconnect",new[]{"Reconnecting","다시 연결 중","再接続中","正在重新连接","正在重新連線","Reconectando","Reconectando","Повторное подключение","Reconnexion","Verbindung wird wiederhergestellt"}},
        {"paused",new[]{"Setup files could not be prepared","설치 파일을 준비하지 못했습니다","インストールファイルを準備できませんでした","无法准备安装文件","無法準備安裝檔案","No se pudieron preparar los archivos","Falha ao preparar os arquivos de instalação","Не удалось подготовить файлы установки","Échec de la préparation des fichiers","Vorbereitung der Dateien fehlgeschlagen"}},
        {"stopped",new[]{"Open this setup again to resume the download.","이 설치 프로그램을 다시 열면 중단한 부분부터 이어받을 수 있습니다.","再度セットアップを実行するとダウンロードを再開できます。","再次打开此安装程序即可继续下载。","再次開啟這個安裝程式即可繼續下載。","Vuelve a abrir este instalador para reanudar la descarga.","Abra este instalador novamente para retomar o download.","Снова откройте этот установщик, чтобы продолжить загрузку.","Rouvrez ce programme d’installation pour reprendre le téléchargement.","Öffnen Sie dieses Installationsprogramm erneut, um den Download fortzusetzen."}},
        {"recover",new[]{"Setup will reuse downloaded data.","받은 데이터는 이어서 사용합니다.","ダウンロード済みのデータは再利用します。","将继续使用已下载的数据。","將繼續使用已下載的資料。","Se reutilizarán los datos descargados.","Os dados baixados serão reutilizados.","Уже загруженные данные будут использованы повторно.","Les données téléchargées seront réutilisées.","Bereits heruntergeladene Daten werden wiederverwendet."}},
        {"cached",new[]{"Ready to install","설치 준비 완료","インストールの準備完了","准备安装","準備安裝","Todo listo para instalar","Tudo pronto para instalar","Всё готово к установке","Prêt pour l’installation","Bereit zur Installation"}}
    };
    internal static IEnumerable<string> Keys {get{return Strings.Keys;}}
    internal static string L(string name,int language){return Strings[name][language];}
}
#endif
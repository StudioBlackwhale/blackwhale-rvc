using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Security.Cryptography;
using System.Threading;

namespace Blackwhale
{
    internal sealed class Runner
    {
        readonly byte[] buffer = new byte[256*1024];
        readonly Stopwatch clock = Stopwatch.StartNew();
        readonly CancellationToken token;
        readonly Action<TransferProgress> report;
        readonly Storage store;
        readonly DownloadFile[] files;
        readonly bool verifyOnly;
        long total, completed, received, last;
        string name="";
        int index;

        Runner(string root, Package[] packages, Action<TransferProgress> callback, CancellationToken ct, bool verify)
        {
            if (packages==null || packages.Length==0) throw new DownloadError("목록에 파일이 없습니다.");
            store=new Storage(root);
            files=packages.SelectMany(p=>p.files).ToArray();
            total=files.Sum(f=>f.size);
            token=ct;
            report=callback;
            verifyOnly=verify;
        }
        internal static void Run(string root, Package[] packages, Action<TransferProgress> report,
            CancellationToken token, bool verifyOnly=false)
        {
            try { new Runner(root,packages,report,token,verifyOnly).Execute(); }
            catch (Exception ex)
            {
                token.ThrowIfCancellationRequested();
                if (ex is DownloadError || ex is OperationCanceledException) throw;
                if (ex is UnauthorizedAccessException) throw new DownloadError("파일을 쓸 수 없습니다. 저장 폴더의 권한을 확인하세요.");
                if (ex is PathTooLongException) throw new DownloadError("더 짧은 저장 경로를 선택하세요.");
                if (ex is InvalidDataException) throw new DownloadError("폴더 이름이나 압축 파일을 확인하세요.");
                if (ex is IOException) throw new DownloadError("파일을 읽거나 쓸 수 없습니다. 여유 공간과 사용 중인 파일을 확인하세요.");
                throw new DownloadError("다운로드를 완료하지 못했습니다. 다시 시도하세요. ("+ex.GetType().Name+")");
            }
        }
        void Report(string status,long current=0,bool force=true)
        {
            long now=clock.ElapsedMilliseconds;
            if (!force && now-last < 120) return;
            last=now;
            report(new TransferProgress { Status=status,FileName=name,Index=index,Count=files.Length,Total=total,
                Done=Math.Min(total,completed+current),Received=received });
        }

        void Execute()
        {
            long needed=0;
            var available=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var file in files)
            {
                index++;
                foreach (var target in new LocalFile[] {file}.Concat(file.extract))
                {
                    token.ThrowIfCancellationRequested();
                    name=target.path;
                    string path=store.PathOf(target);
                    if (File.Exists(path))
                    {
                        Report("기존 파일 확인 중");
                        using (var input=File.Open(path,FileMode.Open,FileAccess.Read,FileShare.Read))
                        {
                            if (input.Length!=target.size || !Matches(input,0,target,"기존 파일 확인 중",false,target==file))
                                throw new DownloadError("같은 이름의 다른 파일이 있습니다. 기존 파일은 유지했습니다. 다른 폴더를 선택하세요. ("+name+")");
                        }
                        available.Add(target.path);
                        if (target==file) completed+=file.size;
                        continue;
                    }
                    if (verifyOnly) throw new DownloadError("파일이 없습니다. ("+name+")");
                    if (target.size >= 4294967296L && store.Drive.DriveFormat=="FAT32")
                        throw new DownloadError("4 GiB 이상의 파일은 NTFS 또는 exFAT 드라이브에 저장하세요.");
                    string tmp=store.TempOf(target);
                    long partial=File.Exists(tmp)?new FileInfo(tmp).Length:0;
                    if (partial>target.size) throw new DownloadError("임시 파일이 예상보다 큽니다. 다른 폴더를 선택하세요.");
                    needed+=target.size-partial;
                }
            }
            if (needed>store.Drive.AvailableFreeSpace)
                throw new DownloadError("저장 공간이 부족합니다. 약 "+Math.Ceiling(needed/1048576.0).ToString("N0")+" MiB의 여유 공간이 필요합니다.");
            index=0;
            foreach (var file in files)
            {
                index++;
                name=file.path;
                token.ThrowIfCancellationRequested();
                if (!available.Contains(file.path))
                {
                    using (var stage=store.OpenStage(file))
                    {
                        long start=0;
                        foreach (Part part in file.parts)
                        {
                            ReceivePart(stage,part,start);
                            start+=part.size;
                        }
                        stage.Flush(true);
                        if (stage.Length!=file.size || (file.parts.Length>1 && !Matches(stage,0,file,"전체 파일 확인 중",true)))
                            throw new DownloadError("조각을 합친 파일의 SHA-256이 일치하지 않습니다. ("+file.path+")");
                    }
                    token.ThrowIfCancellationRequested();
                    store.Publish(file);
                    completed+=file.size;
                }
                Report(available.Contains(file.path)?"기존 파일 사용":"다운로드 완료");
                if (file.extract.Any(x=>!available.Contains(x.path))) Extract(file,available);
            }
            Report(verifyOnly?"검증 완료":"모든 파일 준비 완료");
        }

        bool Matches(FileStream stream,long offset,Blob blob,string status,bool showLength,bool countVerified=false)
        {
            token.ThrowIfCancellationRequested();
            if (stream.Length<offset+blob.size) return false;
            stream.Position=offset;
            long left=blob.size;
            Report(status, showLength ? offset + blob.size : 0);
            using (var hash=new SHA256CryptoServiceProvider())
            {
                while (left>0)
                {
                    token.ThrowIfCancellationRequested();
                    int n=stream.Read(buffer,0,(int)Math.Min(left,buffer.Length));
                    if (n<=0) throw new DownloadError("검사 중 파일 길이가 바뀌었습니다.");
                    hash.TransformBlock(buffer,0,n,null,0);
                    left-=n;
                    if (countVerified) Report(status,blob.size-left,false);
                }
                hash.TransformFinalBlock(buffer,0,0);
                return String.Equals(BitConverter.ToString(hash.Hash).Replace("-",""),blob.sha256,StringComparison.OrdinalIgnoreCase);
            }
        }
        void ReceivePart(FileStream output, Part part, long start)
        {
            long end = start + part.size;
            if (output.Length>=end)
            {
                if (Matches(output,start,part,"저장된 조각 확인 중",true)) return;
                output.SetLength(start);
            }
            for (int pass=0; pass<2; pass++)
            {
                for (int attempt=0;output.Length<end;attempt++)
                {
                    token.ThrowIfCancellationRequested();
                    string status=output.Length>start?"이어받는 중":"다운로드 중";
                    Report(status, output.Length);
                    try
                    {
                        WebTransfer.Fetch(part,output,start,buffer,delegate(int n) {
                            received+=n;
                            Report(status,output.Position,false);
                        },token);
                    }
                    catch (RetryDownload error)
                    {
                        if (attempt>=2 || error.WaitSeconds>30) throw new DownloadError(error.Message);
                        int wait=Math.Max(1<<attempt,error.WaitSeconds);
                        Report(wait+"초 후 다시 연결합니다",output.Length);
                        if(token.WaitHandle.WaitOne(wait*1000)) token.ThrowIfCancellationRequested();
                    }
                }
                output.Flush();
                if (Matches(output,start,part,"SHA-256 확인 중",true)) return;
                output.SetLength(start);
                Report("손상된 조각을 다시 받습니다",start);
            }
            throw new DownloadError("파일 내용이 목록과 일치하지 않아 저장을 중단했습니다. ("+name+")");
        }

        void Extract(DownloadFile source, HashSet<string> available)
        {
            // The catalog specifies individual allowlisted names and bounded output sizes.
            using (var handle=File.OpenRead(store.PathOf(source)))
            using (var zip=new ZipArchive(handle,ZipArchiveMode.Read))
            foreach (var entry in source.extract)
            {
                if (available.Contains(entry.path)) continue;
                name=entry.path;
                token.ThrowIfCancellationRequested();
                Report("압축 파일 확인 중");
                var member=zip.GetEntry(entry.member);
                if (member==null || member.Length!=entry.size)
                    throw new DownloadError("압축 파일에 지정한 자료가 없습니다. ("+name+")");
                using (var output=store.OpenStage(entry))
                using (var input=member.Open())
                {
                    output.SetLength(0);
                    long left=entry.size;
                    while (left>0)
                    {
                        token.ThrowIfCancellationRequested();
                        int n=input.Read(buffer,0,(int)Math.Min(buffer.Length,left));
                        if (n==0) throw new DownloadError("압축 파일이 불완전합니다.");
                        output.Write(buffer,0,n);
                        left-=n;
                    }
                    output.Flush(true);
                    if (input.ReadByte()!=-1 || !Matches(output,0,entry,"압축 해제 결과 확인 중",false))
                        throw new DownloadError("압축 해제한 파일이 목록과 일치하지 않습니다. ("+name+")");
                }
                token.ThrowIfCancellationRequested();
                store.Publish(entry);
            }
        }
    }
}
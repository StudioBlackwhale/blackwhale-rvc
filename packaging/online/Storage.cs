using System;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

namespace Blackwhale
{
    internal sealed class Storage
    {
        [StructLayout(LayoutKind.Sequential)]
        struct HandleInfo
        {
            public uint Attributes;
            public System.Runtime.InteropServices.ComTypes.FILETIME Created,Accessed,Written;
            public uint Volume, High, Low, Links, IndexHigh, IndexLow;
        }
        [DllImport("kernel32.dll",SetLastError=true)]
        static extern bool GetFileInformationByHandle(SafeFileHandle file, out HandleInfo info);

        readonly string root;
        internal readonly DriveInfo Drive;

        internal Storage(string path)
        {
            if (String.IsNullOrWhiteSpace(path) || path.Length < 3 || path[1]!=':' || !Char.IsLetter(path[0]) ||
                (path[2]!='\\' && path[2]!='/'))
                throw new DownloadError("저장할 드라이브의 폴더를 선택하세요.");
            string cleaned=path.Replace('/','\\').TrimEnd('\\');
            if (cleaned.Length < 3 || cleaned.Length>220) throw new DownloadError("드라이브 안의 짧은 폴더 경로를 선택하세요.");
            foreach (string segment in cleaned.Substring(3).Split('\\')) Catalog.CheckName(segment);
            root = Path.GetFullPath(cleaned);
            Drive = new DriveInfo(Path.GetPathRoot(root));
            if (!Drive.IsReady || (Drive.DriveType!=DriveType.Fixed && Drive.DriveType!=DriveType.Removable && Drive.DriveType!=DriveType.Ram))
                throw new DownloadError("PC 또는 이동식 드라이브에서 폴더를 선택하세요.");
            CheckChain(root);
        }
        static void CheckChain(string path)
        {
            for (string current=path;!String.IsNullOrEmpty(current);current=Path.GetDirectoryName(current))
            {
                try
                {
                    if ((File.GetAttributes(current) & FileAttributes.ReparsePoint)!=0)
                        throw new DownloadError("바로 가기나 연결된 폴더가 없는 저장 위치를 선택하세요.");
                }
                catch (FileNotFoundException) { }
                catch (DirectoryNotFoundException) { }
            }
        }
        internal string PathOf(LocalFile f)
        {
            string path = Path.GetFullPath(Path.Combine(root,f.path.Replace('/','\\')));
            if (!path.StartsWith(root+"\\",StringComparison.OrdinalIgnoreCase) || Partial(path,f).Length >= 259)
                throw new DownloadError("저장 경로가 너무 깁니다. 상위 폴더를 선택하세요.");
            CheckChain(path);
            if (Directory.Exists(path)) throw new DownloadError("파일명과 같은 폴더가 이미 있습니다. 다른 위치를 선택하세요.");
            return path;
        }
        internal string TempOf(LocalFile f)
        {
            string path = Partial(PathOf(f),f);
            CheckChain(path);
            return path;
        }
        static string Partial(string file, LocalFile f)
        {
            return file+".bw-"+f.sha256.Substring(0,12)+".partial";
        }
        internal FileStream OpenStage(LocalFile desc)
        {
            string tmp=TempOf(desc);
            Directory.CreateDirectory(Path.GetDirectoryName(tmp));
            CheckChain(tmp);
            var file=new FileStream(tmp,File.Exists(tmp)?FileMode.Open:FileMode.CreateNew,FileAccess.ReadWrite,
                FileShare.None,128*1024,FileOptions.SequentialScan);
            try
            {
                HandleInfo info;
                if (!GetFileInformationByHandle(file.SafeFileHandle, out info) || info.Links!=1 ||
                    (info.Attributes & (uint)FileAttributes.ReparsePoint)!=0 || file.Length>desc.size)
                    throw new DownloadError("임시 파일을 안전하게 사용할 수 없습니다. 다른 폴더를 선택하세요.");
                return file;
            }
            catch {file.Dispose();throw;}
        }
        internal void Publish(LocalFile f)
        {
            string tmp=TempOf(f);
            string target=PathOf(f);
            File.Move(tmp,target); // same directory, never replace a user's existing file
        }
    }
}
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace Blackwhale
{
    internal sealed class Catalog
    {
        public int version { get; set; }
        public string title { get; set; }
        public string subtitle { get; set; }
        public Package[] packages { get; set; }

        internal static Catalog Load(string testCatalog)
        {
            Stream resource = Assembly.GetExecutingAssembly().GetManifestResourceStream("download.json");
#if TESTING
            if (testCatalog != null)
            {
                if (resource != null) resource.Dispose();
                resource = File.OpenRead(testCatalog);
            }
#endif
            if (resource == null) throw new InvalidDataException("다운로드 목록이 없습니다.");
            string text;
            using (resource)
            using (var reader = new StreamReader(resource, new UTF8Encoding(false, true)))
            {
                Check(resource.Length <= 4 * 1024 * 1024);
                text = reader.ReadToEnd();
            }
            var serializer = new JavaScriptSerializer { MaxJsonLength = 4194304, RecursionLimit = 16 };
            var catalog = serializer.Deserialize<Catalog>(text);
            Check(catalog != null);
            catalog.Validate();
            return catalog;
        }
        static void Check(bool valid)
        {
            if (!valid) throw new InvalidDataException("다운로드 목록의 이름, 경로, 크기 또는 출처가 올바르지 않습니다.");
        }
        static void Label(string s, int max)
        {
            Check(!String.IsNullOrWhiteSpace(s) && s.Length <= max && !s.Any(Char.IsControl));
        }
        static void Digest(string sha, long size)
        {
            Check(size > 0 && size <= (1L << 40) && sha != null && Regex.IsMatch(sha, @"\A[0-9a-f]{64}\z"));
        }
        internal static void CheckName(string name)
        {
            Check(!String.IsNullOrWhiteSpace(name) && !name.EndsWith(".") && !name.EndsWith(" ")
                && name.IndexOfAny(Path.GetInvalidFileNameChars()) < 0 && name.IndexOf('/') < 0 &&
                !Regex.IsMatch(name.Split('.')[0].TrimEnd(), @"\A(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])\z", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant));
        }
        static void Name(string value, HashSet<string> names, HashSet<string> folders)
        {
            Check(!String.IsNullOrWhiteSpace(value) && value.Length <= 160 && value.IndexOf('\\') < 0 &&
                value.IndexOf(".bw-",StringComparison.OrdinalIgnoreCase)<0 && !value.Any(c=> c >= '\u202a' && c <= '\u202e'));
            string prior = "";
            foreach (string segment in value.Split('/'))
            {
                CheckName(segment);
                if (prior.Length != 0) { Check(!names.Contains(prior)); folders.Add(prior); }
                prior = prior.Length==0 ? segment : prior + "/" + segment;
            }
            Check(!folders.Contains(value) && names.Add(value));
        }
        internal static bool Allowed(Uri uri, bool redirect)
        {
            if (uri == null || !uri.IsAbsoluteUri || uri.UserInfo != "" || uri.Fragment != "") return false;
#if TESTING
            if (uri.Scheme == "http" && uri.Host == "127.0.0.1") return true;
#endif
            if (uri.Scheme != "https" || !uri.IsDefaultPort) return false;
            string h = uri.IdnHost.ToLowerInvariant();
            if (redirect) return h == "github.com" || h == "huggingface.co" || h.EndsWith(".githubusercontent.com",StringComparison.Ordinal) ||
                h.EndsWith(".hf.co",StringComparison.Ordinal) || h.EndsWith(".huggingface.co",StringComparison.Ordinal);
            if (uri.Query.Length > 0) return false;
            if (h == "github.com") return Regex.IsMatch(uri.AbsolutePath, @"^/[^/]+/[^/]+/releases/download/[^/]+/[^/]+$");
            return h == "huggingface.co" && Regex.IsMatch(uri.AbsolutePath, @"^/(?:datasets/)?[^/]+/[^/]+/resolve/[0-9a-f]{40}/.+$");
        }
        void Validate()
        {
            Check(version == 1 && packages != null && packages.Length > 0 && packages.Length <= 128);
            Label(title,60);
            if (subtitle!=null) Label(subtitle,100);
            var ids = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var files = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var dirs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            int count = 0, members = 0;
            foreach (var item in packages)
            {
                Check(item != null && Regex.IsMatch(item.id ?? "",@"\A[a-z0-9_-]{1,48}\z") && ids.Add(item.id));
                Label(item.title,60);
                Check(item.description != null && item.description.Length <= 140 && !item.description.Any(Char.IsControl));
                Check(item.files != null && item.files.Length > 0);
                foreach (var file in item.files)
                {
                    Check(file != null && file.parts != null && file.parts.Length > 0);
                    Name(file.path,files,dirs);
                    Digest(file.sha256,file.size);
                    long length = 0;
                    foreach (var part in file.parts)
                    {
                        Check(++count<=1000 && part!=null);
                        Digest(part.sha256,part.size);
                        Uri address;
                        Check(Uri.TryCreate(part.url,UriKind.Absolute,out address) && Allowed(address,false));
                        length += part.size;
                    }
                    Check(length == file.size);
                    if (file.parts.Length == 1) Check(file.sha256 == file.parts[0].sha256);
                    if (file.extract == null) file.extract = new ExtractItem[0];
                    foreach (var entry in file.extract)
                    {
                        Check(++members<=1000 && entry!=null);
                        Name(entry.path,files,dirs);
                        Digest(entry.sha256,entry.size);
                        CheckName(entry.member);
                    }
                }
            }
        }
    }
    internal sealed class Package
    {
        public string id { get; set; }
        public string title { get; set; }
        public string description { get; set; }
        public DownloadFile[] files { get; set; }
        public long Size { get { return files.Sum(f => f.size); } }
    }
    internal class Blob
    {
        public string sha256 { get; set; }
        public long size { get; set; }
    }
    internal class LocalFile : Blob { public string path { get; set; } }
    internal sealed class DownloadFile : LocalFile
    {
        public Part[] parts { get; set; }
        public ExtractItem[] extract { get; set; }
    }
    internal sealed class ExtractItem : LocalFile { public string member { get; set; } }
    internal sealed class Part : Blob { public string url { get; set; } }
    internal sealed class TransferProgress
    {
        internal string Status, FileName;
        internal long Done,Total,Received;
        internal int Index,Count;
    }
}
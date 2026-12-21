using System;
using System.IO;
using System.Net;
using System.Threading;

namespace Blackwhale
{
    internal sealed class DownloadError : Exception
    {
        public DownloadError(string reason) : base(reason) { }
    }

    internal sealed class RetryDownload : IOException
    {
        internal readonly int WaitSeconds;
        internal RetryDownload(string message, int seconds=0) : base(message) { WaitSeconds = seconds; }
    }

    // A retry always starts from the pinned public URL, never an expired signed redirect.
    internal static class WebTransfer
    {
        internal static void Fetch(Part part, FileStream output, long start, byte[] buffer,
            Action<int> received, CancellationToken token)
        {
            Uri uri = new Uri(part.url);
            long offset = output.Length - start;
            if (offset < 0 || offset >= part.size) throw new DownloadError("임시 파일 위치를 확인할 수 없습니다.");
            for (int hop=0; hop<9; hop++)
            {
                token.ThrowIfCancellationRequested();
                if (!Catalog.Allowed(uri,hop!=0))
                    throw new DownloadError("허용된 다운로드 서버로 연결할 수 없습니다.");
                var request = (HttpWebRequest)WebRequest.Create(uri);
                request.Method = "GET";
                request.UserAgent = "Blackwhale-RVC-Downloader/0.1";
                request.Timeout = 35000;
                request.ReadWriteTimeout = 35000;
                request.AllowAutoRedirect = false;
                request.AutomaticDecompression = DecompressionMethods.None;
                request.Headers[HttpRequestHeader.AcceptEncoding] = "identity";
                request.UseDefaultCredentials = false;
                if (offset > 0) request.AddRange(offset);
                using (token.Register(request.Abort))
                {
                    HttpWebResponse response;
                    try { response = (HttpWebResponse)request.GetResponse(); }
                    catch (WebException ex)
                    {
                        token.ThrowIfCancellationRequested();
                        using (var failure = ex.Response as HttpWebResponse)
                        {
                            if (failure == null)
                            {
                                if (ex.Status == WebExceptionStatus.TrustFailure || ex.Status == WebExceptionStatus.SecureChannelFailure)
                                    throw new DownloadError("서버 보안 연결에 실패했습니다. PC 시간과 네트워크를 확인하세요.");
                                throw new RetryDownload("서버에 연결할 수 없습니다. 네트워크를 확인한 뒤 다시 시도하세요.");
                            }
                            int code = (int)failure.StatusCode;
                            int retry;
                            Int32.TryParse(failure.Headers["Retry-After"],out retry);
                            if (code==429 && (retry<=0 || retry>30))
                                throw new DownloadError("서버의 요청 한도에 도달했습니다. 잠시 후 다시 시도하세요.");
                            if (code==408 || code==429 || code>=500)
                                throw new RetryDownload("서버가 응답하지 않습니다. 잠시 후 다시 시도하세요. (HTTP "+code+")",retry);
                            throw new DownloadError("파일을 받을 수 없습니다. 서버 응답을 확인하세요. (HTTP "+code+")");
                        }
                    }
                    using (response)
                    {
                        int code = (int)response.StatusCode;
                        if (code==301 || code==302 || code==303 || code==307 || code==308)
                        {
                            Uri next;
                            var location = response.Headers["Location"];
                            if (String.IsNullOrWhiteSpace(location) || !Uri.TryCreate(uri,location,out next))
                                throw new DownloadError("잘못된 다운로드 주소입니다.");
                            uri=next;
                            continue;
                        }
                        if (!String.IsNullOrEmpty(response.ContentEncoding) && !String.Equals(response.ContentEncoding,"identity",StringComparison.OrdinalIgnoreCase))
                            throw new DownloadError("서버가 다른 압축 형식으로 응답했습니다.");
                        if (code == 206)
                        {
                            string expected = String.Format(System.Globalization.CultureInfo.InvariantCulture,
                                "bytes {0}-{1}/{2}", offset,part.size-1,part.size);
                            if (!String.Equals(response.Headers["Content-Range"], expected,StringComparison.OrdinalIgnoreCase))
                                throw new DownloadError("이어받기 범위가 맞지 않습니다. 서버 응답을 확인한 후 다시 시도하세요.");
                        }
                        else if (code==200) offset=0;
                        else throw new DownloadError("알 수 없는 다운로드 응답입니다. (HTTP "+code+")");
                        long remaining = part.size - offset;
                        if (response.ContentLength >= 0 && response.ContentLength != remaining)
                            throw new DownloadError("서버가 보낸 파일 크기가 목록과 다릅니다.");
                        // Never truncate already verified preceding pieces if Range is ignored.
                        if (output.Length != start+offset) output.SetLength(start+offset);
                        output.Position = start+offset;
                        using (var stream = response.GetResponseStream())
                        {
                            while (remaining > 0)
                            {
                                token.ThrowIfCancellationRequested();
                                int n=Read(stream,buffer,(int)Math.Min(buffer.Length,remaining),token);
                                if (n==0) throw new RetryDownload("수신 도중 연결이 끊겼습니다. 다시 시작하면 이어받습니다.");
                                output.Write(buffer,0,n);
                                remaining -= n;
                                received(n);
                            }
                            if (response.ContentLength<0 && Read(stream,buffer,1,token)!=0)
                            {
                                output.SetLength(start);
                                throw new DownloadError("예상 크기를 초과한 파일입니다.");
                            }
                        }
                        return;
                    }
                }
            }
            throw new DownloadError("서버 주소가 너무 많이 바뀌었습니다.");
        }

        static int Read(Stream stream,byte[] buffer,int length,CancellationToken token)
        {
            try {return stream.Read(buffer,0,length);}
            catch (IOException) {token.ThrowIfCancellationRequested();throw new RetryDownload("파일 수신이 중단됐습니다. 다시 시작하면 이어받습니다.");}
            catch (WebException) {token.ThrowIfCancellationRequested();throw new RetryDownload("네트워크 연결이 중단됐습니다.");}
        }
    }
}
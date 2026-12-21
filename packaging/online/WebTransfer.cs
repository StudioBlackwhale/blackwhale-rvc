using System;
using System.IO;
using System.Net;
using System.Threading;

namespace Blackwhale
{
    internal sealed class DownloadError : Exception
    {
        readonly DownloadIssue issue;
        readonly object detail;

        // Keep Message for existing diagnostic callers. The wizard supplies its own locale.
        public DownloadError(string reason) : base(reason) { }
        internal DownloadError(DownloadIssue issue, object detail=null) : base(issue.Format("ko_KR", detail))
        {
            this.issue=issue;
            this.detail=detail;
        }
        internal bool IsInvalidCatalog { get { return issue==DownloadIssue.Catalog; } }
        internal static DownloadError InvalidCatalog() { return new DownloadError(DownloadIssue.Catalog); }
        internal string MessageFor(string locale) { return issue==null ? Message : issue.Format(locale, detail); }
    }

    internal sealed class RetryDownload : IOException
    {
        internal readonly int WaitSeconds;
        internal readonly DownloadError Failure;
        internal RetryDownload(string message, int seconds=0) : this(new DownloadError(message), seconds) { }
        internal RetryDownload(DownloadError failure, int seconds=0) : base(failure.Message)
        {
            WaitSeconds=seconds;
            Failure=failure;
        }
    }

    // A retry always starts from the pinned public URL, never an expired signed redirect.
    internal static class WebTransfer
    {
        internal static void Fetch(Part part, FileStream output, long start, byte[] buffer,
            Action<int> received, CancellationToken token)
        {
            Uri uri = new Uri(part.url);
            long offset = output.Length - start;
            if (offset < 0 || offset >= part.size) throw new DownloadError(DownloadIssue.Offset);
            for (int hop=0; hop<9; hop++)
            {
                token.ThrowIfCancellationRequested();
                if (!Catalog.Allowed(uri,hop!=0))
                    throw new DownloadError(DownloadIssue.Host);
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
                                    throw new DownloadError(DownloadIssue.Tls);
                                throw new RetryDownload(new DownloadError(DownloadIssue.Connect));
                            }
                            int code = (int)failure.StatusCode;
                            int retry;
                            Int32.TryParse(failure.Headers["Retry-After"],out retry);
                            if (code==429 && (retry<=0 || retry>30))
                                throw new DownloadError(DownloadIssue.RateLimit, "HTTP "+code);
                            if (code==408 || code==429 || code>=500)
                                throw new RetryDownload(new DownloadError(DownloadIssue.Server, "HTTP "+code), retry);
                            throw new DownloadError(DownloadIssue.HttpFailure, "HTTP "+code);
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
                                throw new DownloadError(DownloadIssue.Redirect);
                            uri=next;
                            continue;
                        }
                        if (!String.IsNullOrEmpty(response.ContentEncoding) && !String.Equals(response.ContentEncoding,"identity",StringComparison.OrdinalIgnoreCase))
                            throw new DownloadError(DownloadIssue.Encoding);
                        if (code == 206)
                        {
                            string expected = String.Format(System.Globalization.CultureInfo.InvariantCulture,
                                "bytes {0}-{1}/{2}", offset,part.size-1,part.size);
                            if (!String.Equals(response.Headers["Content-Range"], expected,StringComparison.OrdinalIgnoreCase))
                                throw new DownloadError(DownloadIssue.Range);
                        }
                        else if (code==200) offset=0;
                        else throw new DownloadError(DownloadIssue.UnexpectedStatus, "HTTP "+code);
                        long remaining = part.size - offset;
                        if (response.ContentLength >= 0 && response.ContentLength != remaining)
                            throw new DownloadError(DownloadIssue.Length);
                        // Never truncate already verified preceding pieces if Range is ignored.
                        if (output.Length != start+offset) output.SetLength(start+offset);
                        output.Position = start+offset;
                        using (var stream = response.GetResponseStream())
                        {
                            while (remaining > 0)
                            {
                                token.ThrowIfCancellationRequested();
                                int n=Read(stream,buffer,(int)Math.Min(buffer.Length,remaining),token);
                                if (n==0) throw new RetryDownload(new DownloadError(DownloadIssue.Disconnected));
                                output.Write(buffer,0,n);
                                remaining -= n;
                                received(n);
                            }
                            if (response.ContentLength<0 && Read(stream,buffer,1,token)!=0)
                            {
                                output.SetLength(start);
                                throw new DownloadError(DownloadIssue.Excess);
                            }
                        }
                        return;
                    }
                }
            }
            throw new DownloadError(DownloadIssue.RedirectLimit);
        }

        static int Read(Stream stream,byte[] buffer,int length,CancellationToken token)
        {
            try {return stream.Read(buffer,0,length);}
            catch (IOException) {token.ThrowIfCancellationRequested();throw new RetryDownload(new DownloadError(DownloadIssue.Interrupted));}
            catch (WebException) {token.ThrowIfCancellationRequested();throw new RetryDownload(new DownloadError(DownloadIssue.Network));}
        }
    }

    // Error identities survive retries. Only the presentation layer chooses the language.
    internal sealed class DownloadIssue
    {
        static readonly string[] Codes={"en_US","ko_KR","ja_JP","zh_CN","zh_TW","es_ES","pt_BR","ru_RU","fr_FR","de_DE"};
        readonly string[] text;
        DownloadIssue(string en,string ko,string ja,string zhCN,string zhTW,string es,string pt,string ru,string fr,string de)
        {
            text=new[]{en,ko,ja,zhCN,zhTW,es,pt,ru,fr,de};
        }
        internal string Format(string locale, object detail)
        {
            int index=Math.Max(0,Array.IndexOf(Codes,locale));
            if(this==Space)
            {
                var culture=System.Globalization.CultureInfo.GetCultureInfo(Codes[index].Replace('_','-'));
                return String.Format(culture,text[index],detail);
            }
            return detail==null ? text[index] : text[index]+" ("+detail+")";
        }

        internal static readonly DownloadIssue Offset = new DownloadIssue(
            "Cannot determine the resume position.",
            "임시 파일 위치를 확인할 수 없습니다.",
            "一時ファイルの再開位置を確認できません。",
            "无法确定临时文件的续传位置。",
            "無法確認暫存檔的續傳位置。",
            "No se puede determinar dónde reanudar la descarga.",
            "Não foi possível determinar de onde retomar o download.",
            "Не удалось определить, с какого места продолжить загрузку.",
            "Impossible de déterminer où reprendre le téléchargement.",
            "Die Position zum Fortsetzen des Downloads ist unbekannt.");
        internal static readonly DownloadIssue Host = new DownloadIssue(
            "This download server is not allowed.",
            "허용된 다운로드 서버로 연결할 수 없습니다.",
            "このダウンロード先は許可されていません。",
            "不允许从此服务器下载。",
            "不允許從此伺服器下載。",
            "No se permite descargar desde este servidor.",
            "Não é permitido baixar deste servidor.",
            "Загрузка с этого сервера запрещена.",
            "Le téléchargement depuis ce serveur est interdit.",
            "Downloads von diesem Server sind nicht zulässig.");
        internal static readonly DownloadIssue Tls = new DownloadIssue(
            "Secure connection failed. Check the PC clock and network.",
            "서버 보안 연결에 실패했습니다. PC 시간과 네트워크를 확인하세요.",
            "安全な接続に失敗しました。PCの時刻とネットワークを確認してください。",
            "安全连接失败。请检查电脑时间和网络。",
            "安全連線失敗。請檢查電腦時間和網路。",
            "Falló la conexión segura. Revisa la hora del equipo y la red.",
            "Falha na conexão segura. Verifique o relógio do PC e a rede.",
            "Ошибка защищённого соединения. Проверьте время на ПК и сеть.",
            "Échec de la connexion sécurisée. Vérifiez l’heure du PC et le réseau.",
            "Sichere Verbindung fehlgeschlagen. Prüfen Sie die PC-Uhr und das Netzwerk.");
        internal static readonly DownloadIssue Connect = new DownloadIssue(
            "Cannot connect to the server. Check the network and retry.",
            "서버에 연결할 수 없습니다. 네트워크를 확인한 뒤 다시 시도하세요.",
            "サーバーに接続できません。ネットワークを確認して再試行してください。",
            "无法连接服务器。请检查网络后重试。",
            "無法連線至伺服器。請檢查網路後重試。",
            "No se pudo conectar al servidor. Revisa la red y vuelve a intentarlo.",
            "Não foi possível conectar ao servidor. Verifique a rede e tente de novo.",
            "Нет связи с сервером. Проверьте сеть и повторите попытку.",
            "Connexion au serveur impossible. Vérifiez le réseau et réessayez.",
            "Keine Verbindung zum Server. Prüfen Sie das Netzwerk und versuchen Sie es erneut.");
        internal static readonly DownloadIssue RateLimit = new DownloadIssue(
            "Too many requests. Try again later.",
            "서버의 요청 한도에 도달했습니다. 잠시 후 다시 시도하세요.",
            "リクエスト数が上限に達しました。しばらくしてから再試行してください。",
            "请求过多，请稍后重试。",
            "要求次數過多，請稍後再試。",
            "Demasiadas solicitudes. Inténtalo más tarde.",
            "Muitas solicitações. Tente mais tarde.",
            "Слишком много запросов. Повторите попытку позже.",
            "Trop de requêtes. Réessayez plus tard.",
            "Zu viele Anfragen. Versuchen Sie es später erneut.");
        internal static readonly DownloadIssue Server = new DownloadIssue(
            "Server unavailable. Try again later.",
            "서버가 응답하지 않습니다. 잠시 후 다시 시도하세요.",
            "サーバーが応答しません。しばらくしてから再試行してください。",
            "服务器无响应。请稍后重试。",
            "伺服器沒有回應。請稍後再試。",
            "El servidor no responde. Inténtalo más tarde.",
            "O servidor não responde. Tente mais tarde.",
            "Сервер не отвечает. Повторите попытку позже.",
            "Le serveur ne répond pas. Réessayez plus tard.",
            "Der Server antwortet nicht. Versuchen Sie es später erneut.");
        internal static readonly DownloadIssue HttpFailure = new DownloadIssue(
            "Cannot download the file. Check the server response.",
            "파일을 받을 수 없습니다. 서버 응답을 확인하세요.",
            "ファイルを取得できません。サーバーの応答を確認してください。",
            "无法下载文件。请检查服务器响应。",
            "無法下載檔案。請檢查伺服器回應。",
            "No se pudo descargar el archivo. Revisa la respuesta del servidor.",
            "Não foi possível baixar o arquivo. Verifique a resposta do servidor.",
            "Не удалось скачать файл. Проверьте ответ сервера.",
            "Téléchargement impossible. Vérifiez la réponse du serveur.",
            "Download fehlgeschlagen. Prüfen Sie die Serverantwort.");
        internal static readonly DownloadIssue Redirect = new DownloadIssue(
            "The download address is invalid.",
            "잘못된 다운로드 주소입니다.",
            "ダウンロード先のアドレスが無効です。",
            "下载地址无效。",
            "下載網址無效。",
            "La dirección de descarga no es válida.",
            "O endereço de download é inválido.",
            "Неверный адрес для загрузки.",
            "Adresse de téléchargement incorrecte.",
            "Die Downloadadresse ist ungültig.");
        internal static readonly DownloadIssue Encoding = new DownloadIssue(
            "The server used an unexpected compression format.",
            "서버가 다른 압축 형식으로 응답했습니다.",
            "サーバーの圧縮形式が想定と異なります。",
            "服务器使用了非预期的压缩格式。",
            "伺服器使用了非預期的壓縮格式。",
            "El servidor usó un formato de compresión inesperado.",
            "O servidor usou um formato de compactação inesperado.",
            "Сервер использовал неожиданный формат сжатия.",
            "Le serveur a utilisé un format de compression inattendu.",
            "Der Server verwendet ein unerwartetes Komprimierungsformat.");
        internal static readonly DownloadIssue Range = new DownloadIssue(
            "The server sent the wrong range for resuming. Try again.",
            "이어받기 범위가 맞지 않습니다. 서버 응답을 확인한 후 다시 시도하세요.",
            "再開位置がサーバーの応答と一致しません。再試行してください。",
            "服务器返回的续传范围不符。请重试。",
            "伺服器傳回的續傳範圍不符。請重試。",
            "El servidor envió un intervalo incorrecto al reanudar. Vuelve a intentarlo.",
            "O servidor enviou um intervalo incorreto ao retomar. Tente de novo.",
            "Сервер вернул неверный диапазон для докачки. Повторите попытку.",
            "Plage de reprise incorrecte reçue du serveur. Réessayez.",
            "Falscher Datenbereich beim Fortsetzen. Versuchen Sie es erneut.");
        internal static readonly DownloadIssue UnexpectedStatus = new DownloadIssue(
            "Unexpected download response.",
            "알 수 없는 다운로드 응답입니다.",
            "ダウンロード先から予期しない応答がありました。",
            "下载时收到意外响应。",
            "下載時收到非預期的回應。",
            "Respuesta de descarga inesperada.",
            "Resposta inesperada durante o download.",
            "Неожиданный ответ при загрузке.",
            "Réponse inattendue lors du téléchargement.",
            "Unerwartete Antwort beim Download.");
        internal static readonly DownloadIssue Length = new DownloadIssue(
            "The server reported a different file size.",
            "서버가 보낸 파일 크기가 목록과 다릅니다.",
            "サーバーが示すファイルサイズが一覧と異なります。",
            "服务器报告的文件大小与清单不符。",
            "伺服器回報的檔案大小與清單不符。",
            "El tamaño del archivo indicado por el servidor no coincide.",
            "O tamanho do arquivo informado pelo servidor não confere.",
            "Размер файла на сервере не совпадает с указанным в списке.",
            "La taille du fichier annoncée par le serveur ne correspond pas.",
            "Die vom Server gemeldete Dateigröße stimmt nicht überein.");
        internal static readonly DownloadIssue Disconnected = new DownloadIssue(
            "Connection lost. Retry to resume the download.",
            "수신 도중 연결이 끊겼습니다. 다시 시작하면 이어받습니다.",
            "接続が切れました。再試行すると続きからダウンロードできます。",
            "连接已断开。重试即可续传。",
            "連線已中斷。請重試以續傳。",
            "Se perdió la conexión. Vuelve a intentarlo para reanudar la descarga.",
            "A conexão caiu. Tente de novo para retomar o download.",
            "Связь прервалась. Повторите попытку, чтобы продолжить загрузку.",
            "Connexion perdue. Réessayez pour reprendre le téléchargement.",
            "Verbindung getrennt. Versuchen Sie es erneut, um den Download fortzusetzen.");
        internal static readonly DownloadIssue Excess = new DownloadIssue(
            "The file exceeds the expected size.",
            "예상 크기를 초과한 파일입니다.",
            "ファイルが想定サイズを超えています。",
            "文件超出预期大小。",
            "檔案超出預期大小。",
            "El archivo supera el tamaño previsto.",
            "O arquivo excede o tamanho esperado.",
            "Файл больше, чем ожидалось.",
            "Le fichier dépasse la taille prévue.",
            "Die Datei ist größer als erwartet.");
        internal static readonly DownloadIssue RedirectLimit = new DownloadIssue(
            "Too many download redirects.",
            "서버 주소가 너무 많이 바뀌었습니다.",
            "ダウンロード先の転送回数が上限を超えました。",
            "下载重定向次数过多。",
            "下載重新導向次數過多。",
            "Demasiadas redirecciones de descarga.",
            "Redirecionamentos demais no download.",
            "Слишком много перенаправлений при загрузке.",
            "Trop de redirections lors du téléchargement.",
            "Zu viele Weiterleitungen beim Download.");
        internal static readonly DownloadIssue Interrupted = new DownloadIssue(
            "Download interrupted. Retry to resume.",
            "파일 수신이 중단됐습니다. 다시 시작하면 이어받습니다.",
            "ダウンロードが中断されました。再試行すると再開できます。",
            "下载已中断。重试即可续传。",
            "下載已中斷。請重試以續傳。",
            "Descarga interrumpida. Vuelve a intentarlo para reanudarla.",
            "O download foi interrompido. Tente de novo para retomá-lo.",
            "Загрузка прервана. Повторите попытку, чтобы продолжить.",
            "Téléchargement interrompu. Réessayez pour le reprendre.",
            "Download unterbrochen. Versuchen Sie es erneut, um fortzufahren.");
        internal static readonly DownloadIssue Network = new DownloadIssue(
            "Network connection interrupted.",
            "네트워크 연결이 중단됐습니다.",
            "ネットワーク接続が切れました。",
            "网络连接已中断。",
            "網路連線已中斷。",
            "Se interrumpió la conexión de red.",
            "A conexão de rede foi interrompida.",
            "Сетевое соединение прервано.",
            "Connexion réseau interrompue.",
            "Netzwerkverbindung unterbrochen.");
        internal static readonly DownloadIssue Drive = new DownloadIssue(
            "Choose a folder on the destination drive.",
            "저장할 드라이브의 폴더를 선택하세요.",
            "保存先ドライブのフォルダーを選択してください。",
            "请在目标驱动器上选择文件夹。",
            "請在目的磁碟機上選擇資料夾。",
            "Elige una carpeta en la unidad de destino.",
            "Escolha uma pasta na unidade de destino.",
            "Выберите папку на целевом диске.",
            "Choisissez un dossier sur le lecteur de destination.",
            "Wählen Sie einen Ordner auf dem Ziellaufwerk.");
        internal static readonly DownloadIssue DrivePath = new DownloadIssue(
            "Choose a folder with a short path on the drive.",
            "드라이브 안의 짧은 폴더 경로를 선택하세요.",
            "ドライブ内でパスが短いフォルダーを選択してください。",
            "请选择驱动器上路径较短的文件夹。",
            "請選擇磁碟機上路徑較短的資料夾。",
            "Elige una carpeta con una ruta corta en la unidad.",
            "Escolha uma pasta com um caminho curto na unidade.",
            "Выберите на диске папку с коротким путём.",
            "Choisissez un dossier dont le chemin est court sur ce lecteur.",
            "Wählen Sie auf dem Laufwerk einen Ordner mit kurzem Pfad.");
        internal static readonly DownloadIssue DriveType = new DownloadIssue(
            "Choose a folder on a local or removable drive.",
            "PC 또는 이동식 드라이브에서 폴더를 선택하세요.",
            "PC本体またはリムーバブルドライブのフォルダーを選択してください。",
            "请选择本地或可移动驱动器上的文件夹。",
            "請選擇本機或卸除式磁碟機上的資料夾。",
            "Elige una carpeta en una unidad local o extraíble.",
            "Escolha uma pasta em uma unidade local ou removível.",
            "Выберите папку на локальном или съёмном диске.",
            "Choisissez un dossier sur un lecteur local ou amovible.",
            "Wählen Sie einen Ordner auf einem lokalen oder externen Laufwerk.");
        internal static readonly DownloadIssue LinkedPath = new DownloadIssue(
            "Choose a location without shortcuts or linked folders.",
            "바로 가기나 연결된 폴더가 없는 저장 위치를 선택하세요.",
            "ショートカットやリンクを含まない保存先を選択してください。",
            "请选择不含快捷方式或链接文件夹的位置。",
            "請選擇不含捷徑或連結資料夾的位置。",
            "Elige una ubicación sin accesos directos ni carpetas vinculadas.",
            "Escolha um local sem atalhos ou pastas vinculadas.",
            "Выберите путь без ярлыков и ссылок на папки.",
            "Choisissez un emplacement sans raccourci ni dossier lié.",
            "Wählen Sie einen Pfad ohne Verknüpfungen oder verlinkte Ordner.");
        internal static readonly DownloadIssue PathLength = new DownloadIssue(
            "The path is too long. Choose a parent folder.",
            "저장 경로가 너무 깁니다. 상위 폴더를 선택하세요.",
            "パスが長すぎます。上位のフォルダーを選択してください。",
            "路径过长。请选择上级文件夹。",
            "路徑太長。請選擇上層資料夾。",
            "La ruta es demasiado larga. Elige una carpeta de nivel superior.",
            "O caminho é muito longo. Escolha uma pasta de nível superior.",
            "Слишком длинный путь. Выберите папку уровнем выше.",
            "Chemin trop long. Choisissez un dossier parent.",
            "Der Pfad ist zu lang. Wählen Sie einen übergeordneten Ordner.");
        internal static readonly DownloadIssue FolderConflict = new DownloadIssue(
            "A folder has the same name as the file. Choose another location.",
            "파일명과 같은 폴더가 이미 있습니다. 다른 위치를 선택하세요.",
            "ファイルと同名のフォルダーがあります。別の保存先を選択してください。",
            "已存在与文件同名的文件夹。请选择其他位置。",
            "已有與檔案同名的資料夾。請選擇其他位置。",
            "Ya hay una carpeta con el mismo nombre que el archivo. Elige otra ubicación.",
            "Já existe uma pasta com o nome do arquivo. Escolha outro local.",
            "Есть папка с таким же именем, как у файла. Выберите другое место.",
            "Un dossier porte déjà le nom du fichier. Choisissez un autre emplacement.",
            "Ein Ordner trägt den Dateinamen. Wählen Sie einen anderen Speicherort.");
        internal static readonly DownloadIssue UnsafeTemp = new DownloadIssue(
            "The temporary file is unsafe to use. Choose another folder.",
            "임시 파일을 안전하게 사용할 수 없습니다. 다른 폴더를 선택하세요.",
            "一時ファイルを安全に使用できません。別のフォルダーを選択してください。",
            "无法安全使用临时文件。请选择其他文件夹。",
            "無法安全使用暫存檔。請選擇其他資料夾。",
            "No es seguro usar el archivo temporal. Elige otra carpeta.",
            "Não é seguro usar o arquivo temporário. Escolha outra pasta.",
            "Небезопасно использовать временный файл. Выберите другую папку.",
            "Le fichier temporaire présente un risque. Choisissez un autre dossier.",
            "Die temporäre Datei ist unsicher. Wählen Sie einen anderen Ordner.");
        internal static readonly DownloadIssue Empty = new DownloadIssue(
            "The download list is empty.",
            "목록에 파일이 없습니다.",
            "ダウンロード一覧にファイルがありません。",
            "下载清单为空。",
            "下載清單沒有檔案。",
            "La lista de descargas está vacía.",
            "A lista de downloads está vazia.",
            "Список загрузок пуст.",
            "La liste des téléchargements est vide.",
            "Die Downloadliste ist leer.");
        internal static readonly DownloadIssue Permissions = new DownloadIssue(
            "Cannot write the file. Check folder permissions.",
            "파일을 쓸 수 없습니다. 저장 폴더의 권한을 확인하세요.",
            "書き込めません。フォルダーの権限を確認してください。",
            "无法写入文件。请检查文件夹权限。",
            "無法寫入檔案。請檢查資料夾權限。",
            "No se pudo escribir el archivo. Revisa los permisos de la carpeta.",
            "Não foi possível gravar o arquivo. Verifique as permissões da pasta.",
            "Не удалось записать файл. Проверьте права доступа к папке.",
            "Écriture impossible. Vérifiez les autorisations du dossier.",
            "Datei lässt sich nicht schreiben. Prüfen Sie die Ordnerberechtigungen.");
        internal static readonly DownloadIssue PathTooLong = new DownloadIssue(
            "Choose a shorter destination path.",
            "더 짧은 저장 경로를 선택하세요.",
            "短い保存先パスを選択してください。",
            "请选择更短的保存路径。",
            "請選擇較短的儲存路徑。",
            "Elige una ruta de destino más corta.",
            "Escolha um caminho de destino mais curto.",
            "Выберите более короткий путь.",
            "Choisissez un chemin plus court.",
            "Wählen Sie einen kürzeren Zielpfad.");
        internal static readonly DownloadIssue InvalidData = new DownloadIssue(
            "Check the folder name or archive.",
            "폴더 이름이나 압축 파일을 확인하세요.",
            "フォルダー名または圧縮ファイルを確認してください。",
            "请检查文件夹名称或压缩包。",
            "請檢查資料夾名稱或壓縮檔。",
            "Revisa el nombre de la carpeta o el archivo comprimido.",
            "Verifique o nome da pasta ou o arquivo compactado.",
            "Проверьте имя папки или архив.",
            "Vérifiez le nom du dossier ou l’archive.",
            "Prüfen Sie den Ordnernamen oder das Archiv.");
        internal static readonly DownloadIssue FileAccess = new DownloadIssue(
            "Cannot read or write the file. Check free space and files in use.",
            "파일을 읽거나 쓸 수 없습니다. 여유 공간과 사용 중인 파일을 확인하세요.",
            "読み書きできません。空き容量と使用中のファイルを確認してください。",
            "无法读写文件。请检查可用空间和文件占用情况。",
            "無法讀寫檔案。請檢查可用空間及使用中的檔案。",
            "Error de lectura o escritura. Revisa el espacio libre y los archivos en uso.",
            "Erro de leitura ou gravação. Verifique o espaço livre e os arquivos em uso.",
            "Ошибка чтения или записи. Проверьте свободное место и занятые файлы.",
            "Lecture ou écriture impossible. Vérifiez l’espace libre et les fichiers ouverts.",
            "Lese- oder Schreibfehler. Prüfen Sie den freien Speicher und geöffnete Dateien.");
        internal static readonly DownloadIssue Failed = new DownloadIssue(
            "Download failed. Try again.",
            "다운로드를 완료하지 못했습니다. 다시 시도하세요.",
            "ダウンロードできませんでした。再試行してください。",
            "下载失败，请重试。",
            "下載失敗，請重試。",
            "Falló la descarga. Vuelve a intentarlo.",
            "Falha no download. Tente de novo.",
            "Не удалось скачать файл. Повторите попытку.",
            "Échec du téléchargement. Réessayez.",
            "Download fehlgeschlagen. Versuchen Sie es erneut.");
        internal static readonly DownloadIssue FileConflict = new DownloadIssue(
            "A different file with this name was kept. Choose another folder.",
            "같은 이름의 다른 파일이 있습니다. 기존 파일은 유지했습니다. 다른 폴더를 선택하세요.",
            "同名の別ファイルは上書きしませんでした。別のフォルダーを選択してください。",
            "已保留同名的其他文件。请选择其他文件夹。",
            "已保留同名的其他檔案。請選擇其他資料夾。",
            "Se conservó otro archivo con el mismo nombre. Elige otra carpeta.",
            "Outro arquivo de mesmo nome foi mantido. Escolha outra pasta.",
            "Одноимённый файл не изменён. Выберите другую папку.",
            "Le fichier existant du même nom a été conservé. Choisissez un autre dossier.",
            "Die gleichnamige Datei blieb unverändert. Wählen Sie einen anderen Ordner.");
        internal static readonly DownloadIssue Missing = new DownloadIssue(
            "File not found.",
            "파일이 없습니다.",
            "ファイルが見つかりません。",
            "找不到文件。",
            "找不到檔案。",
            "No se encontró el archivo.",
            "Arquivo não encontrado.",
            "Файл не найден.",
            "Fichier introuvable.",
            "Datei nicht gefunden.");
        internal static readonly DownloadIssue Fat32 = new DownloadIssue(
            "Use NTFS or exFAT for files of 4 GiB or more.",
            "4 GiB 이상의 파일은 NTFS 또는 exFAT 드라이브에 저장하세요.",
            "4 GiB以上のファイルはNTFSまたはexFATに保存してください。",
            "大小为 4 GiB 或以上的文件请存到 NTFS 或 exFAT 驱动器。",
            "大小達 4 GiB 的檔案請存至 NTFS 或 exFAT 磁碟機。",
            "Usa NTFS o exFAT para archivos de 4 GiB o más.",
            "Use NTFS ou exFAT para arquivos de 4 GiB ou mais.",
            "Для файлов от 4 ГиБ используйте NTFS или exFAT.",
            "Utilisez NTFS ou exFAT pour les fichiers de 4 Gio ou plus.",
            "Verwenden Sie für Dateien ab 4 GiB NTFS oder exFAT.");
        internal static readonly DownloadIssue OversizeTemp = new DownloadIssue(
            "The temporary file is too large. Choose another folder.",
            "임시 파일이 예상보다 큽니다. 다른 폴더를 선택하세요.",
            "一時ファイルが大きすぎます。別のフォルダーを選択してください。",
            "临时文件过大。请选择其他文件夹。",
            "暫存檔過大。請選擇其他資料夾。",
            "El archivo temporal es demasiado grande. Elige otra carpeta.",
            "O arquivo temporário é grande demais. Escolha outra pasta.",
            "Временный файл слишком велик. Выберите другую папку.",
            "Fichier temporaire trop volumineux. Choisissez un autre dossier.",
            "Die temporäre Datei ist zu groß. Wählen Sie einen anderen Ordner.");
        internal static readonly DownloadIssue Space = new DownloadIssue(
            "Not enough space. About {0:N0} MiB of free space is required.",
            "저장 공간이 부족합니다. 약 {0:N0} MiB의 여유 공간이 필요합니다.",
            "空き容量が不足しています。約 {0:N0} MiB の空き容量が必要です。",
            "空间不足。需要约 {0:N0} MiB 的可用空间。",
            "空間不足。需要約 {0:N0} MiB 的可用空間。",
            "Espacio insuficiente. Se necesitan unos {0:N0} MiB libres.",
            "Espaço insuficiente. São necessários cerca de {0:N0} MiB livres.",
            "Недостаточно места. Требуется около {0:N0} МиБ свободного места.",
            "Espace insuffisant. Il faut environ {0:N0} Mio d’espace libre.",
            "Zu wenig Speicherplatz. Etwa {0:N0} MiB freier Speicher sind erforderlich.");
        internal static readonly DownloadIssue Checksum = new DownloadIssue(
            "SHA-256 mismatch after joining the parts.",
            "조각을 합친 파일의 SHA-256이 일치하지 않습니다.",
            "結合後のファイルのSHA-256が一致しません。",
            "合并后的文件 SHA-256 不匹配。",
            "合併後的檔案 SHA-256 不符。",
            "El SHA-256 del archivo unido no coincide.",
            "O SHA-256 do arquivo montado não confere.",
            "Не совпадает SHA-256 собранного файла.",
            "Le SHA-256 du fichier assemblé ne correspond pas.",
            "Der SHA-256-Wert der zusammengesetzten Datei stimmt nicht überein.");
        internal static readonly DownloadIssue FileChanged = new DownloadIssue(
            "The file size changed during verification.",
            "검사 중 파일 길이가 바뀌었습니다.",
            "検証中にファイルサイズが変わりました。",
            "验证时文件大小发生变化。",
            "驗證期間檔案大小發生變更。",
            "El tamaño del archivo cambió durante la verificación.",
            "O tamanho do arquivo mudou durante a verificação.",
            "Размер файла изменился во время проверки.",
            "La taille du fichier a changé pendant la vérification.",
            "Die Dateigröße hat sich während der Prüfung geändert.");
        internal static readonly DownloadIssue Mismatch = new DownloadIssue(
            "Download stopped. The contents do not match the catalog.",
            "파일 내용이 목록과 일치하지 않아 저장을 중단했습니다.",
            "ファイルの内容が一覧と異なるため、保存を中止しました。",
            "文件内容与清单不符，已停止保存。",
            "檔案內容與清單不符，已停止儲存。",
            "Descarga detenida. El contenido no coincide con la lista.",
            "Download interrompido. O conteúdo não confere com a lista.",
            "Загрузка остановлена. Содержимое не совпадает со списком.",
            "Téléchargement arrêté. Le contenu ne correspond pas au catalogue.",
            "Download gestoppt. Der Inhalt stimmt nicht mit der Dateiliste überein.");
        internal static readonly DownloadIssue ArchiveMember = new DownloadIssue(
            "The required file is missing or invalid in the archive.",
            "압축 파일에 지정한 자료가 없습니다.",
            "圧縮ファイル内に必要なファイルがないか、サイズが異なります。",
            "压缩包中的所需文件缺失或无效。",
            "壓縮檔中的必要檔案遺失或無效。",
            "El archivo necesario falta en el paquete o no es válido.",
            "O arquivo necessário está ausente ou inválido no pacote.",
            "В архиве нет нужного файла или его размер неверен.",
            "Le fichier requis est absent de l’archive ou incorrect.",
            "Die benötigte Datei fehlt im Archiv oder ist ungültig.");
        internal static readonly DownloadIssue ArchiveIncomplete = new DownloadIssue(
            "The archive is incomplete.",
            "압축 파일이 불완전합니다.",
            "圧縮ファイルが不完全です。",
            "压缩包不完整。",
            "壓縮檔不完整。",
            "El archivo comprimido está incompleto.",
            "O arquivo compactado está incompleto.",
            "Архив неполный.",
            "L’archive est incomplète.",
            "Das Archiv ist unvollständig.");
        internal static readonly DownloadIssue ArchiveMismatch = new DownloadIssue(
            "The extracted file does not match the catalog.",
            "압축 해제한 파일이 목록과 일치하지 않습니다.",
            "展開したファイルが一覧と一致しません。",
            "解压后的文件与清单不符。",
            "解壓縮後的檔案與清單不符。",
            "El archivo extraído no coincide con la lista.",
            "O arquivo extraído não confere com a lista.",
            "Извлечённый файл не соответствует списку.",
            "Le fichier extrait ne correspond pas au catalogue.",
            "Die entpackte Datei stimmt nicht mit der Dateiliste überein.");
        internal static readonly DownloadIssue Catalog = new DownloadIssue(
            "The download list is missing or invalid. Get a fresh copy of Setup.",
            "다운로드 목록이 없거나 잘못되었습니다. 설치 프로그램을 다시 받으세요.",
            "ダウンロード一覧がないか無効です。セットアップを再取得してください。",
            "下载清单缺失或无效，请重新获取安装程序。",
            "下載清單遺失或無效，請重新取得安裝程式。",
            "La lista de descargas falta o no es válida. Descarga el instalador de nuevo.",
            "Lista de downloads ausente ou inválida. Baixe o instalador novamente.",
            "Список загрузок отсутствует или неверен. Скачайте установщик заново.",
            "Liste de téléchargements absente ou invalide. Téléchargez à nouveau l’installeur.",
            "Die Downloadliste fehlt oder ist ungültig. Laden Sie das Setup neu herunter.");
    }
}

using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Drawing;
using System.Windows.Forms;
using System.Diagnostics;
using System.Reflection;
using System.Globalization;
using System.Threading;
using System.Threading.Tasks;
using System.Security.Cryptography;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Runtime.InteropServices;
using System.Collections.Generic;
using System.IO.Pipes;
using System.ComponentModel;
using System.Web.Script.Serialization;

[assembly: AssemblyTitle("Blackwhale RVCv2 Client Setup")]
[assembly: AssemblyDescription("Blackwhale RVCv2 Client Setup")]
[assembly: AssemblyProduct("Blackwhale RVCv2 Client")]
[assembly: AssemblyCompany("Studio Blackwhale")]
[assembly: AssemblyCopyright("© 2026 Studio Blackwhale · MIT-licensed code")]
[assembly: AssemblyVersion("4.0.0.0")]
[assembly: AssemblyFileVersion("4.0.0.0")]

// A non-elevated, single-window UI. The Inno engine alone performs elevated
// machine installation. User preferences and endpoint snapshots stay in the
// original user's context, including when UAC uses a different admin account.
sealed class QuietButton : Button {
    public override void NotifyDefault(bool value) { base.NotifyDefault(false); }
}

sealed class AudioSetupFailure : Exception {
    public readonly string Code;
    public AudioSetupFailure(string code,string detail) : base(detail) {Code=code;}
}

static class AudioSetupText {
    static readonly Dictionary<string,Dictionary<string,string>> Messages=Load();
    static Dictionary<string,Dictionary<string,string>> Load() {
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("audio_setup_messages.json"))
        using(var reader=new StreamReader(stream,Encoding.UTF8))
            return new JavaScriptSerializer().Deserialize<Dictionary<string,Dictionary<string,string>>>(reader.ReadToEnd());
    }
    public static IEnumerable<string> Codes { get { return Messages.Keys.Where(x=>x!="log"); } }
    public static string Message(string code,int language) {
        var locale=SetupText.Codes[language];
        var text=code!="log"&&Messages.ContainsKey(code??"")?Messages[code]:Messages["failed"];
        return text[locale];
    }
    public static string Log(int language,string report) {
        return Messages["log"][SetupText.Codes[language]].Replace("{path}",report);
    }
    public static string Format(string code,int language,string report) {
        return Message(code,language)+"\r\n"+Log(language,report);
    }
    public static string CodeFromReport(string path) {
        try {
            var report=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(path,Encoding.UTF8));
            object code;
            return report!=null&&report.TryGetValue("error_code",out code)?Convert.ToString(code):"failed";
        } catch {return "failed";}
    }
}

// Use the same text origin at every font size instead of GDI's varying glyph padding.
sealed class AlignedLabel : Label {
    protected override void OnPaint(PaintEventArgs e) {
        TextRenderer.DrawText(e.Graphics,Text,Font,ClientRectangle,ForeColor,
            TextFormatFlags.NoPadding|TextFormatFlags.Left|TextFormatFlags.Top|TextFormatFlags.WordBreak|TextFormatFlags.NoPrefix);
    }
}

static class SetupText {
    public static readonly string[] Codes=SetupAdmin.LanguageCodes;
    public static readonly string[] Names={"English","한국어","日本語","简体中文","繁體中文","Español","Português (Brasil)","Русский","Français","Deutsch"};
    public static string FontFor(int language) {
        switch(Codes[language]){
            case "ko_KR": return "Malgun Gothic";
            case "ja_JP": return "Yu Gothic UI";
            case "zh_CN": return "Microsoft YaHei UI";
            case "zh_TW": return "Microsoft JhengHei UI";
            default: return "Segoe UI";
        }
    }
    public static int Detect(string culture) {
        culture=(culture??"").Replace('_','-').ToLowerInvariant();
        string language=culture.Split('-')[0];
        if(language=="zh")
            return culture.Contains("hant")||culture.EndsWith("-tw")||culture.EndsWith("-hk")||culture.EndsWith("-mo") ? 4 : 3;
        int index=Array.FindIndex(Codes,x=>x.StartsWith(language+"_",StringComparison.OrdinalIgnoreCase));
        return Math.Max(index,0);
    }
    // Read only a supported language code. Settings are optional and can be
    // locked, incomplete or left over from a previous installation.
    static int SavedLanguage(string folder,string file) {
        if(String.IsNullOrWhiteSpace(folder))return -1;
        try {
            string path=Path.Combine(folder,file);
            if(!File.Exists(path)||(File.GetAttributes(folder)&FileAttributes.ReparsePoint)!=0||
               (File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0)return -1;
            const int limit=1024*1024;
            using(var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete)){
                if(stream.Length==0||stream.Length>limit)return -1;
                byte[] bytes=new byte[(int)stream.Length];
                for(int offset=0;offset<bytes.Length;){
                    int count=stream.Read(bytes,offset,bytes.Length-offset);
                    if(count==0)return -1;
                    offset+=count;
                }
                var json=new JavaScriptSerializer{MaxJsonLength=limit,RecursionLimit=32};
                var values=json.Deserialize<Dictionary<string,object>>(Encoding.UTF8.GetString(bytes).TrimStart('\uFEFF'));
                object value;
                if(values==null||!values.TryGetValue("language",out value)||!(value is string))return -1;
                string code=((string)value).Replace('-','_');
                return Array.FindIndex(Codes,x=>String.Equals(x,code,StringComparison.OrdinalIgnoreCase));
            }
        } catch(Exception) {return -1;}
    }
    internal static int DefaultLanguage(string userFolder,string installation,string displayLanguage) {
        int saved=SavedLanguage(userFolder,"ui_state.json");
        if(saved<0)saved=SavedLanguage(installation,"install-language.json");
        return saved>=0?saved:Detect(displayLanguage);
    }
    // Every visible wizard string is selected in-place; no wizard restarts.
    static readonly Dictionary<string,string[]> Values=new Dictionary<string,string[]> {
        {"update",new[]{"Update","업데이트","更新","更新","更新","Actualizar","Atualizar","Обновить","Mettre à jour","Aktualisieren"}},
        {"updateTitle",new[]{"Update to version 4.0","4.0으로 업데이트","4.0 に更新","更新至 4.0","更新至 4.0","Actualizar a la versión 4.0","Atualizar para a versão 4.0","Обновление до версии 4.0","Passer à la version 4.0","Auf Version 4.0 aktualisieren"}},
        {"detected",new[]{"Current version {0}","현재 버전 {0}","現在のバージョン {0}","当前版本 {0}","目前版本 {0}","Versión actual {0}","Versão atual {0}","Текущая версия {0}","Version actuelle {0}","Aktuelle Version {0}"}},
        {"updating",new[]{"Updating","업데이트 중","更新中","正在更新","正在更新","Actualizando","Atualizando","Обновление","Mise à jour en cours","Update wird installiert"}},
        {"updateCancelled",new[]{"Update cancelled","업데이트 취소됨","更新を中止しました","更新已取消","更新已取消","Actualización cancelada","Atualização cancelada","Обновление отменено","Mise à jour annulée","Update abgebrochen"}},
        {"updateError",new[]{"Update failed","업데이트를 완료하지 못했습니다","更新できませんでした","更新失败","更新失敗","No se pudo actualizar","Falha na atualização","Не удалось обновить приложение","Échec de la mise à jour","Update fehlgeschlagen"}},
        {"updateWarning",new[]{"Update complete — check the log","업데이트 완료 · 이전 파일 확인 필요","更新完了 · 旧ファイルの確認が必要です","更新完成 · 请检查旧文件","更新完成 · 請檢查舊檔案","Actualización lista · revisa los archivos","Atualização concluída · confira os arquivos","Обновлено · проверьте файлы","Mise à jour terminée · vérifiez les fichiers","Update fertig · alte Dateien prüfen"}},
        {"updated",new[]{"Update complete","업데이트 완료","更新完了","更新完成","更新完成","Actualización completada","Atualização concluída","Обновление завершено","Mise à jour terminée","Update abgeschlossen"}},
        {"updateFiles",new[]{"Checking and replacing program files…","프로그램 파일 확인 및 교체 중","プログラムファイルの確認・置換中","正在检查并替换程序文件","正在檢查並取代程式檔案","Comprobando y reemplazando archivos del programa…","Verificando e substituindo arquivos do programa…","Проверка и замена файлов программы…","Vérification et remplacement des fichiers du programme…","Programmdateien werden geprüft und ersetzt…"}},
        {"recovery",new[]{"Finish the interrupted update","중단된 업데이트 복구","中断した更新の復旧","恢复中断的更新","恢復中斷的更新","Reanudar la actualización","Retomar atualização interrompida","Продолжить обновление","Reprendre la mise à jour","Update fortsetzen"}},
        {"recoverHint",new[]{"Use the same installer and keep the recovery folder.","중단 당시와 같은 설치 파일을 사용하고 복구 폴더를 보존하세요.","中断時と同じインストーラーを使用し、復旧フォルダーを残してください。","请使用中断时的安装程序，并保留恢复文件夹。","請使用中斷時的安裝程式，並保留復原資料夾。","Usa el mismo instalador y conserva la carpeta de recuperación.","Use o mesmo instalador e mantenha a pasta de recuperação.","Используйте тот же установщик и сохраните папку восстановления.","Utilisez le même programme d’installation et conservez le dossier de récupération.","Verwenden Sie dasselbe Installationsprogramm und behalten Sie den Wiederherstellungsordner."}},
        {"finalizing",new[]{"Finalizing the update. Cancellation is no longer available.","업데이트를 마무리하고 있습니다. 이 단계에서는 취소할 수 없습니다.","更新の完了処理中です。この段階では中止できません。","正在完成更新。此时无法取消。","正在完成更新。此時無法取消。","Finalizando la actualización. Ya no se puede cancelar.","Finalizando a atualização. Não é mais possível cancelar.","Обновление завершается. Отмена уже невозможна.","Fin de la mise à jour. L’annulation n’est plus possible.","Das Update wird abgeschlossen. Ein Abbruch ist jetzt nicht mehr möglich."}},
        {"pendingAudio",new[]{"Open the installed client to finish audio setup before updating.","기존 클라이언트를 열어 보류된 오디오 설정을 마친 후 업데이트하세요.","現在のアプリでオーディオの設定を完了してから更新してください。","请先启动原客户端完成音频设置。","請先啟動原用戶端完成音訊設定。","Antes de actualizar, abre la aplicación instalada para terminar de configurar el audio.","Antes de atualizar, abra o aplicativo instalado para concluir a configuração de áudio.","Перед обновлением откройте установленное приложение и завершите настройку звука.","Avant la mise à jour, ouvrez l’application installée pour terminer la configuration audio.","Öffnen Sie vor dem Update die installierte Anwendung, um die Audioeinrichtung abzuschließen."}},
        {"occupied",new[]{"Check the destination folder and the setup log. If old files remain after uninstall, keep them and choose a new empty folder.","설치 경로와 로그를 확인하세요. 제거 후 기존 파일이 남아 있다면 보존하고 새 빈 폴더를 선택하세요.","インストール先とログを確認してください。古いファイルが残る場合は保管し、新しい空フォルダーを選択してください。","请检查安装目录和日志。如有旧文件请保留，另选空目录。","請檢查安裝目錄和日誌。如有舊檔案請保留，另選空目錄。","Revisa la carpeta de destino y el registro de instalación. Si quedaron archivos tras la desinstalación, consérvalos y elige otra carpeta vacía.","Confira a pasta de destino e o log de instalação. Se restarem arquivos após a desinstalação, mantenha-os e escolha outra pasta vazia.","Проверьте папку назначения и журнал установки. Если после удаления программы остались файлы, сохраните их и выберите другую пустую папку.","Vérifiez le dossier de destination et le journal d’installation. S’il reste des fichiers après la désinstallation, conservez-les et choisissez un autre dossier vide.","Prüfen Sie den Zielordner und das Installationsprotokoll. Falls nach der Deinstallation noch Dateien vorhanden sind, behalten Sie diese und wählen Sie einen anderen leeren Ordner."}},
        {"updateFailure",new[]{"Update could not finish. Check the setup log before retrying.","업데이트를 완료하지 못했습니다. 다시 시도하기 전에 설치 로그를 확인해 주세요.","更新できませんでした。再試行の前にログを確認してください。","更新未完成，请检查安装日志后重试。","更新未完成，請檢查安裝記錄後重試。","No se pudo completar la actualización. Revisa el registro de instalación antes de volver a intentarlo.","Não foi possível concluir a atualização. Confira o log de instalação antes de tentar novamente.","Не удалось завершить обновление. Проверьте журнал установки перед повторной попыткой.","La mise à jour a échoué. Consultez le journal d’installation avant de réessayer.","Das Update konnte nicht abgeschlossen werden. Prüfen Sie vor dem nächsten Versuch das Installationsprotokoll."}},
        {"cleanup",new[]{"Update installed. Some old files were kept for review. See the setup log.","업데이트를 설치했습니다. 확인이 필요한 구버전 파일을 남겨 두었습니다. 설치 로그를 확인해 주세요.","更新しました。一部の旧ファイルを保持しました。ログを確認してください。","更新已安装。部分旧文件已保留，请检查安装日志。","更新已安裝。部分舊檔案已保留，請檢查安裝記錄。","Se instaló la actualización. Se conservaron algunos archivos antiguos para su revisión. Consulta el registro de instalación.","Atualização instalada. Alguns arquivos antigos foram mantidos para revisão. Consulte o log de instalação.","Обновление установлено. Некоторые старые файлы сохранены для проверки. См. журнал установки.","Mise à jour installée. Certains anciens fichiers ont été conservés pour vérification. Consultez le journal d’installation.","Das Update wurde installiert. Einige alte Dateien wurden zur Prüfung aufbewahrt. Details stehen im Installationsprotokoll."}},
        {"removalFresh",new[]{"Uninstall registration is incomplete. Check Apps in Windows Settings. If you cannot uninstall, keep the setup log and contact support.","제거 등록이 완료되지 않았습니다. Windows 설정에서 앱 목록을 확인하세요. 제거할 수 없으면 설치 로그를 보관하고 지원을 요청하세요.","アンインストール情報が未登録です。Windows の設定でアプリ一覧を確認し、削除できない場合はログを保存してサポートにご連絡ください。","卸载注册未完成。请查看 Windows 设置中的应用列表。如无法卸载，请保留安装日志并联系支持人员。","解除安裝登錄未完成。請查看 Windows 設定中的應用程式清單。若無法解除安裝，請保留安裝記錄並聯絡支援人員。","El registro de desinstalación está incompleto. Revisa Aplicaciones en Windows. Si no puedes desinstalar, guarda el registro y contacta con soporte.","O registro de desinstalação está incompleto. Verifique Aplicativos no Windows. Se não puder desinstalar, guarde o log e procure o suporte.","Ошибка регистрации удаления. Проверьте «Приложения» в параметрах Windows. Если удаление не работает, сохраните журнал и обратитесь в поддержку.","Désinstallation mal enregistrée. Vérifiez les applications dans les paramètres Windows. En cas d’échec, gardez le journal et contactez le support.","Deinstallation nicht registriert. Prüfen Sie die Apps in den Windows-Einstellungen. Bei Problemen Protokoll aufbewahren und Support kontaktieren."}},
        {"removalIncomplete",new[]{"Setup could not verify the removal entry. Keep the setup log and recovery files.","제거 프로그램 등록을 확인하지 못했습니다. 설치 로그와 복구 파일을 보존하세요.","アンインストール情報を確認できませんでした。セットアップログと復旧ファイルを保持してください。","无法验证卸载信息。请保留安装日志和恢复文件。","無法驗證解除安裝資訊。請保留安裝記錄和復原檔案。","No se pudo verificar el registro del desinstalador. Conserva el registro de instalación y los archivos de recuperación.","Não foi possível verificar o registro do desinstalador. Guarde o log de instalação e os arquivos de recuperação.","Не удалось проверить регистрацию программы удаления. Сохраните журнал установки и файлы восстановления.","Impossible de vérifier l’entrée de désinstallation. Conservez le journal d’installation et les fichiers de récupération.","Der Deinstallationseintrag konnte nicht geprüft werden. Bewahren Sie das Installationsprotokoll und die Wiederherstellungsdateien auf."}},
        {"currentVersion",new[]{"Version 4.0 is already installed.","이미 4.0이 설치되어 있습니다.","4.0 はインストール済みです。","已安装 4.0。","已安裝 4.0。","La versión 4.0 ya está instalada.","A versão 4.0 já está instalada.","Версия 4.0 уже установлена.","La version 4.0 est déjà installée.","Version 4.0 ist bereits installiert."}},
        {"wrongVersion",new[]{"Could not verify a supported installation. Check the version, folder and installed files.","기존 설치를 확인할 수 없습니다. 지원 버전과 설치 위치, 프로그램 파일을 확인해 주세요.","既存のインストールを確認できません。対応バージョン、場所とファイルを確認してください。","无法验证现有安装。请检查支持的版本、安装位置和文件。","無法驗證現有安裝。請檢查支援的版本、安裝位置和檔案。","No se pudo verificar la instalación existente. Revisa la versión, la carpeta y los archivos instalados.","Não foi possível confirmar a instalação existente. Verifique a versão, a pasta e os arquivos instalados.","Не удалось проверить установленную программу. Проверьте версию, папку и файлы программы.","Impossible de vérifier l’installation existante. Vérifiez la version, le dossier et les fichiers installés.","Die vorhandene Installation konnte nicht bestätigt werden. Prüfen Sie Version, Ordner und installierte Dateien."}},
        {"conflict",new[]{"Two installations found. Check the current-user and all-users registrations before updating.","현재 사용자용과 전체 사용자용 설치가 모두 감지됐습니다. 설치 등록을 확인해 주세요.","ユーザー用と全員用の両方が登録されています。登録を確認してください。","检测到当前用户和所有用户两个安装，请检查注册信息。","偵測到目前使用者和所有使用者兩個安裝，請檢查註冊資訊。","Se detectaron dos instalaciones. Revisa los registros del usuario actual y de todos los usuarios antes de actualizar.","Duas instalações encontradas. Antes de atualizar, verifique os registros do usuário atual e de todos os usuários.","Найдены две установки. Перед обновлением проверьте регистрацию для текущего пользователя и для всех пользователей.","Deux installations détectées. Avant la mise à jour, vérifiez les entrées de l’utilisateur actuel et de tous les utilisateurs.","Zwei Installationen gefunden. Prüfen Sie vor dem Update die Einträge für den aktuellen Benutzer und für alle Benutzer."}},
#if ONLINE_SETUP
        {"missingSlice",new[]{"Setup data did not pass verification. Restore the correct installation data and try again.","설치 데이터가 일치하지 않습니다. 정상적인 설치 데이터로 다시 시도하세요.","インストールデータが一致しません。正しいデータで再試行してください。","安装数据校验失败。请恢复正确的安装数据后重试。","安裝資料驗證失敗。請還原正確的安裝資料後重試。","Los datos de instalación no superaron la verificación. Restaura los datos correctos y vuelve a intentarlo.","Falha na verificação dos dados de instalação. Restaure os dados corretos e tente novamente.","Данные установки не прошли проверку. Восстановите правильные данные и повторите попытку.","Échec de la vérification des données d’installation. Restaurez les bonnes données et réessayez.","Die Installationsdaten konnten nicht bestätigt werden. Stellen Sie die richtigen Daten wieder her und versuchen Sie es erneut."}},
#else
        {"missingSlice",new[]{"Extract the complete ZIP and keep the EXE and BIN together. Download again if verification fails.","ZIP을 모두 풀고 EXE와 BIN 파일을 같은 폴더에 두세요. 검증이 실패하면 다시 내려받으세요.","ZIP をすべて展開し、EXE と BIN を同じフォルダーに置いてください。検証に失敗したら再ダウンロードしてください。","请完整解压 ZIP，将 EXE 和 BIN 放在同一文件夹。验证失败时请重新下载。","請完整解壓縮 ZIP，將 EXE 和 BIN 放在同一資料夾。驗證失敗時請重新下載。","Extrae todo el ZIP y deja el EXE y el BIN en la misma carpeta. Si falla la verificación, vuelve a descargar el ZIP.","Extraia todo o ZIP e mantenha o EXE e o BIN na mesma pasta. Se a verificação falhar, baixe o ZIP novamente.","Полностью распакуйте ZIP и оставьте файлы EXE и BIN в одной папке. Если проверка не пройдена, скачайте архив заново.","Extrayez tout le ZIP et gardez les fichiers EXE et BIN dans le même dossier. En cas d’échec de la vérification, téléchargez à nouveau le ZIP.","Entpacken Sie das gesamte ZIP-Archiv und lassen Sie EXE und BIN im selben Ordner. Laden Sie das Archiv bei einem Prüffehler erneut herunter."}},
#endif
        {"setup",new[]{"Setup","설치","セットアップ","安装","安裝","Instalación","Instalação","Установка","Installation","Installation"}},
        {"language",new[]{"Language","언어","言語","语言","語言","Idioma","Idioma","Язык","Langue","Sprache"}},
        {"scope",new[]{"Install for","설치 대상","インストール対象","安装范围","安裝範圍","Instalar para","Instalar para","Для кого установить","Installer pour","Installieren für"}},
        {"user",new[]{"Only me","현재 사용자","現在のユーザー","仅当前用户","僅目前使用者","Solo para mí","Só para mim","Только для меня","Moi uniquement","Nur für mich"}},
        {"all",new[]{"All users","전체 사용자","すべてのユーザー","所有用户","所有使用者","Todos los usuarios","Todos os usuários","Для всех пользователей","Tous les utilisateurs","Alle Benutzer"}},
        {"next",new[]{"Next","다음","次へ","下一步","下一步","Siguiente","Avançar","Далее","Suivant","Weiter"}},
        {"back",new[]{"Back","뒤로","戻る","上一步","上一步","Atrás","Voltar","Назад","Précédent","Zurück"}},
        {"cancel",new[]{"Cancel","취소","キャンセル","取消","取消","Cancelar","Cancelar","Отмена","Annuler","Abbrechen"}},
        {"cancelTitle",new[]{"Confirm cancellation","취소 확인","キャンセルの確認","确认取消","確認取消","Confirmar cancelación","Confirmar cancelamento","Подтверждение отмены","Confirmer l’annulation","Abbruch bestätigen"}},
        {"license",new[]{"License agreement","라이선스 계약","ライセンス契約","许可协议","授權合約","Acuerdo de licencia","Contrato de licença","Лицензионное соглашение","Contrat de licence","Lizenzvereinbarung"}},
        {"agree",new[]{"I accept the agreement","계약에 동의합니다","契約に同意します","我同意协议","我同意合約","Acepto el acuerdo de licencia","Aceito o contrato de licença","Я принимаю условия соглашения","J’accepte les termes du contrat","Ich stimme der Lizenzvereinbarung zu"}},
        {"location",new[]{"Install location","설치 위치","インストール先","安装位置","安裝位置","Carpeta de instalación","Pasta de instalação","Папка установки","Dossier d’installation","Installationsordner"}},
        {"browse",new[]{"Browse…","찾아보기…","参照…","浏览…","瀏覽…","Examinar…","Procurar…","Обзор…","Parcourir…","Durchsuchen…"}},
        {"options",new[]{"Installation options","설치 옵션","インストール設定","安装选项","安裝選項","Opciones de instalación","Opções de instalação","Параметры установки","Options d’installation","Installationsoptionen"}},
        {"cable",new[]{"Install virtual audio cable (VB-CABLE)","가상 오디오 케이블(VB-CABLE) 설치","仮想オーディオケーブル (VB-CABLE) をインストール","安装虚拟音频线缆 (VB-CABLE)","安裝虛擬音訊線纜 (VB-CABLE)","Instalar el cable de audio virtual (VB-CABLE)","Instalar o cabo de áudio virtual (VB-CABLE)","Установить виртуальный аудиокабель (VB-CABLE)","Installer le câble audio virtuel (VB-CABLE)","Virtuelles Audiokabel (VB-CABLE) installieren"}},
        {"cableNotice",new[]{"VB-CABLE is Donationware provided by VB-Audio Software. https://www.vb-cable.com\r\nIf you find it useful, you can support the developer by donating or purchasing a license.","VB-CABLE은 VB-Audio Software가 제공하는 Donationware입니다. https://www.vb-cable.com\r\n유용하게 사용했다면 기부 또는 라이선스 구매로 개발사를 지원할 수 있습니다.","VB-CABLE は VB-Audio Software が提供する Donationware です。https://www.vb-cable.com\r\n役に立った場合は、寄付またはライセンス購入で開発元を支援できます。","VB-CABLE 是 VB-Audio Software 提供的 Donationware。https://www.vb-cable.com\r\n如果您觉得有用，可以通过捐款或购买许可证支持开发者。","VB-CABLE 是 VB-Audio Software 提供的 Donationware。https://www.vb-cable.com\r\n如果您覺得有用，可以透過捐款或購買授權支持開發者。","VB-CABLE es un programa de VB-Audio Software financiado por donaciones. https://www.vb-cable.com\r\nSi te resulta útil, puedes apoyar al desarrollador con una donación o comprando una licencia.","VB-CABLE é um software da VB-Audio Software mantido por doações. https://www.vb-cable.com\r\nSe for útil para você, apoie o desenvolvedor com uma doação ou compre uma licença.","VB-CABLE — программа VB-Audio Software с поддержкой пожертвованиями. https://www.vb-cable.com\r\nЕсли она вам полезна, поддержите разработчика пожертвованием или покупкой лицензии.","VB-CABLE est un logiciel de VB-Audio Software financé par des dons. https://www.vb-cable.com\r\nS’il vous est utile, vous pouvez soutenir son développeur par un don ou l’achat d’une licence.","VB-CABLE ist Donationware von VB-Audio Software. https://www.vb-cable.com\r\nWenn Ihnen VB-CABLE hilft, können Sie den Entwickler mit einer Spende oder einem Lizenzkauf unterstützen."}},
        {"rename",new[]{"Rename VB-CABLE devices in Windows to Blackwhale Mic, Blackwhale Output, etc.","VB-CABLE의 Windows 표시명을 Blackwhale Mic, Blackwhale Output 등으로 변경","Windows 上の VB-CABLE の表示名を Blackwhale Mic、Blackwhale Output などに変更","将 VB-CABLE 在 Windows 中的显示名称改为 Blackwhale Mic、Blackwhale Output 等","將 VB-CABLE 在 Windows 中的顯示名稱改為 Blackwhale Mic、Blackwhale Output 等","Renombrar los dispositivos VB-CABLE en Windows a Blackwhale Mic, Blackwhale Output, etc.","Renomear dispositivos VB-CABLE no Windows para Blackwhale Mic, Blackwhale Output etc.","Изменить имена VB-CABLE в Windows на Blackwhale Mic, Blackwhale Output и др.","Renommer les appareils VB-CABLE dans Windows en Blackwhale Mic, Blackwhale Output, etc.","VB-CABLE in Windows in Blackwhale Mic, Blackwhale Output usw. umbenennen"}},
        {"desktop",new[]{"Create a desktop shortcut","바탕 화면에 바로가기 만들기","デスクトップにショートカットを作成","创建桌面快捷方式","建立桌面捷徑","Crear un acceso directo en el escritorio","Criar um atalho na área de trabalho","Создать ярлык на рабочем столе","Créer un raccourci sur le bureau","Desktopverknüpfung erstellen"}},
        {"install",new[]{"Install","설치","インストール","安装","安裝","Instalar","Instalar","Установить","Installer","Installieren"}},
        {"working",new[]{"Installing","설치 중","インストール中","正在安装","正在安裝","Instalando","Instalando","Установка","Installation en cours","Installation läuft"}},
        {"approval",new[]{"Waiting for administrator approval…","관리자 승인 대기 중","管理者の承認待ち","正在等待管理员批准","正在等候系統管理員核准","Esperando la autorización del administrador…","Aguardando aprovação do administrador…","Ожидание разрешения администратора…","En attente de l’accord de l’administrateur…","Administratorbestätigung steht aus…"}},
        {"extract",new[]{"Verifying setup files…","설치 파일 확인 중","インストールファイルを確認中","正在验证安装文件","正在驗證安裝檔案","Verificando los archivos de instalación…","Verificando os arquivos de instalação…","Проверка установочных файлов…","Vérification des fichiers d’installation…","Installationsdateien werden geprüft…"}},
        {"files",new[]{"Installing program files…","프로그램 파일 설치 중","プログラムファイルをインストール中","正在安装程序文件","正在安裝程式檔案","Instalando los archivos del programa…","Instalando os arquivos do programa…","Установка файлов программы…","Installation des fichiers du programme…","Programmdateien werden installiert…"}},
        {"preferences",new[]{"Applying language and audio settings…","언어 및 오디오 설정 적용 중","言語とオーディオ設定を適用中","正在应用语言和音频设置","正在套用語言及音訊設定","Aplicando la configuración de idioma y audio…","Aplicando as configurações de idioma e áudio…","Применение настроек языка и звука…","Application des paramètres de langue et de son…","Sprach- und Audioeinstellungen werden übernommen…"}},
        {"done",new[]{"Installation complete","설치 완료","インストール完了","安装完成","安裝完成","Instalación completada","Instalação concluída","Установка завершена","Installation terminée","Installation abgeschlossen"}},
        {"open",new[]{"Open Blackwhale RVCv2 Client","Blackwhale RVCv2 Client 실행","Blackwhale RVCv2 Client を起動","启动 Blackwhale RVCv2 Client","啟動 Blackwhale RVCv2 Client","Abrir Blackwhale RVCv2 Client","Abrir Blackwhale RVCv2 Client","Запустить Blackwhale RVCv2 Client","Ouvrir Blackwhale RVCv2 Client","Blackwhale RVCv2 Client starten"}},
        {"finish",new[]{"Finish","마침","完了","完成","完成","Finalizar","Concluir","Готово","Terminer","Fertig"}},
        {"error",new[]{"Setup could not finish","설치를 완료하지 못했습니다","セットアップを完了できませんでした","未能完成安装","未能完成安裝","No se pudo completar la instalación","Não foi possível concluir a instalação","Не удалось завершить установку","Impossible de terminer l’installation","Installation fehlgeschlagen"}},
        {"warning",new[]{"Installed — check options","설치 완료 · 옵션 확인 필요","インストール完了 · 設定の確認","安装完成 · 请检查选项","安裝完成 · 請檢查選項","Instalación completada · Revisar opciones","Instalação concluída · Confira as opções","Установлено · Проверьте параметры","Installation terminée · Vérifiez les options","Installiert · Optionen prüfen"}},
        {"cancelUpdate",new[]{"Cancel the update?","업데이트를 취소하시겠습니까?","更新を中止しますか？","要取消更新吗？","要取消更新嗎？","¿Cancelar la actualización?","Cancelar a atualização?","Отменить обновление?","Annuler la mise à jour ?","Update abbrechen?"}},
        {"cancelQuestion",new[]{"Cancel setup?","설치를 취소하시겠습니까?","セットアップを中止しますか？","要取消安装吗？","要取消安裝嗎？","¿Cancelar la instalación?","Cancelar a instalação?","Отменить установку?","Annuler l’installation ?","Installation abbrechen?"}},
        {"stopSetup",new[]{"Cancel setup","설치 취소","インストールを中止","取消安装","取消安裝","Cancelar instalación","Cancelar instalação","Отменить установку","Annuler l’installation","Installation abbrechen"}},
        {"stopUpdate",new[]{"Cancel update","업데이트 취소","更新を中止","取消更新","取消更新","Cancelar actualización","Cancelar atualização","Отменить обновление","Annuler la mise à jour","Update abbrechen"}},
        {"returnToSetup",new[]{"Go back","돌아가기","戻る","返回","返回","Volver","Voltar","Вернуться","Retour","Zurück"}},
        {"cableTip",new[]{"Passes the converted voice to a call or streaming app as a microphone input.","통화나 방송 앱에서 변환한 목소리를 마이크 입력으로 받을 때 사용합니다.","通話・配信アプリに変換後の音声をマイク入力として渡すために使います。","可在通话或直播软件中将转换后的语音用作麦克风输入。","讓通話或直播軟體將轉換後的語音當作麥克風輸入。","Permite usar la voz convertida como micrófono en llamadas o emisiones.","Permite usar a voz convertida como microfone em chamadas ou transmissões.","Передаёт преобразованный голос в приложение для звонков или трансляций как сигнал микрофона.","Permet d’utiliser la voix convertie comme entrée micro pour un appel ou une diffusion.","Leitet die umgewandelte Stimme als Mikrofoneingang an Anruf- oder Streaming-Apps weiter."}},
        {"aliasTip",new[]{"Changes only the names shown in Windows. You can also rename a previously installed VB-CABLE.","Windows에 표시되는 장치 이름만 바꿉니다. 이미 설치한 VB-CABLE에도 적용할 수 있습니다.","Windows の表示名だけを変更します。既にインストール済みの VB-CABLE にも使えます。","只更改 Windows 中的显示名称。也可用于已安装的 VB-CABLE。","只變更 Windows 中顯示的名稱。也適用於已安裝的 VB-CABLE。","Solo cambia los nombres visibles en Windows. También funciona si VB-CABLE ya está instalado.","Altera apenas os nomes exibidos no Windows. Também funciona se o VB-CABLE já estiver instalado.","Меняет только отображаемые в Windows имена. Можно переименовать и ранее установленный VB-CABLE.","Modifie uniquement les noms affichés dans Windows, y compris pour un périphérique VB-CABLE déjà installé.","Ändert nur die in Windows angezeigten Namen. Dies funktioniert auch bei bereits installiertem VB-CABLE."}},
        {"lockedPath",new[]{"The update uses the existing installation folder. You can select and copy this path.","업데이트는 기존 설치 폴더에 적용됩니다. 경로를 선택해 복사할 수 있습니다.","現在のインストール先を更新します。パスは選択してコピーできます。","更新会使用现有安装文件夹。可以选择并复制路径。","更新會使用目前的安裝資料夾。可選取並複製路徑。","La actualización usa la carpeta de instalación actual. Puedes seleccionar y copiar la ruta.","A atualização usa a pasta de instalação atual. É possível selecionar e copiar o caminho.","Обновление использует текущую папку установки. Путь можно выделить и скопировать.","La mise à jour utilise le dossier actuel. Vous pouvez sélectionner et copier le chemin.","Das Update verwendet den bestehenden Installationsordner. Der Pfad kann markiert und kopiert werden."}},
        {"scopeTip",new[]{"Installs the app for every Windows account on this PC.","이 PC의 모든 Windows 계정에서 사용할 수 있게 설치합니다.","この PC のすべての Windows アカウントで使用できるようにします。","为此电脑上的所有 Windows 帐户安装。","為這台電腦上的所有 Windows 帳戶安裝。","Instala la aplicación para todas las cuentas de Windows de este equipo.","Instala o aplicativo para todas as contas do Windows neste computador.","Устанавливает приложение для всех учётных записей Windows на этом компьютере.","Installe l’application pour tous les comptes Windows de cet ordinateur.","Installiert die App für alle Windows-Konten auf diesem PC."}},
        {"userTip",new[]{"Installs the app for your Windows account only.","현재 로그인한 Windows 계정에만 설치합니다.","現在の Windows アカウントのみにインストールします。","仅为当前 Windows 帐户安装。","只為目前的 Windows 帳戶安裝。","Instala la aplicación solo para tu cuenta de Windows.","Instala o aplicativo só para a sua conta do Windows.","Устанавливает приложение только для текущей учётной записи Windows.","Installe l’application uniquement pour votre compte Windows.","Installiert die App nur für Ihr Windows-Konto."}},
        {"cancelling",new[]{"Cancelling and rolling back…","설치를 취소하고 변경 내용을 되돌리고 있습니다…","中止して変更を元に戻しています…","正在取消并回滚…","正在取消並復原變更…","Cancelando y deshaciendo los cambios…","Cancelando e revertendo as alterações…","Отмена установки и откат изменений…","Annulation et restauration en cours…","Änderungen werden rückgängig gemacht…"}},
        {"cancelled",new[]{"Installation cancelled","설치 취소됨","インストールを中止しました","安装已取消","安裝已取消","Instalación cancelada","Instalação cancelada","Установка отменена","Installation annulée","Installation abgebrochen"}},
        {"pathError",new[]{"Choose a local, absolute folder path, not a drive root.","드라이브 루트가 아닌 로컬 폴더의 전체 경로를 선택하세요.","ドライブ直下ではなく、ローカルフォルダーの絶対パスを選択してください。","请选择本地文件夹的绝对路径，不要选择驱动器根目录。","請選擇本機資料夾的完整路徑，不要選擇磁碟機根目錄。","Elige la ruta completa de una carpeta local que no sea la raíz de la unidad.","Escolha o caminho completo de uma pasta local que não seja a raiz da unidade.","Укажите полный путь к локальной папке. Нельзя выбрать корневую папку диска.","Choisissez le chemin complet d’un dossier local autre que la racine d’un lecteur.","Geben Sie einen vollständigen lokalen Ordnerpfad an. Das Stammverzeichnis eines Laufwerks ist nicht zulässig."}},
        {"running",new[]{"Close RVC completely, including its tray icon, before installing.","설치 전에 RVC를 트레이까지 완전히 종료해 주세요.","インストール前に RVC をトレイからも完全に終了してください。","安装前请从系统托盘完全退出 RVC。","安裝前請從系統匣完全結束 RVC。","Antes de instalar, cierra RVC por completo, también desde el área de notificación.","Antes de instalar, feche o RVC por completo, inclusive na bandeja do sistema.","Перед установкой полностью закройте RVC, в том числе в области уведомлений.","Avant l’installation, quittez complètement RVC, y compris dans la zone de notification.","Beenden Sie RVC vor der Installation vollständig, auch im Infobereich."}},
        {"audioWarning",new[]{"The client is installed, but some audio options need attention. See the details below.","프로그램은 설치됐지만 일부 오디오 옵션을 완료하지 못했습니다. 아래 내용을 확인해 주세요.","プログラムはインストールされましたが、一部のオーディオ設定が未完了です。以下を確認してください。","程序已安装，但部分音频选项未完成。请查看以下详细信息。","程式已安裝，但部分音訊選項尚未完成。請查看下方詳細資訊。","La aplicación está instalada, pero faltan algunos ajustes de audio. Consulta los detalles a continuación.","O aplicativo foi instalado, mas algumas opções de áudio precisam de atenção. Veja os detalhes abaixo.","Приложение установлено, но настройка звука не завершена. Подробности ниже.","L’application est installée, mais certains réglages audio restent à vérifier. Consultez les détails ci-dessous.","Die Anwendung wurde installiert, aber einige Audioeinstellungen müssen geprüft werden. Einzelheiten finden Sie unten."}},
        {"renameFailure",new[]{"Could not change the virtual audio cable names.\r\nCheck the device names before retrying.\r\nDiagnostic log: {0}","가상 오디오 케이블 표시명을 변경하지 못했습니다.\r\n장치 이름을 확인한 뒤 다시 시도해 주세요.\r\n진단 기록: {0}","仮想オーディオケーブルの表示名を変更できませんでした。\r\nデバイス名を確認してから再試行してください。\r\n診断ログ：{0}","未能更改虚拟音频线缆的显示名称。\r\n请检查设备名称后重试。\r\n诊断日志：{0}","無法變更虛擬音訊線纜的顯示名稱。\r\n請檢查裝置名稱後重試。\r\n診斷記錄：{0}","No se pudieron cambiar los nombres del cable de audio virtual.\r\nComprueba los nombres de los dispositivos antes de volver a intentarlo.\r\nRegistro de diagnóstico: {0}","Não foi possível alterar os nomes do cabo de áudio virtual.\r\nVerifique os nomes dos dispositivos antes de tentar novamente.\r\nLog de diagnóstico: {0}","Не удалось изменить имена виртуального аудиокабеля.\r\nПроверьте имена устройств и повторите попытку.\r\nЖурнал диагностики: {0}","Impossible de modifier les noms du câble audio virtuel.\r\nVérifiez les noms des périphériques avant de réessayer.\r\nJournal de diagnostic : {0}","Die Namen des virtuellen Audiokabels konnten nicht geändert werden.\r\nPrüfen Sie die Gerätenamen und versuchen Sie es erneut.\r\nDiagnoseprotokoll: {0}"}},
        {"reboot",new[]{"Restart Windows before using the newly installed audio driver.","새 오디오 드라이버를 사용하기 전에 Windows를 재시작해 주세요.","新しいオーディオドライバーを使用する前に Windows を再起動してください。","使用新安装的音频驱动前，请重新启动 Windows。","使用新安裝的音訊驅動程式前，請重新啟動 Windows。","Reinicia Windows antes de usar el controlador de audio recién instalado.","Reinicie o Windows antes de usar o novo driver de áudio.","Перезагрузите Windows перед использованием нового аудиодрайвера.","Redémarrez Windows avant d’utiliser le nouveau pilote audio.","Starten Sie Windows neu, bevor Sie den neuen Audiotreiber verwenden."}},
        {"details",new[]{"Details","상세 내용","詳細","详细信息","詳細資訊","Detalles","Detalhes","Подробности","Détails","Details"}},
        {"shortfall",new[]{"Free up another {1} on drive {0} to continue.","{0} 드라이브에 {1}의 여유 공간이 더 필요합니다.","{0} ドライブにあと {1} の空き容量が必要です。","驱动器 {0} 还需要 {1} 可用空间。","磁碟機 {0} 還需要 {1} 可用空間。","Libera {1} más en la unidad {0} para continuar.","Libere mais {1} na unidade {0} para continuar.","Чтобы продолжить, освободите ещё {1} на диске {0}.","Libérez encore {1} sur le lecteur {0} pour continuer.","Geben Sie auf Laufwerk {0} weitere {1} frei, um fortzufahren."}},
        {"disk",new[]{"There is not enough free disk space.","디스크 여유 공간이 부족합니다.","ディスクの空き容量が不足しています。","磁盘可用空间不足。","磁碟可用空間不足。","No hay suficiente espacio en disco.","Não há espaço livre suficiente no disco.","Недостаточно свободного места на диске.","Espace disque insuffisant.","Nicht genügend freier Speicherplatz."}},
        {"restartApp",new[]{"Close the running client before applying the installer language.","설치 언어를 적용하려면 실행 중인 클라이언트를 종료해 주세요.","インストール言語を適用する前にクライアントを終了してください。","应用安装语言前请关闭正在运行的客户端。","套用安裝語言前請關閉正在執行的用戶端。","Cierra la aplicación para aplicar el idioma de instalación.","Feche o aplicativo para aplicar o idioma da instalação.","Чтобы применить выбранный язык, закройте приложение.","Fermez l’application pour appliquer la langue d’installation.","Schließen Sie die Anwendung, um die Installationssprache zu übernehmen."}},
        {"linkError",new[]{"Could not open the link. Open it in your browser instead.","링크를 열지 못했습니다. 브라우저에서 직접 열어 주세요.","リンクを開けませんでした。ブラウザーで直接開いてください。","无法打开链接。请在浏览器中手动打开。","無法開啟連結。請在瀏覽器中手動開啟。","No se pudo abrir el enlace. Ábrelo en tu navegador.","Não foi possível abrir o link. Abra-o no navegador.","Не удалось открыть ссылку. Откройте её в браузере.","Impossible d’ouvrir le lien. Ouvrez-le dans votre navigateur.","Der Link konnte nicht geöffnet werden. Öffnen Sie ihn im Browser."}},
        {"openError",new[]{"Could not start the client. Open it from the installation folder.","프로그램을 시작하지 못했습니다. 설치 폴더에서 직접 실행해 주세요.","アプリを起動できませんでした。インストール先から起動してください。","无法启动客户端。请从安装文件夹启动。","無法啟動用戶端。請從安裝資料夾啟動。","No se pudo iniciar la aplicación. Ábrela desde la carpeta de instalación.","Não foi possível iniciar o aplicativo. Abra-o na pasta de instalação.","Не удалось запустить приложение. Откройте его из папки установки.","Impossible de démarrer l’application. Ouvrez-la depuis le dossier d’installation.","Die Anwendung konnte nicht gestartet werden. Öffnen Sie sie im Installationsordner."}},
        {"accessError",new[]{"Access denied. Check your folder permissions.","접근이 거부되었습니다. 폴더 권한을 확인해 주세요.","アクセスが拒否されました。フォルダーの権限を確認してください。","访问被拒绝。请检查文件夹权限。","存取遭拒。請檢查資料夾權限。","Acceso denegado. Revisa los permisos de la carpeta.","Acesso negado. Verifique as permissões da pasta.","Доступ запрещён. Проверьте права доступа к папке.","Accès refusé. Vérifiez les autorisations du dossier.","Zugriff verweigert. Prüfen Sie die Ordnerberechtigungen."}},
        {"fileError",new[]{"Could not read or write setup files. Check the drive and close programs using these files.","설치 파일을 읽거나 쓸 수 없습니다. 드라이브를 확인하고 파일을 사용 중인 프로그램을 종료해 주세요.","セットアップファイルを読み書きできません。ドライブを確認し、使用中のアプリを終了してください。","无法读写安装文件。请检查驱动器并关闭正在使用这些文件的程序。","無法讀寫安裝檔案。請檢查磁碟機並關閉正在使用這些檔案的程式。","No se pudieron leer o escribir los archivos de instalación. Revisa la unidad y cierra los programas que los usan.","Não foi possível ler ou gravar os arquivos de instalação. Verifique a unidade e feche os programas que os utilizam.","Не удалось прочитать или записать файлы установки. Проверьте диск и закройте программы, которые используют эти файлы.","Impossible de lire ou d’écrire les fichiers d’installation. Vérifiez le lecteur et fermez les programmes qui utilisent ces fichiers.","Die Installationsdateien können nicht gelesen oder geschrieben werden. Prüfen Sie das Laufwerk und schließen Sie Programme, die diese Dateien verwenden."}},
        {"integrityError",new[]{"Setup verification failed. Download the installer again.","설치 프로그램 검증에 실패했습니다. 설치 프로그램을 다시 내려받으세요.","インストーラーの検証に失敗しました。もう一度ダウンロードしてください。","安装程序验证失败。请重新下载安装程序。","安裝程式驗證失敗。請重新下載安裝程式。","Falló la verificación del instalador. Vuelve a descargarlo.","Falha na verificação do instalador. Baixe-o novamente.","Установщик не прошёл проверку. Скачайте его заново.","Échec de la vérification du programme d’installation. Téléchargez-le à nouveau.","Das Installationsprogramm konnte nicht verifiziert werden. Laden Sie es erneut herunter."}},
        {"workerError",new[]{"The privileged setup process could not continue. Restart setup and try again.","관리자 권한으로 실행한 설치 작업을 계속할 수 없습니다. 설치 프로그램을 다시 실행해 주세요.","管理者権限での処理を続行できません。セットアップをやり直してください。","无法继续以管理员权限安装。请重新运行安装程序。","無法繼續以系統管理員權限安裝。請重新執行安裝程式。","El proceso de instalación con privilegios de administrador no pudo continuar. Reinicia el instalador.","O processo de instalação com privilégios de administrador não pôde continuar. Reinicie o instalador.","Не удалось продолжить установку с правами администратора. Запустите установщик заново.","Le processus d’installation avec droits d’administration n’a pas pu continuer. Relancez le programme d’installation.","Der Installationsvorgang mit Administratorrechten konnte nicht fortgesetzt werden. Starten Sie die Installation erneut."}},
        {"unexpectedError",new[]{"An unexpected error occurred. Restart setup and try again.","예기치 않은 오류가 발생했습니다. 설치 프로그램을 다시 실행해 주세요.","予期しないエラーが発生しました。セットアップをやり直してください。","发生意外错误。请重新运行安装程序。","發生未預期的錯誤。請重新執行安裝程式。","Se produjo un error inesperado. Reinicia el instalador.","Ocorreu um erro inesperado. Reinicie o instalador.","Произошла непредвиденная ошибка. Запустите установщик заново.","Une erreur inattendue s’est produite. Relancez le programme d’installation.","Ein unerwarteter Fehler ist aufgetreten. Starten Sie die Installation erneut."}}
    };
    public static string Get(string key,int language) { return Values[key][language]; }
    public static IEnumerable<string> Keys { get { return Values.Keys; } }
}

// Only a deficit is shown. Round up so the displayed amount is sufficient.
sealed class SetupSpaceException : SetupNotice {
    SetupSpaceException(string message):base(message){}
    internal static void Check(string drive,long needed,long available,Func<string,string> text) {
        if(needed<=available)return;
        long missing=needed-available;
        string size=missing>=1000000000L
            ?(Math.Ceiling(missing/100000000m)/10m).ToString("0.0",CultureInfo.InvariantCulture)+" GB"
            :Math.Ceiling(missing/1000000m).ToString(CultureInfo.InvariantCulture)+" MB";
        throw new SetupSpaceException(String.Format(text("shortfall"),drive.TrimEnd('\\'),size));
    }
    internal static void Require(string drive,long needed,Func<string,string> text) {
        Check(drive,needed,new DriveInfo(drive).AvailableFreeSpace,text);
    }
}

// Read the same 64-bit uninstall record used by Inno. Treat any conflicting or
// unusable registration as a stop condition instead of offering a second copy.
sealed class InstalledClient {
    const string UninstallKey=@"Software\Microsoft\Windows\CurrentVersion\Uninstall\{7E53C144-BC6A-4A78-B163-9B791AC4A7A0}_is1";
    internal static readonly string[] UpgradeVersions={"1.1.0","1.1.1","1.1.2","2.0.0","3.0.0","3.0.1","3.1.1","3.1.2","3.1.3"};
    public string Folder,Problem,SourceVersion;
    public bool Machine,Desktop,Resume,Recover;
    // Pure classification only. The embedded migration host must still verify
    // the registration, manifests, journal and every file before any move.
    internal static string JournalPhase(string folder,string json) {
        var d=new JavaScriptSerializer{MaxJsonLength=16384}.Deserialize<Dictionary<string,object>>(json);
        object root,phase,clean;
        if(d==null||!d.TryGetValue("root",out root)||!String.Equals(root as string,folder,StringComparison.OrdinalIgnoreCase)
           ||!d.TryGetValue("phase",out phase))return "";
        if((phase as string)=="committed"&&d.TryGetValue("cleanup_complete",out clean)&&true.Equals(clean))return "done";
        return phase as string??"";
    }
    static string ReadJournal(string folder) {
        string journal=folder+".upgrade-4.0",path=Path.Combine(journal,"state.json");
        if(!Directory.Exists(journal)||!File.Exists(path))return "";
        if((File.GetAttributes(journal)&FileAttributes.ReparsePoint)!=0||
           (File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0||new FileInfo(path).Length>16384)return "";
        return JournalPhase(folder,File.ReadAllText(path,Encoding.UTF8));
    }
    internal static bool IsRestorable(string phase) {
        return phase=="preparing"||phase=="prepared"||phase=="rolling_back";
    }
    internal static bool IsResumable(string phase) {
        return phase=="prepared"||phase=="committed";
    }
    internal static bool CleanupFinished(string folder) {
        return SafeRoot(folder)&&ReadJournal(folder)=="done";
    }
    static bool SafeRoot(string folder) {
        if(!Directory.Exists(folder)||File.Exists(Path.Combine(folder,"rvc-build.json"))||
            File.Exists(Path.Combine(folder,"BlackwhaleRVC-Dev.exe"))||Directory.Exists(Path.Combine(folder,".git")))return false;
        for(var dir=new DirectoryInfo(folder);dir!=null;dir=dir.Parent)
            if((dir.Attributes&FileAttributes.ReparsePoint)!=0)return false;
        return true;
    }
    // The journal is committed before Inno's final ssDone notification. A
    // stopped installer may still have to publish the custom removal entry.
    static bool PlainFile(string path) {
        return File.Exists(path)&&(File.GetAttributes(path)&FileAttributes.ReparsePoint)==0;
    }
    internal static bool RemovalReady(string folder,string command,string quiet) {
        string wrapper=Path.Combine(folder,"Uninstall.exe");
        if(!String.Equals(command,"\""+wrapper+"\"",StringComparison.OrdinalIgnoreCase)||!PlainFile(wrapper))return false;
        string marker=Path.Combine(folder,"uninstall-engine.txt");
        if(!PlainFile(marker)||new FileInfo(marker).Length>64)return false;
        string name=File.ReadAllText(marker).Trim();
        if(!System.Text.RegularExpressions.Regex.IsMatch(name,@"\Aunins[0-9]+\.exe\z",System.Text.RegularExpressions.RegexOptions.IgnoreCase))return false;
        string engine=Path.Combine(folder,name);
        if(!PlainFile(engine)||!PlainFile(Path.ChangeExtension(engine,".dat")))return false;
        // Inno writes the native engine here even when the interactive
        // command uses our UI. Both must refer to this same installation.
        return String.Equals(quiet,"\""+engine+"\" /SILENT",StringComparison.OrdinalIgnoreCase);
    }
    static bool RemovalReady(string folder,Microsoft.Win32.RegistryKey key) {
        return RemovalReady(folder,key.GetValue("UninstallString") as string,key.GetValue("QuietUninstallString") as string);
    }
    internal static bool RemovalRegistered(string folder,bool machine) {
        var hive=machine?Microsoft.Win32.RegistryHive.LocalMachine:Microsoft.Win32.RegistryHive.CurrentUser;
        using(var root=Microsoft.Win32.RegistryKey.OpenBaseKey(hive,Microsoft.Win32.RegistryView.Registry64))
        using(var key=root.OpenSubKey(UninstallKey,false)) {
            return key!=null&&SafeRoot(folder)&&(key.GetValue("DisplayVersion") as string)=="4.0"&&
                String.Equals(folder,((key.GetValue("InstallLocation") as string)??"").TrimEnd('\\'),StringComparison.OrdinalIgnoreCase)&&
                RemovalReady(folder,key);
        }
    }
    static InstalledClient ReadScope(Microsoft.Win32.RegistryHive hive) {
        using(var root=Microsoft.Win32.RegistryKey.OpenBaseKey(hive,Microsoft.Win32.RegistryView.Registry64))
        using(var key=root.OpenSubKey(UninstallKey,false)){
            if(key==null)return null;
            string version=key.GetValue("DisplayVersion") as string;
            string path=key.GetValue("InstallLocation") as string;
            string tasks=key.GetValue("Inno Setup: Selected Tasks") as string;
            bool machine=hive==Microsoft.Win32.RegistryHive.LocalMachine;
            var record=ValidatePath(machine,path,version,tasks,SafeRoot,true);
            if(record.Problem!=null)return record;
            string phase=ReadJournal(record.Folder);
            if(version=="4.0"){
                // A fresh installation has no migration journal to resume.
                // Keep overwrite blocked and show the applicable recovery advice.
                if(phase==""&&!Directory.Exists(record.Folder+".upgrade-4.0")&&!RemovalReady(record.Folder,key))
                    return new InstalledClient{Problem="removalFresh"};
                bool repair=phase=="done"&&!RemovalReady(record.Folder,key);
                if(!IsResumable(phase)&&!repair)return new InstalledClient{Problem="currentVersion"};
                record.Resume=true;
            }else if(IsRestorable(phase))record.Recover=true;
            else if(!MatchesLauncher(record.Folder,version))return new InstalledClient{Problem="wrongVersion"};
            return record;
        }
    }
    static bool MatchesLauncher(string folder,string version) {
        string exe=Path.Combine(folder,"BlackwhaleRVC.exe");
        if(!Directory.Exists(folder)||!File.Exists(exe)||File.Exists(Path.Combine(folder,"rvc-build.json")))return false;
        for(var dir=new DirectoryInfo(folder);dir!=null;dir=dir.Parent)
            if((dir.Attributes&FileAttributes.ReparsePoint)!=0)return false;
        if((File.GetAttributes(exe)&FileAttributes.ReparsePoint)!=0)return false;
        var vi=FileVersionInfo.GetVersionInfo(exe);
        var fileVersion=new Version(vi.FileMajorPart,vi.FileMinorPart,vi.FileBuildPart,vi.FilePrivatePart);
        return fileVersion.ToString()==version+".0";
    }
    internal static InstalledClient Validate(bool machine,string path,string version,string tasks,Func<string,bool> matches) {
        return ValidatePath(machine,path,version,tasks,matches,false);
    }
    static InstalledClient ValidatePath(bool machine,string path,string version,string tasks,Func<string,bool> matches,bool checkJournal) {
        if((version=="4.0"&&!checkJournal)||version=="4.0.0.0")return new InstalledClient {Problem="currentVersion"};
        var blocked=new InstalledClient {Problem="wrongVersion"};
        if((version!="4.0"&&!UpgradeVersions.Contains(version))||String.IsNullOrWhiteSpace(path)||path.Length<4||path.Length>151||
           !Char.IsLetter(path[0])||path[1]!=':'||path[2]!='\\'||path.IndexOfAny(new[]{'"','\r','\n'})>=0)return blocked;
        string full=Path.GetFullPath(path).TrimEnd('\\');
        if(full.Length<=3||full.Length>150||!String.Equals(path.TrimEnd('\\'),full,StringComparison.OrdinalIgnoreCase)||!matches(full))return blocked;
        return new InstalledClient { Machine=machine, Folder=full, SourceVersion=version,
            Desktop=(tasks??"").Split(',').Any(t=>String.Equals(t.Trim(),"desktopicon",StringComparison.OrdinalIgnoreCase)) };
    }
    internal static InstalledClient Select(InstalledClient user,InstalledClient machine) {
        return user!=null&&machine!=null?new InstalledClient {Problem="conflict"}:user??machine;
    }
    public static InstalledClient Detect() {
#if AUTO_UPGRADE
        try {return Select(ReadScope(Microsoft.Win32.RegistryHive.CurrentUser),ReadScope(Microsoft.Win32.RegistryHive.LocalMachine));}
        catch(Exception){return new InstalledClient {Problem="wrongVersion"};}
#else
        return null;
#endif
    }
    public static bool Unchanged(InstalledClient expected,InstalledClient actual) {
        if(expected==null||actual==null)return expected==actual;
        return expected.Problem==null&&actual.Problem==null&&expected.Machine==actual.Machine&&
            expected.SourceVersion==actual.SourceVersion&&expected.Resume==actual.Resume&&expected.Recover==actual.Recover&&
            String.Equals(expected.Folder,actual.Folder,StringComparison.OrdinalIgnoreCase);
    }
}

sealed class SetupWizard : Form {
    const string Product="Blackwhale RVCv2 Client";
    const string CableWebsite="https://www.vb-cable.com";
    const long RequiredSpace=SetupPayloadInfo.RequiredBytes;
    readonly Color Ink=Color.FromArgb(31,47,74), Muted=Color.FromArgb(81,98,121), Border=Color.FromArgb(214,222,234);
    readonly ToolTip hints=new ToolTip { AutoPopDelay=15000, InitialDelay=450, ReshowDelay=100 };
    void Explain(Control control,string key) {
        string text=T(key);
        control.AccessibleDescription=text;
        hints.SetToolTip(control,text);
    }
    Panel body,footer; Label heading,subheading,footerStatus; PictureBox logo;
    QuietButton back,next,cancel; ComboBox languages; RadioButton current,all;
    TextBox folder; CheckBox agreement,cable,rename,desktop,launch;
    LinkLabel cableNotice;
    ProgressBar progress; Label progressText; int page,lang;
    bool allUsers,accepted,installCable=true,aliasCable=true,desktopShortcut,changing,busy,cancelRequested,finished,allowClose,postInstall;
    string destination,session,diagnostic=""; EventWaitHandle cancellation;
    Process engine; Image character,sadCharacter;
    Process adminWorker;NamedPipeServerStream adminPipe;BinaryReader adminReader;BinaryWriter adminWriter;
    readonly JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=65536};
    bool restart,installed;
    string restartNotice;
    readonly InstalledClient previous;
    bool UpdateMode {get{return previous!=null&&previous.Problem==null;}}
    bool Blocked {get{return previous!=null&&previous.Problem!=null;}}
    bool ResumeOnly {get{return UpdateMode&&previous.Resume;}}
    bool RepairMode {get{return UpdateMode&&(previous.Resume||previous.Recover);}}
    void CheckPendingAudio(){
        if(!UpdateMode||RepairMode)return;
        var data=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"NewRVCv2 Realtime Client");
        if(File.Exists(Path.Combine(data,"audio-setup-pending"))||File.Exists(Path.Combine(destination,"audio-setup-pending")))
            throw new SetupNotice(T("pendingAudio"));
    }
    // The update flow needs less vertical space than the fresh install options.
    // Keep a single height while navigating, including retry and recovery.
    readonly int CompactBy;
    // Interpolate the first page and options between the short and normal layouts.
    // Positions are in the same 96-DPI coordinates as the rest of the wizard.
    int Spaced(int small,int normal){
        int extra=Math.Max(0,Math.Min(132,188-CompactBy));
        return small+((normal-small)*extra+66)/132;
    }
    const int CaptionColor=35,CaptionTextColor=36; // DWMWA_CAPTION_COLOR / TEXT_COLOR
    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd,int attribute,ref int value,int size);
    static void MatchCaption(Form window) {
        bool accessible=SystemInformation.HighContrast;
        int background=accessible? -1:ColorTranslator.ToWin32(window.BackColor);
        int text=accessible? -1:ColorTranslator.ToWin32(window.ForeColor);
        try {
            // Older DWM versions return E_INVALIDARG and keep the native caption.
            if(DwmSetWindowAttribute(window.Handle,CaptionColor,ref background,sizeof(int))>=0)
                DwmSetWindowAttribute(window.Handle,CaptionTextColor,ref text,sizeof(int));
        }catch(DllNotFoundException){}catch(EntryPointNotFoundException){}
    }
    static void UseMatchingCaption(Form window) {
        window.HandleCreated+=(s,e)=>MatchCaption(window);
        window.SystemColorsChanged+=(s,e)=>{if(window.IsHandleCreated)MatchCaption(window);};
    }
    public SetupWizard() : this(InstalledClient.Detect()) {}
    SetupWizard(InstalledClient registration) {
        previous=registration;
        Disposed+=(s,e)=>hints.Dispose();
        string local=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string data=String.IsNullOrEmpty(local)?null:Path.Combine(local,"NewRVCv2 Realtime Client");
        lang=SetupText.DefaultLanguage(data,UpdateMode?previous.Folder:null,CultureInfo.CurrentUICulture.Name);
        AutoScaleMode=AutoScaleMode.Dpi; AutoScaleDimensions=new SizeF(96,96);
        int height=Screen.FromPoint(Cursor.Position).WorkingArea.Height;
        int preferred=UpdateMode?(RepairMode?410:382):514;
        CompactBy=570-Math.Max(382,Math.Min(preferred,height-56));
        ClientSize=new Size(800,570-CompactBy); MinimumSize=Size; MaximumSize=Size;
        FormBorderStyle=FormBorderStyle.FixedSingle; MaximizeBox=false; StartPosition=FormStartPosition.CenterScreen;
        Font=new Font("Segoe UI",10); BackColor=Color.White; ForeColor=Ink;
        UseMatchingCaption(this);
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("character.png")) character=new Bitmap(stream);
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("character-sad.png")) sadCharacter=new Bitmap(stream);
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("app.ico")) Icon=new Icon(stream);
        heading=new AlignedLabel{Bounds=new Rectangle(32,28,642,36),Font=new Font(Font.FontFamily,19,FontStyle.Bold),ForeColor=Ink}; Controls.Add(heading);
        subheading=new AlignedLabel{Bounds=new Rectangle(32,78,650,50),ForeColor=Muted}; Controls.Add(subheading);
        logo=new PictureBox{Image=character,SizeMode=PictureBoxSizeMode.Zoom,Bounds=new Rectangle(700,20,64,70)}; Controls.Add(logo);
        body=new Panel{Bounds=new Rectangle(32,132,736,352),Anchor=AnchorStyles.Top|AnchorStyles.Left|AnchorStyles.Right}; Controls.Add(body);
        footer=new Panel{Dock=DockStyle.Bottom,Height=68,BackColor=Color.FromArgb(247,249,252)}; Controls.Add(footer);
        footer.Paint+=(s,e)=>{using(var pen=new Pen(Border))e.Graphics.DrawLine(pen,0,0,footer.Width,0);};
        footerStatus=new Label{Bounds=new Rectangle(32,20,340,35),Font=new Font(Font.FontFamily,9),ForeColor=Muted}; footer.Controls.Add(footerStatus);
        back=ButtonAt(footer,412,15,108,38,()=>Navigate(-1)); next=PrimaryButton(532,108,()=>Navigate(1));
        cancel=ButtonAt(footer,652,15,116,38,()=>RequestCancel());
        FormClosing+=(s,e)=>{if(!allowClose&&!finished){e.Cancel=true;RequestCancel();}};
        destination=DefaultPath(false);
        if(UpdateMode){
            allUsers=previous.Machine;destination=previous.Folder;desktopShortcut=previous.Desktop;
            installCable=aliasCable=false;
        }
        Render();
    }
    string T(string k) {return SetupText.Get(k,lang);}
    string FailureText(Exception error) {
        if(error is SetupNotice)return error.Message;
#if ONLINE_SETUP
        var download=error as Blackwhale.DownloadError;
        if(download!=null)return download.MessageFor(SetupText.Codes[lang]);
#endif
        if(error is InstallerComponentException)return T("integrityError");
        if(error is UnauthorizedAccessException||error is System.Security.SecurityException)return T("accessError");
        if(error is InvalidDataException||error is EndOfStreamException)return T("missingSlice");
        if(error is PathTooLongException)return T("pathError");
        if(error is IOException){
            int code=error.HResult&0xFFFF;
            return T(code==112||code==39?"disk":"fileError");
        }
        return T("unexpectedError");
    }
    string FailureDetails(Exception error) {
        string message=FailureText(error);
        if(error is SetupNotice && error.InnerException==null)return message;
        try {
            string logs=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"NewRVCv2 Realtime Client","logs");
            Directory.CreateDirectory(logs);
            string path=Path.Combine(logs,"installer-errors.log");
            File.AppendAllText(path,DateTime.Now.ToString("o")+"\r\n"+error+"\r\n",Encoding.UTF8);
            return message+"\r\n"+T("details")+": "+path;
        } catch(Exception) {return message;}
    }
    static string DefaultPath(bool machine) {return Path.Combine(machine?Environment.GetEnvironmentVariable("ProgramW6432")??Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles):Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Programs"),Product);}
    static string ProductDestination(string selectedFolder) {
        var full=Path.GetFullPath(selectedFolder);
        var trimmed=full.TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar);
        return String.Equals(Path.GetFileName(trimmed),Product,StringComparison.OrdinalIgnoreCase)
            ? trimmed : Path.Combine(full,Product);
    }
    QuietButton ButtonAt(Control parent,int x,int y,int w,int h,Action action) {
        var b=new QuietButton{Bounds=new Rectangle(x,y,w,h),FlatStyle=FlatStyle.Flat,BackColor=Color.White,ForeColor=Ink,UseVisualStyleBackColor=false};
        b.FlatAppearance.BorderColor=Border;b.FlatAppearance.MouseOverBackColor=Color.FromArgb(232,238,247);b.FlatAppearance.MouseDownBackColor=Color.FromArgb(199,213,233);
        b.Click+=(s,e)=>action();parent.Controls.Add(b);return b;
    }
    QuietButton PrimaryButton(int left,int width,Action action) {
        var button=ButtonAt(footer,left,15,width,38,action);
        Emphasize(button);
        return button;
    }
    void Emphasize(QuietButton button) {
        button.FlatAppearance.BorderColor=Ink;
        button.BackColor=Ink; button.ForeColor=Color.White; button.FlatAppearance.MouseOverBackColor=Color.FromArgb(53,72,105);button.FlatAppearance.MouseDownBackColor=Color.FromArgb(78,100,139);
        button.EnabledChanged+=(s,e)=>{
            button.BackColor=button.Enabled?Ink:Color.FromArgb(185,199,218);
            button.FlatAppearance.BorderColor=button.Enabled?Ink:Color.FromArgb(185,199,218);
        };
    }
    Label LabelAt(Control parent,string text,int x,int y,int w,int h,bool bold=false) {
        var l=new AlignedLabel{Text=text,Bounds=new Rectangle(x,y,w,h),ForeColor=Ink,Font=new Font(Font.FontFamily,10,bold?FontStyle.Bold:FontStyle.Regular)};parent.Controls.Add(l);return l;
    }
    CheckBox CheckAt(string text,int y,bool value) {
        var c=new CheckBox{Text=text,Bounds=new Rectangle(4,y,700,36),Checked=value,AutoSize=false};body.Controls.Add(c);return c;
    }
    void SavePage() {
        if(previous!=null){if(page==1&&agreement!=null)accepted=agreement.Checked;return;}
        if(page==0&&all!=null)allUsers=all.Checked;
        if(page==1&&agreement!=null)accepted=agreement.Checked;
        if(page==2&&folder!=null)destination=folder.Text.Trim();
        if(page==2&&cable!=null){installCable=cable.Checked;aliasCable=rename.Checked;desktopShortcut=desktop.Checked;}
    }
    string ResultTitle() {
        if(diagnostic.Length>0) {
            if(UpdateMode)return T(installed?"updateWarning":"updateError");
            return T(installed?"warning":"error");
        }
        if(cancelRequested)return T(UpdateMode?"updateCancelled":"cancelled");
        return T(UpdateMode&&installed?"updated":"done");
    }
    void Render() {
        SuspendLayout(); changing=true;
#if ONLINE_SETUP
        // Footer buttons outlive the body. A retry belongs only to the failed transfer.
        if(onlineRetry!=null){onlineRetry.Dispose();onlineRetry=null;}
#endif
        Font=new Font(SetupText.FontFor(lang),10);
        heading.Font=new Font(Font.FontFamily,19,FontStyle.Bold);
        footerStatus.Font=new Font(Font.FontFamily,9);
        hints.RemoveAll();
        while(body.Controls.Count>0)body.Controls[0].Dispose();
        body.Bounds=new Rectangle(32,132,736,352-CompactBy);body.Visible=true;logo.Bounds=new Rectangle(700,20,64,70);
        heading.Bounds=new Rectangle(32,28,642,36);subheading.Visible=true;subheading.Text="";
        Text=Product+" v.4.0 — "+T(UpdateMode?"update":"setup");
        back.Text=T("back");next.Text=T(page==2?(UpdateMode?"update":"install"):page==6?"finish":"next");cancel.Text=T("cancel");
        next.Left=page==6?cancel.Left:532;
        back.Visible=page>0&&page<=2;next.Visible=page!=5;cancel.Visible=page!=6;next.Enabled=true;
        footerStatus.Text=page<=2?(page+1)+" / 3":"";
        if(page==0) {
            heading.Visible=false;subheading.Visible=false;
            body.Bounds=UpdateMode?new Rectangle(300,78,468,210):new Rectangle(300,Spaced(18,76),468,Spaced(278,310));
            logo.Bounds=new Rectangle(50,footer.Top/2-135,208,270);
            LabelAt(body,"Blackwhale RVCv2",0,4,450,42,true).Font=new Font(Font.FontFamily,22,FontStyle.Bold);
            LabelAt(body,UpdateMode?(RepairMode?T("recovery"):previous.SourceVersion+"  →  4.0")+"    ·    "+T(allUsers?"all":"user"):"Client v.4.0",0,47,450,30).ForeColor=Muted;
            LabelAt(body,T("language"),0,UpdateMode?106:Spaced(88,106),440,30);
            languages=new ComboBox{Bounds=new Rectangle(0,UpdateMode?143:Spaced(120,143),410,35),DropDownStyle=ComboBoxStyle.DropDownList,IntegralHeight=true,Font=new Font(Font.FontFamily,11)};
            foreach(string name in SetupText.Names)languages.Items.Add(name);
            languages.SelectedIndex=lang;languages.SelectedIndexChanged+=(s,e)=>{if(!changing){SavePage();lang=languages.SelectedIndex;Render();}};body.Controls.Add(languages);
            languages.AccessibleName=T("language");
            if(Blocked){
                LabelAt(body,T(previous.Problem),0,Spaced(168,204),448,102,true);
                next.Enabled=false;footerStatus.Text="";
            }else if(!UpdateMode){
                LabelAt(body,T("scope"),0,Spaced(180,214),440,30,true);
                current=new RadioButton{Text=T("user"),Bounds=new Rectangle(0,Spaced(214,254),190,32),Checked=!allUsers};
                all=new RadioButton{Text=T("all"),Bounds=new Rectangle(205,Spaced(214,254),230,32),Checked=allUsers};
                body.Controls.Add(current);body.Controls.Add(all);
                Explain(current,"userTip"); Explain(all,"scopeTip");
                all.CheckedChanged+=(s,e)=>{
                    if(changing)return;
                    allUsers=all.Checked;destination=DefaultPath(allUsers);
                };
            }
        } else {
            heading.Visible=true;
            heading.Text=T(page==1?"license":page==2?"options":page==5?"working":"done");
            if(UpdateMode) {
                if(page==2)heading.Text=T(RepairMode?"recovery":"updateTitle");
                if(page==5)heading.Text=T("updating");
            }
            if(page==1) {
                subheading.Visible=false;body.Bounds=new Rectangle(32,104,736,380-CompactBy);
                // The native text-box scrollbar can paint outside its own border.
                // A separate enclosing frame contains both the text and scrollbar.
                var licenseFrame=new Panel{Name="licenseFrame",Bounds=new Rectangle(0,0,736,316-CompactBy),BorderStyle=BorderStyle.FixedSingle,Padding=new Padding(6,5,2,5),BackColor=Color.FromArgb(248,250,253)};
                var license=new TextBox{Multiline=true,ReadOnly=true,ScrollBars=ScrollBars.Vertical,Dock=DockStyle.Fill,BackColor=licenseFrame.BackColor,Font=new Font(Font.FontFamily,9),BorderStyle=BorderStyle.None};
                using(var reader=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("license.txt"),Encoding.UTF8))license.Text=reader.ReadToEnd().Replace("\r\n","\n").Replace("\n","\r\n");
                licenseFrame.Controls.Add(license);body.Controls.Add(licenseFrame);agreement=CheckAt(T("agree"),336-CompactBy,accepted);
                agreement.Width=agreement.GetPreferredSize(Size.Empty).Width;
                agreement.Left=body.ClientSize.Width-agreement.Width;
                agreement.CheckedChanged+=(s,e)=>next.Enabled=agreement.Checked;next.Enabled=accepted;
            } else if(page==2&&UpdateMode) {
                subheading.Text=String.Format(T("detected"),previous.SourceVersion)+"   ·   "+T(allUsers?"all":"user");
                if(!RepairMode)body.Bounds=new Rectangle(32,178,736,100);
                LabelAt(body,T("location"),0,6,736,30,true);
                folder=new TextBox{Text=destination,ReadOnly=true,Bounds=new Rectangle(0,42,736,34),Font=new Font(Font.FontFamily,11)};body.Controls.Add(folder);
                folder.AccessibleName=T("location");Explain(folder,"lockedPath");
                if(RepairMode)LabelAt(body,T("recoverHint"),0,Math.Min(104,body.Height-76),736,76);
            } else if(page==2) {
                // Three decisions on one page. Keep the path close to Install.
                subheading.Visible=false;
                heading.Top=Spaced(14,28);
                int optionsTop=Spaced(70,108);
                int logoSize=Spaced(48,64);
                logo.Bounds=new Rectangle(764-logoSize,Spaced(10,20),logoSize,Spaced(52,70));
                body.Bounds=new Rectangle(32,optionsTop,736,footer.Top-optionsTop-Spaced(8,18));
                cable=CheckAt(T("cable"),0,installCable);
                cable.Height=Spaced(30,36);
                cableNotice=new LinkLabel{Text=T("cableNotice"),Bounds=new Rectangle(28,Spaced(30,38),708,46),Font=new Font(Font.FontFamily,9),ForeColor=Muted,LinkColor=Ink,ActiveLinkColor=Ink,LinkBehavior=LinkBehavior.HoverUnderline,UseMnemonic=false,Visible=cable.Checked};
                cableNotice.Links.Clear();cableNotice.Links.Add(cableNotice.Text.IndexOf(CableWebsite,StringComparison.Ordinal),CableWebsite.Length,CableWebsite);
                cableNotice.LinkClicked+=(s,e)=>{try{Process.Start(new ProcessStartInfo(CableWebsite){UseShellExecute=true});}catch(Exception){ShowNotice(T("linkError")+"\r\n"+CableWebsite);}};
                body.Controls.Add(cableNotice);
                rename=CheckAt(T("rename"),0,aliasCable);
                desktop=CheckAt(T("desktop"),0,desktopShortcut);
                rename.Height=desktop.Height=cable.Height;
                Action positionOptions=()=>{
                    rename.Top=cable.Checked?Spaced(76,94):Spaced(39,48);
                    desktop.Top=cable.Checked?Spaced(110,146):Spaced(86,110);
                };
                positionOptions();
                Explain(cable,"cableTip"); Explain(rename,"aliasTip");
                var optionDivider=new Panel{Name="optionDivider",Bounds=new Rectangle(0,Spaced(149,204),736,1),BackColor=Border};body.Controls.Add(optionDivider);
                cable.CheckedChanged+=(s,e)=>{
                    // Never leave a machine-wide rename selected by default after opting out.
                    // Existing cable users may still request the rename independently.
                    if(!cable.Checked)rename.Checked=false;
                    cableNotice.Visible=cable.Checked;
                    positionOptions();
                };
                LabelAt(body,T("location"),0,Spaced(158,228),736,28,true);
                folder=new TextBox{Text=destination,Bounds=new Rectangle(0,Spaced(198,266),590,32),Font=new Font(Font.FontFamily,11)};body.Controls.Add(folder);
                folder.AccessibleName=T("location");
                var browse=ButtonAt(body,608,Spaced(192,260),128,38,()=>{using(var d=new FolderBrowserDialog()){d.SelectedPath=folder.Text;d.Description=T("location");if(d.ShowDialog(this)==DialogResult.OK){try{folder.Text=ProductDestination(d.SelectedPath);}catch(Exception){ShowNotice(T("pathError"));}}}});browse.Text=T("browse");
            } else if(page==5) {
                int barTop=(body.Height-112)/2;
                progress=new ProgressBar{Bounds=new Rectangle(0,barTop,736,22),Maximum=1000};body.Controls.Add(progress);
                progressText=LabelAt(body,T("extract"),0,barTop+48,736,64);progressText.ForeColor=Muted;
            } else {
                heading.Text=ResultTitle();
#if ONLINE_SETUP
                if(onlineInterrupted && cancelRequested && diagnostic.Length==0)
                    subheading.Text=OnlineSetup.L("stopped",lang);
#endif
                if(restart)subheading.Text=restartNotice??T("reboot");
                if(diagnostic.Length>0) {
                    var details=new TextBox{Multiline=true,ReadOnly=true,ScrollBars=ScrollBars.Vertical,
                        Bounds=new Rectangle(0,0,736,Math.Min(236,body.Height)),Text=diagnostic,
                        BackColor=Color.FromArgb(248,250,253),ForeColor=Ink,AccessibleName=heading.Text};
                    body.Controls.Add(details);
                }
                else if(installed&&!cancelRequested&&!restart){
                    int center=footer.Top/2;
                    logo.Bounds=new Rectangle(50,center-135,208,270);
                    heading.Bounds=new Rectangle(300,center-52,468,44);
                    subheading.Visible=false;
                    body.Bounds=new Rectangle(296,center+8,472,60);
                    launch=CheckAt(T("open"),0,true);launch.Width=body.Width-launch.Left;
                }
            }
        }
        changing=false;ResumeLayout(true);
        // Render replaces the body controls. Restore keyboard focus inside the
        // page instead of leaving it on Cancel or a repurposed Install button.
        if(page==0)ActiveControl=languages;
        else if(page==1)ActiveControl=agreement;
        else if(page==2) {
            ActiveControl=UpdateMode?(Control)folder:cable;
            if(UpdateMode)folder.Select(0,0); // Keep the read-only path focusable for copying.
        }
    }
    void Navigate(int direction) {
        if(Blocked)return;
        if(page==6){
            if(launch!=null&&launch.Checked){
                try{Process.Start(new ProcessStartInfo(Path.Combine(destination,"BlackwhaleRVC.exe")){WorkingDirectory=destination,UseShellExecute=true});}
                catch(Exception){ShowNotice(T("openError"));return;}
            }
            allowClose=true;Close();return;
        }
        SavePage();if(direction>0&&page==1&&!accepted)return;
        if(direction>0&&page==2){try{
            try{destination=SetupAdmin.Destination(destination);}catch(ArgumentException){throw new SetupNotice(T("pathError"));}
            if(!InstalledClient.Unchanged(previous,InstalledClient.Detect()))throw new SetupNotice(T("wrongVersion"));
#if SINGLE_SLICE && !ONLINE_SETUP
            ValidateSlice(Application.ExecutablePath,T);
#endif
            CheckPendingAudio();
            if(!ResumeOnly)SetupSpaceException.Require(Path.GetPathRoot(destination),RequiredSpace,T);
        }catch(Exception ex){ShowNotice(FailureText(ex));return;}}
        if(direction>0&&page==2){StartInstall();return;}
        page+=direction;Render();
    }
    Form CreateCancelDialog() {
        var dialog=new Form{Text=T("cancelTitle"),ClientSize=new Size(580,242),StartPosition=FormStartPosition.CenterParent,FormBorderStyle=FormBorderStyle.FixedDialog,MaximizeBox=false,MinimizeBox=false,ShowInTaskbar=false,Font=Font,BackColor=Color.White,Icon=Icon};
        UseMatchingCaption(dialog);
        dialog.Controls.Add(new PictureBox{Image=sadCharacter,SizeMode=PictureBoxSizeMode.Zoom,Bounds=new Rectangle(24,18,156,156)});
        LabelAt(dialog,T(UpdateMode?"cancelUpdate":"cancelQuestion"),204,82,352,60,true);
        var buttons=new Panel{Bounds=new Rectangle(0,190,580,52),BackColor=Color.FromArgb(247,249,252)};dialog.Controls.Add(buttons);
        var yes=ButtonAt(buttons,168,8,196,36,()=>dialog.DialogResult=DialogResult.Yes);
        yes.Text=T(UpdateMode?"stopUpdate":"stopSetup");
        var no=ButtonAt(buttons,376,8,180,36,()=>dialog.DialogResult=DialogResult.No);
        no.Text=T("returnToSetup");Emphasize(no);
        dialog.CancelButton=no;
        dialog.ActiveControl=no;
        return dialog;
    }
    bool AskCancel() {
        using(var dialog=CreateCancelDialog())return dialog.ShowDialog(this)==DialogResult.Yes;
    }
    void ShowNotice(string message) {
        using(var dialog=new Form{Text=Product,ClientSize=new Size(540,240),StartPosition=FormStartPosition.CenterParent,FormBorderStyle=FormBorderStyle.FixedDialog,MaximizeBox=false,MinimizeBox=false,ShowInTaskbar=false,Font=Font,BackColor=Color.White}){
            UseMatchingCaption(dialog);
            LabelAt(dialog,message,24,24,492,140);var b=ButtonAt(dialog,400,180,116,38,()=>dialog.Close());b.Text=T("finish");dialog.ShowDialog(this);
        }
    }
    void RequestCancel() {
        if(postInstall)return;
        // ShowDialog pumps messages. The engine may finish or close the
        // cancellation window while this dialog is open.
#if ONLINE_SETUP
        if(onlinePrompt||cancelRequested)return;
        onlinePrompt=true;
        try {if(!AskCancel()||postInstall||finished)return;} finally {onlinePrompt=false;}
#else
        if(cancelRequested||!AskCancel()||postInstall||finished)return;
#endif
        if(!busy){allowClose=true;Close();return;}
#if ONLINE_SETUP
        if(onlineCancel!=null)onlineCancel.Cancel();
#endif
        cancelRequested=true;if(cancellation!=null)cancellation.Set();cancel.Enabled=false;if(progressText!=null)progressText.Text=T("cancelling");
    }
    void SetStatus(string key,int value) { if(IsDisposed||!IsHandleCreated)return;BeginInvoke((Action)(()=>{if(!cancelRequested)progressText.Text=T(key);progress.Value=Math.Max(0,Math.Min(1000,value));})); }
    protected override void WndProc(ref Message m) {
        if(m.Msg==0x802A&&progress!=null&&busy&&UpdateMode){
            postInstall=true;cancel.Enabled=false;progressText.Text=T("finalizing");
        }
        if(m.Msg==0x8029 && progress!=null && busy){long total=m.LParam.ToInt64();if(total>0)progress.Value=Math.Max(180,Math.Min(900,180+(int)(720.0*m.WParam.ToInt64()/total)));}
        base.WndProc(ref m);
    }
    static string Quote(string s){return SetupAdmin.Quote(s);}
#if ONLINE_SETUP
    QuietButton onlineRetry;
    bool onlinePrompt,onlineInterrupted;
    CancellationTokenSource onlineCancel;
    void OnlineRetry() {
        if(busy||finished||cancelRequested||page!=5)return;
        StartInstall();
    }
    async Task<bool> PrepareOnline() {
        page=5;
        Render();
        progressText.Text=OnlineSetup.L("prepare",lang);
        var current=new CancellationTokenSource();
        onlineCancel=current;
        var clock=Stopwatch.StartNew();
        long last=-500;
        Exception error=null;
        try {
          try {
            await Task.Run(()=>OnlineSetup.Prepare(destination,allUsers,ResumeOnly,lang,(text,done)=>{
                long now=clock.ElapsedMilliseconds;
                if(now-last<140 && done<SetupPayloadInfo.SliceBytes)return;
                last=now;
                BeginInvoke((Action)(()=>{
                    if(onlineCancel!=current||cancelRequested||progress==null||progress.IsDisposed)return;
                    int value=(int)(1000L*done/SetupPayloadInfo.SliceBytes);
                    progress.Value=Math.Max(0,Math.Min(1000,value));
                    progressText.Text=text+"    "+(value/10)+"%";
                    footerStatus.Text=OnlineSetup.FormatSize(done)+" / "+OnlineSetup.Size();
                }));
            },current.Token));
            // A modal cancellation prompt pumps UI messages. Never start or elevate behind it.
            while(onlinePrompt)await Task.Delay(75);
            current.Token.ThrowIfCancellationRequested();
            if(!InstalledClient.Unchanged(previous,InstalledClient.Detect()))throw new SetupNotice(T("wrongVersion"));
            CheckPendingAudio();
            try {using(var running=Mutex.OpenExisting("BlackwhaleRVCv2Client"))throw new SetupNotice(T("running"));}
            catch(WaitHandleCannotBeOpenedException){}
            catch(UnauthorizedAccessException){throw new SetupNotice(T("running"));}
            progress.Value=1000;
            progressText.Text=OnlineSetup.L("cached",lang);
            footerStatus.Text="";
            return true;
          } catch(Exception ex) {error=ex;}
            while(onlinePrompt)await Task.Delay(75);
            OnlineSetup.Release(false);
            busy=false;
            if(cancelRequested||current.IsCancellationRequested||error is OperationCanceledException) {
                onlineInterrupted=true;finished=true;cancelRequested=true;page=6;Render();return false;
            }
            // The catalog is embedded in this executable. Retrying the same
            // setup cannot replace it. Show only the localized recovery action.
            var download=error as Blackwhale.DownloadError;
            if(download!=null&&download.IsInvalidCatalog) {
                diagnostic=FailureText(download);
                finished=true;page=6;Render();return false;
            }
            heading.Text=OnlineSetup.L("paused",lang);
            bool shortfall=error is SetupSpaceException;
            subheading.Text=shortfall?"":OnlineSetup.L("recover",lang);
            cancel.Enabled=true;
            // On a retriable failure only the reason and the next action are useful.
            // PrepareOnline builds a fresh progress control when the user retries.
            progress.Visible=false;
            progressText.Text=FailureText(error);
            progressText.ForeColor=Ink;
            progressText.SetBounds(18,Math.Max(8,(body.Height-100)/2),body.ClientSize.Width-36,88);
            body.Controls.Add(new Panel{Bounds=new Rectangle(0,progressText.Top,3,48),BackColor=Border});
            progressText.AccessibleName=progressText.Text;
            onlineRetry=PrimaryButton(cancel.Left-192,180,OnlineRetry);
            onlineRetry.TabIndex=next.TabIndex;
            onlineRetry.Name="onlineRetry";
            onlineRetry.Text=OnlineSetup.L("retry",lang);
            onlineRetry.Focus();
            return false;
        } finally {
            onlineCancel=null;
            current.Dispose();
        }
    }
    int ReadWorkerResult(string command) {
        if(command!="prepare")return adminReader.ReadInt32();
        try {return OnlineSetup.ReadResponse(adminReader,adminWriter);}
        catch {DisposeTransport(adminPipe);throw;}
    }
#endif

    async void StartInstall() {
#if PREVIEW
        ShowNotice("PREVIEW — installation and audio changes are disabled.");return;
#else
        try {using(var mutex=Mutex.OpenExisting("BlackwhaleRVCv2Client")){ShowNotice(T("running"));return;}} catch(WaitHandleCannotBeOpenedException){}
        catch(UnauthorizedAccessException){ShowNotice(T("running"));return;}
        // Online transfers stay in the original user session. Approval is
        // requested only after the data is ready, before protected operations.
        if(busy)return;
        busy=true;back.Enabled=false;next.Enabled=false;
#if ONLINE_SETUP
        if(!await PrepareOnline())return;
#endif
        if(allUsers||installCable||aliasCable)footerStatus.Text=T("approval");
        try { await Task.Run((Action)Install); }
        catch(OperationCanceledException){cancelRequested=true;}
        catch(Exception ex){diagnostic=FailureDetails(ex);}
        finally {
            busy=false;postInstall=false;finished=true;StopAdmin();if(engine!=null)engine.Dispose();if(cancellation!=null)cancellation.Dispose();
#if ONLINE_SETUP
            OnlineSetup.Release(installed);
#endif
            // Only our unique, verified extraction directory is disposable.
            if(session!=null&&Path.GetFileName(session).StartsWith("Blackwhale-Setup-"))try{Directory.Delete(session,true);}catch(IOException){}catch(UnauthorizedAccessException){}
            page=6;Render();
        }
#endif
    }
    void Install() {
        session=Path.Combine(Path.GetTempPath(),"Blackwhale-Setup-"+Guid.NewGuid().ToString("N"));
        var security=new DirectorySecurity();security.SetAccessRuleProtection(true,false);
        foreach(var sid in new[]{WindowsIdentity.GetCurrent().User,new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid,null),new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null)})
            security.AddAccessRule(new FileSystemAccessRule(sid,FileSystemRights.FullControl,InheritanceFlags.ContainerInherit|InheritanceFlags.ObjectInherit,PropagationFlags.None,AccessControlType.Allow));
        Directory.CreateDirectory(session,security);
        string payload=Path.Combine(session,"engine.exe");
#if SINGLE_SLICE
        payload=Path.Combine(session,"Blackwhale-RVCv2-Client-4.0-Setup.exe");
#endif
        string eventName="Global\\BlackwhaleSetupCancel-"+Guid.NewGuid().ToString("N");
        var eventSecurity=new EventWaitHandleSecurity();
        eventSecurity.AddAccessRule(new EventWaitHandleAccessRule(WindowsIdentity.GetCurrent().User,EventWaitHandleRights.FullControl,AccessControlType.Allow));
        eventSecurity.AddAccessRule(new EventWaitHandleAccessRule(new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid,null),EventWaitHandleRights.Synchronize,AccessControlType.Allow));
        bool created;cancellation=new EventWaitHandle(false,EventResetMode.ManualReset,eventName,out created,eventSecurity);
        if(cancelRequested){cancellation.Set();throw new OperationCanceledException();}
        string hwnd=Invoke((Func<string>)(()=>unchecked((uint)Handle.ToInt64()).ToString(CultureInfo.InvariantCulture))) as string;
        // Approval happens before copying/verifying the multi-GB engine.
        if(allUsers||installCable||aliasCable)StartAdmin(eventName,hwnd);
        if(cancelRequested)throw new OperationCanceledException();
        Invoke((Action)(()=>{page=5;Render();}));
        if(allUsers)AdminCall("prepare","");
        else ExtractEngine(payload);
        if(cancelRequested)throw new OperationCanceledException();
        if(!InstalledClient.Unchanged(previous,InstalledClient.Detect()))throw new SetupNotice(T("wrongVersion"));
        CheckPendingAudio();
        string engineLog=Path.Combine(session,"engine.log");
        string args="/VERYSILENT /SUPPRESSMSGBOXES /SP- /NORESTART /RESTARTEXITCODE=3010 /MANAGED=1 /BWUPDATE="+(UpdateMode?"1":"0")+" /BWRESUME="+(ResumeOnly?"1":"0")+" /LANG="+SetupAdmin.EngineLanguage(SetupText.Codes[lang])+" /CLIENTLANG="+SetupText.Codes[lang]+" /CANCELEVENT="+eventName+" /PROGRESSHWND="+hwnd+" /PROGRESSPID="+Process.GetCurrentProcess().Id.ToString(CultureInfo.InvariantCulture)+" /LOG="+Quote(engineLog)+
            " /DIR="+Quote(destination)+" /TASKS="+Quote(desktopShortcut?"desktopicon":"")+(allUsers?" /ALLUSERS":" /CURRENTUSER");
        SetStatus(UpdateMode?"updateFiles":"files",180);
#if SINGLE_SLICE
        using(var lockedSlice=allUsers?null:new FileStream(SlicePath(payload),FileMode.Open,FileAccess.Read,FileShare.Read))
#endif
        using(var locked=allUsers?null:new FileStream(payload,FileMode.Open,FileAccess.Read,FileShare.Read)) {
            int exitCode;
            if(allUsers){
                exitCode=AdminCall("engine","");
                // Never trust a pre-existing or partial copy as recovery evidence.
                if(!adminLogComplete)engineLog=null;
            }
            else{
                var start=new ProcessStartInfo(payload,args){WorkingDirectory=session,UseShellExecute=false,CreateNoWindow=true,WindowStyle=ProcessWindowStyle.Hidden};
                engine=Process.Start(start);engine.WaitForExit();exitCode=engine.ExitCode;
            }
            string logDir=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"NewRVCv2 Realtime Client","logs");
            string savedLog=Path.Combine(logDir,"installer-"+DateTime.Now.ToString("yyyyMMdd-HHmmss")+".log");
            try{
                Directory.CreateDirectory(logDir);
                if(File.Exists(engineLog))File.Copy(engineLog,savedLog,true);else savedLog="";
            }catch(IOException){savedLog="";}catch(UnauthorizedAccessException){savedLog="";}
            if(ResumeOnly){
                // PrepareToInstall deliberately returns a non-empty result (7).
                // No normal file copy, shortcuts or registration can follow.
                if(exitCode!=7||!EngineReported(engineLog,"BW-RESUME-OK")||
                   !InstalledClient.CleanupFinished(destination))
                    throw new SetupNotice(T("updateFailure")+"\r\n"+T("recoverHint")+"\r\n"+savedLog);
            }
            else if(exitCode==33)throw new SetupNotice(T(UpdateMode?"removalIncomplete":"removalFresh")+"\r\n"+savedLog);
            else if(UpdateMode&&exitCode==32)diagnostic=T("cleanup")+"\r\n"+savedLog;
            else if(exitCode!=0&&exitCode!=3010){
                if(cancelRequested&&exitCode!=31&&(!UpdateMode||EngineReported(engineLog,"BW-ROLLBACK-OK")))
                    throw new OperationCanceledException();
                throw new SetupNotice((UpdateMode?T("updateFailure")+"\r\n"+T("recoverHint"):T("occupied"))+" ("+exitCode+")\r\n"+savedLog);
            }
            if(!InstalledClient.RemovalRegistered(destination,allUsers))
                throw new SetupNotice(T(UpdateMode?"removalIncomplete":"removalFresh")+"\r\n"+savedLog);
            restart=exitCode==3010;
        }
        // Commit completed: cancellation must no longer promise to undo files.
        installed=true;postInstall=true;cancelRequested=false;BeginInvoke((Action)(()=>cancel.Enabled=false));
        if(UpdateMode){SetStatus("updated",1000);return;}
        SetStatus("preferences",930);
        string data=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"NewRVCv2 Realtime Client");
        Directory.CreateDirectory(Path.Combine(data,"logs"));
        string report=Path.Combine(data,"logs","installer-preferences.json");
        int code=RunHelper("setup_preferences.py","--language "+SetupText.Codes[lang]+" --report "+Quote(report));
        if(code!=0)diagnostic=T("restartApp")+"\r\n"+T("details")+": "+report;
        if(installCable||aliasCable) {try{ConfigureAudio(data);}catch(Exception ex){
            string log=Path.Combine(data,"logs","installer-audio-errors.log");
            File.AppendAllText(log,DateTime.Now.ToString("o")+"\r\n"+ex.ToString()+"\r\n",Encoding.UTF8);
            var failure=ex as AudioSetupFailure;
            string reason=failure!=null?failure.Code:ex is UnauthorizedAccessException?"access_denied":ex is TimeoutException?"timeout":"failed";
            AddAudioWarning(reason,log);
        }}
        SetStatus("done",1000);
    }
    void AddAudioWarning(string reason,string log) {
        // The localized not_ready action already includes the Windows restart.
        bool moveToHeader=restart&&reason=="not_ready";
        if(moveToHeader)restartNotice=AudioSetupText.Message(reason,lang);
        diagnostic+=(diagnostic.Length>0?"\r\n":"")+T("audioWarning")+"\r\n"+
            (moveToHeader?AudioSetupText.Log(lang,log):AudioSetupText.Format(reason,lang,log));
    }
    int RunHelper(string script,string args) {
        var start=new ProcessStartInfo(Path.Combine(destination,"BlackwhaleRVC.exe"),"-B "+Quote(Path.Combine(destination,"tools",script))+" "+args){WorkingDirectory=destination,UseShellExecute=false,CreateNoWindow=true,RedirectStandardError=true,RedirectStandardOutput=true};
        bool relay=script=="cable_setup.py"&&args.StartsWith("alias ");
        if(relay){if(adminWriter==null)throw new Exception("Audio setup was not approved at installation start");start.EnvironmentVariables["BLACKWHALE_SETUP_APPROVAL_DIR"]=session;}
        using(var p=Process.Start(start)){
            var stderr=p.StandardError.ReadToEndAsync();var stdout=p.StandardOutput.ReadToEndAsync();
            while(!p.WaitForExit(50))if(relay)RelayAudioRequests();
            string errors=stderr.Result;string output=stdout.Result;
            if(p.ExitCode!=0||errors.Length>0){string logs=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"NewRVCv2 Realtime Client","logs");Directory.CreateDirectory(logs);File.AppendAllText(Path.Combine(logs,"installer-helper-errors.log"),DateTime.Now.ToString("o")+" "+script+" "+args+" exit="+p.ExitCode+"\r\n"+errors+output+"\r\n");}
            return p.ExitCode;
        }
    }
    [DllImport("kernel32.dll",SetLastError=true)]static extern bool GetNamedPipeClientProcessId(IntPtr pipe,out uint pid);
    void StartAdmin(string cancelEvent,string hwnd){
        // Elevate the same signed image. Never unpack a new executable into the
        // user's temporary area for a privileged launch.
        string worker=Assembly.GetExecutingAssembly().Location;
        string pipeName="BlackwhaleSetup-"+Guid.NewGuid().ToString("N"),token=Guid.NewGuid().ToString("N");
        var security=new PipeSecurity();security.SetAccessRuleProtection(true,false);
        security.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.NetworkSid,null),PipeAccessRights.FullControl,AccessControlType.Deny));
        foreach(var sid in new[]{WindowsIdentity.GetCurrent().User,new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid,null),new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null)})security.AddAccessRule(new PipeAccessRule(sid,PipeAccessRights.FullControl,AccessControlType.Allow));
        adminPipe=new NamedPipeServerStream(pipeName,PipeDirection.InOut,1,PipeTransmissionMode.Byte,PipeOptions.Asynchronous,4096,4096,security);
        string args="--approved-worker "+pipeName+" "+Process.GetCurrentProcess().Id.ToString(CultureInfo.InvariantCulture)+" "+token;
        try{
            using(File.OpenRead(worker)){
                adminWorker=Process.Start(new ProcessStartInfo(worker,args){
                    Verb="runas",UseShellExecute=true,WindowStyle=ProcessWindowStyle.Hidden,WorkingDirectory=Environment.SystemDirectory
                });
            }
        }
        catch(Win32Exception ex){if(ex.NativeErrorCode==1223)throw new OperationCanceledException();throw;}
        var pending=adminPipe.BeginWaitForConnection(null,null);var clock=Stopwatch.StartNew();
        while(!pending.AsyncWaitHandle.WaitOne(100)){if(adminWorker.HasExited||clock.Elapsed.TotalSeconds>35)throw new SetupNotice(T("workerError"),new Exception("Approved setup worker failed to connect"));}
        adminPipe.EndWaitForConnection(pending);pending.AsyncWaitHandle.Close();uint pid;
        if(!GetNamedPipeClientProcessId(adminPipe.SafePipeHandle.DangerousGetHandle(),out pid)||pid!=adminWorker.Id)throw new SetupNotice(T("workerError"),new Exception("Unexpected setup worker"));
        adminReader=new BinaryReader(adminPipe,Encoding.UTF8,true);adminWriter=new BinaryWriter(adminPipe,Encoding.UTF8,true);
        if(adminReader.ReadString()!=token)throw new SetupNotice(T("workerError"),new Exception("Invalid setup handshake"));
        AdminCall("configure",json.Serialize(new{destination=destination,machine=allUsers,update=UpdateMode,resume=ResumeOnly,cable=installCable,alias=aliasCable,desktop=desktopShortcut,language=SetupText.Codes[lang],cancelEvent=cancelEvent,hwnd=hwnd}));
    }
    int AdminCall(string command,string payload){
        if(adminWorker==null||adminWorker.HasExited)throw new SetupNotice(T("workerError"),new Exception("Approved setup worker is no longer available"));
        adminWriter.Write(command);adminWriter.Write(payload);adminWriter.Flush();
#if ONLINE_SETUP
        int code=ReadWorkerResult(command);
#else
        int code=adminReader.ReadInt32();
#endif
        while(command=="prepare"&&code==SetupAdmin.ExtractProgress){
            SetStatus("extract",adminReader.ReadInt32());
#if ONLINE_SETUP
            code=ReadWorkerResult(command);
#else
            code=adminReader.ReadInt32();
#endif
        }
        string error=adminReader.ReadString();
        if(error.StartsWith(SetupNotice.Marker,StringComparison.Ordinal))
            throw new SetupNotice(error.Substring(SetupNotice.Marker.Length));
        if(error.Length>0)throw new SetupNotice(T("workerError"),new Exception(error));
        if(command=="prepare"&&code==SetupAdmin.ExtractCancelled)throw new OperationCanceledException();
        if(command=="engine")adminLogComplete=ReceiveEngineLog();
        return code;
    }
    bool adminLogComplete;
    bool ReceiveEngineLog(){
        try{
            return DrainEngineLog(adminReader,()=>new FileStream(Path.Combine(session,"engine.log"),
                FileMode.CreateNew,FileAccess.Write,FileShare.None));
        }catch{
            // A malformed or incomplete frame must stop this session immediately.
            DisposeTransport(adminPipe);
            throw;
        }
    }
    // A diagnostic copy can fail after the engine committed. Drain the whole
    // frame so the next audio request or quit still sees the right response.
    // Read errors are transport failures and must propagate to the caller.
    static bool DrainEngineLog(BinaryReader reader,Func<Stream> openOutput){
        long left=reader.ReadInt64();
        if(left<0)throw new InvalidDataException("Invalid installer log length");
        if(left==0)return false;
        Stream output=null;
        bool complete=true;
        try{
            try{output=openOutput();}
            catch(IOException){complete=false;}
            catch(UnauthorizedAccessException){complete=false;}
            catch(System.Security.SecurityException){complete=false;}
            byte[] buffer=new byte[65536];
            while(left>0){
                int count=reader.Read(buffer,0,(int)Math.Min(left,buffer.Length));
                if(count<=0)throw new EndOfStreamException();
                left-=count;
                if(!complete)continue;
                try{output.Write(buffer,0,count);}
                catch(IOException){complete=false;}
                catch(UnauthorizedAccessException){complete=false;}
                catch(System.Security.SecurityException){complete=false;}
            }
        }finally{
            if(output!=null){
                try{output.Dispose();}
                catch(IOException){complete=false;}
                catch(UnauthorizedAccessException){complete=false;}
                catch(System.Security.SecurityException){complete=false;}
            }
        }
        return complete;
    }
    void RelayAudioRequests(){
        foreach(string request in Directory.GetFiles(session,"audio-admin-*.json")){
            if(request.EndsWith(".result.json",StringComparison.OrdinalIgnoreCase))continue;
            string result=Path.ChangeExtension(request,".result.json");if(File.Exists(result))continue;
            string response;
            try{if(new FileInfo(request).Length>65536)throw new Exception("Audio request is too large");AdminCall("rename",File.ReadAllText(request,Encoding.UTF8));response=json.Serialize(new{status="ok"});}
            catch(Exception ex){response=json.Serialize(new{status="error",error=ex.ToString()});}
            File.WriteAllText(result+".pending",response,new UTF8Encoding(false));File.Move(result+".pending",result);
        }
    }
    static void DisposeTransport(IDisposable resource){
        if(resource==null)return;
        try{resource.Dispose();}
        catch(IOException){}catch(ObjectDisposedException){}
    }
    void StopAdmin(){
        try{if(adminWriter!=null&&adminWorker!=null&&adminPipe.IsConnected&&!adminWorker.HasExited)AdminCall("quit","");}catch{}
        // BinaryWriter flushes on disposal, even if a broken pipe was closed
        // already. Release the remaining resources and always return to the UI.
        DisposeTransport(adminReader);
        DisposeTransport(adminWriter);
        DisposeTransport(adminPipe);
        if(adminWorker!=null){
            try{adminWorker.WaitForExit(5000);}
            catch(InvalidOperationException){}catch(Win32Exception){}
            finally{DisposeTransport(adminWorker);}
        }
    }
    static bool EngineReported(string path,string marker){
        if(!File.Exists(path))return false;
        return File.ReadLines(path,Encoding.UTF8).Any(line=>line.EndsWith("   "+marker,StringComparison.Ordinal));
    }
    static string ReadReport(string path) {return File.Exists(path)?File.ReadAllText(path,Encoding.UTF8):path;}
    static AudioSetupFailure AudioReportFailure(string path) {
        return new AudioSetupFailure(AudioSetupText.CodeFromReport(path),ReadReport(path));
    }
    void ConfigureAudio(string data) {
        string report=Path.Combine(data,"logs","audio-setup.json"),defaults=Path.Combine(data,"audio-defaults-before-install.json"),pending=Path.Combine(data,"audio-setup-pending");
        Func<string,int> helper=action=>RunHelper("cable_setup.py",action+" --report "+Quote(report)+(action.EndsWith("defaults")?" --defaults "+Quote(defaults):""));
        int code=helper("inspect");if(code!=0&&code!=10)throw AudioReportFailure(report);
        if(code==10) {
            if(!installCable)throw new AudioSetupFailure("not_installed","VB-CABLE is not installed. Device display names were not changed.");
            string vendor=Path.Combine(destination,"vendor","VB-CABLE","VBCABLE_Setup_x64.exe");
            using(var input=File.OpenRead(vendor))using(var sha=SHA256.Create()){
                string actual=BitConverter.ToString(sha.ComputeHash(input)).Replace("-","");
                using(var r=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("vendor.sha256")))if(actual!=r.ReadToEnd().Trim())throw new AudioSetupFailure("integrity","VB-CABLE verification failed.");
            }
            if(File.Exists(defaults)){if(helper("restore-defaults")!=0)throw AudioReportFailure(report);File.Delete(defaults);}
            if(helper("save-defaults")!=0)throw AudioReportFailure(report);
            File.WriteAllText(pending,"pending",Encoding.UTF8);
            try {
                AdminCall("vendor","");restart=true;
            } finally {if(helper("restore-defaults")==0)File.Delete(defaults);}
            if(helper("inspect")!=0)throw new AudioSetupFailure("not_ready",ReadReport(report));
        }
        if(File.Exists(defaults)){if(helper("restore-defaults")!=0)throw AudioReportFailure(report);File.Delete(defaults);}
        if(helper("verify")!=0)throw AudioReportFailure(report);
        // Keep the complete property/HRESULT/rollback diagnostics in the report;
        // do not dump escaped JSON and nested stack traces into the wizard.
        if(aliasCable&&helper("alias")!=0)throw AudioReportFailure(report);
        if(File.Exists(pending))File.Delete(pending);
    }
#if SINGLE_SLICE
    static string SlicePath(string engine) {
        return Path.Combine(Path.GetDirectoryName(engine),"Blackwhale-RVCv2-Client-4.0-Setup-1.bin");
    }
    static void ValidateSlice(string executable,Func<string,string> T){
        var data=new FileInfo(SlicePath(executable));
        if(!data.Exists||data.Length!=SetupPayloadInfo.SliceBytes||
           (data.Attributes&FileAttributes.ReparsePoint)!=0)throw new SetupNotice(T("missingSlice"));
    }
    static void CopySlice(string executable,string destinationFile,Func<string,string> T,Func<bool> cancelled,Action<int> report){
#if !ONLINE_SETUP
        ValidateSlice(executable,T);
#endif
        string expected;
        using(var text=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("slice.sha256")))expected=text.ReadToEnd().Trim();
#if !ONLINE_SETUP
        using(var input=File.OpenRead(SlicePath(executable)))
#endif
        using(var target=new FileStream(SlicePath(destinationFile),FileMode.CreateNew,FileAccess.Write,FileShare.None))
#if ONLINE_SETUP
        using(var hash=new SHA256CryptoServiceProvider()){
            long total=SetupPayloadInfo.SliceBytes,done=0;var buffer=new byte[1048576];
#else
        using(var hash=SHA256.Create()){
            long total=input.Length,done=0;var buffer=new byte[1048576];
#endif
            if(total!=SetupPayloadInfo.SliceBytes)throw new SetupNotice(T("missingSlice"));
            while(done<total){
                if(cancelled())throw new OperationCanceledException();
#if ONLINE_SETUP
                int n=OnlineSetup.ReadBlock(buffer,(int)Math.Min(total-done,buffer.Length));
#else
                int n=input.Read(buffer,0,(int)Math.Min(total-done,buffer.Length));
#endif
                if(n==0)throw new EndOfStreamException();
                target.Write(buffer,0,n);hash.TransformBlock(buffer,0,n,null,0);done+=n;
                report(10+(int)(done*170/total));
            }
            hash.TransformFinalBlock(new byte[0],0,0);
            if(BitConverter.ToString(hash.Hash).Replace("-","")!=expected)throw new SetupNotice(T("missingSlice"));
        }
    }
#endif
    void ExtractEngine(string destinationFile) {
        ExtractEngineFrom(Application.ExecutablePath,destinationFile);
    }
    void ExtractEngineFrom(string executable,string destinationFile) {
        ExtractPackage(executable,destinationFile,destination,ResumeOnly,T,()=>cancelRequested,value=>SetStatus("extract",value));
    }
    static void ExtractApproved(string output,string target,bool resume,string language,Func<bool> cancelled,Action<int> report){
        int index=Array.IndexOf(SetupText.Codes,language);
        try {ExtractPackage(Assembly.GetExecutingAssembly().Location,output,target,resume,key=>SetupText.Get(key,index),cancelled,report);}
        catch(InstallerComponentException){throw new SetupNotice(SetupText.Get("integrityError",index));}
    }
    static void ExtractPackage(string executable,string destinationFile,string destination,bool resume,Func<string,string> T,Func<bool> cancelled,Action<int> report) {
        using(var source=File.OpenRead(executable))using(var reader=new BinaryReader(source)){
            long footer=FindPayloadFooter(source,reader);
            source.Position=footer+16;
            long offset=reader.ReadInt64(),length=reader.ReadInt64();byte[] digest=reader.ReadBytes(32);
            if(offset<4096||length<=0||length>footer||offset!=footer-length)throw new InstallerComponentException("Installer payload is invalid.");
#if !PREVIEW
            using(var expected=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("engine.sha256")))
                if(BitConverter.ToString(digest).Replace("-","")!=expected.ReadToEnd().Trim())throw new InstallerComponentException("Installer component verification failed");
#endif
            long temporaryRequired=length+104857600L;
#if SINGLE_SLICE
#if !ONLINE_SETUP
            ValidateSlice(executable,T);
#endif
            temporaryRequired+=SetupPayloadInfo.SliceBytes;
            const int engineProgress=10;
#else
            const int engineProgress=180;
#endif
            if(!resume&&String.Equals(Path.GetPathRoot(destinationFile),Path.GetPathRoot(destination),StringComparison.OrdinalIgnoreCase))temporaryRequired+=RequiredSpace;
            SetupSpaceException.Require(Path.GetPathRoot(destinationFile),temporaryRequired,T);
            source.Position=offset;long done=0;var buffer=new byte[1048576];
            using(var output=new FileStream(destinationFile,FileMode.CreateNew,FileAccess.Write,FileShare.None))using(var hash=SHA256.Create()){
                while(done<length){if(cancelled())throw new OperationCanceledException();int n=source.Read(buffer,0,(int)Math.Min(buffer.Length,length-done));if(n==0)throw new EndOfStreamException();output.Write(buffer,0,n);hash.TransformBlock(buffer,0,n,null,0);done+=n;report((int)(done*engineProgress/length));}
                hash.TransformFinalBlock(new byte[0],0,0);if(!hash.Hash.SequenceEqual(digest))throw new InstallerComponentException("Installer integrity check failed. Download the installer again.");
            }
        }
#if SINGLE_SLICE
        CopySlice(executable,destinationFile,T,cancelled,report);
#endif
    }
    sealed class InstallerComponentException : Exception {
        internal InstallerComponentException(string detail):base(detail){}
    }
    static long FindPayloadFooter(Stream source,BinaryReader reader) {
        if(source.Length<256)throw new InstallerComponentException("Installer payload is missing.");
        source.Position=0;
        if(reader.ReadUInt16()!=0x5a4d)throw new InstallerComponentException("Invalid executable header.");
        source.Position=0x3c;long pe=reader.ReadUInt32();
        if(pe>source.Length-152)throw new InstallerComponentException("Invalid executable header.");
        source.Position=pe;
        if(reader.ReadUInt32()!=0x4550)throw new InstallerComponentException("Invalid executable header.");
        source.Position=pe+24;ushort kind=reader.ReadUInt16();
        if(kind!=0x10b&&kind!=0x20b)throw new InstallerComponentException("Invalid executable format.");
        source.Position=pe+24+(kind==0x20b?112:96)+32;
        long certificate=reader.ReadUInt32(),certificateSize=reader.ReadUInt32();
        long end=source.Length;
        if(certificate!=0||certificateSize!=0){
            if(certificate<256||certificateSize<8||certificate+certificateSize!=source.Length)throw new InstallerComponentException("Invalid signature boundary.");
            end=certificate;
        }
        // Authenticode appends its certificate after up to seven alignment bytes.
        for(int padding=0;padding<=7;padding++){
            long footer=end-padding-64;
            if(footer<256)continue;
            source.Position=footer;
            if(Encoding.ASCII.GetString(reader.ReadBytes(16))!="BWSETUP-PAYLOAD1")continue;
            source.Position=end-padding;
            bool zero=true;for(int i=0;i<padding;i++)if(reader.ReadByte()!=0)zero=false;
            if(zero)return footer;
        }
        throw new InstallerComponentException("Installer payload is invalid.");
    }
#if PREVIEW
    static void Assert(bool condition,string message) {if(!condition)throw new Exception(message);}
    static void TestUpdates(){
        string root=Path.Combine(Path.GetTempPath(),"업데이트 시험");
        var user=InstalledClient.Validate(false,root+"\\","3.1.3","vbcable,desktopicon",path=>path==root);
        var machine=InstalledClient.Validate(true,root,"3.1.3","",path=>true);
        Assert(InstalledClient.Select(null,null)==null,"No existing installation");
        Assert(InstalledClient.Select(user,machine).Problem=="conflict","Block duplicate registrations");
        Assert(InstalledClient.Validate(false,root,"4.0",null,path=>true).Problem=="currentVersion","Block same version");
        Assert(InstalledClient.Validate(false,root,"3.1.3",null,path=>false).Problem!=null,"Block missing app");
        foreach(string ver in InstalledClient.UpgradeVersions){
            var found=InstalledClient.Validate(false,root,ver,null,path=>true);
            Assert(found.Problem==null&&found.SourceVersion==ver,"Accept known version "+ver);
            Assert(InstalledClient.Unchanged(user,found)==(ver==user.SourceVersion),"Reject version changes");
        }
        foreach(string other in new[]{"3.1.0","1.10.1-rc2","3.1.4",null,"","0.0.0"})
            Assert(InstalledClient.Validate(false,root,other,null,path=>true).Problem!=null,"Block other versions");
        foreach(string malformed in new[]{"",null,@"C:\",@"\\server\app",@"C:\app\..\test","relative"})
            Assert(InstalledClient.Validate(false,malformed,"3.1.3",null,path=>true).Problem!=null,"Untrusted path");
        Assert(!InstalledClient.Unchanged(user,machine)&&!InstalledClient.Unchanged(null,user)&&!InstalledClient.Unchanged(user,null),"Scope and registration changes");
        Assert(!InstalledClient.Unchanged(user,InstalledClient.Validate(false,root+"x","3.1.3",null,path=>true)),"Folder changes");
        foreach(var entry in new[]{user,machine})using(var w=new SetupWizard(entry)){
            for(int language=0;language<SetupText.Codes.Length;language++){
                w.page=0;w.lang=language;w.accepted=false;w.Render();
                Assert(w.UpdateMode&&w.allUsers==entry.Machine&&w.destination==root,"Original scope and directory");
                Assert(w.current==null&&w.all==null,"No change of scope");
                Assert(w.body.Controls.OfType<Label>().Count(c=>c.Text.Contains(entry.SourceVersion))==1,"One source version on welcome page");
                w.Navigate(1);Assert(!w.next.Enabled,"License still required");w.agreement.Checked=true;w.Navigate(1);
                Assert(w.next.Text==w.T("update")&&w.folder.ReadOnly&&w.folder.Text==root,"Update confirmation");
                Assert(w.ActiveControl==w.folder,"Update confirmation should not initially focus Update");
                Assert(!w.installCable&&!w.aliasCable&&w.cable==null&&w.desktopShortcut==entry.Desktop,"No cable changes");
                Assert(w.body.Controls.OfType<Label>().Single().Text==w.T("location"),"Keep update confirmation concise");
                w.Navigate(-1);w.Navigate(1);Assert(w.destination==root,"Keep path after back");
                w.page=5;w.Render();Assert(w.heading.Text==w.T("updating"),"Update status");
                w.installed=true;w.page=6;w.Render();Assert(w.heading.Text==w.T("updated"),"Update completion");
                w.diagnostic=w.T("cleanup");w.Render();Assert(w.heading.Text==w.T("updateWarning"),"Update warning");
                w.installed=false;w.Render();Assert(w.heading.Text==w.T("updateError"),"Update failure");
                w.diagnostic="";w.cancelRequested=true;w.Render();Assert(w.heading.Text==w.T("updateCancelled"),"Update cancellation");
                w.cancelRequested=false;
            }
        }
        using(var blocked=new SetupWizard(InstalledClient.Select(user,machine))){
            blocked.Navigate(1);Assert(!blocked.next.Enabled&&blocked.page==0,"Prevent duplicate installation");
        }
    }
    void TestPages() {
        Assert(RequiredSpace>SetupPayloadInfo.PayloadBytes,"Space check must include the full payload and headroom");
        Assert(SetupPayloadInfo.RequiredGB==(RequiredSpace/1000000000.0).ToString("0.0",CultureInfo.InvariantCulture),"Displayed space must match the actual check");
        for(int l=0;l<SetupText.Codes.Length;l++) {
            lang=l;page=0;allUsers=false;accepted=false;destination=DefaultPath(false);Render();
            Assert(languages.Items.Cast<string>().SequenceEqual(SetupText.Names),"Language names must not include recommendations");
            Assert(ActiveControl==languages,"Focus the language selector after redrawing");
            Assert(body.Controls.OfType<Label>().All(x=>x.Left==languages.Left)&&current.Left==languages.Left,"First page alignment");
            all.Checked=true;Assert(destination==DefaultPath(true),"All-users destination");
            current.Checked=true;Assert(destination==DefaultPath(false),"Current-user destination");
            Navigate(1);Assert(page==1&&!next.Enabled,"Agreement must be required");
            Assert(ActiveControl==agreement,"Focus the agreement rather than Cancel");
            Assert(next.BackColor==Color.FromArgb(185,199,218),"Disabled button must be blue-gray");
            Assert(agreement.Right==body.ClientSize.Width,"Agreement must be right-aligned");
            Assert(!subheading.Visible&&body.Top>=logo.Bottom,"License is clear of the header");
            var frame=(Panel)body.Controls["licenseFrame"];
            var license=frame.Controls.OfType<TextBox>().Single();
            Assert(frame.Right==agreement.Right&&frame.BorderStyle==BorderStyle.FixedSingle,"Shared license/agreement right edge");
            Assert(license.BorderStyle==BorderStyle.None&&license.Dock==DockStyle.Fill&&license.ScrollBars==ScrollBars.Vertical,"Scrollbar enclosed by outer frame");
            Navigate(1);Assert(page==1,"Cannot skip agreement");
            agreement.Checked=true;Assert(next.Enabled&&next.BackColor==Ink,"Enabled button color");
            Navigate(1);Assert(page==2&&next.Text==T("install"),"Install directly from combined options page");
            Assert(cable.Checked&&rename.Checked&&!desktop.Checked,"Default options");
            Assert(ActiveControl==cable,"Install should not have initial focus");
            var divider=body.Controls["optionDivider"];
            Assert(cableNotice.Text==T("cableNotice")&&cableNotice.Links.Count==1&&Equals(cableNotice.Links[0].LinkData,CableWebsite),"Donationware notice and official source");
            Assert(cableNotice.Top>=cable.Bottom&&cableNotice.Bottom<rename.Top&&rename.Bottom<desktop.Top&&desktop.Bottom<divider.Top&&divider.Top<folder.Top,"Donationware notice fits the VB-CABLE group");
            Assert(TextRenderer.MeasureText(cableNotice.Text,cableNotice.Font,new Size(cableNotice.Width,Int32.MaxValue),TextFormatFlags.WordBreak).Height<=cableNotice.Height,"Donationware notice text fits");
            for(int toggle=0;toggle<3;toggle++) {
                cable.Checked=false;Assert(!cableNotice.Visible&&!rename.Checked&&rename.Enabled,"Cable opt-out clears rename but permits explicit opt-in");
                rename.Checked=true;SavePage();Assert(!installCable&&aliasCable,"Existing VB-CABLE can be renamed");
                cable.Checked=true;Assert(cableNotice.Visible==body.Visible&&rename.Checked,"Checked cable restores notice");
            }
            Assert(cable.Top<folder.Top&&rename.Top<folder.Top&&desktop.Top<folder.Top,"Tasks above folder");
            Assert(body.Controls.OfType<Label>().Where(c=>c!=cableNotice).Single().Text==T("location"),"No storage estimate on the install page");
            Assert(folder.Bottom<body.Height&&desktop.Bottom<folder.Top,"Combined layout bounds");
            cable.Checked=false;rename.Checked=false;desktop.Checked=true;folder.Text=Path.Combine(DefaultPath(false),"Custom");
            string custom=folder.Text;Navigate(-1);Assert(page==1,"Back to license");Navigate(1);
            Assert(page==2&&!cable.Checked&&!rename.Checked&&desktop.Checked&&folder.Text==custom,"Options survive navigation");
            Assert(!cableNotice.Visible&&cable.Bottom<rename.Top&&rename.Bottom<desktop.Top,"Deselected notice stays hidden after navigation");
            SavePage();Assert(!installCable&&!aliasCable&&desktopShortcut&&destination==custom,"Installer gets current options");
            using(var d=CreateCancelDialog()) {
                Assert(d.Text==T("cancelTitle")&&d.AcceptButton==null,"Cancel title / no mouse snap default");
                Assert(d.ActiveControl!=null&&d.ActiveControl==d.CancelButton&&d.ActiveControl.Text==T("returnToSetup"),"Safe cancellation focus and Escape");
                Assert(d.Controls.OfType<PictureBox>().Single().Image==sadCharacter,"Sad character resource");
                Assert(d.Controls.OfType<Label>().All(x=>x.Left==204&&x.Right<=d.ClientSize.Width),"Cancel text layout");
            }
            installCable=true;aliasCable=true;desktopShortcut=false;
            page=5;Render();
            Assert(progressText.Bottom<=body.Height&&progressText.Top>progress.Bottom,"Status below progress bar");
            Assert(body.Controls.OfType<Label>().Single()==progressText,"Only display the current step");
            installed=true;diagnostic="";restart=false;cancelRequested=false;page=6;Render();
            Assert(next.Left==cancel.Left&&!cancel.Visible,"Finish occupies rightmost slot");
            Assert(launch!=null&&launch.Right<=body.Width&&launch.Bottom<=body.Height&&body.Top>=heading.Bottom&&body.Bottom<footer.Top,"Launch checkbox fits below completion title");
        }
    }
    public void CapturePreview(string output,int language,int targetPage,bool machine,bool accept=true,bool useCable=true) {
        if(targetPage==6){installed=true;diagnostic="";restart=false;cancelRequested=false;}
        lang=language;allUsers=machine;destination=DefaultPath(machine);accepted=accept;installCable=aliasCable=useCable;page=targetPage;Render();
        if(page==5){progressText.Text=T("files");progress.Value=350;}
        Show();Application.DoEvents();
        if(page==2)Assert(cableNotice.Visible==useCable,"Rendered donationware notice visibility");
        using(var bmp=new Bitmap(Width,Height)){DrawToBitmap(bmp,new Rectangle(0,0,Width,Height));bmp.Save(output);}
    }
    public void CaptureCancel(string output,int language) {
        lang=language;page=0;Render();
        using(var dialog=CreateCancelDialog()) {
            dialog.Show();Application.DoEvents();
            using(var bmp=new Bitmap(dialog.Width,dialog.Height)){dialog.DrawToBitmap(bmp,new Rectangle(0,0,dialog.Width,dialog.Height));bmp.Save(output);}
            dialog.Close();
        }
    }
#endif
    [STAThread] static void Main(string[] args) {
#if !PREVIEW
        if(args.Length>0&&args[0]=="--approved-worker"){
            Environment.ExitCode=SetupAdmin.RunApproved(args,ExtractApproved);
            return;
        }
#endif
        Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
#if PREVIEW
        if(args.Length==2&&args[0]=="--probe-registration"){
            using(var w=new SetupWizard()){
                var registered=w.previous;
                File.WriteAllText(args[1],w.json.Serialize(new {update=w.UpdateMode,
                    blocked=w.Blocked, machine=w.allUsers, registered=registered!=null,
                    path_matches=registered!=null&&registered.Folder==w.destination,
                    audio=w.installCable||w.aliasCable}));
            }
            return;
        }
        if(args.Length==3&&args[0]=="--verify-payload"){
            try{using(var w=new SetupWizard())w.ExtractEngineFrom(args[1],args[2]);}
            catch(Exception error){File.WriteAllText(args[2]+".error.txt",error.GetType().FullName+"\n"+error.Message+"\n"+error.StackTrace);Environment.ExitCode=1;}
            return;
        }
        if(args.Length>0&&args[0]=="--capture") {Directory.CreateDirectory(args[1]);using(var w=new SetupWizard(null)){
            for(int l=0;l<SetupText.Codes.Length;l++) {
                for(int p=0;p<3;p++)w.CapturePreview(Path.Combine(args[1],SetupText.Codes[l]+"-"+p+".png"),l,p,false);
                w.CapturePreview(Path.Combine(args[1],SetupText.Codes[l]+"-cable-off.png"),l,2,false,true,false);
                w.CapturePreview(Path.Combine(args[1],SetupText.Codes[l]+"-license-disabled.png"),l,1,false,false);
                w.CaptureCancel(Path.Combine(args[1],SetupText.Codes[l]+"-cancel.png"),l);
                w.CapturePreview(Path.Combine(args[1],SetupText.Codes[l]+"-installing.png"),l,5,false);
                w.CapturePreview(Path.Combine(args[1],SetupText.Codes[l]+"-finished.png"),l,6,false);
            }
            w.CapturePreview(Path.Combine(args[1],"all-users.png"),1,2,true);
        }return;}
        if(args.Length>0&&args[0]=="--self-test") {
            foreach(var code in AudioSetupText.Codes)for(int l=0;l<SetupText.Codes.Length;l++) {
                string message=AudioSetupText.Format(code,l,"test-log.json");
                Assert(!String.IsNullOrWhiteSpace(message)&&message.Contains("test-log.json")&&!message.Contains("{path}"),"Audio error localization: "+code);
            }
            for(int l=0;l<SetupText.Codes.Length;l++)Assert(AudioSetupText.Format("unknown-code",l,"log")==AudioSetupText.Format("failed",l,"log"),"Unknown audio code fallback");
            foreach(var parent in new[]{@"D:\",@"D:\Tools\앱",@"D:\Folder with spaces\"}) {
                var expected=Path.Combine(parent,Product);
                Assert(ProductDestination(parent)==expected,"Browse appends product folder");
                Assert(ProductDestination(expected)==expected,"Product folder is not duplicated");
                Assert(ProductDestination(expected+"\\")==expected,"Trailing separator is safe");
            }
            Assert(ProductDestination(@"D:\BLACKWHALE RVCv2 CLIENT")==@"D:\BLACKWHALE RVCv2 CLIENT","Product folder case-insensitive");
            if(SetupText.Detect("ko-KR")!=1||SetupText.Detect("ja-JP")!=2||SetupText.Detect("zh-Hans")!=3||SetupText.Detect("zh-HK")!=4||SetupText.Detect("es-MX")!=5||SetupText.Detect("pt-PT")!=6||SetupText.Detect("ru")!=7||SetupText.Detect("fr-CA")!=8||SetupText.Detect("de-AT")!=9||SetupText.Detect("nl-NL")!=0||SetupText.Detect(null)!=0)throw new Exception("Language detection failed");
            Assert(SetupText.Codes.Length==SetupText.Names.Length,"Language picker length");
            foreach(var code in SetupText.Codes)Assert(SetupText.Codes[SetupText.Detect(code)]==code,"Language detection "+code);
#if ONLINE_SETUP
            foreach(var k in OnlineSetup.Keys)for(int l=0;l<SetupText.Codes.Length;l++)
                Assert(!String.IsNullOrWhiteSpace(OnlineSetup.L(k,l)),"Missing online message "+k);
#endif
            foreach(var k in SetupText.Keys)for(int l=0;l<SetupText.Codes.Length;l++)if(String.IsNullOrWhiteSpace(SetupText.Get(k,l)))throw new Exception("Missing translation");
            for(int l=0;l<SetupText.Codes.Length;l++){
                Func<string,string> text=key=>SetupText.Get(key,l);
                SetupSpaceException.Check(@"D:\",2000000,2000000,text);
                bool warned=false;
                try{SetupSpaceException.Check(@"D:\",2000001,1000000,text);}
                catch(SetupSpaceException ex){warned=ex.Message.Contains("D:")&&ex.Message.Contains("2 MB");}
                Assert(warned,"Only report the missing space on the affected drive");
            }
            if(!DefaultPath(true).StartsWith(Environment.GetEnvironmentVariable("ProgramW6432"))||!DefaultPath(false).StartsWith(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData)))throw new Exception("Scope path failed");
            using(var w=new SetupWizard(null))w.TestPages();TestUpdates();return;
        }
#endif
        Application.Run(new SetupWizard());
    }
}

using System;
using System.Diagnostics;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using Microsoft.Win32;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;
[assembly: AssemblyTitle("Blackwhale RVCv2 Client Uninstall")]
[assembly: AssemblyProduct("Blackwhale RVCv2 Client")]
[assembly: AssemblyCopyright("© 2026 Studio Blackwhale · MIT-licensed code")]
[assembly: AssemblyVersion("4.0.0.0")]

// Interactive entry point only. Inno's QuietUninstallString remains available
// for managed deployments. Never change the user's global SnapToDefault setting.
sealed class QuietUninstallButton : Button {
    public override void NotifyDefault(bool value) { base.NotifyDefault(false); }
}
sealed class UninstallWizard : Form {
    readonly string root;
    readonly TextBox logPath=new TextBox();
    readonly int language;
    static readonly string[] Codes = { "en_US","ko_KR","ja_JP","zh_CN","zh_TW","es_ES","pt_BR","ru_RU","fr_FR","de_DE" };
    static string FontFor(int lang) {
        switch(Codes[lang]) {
            case "ko_KR": return "Malgun Gothic";
            case "ja_JP": return "Yu Gothic UI";
            case "zh_CN": return "Microsoft YaHei UI";
            case "zh_TW": return "Microsoft JhengHei UI";
            default: return "Segoe UI";
        }
    }
    static int Detect(string culture) {
        string tag=(culture??"").Replace('_','-').ToLowerInvariant();
        if(tag=="zh"||tag.StartsWith("zh-"))
            return tag.Contains("hant")||tag.EndsWith("-tw")||tag.EndsWith("-hk")||tag.EndsWith("-mo") ? 4 : 3;
        string prefix=tag.Split('-')[0]+"_";
        int index=Array.FindIndex(Codes,code=>code.StartsWith(prefix,StringComparison.Ordinal));
        return index<0 ? 0 : index;
    }
    // Read only from known paths. A missing or invalid preference never
    // affects installation scope, the cleanup decision or uninstall commands.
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
                var values=json.Deserialize<Dictionary<string,object>>(System.Text.Encoding.UTF8.GetString(bytes).TrimStart('\uFEFF'));
                object value;
                if(values==null||!values.TryGetValue("language",out value)||!(value is string))return -1;
                string code=((string)value).Replace('-','_');
                return Array.FindIndex(Codes,x=>String.Equals(x,code,StringComparison.OrdinalIgnoreCase));
            }
        } catch(Exception) {return -1;}
    }
    static int DefaultLanguage(string userFolder,string installation,string displayLanguage) {
        int saved=SavedLanguage(userFolder,"ui_state.json");
        if(saved<0)saved=SavedLanguage(installation,"install-language.json");
        return saved>=0?saved:Detect(displayLanguage);
    }
    static int ResolveLanguage(string installRoot) {
        string local=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string user=String.IsNullOrEmpty(local)?null:Path.Combine(local,"NewRVCv2 Realtime Client");
        return DefaultLanguage(user,installRoot,System.Globalization.CultureInfo.CurrentUICulture.Name);
    }
    // Column order matches Codes above.
    static readonly Dictionary<string,string[]> Messages = new Dictionary<string,string[]> {
        {"Uninstall",new[]{
            "Uninstall",
            "제거",
            "アンインストール",
            "卸载",
            "解除安裝",
            "Desinstalar",
            "Desinstalar",
            "Удалить",
            "Désinstaller",
            "Deinstallieren"
        }},
        {"Cancel",new[]{
            "Cancel",
            "취소",
            "キャンセル",
            "取消",
            "取消",
            "Cancelar",
            "Cancelar",
            "Отмена",
            "Annuler",
            "Abbrechen"
        }},
        {"Close",new[]{
            "Close",
            "닫기",
            "閉じる",
            "关闭",
            "關閉",
            "Cerrar",
            "Fechar",
            "Закрыть",
            "Fermer",
            "Schließen"
        }},
        {"Addon",new[]{
            "In Windows Settings, uninstall Blackwhale RVCv2 Client - Chatterbox 4.0 before removing the main program.",
            "Windows 설정의 설치된 앱에서 Blackwhale RVCv2 Client - Chatterbox 4.0 추가팩을 먼저 제거하세요. 그 뒤 본체를 제거할 수 있습니다.",
            "Windows の設定から Blackwhale RVCv2 Client - Chatterbox 4.0 を先にアンインストールしてから、本体をアンインストールしてください。",
            "请先在 Windows 设置中卸载 Blackwhale RVCv2 Client - Chatterbox 4.0，再卸载主程序。",
            "請先在 Windows 設定中解除安裝 Blackwhale RVCv2 Client - Chatterbox 4.0，再解除安裝主程式。",
            "Antes de quitar el programa principal, desinstala Blackwhale RVCv2 Client - Chatterbox 4.0 desde la configuración de Windows.",
            "Antes de remover o programa principal, desinstale o Blackwhale RVCv2 Client - Chatterbox 4.0 nas Configurações do Windows.",
            "Сначала удалите Blackwhale RVCv2 Client - Chatterbox 4.0 в параметрах Windows, затем удалите основную программу.",
            "Dans les paramètres de Windows, désinstallez Blackwhale RVCv2 Client - Chatterbox 4.0 avant de désinstaller le programme principal.",
            "Deinstallieren Sie in den Windows-Einstellungen zuerst Blackwhale RVCv2 Client - Chatterbox 4.0 und dann das Hauptprogramm."
        }},
        {"Registration",new[]{
            "Removal stopped because the add-on registration could not be verified.\n\nIn Windows Settings, go to Apps → Installed apps and check for the Chatterbox add-on.",
            "추가팩 등록 정보를 확인할 수 없어 제거를 중단했습니다.\n\nWindows 설정 → 앱 → 설치된 앱에서 Chatterbox 추가팩을 확인해 주세요.",
            "アドオンの登録情報を確認できなかったため、アンインストールを中止しました。\n\nWindows の設定 → アプリ → インストールされているアプリで Chatterbox アドオンを確認してください。",
            "无法验证扩展包的注册信息，已停止卸载。\n\n请在 Windows 设置 → 应用 → 已安装的应用中查看 Chatterbox 扩展包。",
            "無法驗證擴充套件的登錄資訊，已停止解除安裝。\n\n請在 Windows 設定 → 應用程式 → 已安裝的應用程式中查看 Chatterbox 擴充套件。",
            "Se detuvo la desinstalación porque no se pudo verificar el registro del complemento.\n\nEn la configuración de Windows, ve a Aplicaciones → Aplicaciones instaladas y busca el complemento Chatterbox.",
            "Não foi possível verificar o registro do complemento. A desinstalação foi interrompida.\n\nNas Configurações do Windows, acesse Aplicativos → Aplicativos instalados e procure o complemento Chatterbox.",
            "Не удалось проверить регистрацию дополнения. Удаление остановлено.\n\nВ параметрах Windows откройте «Приложения» → «Установленные приложения» и найдите дополнение Chatterbox.",
            "Désinstallation interrompue. Impossible de vérifier l’enregistrement du module complémentaire.\n\nDans les paramètres de Windows, ouvrez Applications → Applications installées et recherchez le module complémentaire Chatterbox.",
            "Die Registrierung des Zusatzpakets konnte nicht geprüft werden. Die Deinstallation wurde abgebrochen.\n\nÖffnen Sie in den Windows-Einstellungen „Apps“ → „Installierte Apps“ und suchen Sie nach dem Chatterbox-Zusatzpaket."
        }},
        {"Upgrade",new[]{
            "Upgrade cleanup could not be verified. Keep the recovery folder and complete the update with the same 4.0 installer before uninstalling.",
            "업데이트 정리 완료를 확인할 수 없습니다. 복구 폴더를 보존하고 같은 4.0 설치 파일로 업데이트를 마친 뒤 제거하세요.",
            "更新後のクリーンアップが完了したか確認できません。復旧フォルダーは削除せず、同じ 4.0 インストーラーで更新を完了してからアンインストールしてください。",
            "无法确认更新后的清理是否完成。请保留恢复文件夹，使用原来的 4.0 安装程序完成更新后再卸载。",
            "無法確認更新後的清理是否完成。請保留復原資料夾，使用原來的 4.0 安裝程式完成更新後再解除安裝。",
            "No se pudo confirmar la limpieza tras la actualización. Conserva la carpeta de recuperación y termina la actualización con el mismo instalador de la versión 4.0 antes de desinstalar.",
            "Não foi possível confirmar a limpeza após a atualização. Mantenha a pasta de recuperação e termine a atualização com o mesmo instalador da versão 4.0 antes de desinstalar.",
            "Не удалось подтвердить завершение очистки после обновления. Сохраните папку восстановления. Перед удалением завершите обновление с помощью того же установщика версии 4.0.",
            "Impossible de confirmer la fin du nettoyage après la mise à jour. Conservez le dossier de récupération et terminez la mise à jour avec le même programme d’installation 4.0 avant de désinstaller.",
            "Es ist unklar, ob die Bereinigung nach dem Update abgeschlossen ist. Behalten Sie den Wiederherstellungsordner und schließen Sie das Update vor der Deinstallation mit demselben Installationsprogramm für Version 4.0 ab."
        }},
        {"Confirm",new[]{
            "Remove Blackwhale RVCv2 Client?\n\nVB-CABLE, models, recordings and upgrade backups beside the installation folder will be kept.",
            "Blackwhale RVCv2 Client를 제거하시겠습니까?\n\nVB-CABLE 드라이버, 모델, 녹음과 설치 폴더 옆의 업데이트 복구 자료는 유지합니다.",
            "Blackwhale RVCv2 Client をアンインストールしますか？\n\nVB-CABLE、モデル、録音、インストールフォルダーと同じ階層の更新用バックアップは保持されます。",
            "要卸载 Blackwhale RVCv2 Client 吗？\n\n将保留 VB-CABLE 驱动程序、模型、录音以及安装文件夹同级目录中的更新备份。",
            "要解除安裝 Blackwhale RVCv2 Client 嗎？\n\n系統會保留 VB-CABLE 驅動程式、模型、錄音，以及安裝資料夾同一層的更新備份。",
            "¿Desinstalar Blackwhale RVCv2 Client?\n\nSe conservarán VB-CABLE, los modelos, las grabaciones y las copias de seguridad de las actualizaciones guardadas junto a la carpeta de instalación.",
            "Desinstalar o Blackwhale RVCv2 Client?\n\nSerão mantidos o VB-CABLE, os modelos, as gravações e os backups de atualizações salvos ao lado da pasta de instalação.",
            "Удалить Blackwhale RVCv2 Client?\n\nДрайвер VB-CABLE, модели, записи и резервные копии обновлений рядом с папкой установки будут сохранены.",
            "Désinstaller Blackwhale RVCv2 Client ?\n\nVB-CABLE, les modèles, les enregistrements et les sauvegardes de mise à jour situées à côté du dossier d’installation seront conservés.",
            "Blackwhale RVCv2 Client deinstallieren?\n\nVB-CABLE, Modelle, Aufnahmen und die Update-Sicherungen neben dem Installationsordner bleiben erhalten."
        }},
        {"Keep",new[]{
            "User settings will be kept.",
            "사용자별 설정은 삭제하지 않습니다.",
            "ユーザーごとの設定は保持されます。",
            "将保留各用户的设置。",
            "將保留各使用者的設定。",
            "Se conservará la configuración de cada usuario.",
            "As configurações de cada usuário serão mantidas.",
            "Настройки пользователей сохранятся.",
            "Les paramètres de chaque utilisateur seront conservés.",
            "Die Benutzereinstellungen bleiben erhalten."
        }},
        {"Clean",new[]{
            "Also delete this user's settings, presets, logs, caches and settings backups",
            "이 계정의 앱 설정·프리셋·로그·캐시·설정 백업도 삭제",
            "このアカウントの設定、プリセット、ログ、キャッシュ、設定のバックアップも削除する",
            "同时删除当前用户的应用设置、预设、日志、缓存和设置备份",
            "一併刪除此帳戶的應用程式設定、預設組、記錄、快取與設定備份",
            "Eliminar también la configuración, los ajustes preestablecidos, los registros, la caché y las copias de la configuración de esta cuenta",
            "Excluir também as configurações, as predefinições, os logs, o cache e os backups das configurações desta conta",
            "Также удалить настройки, пресеты, журналы, кеш и резервные копии настроек этой учётной записи",
            "Supprimer aussi les paramètres, les préréglages, les journaux, les caches et les sauvegardes des paramètres de ce compte",
            "Einstellungen, Presets, Protokolle, Caches und Sicherungen der Einstellungen dieses Kontos ebenfalls löschen"
        }},
        {"Scope",new[]{
            "The installation scope changed. Removal stopped.",
            "설치 범위가 달라져 제거를 중단했습니다.",
            "インストールの対象ユーザーが変わったため、アンインストールを中止しました。",
            "安装范围已改变，已停止卸载。",
            "安裝範圍已變更，已停止解除安裝。",
            "Cambió el ámbito de instalación. Se detuvo la desinstalación.",
            "O escopo da instalação mudou. A desinstalação foi interrompida.",
            "Область установки изменилась. Удаление остановлено.",
            "Le périmètre d’installation a changé. Désinstallation interrompue.",
            "Der Installationsbereich hat sich geändert. Die Deinstallation wurde abgebrochen."
        }},
        {"Removing",new[]{
            "Removing the program…",
            "프로그램을 제거하고 있습니다.",
            "プログラムをアンインストールしています…",
            "正在卸载程序…",
            "正在解除安裝程式…",
            "Desinstalando el programa…",
            "Desinstalando o programa…",
            "Удаление программы…",
            "Désinstallation du programme…",
            "Programm wird deinstalliert…"
        }},
        {"Failed",new[]{
            "Removal was cancelled or did not finish. Close any running RVC client and try again.",
            "제거가 취소되었거나 완료되지 않았습니다. 실행 중인 RVC를 종료한 뒤 다시 시도해 주세요.",
            "アンインストールがキャンセルされたか、完了しませんでした。実行中の RVC を終了してからやり直してください。",
            "卸载已取消或未完成。请关闭所有正在运行的 RVC 客户端后重试。",
            "解除安裝已取消或尚未完成。請關閉所有執行中的 RVC 用戶端後再試一次。",
            "La desinstalación se canceló o no finalizó. Cierra todas las ventanas de RVC e inténtalo de nuevo.",
            "A desinstalação foi cancelada ou não foi concluída. Feche todos os clientes RVC em execução e tente novamente.",
            "Удаление отменено или не завершено. Закройте все запущенные клиенты RVC и повторите попытку.",
            "Désinstallation annulée ou inachevée. Fermez tous les clients RVC en cours d’exécution et réessayez.",
            "Die Deinstallation wurde abgebrochen oder nicht abgeschlossen. Schließen Sie alle laufenden RVC-Clients und versuchen Sie es erneut."
        }},
        {"Done",new[]{
            "Removal has finished.\n\nIf any files were in use, they will be removed after restarting Windows.",
            "제거 작업이 완료되었습니다.\n\n사용 중이던 파일이 남아 있다면 Windows를 다시 시작한 후 정리됩니다.",
            "アンインストールが完了しました。\n\n使用中のため残ったファイルは Windows の再起動後に削除されます。",
            "卸载已完成。\n\n如有仍在使用的文件，将在 Windows 重启后删除。",
            "解除安裝已完成。\n\n仍在使用中的檔案會在 Windows 重新啟動後刪除。",
            "Desinstalación completada.\n\nLos archivos que estaban en uso se eliminarán al reiniciar Windows.",
            "Desinstalação concluída.\n\nOs arquivos que estavam em uso serão excluídos após reiniciar o Windows.",
            "Удаление завершено.\n\nФайлы, которые использовались во время удаления, будут удалены после перезагрузки Windows.",
            "Désinstallation terminée.\n\nLes fichiers en cours d’utilisation seront supprimés après le redémarrage de Windows.",
            "Die Deinstallation ist abgeschlossen.\n\nDateien, die noch verwendet wurden, werden nach dem Neustart von Windows gelöscht."
        }},
        {"Log",new[]{
            "Details",
            "상세 로그",
            "詳細ログ",
            "详细日志",
            "詳細記錄",
            "Registro detallado",
            "Log detalhado",
            "Подробный журнал",
            "Journal détaillé",
            "Protokoll"
        }},
        {"Missing",new[]{
            "Required uninstaller files are missing or invalid. Check the installation folder before trying again.",
            "제거에 필요한 파일이 없거나 올바르지 않습니다. 설치 폴더를 확인한 뒤 다시 시도하세요.",
            "アンインストールに必要なファイルが見つからないか、無効です。インストールフォルダーを確認してからやり直してください。",
            "卸载所需的文件缺失或无效。请检查安装文件夹后重试。",
            "解除安裝所需的檔案遺失或無效。請檢查安裝資料夾後再試一次。",
            "Faltan archivos del desinstalador o no son válidos. Revisa la carpeta de instalación e inténtalo de nuevo.",
            "Os arquivos necessários para a desinstalação estão ausentes ou são inválidos. Verifique a pasta de instalação e tente novamente.",
            "Не найдены или повреждены файлы, необходимые для удаления. Проверьте папку установки и повторите попытку.",
            "Des fichiers nécessaires à la désinstallation sont absents ou non valides. Vérifiez le dossier d’installation et réessayez.",
            "Dateien für die Deinstallation fehlen oder sind ungültig. Prüfen Sie den Installationsordner und versuchen Sie es erneut."
        }},
        {"Startup",new[]{
            "The uninstaller could not start. Check access to the installation and temporary folders, then try again.",
            "제거 프로그램을 시작할 수 없습니다. 설치 폴더와 임시 폴더의 접근 권한을 확인한 뒤 다시 시도하세요.",
            "アンインストーラーを起動できません。インストールフォルダーと一時フォルダーへのアクセス権を確認してからやり直してください。",
            "无法启动卸载程序。请检查安装文件夹和临时文件夹的访问权限后重试。",
            "無法啟動解除安裝程式。請檢查安裝資料夾和暫存資料夾的存取權限後再試一次。",
            "No se pudo iniciar el desinstalador. Comprueba los permisos de las carpetas de instalación y de archivos temporales e inténtalo de nuevo.",
            "Não foi possível iniciar o desinstalador. Verifique as permissões de acesso às pastas de instalação e de arquivos temporários e tente novamente.",
            "Не удалось запустить программу удаления. Проверьте права доступа к папке установки и временной папке и повторите попытку.",
            "Impossible de lancer le programme de désinstallation. Vérifiez les droits d’accès aux dossiers d’installation et de fichiers temporaires, puis réessayez.",
            "Die Deinstallation konnte nicht gestartet werden. Prüfen Sie die Zugriffsrechte für den Installationsordner und den temporären Ordner und versuchen Sie es erneut."
        }},
    };
    string T(string key) { return Messages[key][language]; }
    readonly Label message=new Label();
    readonly CheckBox clean=new CheckBox();
    readonly QuietUninstallButton proceed=new QuietUninstallButton(),cancel=new QuietUninstallButton();
    readonly ProgressBar progress=new ProgressBar();
    bool running;
    const string CoreId = "{7E53C144-BC6A-4A78-B163-9B791AC4A7A0}";
    const string AddonId = "{7DB2B20A-BF24-446B-BF80-AF368B586BA9}";
    static string RegistrationPath(RegistryHive hive, string id) {
        using (var registry = RegistryKey.OpenBaseKey(hive, RegistryView.Registry64))
        using (var key = registry.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\" + id + "_is1")) {
            // Distinguish an absent registration from a key missing the path.
            return key == null ? null : (key.GetValue("InstallLocation", "") as string ?? "");
        }
    }
    static bool Same(string left, string right) {
        return !String.IsNullOrWhiteSpace(left) && !String.IsNullOrWhiteSpace(right) &&
            String.Equals(left.TrimEnd('\\'),right.TrimEnd('\\'),StringComparison.OrdinalIgnoreCase);
    }
    static bool UserScope(string install, string user, string machine, string marker, string profile) {
        return machine == null && Same(user,install) && Same(marker,profile);
    }
    bool AllowClean() {
        try {
            string marker = Path.Combine(root, "user-data-location.txt");
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (String.IsNullOrEmpty(local) || !File.Exists(marker) ||
                (File.GetAttributes(marker) & FileAttributes.ReparsePoint) != 0 ||
                new FileInfo(marker).Length > 32768) return false;
            return UserScope(root, RegistrationPath(RegistryHive.CurrentUser,CoreId),
                RegistrationPath(RegistryHive.LocalMachine,CoreId), File.ReadAllText(marker).Trim(),
                Path.Combine(local, "NewRVCv2 Realtime Client"));
        } catch (Exception) { return false; }  // Preserve data when scope cannot be verified.
    }
    [DataContract]
    sealed class UpgradeState {
        [DataMember(Name="root",IsRequired=true)] public string Root { get; set; }
        [DataMember(Name="phase",IsRequired=true)] public string Phase { get; set; }
        [DataMember(Name="cleanup_complete",IsRequired=true)] public bool Cleaned { get; set; }
    }
    static bool Completed(Stream input, string install) {
        if(input.Length == 0 || input.Length > 16384) return false;
        var state = (UpgradeState)new DataContractJsonSerializer(typeof(UpgradeState)).ReadObject(input);
        return state != null && Same(state.Root, install) && state.Phase == "committed" && state.Cleaned;
    }
    static bool UpgradeComplete(string install) {
        string folder = install + ".upgrade-4.0";
        FileAttributes attr;
        try { attr = File.GetAttributes(folder); }
        catch(FileNotFoundException) { return true; }
        catch(DirectoryNotFoundException) { return true; }
        const FileAttributes mask = FileAttributes.Directory | FileAttributes.ReparsePoint;
        if ((attr & mask) != FileAttributes.Directory) return false;
        string path = Path.Combine(folder, "state.json");
        if ((File.GetAttributes(path) & mask) != 0) return false;
        using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete))
            return Completed(stream, install);
    }
    string BlockReason() {
        try {
            if (Same(root,RegistrationPath(RegistryHive.CurrentUser,AddonId)) ||
                Same(root,RegistrationPath(RegistryHive.LocalMachine,AddonId)))
                return T("Addon");
        } catch (Exception) {
            return T("Registration");
        }
        try { if (UpgradeComplete(root)) return ""; }
        catch (Exception) { /* Missing or damaged state must not allow removal. */ }
        return T("Upgrade");
    }

    // This small standalone window is compiled without the installation wizard.
    [System.Runtime.InteropServices.DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd,int attribute,ref int value,int size);
    void MatchCaption() {
        int background=SystemInformation.HighContrast?-1:ColorTranslator.ToWin32(BackColor);
        int text=SystemInformation.HighContrast?-1:ColorTranslator.ToWin32(ForeColor);
        try {
            if(DwmSetWindowAttribute(Handle,35,ref background,sizeof(int))>=0)
                DwmSetWindowAttribute(Handle,36,ref text,sizeof(int));
        } catch(DllNotFoundException){} catch(EntryPointNotFoundException){}
    }
    void StyleButton(Button control) {
        if(SystemInformation.HighContrast)return;
        control.FlatStyle=FlatStyle.Flat;
        control.UseVisualStyleBackColor=false;
        control.BackColor=Color.White;control.ForeColor=ForeColor;
        control.FlatAppearance.BorderColor=Color.FromArgb(197,207,220);
        control.FlatAppearance.MouseOverBackColor=Color.FromArgb(232,238,247);
        control.FlatAppearance.MouseDownBackColor=Color.FromArgb(199,213,233);
    }
    public UninstallWizard(string installRoot) {
        root=installRoot;
        language=ResolveLanguage(root);
        Text="Blackwhale RVCv2 Client — "+T("Uninstall");
        SuspendLayout();
        AutoScaleDimensions=new SizeF(96,96);
        AutoScaleMode=AutoScaleMode.Dpi;
        ClientSize=new Size(620,256); Font=new Font(FontFor(language),10);
        StartPosition=FormStartPosition.CenterScreen; FormBorderStyle=FormBorderStyle.FixedDialog;
        MaximizeBox=false; MinimizeBox=false; BackColor=Color.White;
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("app.ico")) Icon=new Icon(stream);
        ForeColor=SystemInformation.HighContrast?SystemColors.WindowText:Color.FromArgb(31,47,74);
        if(SystemInformation.HighContrast)BackColor=SystemColors.Window;
        HandleCreated+=(s,e)=>MatchCaption();
        SystemColorsChanged+=(s,e)=>{if(IsHandleCreated)MatchCaption();};
        StyleButton(proceed);StyleButton(cancel);
        if(!SystemInformation.HighContrast) {
            proceed.ForeColor=Color.FromArgb(179,53,41);
            proceed.FlatAppearance.MouseOverBackColor=Color.FromArgb(255,240,238);
            proceed.FlatAppearance.MouseDownBackColor=Color.FromArgb(252,218,215);
            Paint+=(s,e)=>{
                int top=clean.Visible ? (clean.Bottom+cancel.Top)/2 : cancel.Top-Math.Max(8,cancel.Height*4/9);
                using(var fill=new SolidBrush(Color.FromArgb(247,249,252)))e.Graphics.FillRectangle(fill,0,top,ClientSize.Width,ClientSize.Height-top);
                using(var edge=new Pen(Color.FromArgb(214,222,234)))e.Graphics.DrawLine(edge,0,top,ClientSize.Width,top);
            };
        }
        message.SetBounds(26,20,568,158);
        // Use word wrapping even when the host Windows locale is CJK.
        message.UseCompatibleTextRendering=clean.UseCompatibleTextRendering=true;
        message.UseMnemonic=false;
        string blocked=BlockReason();
        bool allowClean=blocked.Length==0 && AllowClean();
        if(blocked.Length==0)message.Text=T("Confirm")+(allowClean?"":"\n"+T("Keep"));
        clean.SetBounds(26,132,568,56);
        clean.Text=T("Clean");
        clean.Visible=allowClean;clean.Checked=false;
        if(allowClean)message.Height=108;
        progress.SetBounds(26,142,568,18);progress.Style=ProgressBarStyle.Marquee;progress.Visible=false;
        logPath.SetBounds(26,142,568,26);
        logPath.ReadOnly=true;logPath.Visible=false;
        proceed.Visible=blocked.Length==0;
        proceed.SetBounds(300,198,140,36);proceed.Text=T("Uninstall");
        cancel.SetBounds(454,198,140,36);cancel.Text=T("Cancel");
        proceed.Click+=async(s,e)=>await Remove();cancel.Click+=(s,e)=>Close();
        Controls.AddRange(new Control[]{message,clean,progress,logPath,proceed,cancel});
        // No AcceptButton/default button, including the completion/error state.
        ActiveControl=allowClean ? (Control)clean : cancel;
        FormClosing+=(s,e)=>{if(running)e.Cancel=true;};
        ResumeLayout();
        if(blocked.Length!=0)ShowBlocked(blocked);
    }
    // A blocked removal has no progress or cleanup controls. Fit the translated
    // explanation and its next step, including a late block after confirmation.
    void ShowBlocked(string reason) {
        clean.Visible=proceed.Visible=false;
        message.Text=reason;
        cancel.Text=T("Close");
        int height=message.GetPreferredSize(new Size(message.Width,0)).Height;
        int wrapped=TextRenderer.MeasureText(reason,message.Font,new Size(message.Width,Int32.MaxValue),
            TextFormatFlags.WordBreak|TextFormatFlags.NoPrefix).Height;
        message.Height=Math.Max(height,wrapped)+message.Font.Height/3;
        cancel.Top=message.Bottom+message.Top+cancel.Height/3;
        ClientSize=new Size(ClientSize.Width,cancel.Bottom+message.Top);
        ActiveControl=cancel;
    }
    static string Arguments(bool removeSettings,string log) {
        return "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG=\""+log+"\""+(removeSettings?" /CLEANUSERDATA":"");
    }
    static string Engine(string installRoot) {
        string marker=Path.Combine(installRoot,"uninstall-engine.txt");
        if(!File.Exists(marker))throw new FileNotFoundException("Uninstall engine information is missing.");
        string name=File.ReadAllText(marker).Trim();
        if(!System.Text.RegularExpressions.Regex.IsMatch(name,@"\Aunins[0-9]+\.exe\z",System.Text.RegularExpressions.RegexOptions.IgnoreCase))
            throw new InvalidDataException("Invalid uninstall engine name.");
        string path=Path.Combine(installRoot,name);
        if(!File.Exists(path))throw new FileNotFoundException("Uninstall engine is missing.");
        return path;
    }
    async Task Remove() {
        string blocked=BlockReason();
        if(blocked.Length!=0 || (clean.Checked && !AllowClean())) {
            ShowBlocked(blocked.Length!=0 ? blocked : T("Scope"));
            return;
        }
        running=true;proceed.Enabled=false;cancel.Enabled=false;clean.Visible=false;progress.Visible=true;
        bool removeSettings=clean.Checked;
        string log=null;
        message.Text=T("Removing");
        try {
            log=Path.Combine(Path.GetTempPath(),"Blackwhale-Uninstall-"+Guid.NewGuid().ToString("N")+".log");
            int code=await Task.Run(()=>{
                var start=new ProcessStartInfo(Engine(root),Arguments(removeSettings,log));
                start.UseShellExecute=true;start.WindowStyle=ProcessWindowStyle.Hidden;
                // Inno requests elevation itself if this was an all-users install.
                using(var process=Process.Start(start)){process.WaitForExit();return process.ExitCode;}
            });
            if(code==0)message.Text=T("Done");
            else ShowFailure("Failed",log);
        } catch(Exception ex) {
            Trace.TraceError(ex.ToString());
            string key=ex is FileNotFoundException||ex is InvalidDataException ? "Missing" :
                ex is UnauthorizedAccessException||ex is IOException ? "Startup" : "Failed";
            ShowFailure(key,log);
        } finally {
            running=false;progress.Visible=false;clean.Visible=false;proceed.Visible=false;
            cancel.Text=T("Close");cancel.Enabled=true;
        }
    }
    void ShowFailure(string key,string log) {
        message.Text=T(key);
        if(!File.Exists(log))return;
        message.Text+="\n\n"+T("Log");
        logPath.Text=log;
        logPath.AccessibleName=T("Log");
        logPath.Visible=true;
    }
    const string ScratchPrefix = "Blackwhale-Uninstall-";
    const string WorkerName = "Blackwhale Uninstall.exe";
    const string SessionKey = "BLACKWHALE_UNINSTALL_SESSION";
    static string ScratchDirectory(Guid id) {
        return Path.Combine(Path.GetTempPath(), ScratchPrefix + id.ToString("N"));
    }

    // Windows locks the running image. A short-lived system process waits for
    // this worker to exit. Never interpolate paths, remove recursively, or
    // sweep other sessions. A blocked cleanup must not prevent uninstallation.
    const string CleanupScript = @"
$ErrorActionPreference = 'Stop'
if ($env:BLACKWHALE_UNINSTALL_SESSION -cnotmatch '\A[0-9a-f]{32}\z') { exit 1 }
try {
    $owner = [Diagnostics.Process]::GetProcessById([int]$env:BLACKWHALE_UNINSTALL_OWNER)
    if (!$owner.WaitForExit(10000)) { exit 1 }
} catch [ArgumentException] { }
$dir = [IO.Path]::Combine([IO.Path]::GetTempPath(), '" + ScratchPrefix + @"' + $env:BLACKWHALE_UNINSTALL_SESSION)
$file = [IO.Path]::Combine($dir, '" + WorkerName + @"')
if ([IO.File]::GetAttributes($dir) -band [IO.FileAttributes]::ReparsePoint) { exit 1 }
if ([IO.File]::GetAttributes($file) -band [IO.FileAttributes]::ReparsePoint) { exit 1 }
$sha = [Security.Cryptography.SHA256]::Create()
$stream = [IO.File]::Open($file, 'Open', 'Read', 'Read, Delete')
try {
    $hash = [BitConverter]::ToString($sha.ComputeHash($stream))
    if ($hash -cne $env:BLACKWHALE_UNINSTALL_HASH) { exit 1 }
    [IO.File]::Delete($file)
} finally { $stream.Dispose(); $sha.Dispose() }
[IO.Directory]::Delete($dir, $false)
";
    static void ScheduleCleanup() {
        try {
            Guid id;
            if(!Guid.TryParseExact(Environment.GetEnvironmentVariable(SessionKey),"N",out id))return;
            string file=Assembly.GetExecutingAssembly().Location;
            if(!Same(file,Path.Combine(ScratchDirectory(id),WorkerName)))return;
            string system=Environment.SystemDirectory;
            var start=new ProcessStartInfo(Path.Combine(system,@"WindowsPowerShell\v1.0\powershell.exe"),
                "-NoProfile -NonInteractive -WindowStyle Hidden -Command \""+CleanupScript+"\""){
                WorkingDirectory=system, UseShellExecute=false, CreateNoWindow=true
            };
            start.EnvironmentVariables[SessionKey]=id.ToString("N");
            using(var owner=Process.GetCurrentProcess())
                start.EnvironmentVariables["BLACKWHALE_UNINSTALL_OWNER"]=owner.Id.ToString();
            using(var sha=System.Security.Cryptography.SHA256.Create())
            using(var stream=File.OpenRead(file))
                start.EnvironmentVariables["BLACKWHALE_UNINSTALL_HASH"]=BitConverter.ToString(sha.ComputeHash(stream));
            using(Process.Start(start)){}
        } catch(Exception ex) { Trace.TraceWarning("Uninstall cleanup unavailable: "+ex.Message); }
    }

    [STAThread] static void Main(string[] args) {
        Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
#if TEST
        if(args.Length==1&&args[0]=="--self-test") {
            string[] cultures={"en-GB","ko-KR","ja-JP","zh-SG","zh-Hant-HK","es-MX","pt-PT","ru-RU","fr-CA","de-AT"};
            if(cultures.Length!=Codes.Length||Detect("it-IT")!=0||Detect("zh-MO")!=4||Detect(null)!=0)
                throw new Exception("Invalid default language");
            for(int n=0;n<Codes.Length;++n) {
                if(Detect(cultures[n])!=n||Detect(Codes[n])!=n)throw new Exception("Unsupported language "+Codes[n]);
                foreach(var pair in Messages)if(pair.Value.Length!=Codes.Length||String.IsNullOrWhiteSpace(pair.Value[n]))
                    throw new Exception("Missing uninstall message "+pair.Key+" for "+Codes[n]);
            }
            if(!Arguments(true,@"E:\test log.txt").Contains(" /CLEANUSERDATA"))throw new Exception("Missing explicit cleanup flag");
            if(Arguments(false,@"E:\test.log").Contains("CLEANUSERDATA"))throw new Exception("Unexpected settings cleanup");
            string path=@"E:\QA\RVC", profile=@"E:\QA\User";
            if(!UserScope(path,path+"\\",null,profile,profile) ||
                UserScope(path,null,path,profile,profile) || UserScope(path,path,path,profile,profile) ||
                UserScope(path,path,null,"other",profile) || UserScope(path,null,null,profile,profile))
                throw new Exception("Cleanup must match the current user and user scope");
            foreach (bool ok in new [] { false, true }) {
                string json="{\"root\":\"test\",\"phase\":\"committed\",\"cleanup_complete\":"+(ok?"true":"false")+"}";
                using(var stream=new MemoryStream(System.Text.Encoding.UTF8.GetBytes(json))) {
                    if(Completed(stream,"test")!=ok)throw new Exception("Cleanup state mismatch");
                    stream.Position=0;
                    if(Completed(stream,"another"))throw new Exception("Wrong root");
                }
            }
            using(var form=new UninstallWizard(AppDomain.CurrentDomain.BaseDirectory)) {
                if(form.AcceptButton!=null||form.clean.Checked)throw new Exception("Unsafe defaults");
            }
            return;
        }
#endif
        try { Run(args); }
        catch(Exception ex) {
            Trace.TraceError(ex.ToString());
            int lang=ResolveLanguage(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location));
            MessageBox.Show(Messages["Startup"][lang],"Blackwhale RVCv2 Client — "+Messages["Uninstall"][lang],
                MessageBoxButtons.OK,MessageBoxIcon.Error);
            Environment.ExitCode=1;
        }
    }
    static void Run(string[] args) {
        if(args.Length==2&&args[0]=="--worker") {
            try {
                string root=Path.GetFullPath(args[1]);
                using(var form=new UninstallWizard(root))Application.Run(form);
            } finally { ScheduleCleanup(); }
            return;
        }
        // Release the installed executable before Inno deletes it.
        string source=Assembly.GetExecutingAssembly().Location;
        string installRoot=Path.GetDirectoryName(source);
        Guid id=Guid.NewGuid();
        string scratch=ScratchDirectory(id);
        string worker=Path.Combine(scratch,WorkerName);
        Directory.CreateDirectory(scratch);
        bool copied=false;
        try {
            File.Copy(source,worker,false);
            copied=true;
            var start=new ProcessStartInfo(worker,"--worker \""+installRoot+"\""){
                WorkingDirectory=Environment.SystemDirectory, UseShellExecute=false, CreateNoWindow=true
            };
            start.EnvironmentVariables[SessionKey]=id.ToString("N");
            using(Process.Start(start)){}
        } catch {
            try {
                if((File.GetAttributes(scratch) & FileAttributes.ReparsePoint)==0) {
                    if(copied)File.Delete(worker);
                    Directory.Delete(scratch,false);
                }
            } catch(IOException){} catch(UnauthorizedAccessException){}
            throw;
        }
    }
}

using System;
using System.Globalization;
using System.IO;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;

// Compiled into all three launchers. These messages must work without Python,
// Qt, the locale directory, or a complete installation. Only read on failure.
internal static class LauncherText
{
    internal enum Problem { Upgrade, Runtime, MissingProfile, Development, Startup }

    private static readonly string[] Codes = {
        "en_US", "ko_KR", "ja_JP", "zh_CN", "zh_TW", "es_ES", "pt_BR", "ru_RU", "fr_FR", "de_DE"
    };

    private static readonly string[][] Messages = {
        new[] {
            "The 4.0 upgrade is incomplete or cannot be verified. Wait for setup to finish. If interrupted, keep the recovery folder.",
            "4.0 업데이트 완료를 확인할 수 없습니다. 설치가 끝난 뒤 다시 실행하세요. 설치가 중단됐다면 복구 폴더를 보존하세요.",
            "4.0 への更新の完了を確認できませんでした。インストールが終了してから再度起動してください。中断された場合は復旧用フォルダーを残してください。",
            "无法确认 4.0 更新是否完成。请等待安装结束后再启动。如果安装中断，请保留恢复文件夹。",
            "無法確認 4.0 更新是否完成。請等安裝結束後再啟動。若安裝中斷，請保留復原資料夾。",
            "No se pudo confirmar que la actualización a la versión 4.0 haya finalizado. Espera a que termine la instalación. Si se interrumpió, conserva la carpeta de recuperación.",
            "Não foi possível confirmar a conclusão da atualização para a versão 4.0. Aguarde o fim da instalação. Se ela foi interrompida, mantenha a pasta de recuperação.",
            "Не удалось подтвердить завершение обновления до версии 4.0. Дождитесь окончания установки. Если она прервалась, сохраните папку восстановления.",
            "Impossible de confirmer la fin de la mise à jour vers la version 4.0. Attendez la fin de l’installation. Si elle a été interrompue, conservez le dossier de récupération.",
            "Der Abschluss des Updates auf 4.0 konnte nicht bestätigt werden. Warten Sie, bis die Installation abgeschlossen ist. Falls sie unterbrochen wurde, behalten Sie den Wiederherstellungsordner."
        },
        new[] {
            "The bundled runtime is missing. Please reinstall the client.",
            "필요한 실행 환경이 없습니다. 클라이언트를 다시 설치해 주세요.",
            "同梱のランタイムが見つかりません。クライアントを再インストールしてください。",
            "找不到随附的运行环境。请重新安装客户端。",
            "找不到隨附的執行環境。請重新安裝用戶端。",
            "Falta el entorno de ejecución incluido. Vuelve a instalar el cliente.",
            "O ambiente de execução incluído não foi encontrado. Reinstale o cliente.",
            "Встроенная среда выполнения не найдена. Переустановите клиент.",
            "L’environnement d’exécution fourni est introuvable. Réinstallez le client.",
            "Die mitgelieferte Laufzeitumgebung fehlt. Installieren Sie den Client erneut."
        },
        new[] {
            "Development profile rvc-build.json is missing. Release settings will not be opened.",
            "개발판 프로필 rvc-build.json이 없습니다. 정식판 설정은 열지 않습니다.",
            "開発版のプロファイル rvc-build.json が見つかりません。正式版の設定は開きません。",
            "找不到开发版配置文件 rvc-build.json。不会打开正式版设置。",
            "找不到開發版設定檔 rvc-build.json。不會開啟正式版設定。",
            "Falta el perfil de desarrollo rvc-build.json. No se abrirá la configuración de la versión estable.",
            "O perfil de desenvolvimento rvc-build.json não foi encontrado. As configurações da versão estável não serão abertas.",
            "Профиль версии для разработки rvc-build.json не найден. Настройки стабильной версии не будут открыты.",
            "Le profil de développement rvc-build.json est introuvable. Les paramètres de la version stable ne seront pas ouverts.",
            "Das Entwicklungsprofil rvc-build.json fehlt. Die Einstellungen der stabilen Version werden nicht geöffnet."
        },
        new[] {
            "The development client could not start. Check rvc-build.json and access to its data and cache folders. Release settings were not used.",
            "개발판을 시작하지 못했습니다. rvc-build.json과 데이터 및 캐시 폴더의 접근 권한을 확인해 주세요. 정식판 설정은 사용하지 않았습니다.",
            "開発版を起動できませんでした。rvc-build.json とデータおよびキャッシュフォルダーへのアクセス権を確認してください。正式版の設定は使用していません。",
            "无法启动开发版。请检查 rvc-build.json 以及数据和缓存文件夹的访问权限。未使用正式版设置。",
            "無法啟動開發版。請檢查 rvc-build.json 與資料及快取資料夾的存取權限。未使用正式版設定。",
            "No se pudo iniciar la versión de desarrollo. Comprueba rvc-build.json y el acceso a las carpetas de datos y caché. No se usó la configuración de la versión estable.",
            "Não foi possível iniciar a versão de desenvolvimento. Verifique o arquivo rvc-build.json e o acesso às pastas de dados e de cache. As configurações da versão estável não foram usadas.",
            "Не удалось запустить версию для разработки. Проверьте файл rvc-build.json и доступ к папкам данных и кэша. Настройки стабильной версии не использовались.",
            "Impossible de lancer la version de développement. Vérifiez rvc-build.json et les droits d’accès aux dossiers de données et de cache. Les paramètres de la version stable n’ont pas été utilisés.",
            "Die Entwicklungsversion konnte nicht gestartet werden. Prüfen Sie rvc-build.json und die Zugriffsrechte für die Daten- und Cacheordner. Die Einstellungen der stabilen Version wurden nicht verwendet."
        },
        new[] {
            "The client could not start. Check the installation files and permissions.",
            "클라이언트를 시작하지 못했습니다. 설치 파일과 접근 권한을 확인해 주세요.",
            "クライアントを起動できませんでした。インストールされたファイルとアクセス権を確認してください。",
            "无法启动客户端。请检查安装文件和访问权限。",
            "無法啟動用戶端。請檢查安裝檔案與存取權限。",
            "No se pudo iniciar el cliente. Comprueba los archivos de instalación y los permisos de acceso.",
            "Não foi possível iniciar o cliente. Verifique os arquivos de instalação e as permissões de acesso.",
            "Не удалось запустить клиент. Проверьте файлы установки и права доступа.",
            "Impossible de lancer le client. Vérifiez les fichiers d’installation et les droits d’accès.",
            "Der Client konnte nicht gestartet werden. Prüfen Sie die Installationsdateien und Zugriffsrechte."
        }
    };

    [DataContract]
    private sealed class LanguageSetting
    {
        [DataMember(Name = "language")] public string Language { get; set; }
    }

    [DataContract]
    private sealed class Profile
    {
        [DataMember(Name = "version")] public int Version { get; set; }
        [DataMember(Name = "channel")] public string Channel { get; set; }
        [DataMember(Name = "data_root")] public string Data { get; set; }
    }

    private static T Read<T>(string folder, string name) where T : class
    {
        if (String.IsNullOrEmpty(folder)) return null;
        string path = Path.Combine(folder, name);
        try
        {
            const int limit = 1024 * 1024;
            if (!File.Exists(path) || (File.GetAttributes(folder) & FileAttributes.ReparsePoint) != 0 ||
                (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) return null;
            using (var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            {
                if (file.Length == 0 || file.Length > limit) return null;
                using (var reader = new BinaryReader(file))
                {
                    byte[] data = reader.ReadBytes((int)file.Length);
                    int offset = data.Length >= 3 && data[0] == 0xef && data[1] == 0xbb && data[2] == 0xbf ? 3 : 0;
                    using (var input = new MemoryStream(data, offset, data.Length - offset))
                        return (T)new DataContractJsonSerializer(typeof(T)).ReadObject(input);
                }
            }
        }
        catch (Exception) { return null; } // Missing, busy or malformed settings never mask the original error.
    }

    private static int Saved(string folder, string file)
    {
        var state = Read<LanguageSetting>(folder, file);
        if (state == null || state.Language == null) return -1;
        string value = state.Language.Replace('-', '_');
        return Array.FindIndex(Codes, code => String.Equals(code, value, StringComparison.OrdinalIgnoreCase));
    }

    private static int Detect(string name)
    {
        string tag = (name ?? "").Replace('_', '-').ToLowerInvariant();
        string primary = tag.Split('-')[0];
        if (primary == "zh")
            return tag.Contains("hant") || tag.EndsWith("-tw") || tag.EndsWith("-hk") || tag.EndsWith("-mo") ? 4 : 3;
        int index = Array.FindIndex(Codes, code => code.StartsWith(primary + "_", StringComparison.Ordinal));
        return index < 0 ? 0 : index;
    }

    private static bool ContainsFolder(string parent, string path)
    {
        string prefix = Path.GetFullPath(parent).TrimEnd('\\') + "\\";
        return (Path.GetFullPath(path).TrimEnd('\\') + "\\").StartsWith(prefix, StringComparison.OrdinalIgnoreCase);
    }

    internal static int SelectLanguage(string root, bool development, string localData, string culture)
    {
        try
        {
            string release = String.IsNullOrEmpty(localData) ? null : Path.Combine(localData, "NewRVCv2 Realtime Client");
            string folder = release;
            if (development)
            {
                // Never consult release preferences or installation markers for a development launch.
                var profile = Read<Profile>(root, "rvc-build.json");
                if (profile == null || profile.Version != 1 || profile.Channel != "development" ||
                    String.IsNullOrWhiteSpace(profile.Data)) return Detect(culture);
                folder = profile.Data.Replace('/', '\\');
                if (folder.Length < 4 || folder[1] != ':' || folder[2] != '\\' ||
                    ContainsFolder(root, folder) || ContainsFolder(folder, root) ||
                    (release != null && (ContainsFolder(release, folder) || ContainsFolder(folder, release))))
                    return Detect(culture);
            }
            int index = Saved(folder, "ui_state.json");
            if (index < 0 && !development) index = Saved(root, "install-language.json");
            if (index >= 0) return index;
        }
        catch (Exception) { }
        return Detect(culture);
    }

    internal static string Get(Problem problem, bool development = false)
    {
        string culture = CultureInfo.CurrentUICulture.Name;
        int index = Detect(culture);
        try
        {
            index = SelectLanguage(AppDomain.CurrentDomain.BaseDirectory, development,
                                   Environment.GetEnvironmentVariable("LOCALAPPDATA"), culture);
        }
        catch (Exception) { }
        return Messages[(int)problem][index];
    }

    internal static string Failure(Exception error, bool development = false)
    {
        var file = error as FileNotFoundException;
        if (file != null && file.FileName == "rvc-build.json") return Get(Problem.MissingProfile, true);
        if (file != null && file.FileName != null && Path.GetFileName(file.FileName) == "python314.dll")
            return Get(Problem.Runtime, development);
        var native = error as System.ComponentModel.Win32Exception;
        int code = native == null ? error.HResult : native.NativeErrorCode;
        return Get(Problem.Startup, development) + Environment.NewLine + "0x" + code.ToString("X8", CultureInfo.InvariantCulture);
    }
}

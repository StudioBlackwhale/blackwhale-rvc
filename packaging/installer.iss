#ifndef Payload
  #error Payload directory must be specified
#endif
#ifndef Output
  #error Output directory must be specified
#endif
#ifdef AutoUpgrade
  #ifndef UpgradeInputs
    #error AutoUpgrade requires the verified previous and current manifests
  #endif
#endif
#include "vendor_hash.iss"

[Setup]
AppId={{7E53C144-BC6A-4A78-B163-9B791AC4A7A0}
AppName=Blackwhale RVCv2 Client
AppVersion=4.0
AppPublisher=Studio Blackwhale
AppCopyright=© 2026 Studio Blackwhale · MIT-licensed code
DefaultDirName={autopf}\Blackwhale RVCv2 Client
DefaultGroupName=Blackwhale RVCv2 Client
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#Output}
OutputBaseFilename=Blackwhale-RVCv2-Client-4.0-Setup
SetupIconFile={#Payload}\rvc_ui_layout_prototype\app_icon_outlined.ico
UninstallDisplayIcon={app}\BlackwhaleRVC.exe
VersionInfoDescription=Blackwhale RVCv2 Client Setup
VersionInfoProductName=Blackwhale RVCv2 Client
VersionInfoVersion=4.0.0.0
#ifdef SingleSlice
DiskSpanning=yes
DiskSliceSize=max
#endif
Compression=lzma2/fast
SolidCompression=yes
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=8
LZMADictionarySize=32768
WizardStyle=modern
WizardSizePercent=110
LicenseFile={#Payload}\COPYRIGHT-NOTICE.txt
CloseApplications=no
RestartApplications=no
AppMutex=BlackwhaleRVCv2Client
SetupMutex=Global\BlackwhaleRVCv2Setup-4.0
Uninstallable=yes
DisableDirPage=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"
Name: "zh_CN"; MessagesFile: "zh_CN.isl"
Name: "zh_TW"; MessagesFile: "zh_TW.isl"
Name: "es_ES"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "pt_BR"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
Name: "ru_RU"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "fr_FR"; MessagesFile: "compiler:Languages\French.isl"
Name: "de_DE"; MessagesFile: "compiler:Languages\German.isl"

[CustomMessages]
english.ExistingInstall=Setup cannot safely use this folder. Check the installed version, location and installation scope.
korean.ExistingInstall=기존 설치를 덮어쓸 수 없습니다. 기존 파일은 보존하고 설치 버전과 폴더를 확인하세요.
japanese.ExistingInstall=既存のインストールは上書きできません。バージョンとフォルダーを確認してください。
es_ES.ExistingInstall=No se puede usar esta carpeta de forma segura. Comprueba la versión instalada, la ubicación y el ámbito de instalación.
pt_BR.ExistingInstall=Não é seguro usar esta pasta. Confira a versão instalada, o local e o escopo da instalação.
ru_RU.ExistingInstall=Нельзя безопасно использовать эту папку. Проверьте версию, путь и область установки.
fr_FR.ExistingInstall=Ce dossier ne peut pas être utilisé en toute sécurité. Vérifiez la version installée, l’emplacement et le périmètre d’installation.
de_DE.ExistingInstall=Dieser Ordner kann nicht sicher verwendet werden. Prüfen Sie Version, Pfad und Installationsbereich.
zh_CN.ExistingInstall=无法安全使用此文件夹。请检查已安装的版本、位置和安装范围。
zh_TW.ExistingInstall=無法安全使用此資料夾。請檢查已安裝的版本、位置和安裝範圍。
#ifdef AutoUpgrade
english.UpgradeLabel=Update to 4.0
korean.UpgradeLabel=4.0으로 업데이트
japanese.UpgradeLabel=4.0 に更新
es_ES.UpgradeLabel=Actualizar a 4.0
pt_BR.UpgradeLabel=Atualizar para 4.0
ru_RU.UpgradeLabel=Обновление до 4.0
fr_FR.UpgradeLabel=Mise à jour vers la version 4.0
de_DE.UpgradeLabel=Update auf 4.0
zh_CN.UpgradeLabel=更新至 4.0
zh_TW.UpgradeLabel=更新至 4.0
english.InstalledVersion=Version 4.0 is already registered. Setup will not overwrite it.
korean.InstalledVersion=4.0이 이미 설치되어 있어 덮어쓰지 않습니다.
japanese.InstalledVersion=4.0 は既にインストールされているため上書きしません。
es_ES.InstalledVersion=La versión 4.0 ya está registrada. No se sobrescribirá.
pt_BR.InstalledVersion=A versão 4.0 já está registrada e não será substituída.
ru_RU.InstalledVersion=Версия 4.0 уже зарегистрирована и не будет перезаписана.
fr_FR.InstalledVersion=La version 4.0 est déjà enregistrée. Elle ne sera pas remplacée.
de_DE.InstalledVersion=Version 4.0 ist bereits registriert und wird nicht überschrieben.
zh_CN.InstalledVersion=已注册 4.0 版，不会将其覆盖。
zh_TW.InstalledVersion=已登錄 4.0 版，系統不會覆寫。
english.PendingDriver=Launch the existing client to finish pending audio setup before updating.
korean.PendingDriver=기존 프로그램을 실행해 보류된 오디오 설정을 마친 뒤 업데이트하세요.
japanese.PendingDriver=更新前に既存のアプリを起動し、保留中のオーディオ設定を完了してください。
es_ES.PendingDriver=Abre el cliente instalado para terminar de configurar el audio antes de actualizar.
pt_BR.PendingDriver=Abra o cliente instalado para concluir a configuração de áudio antes de atualizar.
ru_RU.PendingDriver=Перед обновлением запустите установленный клиент, чтобы завершить настройку звука.
fr_FR.PendingDriver=Avant la mise à jour, lancez le client installé pour terminer la configuration audio.
de_DE.PendingDriver=Starten Sie vor dem Update den installierten Client, um die Audioeinrichtung abzuschließen.
zh_CN.PendingDriver=请先启动现有客户端，完成音频设置后再更新。
zh_TW.PendingDriver=請先啟動現有用戶端，完成音訊設定後再更新。
english.CleanupPending=Version 4.0 is installed. Some files from the previous version could not be removed. Keep the recovery folder.
korean.CleanupPending=4.0 설치를 완료했습니다. 이전 버전의 일부 파일을 지우지 못했습니다. 복구 폴더를 보존해 주세요.
japanese.CleanupPending=4.0 をインストールしました。古いファイルの一部を削除できませんでした。復旧フォルダーを保持してください。
es_ES.CleanupPending=Se instaló la versión 4.0. No se pudieron eliminar algunos archivos de la versión anterior. Conserva la carpeta de recuperación.
pt_BR.CleanupPending=A versão 4.0 foi instalada. Alguns arquivos da versão anterior não foram removidos. Mantenha a pasta de recuperação.
ru_RU.CleanupPending=Версия 4.0 установлена. Некоторые файлы предыдущей версии не удалось удалить. Сохраните папку восстановления.
fr_FR.CleanupPending=La version 4.0 est installée. Certains fichiers de l’ancienne version n’ont pas pu être supprimés. Conservez le dossier de récupération.
de_DE.CleanupPending=Version 4.0 ist installiert. Einige Dateien der Vorgängerversion konnten nicht entfernt werden. Behalten Sie den Wiederherstellungsordner.
zh_CN.CleanupPending=已安装 4.0 版。无法删除旧版本的部分文件，请保留恢复文件夹。
zh_TW.CleanupPending=已安裝 4.0 版。無法刪除舊版的部分檔案，請保留復原資料夾。
#endif
english.UninstallBlocked=Remove the Chatterbox add-on first. If an update was interrupted, rerun the same installer to finish recovery before removing the client.
korean.UninstallBlocked=Chatterbox 추가팩을 먼저 제거하세요. 업데이트가 중단됐다면 같은 설치 파일로 복구를 마친 뒤 본체를 제거하세요.
japanese.UninstallBlocked=Chatterbox アドオンを先に削除してください。更新が中断された場合は同じインストーラーで復旧後に削除してください。
es_ES.UninstallBlocked=Desinstala primero el complemento Chatterbox. Si se interrumpió una actualización, vuelve a ejecutar el mismo instalador para completar la recuperación antes de desinstalar el cliente.
pt_BR.UninstallBlocked=Remova primeiro o complemento Chatterbox. Se uma atualização foi interrompida, execute o mesmo instalador novamente para concluir a recuperação antes de remover o cliente.
ru_RU.UninstallBlocked=Сначала удалите дополнение Chatterbox. Если обновление было прервано, перед удалением клиента снова запустите тот же установщик, чтобы завершить восстановление.
fr_FR.UninstallBlocked=Désinstallez d’abord le module Chatterbox. Si une mise à jour a été interrompue, relancez le même programme d’installation pour terminer la récupération avant de désinstaller le client.
de_DE.UninstallBlocked=Entfernen Sie zuerst das Chatterbox-Zusatzpaket. Bei einem unterbrochenen Update schließen Sie die Wiederherstellung mit demselben Installationsprogramm ab, bevor Sie den Client entfernen.
zh_CN.UninstallBlocked=请先移除 Chatterbox 扩展包。如果更新曾中断，请再次运行同一安装程序完成恢复后再卸载客户端。
zh_TW.UninstallBlocked=請先移除 Chatterbox 擴充套件。若更新曾中斷，請再次執行同一安裝程式完成復原後，再解除安裝用戶端。
english.VirtualAudio=Virtual audio
english.CableTask=Set up VB-CABLE if missing. Keep existing device names.
english.DesktopTask=Create a desktop shortcut
english.OpenClient=Open Blackwhale RVCv2 Client
korean.VirtualAudio=가상 오디오
korean.CableTask=VB-CABLE이 없으면 설정합니다. 기존 장치 이름은 유지합니다.
korean.DesktopTask=바탕 화면에 바로가기 만들기
korean.OpenClient=Blackwhale RVCv2 Client 실행
japanese.VirtualAudio=仮想オーディオ
es_ES.VirtualAudio=Audio virtual
pt_BR.VirtualAudio=Áudio virtual
ru_RU.VirtualAudio=Виртуальный звук
fr_FR.VirtualAudio=Audio virtuel
de_DE.VirtualAudio=Virtuelles Audio
zh_CN.VirtualAudio=虚拟音频
zh_TW.VirtualAudio=虛擬音訊
japanese.CableTask=VB-CABLE がない場合に設定します。現在のデバイス名は変更しません。
es_ES.CableTask=Configurar VB-CABLE si falta. Mantener los nombres actuales de los dispositivos.
pt_BR.CableTask=Configurar o VB-CABLE se necessário. Manter os nomes dos dispositivos.
ru_RU.CableTask=Настроить VB-CABLE, если он отсутствует. Сохранить имена устройств.
fr_FR.CableTask=Configurer VB-CABLE s’il est absent. Conserver les noms des périphériques.
de_DE.CableTask=VB-CABLE bei Bedarf einrichten. Gerätenamen beibehalten.
zh_CN.CableTask=如未安装 VB-CABLE 则进行设置，保留现有设备名称。
zh_TW.CableTask=若未安裝 VB-CABLE 則進行設定，保留現有裝置名稱。
japanese.DesktopTask=デスクトップにショートカットを作成
es_ES.DesktopTask=Crear un acceso directo en el escritorio
pt_BR.DesktopTask=Criar um atalho na área de trabalho
ru_RU.DesktopTask=Создать ярлык на рабочем столе
fr_FR.DesktopTask=Créer un raccourci sur le Bureau
de_DE.DesktopTask=Desktopverknüpfung erstellen
zh_CN.DesktopTask=创建桌面快捷方式
zh_TW.DesktopTask=建立桌面捷徑
japanese.OpenClient=Blackwhale RVCv2 Client を起動
es_ES.OpenClient=Abrir Blackwhale RVCv2 Client
pt_BR.OpenClient=Abrir o Blackwhale RVCv2 Client
ru_RU.OpenClient=Запустить Blackwhale RVCv2 Client
fr_FR.OpenClient=Ouvrir Blackwhale RVCv2 Client
de_DE.OpenClient=Blackwhale RVCv2 Client öffnen
zh_CN.OpenClient=打开 Blackwhale RVCv2 Client
zh_TW.OpenClient=開啟 Blackwhale RVCv2 Client

english.CableCheck=Check for VB-CABLE. Use official Blackwhale Setup to install a new driver.
korean.CableCheck=VB-CABLE을 확인합니다. 새 드라이버가 필요하면 공식 Blackwhale 설치 프로그램을 사용하세요.
japanese.CableCheck=VB-CABLE を確認します。新規導入には公式 Blackwhale セットアップを使用してください。
es_ES.CableCheck=Comprobar VB-CABLE. Para instalar un controlador nuevo, usa el instalador oficial de Blackwhale.
pt_BR.CableCheck=Verificar o VB-CABLE. Use o instalador oficial do Blackwhale para instalar um novo driver.
ru_RU.CableCheck=Проверить VB-CABLE. Для установки драйвера используйте официальный установщик Blackwhale.
fr_FR.CableCheck=Vérifier VB-CABLE. Pour un nouveau pilote, utilisez le programme d’installation officiel de Blackwhale.
de_DE.CableCheck=VB-CABLE prüfen. Neue Treiber mit dem offiziellen Blackwhale-Installationsprogramm installieren.
zh_CN.CableCheck=检查 VB-CABLE。如需新驱动程序，请使用 Blackwhale 官方安装程序。
zh_TW.CableCheck=檢查 VB-CABLE。如需新驅動程式，請使用 Blackwhale 官方安裝程式。
english.CableUseSetup=VB-CABLE is missing. Install the driver from VB-Audio before using virtual audio.
korean.CableUseSetup=VB-CABLE이 없습니다. 가상 오디오를 사용하려면 VB-Audio의 드라이버를 설치하세요.
japanese.CableUseSetup=VB-CABLE がありません。仮想オーディオを使うには VB-Audio のドライバーをインストールしてください。
es_ES.CableUseSetup=Falta VB-CABLE. Instala el controlador de VB-Audio antes de usar el audio virtual.
pt_BR.CableUseSetup=O VB-CABLE não foi encontrado. Instale o driver da VB-Audio antes de usar o áudio virtual.
ru_RU.CableUseSetup=VB-CABLE не найден. Для виртуального звука установите драйвер от VB-Audio.
fr_FR.CableUseSetup=VB-CABLE est absent. Installez le pilote de VB-Audio avant d’utiliser l’audio virtuel.
de_DE.CableUseSetup=VB-CABLE fehlt. Installieren Sie vor der Verwendung von virtuellem Audio den Treiber von VB-Audio.
zh_CN.CableUseSetup=缺少 VB-CABLE。请先安装 VB-Audio 提供的驱动程序再使用虚拟音频。
zh_TW.CableUseSetup=缺少 VB-CABLE。請先安裝 VB-Audio 提供的驅動程式再使用虛擬音訊。
english.CableInvalid=VB-CABLE verification failed. The driver was not installed.
korean.CableInvalid=VB-CABLE 파일 검증에 실패해 드라이버를 설치하지 않았습니다.
japanese.CableInvalid=VB-CABLE のファイルを検証できなかったため、ドライバーをインストールしませんでした。
es_ES.CableInvalid=No se pudo verificar VB-CABLE. El controlador no se instaló.
pt_BR.CableInvalid=Não foi possível verificar o VB-CABLE. O driver não foi instalado.
ru_RU.CableInvalid=Не удалось проверить VB-CABLE. Драйвер не установлен.
fr_FR.CableInvalid=Échec de la vérification de VB-CABLE. Le pilote n’a pas été installé.
de_DE.CableInvalid=VB-CABLE konnte nicht überprüft werden. Der Treiber wurde nicht installiert.
zh_CN.CableInvalid=VB-CABLE 验证失败，未安装驱动程序。
zh_TW.CableInvalid=VB-CABLE 驗證失敗，未安裝驅動程式。
english.AudioPending=The client is installed. Audio detection will run again on the next launch.
korean.AudioPending=클라이언트가 설치되었습니다. 다음 실행 시 오디오 장치를 다시 확인합니다.
japanese.AudioPending=クライアントをインストールしました。次回起動時にオーディオデバイスを再確認します。
es_ES.AudioPending=Se instaló el cliente. Al volver a abrirlo, se intentará detectar los dispositivos de audio de nuevo.
pt_BR.AudioPending=O cliente foi instalado. Os dispositivos de áudio serão detectados novamente na próxima inicialização.
ru_RU.AudioPending=Клиент установлен. Поиск аудиоустройств повторится при следующем запуске.
fr_FR.AudioPending=Le client est installé. La détection des périphériques audio reprendra au prochain lancement.
de_DE.AudioPending=Der Client ist installiert. Beim nächsten Start wird erneut nach Audiogeräten gesucht.
zh_CN.AudioPending=客户端已安装。下次启动时将重新检测音频设备。
zh_TW.AudioPending=用戶端已安裝。下次啟動時會重新偵測音訊裝置。
english.AudioDetect=Audio device detection failed. No driver was installed or removed.
korean.AudioDetect=장치를 확인하지 못했습니다. 드라이버를 설치하거나 제거하지 않았습니다.
japanese.AudioDetect=デバイスを検出できませんでした。ドライバーの追加や削除は行っていません。
es_ES.AudioDetect=No se detectaron los dispositivos de audio. No se instaló ni quitó ningún controlador.
pt_BR.AudioDetect=Falha ao detectar dispositivos de áudio. Nenhum driver foi instalado ou removido.
ru_RU.AudioDetect=Ошибка поиска аудиоустройств. Драйверы не устанавливались и не удалялись.
fr_FR.AudioDetect=Échec de la détection des périphériques audio. Aucun pilote n’a été installé ou supprimé.
de_DE.AudioDetect=Audiogeräte konnten nicht erkannt werden. Es wurden keine Treiber installiert oder entfernt.
zh_CN.AudioDetect=音频设备检测失败。未安装或移除任何驱动程序。
zh_TW.AudioDetect=音訊裝置偵測失敗。未安裝或移除任何驅動程式。
english.AudioDefaults=Could not save the default audio devices. The driver was not installed.
korean.AudioDefaults=기본 오디오 장치를 기록하지 못해 드라이버를 설치하지 않았습니다.
japanese.AudioDefaults=既定のオーディオデバイスを保存できなかったため、ドライバーをインストールしませんでした。
es_ES.AudioDefaults=No se pudieron guardar los dispositivos de audio predeterminados. El controlador no se instaló.
pt_BR.AudioDefaults=Não foi possível salvar os dispositivos de áudio padrão. O driver não foi instalado.
ru_RU.AudioDefaults=Не удалось сохранить сведения об аудиоустройствах по умолчанию. Драйвер не установлен.
fr_FR.AudioDefaults=Impossible d’enregistrer les périphériques audio par défaut. Le pilote n’a pas été installé.
de_DE.AudioDefaults=Die Standardaudiogeräte konnten nicht gespeichert werden. Der Treiber wurde nicht installiert.
zh_CN.AudioDefaults=无法保存默认音频设备，未安装驱动程序。
zh_TW.AudioDefaults=無法儲存預設音訊裝置，未安裝驅動程式。
english.CableCancelled=VB-CABLE setup was cancelled or could not start.
korean.CableCancelled=VB-CABLE 설치를 취소했거나 시작하지 못했습니다.
japanese.CableCancelled=VB-CABLE のインストールがキャンセルされたか開始できませんでした。
es_ES.CableCancelled=La instalación de VB-CABLE se canceló o no se pudo iniciar.
pt_BR.CableCancelled=A instalação do VB-CABLE foi cancelada ou não pôde ser iniciada.
ru_RU.CableCancelled=Установка VB-CABLE отменена или не запустилась.
fr_FR.CableCancelled=L’installation de VB-CABLE a été annulée ou n’a pas pu démarrer.
de_DE.CableCancelled=Die Installation von VB-CABLE wurde abgebrochen oder konnte nicht gestartet werden.
zh_CN.CableCancelled=VB-CABLE 安装已取消或无法启动。
zh_TW.CableCancelled=VB-CABLE 安裝已取消或無法啟動。
english.CableRestart=Restart Windows and launch the client to detect VB-CABLE again.
korean.CableRestart=Windows를 재시작하고 프로그램을 실행해 VB-CABLE을 다시 감지하세요.
japanese.CableRestart=Windows を再起動し、クライアントを開いて VB-CABLE を再検出してください。
es_ES.CableRestart=Reinicia Windows y abre el cliente para volver a detectar VB-CABLE.
pt_BR.CableRestart=Reinicie o Windows e abra o cliente para detectar o VB-CABLE novamente.
ru_RU.CableRestart=Перезапустите Windows и запустите клиент, чтобы снова обнаружить VB-CABLE.
fr_FR.CableRestart=Redémarrez Windows et lancez le client pour détecter à nouveau VB-CABLE.
de_DE.CableRestart=Starten Sie Windows neu und öffnen Sie den Client, um VB-CABLE erneut zu erkennen.
zh_CN.CableRestart=请重启 Windows 并启动客户端以重新检测 VB-CABLE。
zh_TW.CableRestart=請重新啟動 Windows，再開啟用戶端以重新偵測 VB-CABLE。
english.AudioRestore=Default audio device restoration is incomplete. The saved settings were retained.
korean.AudioRestore=기본 오디오 장치 복원이 끝나지 않아 원래 설정을 보존했습니다.
japanese.AudioRestore=既定のオーディオデバイスの復元が完了していないため、元の設定を保持しました。
es_ES.AudioRestore=No se terminaron de restaurar los dispositivos de audio predeterminados. Se mantuvo la configuración guardada.
pt_BR.AudioRestore=A restauração dos dispositivos de áudio padrão está incompleta. As configurações salvas foram mantidas.
ru_RU.AudioRestore=Восстановление аудиоустройств по умолчанию не завершено. Сохранённые настройки не изменены.
fr_FR.AudioRestore=Restauration incomplète des périphériques audio par défaut. Les paramètres enregistrés sont conservés.
de_DE.AudioRestore=Die Standardaudiogeräte wurden nicht vollständig wiederhergestellt. Die gespeicherten Einstellungen bleiben erhalten.
zh_CN.AudioRestore=默认音频设备尚未完全恢复，已保留保存的设置。
zh_TW.AudioRestore=預設音訊裝置尚未完全還原，已保留儲存的設定。
english.CableVerify=Restart Windows after installing a driver. For existing devices, check that VB-CABLE is enabled in Sound settings.
korean.CableVerify=VB-CABLE 장치가 준비되지 않았습니다. 새 드라이버 설치 후에는 재부팅하고, 기존 장치는 Windows 소리 설정에서 활성화 여부를 확인하세요.
japanese.CableVerify=ドライバーのインストール後は Windows を再起動してください。既存のデバイスはサウンド設定で VB-CABLE が有効か確認してください。
es_ES.CableVerify=Si instalaste el controlador, reinicia Windows. Si el dispositivo ya estaba instalado, verifica que VB-CABLE esté habilitado en la configuración de sonido.
pt_BR.CableVerify=Reinicie o Windows após instalar o driver. Se o dispositivo já estava instalado, verifique se o VB-CABLE está ativado nas configurações de som.
ru_RU.CableVerify=После установки драйвера перезапустите Windows. Для существующих устройств проверьте, включён ли VB-CABLE в параметрах звука.
fr_FR.CableVerify=Après l’installation d’un pilote, redémarrez Windows. Pour les périphériques existants, vérifiez que VB-CABLE est activé dans les paramètres audio.
de_DE.CableVerify=Starten Sie Windows nach der Treiberinstallation neu. Prüfen Sie bei vorhandenen Geräten, ob VB-CABLE in den Soundeinstellungen aktiviert ist.
zh_CN.CableVerify=安装驱动程序后请重启 Windows。对于现有设备，请检查声音设置中是否已启用 VB-CABLE。
zh_TW.CableVerify=安裝驅動程式後請重新啟動 Windows。若裝置已存在，請確認音效設定中已啟用 VB-CABLE。
english.RemoveTitle=Uninstall Blackwhale RVCv2
korean.RemoveTitle=Blackwhale RVCv2 제거
japanese.RemoveTitle=Blackwhale RVCv2 のアンインストール
es_ES.RemoveTitle=Desinstalar Blackwhale RVCv2
pt_BR.RemoveTitle=Desinstalar o Blackwhale RVCv2
ru_RU.RemoveTitle=Удаление Blackwhale RVCv2
fr_FR.RemoveTitle=Désinstaller Blackwhale RVCv2
de_DE.RemoveTitle=Blackwhale RVCv2 deinstallieren
zh_CN.RemoveTitle=卸载 Blackwhale RVCv2
zh_TW.RemoveTitle=解除安裝 Blackwhale RVCv2
english.RemoveInfo=Uninstall the client. The VB-CABLE driver, your models and recordings will be kept.
korean.RemoveInfo=프로그램을 제거합니다. VB-CABLE 드라이버와 사용자 모델·녹음 파일은 유지합니다.
japanese.RemoveInfo=クライアントを削除します。VB-CABLE ドライバー、ユーザーのモデルと録音は保持します。
es_ES.RemoveInfo=Se desinstalará el cliente. Se conservarán el controlador VB-CABLE, tus modelos y las grabaciones.
pt_BR.RemoveInfo=O cliente será removido. O driver VB-CABLE, seus modelos e as gravações serão mantidos.
ru_RU.RemoveInfo=Клиент будет удалён. Драйвер VB-CABLE, ваши модели и записи сохранятся.
fr_FR.RemoveInfo=Le client sera désinstallé. Le pilote VB-CABLE, vos modèles et vos enregistrements seront conservés.
de_DE.RemoveInfo=Der Client wird deinstalliert. Der VB-CABLE-Treiber, Ihre Modelle und Aufnahmen bleiben erhalten.
zh_CN.RemoveInfo=将卸载客户端。VB-CABLE 驱动程序、模型和录音将保留。
zh_TW.RemoveInfo=將解除安裝用戶端，並保留 VB-CABLE 驅動程式、模型和錄音。
english.RemoveExtra=Also delete settings, presets, logs, caches and recovery history
korean.RemoveExtra=설정·프리셋·로그·캐시·복구 기록도 삭제
japanese.RemoveExtra=設定、プリセット、ログ、キャッシュ、復旧履歴も削除する
es_ES.RemoveExtra=Eliminar también configuración, preajustes, registros, cachés e historial de recuperación
pt_BR.RemoveExtra=Excluir também configurações, predefinições, logs, caches e histórico de recuperação
ru_RU.RemoveExtra=Также удалить настройки, пресеты, журналы, кеш и историю восстановления
fr_FR.RemoveExtra=Supprimer aussi paramètres, préréglages, journaux, caches et historique de récupération
de_DE.RemoveExtra=Auch Einstellungen, Presets, Protokolle, Caches und Wiederherstellungsverlauf löschen
zh_CN.RemoveExtra=同时删除设置、预设、日志、缓存和恢复历史记录
zh_TW.RemoveExtra=一併刪除設定、預設組、記錄、快取和復原歷程
english.KeepProfiles=All-users installations keep individual user profiles.
korean.KeepProfiles=전체 사용자 설치에서는 각 사용자 프로필을 보존합니다.
japanese.KeepProfiles=すべてのユーザー向けのインストールでは、各ユーザープロファイルを保持します。
es_ES.KeepProfiles=Las instalaciones para todos los usuarios conservan cada perfil.
pt_BR.KeepProfiles=Instalações para todos os usuários mantêm cada perfil.
ru_RU.KeepProfiles=При установке для всех пользователей профили сохраняются.
fr_FR.KeepProfiles=L’installation pour tous les utilisateurs conserve chaque profil.
de_DE.KeepProfiles=Bei einer Installation für alle Benutzer bleiben die Profile erhalten.
zh_CN.KeepProfiles=为所有用户安装时保留各个用户的个人配置。
zh_TW.KeepProfiles=為所有使用者安裝時，會保留各使用者的個人設定。
english.RemoveProceed=Continue
korean.RemoveProceed=계속
japanese.RemoveProceed=続行
es_ES.RemoveProceed=Continuar
pt_BR.RemoveProceed=Continuar
ru_RU.RemoveProceed=Продолжить
fr_FR.RemoveProceed=Continuer
de_DE.RemoveProceed=Weiter
zh_CN.RemoveProceed=继续
zh_TW.RemoveProceed=繼續
english.RemoveCancel=Cancel
korean.RemoveCancel=취소
japanese.RemoveCancel=キャンセル
es_ES.RemoveCancel=Cancelar
pt_BR.RemoveCancel=Cancelar
ru_RU.RemoveCancel=Отмена
fr_FR.RemoveCancel=Annuler
de_DE.RemoveCancel=Abbrechen
zh_CN.RemoveCancel=取消
zh_TW.RemoveCancel=取消
english.CleanStartFailed=Could not start settings cleanup. Uninstallation stopped.
korean.CleanStartFailed=설정 정리를 시작하지 못했습니다. 제거를 중단합니다.
japanese.CleanStartFailed=設定の削除を開始できなかったため、アンインストールを中止しました。
es_ES.CleanStartFailed=No se pudo iniciar la limpieza de la configuración. Desinstalación detenida.
pt_BR.CleanStartFailed=Não foi possível iniciar a limpeza das configurações. A desinstalação foi interrompida.
ru_RU.CleanStartFailed=Не удалось запустить очистку настроек. Удаление остановлено.
fr_FR.CleanStartFailed=Impossible de démarrer le nettoyage des paramètres. Désinstallation interrompue.
de_DE.CleanStartFailed=Die Bereinigung der Einstellungen konnte nicht gestartet werden. Die Deinstallation wurde abgebrochen.
zh_CN.CleanStartFailed=无法启动设置清理，已停止卸载。
zh_TW.CleanStartFailed=無法啟動設定清理，已停止解除安裝。
english.CleanFailed=Could not clean up settings. Close RVC and check file permissions. Clear the option to uninstall only the program.
korean.CleanFailed=설정 정리를 완료하지 못했습니다. 실행 중인 RVC와 파일 접근 권한을 확인하세요. 정리 항목을 해제하면 프로그램만 제거할 수 있습니다.
japanese.CleanFailed=設定を削除できませんでした。RVC を終了し、ファイルのアクセス権を確認してください。チェックを外すとアプリのみ削除できます。
es_ES.CleanFailed=No se pudo eliminar la configuración. Cierra RVC y revisa los permisos de los archivos. Desmarca la opción para desinstalar solo el programa.
pt_BR.CleanFailed=Não foi possível limpar as configurações. Feche o RVC e verifique as permissões dos arquivos. Desmarque a opção para desinstalar apenas o programa.
ru_RU.CleanFailed=Не удалось удалить настройки. Закройте RVC и проверьте права доступа к файлам. Чтобы удалить только программу, снимите флажок.
fr_FR.CleanFailed=Impossible de supprimer les paramètres. Fermez RVC et vérifiez les autorisations des fichiers. Décochez l’option pour désinstaller uniquement le programme.
de_DE.CleanFailed=Einstellungen konnten nicht gelöscht werden. Schließen Sie RVC und prüfen Sie die Dateiberechtigungen. Deaktivieren Sie die Option, um nur das Programm zu entfernen.
zh_CN.CleanFailed=无法清理设置。请关闭 RVC 并检查文件权限。如只需卸载程序，请取消勾选清理选项。
zh_TW.CleanFailed=無法清理設定。請關閉 RVC 並檢查檔案權限。若只需解除安裝程式，請取消勾選清理選項。
english.RemovalRegistration=Removal registration could not be verified. Keep the setup log and any recovery files.
korean.RemovalRegistration=제거 프로그램 등록을 확인하지 못했습니다. 설치 로그와 복구 파일을 보존하세요.
japanese.RemovalRegistration=アンインストール情報を確認できませんでした。セットアップログと復旧ファイルを保持してください。
es_ES.RemovalRegistration=No se pudo verificar el registro del desinstalador. Conserva el registro de instalación y los archivos de recuperación.
pt_BR.RemovalRegistration=Não foi possível verificar o registro do desinstalador. Mantenha o log de instalação e os arquivos de recuperação.
ru_RU.RemovalRegistration=Не удалось проверить регистрацию программы удаления. Сохраните журнал установки и файлы восстановления.
fr_FR.RemovalRegistration=Impossible de vérifier l’enregistrement du programme de désinstallation. Conservez le journal d’installation et les fichiers de récupération.
de_DE.RemovalRegistration=Die Registrierung des Deinstallationsprogramms konnte nicht überprüft werden. Behalten Sie das Installationsprotokoll und die Wiederherstellungsdateien.
zh_CN.RemovalRegistration=无法验证卸载程序的注册信息。请保留安装日志和恢复文件。
zh_TW.RemovalRegistration=無法驗證解除安裝程式的登錄資訊。請保留安裝記錄和復原檔案。

[Tasks]
Name: "vbcable"; Description: "{code:CableTaskText}"; GroupDescription: "{cm:VirtualAudio}"
Name: "desktopicon"; Description: "{cm:DesktopTask}"; Flags: unchecked

[Files]
#ifdef UpgradeInputs
  #include UpgradeInputs + "\files.iss"
#endif
#ifdef UninstallUI
Source: "{#UninstallUI}"; DestDir: "{app}"; DestName: "Uninstall.exe"; Flags: ignoreversion
#endif
; Keep the driver together at the front of the solid archive, once only.
Source: "{#Payload}\vendor\VB-CABLE\*"; DestDir: "{app}\vendor\VB-CABLE"; Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "__pycache__\*,*.pyc,\.env,\configs,\vendor\VB-CABLE"
Source: "{#Payload}\configs\*"; DestDir: "{app}\configs"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "*.json,__pycache__\*,*.pyc"
Source: "{#Payload}\.env"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "{#Payload}\configs\*.json"; DestDir: "{app}\configs"; Flags: onlyifdoesntexist uninsneveruninstall recursesubdirs createallsubdirs

#ifdef UpgradeInputs
; Last file acts as a barrier before native shortcut and registry writes.
Source: "{#UpgradeInputs}\python314._pth"; DestDir: "{tmp}"; DestName: "bw-files-complete"; Flags: ignoreversion deleteafterinstall; AfterInstall: VerifyMigration
#endif

[Icons]
Name: "{autoprograms}\Blackwhale RVCv2 Client"; Filename: "{app}\BlackwhaleRVC.exe"; WorkingDir: "{app}"; IconFilename: "{app}\rvc_ui_layout_prototype\app_icon_outlined.ico"; AppUserModelID: "NewRVCv2.RealtimeClient.Custom"
Name: "{autodesktop}\Blackwhale RVCv2 Client"; Filename: "{app}\BlackwhaleRVC.exe"; WorkingDir: "{app}"; IconFilename: "{app}\rvc_ui_layout_prototype\app_icon_outlined.ico"; AppUserModelID: "NewRVCv2.RealtimeClient.Custom"; Tasks: desktopicon

[Run]
Filename: "{app}\BlackwhaleRVC.exe"; Description: "{cm:OpenClient}"; Flags: nowait postinstall skipifsilent; Check: CanLaunch

[UninstallDelete]
Type: files; Name: "{app}\audio-setup-pending"
Type: files; Name: "{app}\user-data-location.txt"
Type: files; Name: "{app}\install-language.json"
Type: files; Name: "{app}\uninstall-engine.txt"

[Code]
var
  DriverRestart: Boolean;
  AudioProblem: Boolean;
  ReportPath: String;
  DefaultsPath: String;
  CleanUserData: Boolean;
  CancelEvent: LongWord;
  ProgressWindow, ProgressPid: LongWord;
  RemovalFailed: Boolean;
#ifdef UpgradeInputs
  MigrationRoot, MigrationVersion: String;
  MigrationActive, MigrationVerified, MigrationFailed, NativeInstallFinished: Boolean;
#ifdef AutoUpgrade
  CleanupPending, ShowUpgrade: Boolean;
  ReinstallRoot: String;
#endif
#endif

function OpenEvent(Access: LongWord; Inherit: Boolean; Name: String): LongWord;
  external 'OpenEventW@kernel32.dll stdcall';
function WaitForSingleObject(Handle: LongWord; Milliseconds: LongWord): LongWord;
  external 'WaitForSingleObject@kernel32.dll stdcall';
function CloseHandle(Handle: LongWord): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';
function PostMessage(Window: LongWord; Msg: LongWord; WParam, LParam: LongWord): Boolean;
  external 'PostMessageW@user32.dll stdcall';
function SetWindowPos(Window, InsertAfter: LongWord; X, Y, Width, Height: Integer; Flags: LongWord): Boolean;
  external 'SetWindowPos@user32.dll stdcall';
function GetWindowLong(Window: LongWord; Index: Integer): Longint;
  external 'GetWindowLongW@user32.dll stdcall';
function SetWindowLong(Window: LongWord; Index: Integer; Value: Longint): Longint;
  external 'SetWindowLongW@user32.dll stdcall';

function GetWindowThreadProcessId(Window: LongWord; var Pid: LongWord): LongWord;
  external 'GetWindowThreadProcessId@user32.dll stdcall';

function ParseUInt32(const Value: String): LongWord;
var I: Integer; N: Int64;
begin
  Result := 0;
  if (Length(Value) = 0) or (Length(Value) > 10) then Exit;
  N := 0;
  for I := 1 to Length(Value) do begin
    if Pos(Value[I], '0123456789') = 0 then Exit;
    N := N * 10 + Ord(Value[I]) - Ord('0');
  end;
  if N <= 4294967295 then Result := N;
end;

function OwnsProgressWindow: Boolean;
var Owner: LongWord;
begin
  Owner := 0;
  Result := (ProgressWindow <> 0) and (ProgressPid <> 0) and
    (GetWindowThreadProcessId(ProgressWindow, Owner) <> 0) and (Owner = ProgressPid);
end;

procedure StopProgress;
begin
  Log('Setup progress window is unavailable. Continuing with the cancellation event.');
  ProgressWindow := 0;
end;

procedure NotifyFinalizing;
begin
  if ProgressWindow = 0 then Exit;
  if not OwnsProgressWindow then StopProgress
  else if not PostMessage(ProgressWindow, $802A, 0, 0) then StopProgress;
end;

function CableTaskText(Param: String): String;
begin
  if IsAdminInstallMode and IsAdmin then Result := CustomMessage('CableTask')
  else Result := CustomMessage('CableCheck');
end;

function ManagedSetup: Boolean;
begin
  Result := ExpandConstant('{param:MANAGED|0}') = '1';
end;

function PathAttributes(Name: String): LongWord;
  external 'GetFileAttributesW@kernel32.dll stdcall';

function SafeRegisteredFolder(const Folder: String): Boolean;
var Current, Parent: String; Attributes: LongWord;
begin
  Result := False;
  if (Length(Folder) <= 3) or (Copy(Folder, 2, 2) <> ':\') or
     (Pos('"', Folder) > 0) or (CompareText(ExpandFileName(Folder), Folder) <> 0) then Exit;
  Current := Folder;
  while Length(Current) > 3 do begin
    Attributes := PathAttributes(Current);
    // Invalid attributes, non-directories and reparse points all fail closed.
    if (Attributes and $410) <> $10 then Exit;
    Parent := ExtractFileDir(Current);
    if Length(Parent) >= Length(Current) then Exit;
    Current := Parent;
  end;
  Result := True;
end;

function OtherScopePresent(const Key: String): Boolean;
begin
  if IsAdminInstallMode then Result := RegKeyExists(HKCU, Key)
  else Result := RegKeyExists(HKLM, Key);
end;

function RegisteredUpgrade(const Folder, ExpectedVersion: String): Boolean;
var Key, Registered, Version: String;
begin
  Result := False;
  Key := ExpandConstant('Software\Microsoft\Windows\CurrentVersion\Uninstall\{#SetupSetting("AppId")}_is1');
  // In all-users mode use only the machine record, never a per-user destination.
  if OtherScopePresent(Key) then Exit;
  if not RegQueryStringValue(HKA, Key, 'DisplayVersion', Version) then Exit;
  if not RegQueryStringValue(HKA, Key, 'InstallLocation', Registered) then Exit;
  if (Version <> ExpectedVersion) or
     (CompareText(RemoveBackslashUnlessRoot(Registered), Folder) <> 0) then Exit;
  Result := SafeRegisteredFolder(Folder);
end;

#ifdef UninstallUI
function ReplaceMarker(Temporary, Target: String; Flags: LongWord): Boolean;
  external 'MoveFileExW@kernel32.dll stdcall';

function PlainRemovalFile(const Name: String): Boolean;
begin
  Result := FileExists(Name) and ((PathAttributes(Name) and $410) = 0);
end;

function NativeEngineName(const Name: String): Boolean;
var I: Integer;
begin
  Result := False;
  if (Length(Name) < 10) or (Length(Name) > 32) or
     (CompareText(Copy(Name, 1, 5), 'unins') <> 0) or
     (CompareText(Copy(Name, Length(Name) - 3, 4), '.exe') <> 0) then Exit;
  for I := 6 to Length(Name) - 4 do
    if Pos(Name[I], '0123456789') = 0 then Exit;
  Result := True;
end;

function WriteRemovalMarker(const Folder, Name: String): Boolean;
var Marker, Temporary: String; Value: AnsiString;
begin
  Result := False;
  Marker := AddBackslash(Folder) + 'uninstall-engine.txt';
  if FileExists(Marker) then begin
    if not PlainRemovalFile(Marker) then Exit;
    if LoadStringFromFile(Marker, Value) and (String(Value) = Name) then begin
      Result := True;
      Exit;
    end;
  end;
  // Same-volume replacement, so an interrupted write cannot truncate a
  // previously valid marker or overwrite another file through a hard link.
  Temporary := GenerateUniqueName(Folder, '.tmp');
  try
    if not SaveStringToFile(Temporary, AnsiString(Name), False) then Exit;
    if not ReplaceMarker(Temporary, Marker, $9) then Exit;
    Temporary := '';
    Result := PlainRemovalFile(Marker) and LoadStringFromFile(Marker, Value) and
      (String(Value) = Name);
  finally
    if Temporary <> '' then DeleteFile(Temporary);
  end;
end;

function PublishRemoval(const Folder, ExpectedEngine: String): Boolean;
var Key, Quiet, Current, Wrapper, Engine, Name, Actual: String;
begin
  Result := False;
  try
    if not RegisteredUpgrade(Folder, '4.0') then Exit;
    Key := ExpandConstant('Software\Microsoft\Windows\CurrentVersion\Uninstall\{#SetupSetting("AppId")}_is1');
    Wrapper := AddBackslash(Folder) + 'Uninstall.exe';
    if not PlainRemovalFile(Wrapper) then Exit;
    if CompareText(GetSHA256OfFile(Wrapper), '{#GetSHA256OfFile(UninstallUI)}') <> 0 then Exit;
    if not RegQueryStringValue(HKA, Key, 'UninstallString', Current) or
       not RegQueryStringValue(HKA, Key, 'QuietUninstallString', Quiet) then Exit;
    // Inno writes "<engine>" /SILENT. Never execute a registry string.
    if Length(Quiet) < 11 then Exit;
    Engine := Copy(Quiet, 2, Length(Quiet) - 10);
    Name := ExtractFileName(Engine);
    if not NativeEngineName(Name) or (CompareText(Engine, AddBackslash(Folder) + Name) <> 0) then Exit;
    if (CompareText(Quiet, '"' + Engine + '" /SILENT') <> 0) or
       ((ExpectedEngine <> '') and (CompareText(Engine, ExpectedEngine) <> 0)) then Exit;
    if (CompareText(Current, '"' + Wrapper + '"') <> 0) and
       (CompareText(Current, '"' + Engine + '"') <> 0) then Exit;
    if not PlainRemovalFile(Engine) or not PlainRemovalFile(ChangeFileExt(Engine, '.dat')) then Exit;
    if not WriteRemovalMarker(Folder, Name) then Exit;
    if not RegisteredUpgrade(Folder, '4.0') then Exit;
    if not RegQueryStringValue(HKA, Key, 'QuietUninstallString', Actual) or (Actual <> Quiet) then Exit;
    if not RegQueryStringValue(HKA, Key, 'UninstallString', Actual) or (Actual <> Current) then Exit;
    if CompareText(Current, '"' + Wrapper + '"') <> 0 then
      if not RegWriteStringValue(HKA, Key, 'UninstallString', '"' + Wrapper + '"') then Exit;
    Result := RegQueryStringValue(HKA, Key, 'UninstallString', Actual) and
      (CompareText(Actual, '"' + Wrapper + '"') = 0);
  except
    Log('Could not verify removal registration. ' + GetExceptionMessage);
  end;
end;
#endif

#ifdef AutoUpgrade
function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := ShowUpgrade and ((PageID = wpSelectDir) or (PageID = wpSelectTasks));
end;
#endif

#ifdef AutoUpgrade
function RegisteredSource(const Folder: String): String;
var Key, V: String;
begin
  Result := '';
  Key := ExpandConstant('Software\Microsoft\Windows\CurrentVersion\Uninstall\{#SetupSetting("AppId")}_is1');
  if not RegQueryStringValue(HKA, Key, 'DisplayVersion', V) then Exit;
  if not ((V = '1.1.0') or (V = '1.1.1') or (V = '1.1.2') or (V = '2.0.0') or
          (V = '3.0.0') or (V = '3.0.1') or (V = '3.1.1') or (V = '3.1.2') or (V = '3.1.3')) then Exit;
  if RegisteredUpgrade(Folder, V) then Result := V;
end;
#endif

procedure InitializeWizard;
var EventName: String;
begin
  WizardForm.Caption := 'Blackwhale RVCv2 Client v.4.0';
#ifdef AutoUpgrade
  ShowUpgrade := RegisteredSource(RemoveBackslashUnlessRoot(WizardForm.DirEdit.Text)) <> '';
  if ShowUpgrade then begin
    WizardForm.Caption := 'Blackwhale RVCv2 Client - ' + CustomMessage('UpgradeLabel');
    WizardForm.DirEdit.ReadOnly := True;
  end;
#endif
  WizardForm.NextButton.Default := False;
  WizardForm.BackButton.Default := False;
  WizardForm.CancelButton.Default := False;
  if ManagedSetup then begin
    // No activation or extra taskbar item, including cooperative cancellation.
    SetWindowLong(WizardForm.Handle, -20, GetWindowLong(WizardForm.Handle, -20) or $08000080);
    EventName := ExpandConstant('{param:CANCELEVENT|}');
    if Pos('Global\BlackwhaleSetupCancel-', EventName) = 1 then
      CancelEvent := OpenEvent($00100000, False, EventName);
    Log('Managed cancellation event handle: ' + IntToStr(CancelEvent));
    ProgressWindow := ParseUInt32(ExpandConstant('{param:PROGRESSHWND|0}'));
    ProgressPid := ParseUInt32(ExpandConstant('{param:PROGRESSPID|0}'));
    if not OwnsProgressWindow then StopProgress;
  end;
end;

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  if ManagedSetup
#ifdef UpgradeInputs
    or MigrationFailed
#endif
  then begin
    Cancel := True;
    Confirm := False;
  end;
end;

procedure CancelInstallation;
begin
    // Inno's normal rollback handler requires a visible/enabled wizard even
    // in silent mode. Expose it only off-screen, without activation, for the
    // synchronous handler call. Never kill the engine or delete installed data.
    SetWindowPos(WizardForm.Handle, 0, -32000, -32000, 0, 0, $0015);
    WizardForm.Visible := True;
    WizardForm.CancelButton.OnClick(WizardForm.CancelButton);
    WizardForm.Visible := False;
end;

procedure CurInstallProgressChanged(CurProgress, MaxProgress: Integer);
begin
  if ProgressWindow <> 0 then begin
    if not OwnsProgressWindow then StopProgress
    else if not PostMessage(ProgressWindow, $8029, CurProgress, MaxProgress) then StopProgress;
  end;
  if (CancelEvent <> 0) and (WaitForSingleObject(CancelEvent, 0) = 0) then
  begin
    Log('Managed cancellation requested. Rolling back.');
    CancelInstallation;
  end;
end;

function HasOnlySettings(const Folder, Section: String): Boolean;
var F: TFindRec; Name: String;
begin
  // Inno preserves .env and JSON in configs, including v1, v2 and inuse.
  // Reinstalling after removal must not require users to delete those files.
  Result := False;
  if not FindFirst(AddBackslash(Folder) + '*', F) then Exit;
  try
    repeat
      Name := Lowercase(F.Name);
      if (Name <> '.') and (Name <> '..') then begin
        if (F.Attributes and $400) <> 0 then Exit;
        if (F.Attributes and $10) <> 0 then begin
          if Section = '' then begin
            if Name <> 'configs' then Exit;
          end else if (Section = 'configs') or (Section = 'inuse') then begin
            if (Name <> 'v1') and (Name <> 'v2') and
               not ((Section = 'configs') and (Name = 'inuse')) then Exit;
          end else Exit;
          if not HasOnlySettings(AddBackslash(Folder) + F.Name, Name) then Exit;
        end else if Section = '' then begin
          if Name <> '.env' then Exit;
        end else if ExtractFileExt(Name) <> '.json' then Exit;
      end;
    until not FindNext(F);
  finally
    FindClose(F);
  end;
  Result := True;
end;

function IsFreshTarget(const Folder: String): Boolean;
begin
  Result := False;
  if FileExists(Folder) then Exit;
  if not DirExists(Folder) then begin Result := True; Exit; end;
#ifdef AutoUpgrade
  if not SafeRegisteredFolder(Folder) then Exit;
#endif
  Result := HasOnlySettings(Folder, '');
end;

#ifdef UpgradeInputs
#ifndef AutoUpgrade
function IsSmokeRoot(const Folder, ExpectedVersion: String): Boolean;
var Key, Registered, Version, Token: String; Marker: AnsiString; I: Integer;
begin
  Result := False;
  if IsAdminInstallMode or not WizardSilent or ManagedSetup then Exit;
  if ExpandConstant('{param:BWUPGRADETRIAL|0}') <> '1' then Exit;
  if CompareText(ExtractFileName(Folder), 'upgrade-smoke') <> 0 then Exit;
  Token := ExpandConstant('{param:BWSMOKETOKEN|}');
  if Length(Token) <> 32 then Exit;
  for I := 1 to 32 do
    if Pos(Token[I], '0123456789abcdef') = 0 then Exit;
  if not LoadStringFromFile(Folder + '.smoke-token', Marker) then Exit;
  if String(Marker) <> Token then Exit;
  Key := ExpandConstant('Software\Microsoft\Windows\CurrentVersion\Uninstall\{#SetupSetting("AppId")}_is1');
  if not RegQueryStringValue(HKCU, Key, 'InstallLocation', Registered) then Exit;
  if not RegQueryStringValue(HKCU, Key, 'DisplayVersion', Version) then Exit;
  Result := (Version = ExpectedVersion) and
    (CompareText(RemoveBackslashUnlessRoot(Registered), Folder) = 0);
end;
#endif

function MigrationRegistration(const ExpectedVersion: String): Boolean;
begin
#ifdef AutoUpgrade
  Result := RegisteredUpgrade(MigrationRoot, ExpectedVersion);
#else
  Result := IsSmokeRoot(MigrationRoot, ExpectedVersion);
#endif
end;
#endif

#ifdef AutoUpgrade
procedure ResumeRegisteredUpgrade(const Folder: String); forward;
#endif

function PrepareToInstall(var NeedsRestart: Boolean): String;
var Key, Folder: String;
begin
  Result := CustomMessage('ExistingInstall');
  Key := ExpandConstant('Software\Microsoft\Windows\CurrentVersion\Uninstall\{#SetupSetting("AppId")}_is1');
  Folder := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
#ifdef UpgradeInputs
  MigrationRoot := '';
  MigrationVersion := 'journal';
#ifdef AutoUpgrade
  ReinstallRoot := '';
  // The wrapper can require a specific action. Recheck the registration in
  // the engine after elevation and again immediately before moving old files.
  if OtherScopePresent(Key) then Exit;
  if ExpandConstant('{param:BWUPGRADETRIAL|0}') <> '0' then Exit;
  if (ExpandConstant('{param:BWUPDATE|auto}') <> 'auto') and
     (ExpandConstant('{param:BWUPDATE|auto}') <> '1') and
     (ExpandConstant('{param:BWUPDATE|auto}') <> '0') then Exit;
#else
  if not RegKeyExists(HKA, Key) then Exit;
#endif
#else
  if ExpandConstant('{param:BWUPDATE|0}') <> '0' then Exit;
#endif
  if RegKeyExists(HKA, Key) then begin
#ifdef UpgradeInputs
#ifdef AutoUpgrade
    if RegisteredUpgrade(Folder, '4.0') then begin
      // This branch NEVER returns an empty result. Inno must not copy a payload
      // over an installed 4.0. The wrapper authenticates the separate result.
      Result := CustomMessage('InstalledVersion');
      if ManagedSetup and WizardSilent and (ExpandConstant('{param:BWUPDATE|auto}') = '1') and
         (ExpandConstant('{param:BWRESUME|0}') = '1') then ResumeRegisteredUpgrade(Folder);
      Exit;
    end;
    if ExpandConstant('{param:BWRESUME|0}') <> '0' then Exit;
    if ExpandConstant('{param:BWUPDATE|auto}') = '0' then Exit;
    MigrationVersion := RegisteredSource(Folder);
    if MigrationVersion = '' then Exit;
    if FileExists(Folder + '\audio-setup-pending') then begin
      Result := CustomMessage('PendingDriver');
      Exit;
    end;
#else
    // The opt-in smoke engine stays restricted to its disposable account.
    if not IsSmokeRoot(Folder, '3.1.3') then Exit;
    MigrationVersion := '3.1.3';
    if WizardIsTaskSelected('vbcable') then Exit;
#endif
    // A stopped move may already have relocated the old runtime and launcher.
    // The embedded helper checks the journal, both manifests and ALL old files.
#ifdef AutoUpgrade
    if not FileExists(Folder + '.upgrade-4.0\state.json') then
#endif
      if not FileExists(Folder + '\BlackwhaleRVC.exe') or
         not FileExists(Folder + '\runtime\python39.dll') or
         (((MigrationVersion = '3.1.1') or (MigrationVersion = '3.1.2') or
            (MigrationVersion = '3.1.3')) and not FileExists(Folder + '\runtime-dml\python39.dll')) then Exit;
    if FileExists(Folder + '\rvc-build.json') or
       FileExists(Folder + '\BlackwhaleRVC-Dev.exe') or DirExists(Folder + '\.git') then Exit;
    MigrationRoot := Folder;
    Log('Registered ' + MigrationVersion + ' installation selected for a verified in-place upgrade.');
    Result := '';
#endif
    Exit;
  end;
  // An accidental retry after a failed or interrupted migration must not be
  // treated as a clean install, even when the directory now looks empty.
#ifdef AutoUpgrade
  if ExpandConstant('{param:BWRESUME|0}') <> '0' then Exit;
  if ShowUpgrade or (ExpandConstant('{param:BWUPDATE|auto}') = '1') then Exit;
  // A prior successful update can leave a small journal after uninstallation.
  // It must be authenticated by the embedded helper even for an empty folder.
  if FileExists(Folder + '.upgrade-4.0') then Exit;
  if DirExists(Folder + '.upgrade-4.0') then ReinstallRoot := Folder;
#else
  if DirExists(Folder + '.upgrade-4.0') then Exit;
#endif
  if ExpandConstant('{param:BWUPGRADETRIAL|0}') = '1' then Exit;
  if IsFreshTarget(Folder) then Result := '';
end;


#ifdef UpgradeInputs
function MigrationExec(const Args: String): Boolean;
var Code: Integer; HelperDir: String;
begin
  HelperDir := ExpandConstant('{tmp}\bw-migration');
  Code := -1;
  // This interpreter is extracted from setup, independent of the existing app.
  Result := ExecAndLogOutput(HelperDir + '\python.exe', '-I -S -B -X utf8 ' + Args,
    HelperDir, SW_HIDE, ewWaitUntilTerminated, Code, nil);
  Result := Result and (Code = 0);
  Log('Migration helper returned ' + IntToStr(Code));
end;

function MigrateAt(const Action, Folder: String): Boolean;
var Args: String;
begin
  Log('Migration phase ' + Action);
  Args := 'upgrade_migration.py ' + Action + ' --root "' +
    Folder + '" --previous-manifest previous.json --manifest current.json --source-version ' + MigrationVersion;
#ifdef UninstallUI
  Args := Args + ' --uninstall-sha256 {#GetSHA256OfFile(UninstallUI)}';
  if Action = 'resume' then Args := Args + ' --repair-removal';
#endif
#ifdef AutoUpgrade
  if Action = 'prepare' then Args := Args + ' --registered-source';
#endif
  Result := MigrationExec(Args);
end;

function Migrate(const Action: String): Boolean;
begin
  Result := MigrateAt(Action, MigrationRoot);
end;

procedure ExtractMigrationHost;
begin
  if (CancelEvent <> 0) and (WaitForSingleObject(CancelEvent, 0) = 0) then Abort;
  if ExtractTemporaryFiles('{tmp}\bw-migration\*') <> {#BWUpgradeFileCount} then Abort;
end;

#ifdef AutoUpgrade
procedure ResumeRegisteredUpgrade(const Folder: String);
begin
  if not RegisteredUpgrade(Folder, '4.0') or
     not SafeRegisteredFolder(Folder + '.upgrade-4.0') or
     not FileExists(Folder + '.upgrade-4.0\state.json') then Exit;
  ExtractMigrationHost;
  if not RegisteredUpgrade(Folder, '4.0') then Exit;
  NotifyFinalizing;
  if (CancelEvent <> 0) and (WaitForSingleObject(CancelEvent, 0) = 0) then Exit;
  if not MigrateAt('resume', Folder) or not RegisteredUpgrade(Folder, '4.0') then Exit;
#ifdef UninstallUI
  if not PublishRemoval(Folder, '') then begin
    Log(CustomMessage('RemovalRegistration'));
    Exit;
  end;
#endif
  Log('BW-RESUME-OK');
end;

procedure CheckFreshInstall;
var Folder, Key: String;
begin
  Folder := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  Key := ExpandConstant('Software\Microsoft\Windows\CurrentVersion\Uninstall\{#SetupSetting("AppId")}_is1');
  if RegKeyExists(HKA, Key) or OtherScopePresent(Key) then Abort;
  if ReinstallRoot <> '' then begin
    if CompareText(ReinstallRoot, Folder) <> 0 then Abort;
    if not IsFreshTarget(Folder) then Abort;
    ExtractMigrationHost;
    if not MigrateAt('verify-clean', Folder) then Abort;
    if not IsFreshTarget(Folder) then Abort;
  end else if DirExists(Folder + '.upgrade-4.0') or FileExists(Folder + '.upgrade-4.0') then Abort;
end;
#endif

procedure PrepareMigration;
begin
  if not MigrationRegistration(MigrationVersion) or
     (CompareText(MigrationRoot, RemoveBackslashUnlessRoot(ExpandConstant('{app}'))) <> 0) then Abort;
  ExtractMigrationHost;
  // prepare validates both manifests and all previous files before moving.
  if not Migrate('prepare') then Abort;
  MigrationActive := True;
#ifdef AutoUpgrade
  // The preflight can take time on large runtimes. Recheck just before copying.
  if not MigrationRegistration(MigrationVersion) then Abort;
#endif
  if (CancelEvent <> 0) and (WaitForSingleObject(CancelEvent, 0) = 0) then Abort;
end;

procedure VerifyMigration;
#ifndef AutoUpgrade
var Lines: TArrayOfString; I: Integer;
#endif
begin
  if not MigrationActive then Exit;
  Log('Verifying 4.0 files before completing the upgrade');
  MigrationVerified := MigrationExec(
    'verify_installed.py "' + MigrationRoot + '" current.json installed.json "' +
    MigrationRoot + '.upgrade-4.0\preserved.json" --previous-manifest selected.json --layout unified');
  // The smoke harness keeps the audit in its private log. Normal upgrades
  // do not copy local file names or hashes from the report into setup logs.
#ifndef AutoUpgrade
  if LoadStringsFromFile(ExpandConstant('{tmp}\bw-migration\installed.json'), Lines) then begin
    for I := 0 to GetArrayLength(Lines) - 1 do Log('BW-AUDIT ' + Lines[I]);
  end;
#endif
  // Last opportunity to cancel while Inno still owns the native rollback.
  NotifyFinalizing;
  if MigrationVerified and (CancelEvent <> 0) and
     (WaitForSingleObject(CancelEvent, 0) = 0) then begin
    Log('Managed cancellation requested. Rolling back.');
    CancelInstallation;
    Exit;
  end;
  if not MigrationVerified then begin
    MigrationFailed := True;
    // Reuse the synchronous native cancellation path while the install
    // transaction is still copying files, before icons and registration.
    Log('Verification failed. Requesting native cancellation.');
    CancelInstallation;
  end;
end;

procedure FinishMigration;
begin
  if not MigrationVerified or not MigrationActive then Exit;
  if not MigrationRegistration('4.0') then Exit;
  if not Migrate('commit') then Exit;
  // No automatic rollback is valid after this point, including cleanup errors.
  MigrationActive := False;
  MigrationFailed := False;
#ifdef AutoUpgrade
  CleanupPending := True;
  try
    if MigrationRegistration('4.0') then CleanupPending := not Migrate('cleanup');
  except
    Log('Could not finish cleaning up the previous version. ' + GetExceptionMessage);
  end;
  if CleanupPending then begin
    Log(CustomMessage('CleanupPending'));
    if not WizardSilent then MsgBox(CustomMessage('CleanupPending'), mbInformation, MB_OK);
  end;
#endif
end;

#endif

function GetCustomSetupExitCode: Integer;
begin
  Result := 0;
#ifdef UpgradeInputs
#ifdef AutoUpgrade
  if CleanupPending then Result := 32;
#endif
  if MigrationActive or MigrationFailed then Result := 31;
#endif
  if RemovalFailed then Result := 33;
end;

procedure DeinitializeSetup;
begin
#ifdef UpgradeInputs
  // Inno's delete/rollback stage must finish before we restore the old tree.
  if MigrationActive then begin
    // Once Inno has completed, its registry and uninstall metadata belong to
    // 4.0. Never put legacy files under the new registration.
    if NativeInstallFinished or not MigrationRegistration(MigrationVersion) then
      Log('The original registration changed. Retaining the transaction.')
    else if not Migrate('rollback') then
      Log('Restoration incomplete. Retain both trees for recovery.')
    else Log('BW-ROLLBACK-OK');
  end;
#endif
  if CancelEvent <> 0 then CloseHandle(CancelEvent);
end;

function Helper(Action: String; Extra: String): Integer;
var ResultCode: Integer; Args: String;
begin
  Args := '-B "' + ExpandConstant('{app}\tools\cable_setup.py') + '" ' + Action +
    ' --report "' + ReportPath + '" ' + Extra;
  if not Exec(ExpandConstant('{app}\BlackwhaleRVC.exe'), Args, ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Result := -1
  else
    Result := ResultCode;
end;

procedure PendingAudio(MessageText: String);
begin
  AudioProblem := True;
  SaveStringToFile(ExpandConstant('{app}\audio-setup-pending'), 'pending', False);
  Log(MessageText);
  if not WizardSilent then
    MsgBox(MessageText + #13#10 + CustomMessage('AudioPending') + #13#10 + ReportPath, mbInformation, MB_OK);
end;

procedure ConfigureAudio;
var Code: Integer; Installer: String; ResultCode: Integer;
begin
  DeleteFile(ExpandConstant('{app}\audio-setup-pending'));
  if not WizardIsTaskSelected('vbcable') then begin
    // An explicit opt-out also cancels a previous incomplete automatic retry.
    DeleteFile(ExpandConstant('{app}\audio-setup-pending'));
    Exit;
  end;
  ForceDirectories(ExpandConstant('{localappdata}\NewRVCv2 Realtime Client\logs'));
  ReportPath := ExpandConstant('{localappdata}\NewRVCv2 Realtime Client\logs\audio-setup.json');
  DefaultsPath := ExpandConstant('{app}\audio-defaults-before-install.json');
  Code := Helper('inspect', '');
  if (Code <> 0) and (Code <> 10) then begin
    PendingAudio(CustomMessage('AudioDetect'));
    Exit;
  end;
  if Code = 10 then begin
    // Never elevate a driver from a per-user app directory. The official
    // wrapper uses its already approved helper for either installation scope.
    if not IsAdminInstallMode or not IsAdmin then begin
      PendingAudio(CustomMessage('CableUseSetup'));
      Exit;
    end;
    try
      if ExtractTemporaryFiles('{app}\vendor\VB-CABLE\*') < 1 then RaiseException('Missing driver bundle');
      Installer := ExpandConstant('{tmp}\') + '{app}\vendor\VB-CABLE\VBCABLE_Setup_x64.exe';
      if CompareText(GetSHA256OfFile(Installer), '{#CableSetupSHA256}') <> 0 then
        RaiseException('Invalid driver bundle');
    except
      PendingAudio(CustomMessage('CableInvalid'));
      Exit;
    end;
    if Helper('save-defaults', '--defaults "' + DefaultsPath + '"') <> 0 then begin
      PendingAudio(CustomMessage('AudioDefaults'));
      Exit;
    end;
    // Already running in admin mode, using only the temporary extracted bundle.
    if not Exec(Installer, '-i -h', ExtractFileDir(Installer), SW_HIDE, ewWaitUntilTerminated, ResultCode) then begin
      DeleteFile(DefaultsPath);
      PendingAudio(CustomMessage('CableCancelled'));
      Exit;
    end;
    Log('VB-CABLE vendor installer exit code: ' + IntToStr(ResultCode));
    DriverRestart := True;
    // Do not trust exit status alone and never retry by uninstalling an existing cable.
    Code := Helper('inspect', '');
    if Helper('restore-defaults', '--defaults "' + DefaultsPath + '"') <> 0 then
      Log('Default device restoration is pending; the original snapshot is retained.');
    if Code <> 0 then begin
      PendingAudio(CustomMessage('CableRestart'));
      Exit;
    end;
  end;
  if FileExists(DefaultsPath) then begin
    if Helper('restore-defaults', '--defaults "' + DefaultsPath + '"') <> 0 then begin
      PendingAudio(CustomMessage('AudioRestore'));
      Exit;
    end;
  end;
  if Helper('verify', '') <> 0 then begin
    PendingAudio(CustomMessage('CableVerify'));
    Exit;
  end;
  if DriverRestart then
    SaveStringToFile(ExpandConstant('{app}\audio-setup-pending'), 'pending', False)
  else begin
    DeleteFile(ExpandConstant('{app}\audio-setup-pending'));
    DeleteFile(DefaultsPath);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var Language: String;
begin
#ifdef UpgradeInputs
#ifdef AutoUpgrade
  if (CurStep = ssInstall) and (MigrationRoot = '') then CheckFreshInstall;
#endif
  if MigrationRoot <> '' then begin
    if CurStep = ssInstall then begin
      try
        PrepareMigration;
      except
        Log('Could not prepare migration. ' + GetExceptionMessage);
        Abort;
      end;
    end;
    if CurStep = ssPostInstall then begin
      NativeInstallFinished := True;
      MigrationFailed := True;
      FinishMigration;
    end;
    if (CurStep = ssDone) and MigrationActive and NativeInstallFinished and MigrationVerified then
      FinishMigration;
    if MigrationFailed then Exit;
  end;
#endif
#ifdef UninstallUI
  if CurStep = ssDone then begin
    RemovalFailed := not PublishRemoval(RemoveBackslashUnlessRoot(ExpandConstant('{app}')),
      ExpandConstant('{uninstallexe}'));
    if RemovalFailed then begin
      Log(CustomMessage('RemovalRegistration'));
      if not WizardSilent then MsgBox(CustomMessage('RemovalRegistration'), mbError, MB_OK);
    end;
  end;
#endif
  if CurStep = ssPostInstall then begin
#ifdef AutoUpgrade
    // Leave language, profile paths, device names and drivers unchanged.
    if MigrationRoot <> '' then Exit;
#endif
    Language := ExpandConstant('{param:CLIENTLANG|}');
    if Language = '' then begin
      Language := ActiveLanguage;
      if Language = 'korean' then Language := 'ko_KR'
      else if Language = 'japanese' then Language := 'ja_JP';
    end;
    if (Language <> 'en_US') and (Language <> 'ko_KR') and (Language <> 'ja_JP') and
       (Language <> 'zh_CN') and (Language <> 'zh_TW') and (Language <> 'es_ES') and
       (Language <> 'pt_BR') and (Language <> 'ru_RU') and (Language <> 'fr_FR') and
       (Language <> 'de_DE') then Language := 'en_US';
    SaveStringToFile(ExpandConstant('{app}\install-language.json'),
      '{"language":"' + Language + '"}', False);
    if not IsAdminInstallMode then
      SaveStringToFile(ExpandConstant('{app}\user-data-location.txt'),
        UTF8Encode(ExpandConstant('{localappdata}\NewRVCv2 Realtime Client')), False)
    else
      DeleteFile(ExpandConstant('{app}\user-data-location.txt'));
    // Managed setup applies audio/user preferences in the original user process.
    if not ManagedSetup then ConfigureAudio;
  end;
end;

function NeedRestart(): Boolean;
begin
  Result := DriverRestart;
end;

function CanLaunch(): Boolean;
begin
  Result := not DriverRestart and not AudioProblem;
#ifdef UpgradeInputs
  Result := Result and not MigrationActive and not MigrationFailed;
#ifdef AutoUpgrade
  if IsAdminInstallMode and (MigrationRoot <> '') then Result := False;
#endif
#endif
end;

function AddonRegisteredAt(Scope: Integer; const Folder: String): Boolean;
var Registered, Key: String;
begin
  Key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{7DB2B20A-BF24-446B-BF80-AF368B586BA9}_is1';
  Result := RegKeyExists(Scope, Key);
  if Result and RegQueryStringValue(Scope, Key, 'InstallLocation', Registered) then
    Result := (Registered = '') or (CompareText(RemoveBackslashUnlessRoot(Registered), Folder) = 0);
end;

function RemovalBlocked: Boolean;
var Folder, Journal: String; Data: AnsiString;
begin
  Result := True;
  Folder := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  if AddonRegisteredAt(HKCU64, Folder) or AddonRegisteredAt(HKLM64, Folder) or
     DirExists(Folder + '\Blackwhale-Chatterbox-Uninstall') then Exit;
  Journal := Folder + '.upgrade-4.0';
  if FileExists(Journal) then Exit;
  if DirExists(Journal) then begin
#ifdef AutoUpgrade
    if not SafeRegisteredFolder(Journal) or
       ((PathAttributes(Journal + '\state.json') and $410) <> 0) then Exit;
#endif
    // JSON is produced by the upgrade helper (single line, sorted keys).
    if not LoadStringFromFile(Journal + '\state.json', Data) then Exit;
    if (Length(Data) > 16384) or (Pos('"phase": "committed"', String(Data)) = 0) or
       (Pos('"cleanup_complete": true', String(Data)) = 0) then Exit;
  end;
  Result := False;
end;

function InitializeUninstall(): Boolean;
var Form: TSetupForm; Check: TNewCheckBox; Info: TNewStaticText; Proceed, Cancel: TNewButton; I: Integer;
begin
  Result := True;
  CleanUserData := False;
  if RemovalBlocked then begin
    Result := False;
    if not UninstallSilent then MsgBox(CustomMessage('UninstallBlocked'), mbError, MB_OK);
    Exit;
  end;
  if UninstallSilent then begin
    for I := 1 to ParamCount do
      if CompareText(ParamStr(I), '/CLEANUSERDATA') = 0 then begin
        if IsAdminInstallMode then begin Result := False; Exit; end;
        CleanUserData := True;
      end;
    Exit;
  end;
  Form := CreateCustomForm(ScaleX(660), ScaleY(180), False, False);
  try
    Form.Caption := CustomMessage('RemoveTitle');
    Info := TNewStaticText.Create(Form);
    Info.Parent := Form;
    Info.SetBounds(ScaleX(16), ScaleY(16), ScaleX(628), ScaleY(50));
    Info.AutoSize := False;
    Info.WordWrap := True;
    Info.Caption := CustomMessage('RemoveInfo');
    Check := TNewCheckBox.Create(Form);
    Check.Parent := Form;
    Check.SetBounds(ScaleX(16), ScaleY(72), ScaleX(628), ScaleY(38));
    Check.Caption := CustomMessage('RemoveExtra');
    Check.Checked := False;
    Check.Enabled := not IsAdminInstallMode;
    if IsAdminInstallMode then Check.Caption := CustomMessage('KeepProfiles');
    Proceed := TNewButton.Create(Form);
    Proceed.Parent := Form;
    Proceed.SetBounds(ScaleX(406), ScaleY(132), ScaleX(110), ScaleY(28));
    Proceed.Caption := CustomMessage('RemoveProceed');
    Proceed.ModalResult := mrOk;
    Proceed.Default := False;
    Cancel := TNewButton.Create(Form);
    Cancel.Parent := Form;
    Cancel.SetBounds(ScaleX(530), ScaleY(132), ScaleX(110), ScaleY(28));
    Cancel.Caption := CustomMessage('RemoveCancel');
    Cancel.ModalResult := mrCancel;
    Cancel.Cancel := True;
    Result := Form.ShowModal = mrOk;
    CleanUserData := Result and Check.Checked and not IsAdminInstallMode;
  finally
    Form.Free;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var Code: Integer; DataPath: AnsiString; Args: String;
begin
  if (CurUninstallStep = usUninstall) and RemovalBlocked then RaiseException(CustomMessage('UninstallBlocked'));
  if (CurUninstallStep = usUninstall) and CleanUserData then begin
    if IsAdminInstallMode then RaiseException(CustomMessage('KeepProfiles'));
    if not LoadStringFromFile(ExpandConstant('{app}\user-data-location.txt'), DataPath) then
      DataPath := UTF8Encode(ExpandConstant('{localappdata}\NewRVCv2 Realtime Client'));
    Args := '-B "' + ExpandConstant('{app}\tools\clean_uninstall.py') +
      '" --root "' + ExpandConstant('{app}') + '" --data "' + Trim(UTF8Decode(DataPath)) + '"';
    if not Exec(ExpandConstant('{app}\BlackwhaleRVC.exe'), Args, ExpandConstant('{app}'),
      SW_HIDE, ewWaitUntilTerminated, Code) then
      RaiseException(CustomMessage('CleanStartFailed'));
    if Code <> 0 then
      RaiseException(CustomMessage('CleanFailed'));
  end;
end;

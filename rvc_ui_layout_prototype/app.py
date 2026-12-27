import os
import sys
from pathlib import Path
import json
import logging
import subprocess

from PySide6.QtGui import QIcon, QFontDatabase
from PySide6.QtWidgets import QApplication
from PySide6.QtWidgets import QMessageBox

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)
if str(Path(CURRENT_DIR).parent) not in sys.path:
    sys.path.insert(0, str(Path(CURRENT_DIR).parent))

from main_window import MainWindow, APP_DATA_DIR, UI_STATE_PATH
from desktop_integration import SingleInstance, TrayController
from windows_identity import APP_NAME, set_process_identity, set_window_identity
from ui_i18n import tr, set_language, font_family
from typography import configure_platform, tune_font
from rvc_ui_layout_prototype.app_environment import PROFILE
from configs import compute_backend


def relaunch_development(project_root):
    """Called only after shutdown and release of the single-instance lock."""
    if not PROFILE.development:
        return
    root = Path(project_root).resolve()
    launcher = root / 'BlackwhaleRVC-Dev.exe'
    if launcher.is_file():
        command = [str(launcher)]
    else:
        # Source-based development invocation, using this installation's runtime.
        command = [str(root / 'runtime' / 'pythonw.exe'),
                   str(root / 'rvc_ui_layout_prototype' / 'app.py')]
    subprocess.Popen(command, cwd=str(root), env=compute_backend.launch_environment(), close_fds=True)


COMPUTE_FALLBACK_MESSAGE = '選択した処理方式で起動できません。CPUに変更しますか？処理が遅くなる場合があります。「いいえ」を選ぶと変換せずに設定を変更できます。'


def relaunch_for_compute(project_root):
    """Call after releasing the single-instance lock."""
    compute_backend.relaunch(Path(project_root).resolve())


def select_compute_runtime(project_root):
    """Apply the saved device. True means the user must decide on CPU fallback."""
    try:
        plan = compute_backend.plan_startup(project_root, APP_DATA_DIR)
        compute_backend.apply_environment(plan)
        return plan.fallback
    except Exception:  # pylint: disable=broad-exception-caught
        logging.getLogger(__name__).exception('Could not apply the processing device choice')
        compute_backend.block_compute(compute_backend.UNAVAILABLE)
        return True


def _release_gui_resources():
    # Do this on the GUI thread before releasing the Qt platform plugin.
    cache_ui = sys.modules.get('onnx_cache_ui')
    if cache_ui is not None:
        cache_ui.shutdown_cache_jobs()
    from brand_background import curve_pixmap
    from icon_assets import application_icon, caption_source, placeholder_pixmap
    for cached in (curve_pixmap, application_icon, caption_source, placeholder_pixmap):
        cached.cache_clear()


def main():
    set_process_identity()
    configure_platform()
    app = QApplication(sys.argv)
    try:
        return _run(app)
    finally:
        # Release the Windows platform plugin while Python and Qt are both alive.
        try:
            _release_gui_resources()
        finally:
            app.shutdown()


def _run(app):
    app.setApplicationName(APP_NAME)
    for font_path in sorted((Path(CURRENT_DIR) / "fonts").glob("*.otf")):
        QFontDatabase.addApplicationFont(str(font_path))
    app.setWindowIcon(QIcon(str(Path(CURRENT_DIR) / "app_icon.ico")))
    # Claim the single instance before any one-time post-install work, so a
    # second launch can never run the language handoff or audio setup again.
    instance = SingleInstance(Path(CURRENT_DIR).parent, APP_DATA_DIR)
    tray = None
    try:
        if not instance.acquire():
            return 0
        compute_fallback = select_compute_runtime(Path(CURRENT_DIR).parent)
        # Post-install handoff belongs to installed (release) copies only.
        # A development profile never seeds language or finishes audio setup.
        if not PROFILE.development:
            from installation_defaults import seed_language
            try:
                seed_language(Path(CURRENT_DIR).parent, UI_STATE_PATH)
            except (OSError, ValueError, RuntimeError):
                logging.getLogger(__name__).exception("Could not apply installation language; existing settings preserved")
        try:
            state = json.loads(UI_STATE_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(state, dict):
                set_language(state.get("language", "ja_JP"))
        except (OSError, ValueError, RecursionError):
            pass
        font = app.font()
        font.setFamily(font_family())
        app.setFont(tune_font(font))
        if not PROFILE.development:
            from distribution_setup import finish_pending_audio
            error = finish_pending_audio(Path(CURRENT_DIR).parent, APP_DATA_DIR)
            if error:
                QMessageBox.warning(None, APP_NAME, tr("仮想オーディオの確認を完了できませんでした。詳細を確認してください。この通知は繰り返しません。") + "\n\n" + error)
        if compute_fallback:
            accepted = QMessageBox.question(None, APP_NAME, tr(COMPUTE_FALLBACK_MESSAGE),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
            compute_backend.take_failure()
            if accepted:
                previous = compute_backend.load_preference(APP_DATA_DIR)
                choice = previous._replace(mode=compute_backend.CPU, gpu=None)
                compute_backend.save_preference(APP_DATA_DIR, choice)
                compute_backend.apply_environment(compute_backend.StartupPlan(choice, compute_backend.CPU))
            else:
                os.environ[compute_backend.ENV_BLOCKED] = compute_backend.UNAVAILABLE
                os.environ[compute_backend.ENV_ACTUAL] = 'unavailable'
        window = MainWindow()
        # Offscreen Qt supplies a synthetic window ID, not an HWND.
        if app.platformName() == "windows":
            try:
                set_window_identity(window.winId(), Path(CURRENT_DIR).parent)
            except OSError:
                logging.getLogger(__name__).exception("Could not set taskbar window identity")
        tray = TrayController(window)
        instance.restore_requested.connect(tray.restore)
        window.show()
        result = app.exec()
        tray.shutdown()
    except (RuntimeError, OSError) as exc:
        from error_text import describe_error
        QMessageBox.warning(None, APP_NAME, tr(describe_error(exc)))
        return 1
    finally:
        instance.close()
    if tray is not None and tray.restart_requested:
        try:
            if getattr(tray, 'compute_restart_requested', False) is True:
                relaunch_for_compute(Path(CURRENT_DIR).parent)
            else:
                relaunch_development(Path(CURRENT_DIR).parent)
        except OSError:
            logging.getLogger(__name__).exception('Could not restart development client')
            QMessageBox.warning(None, APP_NAME, tr('再起動できませんでした。アプリを手動で起動してください。'))
            return 1
    return result


if __name__ == "__main__":
    raise SystemExit(main())

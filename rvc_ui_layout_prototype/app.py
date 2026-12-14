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
    subprocess.Popen(command, cwd=str(root), close_fds=True)


COMPUTE_FALLBACK_MESSAGE = '選択した処理方式で起動できません。CPUに変更しますか？処理が遅くなる場合があります。「いいえ」を選ぶと変換せずに設定を変更できます。'


def relaunch_for_compute(project_root):
    """Restart after a processing-device change; release installations too.

    Called only after shutdown and release of the single-instance lock. Starts the runtime
    the saved choice needs, so the new process does not have to switch again.
    """
    root = Path(project_root).resolve()
    compute_backend.relaunch(root, compute_backend.wanted_runtime(root, APP_DATA_DIR), data_dir=APP_DATA_DIR)


def select_compute_runtime(project_root, release_instance=None):
    """Before anything heavy: switch runtime if the saved choice needs the other one.

    Returns (exit, fallback): exit is True when this process must end because the other runtime
    was started; fallback is True when the last DirectML start never finished and this launch
    therefore opens the settings-capable UI with conversion blocked until the user decides.
    """
    released = False
    try:
        plan = compute_backend.plan_startup(project_root, APP_DATA_DIR)
        if plan.relaunch:
            if release_instance is not None:
                release_instance()
                released = True
            compute_backend.relaunch(project_root, plan.runtime, hop=True, data_dir=APP_DATA_DIR)
            return True, False
        compute_backend.apply_environment(plan)
        return False, plan.fallback
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logging.getLogger(__name__).exception('Could not apply the processing device choice')
        compute_backend.block_compute(compute_backend.UNAVAILABLE)
        if released:
            # Never open an unlocked second UI if launching the child failed.
            raise RuntimeError('再起動できませんでした。アプリを手動で起動してください。') from exc
    return False, True


def main():
    set_process_identity()
    configure_platform()
    app = QApplication(sys.argv)
    try:
        return _run(app)
    finally:
        # Release the Windows platform plugin while Python and Qt are both alive.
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
        # Restore-only launches must not create a DirectML crash marker.
        leave, compute_fallback = select_compute_runtime(Path(CURRENT_DIR).parent, instance.close)
        if leave:
            return 0
        # Post-install handoff belongs to installed (release) copies only.
        # A development profile never seeds language or finishes audio setup.
        if not PROFILE.development:
            from installation_defaults import seed_language
            try:
                seed_language(Path(CURRENT_DIR).parent, UI_STATE_PATH)
            except (OSError, ValueError, RuntimeError):
                logging.getLogger(__name__).exception("Could not apply installation language; existing settings preserved")
        try:
            state = json.loads(UI_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(state, dict):
                set_language(state.get("language", "ja_JP"))
        except (OSError, ValueError):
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
                choice = compute_backend.Preference(compute_backend.CPU, None, previous.force_fp32)
                compute_backend.save_preference(APP_DATA_DIR, choice)
                if compute_backend.current_runtime() != compute_backend.DEFAULT_RUNTIME:
                    instance.close()
                    relaunch_for_compute(Path(CURRENT_DIR).parent)
                    return 0
                compute_backend.apply_environment(compute_backend.StartupPlan(
                    choice, compute_backend.CPU, compute_backend.DEFAULT_RUNTIME, False))
            else:
                os.environ[compute_backend.ENV_BLOCKED] = compute_backend.UNAVAILABLE
                os.environ[compute_backend.ENV_ACTUAL] = 'unavailable'
        window = MainWindow()
        try:
            set_window_identity(window.winId(), Path(CURRENT_DIR).parent)
        except OSError:
            logging.getLogger(__name__).exception("Could not set taskbar window identity")
        tray = TrayController(window)
        instance.restore_requested.connect(tray.restore)
        window.show()
        # [BETA] The window is up: a DirectML start that got this far counts as finished.
        compute_backend.clear_start(APP_DATA_DIR)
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

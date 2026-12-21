"""Start the installed UI offscreen with empty, disposable user data."""
import json
import os
from pathlib import Path
import sys
import traceback
import argparse
import tempfile
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ui_smoke_checks import sha256, verify_bundled_presets

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('scratch', type=Path)
parser.add_argument('report', type=Path)
parser.add_argument('--source-root', type=Path, help='Source-only test; NOT accepted as a packaged-host verification')
args = parser.parse_args()
root = (args.source_root or Path(sys.executable).parent).resolve()
if (root / 'rvc-build.json').exists():
    raise RuntimeError('Refusing a development profile: it overrides disposable user data')
if (root / 'audio-setup-pending').exists():
    raise RuntimeError('Refusing a pending audio setup: UI smoke must not change audio devices')
args.scratch.mkdir(parents=True, exist_ok=True)
scratch = Path(tempfile.mkdtemp(prefix='ui-smoke-', dir=args.scratch))
report_path = args.report
report_path.parent.mkdir(parents=True, exist_ok=True)
# Invalidate any earlier success even if imports or startup fail before verify().
report_path.write_text(json.dumps(dict(success=False, error='UI smoke did not complete')), encoding='utf-8')
for name in ('LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP', 'TORCH_HOME', 'HF_HOME',
             'NUMBA_CACHE_DIR', 'MPLCONFIGDIR'):
    directory = scratch / name
    directory.mkdir(parents=True, exist_ok=True)
    os.environ[name] = str(directory)
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.dont_write_bytecode = True
sys.path[:0] = [str(root / 'rvc_ui_layout_prototype'), str(root)]
os.chdir(root)
data = Path(os.environ['LOCALAPPDATA']) / 'NewRVCv2 Realtime Client'
data.mkdir(exist_ok=True)
(data / 'ui_state.json').write_text(json.dumps({'language': 'ko_KR', 'close_to_tray': False,
    'program': {'auto_start': False, 'preload': False}}), encoding='utf-8')
(data / 'presets.json').write_text('[]', encoding='utf-8')

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMainWindow
import app as client

# Inspect the real packaged UI without initializing any physical audio driver.
client.MainWindow._load_audio_device_data = lambda self: (
    [{"name": "Windows WASAPI", "index": 0}], []
)


class CheckedApplication(QApplication):
    def __init__(self, arguments):
        super().__init__(arguments)
        QTimer.singleShot(2000, self.verify)

    def verify(self):
        try:
            window = next(widget for widget in self.topLevelWidgets() if isinstance(widget, QMainWindow))
            # The caption comes from the installed design_tokens, so the check follows title changes.
            from design_tokens import WINDOW_TITLE
            assert window.windowTitle() == WINDOW_TITLE, (window.windowTitle(), WINDOW_TITLE)
            assert self.applicationName() == 'Blackwhale RVCv2 Client'
            assert self.font().family() == 'Pretendard JP'
            assert not window.windowIcon().isNull()
            assert not window.is_converting
            # Both the core and speech-enabled layouts are supported. A partial
            # speech install still exposes the panel for repair instructions.
            import tts_bridge
            speech = tts_bridge.bundled_chatterbox()
            expected = {'realtime', 'file', 'text'} if speech else {'realtime', 'file'}
            assert set(window.title_bar.mode_actions) == expected
            assert bool(window.select_conversion_mode('text')) == speech
            if speech:
                self.processEvents()
                assert window._file_mode_active() and window._text_mode
                assert window.grab().save(str(scratch / 'text-mode.png'))
                assert window.select_conversion_mode('realtime')
                self.processEvents()
                assert not window._text_mode
            assert not window._file_mode_active()
            samples = verify_bundled_presets(root, window.presets)
            for relative in ('rvc_ui_layout_prototype/app.py', 'rvc_ui_layout_prototype/main_window.py',
                             'rvc_ui_layout_prototype/design_tokens.py', 'rvc_ui_layout_prototype/sample_models.py',
                             'rvc_ui_layout_prototype/window_chrome.py', 'rvc_ui_layout_prototype/text_mode.py',
                             'rvc_ui_layout_prototype/realtime_backend.py', 'rvc_ui_layout_prototype/wasapi_rate.py',
                             'rvc_ui_layout_prototype/monitor_output.py'):
                samples['checked_files'][relative] = sha256(root / relative)
            window.resize(1000, 810)
            self.processEvents()
            screenshot = scratch / 'installed-ui.png'
            assert window.grab().save(str(screenshot))
            window.setMinimumWidth(600)
            window.resize(760, 900)
            self.processEvents()
            assert window.grab().save(str(scratch / 'narrow-ui.png'))
            assert not window.footer_control_group.geometry().intersects(window.footer_metrics_group.geometry())
            from widgets import AppMessageDialog
            from ui_i18n import tr, set_language, SUPPORTED_LANGUAGES
            from PySide6.QtWidgets import QPushButton
            for language in SUPPORTED_LANGUAGES:
                set_language(language)
                message = tr('「{name}」の登録を削除しますか？\nモデル設定とホットキーも削除されます。モデルファイル自体は削除しません。').format(name='Sample Model')
                dialog = AppMessageDialog('モデル登録の削除', message, window, confirm=True)
                dialog.setFixedSize(480, 290)
                dialog.show()
                self.processEvents()
                defaults = [b for b in dialog.findChildren(QPushButton) if b.isDefault()]
                # Explicit defaults trigger Windows' snap-to-default cursor move.
                assert not defaults
                assert any(b.text() == tr('キャンセル') for b in dialog.findChildren(QPushButton))
                assert dialog.grab().save(str(scratch / ('delete-' + language + '.png')))
                dialog.reject()
                dialog.deleteLater()
            set_language('ko_KR')
            window.setMinimumWidth(940)
            window.resize(1000, 810)
            window.presets = [dict(id='sample-' + str(i), name='Sample ' + str(i), model_path='', index_path='', icon_path='') for i in range(8)]
            window.refresh_preset_area()
            self.processEvents()
            assert window.grab().save(str(scratch / 'model-grid.png'))
            menu = window.create_model_menu('sample-3')
            menu.show()
            self.processEvents()
            assert menu.grab().save(str(scratch / 'model-menu.png'))
            menu.hide()
            menu.deleteLater()
            from program_settings import ProgramSettingsDialog
            dialog = ProgramSettingsDialog(window)
            dialog.show()
            for index in range(dialog.tabs.count()):
                dialog.tabs.setCurrentIndex(index)
                self.processEvents()
                assert dialog.grab().save(str(scratch / ('program-settings-' + str(index) + '.png')))
            from theme_manager import set_dark
            set_dark(True)
            self.processEvents()
            assert window.grab().save(str(scratch / 'dark-main.png'))
            for index in range(dialog.tabs.count()):
                dialog.tabs.setCurrentIndex(index)
                self.processEvents()
                assert dialog.grab().save(str(scratch / ('dark-settings-' + str(index) + '.png')))
            set_dark(False)
            dialog.reject()
            dialog.deleteLater()
            report = dict(success=True, title=window.windowTitle(), expected_title=WINDOW_TITLE,
                          font=self.font().family(),
                          language=window.language, converting=window.is_converting,
                          screenshot=str(screenshot), executable=sys.executable,
                          physical_audio_devices_queried=False, schema=2,
                          source_root=str(root), source_override=args.source_root is not None,
                          scratch=str(scratch), **samples,
                          check_scripts={name: sha256(Path(__file__).with_name(name))
                                         for name in ('ui_smoke.py', 'ui_smoke_checks.py')})
        except Exception:
            report = dict(success=False, error=traceback.format_exc())
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        self.exit(0 if report['success'] else 1)


client.QApplication = CheckedApplication
raise SystemExit(client.main())

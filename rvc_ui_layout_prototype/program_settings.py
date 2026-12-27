"""Application preferences and portable backup data; never owns audio streams."""
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import uuid
import base64

from PySide6.QtCore import Qt, QUrl, QTimer, QSize, QSignalBlocker
from shiboken6 import isValid
from PySide6.QtGui import QDesktopServices, QKeySequence, QIcon
from window_presentation import PreparedDialog as QDialog
from PySide6.QtWidgets import (QAbstractSpinBox, QVBoxLayout, QHBoxLayout, QFormLayout,
                              QTabWidget, QWidget, QComboBox, QKeySequenceEdit, QButtonGroup, QToolButton, QStyledItemDelegate,
                              QTableWidget, QTableWidgetItem, QHeaderView, QTextBrowser, QLineEdit, QFrame, QSizePolicy, QScrollArea)
from ui_i18n import LocalLabel as QLabel, LocalCheckBox as QCheckBox, tr, retranslate_tree, SUPPORTED_LANGUAGES, LANGUAGE_NAMES, localize_shortcut_editor, configure_language_combo
from error_text import describe_error
from widgets import (ModelPresetDialog, button, combo_box, checkbox, radio, AppMessageDialog,
                     settings_detail_hint, MaterialSlider, gain_editor_style)
from widgets import ShortcutEdit as QKeySequenceEdit
from global_hotkeys import parse_hotkey
from design_tokens import APP_VERSION, DEV_SUFFIX, PRODUCT_NAME, SETTINGS_ROW_SPACING
from settings_widgets import EqualTabBar, TableFrame, StudioLogo, BackupTable, InlineErrorLabel
from theme_manager import set_dark
from rvc_ui_layout_prototype.app_environment import PROFILE
from rvc_ui_layout_prototype.realtime_timing import (
    DEFAULT_MONITOR_DELAY_MS, MAX_MONITOR_DELAY_MS, monitor_delay_ms,
)
from numeric_fields import IntegerField

ACTIONS = {
    'convert': '変換の開始・停止',
    'output': '出力のオン・オフ',
    'monitor': 'モニタのオン・オフ',
    'passthrough': 'パススルーのオン・オフ',
    'mini': 'ミニモードの切り替え',
    'window': 'ウィンドウの表示・非表示',
    'pause': 'ホットキーの一時停止・再開',
}
DEFAULTS = dict(start_last=True, preload=True, auto_start=False, shortcuts={}, hotkeys_enabled=True, dark_mode=False,
                confirm_passthrough=True, low_latency_monitor=False, auto_device_sample_rate=True,
                monitor_delay_ms=DEFAULT_MONITOR_DELAY_MS,
                show_sample_models=True, startup_mode='realtime', show_tooltips=True)
if PROFILE.development:
    DEFAULTS.update(preload=False, hotkeys_enabled=False)


COMPUTE_ROW_HEIGHT = 40
GENERAL_ROW_HEIGHT = 40
SETTINGS_MINIMUM = QSize(680, 655)
SCROLL_WIDTH = 6


def preferences(value):
    result = deepcopy(DEFAULTS)
    if isinstance(value, dict):
        if value.get('startup_mode') in ('realtime', 'file'):
            result['startup_mode'] = value['startup_mode']
        for key in ('start_last', 'preload', 'auto_start', 'hotkeys_enabled', 'dark_mode', 'confirm_passthrough',
                    'low_latency_monitor', 'auto_device_sample_rate', 'show_sample_models', 'show_tooltips'):
            if isinstance(value.get(key), bool):
                result[key] = value[key]
        result['monitor_delay_ms'] = monitor_delay_ms(value.get('monitor_delay_ms'))
        shortcuts = value.get('shortcuts', {})
        if isinstance(shortcuts, dict):
            result['shortcuts'] = {k: v for k, v in shortcuts.items() if k in ACTIONS and isinstance(v, str)}
    if not result['start_last']:
        result['auto_start'] = False
    return result


def encode_backup(presets, state):
    return dict(format='blackwhale-client-backup', version=1,
                presets=deepcopy(presets), ui_state=deepcopy(state))


def legacy_dormant_hotkey(text):
    """Older editors could save a single unsupported Qt chord while hiding a model."""
    if not isinstance(text, str) or not text:
        return False
    try:
        parse_hotkey(text)
    except ValueError:
        sequence = QKeySequence.fromString(text, QKeySequence.PortableText)
        return sequence.count() == 1 and sequence.toString(QKeySequence.PortableText) == text
    return False


def decode_backup(document):
    from settings_transfer import decode_transfer, FORMAT
    invalid = 'バックアップの形式または値が正しくありません。'
    if (not isinstance(document, dict) or document.get('format') != 'blackwhale-client-backup'
            or type(document.get('version')) is not int or document['version'] != 1):
        raise ValueError(invalid)
    presets, state = document.get('presets'), document.get('ui_state')
    if not isinstance(presets, list) or len(presets) > 10000 or not isinstance(state, dict):
        raise ValueError(invalid)
    ids, combinations = set(), set()
    from sample_models import is_sample
    show_samples = preferences(state.get('program'))['show_sample_models']
    for item in presets:
        if not isinstance(item, dict):
            raise ValueError(invalid)
        identifier = item.get('id')
        if not isinstance(identifier, str) or not identifier or identifier.startswith('app:') or identifier in ids:
            raise ValueError(invalid)
        ids.add(identifier)
        for key in ('name', 'model_path', 'index_path', 'icon_path'):
            if not isinstance(item.get(key, ''), str):
                raise ValueError(invalid)
        saved = item.get('settings')
        if saved is not None:
            decode_transfer(dict(format=FORMAT, version=1, settings=saved))
        active = item.get('hidden') is not True and (show_samples or not is_sample(item))
        text = item.get('hotkey', '')
        if not active and legacy_dormant_hotkey(text):
            continue  # Preserve the original for correction without registering it.
        shortcut = parse_hotkey(text)[0]
        if shortcut and active:
            if shortcut in combinations:
                raise ValueError('ホットキーが重複しています。')
            combinations.add(shortcut)
    for shortcut in preferences(state.get('program'))['shortcuts'].values():
        normalized = parse_hotkey(shortcut)[0]
        if normalized and normalized in combinations:
            raise ValueError('ホットキーが重複しています。')
        if normalized:
            combinations.add(normalized)
    # UI state can originate on another PC. Reject malformed nested containers
    # before any live file is touched; device/model existence is checked at use.
    if 'parameters' in state and not isinstance(state['parameters'], dict):
        raise ValueError(invalid)
    for value in state.get('parameters', {}).values():
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(invalid)
    for key in ('sample_rate', 'monitor_volume'):
        if key in state and (type(state[key]) not in (int, float) or not math.isfinite(state[key])):
            raise ValueError(invalid)
    if 'sample_rate' in state and not 8000 <= state['sample_rate'] <= 384000:
        raise ValueError(invalid)
    for key in ('audio_input_index', 'audio_output_index', 'audio_monitor_index'):
        if key in state and state[key] is not None and type(state[key]) is not int:
            raise ValueError(invalid)
    if state.get('preset_id') is not None and not isinstance(state['preset_id'], str):
        raise ValueError(invalid)
    for key in ('mini_window', 'file_converter'):
        if key in state and not isinstance(state[key], dict):
            raise ValueError(invalid)
    for key in ('language', 'audio_host', 'audio_input', 'audio_output', 'audio_monitor', 'audio_monitor_host', 'sample_rate_mode', 'output_mode', 'algorithm'):
        if key in state and not isinstance(state[key], str):
            raise ValueError(invalid)
    from model_settings import factory_settings
    from fade_modes import MODE_KEY, valid_fade_modes
    for key, default in factory_settings().items():
        if key not in state or key == 'parameters':
            continue
        value = state[key]
        if key == MODE_KEY:
            valid = valid_fade_modes(value)
        elif isinstance(default, bool):
            valid = isinstance(value, bool)
        elif isinstance(default, str):
            valid = isinstance(value, str)
        else:
            valid = type(value) in (int, float) and math.isfinite(value)
        if not valid:
            raise ValueError(invalid)
    return deepcopy(presets), deepcopy(state)


def _replace_bytes(path, content):
    temporary = path.with_name('.' + path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def recover_restore(presets_path, state_path):
    journal = state_path.with_name('settings-restore-journal.json')
    if not journal.exists():
        return
    # Decode the entire pair before deleting or replacing either original.
    # A broken journal must leave both settings files available for recovery.
    try:
        previous = json.loads(journal.read_text(encoding='utf-8-sig'))
    except RecursionError as error:
        raise ValueError('Invalid settings restore journal') from error
    pending = []
    for path, key in ((presets_path, 'presets'), (state_path, 'state')):
        text = previous[key]
        if text is None:
            content = None
        elif isinstance(text, str):
            content = text.encode('utf-8')  # Legacy plain-text journal.
        elif isinstance(text, dict) and isinstance(text.get('base64'), str):
            content = base64.b64decode(text['base64'], validate=True)
        else:
            raise ValueError('Invalid settings restore journal entry')
        pending.append((path, content))
    for path, content in pending:
        if content is None:
            path.unlink(missing_ok=True)
        else:
            _replace_bytes(path, content)
    journal.unlink()


def restore_pair(presets_path, state_path, presets, state, writer, apply_runtime=None):
    """Journal fixed target files before replacing either; recover after a crash."""
    journal = state_path.with_name('settings-restore-journal.json')
    recover_restore(presets_path, state_path)
    previous = {key: {'base64': base64.b64encode(path.read_bytes()).decode('ascii')} if path.exists() else None
                for path, key in ((presets_path, 'presets'), (state_path, 'state'))}
    writer(journal, previous)
    try:
        writer(presets_path, presets)
        writer(state_path, state)
        if apply_runtime is not None:
            apply_runtime()
        journal.unlink()
    except Exception:
        recover_restore(presets_path, state_path)
        raise


class ProgramSettingsDialog(QDialog):
    def __init__(self, window, parent=None):
        # Keep the state owner separate from the visible presentation parent.
        super().__init__(window if parent is None else parent)
        self.setProperty('disableWindowTransitions', True)
        self.window = window
        self._info_fit_timer = QTimer(self)
        self._info_fit_timer.setSingleShot(True)
        self._info_fit_timer.timeout.connect(self._fit_info_page)
        self._original_dark = window.program_preferences['dark_mode']
        self._original_language = window.language
        self.setWindowTitle('プログラム設定')
        self.setObjectName('ModelPresetDialog')
        self.setStyleSheet(ModelPresetDialog._style_sheet(self) + EqualTabBar.STYLE + '''
            QTabWidget::pane { border: 1px solid #DFE4EC; border-radius: 8px; background: #FFFFFF; margin-top: 12px; }
            QComboBox[comboKind="MaterialComboBox"] { background: #F7F8FA; color: #202C3E; border: 1px solid #DFE4EC; border-radius: 13px; padding: 0 34px 0 12px; font-size: 13px; font-weight: 600; }
            QComboBox::drop-down { border: none; width: 0; }
            QComboBox::down-arrow { image: none; }
            QComboBox QAbstractItemView { background: white; color: #202C3E; selection-background-color: #304565; selection-color: white; padding: 6px; border: 1px solid #DFE4EC; }
            QComboBox QAbstractItemView::item { min-height: 30px; }
            QCheckBox#CheckControl { font-size: 14px; padding: 0; }
            QRadioButton#RadioControl { font-size: 14px; color: #202C3E; padding: 0; }
            QCheckBox#ShortcutEnable { font-size: 15px; font-weight: 700; }
            QLabel#SettingsHint { color: #63738B; font-size: 12px; }
            QLabel#StartupOption:disabled { color: #63738B; }
            QPushButton#DialogOutlined:disabled { background: #E9EDF3; border-color: #DFE4EC; color: #63738B; }
            QPushButton { min-width: 0px; padding: 0 14px; }
            QPushButton:hover:enabled { background: #E9EDF3; }
            QTableWidget::item { padding: 8px 12px; }
            QCheckBox { spacing: 8px; padding: 3px; color: #202C3E; }
            QTableWidget, QTextBrowser { background: white; border: 1px solid #DFE4EC; border-radius: 6px; }
            QFrame#RoundedTableFrame { background: white; border: 1px solid #DFE4EC; border-radius: 8px; }
            QTableWidget#SettingsTable { background: white; color: #202C3E; border: none; border-radius: 0; outline: none; }
            QTableWidget#SettingsTable::item { border: none; padding: 8px 10px; }
            QTableWidget#SettingsTable::item:hover { background: #F7F8FA; }
            QTableWidget#SettingsTable::item:selected { background: #E9EDF3; color: #202C3E; }
            QTableWidget#BackupTable { background: transparent; color: #202C3E; border: none; outline: none; }
            QTableWidget#BackupTable::item { background: transparent; border: none; padding: 8px 10px; }
            QTableWidget#BackupTable QHeaderView::section { border-bottom: 2px solid #C6D1E1; }
            QTextEdit { background: #F7F8FA; color: #202C3E; border: 1px solid #DFE4EC; border-radius: 8px; padding: 8px; }
            QLabel#InfoText { font-size: 14px; color: #202C3E; }
            QLabel#InfoTitle { font-size: 17px; font-weight: 600; color: #202C3E; }
            QLabel#BrandTitle { font-size: 23px; font-weight: 600; color: #202C3E; }
            QLabel#BrandVersion { font-size: 14px; font-weight: 400; color: #4B596D; }
            QFrame#ContactCard { background: #F7F8FA; border: 1px solid #DFE4EC; border-radius: 10px; }
            QLabel#InfoLegal { font-size: 12px; color: #4B596D; }
            QHeaderView::section { background: #E9EDF3; border: none; padding: 7px; color: #202C3E; }
        ''')
        self.resize(720, 695)
        self.setMinimumSize(SETTINGS_MINIMUM)
        self._work_screen = None
        self._scrolling_pages = False
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 15)
        self.tabs = QTabWidget()
        self.tabs.setTabBar(EqualTabBar())
        root.setSpacing(15)
        root.addWidget(self.tabs, 1)
        prefs = window.program_preferences

        general = QWidget()
        general_layout = QVBoxLayout(general)
        general_layout.setContentsMargins(18, 20, 18, 18)
        general_layout.setSpacing(6)
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(22)
        form.setVerticalSpacing(SETTINGS_ROW_SPACING)
        general_layout.addLayout(form)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        def add_general_row(label, field, expand=False):
            # Equal-height row shells keep every centre 50 px apart without
            # stretching the indicators or changing their click targets.
            label.setFixedHeight(GENERAL_ROW_HEIGHT)
            label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            row = QWidget()
            row.setFixedHeight(GENERAL_ROW_HEIGHT)
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(0)
            if isinstance(field, QWidget):
                row_layout.addWidget(field, 1 if expand else 0, Qt.AlignVCenter)
                if not expand:
                    row_layout.addStretch(1)
            else:
                row_layout.addLayout(field, 1)
            form.addRow(label, row)

        self.language_combo = combo_box(list(LANGUAGE_NAMES), expand=True)
        configure_language_combo(self.language_combo)
        self.language_combo.setItemDelegate(QStyledItemDelegate(self.language_combo))
        self.language_combo.view().setStyleSheet('QAbstractItemView::item { padding-left: 12px; padding-right: 12px; }')
        self.language_combo.setToolTip('言語')
        self.language_combo.setCurrentIndex(SUPPORTED_LANGUAGES.index(window.language))
        from file_dialog_style import NavigationIcon
        self.language_icon = QToolButton()
        self.language_icon.setAutoRaise(True)
        self.language_icon.setFixedSize(24, 24)
        self.language_icon.setIconSize(QSize(18, 18))
        self.language_icon.setCursor(Qt.PointingHandCursor)
        self.language_icon.setProperty('i18n_accessibleName', '言語')
        self.language_icon.setAccessibleName(tr('言語'))
        self.language_icon.setProperty('i18n_toolTip', '言語')
        self.language_icon.setToolTip(tr('言語'))
        self.language_icon.refresh_theme = lambda: self.language_icon.setIcon(QIcon(NavigationIcon('globe')))
        self.language_icon.refresh_theme()
        self.language_icon.clicked.connect(self.language_combo.showPopup)
        self.language_label = QLabel('言語')
        self.language_label.setBuddy(self.language_combo)
        language_field = QWidget()
        language_layout = QHBoxLayout(language_field)
        language_layout.setContentsMargins(0, 0, 0, 0)
        language_layout.setSpacing(8)
        language_layout.addWidget(self.language_icon)
        language_layout.addWidget(self.language_combo, 1)
        add_general_row(self.language_label, language_field, expand=True)
        self.light_radio = radio('ライトモード', not prefs['dark_mode'])
        self.dark_radio = radio('ダークモード', prefs['dark_mode'])
        self.light_radio.setToolTip('ライトモード')
        self.dark_radio.setToolTip('ダークモード')
        self.dark_check = self.dark_radio
        self.theme_group = QButtonGroup(self)
        theme_row = QHBoxLayout()
        theme_row.setSpacing(24)
        for choice in (self.light_radio, self.dark_radio):
            self.theme_group.addButton(choice)
            theme_row.addWidget(choice)
        theme_row.addStretch(1)
        self.dark_check.toggled.connect(set_dark)
        add_general_row(QLabel('外観'), theme_row)
        self.close_exit_radio = radio('完全に終了', not window.close_to_tray)
        self.close_tray_radio = radio('トレイに最小化', window.close_to_tray)
        self.close_exit_radio.setToolTip('Xボタンの動作: 完全に終了')
        self.close_tray_radio.setToolTip('Xボタンの動作: トレイに最小化')
        self.close_group = QButtonGroup(self)
        self.close_group.setExclusive(True)
        close_row = QHBoxLayout()
        close_row.setSpacing(24)
        for choice in (self.close_exit_radio, self.close_tray_radio):
            self.close_group.addButton(choice)
            close_row.addWidget(choice)
        close_row.addStretch(1)
        add_general_row(QLabel('Xボタンの動作'), close_row)
        self.startup_realtime_radio = radio('リアルタイム', prefs['startup_mode'] == 'realtime')
        self.startup_file_radio = radio('ファイル変換', prefs['startup_mode'] == 'file')
        self.startup_mode_group = QButtonGroup(self)
        startup_row = QHBoxLayout()
        startup_row.setSpacing(24)
        for choice in (self.startup_realtime_radio, self.startup_file_radio):
            self.startup_mode_group.addButton(choice)
            startup_row.addWidget(choice)
        startup_row.addStretch(1)
        add_general_row(QLabel('起動時のモード'), startup_row)
        option_width = max(choice.sizeHint().width() for choice in
                           (self.light_radio, self.close_exit_radio, self.startup_realtime_radio))
        for choice in (self.light_radio, self.close_exit_radio, self.startup_realtime_radio):
            choice.setFixedWidth(option_width)
        self.last_check = checkbox('')
        self.last_check.setChecked(prefs['start_last'])
        self.preload_check = checkbox('')
        self.preload_check.setChecked(prefs['preload'])
        self.auto_check = checkbox('')
        self.auto_check.setChecked(prefs['auto_start'])
        self.tooltips_check = checkbox('')
        self.tooltips_check.setChecked(prefs['show_tooltips'])
        self.tooltips_check.setToolTip('マウスを合わせたときに項目の説明を表示します。')
        self.last_check.setToolTip('起動時に最後に選択したモデルを自動的に選択します。')
        self.preload_check.setToolTip('変換開始前にモデルを読み込みます。ファイル変換モードでは事前読み込みしません。')
        self.auto_check.setToolTip('起動時に自動で変換を開始します。')
        self.startup_realtime_radio.setToolTip('起動時にリアルタイム変換モードを開きます。')
        self.startup_file_radio.setToolTip('起動時にファイル変換モードを開きます。')
        self.startup_hint = QLabel('リアルタイム起動時のみ有効')
        self.startup_hint.setObjectName('SettingsHint')
        self.startup_hint.setWordWrap(True)
        self.startup_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.startup_labels = {}
        for text, item in (('起動時に最後のモデルを選択', self.last_check),
                           ('起動時に自動で変換を開始', self.auto_check),
                           ('選択したモデルを事前に読み込む', self.preload_check),
                           ('ツールチップを表示', self.tooltips_check)):
            item.setFixedSize(24, 28)
            item.setProperty('i18n_accessibleName', text)
            item.setAccessibleName(tr(text))
            label = QLabel(text)
            label.setBuddy(item)
            if item in (self.auto_check, self.preload_check):
                label.setObjectName('StartupOption')
                self.startup_labels[item] = label
            if item is self.auto_check:
                row = QHBoxLayout()
                row.setSpacing(10)
                row.addWidget(item, 0, Qt.AlignLeft | Qt.AlignVCenter)
                row.addWidget(self.startup_hint, 1)
                add_general_row(label, row)
            else:
                add_general_row(label, item)
        self.last_check.toggled.connect(self._last_changed)
        self.startup_file_radio.toggled.connect(self._sync_startup_options)
        self._sync_startup_options()
        # Processing device. Staged and saved by its own dialog (it needs a restart),
        # so it is not part of _values() or the unsaved-changes check.
        self.compute_restart_requested = False
        self.compute_summary = InlineErrorLabel(elide_mode=Qt.ElideLeft)
        # 40 px is what the dialog style gives every button (min-height 38 + border); asking for less
        # left the button taller than its row, so it sat lower than the text beside it.
        self.compute_button = button('GPU・CPU 設定', 'DialogOutlined', fixed_height=COMPUTE_ROW_HEIGHT)
        self.compute_button.setToolTip('音声変換に使うデバイス（NVIDIA CUDA / AMD MIGraphX / Intel OpenVINO / CPU）を選びます。変更は再起動後に適用されます。')
        self.compute_button.clicked.connect(self._open_compute_settings)
        compute_row = QHBoxLayout()
        compute_row.setSpacing(12)
        compute_row.addWidget(self.compute_summary, 1)
        compute_row.addWidget(self.compute_button)
        self.compute_label = QLabel('変換デバイス')
        self.compute_label.setBuddy(self.compute_button)
        # Same height as the row, so the name, the current choice and the button share one centre line.
        self.compute_label.setFixedHeight(COMPUTE_ROW_HEIGHT)
        self.compute_summary.setFixedHeight(COMPUTE_ROW_HEIGHT)
        add_general_row(self.compute_label, compute_row)
        self._refresh_compute_summary()
        models = QWidget()
        models_layout = QVBoxLayout(models)
        models_layout.setContentsMargins(20, 24, 20, 20)
        models_layout.setSpacing(16)
        from model_management import ModelSettingsPanel
        self.model_panel = ModelSettingsPanel(window)
        models_layout.addWidget(self.model_panel, 1)
        general_layout.addStretch(1)
        self.tabs.addTab(general, tr('一般'))
        self._build_audio_tab(window)
        self.tabs.addTab(models, tr('モデル'))

        shortcuts = QWidget()
        layout = QVBoxLayout(shortcuts)
        layout.setContentsMargins(20, 24, 20, 20)
        layout.setSpacing(0)
        self.enabled_check = checkbox('ホットキーを有効にする')
        self.enabled_check.setToolTip('ホットキーの使用を有効にします。')
        self.enabled_check.setObjectName('ShortcutEnable')
        self.enabled_check.setMinimumHeight(28)
        self.enabled_check.setChecked(prefs['hotkeys_enabled'])
        enable_row = QHBoxLayout()
        enable_row.addWidget(self.enabled_check)
        enable_row.addStretch(1)
        self.shortcuts_disabled_hint = QLabel('ショートカットは無効になっています。')
        self.shortcuts_disabled_hint.setObjectName('SettingsHint')
        self.shortcuts_disabled_hint.setWordWrap(False)
        self.shortcuts_disabled_hint.setVisible(not prefs['hotkeys_enabled'])
        self.enabled_check.toggled.connect(lambda enabled: self.shortcuts_disabled_hint.setVisible(not enabled))
        enable_row.addWidget(self.shortcuts_disabled_hint)
        layout.addLayout(enable_row)
        layout.addSpacing(20)
        shortcut_form = QFormLayout()
        shortcut_form.setVerticalSpacing(12)
        shortcut_form.setHorizontalSpacing(20)
        self.shortcut_editors = {}
        for action, title in ACTIONS.items():
            row = QHBoxLayout()
            row.setSpacing(10)
            edit = QKeySequenceEdit(QKeySequence(prefs['shortcuts'].get(action, '')))
            edit.setMaximumSequenceLength(1)
            localize_shortcut_editor(edit)
            edit.setToolTip('Ctrl または Alt と、英数字・F1～F24を組み合わせてください。')
            if action == 'passthrough':
                edit.keySequenceChanged.connect(self._warn_passthrough_shortcut)
            clear = button('解除', 'DialogOutlined', fixed_width=92, fixed_height=38)
            clear.setToolTip('割り当てたホットキーを解除します。')
            clear.clicked.connect(edit.clear)
            row.addWidget(edit, 1)
            row.addWidget(clear)
            shortcut_form.addRow(QLabel(title), row)
            self.shortcut_editors[action] = edit
        layout.addLayout(shortcut_form)
        layout.addSpacing(18)
        hint = QLabel('Ctrl または Alt と、英数字・F1～F24を組み合わせてください。')
        hint.setWordWrap(True)
        hint.setObjectName('SettingsHint')
        layout.addWidget(hint)
        layout.addSpacing(22)
        layout.addWidget(QLabel('モデルのホットキー（保存すると適用されます）'))
        layout.addSpacing(12)
        table = BackupTable(columns=2)
        table.setHorizontalHeaderLabels([tr('モデル名'), tr('ホットキー')])
        self.model_shortcut_table = table
        table.setShowGrid(False)
        table.setMinimumHeight(130)
        table.verticalHeader().setDefaultSectionSize(52)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setSelectionMode(QTableWidget.SingleSelection)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        table.setColumnWidth(1, 290)
        table.verticalHeader().hide()
        self.model_shortcut_editors = {}
        for preset in window._shortcut_editor_presets():
            row = table.rowCount()
            table.insertRow(row)
            name = QTableWidgetItem(preset.get('name', ''))
            name.setToolTip(preset.get('name', ''))
            table.setItem(row, 0, name)
            cell = QWidget()
            cell.setStyleSheet('background: transparent;')
            cell_layout = QHBoxLayout(cell)
            cell_layout.setContentsMargins(8, 6, 8, 6)
            cell_layout.setSpacing(8)
            edit = QKeySequenceEdit(QKeySequence.fromString(preset.get('hotkey', ''), QKeySequence.PortableText))
            edit.setMaximumSequenceLength(1)
            localize_shortcut_editor(edit)
            edit.setAccessibleName(preset.get('name', ''))
            edit.setToolTip('Ctrl または Alt と、英数字・F1～F24を組み合わせてください。')
            clear = button('解除', 'DialogOutlined', fixed_width=92, fixed_height=36)
            clear.setToolTip('割り当てたホットキーを解除します。')
            clear.clicked.connect(edit.clear)
            cell_layout.addWidget(edit, 1)
            cell_layout.addWidget(clear)
            table.setCellWidget(row, 1, cell)
            self.model_shortcut_editors[preset['id']] = edit
        layout.addWidget(TableFrame(table))
        table.setObjectName('BackupTable')
        # Embedded editors own their vertical padding; item padding would clip
        # the 40px input inside a 52px row.
        table.setStyleSheet('QTableWidget#BackupTable::item { padding: 0px 10px; }')
        shortcut_scroll = QScrollArea()
        self._style_scroll_area(shortcut_scroll)
        shortcut_scroll.setContentsMargins(8, 8, 8, 8)
        shortcut_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        shortcut_scroll.setWidget(shortcuts)
        shortcuts.setAutoFillBackground(False)
        self.tabs.addTab(shortcut_scroll, tr('ホットキー'))

        backup = QWidget()
        layout = QVBoxLayout(backup)
        layout.setContentsMargins(20, 24, 20, 20)
        layout.setSpacing(16)
        actions = QHBoxLayout()
        create = button('バックアップを作成', 'DialogPrimary', fixed_width=144, fixed_height=40)
        create.setToolTip('全モデルの保存設定とアプリ設定をバックアップします。')
        create.clicked.connect(self._create_history)
        self.restore_history_button = button('選択した履歴を復元', 'DialogOutlined', fixed_width=180, fixed_height=40)
        self.restore_history_button.clicked.connect(self._restore_history)
        self.restore_history_button.setToolTip('選択したバックアップのモデル一覧とアプリ設定を復元します。')
        actions.addWidget(create)
        actions.addWidget(self.restore_history_button)
        self.rename_button = button('タイトルを変更', 'DialogOutlined', fixed_width=124, fixed_height=40)
        self.rename_button.setToolTip('選択したバックアップのタイトルを変更します。')
        self.rename_button.clicked.connect(self._rename_history)
        self.delete_history_button = button('削除', 'DialogOutlined', fixed_width=104, fixed_height=40)
        self.delete_history_button.clicked.connect(self._delete_history)
        self.delete_history_button.setToolTip('選択したバックアップだけを削除します。現在のモデルや設定は変更しません。')
        actions.addWidget(self.rename_button)
        actions.addWidget(self.delete_history_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.history_table = BackupTable()
        self.history_table.setHorizontalHeaderLabels([tr('タイトル'), tr('作成日時'), tr('モデル数')])
        self.history_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.history_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.history_table.setSelectionMode(QTableWidget.SingleSelection)
        self.history_table.setShowGrid(False)
        self.history_table.verticalHeader().hide()
        self.history_table.verticalHeader().setDefaultSectionSize(44)
        self.history_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.history_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        self.history_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
        self.history_table.setColumnWidth(1, 210)
        self.history_table.setColumnWidth(2, 86)
        self.history_table.itemSelectionChanged.connect(self._history_selection_changed)
        layout.addWidget(TableFrame(self.history_table), 1)
        self.history_table.setObjectName('BackupTable')
        self.history_empty = QLabel('バックアップ履歴はまだありません。')
        self.history_empty.setObjectName('SettingsHint')
        layout.addWidget(self.history_empty)
        layout.addSpacing(8)
        self.backup_scope = QLabel('設定とモデル一覧のみをバックアップします。モデルファイルは別途保管してください。')
        self.backup_scope.setObjectName('SettingsHint')
        self.backup_scope.setWordWrap(True)
        self.backup_scope.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.backup_scope)
        transfers = QHBoxLayout()
        transfers.addStretch(1)
        for title, callback in (('設定をエクスポート', window.backup_all_settings),
                                ('設定をインポート', self._restore)):
            item = button(title, 'DialogOutlined', fixed_width=200, fixed_height=40)
            item.setToolTip('全モデルの保存設定とアプリ設定をファイルにエクスポートします。' if title == '設定をエクスポート'
                            else '全モデルの保存設定とアプリ設定をファイルからインポートします。')
            item.clicked.connect(callback)
            transfers.addWidget(item)
        transfers.addStretch(1)
        layout.addLayout(transfers)
        logs = button('ログフォルダーを開く', 'DialogOutlined', fixed_width=200, fixed_height=38)
        logs.setToolTip('ログフォルダーを開きます。')
        logs.clicked.connect(window.open_logs_folder)
        layout.addWidget(logs, alignment=Qt.AlignRight)
        self.tabs.addTab(backup, tr('バックアップ'))
        self._refresh_history()

        info = QWidget()
        self.info_page = info
        layout = QVBoxLayout(info)
        layout.setContentsMargins(20, 30, 20, 18)
        layout.setSpacing(0)
        brand = QHBoxLayout()
        brand.setSpacing(24)
        self.brand_logo_column = QWidget()
        logo_layout = QVBoxLayout(self.brand_logo_column)
        logo_layout.setContentsMargins(0, 0, 0, 0)
        self.studio_logo = StudioLogo()
        self.studio_logo.setMinimumWidth(0)
        self.studio_logo.setMaximumWidth(16777215)
        self.studio_logo.setFixedHeight(108)
        logo_layout.addWidget(self.studio_logo)
        brand.addWidget(self.brand_logo_column, 1)
        self.brand_identity_column = QWidget()
        self.brand_identity_column.setFixedHeight(108)
        identity = QVBoxLayout(self.brand_identity_column)
        identity.setContentsMargins(0, 0, 0, 0)
        identity.setSpacing(4)
        title = QLabel(PRODUCT_NAME)
        self.brand_title = title
        title.setProperty('literalText', True)
        title.setObjectName('BrandTitle')
        title.setWordWrap(True)
        title.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        identity.addWidget(title)
        version_label = QLabel(DEV_SUFFIX.strip(' []') or 'v.' + APP_VERSION)
        self.brand_version = version_label
        version_label.setProperty('literalText', True)
        version_label.setObjectName('BrandVersion')
        version_label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        identity.addWidget(version_label)
        owner = QLabel('© 2026 Studio Blackwhale · MIT-licensed code')
        self.brand_copyright = owner
        owner.setProperty('literalText', True)
        owner.setObjectName('InfoLegal')
        owner.setWordWrap(True)
        owner.setAlignment(Qt.AlignLeft | Qt.AlignBottom)
        identity.addWidget(owner)
        identity.addStretch(1)
        brand.addWidget(self.brand_identity_column, 1)
        layout.addLayout(brand)
        layout.addSpacing(16)
        contact_card = QFrame()
        contact_card.setObjectName('ContactCard')
        contact_layout = QHBoxLayout(contact_card)
        contact_layout.setContentsMargins(18, 16, 18, 16)
        contact_layout.setSpacing(24)
        self.contact_intro_column = QWidget()
        contact_intro = QVBoxLayout(self.contact_intro_column)
        contact_intro.setContentsMargins(0, 0, 0, 0)
        contact_intro.setSpacing(6)
        contact_heading = QLabel('Contact')
        contact_heading.setProperty('literalText', True)
        contact_heading.setObjectName('InfoTitle')
        contact_intro.addWidget(contact_heading)
        contact_hint = QLabel('お問い合わせ・フィードバック')
        contact_hint.setObjectName('SettingsHint')
        contact_hint.setWordWrap(True)
        contact_intro.addWidget(contact_hint)
        contact_layout.addWidget(self.contact_intro_column, 1)
        self.contact_address_column = QWidget()
        addresses = QFormLayout(self.contact_address_column)
        addresses.setContentsMargins(0, 0, 0, 0)
        addresses.setHorizontalSpacing(18)
        addresses.setVerticalSpacing(10)
        for kind, address in (('EMAIL', 'studiokokugei@gmail.com'), ('X', '@StudioKokugei')):
            caption = QLabel(kind)
            caption.setProperty('literalText', True)
            caption.setObjectName('SettingsHint')
            value = QLabel(address)
            value.setProperty('literalText', True)
            value.setObjectName('InfoText')
            value.setTextFormat(Qt.PlainText)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            addresses.addRow(caption, value)
        contact_layout.addWidget(self.contact_address_column, 1)
        layout.addWidget(contact_card)
        layout.addStretch(1)
        layout.addSpacing(12)
        asio_notice = QLabel('ASIO is a registered trademark of Steinberg Media Technologies GmbH.')
        asio_notice.setProperty('literalText', True)
        asio_notice.setObjectName('InfoLegal')
        asio_notice.setWordWrap(True)
        asio_notice.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(asio_notice)
        layout.addSpacing(12)
        other = QLabel('利用規約・著作権およびライセンス')
        self.licenses_heading = other
        other.setObjectName('InfoText')
        layout.addWidget(other)
        layout.addSpacing(8)
        licenses = QTextBrowser()
        self.licenses_browser = licenses
        licenses.setMinimumHeight(200)
        licenses.setMaximumHeight(220)
        licenses.setOpenExternalLinks(False)
        # Not "root": that name is this dialog's main layout (used again below).
        base = Path(__file__).resolve().parents[1]
        notice = base / 'packaging' / 'COPYRIGHT-NOTICE.txt'
        if not notice.is_file():
            notice = base / 'COPYRIGHT-NOTICE.txt'
        self._license_texts = notice.read_text(encoding='utf-8-sig', errors='replace') if notice.is_file() else ''
        licenses.setPlainText(self._license_texts)
        layout.addWidget(licenses)
        self.tabs.addTab(info, tr('情報'))
        self.tabs.currentChanged.connect(self._schedule_info_fit)

        self.error_label = InlineErrorLabel()
        actions = QHBoxLayout()
        actions.setSpacing(12)
        actions.addWidget(self.error_label, 1)
        cancel = button('キャンセル', 'DialogOutlined', fixed_width=104, fixed_height=40)
        cancel.setToolTip('この編集を破棄して閉じます。')
        cancel.clicked.connect(self.reject)
        save = button('保存', 'DialogPrimary', fixed_width=104, fixed_height=40)
        save.setToolTip('設定画面の変更を保存して適用します。')
        save.clicked.connect(self.accept)
        actions.addWidget(cancel)
        actions.addWidget(save)
        root.addLayout(actions)
        retranslate_tree(self)
        self._initial_values = self._values()
        self.language_combo.currentIndexChanged.connect(self._preview_language)
        self._retranslate_settings()
        from easter_overlay import EasterOverlay
        self.easter_overlay = EasterOverlay(self)
        self.studio_logo.easter_requested.connect(self.easter_overlay.reveal)

    def _warn_passthrough_shortcut(self, sequence):
        if sequence.isEmpty():
            return
        from widgets import AppMessageDialog
        AppMessageDialog(
            'パススルーのホットキー',
            'このキーを押すと、確認なしでパススルーが切り替わります。',
            self).exec()

    def _refresh_history(self):
        current = self.history_table.item(self.history_table.currentRow(), 0)
        selected_id = current.data(Qt.UserRole) if current else None
        rows = self.window.history_backups()
        self._history_records = {record['id']: record for record in rows}
        self.history_table.setRowCount(0)
        for record in rows:
            row = self.history_table.rowCount()
            self.history_table.insertRow(row)
            kind = '手動バックアップ' if record['reason'] == '手動バックアップ' else '自動生成'
            title = QTableWidgetItem(record.get('title') or tr(kind))
            title.setData(Qt.UserRole, record['id'])
            title.setToolTip(title.text())
            self.history_table.setItem(row, 0, title)
            self.history_table.setItem(row, 1, QTableWidgetItem(record['timestamp'].strftime('%Y-%m-%d  %H:%M:%S')))
            self.history_table.setItem(row, 2, QTableWidgetItem(str(record['models'])))
        self.history_empty.setVisible(not rows)
        if rows:
            self.history_table.selectRow(next((i for i, record in enumerate(rows) if record['id'] == selected_id), 0))
        self._history_selection_changed()

    def _history_selection_changed(self):
        item = self.history_table.item(self.history_table.currentRow(), 0)
        for control in (self.restore_history_button, self.rename_button, self.delete_history_button):
            control.setEnabled(item is not None)

    def _rename_history(self):
        item = self.history_table.item(self.history_table.currentRow(), 0)
        if not item:
            return
        identifier = item.data(Qt.UserRole)
        dialog = QDialog(self)
        dialog.setWindowTitle(tr('タイトルを変更'))
        dialog.resize(480, 160)
        layout = QVBoxLayout(dialog)
        editor = QLineEdit(item.text())
        editor.setMaxLength(120)
        editor.setAccessibleName(tr('タイトル'))
        editor.setToolTip(tr('タイトルは1～120文字の1行で入力してください。'))
        editor.selectAll()
        layout.addWidget(editor)
        hint = QLabel('タイトルは1～120文字の1行で入力してください。')
        layout.addWidget(hint)
        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel = button('キャンセル', 'DialogOutlined')
        cancel.clicked.connect(dialog.reject)
        save = button('保存', 'DialogPrimary')
        def commit():
            from backup_history import update_title
            import main_window
            try:
                update_title(self.window._history_directory(), identifier, editor.text(), main_window._atomic_write_json)
            except (OSError, ValueError) as exc:
                AppMessageDialog('保存できませんでした', tr(describe_error(exc)), dialog).exec()
                return
            dialog.accept()
        save.clicked.connect(commit)
        actions.addWidget(cancel)
        actions.addWidget(save)
        layout.addLayout(actions)
        editor.setFocus()
        if dialog.exec():
            self._refresh_history()
            for row in range(self.history_table.rowCount()):
                if self.history_table.item(row, 0).data(Qt.UserRole) == identifier:
                    self.history_table.selectRow(row)
                    break
        dialog.deleteLater()

    def _delete_history(self):
        item = self.history_table.item(self.history_table.currentRow(), 0)
        if not item:
            return
        if not AppMessageDialog('バックアップを削除', '選択したバックアップを一覧から削除しますか？現在の設定やモデルは削除されません。', self, confirm=True, confirm_text='削除').exec():
            return
        from backup_history import delete_snapshot
        try:
            delete_snapshot(self.window._history_directory(), item.data(Qt.UserRole))
        except (OSError, ValueError) as exc:
            AppMessageDialog('保存できませんでした', tr(describe_error(exc)), self).exec()
            return
        self._refresh_history()

    def showEvent(self, event):
        super().showEvent(event)
        if self._work_screen is None:
            self.windowHandle().screenChanged.connect(self._watch_screen)
        self._watch_screen(self.screen())

    def _watch_screen(self, screen):
        if screen is None:
            return
        if screen != self._work_screen:
            if self._work_screen is not None and isValid(self._work_screen):
                self._work_screen.availableGeometryChanged.disconnect(self._fit_work_area)
            self._work_screen = screen
            screen.availableGeometryChanged.connect(self._fit_work_area)
        self._fit_work_area(screen.availableGeometry())

    @staticmethod
    def _style_scroll_area(scroll):
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet('QScrollArea { border: none; background: transparent; }')
        from design_tokens import PRIMARY
        scroll.verticalScrollBar().setStyleSheet(
            f'QScrollBar:vertical {{ background: transparent; width: {SCROLL_WIDTH}px; margin: 0; }} '
            f'QScrollBar::handle:vertical {{ background: {PRIMARY}; border-radius: 3px; min-height: 30px; }} '
            'QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; } '
            'QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }')

    def _scroll_pages(self):
        # Keep the tab bar and action row stationary. The shortcuts page
        # already has its own scroll area, so never put it inside another.
        if self._scrolling_pages:
            return
        self._scrolling_pages = True
        current = self.tabs.currentIndex()
        with QSignalBlocker(self.tabs):
            for index in range(self.tabs.count()):
                page = self.tabs.widget(index)
                if isinstance(page, QScrollArea):
                    continue
                title = self.tabs.tabText(index)
                self.tabs.removeTab(index)
                scroll = QScrollArea()
                self._style_scroll_area(scroll)
                # Audio rows reflow on small displays. Preserve the minimum
                # width of pages with tables or fixed-width controls.
                if page is self._audio_page:
                    page.layout().setContentsMargins(10, 12, 10, 12)
                    # Keep both painted radio labels intact even with a wider
                    # fallback font. Wrap their row before truncating the text.
                    self._audio_rate_row.setSpacing(10)
                else:
                    page.setMinimumWidth(SETTINGS_MINIMUM.width() - 42)
                scroll.setWidget(page)
                page.setAutoFillBackground(False)
                self.tabs.insertTab(index, scroll, title)
            self.tabs.setCurrentIndex(current)

    def _fit_work_area(self, bounds):
        # Leave a small inset for fractional-DPI frame rounding.
        bounds = bounds.adjusted(4, 4, -4, -4)
        frame = self.frameGeometry()
        available = bounds.size() - (frame.size() - self.size())
        minimum = QSize(SETTINGS_MINIMUM)
        if available.isEmpty():
            return
        if available.width() < minimum.width() or available.height() < minimum.height():
            self._scroll_pages()
        if self._scrolling_pages:
            minimum.setWidth(minimum.width() + SCROLL_WIDTH)
        self.setMinimumSize(minimum.boundedTo(available))
        self.setMaximumSize(available)
        self.resize(self.size().boundedTo(available))
        # On entry and screen changes, keep even the bottom row visible.
        frame = self.frameGeometry()
        self.move(max(bounds.left(), min(frame.x(), bounds.right() - frame.width() + 1)),
                  max(bounds.top(), min(frame.y(), bounds.bottom() - frame.height() + 1)))
        self._schedule_info_fit()

    def _schedule_info_fit(self, *args):
        # Owned timer is cancelled with the dialog (no callback to a dead UI).
        self._info_fit_timer.start(0)

    def _fit_info_page(self):
        if not self.info_page.isVisible():
            return
        layout = self.info_page.layout()
        layout.invalidate()
        required = max(layout.minimumSize().height(), layout.totalHeightForWidth(self.info_page.width()))
        missing = required - self.info_page.height()
        if not self._scrolling_pages and missing > 0:
            if self.height() + missing <= self.maximumHeight():
                self.resize(self.width(), self.height() + missing)
                self._fit_work_area(self._work_screen.availableGeometry())
            else:
                self._scroll_pages()
                self._fit_work_area(self._work_screen.availableGeometry())
        if self._scrolling_pages:
            self.info_page.setMinimumHeight(required)

    def _create_history(self):
        try:
            self.window.create_history_backup()
        except (OSError, ValueError) as exc:
            AppMessageDialog('保存できませんでした', describe_error(exc), self).exec()
            return
        self._refresh_history()

    def _restore_history(self):
        item = self.history_table.item(self.history_table.currentRow(), 0)
        if item and self.window.restore_history_backup(item.data(Qt.UserRole)):
            # Do not undo the newly restored language/theme as a discarded preview.
            QDialog.accept(self)

    def _sync_startup_options(self):
        # File startup bypasses both actions. Keep the preferences for the
        # next time the user chooses realtime startup.
        realtime = not self.startup_file_radio.isChecked()
        self.startup_hint.setVisible(not realtime)
        self.auto_check.setEnabled(realtime and self.last_check.isChecked())
        self.preload_check.setEnabled(realtime)
        for item, label in self.startup_labels.items():
            label.setEnabled(item.isEnabledTo(self))

    def _last_changed(self, checked):
        if not checked:
            self.auto_check.setChecked(False)
        self._sync_startup_options()

    def _restore(self):
        if self.window.restore_all_settings():
            QDialog.accept(self)

    def _build_audio_tab(self, window):
        """Stage audio preferences here and apply them through the existing save path."""
        self._audio_page = audio = QWidget()
        audio_layout = QVBoxLayout(audio)
        audio_layout.setContentsMargins(18, 20, 18, 18)
        audio_layout.setSpacing(6)
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(22)
        form.setVerticalSpacing(SETTINGS_ROW_SPACING)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        audio_layout.addLayout(form)
        self.sample_model_rate_radio = radio('モデルに合わせる', window.sample_model_rate_radio.isChecked())
        self.sample_device_rate_radio = radio('デバイスに合わせる', window.sample_device_rate_radio.isChecked())
        self.sample_mode_group = QButtonGroup(self)
        rate_row = self._audio_rate_row = QHBoxLayout()
        rate_row.setSpacing(24)
        for choice in (self.sample_model_rate_radio, self.sample_device_rate_radio):
            self.sample_mode_group.addButton(choice)
            choice.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            rate_row.addWidget(choice)
        rate_row.addStretch(1)
        is_asio = window._current_audio_host_is_asio()
        self.sample_model_rate_radio.setEnabled(not is_asio)
        if is_asio:
            self.sample_device_rate_radio.setChecked(True)
        rate_hint = ('ASIO使用時はデバイスサンプリングレートに固定されます。' if is_asio else
                     'モデルまたは出力デバイスのサンプリングレートを使用します。ASIOではデバイスに固定されます。')
        rate_label = QLabel('レートの基準')
        for control in (rate_label, self.sample_model_rate_radio, self.sample_device_rate_radio):
            control.setToolTip(rate_hint)
        form.addRow(rate_label, rate_row)
        self.auto_device_rate_check = checkbox('')
        self.auto_device_rate_check.setFixedSize(24, 28)
        self.auto_device_rate_check.setProperty('i18n_accessibleName', '自動デバイスサンプリングレート')
        self.auto_device_rate_check.setAccessibleName(tr('自動デバイスサンプリングレート'))
        self.auto_device_rate_check.setChecked(window.program_preferences.get('auto_device_sample_rate', True))
        auto_label = QLabel('自動デバイスサンプリングレート')
        auto_rate_help = '選択したサンプリングレートが使えない場合は、デバイスに合わせて切り替えます。\nWASAPI 共有モードでは入力・出力・モニタごとに自動変換します。オフにすると両方の機能が無効になります。'
        for control in (auto_label, self.auto_device_rate_check):
            control.setToolTip(auto_rate_help)
        auto_label.setBuddy(self.auto_device_rate_check)
        form.addRow(auto_label, self.auto_device_rate_check)
        self.auto_device_rate_hint = settings_detail_hint(auto_rate_help)
        form.addRow(self.auto_device_rate_hint)
        self.passthrough_confirm_check = checkbox('')
        self.passthrough_confirm_check.setFixedSize(24, 28)
        self.passthrough_confirm_check.setProperty('i18n_accessibleName', 'パススルー開始前に警告')
        self.passthrough_confirm_check.setAccessibleName(tr('パススルー開始前に警告'))
        self.passthrough_confirm_check.setChecked(window.program_preferences['confirm_passthrough'])
        passthrough_label = QLabel('パススルー開始前に警告')
        for control in (passthrough_label, self.passthrough_confirm_check):
            control.setToolTip('パススルー開始前に警告を表示するか選択します。')
        passthrough_label.setBuddy(self.passthrough_confirm_check)
        form.addRow(passthrough_label, self.passthrough_confirm_check)
        self.low_latency_monitor_check = checkbox('')
        self.low_latency_monitor_check.setFixedSize(24, 28)
        self.low_latency_monitor_check.setProperty('i18n_accessibleName', '低遅延モニタを使用')
        self.low_latency_monitor_check.setAccessibleName(tr('低遅延モニタを使用'))
        self.low_latency_monitor_check.setChecked(window.program_preferences['low_latency_monitor'])
        low_latency_tip = '追加遅延と同期処理を使わず、変換後すぐに再生します。音が途切れたり、遅れが残る場合があります。'
        self.low_latency_monitor_check.setToolTip(low_latency_tip)
        low_latency_label = QLabel('低遅延モニタを使用')
        low_latency_label.setBuddy(self.low_latency_monitor_check)
        low_latency_label.setToolTip(low_latency_tip)
        form.addRow(low_latency_label, self.low_latency_monitor_check)
        delay_label = QLabel('モニタの追加遅延')
        delay_tip = 'メイン出力の再生予定時刻に加える時間です。出力時刻が不明な場合は最初の音声が基準です。モニタ機器が通知しない遅延は補正できません。値が小さすぎると音が途切れることがあります。'
        delay = self.monitor_delay_spin = IntegerField()
        delay.setRange(0, MAX_MONITOR_DELAY_MS)
        delay.setSingleStep(5)
        delay.setSuffix(' ms')
        delay.setFixedSize(84, 30)
        delay.setAlignment(Qt.AlignCenter)
        delay.setKeyboardTracking(False)
        delay.setButtonSymbols(QAbstractSpinBox.NoButtons)
        delay.setStyleSheet(gain_editor_style())
        delay.setProperty('i18n_accessibleName', 'モニタの追加遅延')
        delay.setAccessibleName(tr('モニタの追加遅延'))
        delay.setValue(monitor_delay_ms(window.program_preferences.get('monitor_delay_ms')))
        delay_label.setBuddy(delay)
        slider = self.monitor_delay_slider = MaterialSlider(Qt.Horizontal)
        slider.setRange(delay.minimum(), delay.maximum())
        slider.setSingleStep(delay.singleStep())
        slider.setPageStep(25)
        slider.setCursor(Qt.PointingHandCursor)
        slider.setMinimumWidth(92)
        slider.setMaximumWidth(162)
        slider.setValue(delay.value())
        slider.setProperty('i18n_accessibleName', 'モニタの追加遅延')
        slider.setAccessibleName(delay.accessibleName())
        slider.valueChanged.connect(delay.setValue)
        delay.valueChanged.connect(slider.setValue)
        delay_row = QHBoxLayout()
        delay_row.setSpacing(12)
        delay_row.addWidget(slider)
        delay_row.addWidget(delay)
        delay_row.addStretch(1)
        for control in (delay_label, delay, slider):
            control.setToolTip(delay_tip)
            control.setDisabled(self.low_latency_monitor_check.isChecked())
            self.low_latency_monitor_check.toggled.connect(control.setDisabled)
        form.addRow(delay_label, delay_row)
        self.low_latency_monitor_hint = settings_detail_hint('実際の時間差は機器によって異なります。メイン出力には影響しません。')
        form.addRow(self.low_latency_monitor_hint)
        self.exclusive_check = checkbox('')
        self.exclusive_check.setFixedSize(24, 28)
        self.exclusive_check.setProperty('i18n_accessibleName', 'WASAPI排他')
        self.exclusive_check.setAccessibleName(tr('WASAPI排他'))
        self.exclusive_check.setChecked(window.wasapi_exclusive_check.isChecked())
        wasapi_label = QLabel('WASAPI排他')
        for control in (wasapi_label, self.exclusive_check):
            control.setToolTip('WASAPIでのみ適用。他のアプリと共有できなくなる場合があります。変換中の変更は接続を再開します。')
        self.wasapi_label = wasapi_label
        form.addRow(wasapi_label, self.exclusive_check)
        audio_layout.addStretch(1)
        self.tabs.addTab(audio, tr('オーディオ'))

    def _refresh_compute_summary(self):
        import main_window as module
        from compute_dialog import NO_CUDA_HINT, summary
        from configs import compute_backend
        root = Path(__file__).resolve().parent.parent
        self.compute_summary.setText(summary(module.APP_DATA_DIR, root))
        if not compute_backend.cuda_runtime_available(root):
            self.compute_button.setToolTip(tr(NO_CUDA_HINT))

    def _open_compute_settings(self):
        import main_window as module
        from compute_dialog import ComputeDialog
        dialog = ComputeDialog(Path(__file__).resolve().parent.parent, module.APP_DATA_DIR, self)
        dialog.exec()
        restart = dialog.restart_requested
        dialog.deleteLater()
        self._refresh_compute_summary()
        if restart:
            # The choice is already saved. Keep the other staged settings too, then let the
            # owner restart once this dialog has closed (ProgramActions.open_program_settings).
            self.compute_restart_requested = True
            self.accept()

    def _values(self):
        value = dict(start_last=self.last_check.isChecked(), preload=self.preload_check.isChecked(),
                     startup_mode='file' if self.startup_file_radio.isChecked() else 'realtime',
                     auto_start=self.auto_check.isChecked(), hotkeys_enabled=self.enabled_check.isChecked(),
                     dark_mode=self.dark_radio.isChecked(),
                     confirm_passthrough=self.passthrough_confirm_check.isChecked(),
                     low_latency_monitor=self.low_latency_monitor_check.isChecked(),
                     monitor_delay_ms=self.monitor_delay_spin.value(),
                     auto_device_sample_rate=self.auto_device_rate_check.isChecked(),
                     show_sample_models=True,
                     show_tooltips=self.tooltips_check.isChecked(),
                     shortcuts={key: edit.keySequence().toString(QKeySequence.PortableText)
                                for key, edit in self.shortcut_editors.items()})
        return (value, self.close_tray_radio.isChecked(),
                SUPPORTED_LANGUAGES[self.language_combo.currentIndex()], self.exclusive_check.isChecked(),
                self.window.sample_rate_combo.currentText(),
                'device' if self.window._current_audio_host_is_asio() or self.sample_device_rate_radio.isChecked() else 'model',
                {key: edit.keySequence().toString(QKeySequence.PortableText)
                 for key, edit in self.model_shortcut_editors.items()},
                False, self.model_panel.changes())

    def _preview_language(self, index):
        self.window.on_language_changed(index, persist=False)
        self._retranslate_settings()

    def _retranslate_settings(self):
        retranslate_tree(self)
        self.licenses_browser.setPlainText(self._license_texts)
        for i, text in enumerate(('一般', 'オーディオ', 'モデル', 'ホットキー', 'バックアップ', '情報')):
            self.tabs.setTabText(i, tr(text))
        self.model_shortcut_table.setHorizontalHeaderLabels([tr('モデル名'), tr('ホットキー')])
        self.history_table.setHorizontalHeaderLabels([tr('タイトル'), tr('作成日時'), tr('モデル数')])
        width = max(self.light_radio.sizeHint().width(), self.close_exit_radio.sizeHint().width(),
                    self.startup_realtime_radio.sizeHint().width())
        self.light_radio.setFixedWidth(width)
        self.close_exit_radio.setFixedWidth(width)
        self.startup_realtime_radio.setFixedWidth(width)
        self._refresh_history()
        self._refresh_compute_summary()
        self._schedule_info_fit()

    def accept(self):
        try:
            self.window.apply_program_preferences(*self._values())
        except (OSError, ValueError) as exc:
            self.error_label.setText(describe_error(exc))
            return
        super().accept()

    def reject(self):
        if self._values() != self._initial_values:
            choice = self._ask_save_changes()
            if choice == 1:
                self.accept()
                return
            if choice != 2:
                return
        self._discard()

    def _ask_save_changes(self):
        prompt = QDialog(self)
        prompt.setWindowTitle(tr('変更を保存しますか？'))
        prompt.setMinimumWidth(480)
        layout = QVBoxLayout(prompt)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(22)
        text = QLabel('設定が変更されています。保存して閉じますか？')
        text.setWordWrap(True)
        layout.addWidget(text)
        actions = QHBoxLayout()
        for label, result in (('キャンセル', 0), ('保存せず閉じる', 2), ('保存', 1)):
            item = button(label, 'DialogPrimary' if result == 1 else 'DialogOutlined', fixed_width=138)
            item.clicked.connect(lambda checked=False, code=result: prompt.done(code))
            item.setAutoDefault(False)
            if result == 0:
                item.setFocus()
            actions.addWidget(item)
        layout.addLayout(actions)
        result = prompt.exec()
        prompt.deleteLater()
        return result

    def _discard(self):
        set_dark(self._original_dark)
        self.window.on_language_changed(SUPPORTED_LANGUAGES.index(self._original_language), persist=False)
        super().reject()

    def closeEvent(self, event):
        event.ignore()
        self.reject()

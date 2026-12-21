from PySide6.QtCore import Qt
from PySide6.QtCore import QEvent, QTimer, QSignalBlocker, QPoint
import json
import os
import tempfile
import uuid
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from rvc_ui_layout_prototype.app_environment import PROFILE
from configs import compute_backend

from PySide6.QtWidgets import (
    QApplication,
    QAbstractButton,
    QAbstractSpinBox,
    QComboBox,
    QFileDialog,
    QLineEdit,
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QMainWindow,
    QMenu,
    QScrollArea,
    QScrollBar,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyleOptionComboBox,
    QVBoxLayout,
    QWidget,
)

from design_tokens import (
    AUDIO_RATIO,
    BG,
    BORDER,
    BORDER_2,
    BOTTOM_CARD_GAP,
    BOTTOM_ROW_H,
    CARD,
    CARD_2,
    CARD_PADDING,
    CONSOLE_FONT,
    CONTENT_MAX_W,
    CURRENT_MODEL_H,
    DANGER,
    FIELD,
    FONT_FAMILY,
    GENERAL_RATIO,
    MODEL_PRESET_H,
    MODEL_WORKSPACE_H,
    PAGE_PADDING,
    PERFORMANCE_RATIO,
    PRIMARY,
    PRIMARY_LIGHT,
    PRIMARY_PRESSED,
    PURPLE_DARK,
    PURPLE_TEXT,
    SECTION_GAP,
    SUCCESS,
    TEXT,
    TEXT_MUTED,
    TEXT_SECONDARY,
    UiMetrics,
    WHITE,
    WINDOW_H,
    WINDOW_MIN_H,
    WINDOW_MIN_W,
    WINDOW_TITLE,
    WINDOW_W,
)
from widgets import (
    RefreshButton,
    MuteButton,
    AnimatedConvertButton,
    AnimatedModeSwitch,
    OutputToggles,
    AppMessageDialog,
    VerticalPresetScrollArea,
    LinkedSliderRow,
    FooterGainSlider,
    ModelPresetDialog,
    avatar,
    badge,
    button,
    card,
    checkbox,
    combo_box,
    field,
    label,
    radio,
    round_checkbox,
    slider_row,
    status_bar,
    popup_menu_style,
    RoundedMenu,
    route_toggle_style,
)
from realtime_backend import RealtimeBackendController, RealtimeSettings, _settings_to_state
from device_selection import match_device
from model_settings import (encode_settings, restore_settings, snapshot, factory_settings, factory_parameters,
                            migrate_parameters, GENERAL_PARAMETER_ROWS, PERFORMANCE_PARAMETER_ROWS)
from rvc_ui_layout_prototype.realtime_timing import (
    FADE_KEY, LOOKAHEAD_KEY, legacy_config_parameters, timing_seconds,
)
from rvc_ui_layout_prototype.monitor_output import MONITOR_DB_RANGE, monitor_db_to_volume, monitor_volume_to_db
from button_feedback import SaveFeedbackButton, button_feedback_style
from program_actions import ProgramActions
from mini_mode import MiniModeActions
from text_mode import TextModeActions
from window_chrome import ChromeWindow, TitleBar, TITLE_HEIGHT
from program_settings import preferences, recover_restore
from global_hotkeys import GlobalHotkeys
from hotkey_dialog import HotkeyDialog
from preset_drag import DragPresetCard as PresetCard, PresetGrid
from settings_transfer import (encode_transfer, decode_transfer,
                               encode_offline_transfer, merge_offline_transfer)
from fade_modes import MODE_KEY, read_fade_modes
from fade_controls import FadeControls
from sample_models import is_sample, load_samples, sync_presets
from ui_i18n import (LocalLabel as QLabel, LocalButton, tr, set_language, retranslate_tree, font_family,
                     backend_message_source,
                     SUPPORTED_LANGUAGES, LANGUAGE_NAMES, configure_language_combo,
                     with_parameter_aliases, set_tooltips_enabled, ALGORITHM_TOOLTIP)
from error_text import describe_error
from typography import tune_font

MAIN_CARD_W = UiMetrics.model_card_width_wide
RIGHT_CARD_W = UiMetrics.side_card_width_wide
MAIN_CARD_H = BOTTOM_ROW_H
PERFORMANCE_LIFT = LinkedSliderRow.ROW_HEIGHT + 6
MAIN_GRID_GAP = UiMetrics.card_gap
PRESET_COLUMN_W = MAIN_CARD_W
# Audio card: two gain rows were added and the rate row and rate-source radios moved
# to Program settings > Audio, a net 14 px (less would compress the rows). The model
# column shares the top row height; its bottom margin keeps the toolbar centred on the
# last audio row (monitor volume).
GAIN_ROWS_EXTRA_H = 14
PRESET_COLUMN_H = UiMetrics.model_card_height + 32 + GAIN_ROWS_EXTRA_H
MAIN_GRID_H = PRESET_COLUMN_H + MAIN_GRID_GAP + MAIN_CARD_H
PRESET_SCROLL_W = 411
PERFORMANCE_LABEL_WIDTH = 118
# Align the whole mute hit area with the device field, not just its glyph.
MUTE_LEADING_PAD = 16
# Keep slider length stable, centred between the speaker glyph and the value box.
SLIDER_WIDTH = 188
PARAMETER_TOOLTIPS = {
    "ノイズゲート": "小さい入力音を抑えます。-60 = オフ。値を上げると小さな声も途切れることがあります。\nAI入力ノイズ除去・出力ノイズ除去とは別の設定です。それぞれ個別に有効・無効を切り替えます。",
    "ピッチ": "声の高さを半音単位で調整します。0で元の高さを維持します。",
    "Index使用率": "モデルのIndexを参照する割合です。0でオフ。高すぎると発音が不自然になる場合があります。",
    "子音・息の保護": "右ほど子音や息の特徴を強く保護します。0でオフ。インデックス使用時に適用されます。",
    "サンプリング長さ": "一度に処理する音声の長さ（秒）です。長くすると処理の余裕が増えますが、遅延も増えます。",
    "プロセス数": "Harvestの音高検出に使うプロセス数です。他のアルゴリズムでは使用しません。",
    FADE_KEY: "音声ブロックを実際に重ねる長さ（秒）です。0.01～0.15秒で、サンプリング長さ以下にしてください。長くすると遅延も増え、ボコーダー使用時は計算量も大きく増えます。",
    LOOKAHEAD_KEY: "入力音声より後の音声を指定した秒数だけ待って受け取り、参照して推論します。\n指定した秒数だけ直接遅延が増えます。計算量が増えるため推論時間が増える場合があります。",
    "追加推論時間": "他のRVCクライアントの「追加推論時間」に相当する値です。\n入力音声より前の音声を指定した秒数だけ参照して推論します。計算量が増えるため推論時間が増える場合があります。",
    "追加コンテキスト": "マイナス値：他のRVCクライアントの「追加推論時間」に相当する値です。入力音声より前の入力を指定した秒数だけ参照して推論します。計算量が増えるため推論時間が増える場合があります。\n\nプラス値：入力音声より後の音声を指定した秒数だけ待って受け取り、参照して推論します。指定した秒数だけ直接遅延が増えます。また、計算量が増えるため推論時間が増える場合があります。",
    "音色": "声の響き（フォルマント）を変えます。左に動かすほど太く、右に動かすほど細く明るい声になります。"
            "声の高さ（ピッチ）は変わりません。",
    "音量バランス": "変換後の声の大きさを決めます。1に近いほどモデル本来の音量、"
                "0に近いほどマイク入力の強弱をそのまま反映します。",
}
PARAMETER_TOOLTIPS = with_parameter_aliases(PARAMETER_TOOLTIPS)
PRESET_SCROLL_H = 220 + GAIN_ROWS_EXTRA_H
PRESET_GRID_H_GAP = 18
PRESET_GRID_V_GAP = 12
PRESET_GRID_MARGIN_X = 0
PRESET_GRID_MARGIN_Y = 0

DPDFNET_STATUS_TEXT = {
    "disabled": "オフ",
    "enabled": "次回起動時に有効",
    "loading": "読込中",
    "initialized": "待機中",
    "running": "動作中",
    "stopped": "待機中",
    "restarting": "オーディオ再起動中…",
    "model_missing": "モデルなし・バイパス",
    "initialization_failed": "初期化失敗・バイパス",
    "runtime_failed": "実行失敗・バイパス",
}


LEGACY_PRESETS_PATH = Path(__file__).with_name("presets.json")
LEGACY_UI_STATE_PATH = Path(__file__).with_name("ui_state.json")


def _is_hidden_model(preset) -> bool:
    """Hidden from the model list by the user (kept in presets.json; older versions ignore the key)."""
    return preset.get("hidden") is True


def _writable_app_data_dir() -> Path:
    return PROFILE.data_directory(Path(__file__).resolve().parent)


APP_DATA_DIR = _writable_app_data_dir()
PRESETS_PATH = APP_DATA_DIR / "presets.json"
UI_STATE_PATH = APP_DATA_DIR / "ui_state.json"
_BLOCKED_SETTINGS = {}


def _atomic_write_json(path: Path, value) -> None:
    if path.resolve() in _BLOCKED_SETTINGS:
        raise OSError(tr("設定の読み込みに失敗したため、元のファイルを保護しています。修復してアプリを再起動してください。"))
    _write_json_unchecked(path, value)


def _write_json_unchecked(path: Path, value) -> None:
    """Low-level writer; protected targets require explicit recovery authorization."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        # Flush to disk before replacing: a crash or power loss right after
        # os.replace must never leave an empty or truncated settings file.
        raw = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if isinstance(value, dict) and value.get("format") == "blackwhale-client-backup":
            # A pre-restore snapshot must remain readable by the restore path.
            from backup_history import LIMIT
            if len(raw) > LIMIT:
                raise ValueError("バックアップが大きすぎます。")
        with temporary.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _load_json_with_migration(path: Path, legacy_path: Path, default):
    source = path if path.exists() else legacy_path if not PROFILE.development and legacy_path.exists() else None
    if source is None:
        return default
    try:
        value = json.loads(source.read_text(encoding="utf-8-sig"))
        if not isinstance(value, type(default)):
            raise ValueError("Unexpected settings format")
        if isinstance(default, list) and any(not isinstance(item, dict) for item in value):
            raise ValueError("Invalid preset record")
    except (ValueError, OSError) as exc:
        # Even a temporary read failure must not turn the source into defaults.
        backup = source.with_name(source.name + ".recovery-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8])
        if path.resolve() not in _BLOCKED_SETTINGS:
            try:
                original = source.read_bytes()
                with backup.open("xb") as recovery:
                    recovery.write(original)
            except OSError:
                backup = None
            _BLOCKED_SETTINGS[path.resolve()] = (source, backup, str(exc))
            _BLOCKED_SETTINGS[source.resolve()] = (source, backup, str(exc))
        print(f"[UI] failed to load {source}: {exc}", flush=True)
        return default
    if source == legacy_path:
        try:
            _atomic_write_json(path, value)
            print(f"[UI] migrated state to {path}", flush=True)
        except OSError as exc:
            print(f"[UI] failed to migrate {legacy_path}: {exc}", flush=True)
    return value



class ConfirmToggleButton(LocalButton):
    """Checkable button; a user click that would turn it on can be vetoed first.

    Programmatic setChecked() (e.g. a hotkey) never asks, by design.
    """

    def __init__(self, text, confirm=None):
        super().__init__(text)
        self.setCheckable(True)
        self.confirm = confirm

    def nextCheckState(self):
        if not self.isChecked() and self.confirm is not None and not self.confirm():
            return
        super().nextCheckState()

class MainWindow(TextModeActions, MiniModeActions, ProgramActions, ChromeWindow):
    def __init__(self):
        super().__init__()
        from dialog_policy import install_dialog_policy
        install_dialog_policy()
        self._settings_restart_required = False
        try:
            recover_restore(PRESETS_PATH, UI_STATE_PATH)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            for path in (PRESETS_PATH, UI_STATE_PATH):
                _BLOCKED_SETTINGS[path.resolve()] = (path, None, str(exc))
        self.presets = self._load_presets()
        self._sync_sample_presets()
        self.ui_state = self._load_ui_state() or self._load_legacy_ui_state()
        self.program_preferences = preferences(self.ui_state.get("program"))
        set_tooltips_enabled(self.program_preferences['show_tooltips'])
        # A pre-theme settings file means the original light appearance, not a new user.
        if (any(key != 'language' for key in self.ui_state)
                and (not isinstance(self.ui_state.get('program'), dict)
                     or 'dark_mode' not in self.ui_state['program'])):
            self.program_preferences['dark_mode'] = False
        self.tray_notice_seen = self.ui_state.get('tray_notice_seen') is True
        from theme_manager import set_dark
        set_dark(self.program_preferences['dark_mode'])
        self.close_to_tray = self.ui_state.get("close_to_tray") is not False
        self.language = set_language(self.ui_state.get("language", "ja_JP"))
        self.selected_preset_id = self._initial_preset_id()
        self.is_editing_preset = False
        self.current_model_fields = {}
        self.current_paths = {"model_path": "", "index_path": "", "icon_path": ""}
        self.is_converting = False
        self._file_mode = False
        self._processing_state = "idle"
        self._processing_reason = ""
        self._initial_window_fit_done = False
        self.output_mode = "raw"
        self.runtime_state = {}
        self._applying_model_settings = False
        self._footer_check_guard = False
        self.current_breakpoint = None
        self.preset_columns = UiMetrics.model_columns_wide
        self.preset_grid_h_gap = PRESET_GRID_H_GAP
        self.preset_grid_margin_x = PRESET_GRID_MARGIN_X
        self.preset_scroll_w = PRESET_SCROLL_W
        self.setWindowTitle(WINDOW_TITLE)
        self.setMinimumSize(WINDOW_MIN_W, WINDOW_MIN_H)
        self.setStyleSheet(self._style_sheet())
        self._build()
        self._apply_compute_limits()
        self.backend_controller = RealtimeBackendController(self)
        self.backend_controller.processing_status_changed.connect(self._on_processing_status_changed)
        self.backend_controller.started.connect(self._on_backend_started)
        self.backend_controller.stopped.connect(self._on_backend_stopped)
        self.backend_controller.error.connect(self._on_backend_error)
        self.backend_controller.metrics.connect(self._on_backend_metrics)
        self.backend_controller.latency_details.connect(self._on_latency_details)
        self.backend_controller.preload_started.connect(self._on_backend_preload_started)
        self.backend_controller.preloaded.connect(self._on_backend_preloaded)
        self.backend_controller.preload_error.connect(self._on_backend_preload_error)
        self.backend_controller.dpdfnet_status_changed.connect(
            self._on_dpdfnet_status_changed
        )
        self.backend_controller.dpdfnet_fallback.connect(self._on_dpdfnet_fallback)
        self.backend_controller.monitor_status_changed.connect(self._on_monitor_status)
        self._apply_ui_state(self.ui_state)
        self._model_settings_defaults = snapshot(self._collect_runtime_state())
        self._restore_selected_model_settings()
        self._sync_runtime_state()
        self.connect_actions()
        self._apply_initial_window_size()
        self.update_responsive_layout(self.width(), self.height())
        QApplication.instance().installEventFilter(self)
        retranslate_tree(self)
        for button in getattr(self, 'device_volume_buttons', {}).values():
            button.refresh_text()
        self.hotkeys = GlobalHotkeys(self, inert_while_paused=PROFILE.development)
        self.hotkeys.set_paused(not self.program_preferences['hotkeys_enabled'])
        self.hotkeys.activated.connect(self._on_model_hotkey, Qt.QueuedConnection)
        self.hotkeys.load(self._visible_presets() + [dict(id='app:' + key, hotkey=value)
                                          for key, value in self.program_preferences['shortcuts'].items()])
        self.hotkeys.set_paused(not self.program_preferences['hotkeys_enabled'])
        self._update_hotkey_status()
        QTimer.singleShot(100, self._startup_actions)
        if _BLOCKED_SETTINGS:
            QTimer.singleShot(0, self._show_settings_recovery_warning)

    def _show_settings_recovery_warning(self):
        paths = "\n".join(str(path) for path in _BLOCKED_SETTINGS)
        message = tr("設定ファイルを保護しています。プログラム設定のバックアップから、正常な履歴を復元するか設定ファイルをインポートしてください。元のファイルは復旧用に保存されます。")
        self.statusBar().showMessage(message)
        if self.isVisible() and QApplication.instance().platformName() != "offscreen":
            AppMessageDialog("設定ファイルの保護", message + "\n\n" + paths, self).exec()

    def _apply_initial_window_size(self):
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            self.resize(WINDOW_W, WINDOW_H)
            return
        available = screen.availableGeometry()
        frame_w = max(0, self.frameGeometry().width() - self.width())
        frame_h = max(0, self.frameGeometry().height() - self.height())
        max_w = max(1, available.width() - frame_w - 24)
        max_h = max(1, available.height() - frame_h - 24)
        self.setMinimumSize(min(WINDOW_MIN_W, max_w), min(WINDOW_MIN_H, max_h))
        width = min(WINDOW_W, max_w)
        self.update_responsive_layout(width, self.height())
        margins = self.centralWidget().layout().contentsMargins()
        # Gap below the cards includes the normal spacing before the separator.
        # Keep it explicit instead of accumulating unrelated height allowances.
        required_height = (max(MAIN_GRID_H, self.cards_grid.sizeHint().height()) + margins.top() + margins.bottom()
                           + self.centralWidget().layout().spacing() * 2 + TITLE_HEIGHT + 4
                           + UiMetrics.content_bottom_gap + self.footer_separator.height()
                           + self.footer_frame.height())
        height = min(max(WINDOW_MIN_H, required_height), max_h)
        self.resize(width, height)
        self.move(available.x() + (available.width() - width - frame_w) // 2,
                  available.y() + (available.height() - height - frame_h) // 2)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._initial_window_fit_done:
            self._initial_window_fit_done = True
            self._apply_initial_window_size()

    def _timestamp(self):
        return datetime.now().isoformat(timespec="seconds")

    def _load_presets(self):
        data = _load_json_with_migration(PRESETS_PATH, LEGACY_PRESETS_PATH, [])
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        return []

    def _save_presets(self):
        _atomic_write_json(PRESETS_PATH, self.presets)

    def _load_ui_state(self):
        data = _load_json_with_migration(UI_STATE_PATH, LEGACY_UI_STATE_PATH, {})
        return self._normalize_ui_state(data) if isinstance(data, dict) else {}

    def _normalize_ui_state(self, state):
        if not isinstance(state, dict):
            return {}
        if not state:
            return {}
        # Installer language handoff is not an existing runtime configuration.
        # Do not turn it into one by injecting legacy audio/adaptive defaults.
        if set(state) <= {'language'}:
            return dict(state)
        state = dict(state)
        parameters = state.get("parameters")
        if isinstance(parameters, dict):
            state["parameters"] = migrate_parameters(parameters)
        state["dpdfnet_enabled"] = bool(state.get("dpdfnet_enabled", False))
        state["adaptive_f0_enabled"] = bool(state.get("adaptive_f0_enabled", False))
        state["adaptive_f0_user_profile"] = str(
            state.get("adaptive_f0_user_profile") or ""
        )
        state["adaptive_f0_target_profile"] = str(
            state.get("adaptive_f0_target_profile") or ""
        )
        for key, default in (
            ("adaptive_f0_center_strength", 1.0),
            ("adaptive_f0_range_strength", 1.0),
            ("adaptive_f0_residual_pitch", 0.0),
            ("adaptive_f0_max_center_shift", 18.0),
            ("adaptive_f0_max_range_warp", 4.0),
            ("adaptive_f0_ramp_ms", 200.0),
        ):
            try:
                state[key] = float(state.get(key, default))
            except (TypeError, ValueError):
                state[key] = default
        return state

    def _load_legacy_ui_state(self):
        if PROFILE.development:
            return {}
        legacy_path = Path(__file__).resolve().parents[1] / "configs" / "config.json"
        if not legacy_path.exists():
            return {}
        try:
            data = json.loads(legacy_path.read_text(encoding="utf-8-sig"))
        except (ValueError, OSError):
            return {}
        if not isinstance(data, dict):
            return {}

        sample_rate_mode = "device" if data.get("sr_type") == "sr_device" else "model"
        defaults = factory_parameters()
        return {
            "audio_host": data.get("sg_hostapi", ""),
            "audio_input": data.get("sg_input_device", ""),
            "audio_output": data.get("sg_output_device", ""),
            "wasapi_exclusive": bool(data.get("sg_wasapi_exclusive")),
            "sample_rate_mode": sample_rate_mode,
            "algorithm": data.get("f0method") or "rmvpe",
            "parameters": {
                "ノイズゲート": int(float(data.get("threhold", defaults["ノイズゲート"]))),
                "ピッチ": int(float(data.get("pitch", defaults["ピッチ"]))),
                "音色": float(data.get("formant", defaults["音色"])),
                "Index使用率": float(data.get("index_rate", defaults["Index使用率"])),
                "音量バランス": float(data.get("rms_mix_rate", defaults["音量バランス"])),
                "サンプリング長さ": float(data.get("block_time", defaults["サンプリング長さ"])),
                "プロセス数": int(float(data.get("n_cpu", defaults["プロセス数"]))),
                **legacy_config_parameters(data),
                "追加推論時間": float(data.get("extra_time", defaults["追加推論時間"])),
            },
            "dpdfnet_enabled": bool(data.get("dpdfnet_enabled", False)),
            "output_noise_cancel": bool(data.get("O_noise_reduce")),
            "vocoder": bool(data.get("use_pv")),
            "output_mode": "raw",
            "converting": False,
        }

    # Window-owned state sections kept beside the runtime state, in the saved file and in backups.
    UI_STATE_SECTIONS = ('mini_window', 'file_converter')

    def _ui_state_sections(self):
        return {key: deepcopy(self.ui_state[key]) for key in self.UI_STATE_SECTIONS
                if isinstance(self.ui_state.get(key), dict)}

    def _save_ui_state(self):
        if self._settings_restart_required or getattr(self, '_restoring_settings', False):
            return False
        try:
            state = dict(self._collect_runtime_state())
            state["converting"] = False
            for key in ("passthrough", "input_muted", "output_muted", "monitor_muted"):
                state.pop(key, None)
            state["close_to_tray"] = self.close_to_tray
            state['tray_notice_seen'] = self.tray_notice_seen
            state.update(self._ui_state_sections())
            _atomic_write_json(UI_STATE_PATH, state)
            return True
        except OSError as exc:
            print(f"[UI] failed to save ui state: {exc}")
            return False

    def set_close_to_tray(self, enabled):
        previous = self.close_to_tray
        self.close_to_tray = bool(enabled)
        if self._save_ui_state():
            return True
        self.close_to_tray = previous
        AppMessageDialog("保存できませんでした", "トレイ設定を保存できませんでした。元の設定を維持します。", self).exec()
        return False

    def _legacy_realtime_config_from_state(self, state):
        parameters = state.get("parameters") if isinstance(state, dict) else {}
        if not isinstance(parameters, dict):
            parameters = {}
        fade_time, lookahead_time = timing_seconds(parameters)
        return {
            "pth_path": state.get("model_path", ""),
            "index_path": state.get("index_path", ""),
            "sg_hostapi": state.get("audio_host", ""),
            "sg_wasapi_exclusive": bool(state.get("wasapi_exclusive")),
            "sg_input_device": state.get("audio_input", ""),
            "sg_output_device": state.get("audio_output", ""),
            "sr_type": "sr_device" if state.get("sample_rate_mode") == "device" else "sr_model",
            "threhold": float(parameters.get("ノイズゲート", -60)),
            "pitch": float(parameters.get("ピッチ", 0)),
            "formant": float(parameters.get("音色", parameters.get("声の太さ", 0.0))),
            "rms_mix_rate": float(parameters.get("音量バランス", parameters.get("モデル音量", 1.0))),
            "index_rate": float(parameters.get("Index使用率", 0.0)),
            "block_time": float(parameters.get("サンプリング長さ", parameters.get("サンプリング長", 0.5))),
            # The explicit pair is authoritative. The sum is diagnostic legacy
            # metadata only: old engines cannot represent every independent pair.
            "timing_version": 2,
            "fade_time": fade_time,
            "lookahead_time": lookahead_time,
            "crossfade_length": round(fade_time + lookahead_time, 2),
            "extra_time": float(parameters.get("追加推論時間", 2.5)),
            "n_cpu": float(parameters.get("プロセス数", 4)),
            "use_jit": False,
            "use_pv": bool(state.get("vocoder")),
            "f0method": state.get("algorithm") or "rmvpe",
            "I_noise_reduce": bool(state.get("dpdfnet_enabled", False)),
            "O_noise_reduce": bool(state.get("output_noise_cancel")),
        }

    def _save_legacy_realtime_config(self, state):
        del state

    def _sync_sample_presets(self):
        """Add bundled samples missing from the model list (new install, update, old backup)."""
        if PRESETS_PATH.resolve() in _BLOCKED_SETTINGS:
            return  # Never write over a protected, unreadable model list.
        updated, changed = sync_presets(self.presets, load_samples(), self._timestamp())
        if not changed:
            return
        try:
            _atomic_write_json(PRESETS_PATH, updated)
        except OSError as exc:
            print(f"[UI] could not register sample models: {exc}", flush=True)
            return
        self.presets = updated

    def _sample_models_shown(self):
        return bool(getattr(self, "program_preferences", {}).get("show_sample_models", True))

    def _visible_presets(self):
        """Model list as shown to the user: hidden models and hidden samples are kept but not offered."""
        shown = self._sample_models_shown()
        return [preset for preset in self.presets
                if not _is_hidden_model(preset) and (shown or not is_sample(preset))]

    def _hidden_model_count(self):
        return sum(1 for preset in self.presets if _is_hidden_model(preset))

    def _is_visible_preset(self, preset_id):
        return any(preset.get("id") == preset_id for preset in self._visible_presets())

    def _after_sample_visibility_change(self):
        """Refresh the list; drop a selection that is now a hidden sample."""
        selected = self._selected_preset()
        if selected is not None and is_sample(selected) and not self._sample_models_shown():
            self.selected_preset_id = None
            controller = getattr(self, "backend_controller", None)
            if controller is not None and controller.is_preloading:
                controller.stop()  # In-use samples cannot be hidden; only a preload can be running.
            self.update_current_model()
        self.refresh_preset_area()

    def _initial_preset_id(self):
        if not self.program_preferences['start_last']:
            return None
        visible = self._visible_presets()
        saved_id = self.ui_state.get("preset_id") if isinstance(self.ui_state, dict) else None
        if saved_id and any(preset.get("id") == saved_id for preset in visible):
            return saved_id
        if self.program_preferences["auto_start"]:
            return None  # Never arm another voice when the last selection disappeared.
        return visible[0].get("id") if visible else None

    def _set_combo_text_if_present(self, combo, text):
        """Select an item by its exact text only; never guess a near match."""
        if combo is None or text in (None, ""):
            return False
        index = combo.findText(str(text))
        if index < 0:
            return False
        combo.setCurrentIndex(index)
        return True

    def _set_combo_device_if_present(self, combo, device_index, device_name, host_name=None):
        if combo is None:
            return False
        with QSignalBlocker(combo):
            for i in reversed(range(combo.count())):
                if (combo.itemData(i) or {}).get("missing"):
                    combo.removeItem(i)
            choices = [combo.itemData(i) or {} for i in range(combo.count())]
            match = match_device(choices, device_name, device_index, host_name)
            if match is not None:
                combo.setCurrentIndex(choices.index(match))
                return True
            if device_name:
                data = {"name": device_name, "index": None,
                        "hostapi_name": host_name or "", "missing": True}
                combo.insertItem(0, self._missing_device_text(data), data)
                combo.setCurrentIndex(0)
            return False

    @staticmethod
    def _missing_device_text(data):
        name = data["name"]
        if data.get("hostapi_name"):
            name = f'{name} [{data["hostapi_name"]}]'
        return tr("未検出: {name}").format(name=name)

    def _combo_lookup_key(self, value):
        key = "".join(ch for ch in str(value or "").casefold() if ch.isalnum())
        if key.startswith("windows"):
            key = key[len("windows") :]
        return key

    def _is_asio_host_text(self, value):
        return self._combo_lookup_key(value) == "asio"

    def _remember_host_change(self, _index):
        self._host_text_before = self._host_text_now
        self._host_text_now = self.audio_host_combo.currentText()

    def _on_audio_host_activated(self, _index):
        """User picked a host: switching into ASIO fixes the sample rate, so say so once."""
        if self._is_asio_host_text(self._host_text_now) and not self._is_asio_host_text(self._host_text_before):
            AppMessageDialog(
                "ASIO",
                "ASIOではサンプリングレートがASIOドライバーの設定に固定されます。変更する場合はASIOドライバーの設定画面で行ってください。",
                self).exec()
        self._host_text_before = self._host_text_now

    def _current_audio_host_is_asio(self):
        if not hasattr(self, "audio_host_combo"):
            return False
        return self._is_asio_host_text(self.audio_host_combo.currentText())

    @staticmethod
    def _combo_device_data(combo):
        if combo is None:
            return {}
        data = combo.currentData()
        return data if isinstance(data, dict) else {}

    def _selected_device_default_rate(self):
        data = self._combo_device_data(getattr(self, "audio_input_combo", None))
        index = data.get("index")
        if index is None:
            return None
        for device in getattr(self, "audio_devices", []):
            if device.get("index") == index:
                try:
                    return int(round(float(device.get("default_samplerate"))))
                except (TypeError, ValueError):
                    return None
        return None

    def _select_sample_rate(self, rate):
        """Show a rate in the combo, adding it when the fixed list lacks it.

        Device fallback, ASIO and a restored setting can all hold a rate that is
        not one of the preset items (for example 96000 Hz). Without the item the
        combo would silently keep another value and the next save would
        overwrite the real one.
        """
        combo = getattr(self, "sample_rate_combo", None)
        try:
            rate = int(round(float(rate)))
        except (TypeError, ValueError, OverflowError):
            return False
        if combo is None or not 8000 <= rate <= 384000:
            return False
        text = f"{rate} Hz"
        if combo.findText(text) < 0:
            combo.addItem(text)
        combo.setCurrentText(text)
        return True

    def _sync_sample_rate_mode_for_host(self):
        if not hasattr(self, "sample_model_rate_radio") or not hasattr(self, "sample_device_rate_radio"):
            return
        is_asio = self._current_audio_host_is_asio()
        if is_asio:
            self.sample_device_rate_radio.setChecked(True)
            rate = self._selected_device_default_rate()
            if rate:
                self._select_sample_rate(rate)
        self.sample_model_rate_radio.setEnabled(not is_asio)
        self.sample_device_rate_radio.setEnabled(True)
        if hasattr(self, "sample_rate_combo"):
            self.sample_rate_combo.setEnabled(not is_asio)
        if is_asio:
            self.sample_model_rate_radio.setToolTip("ASIO使用時はデバイスサンプリングレートに固定されます。")
        else:
            self.sample_model_rate_radio.setToolTip("")

    def _apply_ui_state(self, state):
        state = state if isinstance(state, dict) else {}
        new_install = set(state) <= {'language'}
        if not any(key in state for key in ('audio_host', 'audio_input', 'audio_output')):
            state = dict(state, audio_host='Windows WASAPI', audio_output='Blackwhale 16ch')

        preset_id = state.get("preset_id")
        if self.program_preferences['start_last'] and preset_id and self._is_visible_preset(preset_id):
            self.selected_preset_id = preset_id
            self._sync_preset_selection()
            self.update_current_model()

        saved_host = state.get("audio_host")
        if saved_host:
            with QSignalBlocker(self.audio_host_combo):
                if self.audio_host_combo.findText(saved_host) < 0:
                    self.audio_host_combo.addItem(saved_host, None)
                self.audio_host_combo.setCurrentText(saved_host)
        self._pending_audio_input = state.get("audio_input") or ""
        self._pending_audio_output = state.get("audio_output") or ""
        self._pending_audio_input_index = state.get("audio_input_index")
        self._pending_audio_output_index = state.get("audio_output_index")
        self._refresh_audio_device_combos()
        self._pending_audio_input = ""
        self._pending_audio_output = ""
        self._pending_audio_input_index = None
        self._pending_audio_output_index = None

        sample_rate = state.get("sample_rate")
        if sample_rate not in (None, ""):
            self._select_sample_rate(sample_rate)

        sample_rate_mode = state.get("sample_rate_mode")
        if sample_rate_mode == "device" and hasattr(self, "sample_device_rate_radio"):
            self.sample_device_rate_radio.setChecked(True)
        elif hasattr(self, "sample_model_rate_radio"):
            self.sample_model_rate_radio.setChecked(True)
        self._sync_sample_rate_mode_for_host()

        algorithm = state.get("algorithm")
        algorithm_radio = getattr(self, "algorithm_radios", {}).get(algorithm)
        if algorithm_radio is not None:
            algorithm_radio.setChecked(True)

        parameters = migrate_parameters(state.get("parameters")) if isinstance(state.get("parameters"), dict) else {}
        with QSignalBlocker(self.fade_controls):
            for row in self._model_slider_rows():
                if row.title in parameters:
                    row.set_value(parameters[row.title])
        self.fade_controls.load(factory_settings() if new_install
                                else dict(state, parameters=parameters))

        for attr, key in (
            ("wasapi_exclusive_check", "wasapi_exclusive"),
            ("dpdfnet_toggle", "dpdfnet_enabled"),
            ("output_noise_check", "output_noise_cancel"),
            ("vocoder_check", "vocoder"),
        ):
            check = getattr(self, attr, None)
            if check is not None and key in state:
                check.setChecked(bool(state.get(key)))

        main_on = bool(state.get("output_enabled", state.get("output_mode") != "monitor"))
        monitor_on = bool(state.get("monitor_enabled", state.get("output_mode") == "monitor"))
        self.output_mode = {(True, False): "raw", (False, True): "monitor", (True, True): "both", (False, False): "off"}[main_on, monitor_on]
        self._set_monitor_device(state.get("audio_monitor_index"), state.get("audio_monitor"),
                                 state.get("audio_monitor_host"))
        self.monitor_volume_spin.setValue(monitor_volume_to_db(state.get("monitor_volume", 1.0)))
        for spin, key in ((self.input_volume_spin, "input_gain_db"), (self.output_volume_spin, "output_gain_db")):
            try:
                spin.setValue(round(min(30.0, max(-30.0, float(state.get(key, 0.0))))))
            except (TypeError, ValueError):
                spin.setValue(0)
        if hasattr(self, "footer_mode_switch"):
            self.footer_mode_switch.set_mode(self.output_mode, animated=False)
        self.is_converting = False
        if hasattr(self, "footer_action_button") and self.footer_action_button.isChecked():
            self._set_footer_checked(False)
        self._on_dpdfnet_status_changed(
            "enabled"
            if getattr(self, "dpdfnet_toggle", None) is not None
            and self.dpdfnet_toggle.isChecked()
            else "disabled"
        )
        self._sync_runtime_state()

    def _selected_preset(self):
        return next((preset for preset in self.presets if preset.get("id") == self.selected_preset_id), None)

    def _display_name(self, path):
        return Path(path).name if path else "未選択"

    def _style_sheet(self):
        FONT_FAMILY = CONSOLE_FONT = f'"{font_family()}"'
        return f"""
            QMainWindow {{ background: {BG}; color: {TEXT}; font-family: {FONT_FAMILY}; }}
            QWidget#CentralRoot {{ background: {BG}; color: {TEXT}; font-family: {FONT_FAMILY}; }}
            QWidget#ContentRoot {{ background: transparent; color: {TEXT}; font-family: {FONT_FAMILY}; }}
            QScrollArea#ContentScrollArea {{ background: transparent; border: none; }}
            QWidget#ContentScrollHost {{ background: transparent; border: none; }}
            QLabel {{ background: transparent; border: none; }}
            QFrame#Card, QFrame#model_workspace_panel, QFrame#current_model_card, QFrame#preset_column, QFrame#bottom_control_bar {{
                background: rgba(255, 255, 255, 0.78);
                border: 1px solid rgba(255, 255, 255, 0.88);
                border-radius: 24px;
            }}
            QFrame#bottom_control_bar {{ background: rgba(255, 255, 255, 0.94); }}
            QFrame#SmallCard {{ background: {CARD_2}; border: 1px solid {BORDER}; border-radius: 14px; }}
            QFrame#AvatarBox, QFrame#current_avatar {{
                background: transparent;
                border: none;
                border-radius: 22px;
            }}
            QFrame[presetAvatar="true"] {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {PRIMARY}, stop:.55 {PRIMARY_LIGHT}, stop:1 {BORDER_2});
                border: none;
                border-radius: 14px;
            }}
            QFrame[presetAvatar="true"][presetSelected="true"] {{
                border: 2px solid {PRIMARY};
                border-radius: 14px;
            }}
            QFrame[presetAvatar="true"] QLabel#AvatarText {{
                font-size: 22px;
            }}
            QFrame#footer_model_avatar {{
                background: transparent;
                border: none;
                border-radius: 8px;
            }}
            QFrame[presetCard="true"] {{ background: transparent; border: 1px solid transparent; border-radius: 14px; }}
            QFrame[presetCard="true"]:hover {{ border: 1px solid transparent; background: {FIELD}; }}
            QFrame[presetCard="true"][presetSelected="true"] {{ background: transparent; border: 1px solid transparent; border-radius: 14px; }}
            QFrame#PresetAccent {{ background: {PRIMARY}; border: none; border-radius: 2px; }}
            QScrollArea#model_scroll_area {{ background: transparent; border: none; }}
            QWidget#PresetScrollViewport {{ background: transparent; border: none; }}
            QWidget#PresetScrollContent {{ background: transparent; border: none; }}
            QWidget#PresetListContent {{ background: transparent; border: none; }}
            QScrollArea#model_scroll_area QScrollBar:horizontal {{ background: transparent; height: 0px; margin: 0; }}
            QScrollArea#model_scroll_area QScrollBar::handle:horizontal {{ background: transparent; min-width: 0px; }}
            QScrollArea#model_scroll_area QScrollBar:vertical {{ background: {WHITE}; width: 5px; margin: 0; border-radius: 999px; }}
            QScrollArea#model_scroll_area QScrollBar::handle:vertical {{ background: {PRIMARY}; border: none; border-radius: 999px; min-height: 42px; }}
            QScrollArea#model_scroll_area QScrollBar::handle:vertical:hover {{ background: {PRIMARY_LIGHT}; }}
            QScrollArea#model_scroll_area QScrollBar::add-line:vertical, QScrollArea#model_scroll_area QScrollBar::sub-line:vertical {{ height: 0px; border: none; background: transparent; }}
            QScrollArea#model_scroll_area QScrollBar::add-page:vertical, QScrollArea#model_scroll_area QScrollBar::sub-page:vertical {{ background: transparent; }}
            QFrame#Field, QFrame#current_model_file_field, QFrame#current_index_file_field, QFrame#current_image_path_field {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 13px; }}
            QFrame#ValueBox {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 11px; }}
            QFrame#Segmented {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 14px; }}
            QFrame#SegmentSelected, QFrame#current_model_badge {{ background: {PURPLE_DARK}; border: none; border-radius: 12px; }}
            QFrame#StatusBar {{ background: {PURPLE_DARK}; border: 1px solid {BORDER}; border-radius: 17px; }}
            QFrame#Divider {{ background: {BORDER}; border: none; }}
            QLabel#HeaderLogo {{ color: {WHITE}; background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {PRIMARY}, stop:1 {PRIMARY_LIGHT}); border: 2px solid white; border-radius: 25px; font-size: 20px; font-weight: 900; }}
            QLabel#InfoIcon {{ color: {TEXT_MUTED}; font-size: 13px; border: 1px solid {BORDER_2}; border-radius: 9px; padding: 0 5px; }}
            QLabel#AppTitle {{ color: {TEXT}; font-size: 22px; font-weight: 800; }}
            QLabel#SectionTitle, QLabel#current_model_title, QLabel#model_select_title {{ color: {TEXT}; font-size: 18px; font-weight: 800; }}
            QLabel#Text {{ color: {TEXT}; font-size: 13px; }}
            QLabel#FooterModelName {{ color: {TEXT}; font-size: 14px; font-weight: 600; }}
            QLabel#Text[passthrough="true"] {{ color: {DANGER}; font-weight: 800; }}
            QLabel#SubText {{ color: {TEXT_SECONDARY}; font-size: 12px; }}
            QLabel#Muted {{ color: {TEXT_MUTED}; font-size: 11px; }}
            QLabel#ModelName {{ color: {TEXT}; font-size: 30px; font-weight: 800; }}
            QLineEdit#current_model_name {{ background: transparent; border: 1px solid transparent; color: {TEXT}; font-size: 30px; font-weight: 800; padding: 0; selection-background-color: {PURPLE_DARK}; }}
            QLineEdit#current_model_name:focus {{ background: {FIELD}; border: 1px solid {BORDER_2}; border-radius: 12px; padding: 0 8px; }}
            QLabel#AvatarText {{ color: {WHITE}; font-size: 30px; font-weight: 900; }}
            QLabel#BadgeText {{ color: {PURPLE_TEXT}; font-size: 11px; font-weight: 800; }}
            QLabel#FieldText {{ color: {TEXT}; font-size: 13px; }}
            QLabel[modelCardName="true"] {{ color: {TEXT}; background: transparent; border: none; font-size: 12px; font-weight: 700; padding: 0; }}
            QLabel[modelCardName="true"][presetSelected="true"] {{ color: {PRIMARY}; }}
            QFrame#preset_column QLabel#SectionTitle, QFrame#preset_column QLabel#model_select_title {{ font-size: 18px; }}
            QFrame#preset_column QPushButton {{ font-size: 12px; padding: 0 12px; border-radius: 18px; }}
            QLabel#PresetHint {{ color: {TEXT_SECONDARY}; font-size: 11px; }}
            QLabel#PresetTag {{ color: {PRIMARY}; background: {PURPLE_DARK}; border-radius: 10px; font-size: 10px; font-weight: 800; padding: 0 6px; }}
            QLabel#ValueText {{ color: {TEXT}; font-size: 12px; font-family: {CONSOLE_FONT}; }}
            QLabel#SuccessText {{ color: {PRIMARY}; font-size: 12px; font-weight: 800; }}
            QLabel#StatusValue {{ color: {TEXT}; font-size: 12px; font-weight: 800; }}
            QLabel#PurpleText {{ color: {PURPLE_TEXT}; font-size: 12px; font-weight: 800; }}
            QLabel#PrototypeMark {{ color: {PRIMARY}; font-size: 11px; font-weight: 800; }}
            QComboBox[comboKind="MaterialComboBox"] {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 13px; color: {TEXT}; font-size: 12px; font-weight: 700; padding: 0 30px 0 12px; }}
            QComboBox[comboKind="MaterialComboBox"]:hover {{ border-color: {BORDER_2}; }}
            QComboBox[comboKind="MaterialComboBox"]::drop-down {{ border: none; width: 28px; }}
            QComboBox[comboKind="MaterialComboBox"]::down-arrow {{ image: none; width: 0px; height: 0px; }}
            QComboBox[comboKind="MaterialComboBox"] QAbstractItemView {{ background: {WHITE}; color: {TEXT}; border: 1px solid {BORDER}; selection-background-color: {PURPLE_DARK}; selection-color: {TEXT}; outline: 0; }}
            QLabel#ComboArrow {{ color: {TEXT_MUTED}; font-size: 11px; background: transparent; border: none; }}
            QPushButton {{ background: {WHITE}; border: 1px solid {BORDER}; border-radius: 19px; color: {TEXT_SECONDARY}; font-size: 13px; font-weight: 800; padding: 0 14px; }}
            QPushButton#Primary, QPushButton[buttonKind="Primary"] {{ background: {PRIMARY}; border: 1px solid {PRIMARY}; color: {WHITE}; }}
            QPushButton#Primary:hover:enabled, QPushButton[buttonKind="Primary"]:hover:enabled {{ background: {PRIMARY_LIGHT}; border-color: {PRIMARY_LIGHT}; }}
            QPushButton#Primary:pressed:enabled, QPushButton[buttonKind="Primary"]:pressed:enabled {{ background: {PRIMARY_PRESSED}; border-color: {PRIMARY_PRESSED}; }}
            QPushButton#Purple, QPushButton[buttonKind="Purple"] {{ background: {WHITE}; border: 1px solid {BORDER}; color: {TEXT_SECONDARY}; }}
            QPushButton#PurpleLow, QPushButton[buttonKind="PurpleLow"] {{ background: {WHITE}; border: 1px solid {BORDER}; color: {TEXT_SECONDARY}; }}
            QPushButton#Danger, QPushButton[buttonKind="Danger"] {{ background: #FCE7E2; border: 1px solid #FAD0C7; color: #B84A3A; }}
            QPushButton#Outlined, QPushButton[buttonKind="Outlined"] {{ background: {WHITE}; border: 1px solid {BORDER}; color: {TEXT}; }}
            QPushButton#MutedOutlined, QPushButton[buttonKind="MutedOutlined"] {{ background: rgba(255,255,255,.68); border: 1px solid {BORDER}; color: {TEXT_SECONDARY}; }}
            QPushButton#SegmentButton, QPushButton[buttonKind="SegmentButton"] {{ background: transparent; border: none; border-radius: 14px; color: {TEXT_MUTED}; font-size: 12px; font-weight: 800; padding: 0; }}
            QPushButton#SegmentButton:hover, QPushButton[buttonKind="SegmentButton"]:hover {{ background: {WHITE}; color: {TEXT_SECONDARY}; }}
            QPushButton#SegmentButton:checked, QPushButton[buttonKind="SegmentButton"]:checked {{ background: {PURPLE_DARK}; color: {PURPLE_TEXT}; }}
            {route_toggle_style()}
            QPushButton[routeToggle="true"] {{ font-size: 14px; }}
            QPushButton:disabled, QPushButton#Primary:disabled, QPushButton[buttonKind="Primary"]:disabled {{
                background: {PURPLE_DARK}; border: 1px solid {BORDER}; color: {TEXT_MUTED};
            }}
            QPushButton[buttonKind="Purple"]:disabled {{ background: {PURPLE_DARK}; border: 1px solid {BORDER}; color: {TEXT_MUTED}; }}
            QPushButton[buttonKind="Danger"]:disabled {{ background: #F8EFEC; border: 1px solid #F2DDD7; color: #C99A8F; }}
            QPushButton#Outlined:disabled {{ background: {PURPLE_DARK}; border: 1px solid {BORDER}; color: {TEXT_MUTED}; }}
            QFrame#preset_column QPushButton#import_model_button,
            QFrame#preset_column QPushButton#passthrough_button,
            QFrame#preset_column QPushButton#edit_preset_button,
            QFrame#preset_column QPushButton#save_settings_button,
            QFrame#preset_column QPushButton#program_settings_button,
            QFrame#preset_column QPushButton#restore_settings_button,
            QFrame#preset_column QPushButton#reset_settings_button,
            QFrame#preset_column QPushButton#export_settings_button,
            QFrame#preset_column QPushButton#import_settings_button,
            QFrame#preset_column QPushButton#hotkey_button,
            QFrame#preset_column QPushButton#delete_preset_button,
            QPushButton[menuAction="true"] {{
                border-radius: 16px;
                font-size: 12px;
                font-weight: 900;
                padding: 0 12px;
            }}
            QFrame#preset_column QPushButton#import_model_button {{ background: {PRIMARY}; border: 1px solid {PRIMARY}; color: {WHITE}; }}
            QFrame#preset_column QPushButton#import_model_button:hover:enabled {{ background: {PRIMARY_LIGHT}; border-color: {PRIMARY_LIGHT}; }}
            QFrame#preset_column QPushButton#import_model_button:pressed:enabled {{ background: {PRIMARY_PRESSED}; border-color: {PRIMARY_PRESSED}; }}
            QFrame#preset_column QPushButton#passthrough_button {{ background: {WHITE}; border: 1px solid {BORDER_2}; color: {TEXT_SECONDARY}; }}
            QFrame#preset_column QPushButton#passthrough_button:hover:enabled {{ background: {FIELD}; border-color: {PRIMARY}; }}
            QFrame#preset_column QPushButton#passthrough_button:pressed:enabled {{ background: {BORDER}; border-color: {PRIMARY}; }}
            QFrame#preset_column QPushButton#passthrough_button:checked {{ background: {DANGER}; border-color: {DANGER}; color: #F9FAFC; }}
            QFrame#preset_column QPushButton#passthrough_button:checked:hover:enabled {{ background: {DANGER}; border-color: {PRIMARY}; }}
            QFrame#preset_column QPushButton#edit_preset_button {{ background: rgba(255,255,255,.92); border: 1px solid {BORDER}; color: {TEXT_SECONDARY}; }}
            QFrame#preset_column QPushButton#delete_preset_button {{ background: #FCE7E2; border: 1px solid #FAD0C7; color: #B84A3A; }}
            QFrame#preset_column QPushButton#edit_preset_button:disabled {{ background: {PURPLE_DARK}; border: 1px solid {BORDER}; color: {TEXT_MUTED}; }}
            QFrame#preset_column QPushButton#delete_preset_button:disabled {{ background: #F8EFEC; border: 1px solid #F2DDD7; color: #C99A8F; }}
            QCheckBox#CheckControl, QRadioButton#RadioControl {{ color: {TEXT_SECONDARY}; font-size: 11px; spacing: 8px; }}
            QCheckBox#CheckControl {{ padding-left: 1px; }}
            QCheckBox#CheckControl::indicator, QRadioButton#RadioControl::indicator {{ width: 16px; height: 16px; border: 1px solid {BORDER_2}; background: {FIELD}; }}
            QCheckBox#CheckControl::indicator {{ border-radius: 5px; }}
            QRadioButton#RadioControl::indicator {{ border-radius: 8px; }}
            QCheckBox#CheckControl::indicator:checked {{ background: {PRIMARY}; border: 1px solid {PRIMARY}; }}
            QRadioButton#RadioControl::indicator:checked {{ background: {WHITE}; border: 4px solid {PRIMARY}; }}
            QSpinBox#ValueSpinBox, QDoubleSpinBox#ValueSpinBox {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 10px; color: {TEXT}; font-size: 11px; font-family: {CONSOLE_FONT}; padding: 0 4px; selection-background-color: {PRIMARY}; selection-color: {WHITE}; }}
            QSpinBox#ValueSpinBox QLineEdit, QDoubleSpinBox#ValueSpinBox QLineEdit {{ selection-background-color: {PRIMARY}; selection-color: {WHITE}; }}
            {button_feedback_style()}
        """

    def _build(self):
        central = QWidget()
        central.setObjectName("CentralRoot")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 6)
        root.setSpacing(6)
        self.title_bar = TitleBar(self)
        root.addWidget(self.title_bar)
        root.addSpacing(4)

        self.content_scroll = QScrollArea()
        self.content_scroll.setObjectName("ContentScrollArea")
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setFrameShape(QFrame.NoFrame)
        self.content_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self.content_scroll_host = QWidget()
        self.content_scroll_host.setObjectName("ContentScrollHost")
        host_layout = QHBoxLayout(self.content_scroll_host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.setSpacing(0)

        content = QWidget()
        content.setObjectName("ContentRoot")
        content.setMaximumWidth(CONTENT_MAX_W)
        content.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.content_wrapper = content
        self.cards_grid = QGridLayout(content)
        self.cards_grid.setContentsMargins(PAGE_PADDING, 0, PAGE_PADDING, 0)
        self.cards_grid.setHorizontalSpacing(MAIN_GRID_GAP)
        self.cards_grid.setVerticalSpacing(MAIN_GRID_GAP)

        self.preset_column = self._workspace_preset_column()
        self.audio_card_frame = self._audio_card()
        self.general_card_frame = self._general_card()
        self.performance_card_frame = self._performance_card()
        # Transparent sections reveal the existing shared background artwork.
        # The border stays as a transparent 1 px so every child keeps the position it
        # had with the visible card border (e.g. the model buttons line up with the
        # monitor volume row); "border: none" would shift the contents by 1 px.
        for section in (self.preset_column, self.audio_card_frame,
                        self.general_card_frame, self.performance_card_frame):
            section.setStyleSheet('QFrame#Card, QFrame#preset_column { background: transparent; '
                                  'border: 1px solid transparent; }')
        self.cards_grid.addWidget(self.preset_column, 0, 0, Qt.AlignTop)
        self.cards_grid.addWidget(self.audio_card_frame, 0, 1, Qt.AlignTop)
        self.cards_grid.addWidget(self.general_card_frame, 1, 0, Qt.AlignTop)
        self.cards_grid.addWidget(self.performance_card_frame, 1, 1, Qt.AlignTop)

        host_layout.addStretch(1)
        host_layout.addWidget(content, 0, Qt.AlignTop)
        host_layout.addStretch(1)
        self.content_scroll.setWidget(self.content_scroll_host)
        self.content_scroll_host.setAutoFillBackground(False)
        self.content_scroll.viewport().setAutoFillBackground(False)
        self.content_scroll.viewport().setObjectName('MainContentViewport')
        self.content_scroll.viewport().setStyleSheet('QWidget#MainContentViewport { background: transparent; }')
        root.addWidget(self.content_scroll, 1)

        self.footer_frame = self._footer_player()
        self.footer_separator = QFrame()
        self.footer_separator.setFixedHeight(1)
        self.footer_separator.setStyleSheet(f'background: {BORDER_2}; border: none;')
        root.addWidget(self.footer_separator)
        root.addWidget(self.footer_frame, 0, Qt.AlignHCenter | Qt.AlignBottom)
        # Keep Qt's message/timeout API, but never allocate a second bottom bar.
        self.statusBar().hide()
        self.statusBar().messageChanged.connect(self._render_footer_notice)
        self.refresh_preset_area()
        self.update_current_model()
        self._sync_runtime_state()

    def _vertical_divider(self):
        divider = QFrame()
        divider.setObjectName("Divider")
        divider.setFixedSize(1, 220)
        divider.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        return divider

    def _model_workspace_panel(self):
        frame = QFrame()
        frame.setObjectName("model_workspace_panel")
        frame.setFixedHeight(MODEL_WORKSPACE_H)
        frame.setMaximumHeight(MODEL_WORKSPACE_H)
        frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        layout = QHBoxLayout(frame)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(28)

        avatar_col = QWidget()
        avatar_layout = QVBoxLayout(avatar_col)
        avatar_layout.setContentsMargins(0, 0, 0, 0)
        avatar_layout.setSpacing(8)
        self.current_avatar = avatar(116)
        self.current_avatar.setObjectName("current_avatar")
        self.image_select_button = button("画像", "MutedOutlined", fixed_width=116, fixed_height=30)
        self.image_select_button.setObjectName("image_select_button")
        avatar_layout.addWidget(self.current_avatar, 0, Qt.AlignHCenter)
        avatar_layout.addWidget(self.image_select_button, 0, Qt.AlignHCenter)
        layout.addWidget(avatar_col, 0, Qt.AlignVCenter)

        info_widget = QWidget()
        info_layout = QVBoxLayout(info_widget)
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(8)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(12)
        self.current_name_label = QLineEdit(tr("未選択"))
        self.current_name_label.setObjectName("current_model_name")
        self.current_name_label.setFixedSize(280, 42)
        self.current_name_label.setReadOnly(True)
        self.current_name_label.setFrame(False)
        self.current_name_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.current_badge = badge("未設定")
        self.current_badge.setObjectName("current_model_badge")
        title_row.addWidget(self.current_name_label)
        title_row.addWidget(self.current_badge, 0, Qt.AlignVCenter)
        title_row.addStretch(1)
        info_layout.addLayout(title_row)

        tag_row = QHBoxLayout()
        tag_row.setContentsMargins(0, 0, 0, 0)
        tag_row.setSpacing(6)
        for text in ["f0", "48k", "rmvpe", "索引なし"]:
            tag_row.addWidget(label(text, "PresetTag", Qt.AlignCenter), 0, Qt.AlignLeft)
        tag_row.addStretch(1)
        info_layout.addLayout(tag_row)

        mini_row = QHBoxLayout()
        mini_row.setContentsMargins(0, 8, 0, 0)
        mini_row.setSpacing(8)
        for value, name in [("+17", "ピッチ"), ("0.30", "Index"), ("1.00", "音量"), ("-60", "ノイズゲート")]:
            box = card("SmallCard")
            box.setFixedSize(58, 62)
            box_layout = QVBoxLayout(box)
            box_layout.setContentsMargins(0, 7, 0, 6)
            box_layout.setSpacing(2)
            box_layout.addWidget(label(value, "ValueText", Qt.AlignCenter))
            box_layout.addWidget(label(name, "Muted", Qt.AlignCenter))
            mini_row.addWidget(box)
        mini_row.addStretch(1)
        info_layout.addLayout(mini_row)
        layout.addWidget(info_widget, 1, Qt.AlignVCenter)

        action_panel = QWidget()
        action_panel.setObjectName("current_action_panel")
        action_panel.setFixedWidth(310)
        panel = QVBoxLayout(action_panel)
        panel.setContentsMargins(0, 0, 0, 0)
        panel.setSpacing(10)
        self.start_button = button("▶  変換開始", "Primary", fixed_width=310, fixed_height=44)
        self.start_button.setObjectName("start_button")
        self.stop_button = button("■  変換停止", fixed_width=310, fixed_height=42)
        self.stop_button.setObjectName("stop_button")
        self.reset_button = button("↻  設定を初期化", "MutedOutlined", fixed_width=310, fixed_height=42)
        self.reset_button.setObjectName("reset_button")
        panel.addWidget(self.start_button)
        panel.addWidget(self.stop_button)
        panel.addWidget(self.reset_button)
        self.status_bar_widget = status_bar()
        self.status_bar_widget.setFixedSize(310, 34)
        panel.addWidget(self.status_bar_widget)
        layout.addWidget(action_panel, 0, Qt.AlignVCenter)

        self.refresh_preset_area()
        self.update_current_model()
        return frame

    def _workspace_preset_column(self):
        column = QFrame()
        column.setObjectName("preset_column")
        column.setFixedSize(PRESET_COLUMN_W, PRESET_COLUMN_H)
        column.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        root = QVBoxLayout(column)
        root.setContentsMargins(22, 16, 22, 17)
        root.setSpacing(0)

        # Same width and 8 px gaps as the footer row, so the passthrough button
        # lines up exactly above "モデル追加"'s column at the list's right edge.
        self.preset_header = QWidget()
        self.preset_header.setObjectName("model_header")
        header = QHBoxLayout(self.preset_header)
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        title_box = QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(0)
        model_select_title = label("モデル選択", "SectionTitle")
        model_select_title.setObjectName("model_select_title")
        title_box.addWidget(model_select_title, 0, Qt.AlignLeft | Qt.AlignVCenter)
        header.addLayout(title_box, 1)
        self.passthrough_button = ConfirmToggleButton("パススルー", confirm=self._confirm_passthrough)
        self.passthrough_button.setProperty("buttonKind", "Outlined")
        self.passthrough_button.setCursor(Qt.PointingHandCursor)
        self.passthrough_button.setFixedHeight(32)
        self.passthrough_button.setObjectName("passthrough_button")
        self.passthrough_button.setToolTip("変換せずにマイクの声をそのまま出力します")
        self.passthrough_button.toggled.connect(self.on_passthrough_toggled)
        header.addWidget(self.passthrough_button, 0)
        self.language_combo = combo_box(list(LANGUAGE_NAMES), 120, 130)
        configure_language_combo(self.language_combo)
        self.language_combo.setObjectName("language_combo")
        self.language_combo.setCurrentIndex(SUPPORTED_LANGUAGES.index(self.language))
        self.language_combo.currentIndexChanged.connect(self.on_language_changed)
        self.language_combo.setParent(column)
        self.language_combo.hide()
        root.addWidget(self.preset_header, 0, Qt.AlignLeft)
        root.addSpacing(16)

        self.preset_container = PresetGrid()
        self.preset_container.setObjectName("PresetListContent")
        self.preset_container.setAttribute(Qt.WA_StyledBackground, True)
        self.preset_container.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.preset_layout = QGridLayout(self.preset_container)
        self.preset_layout.setContentsMargins(self.preset_grid_margin_x, PRESET_GRID_MARGIN_Y, self.preset_grid_margin_x, PRESET_GRID_MARGIN_Y)
        self.preset_layout.setHorizontalSpacing(self.preset_grid_h_gap)
        self.preset_layout.setVerticalSpacing(PRESET_GRID_V_GAP)
        self.preset_layout.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.preset_scroll = VerticalPresetScrollArea()
        self.preset_scroll.setFixedSize(self.preset_scroll_w, PRESET_SCROLL_H)
        self.preset_scroll.setWidget(self.preset_container)
        self.preset_container.setAutoFillBackground(False)
        self.preset_scroll.viewport().setAutoFillBackground(False)
        self.preset_scroll.setAutoFillBackground(False)
        root.addWidget(self.preset_scroll, 0, Qt.AlignLeft | Qt.AlignTop)
        root.addSpacing(16)
        root.addStretch(1)

        self.preset_footer_buttons = QWidget()
        self.preset_footer_buttons.setObjectName("model_footer_buttons")
        self.preset_footer_buttons.setFixedHeight(32)
        actions = QHBoxLayout(self.preset_footer_buttons)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        self.import_model_button = button("モデル追加", "Primary", fixed_height=32)
        self.save_settings_button = SaveFeedbackButton()
        self.save_settings_button.setEnabled(False)
        self.save_settings_button.setToolTip("現在の設定をこのモデルに保存")
        self.restore_settings_button = button("設定を復元", "Outlined", fixed_height=32, enabled=False)
        self.program_settings_button = self.title_bar.settings_button
        for name in ("import_model_button", "save_settings_button", "restore_settings_button"):
            item = getattr(self, name)
            item.setObjectName(name)
            item.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            actions.addWidget(item, 1)
        root.addWidget(self.preset_footer_buttons)
        self.add_btn = self.import_model_button
        self.import_model_button.clicked.connect(self.open_add_model_dialog)
        self.save_settings_button.clicked.connect(self.on_save_preset_clicked)
        self.restore_settings_button.clicked.connect(self.on_restore_settings_clicked)
        return column

    def open_add_model_dialog(self):
        dialog = ModelPresetDialog("add", parent=self)
        if dialog.exec():
            now = self._timestamp()
            data = dialog.data()
            preset = {
                "id": str(uuid.uuid4()),
                "name": data["name"],
                "icon_path": data["icon_path"],
                "model_path": data["model_path"],
                "index_path": data["index_path"],
                "created_at": now,
                "updated_at": now,
            }
            updated = [*self.presets, preset]
            try:
                _atomic_write_json(PRESETS_PATH, updated)
            except (OSError, ValueError) as exc:
                AppMessageDialog("保存できませんでした", describe_error(exc), self).exec()
                return
            self.presets = updated
            self.select_preset(preset["id"])

    def open_edit_model_dialog(self, model_id=None):
        preset = self._target_preset(model_id)
        if not preset or is_sample(preset):
            return
        dialog = ModelPresetDialog("edit", preset=dict(preset), parent=self)
        if not dialog.exec():
            return
        if dialog.action == "delete":
            self.delete_selected_preset(preset["id"])
            return
        data = dialog.data()
        updated = deepcopy(self.presets)
        selected = next(item for item in updated if item.get("id") == preset["id"])
        selected.update(
            {
                "name": data["name"],
                "icon_path": data["icon_path"],
                "model_path": data["model_path"],
                "index_path": data["index_path"],
                "updated_at": self._timestamp(),
            }
        )
        try:
            _atomic_write_json(PRESETS_PATH, updated)
        except (OSError, ValueError) as exc:
            AppMessageDialog("保存できませんでした", describe_error(exc), self).exec()
            return
        paths_changed = any(preset.get(key) != selected.get(key) for key in ("model_path", "index_path"))
        self.presets = updated
        self.is_editing_preset = False
        previous_guard = self._applying_model_settings
        self._applying_model_settings = True
        try:
            self.refresh_preset_area()
            self.update_current_model()
        finally:
            self._applying_model_settings = previous_guard
        if paths_changed and preset["id"] == self.selected_preset_id:
            self._request_backend_preload()
        else:
            self.runtime_state = self._collect_runtime_state()
            self._update_footer_route()

    def _preset_in_use(self, preset_id):
        """Protect the model in use, even when the user browses another preset."""
        if self._file_mode_active() and self.file_conversion.is_running:
            # Text jobs lock the editor. A file batch keeps its initial model.
            active = getattr(self, "_file_job_preset_id", None) or self.selected_preset_id
            return preset_id == active
        controller = getattr(self, "backend_controller", None)
        return bool(controller is not None and preset_id == self.selected_preset_id
                    and (controller.is_running or controller.is_starting))

    def _refuse_delete_in_use(self):
        AppMessageDialog("モデル登録の削除",
                         "変換中のモデルは削除できません。変換を停止してから削除してください。", self).exec()

    def _hide_samples_instead_of_delete(self, preset):
        message = tr("「{name}」はサンプルモデルのため削除できません。非表示にしますか？\n"
                     "設定の「モデル」でいつでも再表示できます。サンプルモデルのホットキーは解除されます。"
                     ).format(name=preset.get("name", ""))
        dialog = AppMessageDialog("サンプルモデルの非表示", message, self, confirm=True)
        dialog.setFixedWidth(480)
        if not dialog.exec():
            return
        try:
            self.apply_program_preferences(dict(self.program_preferences, show_sample_models=False),
                                           self.close_to_tray, self.language,
                                           self.wasapi_exclusive_check.isChecked())
        except (OSError, ValueError) as exc:
            AppMessageDialog("保存できませんでした", describe_error(exc), self).exec()

    def delete_selected_preset(self, model_id=None):
        preset = self._target_preset(model_id)
        if not preset or is_sample(preset):
            return
        if self._preset_in_use(preset["id"]):
            self._refuse_delete_in_use()
            return
        # Only abbreviate the name. The scope of deletion must remain visible.
        name = " ".join(preset.get("name", "").splitlines())
        shown = self.fontMetrics().elidedText(name, Qt.ElideMiddle, 260)
        message = tr("「{name}」の登録を削除しますか？\nモデル設定とホットキーも削除されます。モデルファイル自体は削除しません。").format(name=shown)
        dialog = AppMessageDialog("モデル登録の削除", message, self, confirm=True, confirm_text="削除")
        dialog.setFixedWidth(480)
        if not dialog.exec():
            return
        # Conversion may have started while the confirmation was open.
        if self._preset_in_use(preset["id"]):
            self._refuse_delete_in_use()
            return
        updated = [item for item in self.presets if item.get("id") != preset.get("id")]
        try:
            _atomic_write_json(PRESETS_PATH, updated)
        except (OSError, ValueError) as exc:
            AppMessageDialog("保存できませんでした", describe_error(exc), self).exec()
            return
        self.presets = updated
        if self.selected_preset_id == preset['id']:
            self.selected_preset_id = None
            controller = getattr(self, "backend_controller", None)
            if controller is not None and controller.is_preloading:
                # Only a background preload of the removed model: cancel it
                # quietly instead of letting the empty selection report an error.
                controller.stop()
        self.is_editing_preset = False
        self.hotkeys.remove(preset["id"])
        self._update_hotkey_status()
        self.refresh_preset_area()
        if self.selected_preset_id is None:
            self.update_current_model()

    def _refuse_hide_in_use(self):
        AppMessageDialog("モデルの非表示",
                         "変換中のモデルは非表示にできません。変換を停止してから非表示にしてください。", self).exec()

    def hide_model(self, model_id=None):
        """Take a model off the list without deleting it; Settings > Models restores it."""
        preset = self._target_preset(model_id)
        if not preset or _is_hidden_model(preset):
            return
        if self._preset_in_use(preset["id"]):
            self._refuse_hide_in_use()
            return
        if preset.get("hotkey"):
            # Confirm that its shortcut will be inactive while hidden.
            message = tr("「{name}」を非表示にしますか？\n設定の「モデル」でいつでも再表示できます。ホットキーは非表示の間だけ無効になり、割り当ては保持されます。"
                         ).format(name=preset.get("name", ""))
            dialog = AppMessageDialog("モデルの非表示", message, self, confirm=True)
            dialog.setFixedWidth(480)
            if not dialog.exec():
                return
            if self._preset_in_use(preset["id"]):  # conversion may have started meanwhile
                self._refuse_hide_in_use()
                return
        updated = deepcopy(self.presets)
        target = next(item for item in updated if item.get("id") == preset["id"])
        target.update(hidden=True, updated_at=self._timestamp())
        try:
            _atomic_write_json(PRESETS_PATH, updated)
        except (OSError, ValueError) as exc:
            AppMessageDialog("保存できませんでした", describe_error(exc), self).exec()
            return
        self.presets = updated
        self.hotkeys.remove(preset["id"])
        self._update_hotkey_status()
        if self.selected_preset_id == preset["id"]:
            self.selected_preset_id = None
            self.is_editing_preset = False
            controller = getattr(self, "backend_controller", None)
            if controller is not None and controller.is_preloading:
                controller.stop()  # only a background preload of the hidden model can be running
        self.refresh_preset_area()
        if self.selected_preset_id is None:
            self.update_current_model()

    def clear_selected_preset(self):
        if self.selected_preset_id is None:
            return
        self.selected_preset_id = None
        self.is_editing_preset = False
        self._sync_preset_selection()
        self.update_current_model()

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape
                and not event.isAutoRepeat() and QApplication.activeModalWidget() is None
                and QApplication.activePopupWidget() is None and isinstance(watched, QWidget)):
            host = watched.window()
            host = getattr(host, '_gain_host', host)
            if host is self or host is getattr(self, '_mini_window', None):
                for slider in host.findChildren(FooterGainSlider):
                    slider.collapse_editor()
                self.open_program_settings()
                event.accept()
                return True
        if (event.type() == QEvent.Move and watched is getattr(self, 'audio_input_combo', None)
                and hasattr(self, '_audio_row_width') and not getattr(self, '_audio_align_busy', False)):
            self._audio_align_busy = True
            try:
                self._align_slider_columns()
            finally:
                self._audio_align_busy = False
        if (event.type() == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton
                and watched in getattr(self, '_footer_blank_surfaces', ())):
            point = watched.mapTo(self.footer_frame, event.position().toPoint())
            target = self.footer_frame.childAt(point)
            # Propagated events over labels/buttons must not count as blank space.
            if self.footer_frame.rect().contains(point) and (
                    target is None or target in self._footer_blank_surfaces):
                self.enter_mini_mode()
                event.accept()
                return True
        return super().eventFilter(watched, event)

    def _should_clear_preset_selection(self, widget):
        if self.selected_preset_id is None:
            return False
        if widget.window() is not self:
            return False

        ignored_types = (QAbstractButton, QComboBox, QLineEdit, QAbstractSpinBox, QSlider, QScrollBar)
        current = widget
        while current is not None:
            if isinstance(current, PresetCard):
                return False
            if isinstance(current, ignored_types):
                return False
            current = current.parentWidget()
        return True

    def _sync_preset_selection(self):
        # Keep the mouse event's receiver alive and parented throughout a click.
        cards = [self.preset_layout.itemAt(i).widget() for i in range(self.preset_layout.count())]
        if [card.preset_id for card in cards] != [item["id"] for item in self._visible_presets()]:
            # Adding a model also selects it before its card exists.
            self.refresh_preset_area()
            return
        for card in cards:
            card.set_selected(card.preset_id == self.selected_preset_id)

    def refresh_preset_area(self):
        self.preset_container.clear_drop_indicator()
        while self.preset_layout.count():
            item = self.preset_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)
                widget.deleteLater()
        columns = self.preset_columns
        visible = self._visible_presets()
        for index, preset in enumerate(visible):
            card_widget = PresetCard(preset, selected=preset.get("id") == self.selected_preset_id,
                                     index=index, parent=self.preset_container)
            card_widget.clicked.connect(self.select_preset)
            card_widget.reordered.connect(self.reorder_presets)
            card_widget.setContextMenuPolicy(Qt.CustomContextMenu)
            card_widget.customContextMenuRequested.connect(
                lambda pos, identifier=preset["id"], card=card_widget: self.show_model_menu(identifier, card.mapToGlobal(pos)))
            self.preset_layout.addWidget(card_widget, index // columns, index % columns)
        rows = max(1, (len(visible) + columns - 1) // columns)
        self.preset_layout.setContentsMargins(self.preset_grid_margin_x, PRESET_GRID_MARGIN_Y, self.preset_grid_margin_x, PRESET_GRID_MARGIN_Y)
        self.preset_layout.setHorizontalSpacing(self.preset_grid_h_gap)
        grid_width = columns * PresetCard.CARD_WIDTH + max(0, columns - 1) * self.preset_grid_h_gap
        content_width = max(self.preset_scroll_w, grid_width + self.preset_grid_margin_x * 2)
        content_height = rows * PresetCard.CARD_HEIGHT + max(0, rows - 1) * PRESET_GRID_V_GAP + PRESET_GRID_MARGIN_Y * 2
        self.preset_container.setFixedSize(content_width, max(1, content_height))
        if hasattr(self, "preset_scroll"):
            self.preset_scroll.setFixedSize(self.preset_scroll_w, PRESET_SCROLL_H)
            self.preset_scroll.updateGeometry()
            parent_layout = self.preset_scroll.parentWidget().layout() if self.preset_scroll.parentWidget() else None
            if parent_layout is not None:
                parent_layout.invalidate()
                parent_layout.activate()
        self.preset_container.adjustSize()
        self.preset_container.updateGeometry()
        self._set_edit_enabled(self._selected_preset() is not None)

    def reorder_presets(self, source_id, target_id, after):
        ids = [item.get("id") for item in self.presets]
        if source_id == target_id or source_id not in ids or target_id not in ids:
            return
        updated = list(self.presets)
        source = updated.pop(ids.index(source_id))
        target = next(i for i, item in enumerate(updated) if item.get("id") == target_id)
        updated.insert(target + int(after), source)
        if updated == self.presets:
            return
        try:
            _atomic_write_json(PRESETS_PATH, updated)
        except (OSError, ValueError) as exc:
            AppMessageDialog("保存できませんでした", describe_error(exc), self).exec()
            return
        self.presets = updated
        self.refresh_preset_area()

    def select_preset(self, preset_id):
        if not self._is_visible_preset(preset_id):
            return
        self.save_settings_button.reset_feedback()
        self._applying_model_settings = True
        try:
            self.selected_preset_id = preset_id
            self.is_editing_preset = False
            self._sync_preset_selection()
            self.update_current_model()
            self._restore_selected_model_settings()
        finally:
            self._applying_model_settings = False
        if self._file_mode_active():
            self._sync_file_settings_from_model()
        self._request_backend_preload()

    def _confirm_backend_selection(self):
        settings = getattr(self.backend_controller.engine, "settings", None)
        preset = self._selected_preset() or {}
        if settings is not None and preset.get("model_path") == settings.model_path:
            # Presets can share the same .pth. A queued completion may belong to
            # the previous selection, even when the model path still matches.
            self._confirmed_preset_id = getattr(settings, "preset_id", None) or preset.get("id")

    def _restore_confirmed_selection(self):
        # Do not initiate another load (or resume audio) as a side effect of an
        # error. Only restore the last successfully prepared/started selection.
        confirmed = getattr(self, "_confirmed_preset_id", None)
        controller = self.backend_controller
        engine = controller.engine
        if self.selected_preset_id is None and not controller.is_running:
            return  # An intentional idle deselection is not a failed switch.
        running_algorithm = None
        live = None
        # A worker may have completed before its success signal was delivered.
        # When audio is still running, its actual model is authoritative.
        if controller.is_running and not (controller.is_starting or controller.is_preloading):
            settings = getattr(engine, "settings", None)
            path = getattr(settings, "model_path", None)
            candidates = [p for p in self._visible_presets() if p.get("model_path") == path]
            if candidates:
                preferred = getattr(settings, "preset_id", None) or confirmed
                match = next((p for p in candidates if p.get("id") == preferred), candidates[0])
                confirmed = self._confirmed_preset_id = match.get("id")
                if isinstance(settings, RealtimeSettings):
                    live = settings
                if (compute_backend.active_backend() == compute_backend.WINDOWS_ML
                        and getattr(settings, "f0method", None) == "rmvpe"):
                    running_algorithm = settings.f0method
        if confirmed is None or not self._is_visible_preset(confirmed):
            return
        if (confirmed == self.selected_preset_id
                and (running_algorithm is None or running_algorithm == self._selected_algorithm())):
            return
        previous_guard = self._applying_model_settings
        self._applying_model_settings = True
        try:
            if confirmed != self.selected_preset_id:
                self.selected_preset_id = confirmed
                self._sync_preset_selection()
                self.update_current_model()
                self._restore_selected_model_settings(live)
            # An unsupported preset can have been saved before ONNX GPU support
            # was enabled. Reflect the live engine without changing that preset.
            if running_algorithm is not None:
                self.algorithm_radios[running_algorithm].setChecked(True)
            self.runtime_state = self._collect_runtime_state()
        finally:
            self._applying_model_settings = previous_guard

    def open_hotkey_dialog(self, model_id=None):
        preset = self._target_preset(model_id)
        if preset is None:
            return
        dialog = HotkeyDialog(
            preset, lambda text: self.set_model_hotkey(preset["id"], text),
            self.hotkeys.errors.get(preset["id"], ""), self,
        )
        self.hotkeys.suspend()
        try:
            dialog.exec()
        finally:
            self.hotkeys.resume()
            self._update_hotkey_status()
            dialog.deleteLater()

    def set_model_hotkey(self, model_id, text):
        updated = deepcopy(self.presets)
        selected = next((item for item in updated if item.get("id") == model_id), None)
        if selected is None:
            return

        def commit(normalized):
            selected["hotkey"] = normalized
            selected["updated_at"] = self._timestamp()
            _atomic_write_json(PRESETS_PATH, updated)

        self.hotkeys.assign(model_id, text, commit)
        self.presets = updated
        self._update_hotkey_status()
        self.statusBar().showMessage(tr("ホットキーを保存しました"), 4000)

    def _update_hotkey_status(self):
        self.program_settings_button.setToolTip("詳細設定")
        if self.hotkeys.errors:
            self.statusBar().showMessage(tr("一部のホットキーを登録できません。ホットキー設定を確認してください。"), 15000)

    def _on_model_hotkey(self, model_id):
        if any(card.dragging for card in self.preset_container.findChildren(PresetCard)):
            return
        if self.hotkeys.closed or model_id not in self.hotkeys.bindings:
            return
        if QApplication.activeModalWidget() is not None or model_id == self.selected_preset_id:
            return
        if model_id.startswith("app:"):
            self._on_program_shortcut(model_id[4:])
            return
        if self.preset_column.isEnabled() and self._is_visible_preset(model_id):
            self.select_preset(model_id)
            self._save_ui_state()

    def _restore_selected_model_settings(self, live=None):
        preset = self._selected_preset()
        if preset is None:
            return
        state = restore_settings(preset.get("settings"), self._model_settings_defaults)
        if live is not None:
            # Include unsaved live edits. Device, gain and mute settings stay global.
            state.update(snapshot(_settings_to_state(live)))
        previous_guard = self._applying_model_settings
        self._applying_model_settings = True
        try:
            # Suppress toggle callbacks until the complete model state is ready.
            for row in self._model_slider_rows():
                if row.title in state.get("parameters", {}):
                    value = max(row.minimum, min(row.maximum, state["parameters"][row.title]))
                    # set_value retains nearby spinbox values; restoration must be exact.
                    row.slider.setValue(int(round((value - row.minimum) / row.step)))
            algorithm = self.algorithm_radios.get(state.get("algorithm"))
            if algorithm is not None:
                algorithm.setChecked(True)
            for attr, key in (
                ("dpdfnet_toggle", "dpdfnet_enabled"),
                ("output_noise_check", "output_noise_cancel"),
                ("vocoder_check", "vocoder"),
            ):
                if key in state:
                    getattr(self, attr).setChecked(state[key])
            self.fade_controls.load(state)
            self.runtime_state.update({
                key: value for key, value in state.items() if key.startswith("adaptive_f0_")
            })
        finally:
            self._applying_model_settings = previous_guard
        controller = getattr(self, "backend_controller", None)
        if controller is None or not (controller.is_running or controller.is_starting or controller.is_preloading):
            self._on_dpdfnet_status_changed("enabled" if self.dpdfnet_toggle.isChecked() else "disabled")

    def on_restore_settings_clicked(self):
        if self._file_mode_active():
            if self._has_saved_offline_settings():
                self.save_settings_button.reset_feedback()
                self._sync_file_settings_from_model()
            return
        preset = self._selected_preset()
        if not preset or not preset.get("settings"):
            return
        self.save_settings_button.reset_feedback()
        self._restore_selected_model_settings()
        self._request_backend_preload()

    def _set_edit_enabled(self, enabled):
        if not enabled:
            self.save_settings_button.reset_feedback()
        self.save_settings_button.setEnabled(enabled)
        saved = bool(enabled and (self._has_saved_offline_settings() if self._file_mode_active()
                                 else (self._selected_preset() or {}).get("settings")))
        self.restore_settings_button.setEnabled(saved)
        self.restore_settings_button.setToolTip("このモデルの保存済み設定を復元" if saved else "保存済み設定がありません")
        for item in (self.save_settings_button, self.restore_settings_button):
            item.setCursor(Qt.PointingHandCursor if item.isEnabled() else Qt.ArrowCursor)

    def _target_preset(self, model_id=None):
        identifier = model_id if isinstance(model_id, str) else self.selected_preset_id
        return next((p for p in self.presets if p.get("id") == identifier), None)

    def create_model_menu(self, model_id):
        menu = RoundedMenu(self)
        menu.setStyleSheet(popup_menu_style())
        menu.setMinimumWidth(160)
        for title, callback in (
                ("設定をエクスポート", self.on_export_settings_clicked),
                ("設定をインポート", self.on_import_settings_clicked),
                ("切り替えショートカットを設定", self.open_hotkey_dialog),
                ("サンプリング長さの推奨", self.open_block_recommendation),
                ("編集", self.open_edit_model_dialog),
                ("複製", self.duplicate_model), ("非表示", self.hide_model),
                ("削除", self.delete_selected_preset)):
            if title in ("切り替えショートカットを設定", "編集"):
                menu.addSeparator()
            action = menu.addAction(tr(title))
            if title in ('編集', '削除') and is_sample(self._target_preset(model_id)):
                action.setEnabled(False)
            action.triggered.connect(lambda checked=False, fn=callback: fn(model_id))
        return menu

    def _block_recommendation_blocked_reason(self):
        controller = self.backend_controller
        if controller.is_running or controller.is_starting or self.is_converting:
            return "リアルタイム変換中は測定できません。変換を停止してから実行してください。"
        files = getattr(self, "file_conversion", None)
        if files is not None and getattr(files, "is_running", False):
            return "ファイル変換中は測定できません。"
        return ""

    def open_block_recommendation(self, model_id=None):
        """Measure without devices and suggest the shortest サンプリング長さ with headroom.

        Only the selected model is measured, with the values currently on screen.
        Applying changes the sliders only; 設定を保存 stores them as usual.
        """
        reason = self._block_recommendation_blocked_reason()
        if reason:
            AppMessageDialog("サンプリング長さの推奨", reason, self).exec()
            return
        if isinstance(model_id, str) and model_id != self.selected_preset_id:
            self.select_preset(model_id)
        preset = self._selected_preset()
        if not preset or (isinstance(model_id, str) and preset.get("id") != model_id):
            return
        from realtime_backend import BackendError, RealtimeSettings
        from model_settings import max_processes
        import block_benchmark
        import block_recommend_dialog
        # The benchmark loads its own copy: free the realtime one first (after any
        # background load has really ended), and preload again afterwards.
        if not self._release_realtime_model("サンプリング長さの推奨"):
            return
        # Releasing the realtime loader can process queued GUI events. Recheck
        # before touching the file engine, which keeps models between batches.
        reason = self._block_recommendation_blocked_reason()
        if reason:
            AppMessageDialog("サンプリング長さの推奨", reason, self).exec()
            self._request_backend_preload()
            return
        try:
            settings = RealtimeSettings.from_state(self._collect_runtime_state())
            files = getattr(self, "file_conversion", None)
            if files is not None:
                files.engine.release()
        except (BackendError, OSError, ValueError) as exc:
            AppMessageDialog("サンプリング長さの推奨", describe_error(exc), self).exec()
            self._request_backend_preload()
            return
        signature = (preset.get("id"), settings.model_path, settings.block_time, settings.n_cpu)
        dialog = block_recommend_dialog.BlockRecommendDialog(
            preset.get("name", ""), settings,
            lambda s, criteria: block_benchmark.RecommendationJob(s, criteria, max_processes=max_processes()),
            self)
        self._recommendation_dialog = dialog
        try:
            accepted = dialog.exec()
        finally:
            self._recommendation_dialog = None
            # An external application quit can unwind the nested event loop
            # without going through the dialog or the tray's deferred close.
            dialog.finish_interrupted_measurement()
            dialog.deleteLater()
        if getattr(self, '_shutting_down', False):
            return
        if accepted and dialog.chosen:
            current = self._selected_preset() or {}
            now = RealtimeSettings.from_state(self._collect_runtime_state())
            if (current.get("id"), now.model_path, now.block_time, now.n_cpu) != signature:
                AppMessageDialog("サンプリング長さの推奨", "測定中に設定が変わったため、適用しませんでした。", self).exec()
            else:
                rows = {row.title: row for row in self._model_slider_rows()}
                if dialog.chosen.get("processes") and "プロセス数" in rows:
                    rows["プロセス数"].value_box.setValue(int(dialog.chosen["processes"]))
                if "サンプリング長さ" in rows:
                    rows["サンプリング長さ"].value_box.setValue(float(dialog.chosen["block_time"]))
        self._request_backend_preload()

    def _release_realtime_model(self, title) -> bool:
        """Free the realtime model before another engine loads one (file mode, benchmark)."""
        from PySide6.QtCore import QEventLoop
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            released = self.backend_controller.release_model(
                poll=lambda: QApplication.processEvents(QEventLoop.ExcludeUserInputEvents))
        finally:
            QApplication.restoreOverrideCursor()
        if not released:
            AppMessageDialog(title, "モデルの読み込みを停止できませんでした。少し待ってからもう一度お試しください。", self).exec()
        return released

    def show_model_menu(self, model_id, position):
        menu = self.create_model_menu(model_id)
        try:
            menu.exec(position)
        finally:
            menu.deleteLater()

    def duplicate_model(self, model_id):
        preset = self._target_preset(model_id)
        if not preset:
            return
        duplicate = deepcopy(preset)
        duplicate.pop("bundled", None)  # A copy is an ordinary model, never a second sample.
        duplicate.pop("hidden", None)
        duplicate.update(id=str(uuid.uuid4()), hotkey="", created_at=self._timestamp(), updated_at=self._timestamp())
        base = preset.get("name", "") + " " + tr("コピー")
        name, suffix = base, 2
        names = {p.get("name") for p in self.presets}
        while name in names:
            name, suffix = f"{base} {suffix}", suffix + 1
        duplicate["name"] = name
        if model_id == self.selected_preset_id:
            duplicate["settings"] = encode_settings(self._collect_runtime_state())
        elif not duplicate.get("settings"):
            duplicate["settings"] = encode_settings(self._model_settings_defaults)
        updated = deepcopy(self.presets)
        index = next(i for i, p in enumerate(updated) if p["id"] == model_id)
        updated.insert(index + 1, duplicate)
        try:
            _atomic_write_json(PRESETS_PATH, updated)
        except (OSError, ValueError) as exc:
            AppMessageDialog("保存できませんでした", describe_error(exc), self).exec()
            return
        self.presets = updated
        self.refresh_preset_area()

    def _workspace_current_model_column(self):
        column = QWidget()
        column.setObjectName("current_model_column")
        column.setFixedWidth(500)
        column.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        root = QVBoxLayout(column)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(label("現在のモデル", "current_model_title"), 0, Qt.AlignLeft)
        root.addSpacing(16)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(28)

        avatar_col = QVBoxLayout()
        avatar_col.setContentsMargins(0, 0, 0, 0)
        avatar_col.setSpacing(10)
        self.current_avatar = avatar(120)
        self.current_avatar.setObjectName("current_avatar")
        avatar_col.addWidget(self.current_avatar, 0, Qt.AlignHCenter)
        self.image_select_button = button("▣ 画像を選択", "Outlined", fixed_width=120, fixed_height=34)
        self.image_select_button.setObjectName("image_select_button")
        avatar_col.addWidget(self.image_select_button, 0, Qt.AlignHCenter)
        avatar_widget = QWidget()
        avatar_widget.setLayout(avatar_col)
        avatar_widget.setObjectName("current_avatar_column")
        avatar_widget.setFixedWidth(120)
        avatar_widget.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        body.addWidget(avatar_widget, 0, Qt.AlignTop | Qt.AlignLeft)

        info = QVBoxLayout()
        info.setContentsMargins(0, 42, 0, 0)
        info.setSpacing(12)
        title_row = QHBoxLayout()
        title_row.setSpacing(12)
        title_row.setContentsMargins(0, 0, 0, 0)
        self.current_name_label = QLineEdit(tr("未選択"))
        self.current_name_label.setObjectName("current_model_name")
        self.current_name_label.setFixedSize(250, 42)
        self.current_name_label.setReadOnly(True)
        self.current_name_label.setFrame(False)
        self.current_name_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.current_badge = badge("未設定")
        self.current_badge.setObjectName("current_model_badge")
        title_row.addWidget(self.current_name_label)
        title_row.addWidget(self.current_badge, 0, Qt.AlignVCenter)
        title_row.addStretch(1)
        info.addLayout(title_row)

        info_widget = QWidget()
        info_widget.setLayout(info)
        info_widget.setObjectName("current_info_column")
        info_widget.setFixedWidth(330)
        info_widget.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        body.addWidget(info_widget, 0, Qt.AlignTop | Qt.AlignLeft)
        body.addStretch(1)
        root.addLayout(body)
        return column

    def _workspace_action_column(self):
        column = QWidget()
        column.setObjectName("action_column")
        column.setFixedWidth(360)
        column.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        root = QVBoxLayout(column)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        action_panel = QWidget()
        action_panel.setObjectName("current_action_panel")
        action_panel.setFixedWidth(320)
        panel = QVBoxLayout(action_panel)
        panel.setContentsMargins(0, 0, 0, 0)
        panel.setSpacing(10)

        self.start_button = button("▶  変換開始", "Primary", fixed_width=320, fixed_height=42)
        self.start_button.setObjectName("start_button")
        self.stop_button = button("■  変換停止", fixed_width=320, fixed_height=42)
        self.stop_button.setObjectName("stop_button")
        self.reset_button = button("↻  設定を初期化", "MutedOutlined", fixed_width=320, fixed_height=42)
        self.reset_button.setObjectName("reset_button")
        panel.addWidget(self.start_button)
        panel.addWidget(self.stop_button)
        panel.addWidget(self.reset_button)
        panel.addSpacing(12)
        self.status_bar_widget = status_bar()
        self.status_bar_widget.setFixedSize(320, 32)
        panel.addWidget(self.status_bar_widget)
        root.addWidget(action_panel, 0, Qt.AlignLeft | Qt.AlignTop)
        return column

    def update_current_model(self):
        if getattr(self, '_text_mode', False):
            self._sync_text_button()
        preset = self._selected_preset()
        if not preset:
            self.is_editing_preset = False
            if hasattr(self, "current_name_label"):
                self.current_name_label.setText(tr("未選択"))
                self.current_name_label.setReadOnly(True)
            badge_label = getattr(getattr(self, "current_badge", None), "value_label", None)
            if badge_label is not None:
                badge_label.setText("未設定")
            current_avatar = getattr(self, "current_avatar", None)
            if current_avatar is not None:
                current_avatar.set_icon("")
            footer_avatar = getattr(self, "footer_avatar", None)
            if footer_avatar is not None:
                footer_avatar.set_icon("")
            if hasattr(self, "footer_model_label"):
                self.footer_model_label.setText(tr("未選択"))
            self.current_paths = {"model_path": "", "index_path": "", "icon_path": ""}
            self._set_edit_enabled(False)
            self._sync_runtime_state()
            return
        name = preset.get("name") or tr("未選択")
        if hasattr(self, "current_name_label"):
            self.current_name_label.setText(name)
            self.current_name_label.setReadOnly(True)
        badge_label = getattr(getattr(self, "current_badge", None), "value_label", None)
        if badge_label is not None:
            badge_label.setText("選択中")
        current_avatar = getattr(self, "current_avatar", None)
        if current_avatar is not None:
            current_avatar.set_icon(preset.get("icon_path", ""))
        footer_avatar = getattr(self, "footer_avatar", None)
        if footer_avatar is not None:
            footer_avatar.set_icon(preset.get("icon_path", ""))
        if hasattr(self, "footer_model_label"):
            self.footer_model_label.setText(name)
        self.current_paths = {
            "model_path": preset.get("model_path", ""),
            "index_path": preset.get("index_path", ""),
            "icon_path": preset.get("icon_path", ""),
        }
        self._set_edit_enabled(True)
        self._sync_runtime_state()

    def connect_actions(self):
        connections = []
        for attr, handler in [
            ("image_select_button", self.on_select_image),
            ("start_button", self.on_start_clicked),
            ("stop_button", self.on_stop_clicked),
            ("reset_button", self.on_reset_clicked),
        ]:
            button_widget = getattr(self, attr, None)
            if button_widget is not None:
                connections.append((button_widget, handler))
        for button_widget, handler in connections:
            button_widget.clicked.connect(handler)
            button_widget.setProperty("action_connected", True)
        for combo in (
            getattr(self, "audio_host_combo", None),
            getattr(self, "audio_input_combo", None),
            getattr(self, "audio_output_combo", None),
            getattr(self, "audio_monitor_combo", None),
            getattr(self, "sample_rate_combo", None),
        ):
            if combo is not None:
                combo.currentTextChanged.connect(self._sync_runtime_state)
                combo.setProperty("action_connected", True)
                if combo is not getattr(self, "sample_rate_combo", None):
                    combo.activated.connect(lambda _index: self._save_ui_state())
        if hasattr(self, "footer_mode_switch"):
            self.footer_mode_switch.changed.connect(self.on_output_mode_changed)
            self.footer_mode_switch.setProperty("action_connected", True)
        for row in self.findChildren(LinkedSliderRow):
            if row in self._file_rows():
                continue
            if row in (self.fade_controls.fade, self.fade_controls.future):
                row.setProperty("action_connected", True)
                continue  # FadeControls emits one update after the pair is complete.
            row.slider.valueChanged.connect(self._sync_runtime_state)
            row.value_box.valueChanged.connect(self._sync_runtime_state)
            row.setProperty("action_connected", True)
        for group_name in ("sample_mode_group", "algorithm_group"):
            group = getattr(self, group_name, None)
            if group is not None:
                group.buttonClicked.connect(self._sync_runtime_state)
                if group_name == 'algorithm_group':
                    group.buttonToggled.connect(self._sync_process_availability)
        for check in (
            getattr(self, "wasapi_exclusive_check", None),
            getattr(self, "output_noise_check", None),
            getattr(self, "vocoder_check", None),
        ):
            if check is not None:
                check.toggled.connect(self._sync_runtime_state)
                check.setProperty("action_connected", True)
        if hasattr(self, "dpdfnet_toggle"):
            self.dpdfnet_toggle.toggled.connect(self._on_dpdfnet_toggled)
            self.dpdfnet_toggle.setProperty("action_connected", True)

    def _update_footer_route(self):
        if not hasattr(self, "footer_model_label"):
            return
        preset = self._selected_preset()
        name = (preset or {}).get("name") or tr("未選択")
        self.footer_model_label.setToolTip("")
        available = max(40, self.footer_track_widget.width() if hasattr(self, "footer_track_widget") else 150)
        self.footer_model_label.setText(self.footer_model_label.fontMetrics().elidedText(name, Qt.ElideRight, available))
        for button, combo, title in (
                (self.footer_mode_switch.output_button, getattr(self, "audio_output_combo", None), "出力"),
                (self.footer_mode_switch.monitor_button, getattr(self, "audio_monitor_combo", None), "モニタ")):
            data = self._combo_device_data(combo)
            device = data.get("name") or tr("未選択")
            if data.get("missing"):
                device = tr("未検出: {name}").format(name=device)
            host_combo = getattr(self, "audio_host_combo", None)
            host = data.get("hostapi_name") or (
                host_combo.currentText() if host_combo is not None and combo is getattr(self, "audio_output_combo", None) else "")
            text = f"{tr(title)}: {'ON' if button.isChecked() else 'OFF'}\n"
            text += tr("選択デバイス: {name}").format(name=device)
            if host:
                text += f"\n{host}"
            button.setToolTip(text)

    def _selected_algorithm(self):
        for name, item in getattr(self, "algorithm_radios", {}).items():
            if item.isChecked():
                return name
        return "rmvpe"

    def _on_algorithm_combo_changed(self, index):
        name = self.algorithm_combo.itemText(index)
        item = self.algorithm_radios.get(name)
        if item is not None and not item.isChecked():
            if not item.isEnabled():
                self._sync_algorithm_combo(None, True)
                return
            item.click()  # Reuse the existing process-availability and backend update path.

    def _sync_algorithm_combo(self, button, checked):
        if checked:
            name = self._selected_algorithm()
            with QSignalBlocker(self.algorithm_combo):
                self.algorithm_combo.setPlaceholderText(tr('アルゴリズムを選択'))
                self.algorithm_combo.setCurrentIndex(self.algorithm_combo.findText(name))
            if compute_backend.active_backend() == compute_backend.WINDOWS_ML and name != "rmvpe":
                self.statusBar().showMessage(tr(compute_backend.UNSUPPORTED_WINML), 6000)

    def _apply_compute_limits(self):
        """Prevent unsupported selections without rewriting saved model settings.

        Also called when the file-mode widgets are created; safe to repeat.
        """
        if compute_backend.active_backend() == compute_backend.WINDOWS_ML:
            for name, radio in self.algorithm_radios.items():
                if name != "rmvpe":
                    radio.setEnabled(False)
                    item = self.algorithm_combo.model().item(self.algorithm_combo.findText(name))
                    if item is not None:
                        item.setEnabled(False)
            self._sync_algorithm_combo(None, True)

    def _muted(self, name):
        button = getattr(self, name + "_mute_button", None)
        return bool(button is not None and button.isChecked())

    def _make_mute_button(self):
        button = MuteButton()
        button.setProperty("i18n_toolTip", "ミュート")
        button.setToolTip(tr("ミュート"))
        button.toggled.connect(self._sync_runtime_state)
        return button

    def _global_slider_rows(self):
        """Audio-card rows that belong to the program, not to model settings."""
        return tuple(row for row in (getattr(self, name, None) for name in
                     ("monitor_volume_row", "input_volume_row", "output_volume_row")) if row is not None)

    def _model_slider_rows(self):
        """Rows that belong to a model's realtime settings (not audio gains, not the file mode)."""
        excluded = set(self._global_slider_rows()) | set(self._file_rows())
        # Owned settings dialogs are also descendants, but their draft values
        # must never become live parameters or inherit live availability changes.
        return [row for row in self.findChildren(LinkedSliderRow)
                if row.window() is self and row not in excluded]

    def _slider_values(self):
        values = {}
        for row in self._model_slider_rows():
            values[row.title] = row.value_box.value()
        values.update(self.fade_controls.parameters())
        return values

    def _sync_index_availability(self):
        path = str((self._selected_preset() or {}).get("index_path") or "").strip()
        available = bool(path and Path(path).is_file())
        for row in self._model_slider_rows():
            if row.title == "子音・息の保護":
                # Works through the Index blend only; without a file it is disabled but
                # keeps its value. (An Index rate of 0 leaves it enabled on purpose.)
                row.setEnabled(available)
                continue
            if row.title != "Index使用率":
                continue
            # A missing configured Index must remain editable. Let the engine
            # report it until the user relinks the file or chooses a zero blend.
            row.setEnabled(bool(path))
            if not path:
                with QSignalBlocker(row.slider), QSignalBlocker(row.value_box):
                    row.slider.setValue(0)
                    row.value_box.setValue(0.0)

    def _sync_process_availability(self, *args):
        for row in self._model_slider_rows():
            if row.title == 'プロセス数':
                row.setEnabled(self._selected_algorithm() == 'harvest')
                row.setProperty('i18n_toolTip', 'Harvestでのみ使用します。設定値は保持されます。')
                row.setToolTip(tr('Harvestでのみ使用します。設定値は保持されます。'))

    def _collect_runtime_state(self):
        self._sync_process_availability()
        # Preserve factory fallback values while the initial defaults snapshot
        # is built; enforce availability on every subsequent runtime snapshot.
        if hasattr(self, "_model_settings_defaults"):
            self._sync_index_availability()
        preset = self._selected_preset() or {}
        input_data = self._combo_device_data(getattr(self, "audio_input_combo", None))
        output_data = self._combo_device_data(getattr(self, "audio_output_combo", None))
        monitor_data = self._combo_device_data(getattr(self, "audio_monitor_combo", None))
        sample_rate_text = self.sample_rate_combo.currentText() if hasattr(self, "sample_rate_combo") else "48000 Hz"
        try:
            sample_rate = int(sample_rate_text.replace("Hz", "").strip())
        except ValueError:
            sample_rate = 48000
        audio_host = self.audio_host_combo.currentText() if hasattr(self, "audio_host_combo") else ""
        sample_rate_mode = (
            "device"
            if self._is_asio_host_text(audio_host)
            or (
                getattr(self, "sample_device_rate_radio", None) is not None
                and self.sample_device_rate_radio.isChecked()
            )
            else "model"
        )
        saved_adaptive = {}
        if isinstance(getattr(self, "ui_state", None), dict):
            saved_adaptive.update(self.ui_state)
        if isinstance(getattr(self, "runtime_state", None), dict):
            saved_adaptive.update(self.runtime_state)
        return {
            "program": deepcopy(self.program_preferences),
            "tray_notice_seen": self.tray_notice_seen,
            "preset_id": preset.get("id"),
            "model_name": preset.get("name") or "未選択",
            "model_path": preset.get("model_path", ""),
            "index_path": preset.get("index_path", ""),
            "icon_path": preset.get("icon_path", ""),
            "audio_host": audio_host,
            "audio_input": input_data.get("name", ""),
            "audio_output": output_data.get("name", ""),
            "audio_input_index": input_data.get("index"),
            "audio_output_index": output_data.get("index"),
            "sample_rate": sample_rate,
            "wasapi_exclusive": self.wasapi_exclusive_check.isChecked() if hasattr(self, "wasapi_exclusive_check") else False,
            "sample_rate_mode": sample_rate_mode,
            "algorithm": self._selected_algorithm(),
            "adaptive_f0_enabled": bool(saved_adaptive.get("adaptive_f0_enabled", False)),
            "adaptive_f0_user_profile": str(saved_adaptive.get("adaptive_f0_user_profile") or ""),
            "adaptive_f0_target_profile": str(saved_adaptive.get("adaptive_f0_target_profile") or ""),
            "adaptive_f0_center_strength": float(saved_adaptive.get("adaptive_f0_center_strength", 1.0)),
            "adaptive_f0_range_strength": float(saved_adaptive.get("adaptive_f0_range_strength", 1.0)),
            "adaptive_f0_residual_pitch": float(saved_adaptive.get("adaptive_f0_residual_pitch", 0.0)),
            "adaptive_f0_max_center_shift": float(saved_adaptive.get("adaptive_f0_max_center_shift", 18.0)),
            "adaptive_f0_max_range_warp": float(saved_adaptive.get("adaptive_f0_max_range_warp", 4.0)),
            "adaptive_f0_ramp_ms": float(saved_adaptive.get("adaptive_f0_ramp_ms", 200.0)),
            "parameters": self._slider_values(),
            MODE_KEY: self.fade_controls.memory(),
            "dpdfnet_enabled": self.dpdfnet_toggle.isChecked() if hasattr(self, "dpdfnet_toggle") else False,
            "output_noise_cancel": self.output_noise_check.isChecked() if hasattr(self, "output_noise_check") else False,
            "vocoder": self.vocoder_check.isChecked() if hasattr(self, "vocoder_check") else False,
            "output_mode": self.output_mode,
            "output_enabled": self.output_mode in ("raw", "both"),
            "monitor_enabled": self.output_mode in ("monitor", "both"),
            "audio_monitor": monitor_data.get("name", ""),
            "audio_monitor_index": monitor_data.get("index"),
            "audio_monitor_host": monitor_data.get("hostapi_name", ""),
            "language": self.language,
            "monitor_volume": monitor_db_to_volume(self.monitor_volume_spin.value()),
            "input_gain_db": float(self.input_volume_spin.value()) if hasattr(self, "input_volume_spin") else 0.0,
            # Runtime-only mutes: never restored from disk; see _save_ui_state.
            "input_muted": self._muted("input"),
            "output_muted": self._muted("output"),
            "monitor_muted": self._muted("monitor"),
            "output_gain_db": float(self.output_volume_spin.value()) if hasattr(self, "output_volume_spin") else 0.0,
            "monitor_low_latency": bool(self.program_preferences.get("low_latency_monitor", False)),
            "auto_device_sample_rate": bool(self.program_preferences.get("auto_device_sample_rate", True)),
            "converting": self.is_converting,
            # Runtime-only: never restored from disk; see _save_ui_state.
            "passthrough": bool(getattr(self, "passthrough_button", None) and self.passthrough_button.isChecked()),
        }

    def _sync_runtime_state(self, *args):
        del args
        if self._applying_model_settings:
            return
        if hasattr(self, 'save_settings_button'):
            self.save_settings_button.reset_feedback()
        self.runtime_state = self._collect_runtime_state()
        self._update_monitor_volume_control()
        self._sync_footer_gains()
        self._update_footer_route()
        controller = getattr(self, "backend_controller", None)
        if controller is not None and (controller.is_running or controller.is_starting or controller.is_preloading):
            controller.update(dict(self.runtime_state))
            # A live switch can reuse the running engine without a new
            # started/preloaded signal. Never confirm a pending restart here.
            active = getattr(getattr(controller, "engine", None), "settings", None)
            if (controller.is_running and isinstance(active, RealtimeSettings)
                    and active.preset_id and active.preset_id == self.selected_preset_id):
                self._confirmed_preset_id = active.preset_id

    def _on_dpdfnet_toggled(self, checked):
        if self._applying_model_settings:
            return
        controller = getattr(self, "backend_controller", None)
        if controller is not None and controller.is_running:
            self._on_dpdfnet_status_changed("restarting")
        else:
            self._on_dpdfnet_status_changed("enabled" if checked else "disabled")
        self._sync_runtime_state()
        self._save_ui_state()
        if controller is not None and not controller.is_running:
            controller.configure_dpdfnet(dict(self.runtime_state))

    def _confirm_passthrough(self):
        """Ask before a user click turns passthrough on; returns False to keep it off."""
        if not self.program_preferences.get("confirm_passthrough", True):
            return True
        return bool(AppMessageDialog(
            "パススルー",
            "変換されていない実際の声がそのまま出力されます。パススルーをオンにしますか？",
            getattr(self, '_mini_window', None) if getattr(self, '_mini_mode', False) else self,
            confirm=True).exec())

    def _passthrough_enabled(self):
        button = getattr(self, "passthrough_button", None)
        return bool(button is not None and button.isChecked())

    def _turn_off_passthrough(self):
        if self._passthrough_enabled():
            self.passthrough_button.setChecked(False)  # programmatic: never asks

    def on_passthrough_toggled(self, checked):
        self.passthrough_button.setText("パススルー中" if checked else "パススルー")
        self._sync_runtime_state()
        if hasattr(self, "_processing_state"):
            self._render_processing_status()

    def on_output_mode_changed(self, mode):
        self.output_mode = mode if mode in ("raw", "monitor", "both", "off") else "raw"
        self._sync_runtime_state()

    def _update_monitor_volume_control(self):
        output = self._combo_device_data(self.audio_output_combo)
        monitor = self._combo_device_data(self.audio_monitor_combo)
        shared = (output.get("index") is not None and
                  output.get("index") == monitor.get("index"))
        self.monitor_volume_row.setEnabled(not shared)
        self.monitor_volume_row.setToolTip(tr(
            "同じ出力デバイスではモニタ音量を個別に調整できません。" if shared else
            "モニタだけの音量。モデルを切り替えても維持されます。"))
        self.monitor_volume_spin.setToolTip(self.monitor_volume_row.toolTip())

    def _sync_footer_gains(self):
        for name in ("input", "output", "monitor"):
            slider = getattr(self, "footer_" + name + "_volume_slider", None)
            if slider is None:
                continue
            row = getattr(self, name + "_volume_row")
            muted = self._muted(name)
            gain = row.value_box.value()
            with QSignalBlocker(slider):
                slider.setValue(slider.minimum() if muted else gain)
            slider.setEnabled(row.isEnabled() and not self._file_mode_active())
            slider.setAccessibleName(tr(row.title))
            slider.sync_popup()
            value = tr("ミュート") if muted else f"{gain:+d} dB"
            slider.setToolTip(f"{tr(row.title)}: {value}" +
                              ("\n" + row.toolTip() if not row.isEnabled() else "\n" + tr('ダブルクリックで数値入力')))

    def _on_footer_gain_changed(self, name, value):
        slider = getattr(self, "footer_" + name + "_volume_slider")
        if not slider.isEnabled():
            return
        row = getattr(self, name + "_volume_row")
        mute = getattr(self, name + "_mute_button")
        previous = self._applying_model_settings
        self._applying_model_settings = True
        try:
            muted = value == slider.minimum()
            if not muted:
                row.set_value(value)
            mute.setChecked(muted)
        finally:
            self._applying_model_settings = previous
        self._sync_runtime_state()

    def on_language_changed(self, index, persist=True):
        language = set_language(SUPPORTED_LANGUAGES[index] if 0 <= index < len(SUPPORTED_LANGUAGES) else "ja_JP")
        if persist:
            self.language = language
        app = QApplication.instance()
        font = app.font()
        font.setFamily(font_family())
        app.setFont(tune_font(font))
        self.setStyleSheet(self._style_sheet())
        retranslate_tree(self)
        for button in getattr(self, 'device_volume_buttons', {}).values():
            button.refresh_text()
        self.algorithm_combo.setAccessibleName(tr('アルゴリズム'))
        self._apply_mode_title()
        self._update_audio_width(self.audio_card_frame.width(), None)
        self._render_processing_status()
        self._update_monitor_volume_control()
        self._sync_footer_gains()
        if self._selected_preset() is None and hasattr(self, 'current_name_label'):
            self.current_name_label.setText(tr("未選択"))
        for combo in (self.audio_input_combo, self.audio_output_combo, self.audio_monitor_combo):
            with QSignalBlocker(combo):
                for i in range(combo.count()):
                    data = combo.itemData(i) or {}
                    if data.get("missing"):
                        combo.setItemText(i, self._missing_device_text(data))
                    elif data.get("index") is None:
                        combo.setItemText(i, tr(data.get("name") or "未選択"))
        if hasattr(self, "hotkeys"):
            self._update_hotkey_status()
        self._update_footer_route()
        if persist:
            self._save_ui_state()

    def _on_monitor_status(self, message):
        self._monitor_status = message
        self._render_processing_status()

    def on_refresh_audio_devices(self):
        """Stop, explicitly reset, reselect devices, then resume if appropriate."""
        controller = self.backend_controller
        self.refresh_devices_button.setEnabled(False)
        try:
            resume = controller.reset_audio_devices()
            previous_guard = self._applying_model_settings
            self._applying_model_settings = True
            try:
                self.refresh_monitor_devices()
            finally:
                self._applying_model_settings = previous_guard
            self.runtime_state = self._collect_runtime_state()
            self._save_ui_state()
            for combo in (self.audio_input_combo, self.audio_output_combo):
                data = self._combo_device_data(combo)
                if data.get("missing") or data.get("index") is None:
                    raise RuntimeError("以前の入出力デバイスが見つかりません。デバイスを選んでから変換を開始してください。")
            self.statusBar().showMessage(tr("オーディオデバイスを初期化しました。"), 7000)
            if resume:
                controller.start(dict(self.runtime_state))
        except Exception as exc:
            self.statusBar().showMessage(tr(describe_error(exc)), 15000)
            if self.isVisible() and QApplication.instance().platformName() != "offscreen":
                AppMessageDialog("オーディオ更新", describe_error(exc), self).exec()
        finally:
            self.refresh_devices_button.setEnabled(True)

    def refresh_monitor_devices(self):
        previous = self._combo_device_data(self.audio_monitor_combo)
        hosts, devices = self._load_audio_device_data()
        selected_host = self.audio_host_combo.currentText()
        self.audio_host_apis, self.audio_devices = hosts, devices
        with QSignalBlocker(self.audio_host_combo):
            self.audio_host_combo.clear()
            for host in hosts:
                self.audio_host_combo.addItem(host["name"], host["index"])
            if selected_host:
                if self.audio_host_combo.findText(selected_host) < 0:
                    self.audio_host_combo.addItem(selected_host, None)
                self.audio_host_combo.setCurrentText(selected_host)
        self._refresh_audio_device_combos()
        # The host list can gain longer names after a device refresh.
        if hasattr(self, "audio_card_frame"):
            self._update_audio_width(self.audio_card_frame.width(), None)

    def _populate_monitor_devices(self, desired=None):
        if not hasattr(self, "audio_monitor_combo"):
            return
        combo = self.audio_monitor_combo
        previous = dict(desired) if desired is not None else self._combo_device_data(combo)
        if desired is None and not previous.get("name") and not getattr(self, "_monitor_populated", False):
            saved = getattr(self, "ui_state", {})
            previous = dict(name=saved.get("audio_monitor"), index=saved.get("audio_monitor_index"),
                            hostapi_name=saved.get("audio_monitor_host"))
        items = []
        hosts = {h["index"]: h["name"] for h in self.audio_host_apis}
        for device in self.audio_devices:
            name = str(device.get('name') or '')
            host_name = hosts.get(device.get('hostapi'), '')
            if (device.get('max_output_channels', 0) > 0 and name.strip()
                    and host_name and device.get('index') is not None):
                items.append(dict(name=name, index=device['index'], hostapi_name=host_name))
        # Group equal device names across APIs without changing their saved identity.
        items.sort(key=lambda item: (item['name'].casefold(), item['name'],
                                    item['hostapi_name'].casefold(), item['index']))
        counts = {}
        for item in items:
            key = (item['name'], item['hostapi_name'])
            counts[key] = counts.get(key, 0) + 1
        with QSignalBlocker(combo):
            combo.clear()
            combo.addItem(tr("未選択"), {})
            for item in items:
                host_label = item['hostapi_name'].removeprefix('Windows ')
                item['display'] = f"{item['name']} [{host_label}]"
                if counts[(item['name'], item['hostapi_name'])] > 1:
                    item['display'] += f" [#{item['index']}]"
                combo.addItem(item["display"], item)
                combo.setItemData(combo.count() - 1,
                                  f"{item['name']} [{item['hostapi_name']}]", Qt.ToolTipRole)
            self._set_monitor_device(previous.get("index"), previous.get("name"), previous.get("hostapi_name"))
        self._monitor_populated = True

    def _set_monitor_device(self, device_index, name, host_name=None):
        if name and not host_name:
            # Older state did not save the monitor host. Migrate only a matched
            # device; when its index is stale, prefer the selected main host.
            hosts = {h['index']: h['name'] for h in self.audio_host_apis}
            choices = [dict(name=d.get('name'), index=d['index'], hostapi_name=hosts.get(d.get('hostapi'), ''))
                       for d in self.audio_devices if d.get('max_output_channels', 0) > 0]
            match = match_device(choices, name, device_index)
            host_name = match.get("hostapi_name") if match is not None else self.audio_host_combo.currentText()
        self._set_combo_device_if_present(self.audio_monitor_combo, device_index, name, host_name)
        if not name:
            self.audio_monitor_combo.setCurrentIndex(0)
        if self._combo_device_data(self.audio_monitor_combo).get("missing"):
            item = self.audio_monitor_combo.model().item(self.audio_monitor_combo.currentIndex())
            if item is not None:
                item.setEnabled(False)

    def _set_current_field_text(self, key, display_text):
        field_widget = self.current_model_fields.get(key)
        if field_widget is None:
            return
        text = display_text or "\u672a\u9078\u629e"
        value_label = field_widget.value_label
        value_label.setToolTip(text)
        available = max(32, field_widget.width() - 24)
        value_label.setText(value_label.fontMetrics().elidedText(text, Qt.ElideMiddle, available))

    def _set_current_path(self, key, path):
        self.current_paths[key] = path or ""
        if key in self.current_model_fields:
            self._set_current_field_text(key, self._display_name(path))
        if key == "icon_path":
            if hasattr(self, "current_avatar"):
                self.current_avatar.set_icon(path)
            if hasattr(self, "footer_avatar"):
                self.footer_avatar.set_icon(path)

    def _choose_current_file(self, key, title, file_filter):
        path, _ = QFileDialog.getOpenFileName(self, tr(title), "", tr(file_filter))
        if path:
            self._set_current_path(key, path)

    def on_select_image(self):
        self.on_select_image_path()

    def on_select_model_file(self):
        self._choose_current_file("model_path", "モデルファイルを選択", "モデルファイル (*.pth)")

    def on_select_index_file(self):
        self._choose_current_file("index_path", "インデックスファイルを選択", "インデックスファイル (*.index)")

    def on_select_image_path(self):
        self._choose_current_file("icon_path", "画像ファイルを選択", "画像ファイル (*.png *.jpg *.jpeg *.webp)")

    def _set_status(self, value):
        labels = getattr(getattr(self, "status_bar_widget", None), "value_labels", {})
        if "status" in labels:
            labels["status"].setText(value)

    def _request_backend_preload(self):
        if os.environ.get(compute_backend.ENV_BLOCKED):
            return
        if getattr(self, '_restoring_settings', False) or self._file_mode_active():
            return
        controller = getattr(self, "backend_controller", None)
        if controller is None:
            return
        if compute_backend.active_backend() == compute_backend.WINDOWS_ML and self._selected_algorithm() != 'rmvpe':
            # Idle: allow editing the unsupported preset. Running: let validation reject
            # the switch and restore the model actually playing, never leave a false card.
            self._sync_runtime_state()
            return
        requested_preset = self.selected_preset_id
        self._sync_runtime_state()
        if self.selected_preset_id != requested_preset:
            return  # Synchronous validation already restored the old selection.
        if self.program_preferences["preload"] or controller.is_running or controller.is_starting:
            controller.preload(dict(self.runtime_state))

    def _on_backend_preload_started(self):
        self.backend_controller.refresh_processing_status()

    def _on_backend_preloaded(self):
        self._confirm_backend_selection()
        self.backend_controller.refresh_processing_status()

    def _on_backend_preload_error(self, message):
        self._restore_confirmed_selection()
        print(f"[Backend preload] {message}", flush=True)
        self.backend_controller.refresh_processing_status()
        self._offer_compute_recovery()

    def _offer_compute_recovery(self):
        reason = compute_backend.take_failure()
        if reason is None:
            return False
        from compute_dialog import schedule_cpu_recovery
        schedule_cpu_recovery(self, reason)
        return True

    def _on_processing_status_changed(self, state, reason, can_stop):
        # A conversion session that ends (stop, error) always drops passthrough,
        # so the next start is never silently dry. Arming it while idle is kept.
        session_ended = (state in ("idle", "error")
                         and self._processing_state in ("loading", "starting", "running", "stopping", "stalled"))
        if session_ended:
            self._turn_off_passthrough()
        self._processing_state = state
        self._processing_reason = reason
        self.is_converting = state == "running"
        self._set_footer_checked(can_stop)
        # Status observation must never resend model settings to the engine.
        self.runtime_state["converting"] = self.is_converting
        self._render_processing_status()
        if state != "running":
            self._set_output_delay(-1)

    def _render_processing_status(self):
        if self._file_mode_active():
            self._render_file_status()  # the footer shows file progress; realtime state is idle
            return
        names = {"idle": "待機中", "loading": "読込中", "starting": "起動中",
                 "running": "変換中", "stopping": "停止中",
                 "stalled": "処理応答なし", "error": "エラー"}
        name = names.get(self._processing_state, "待機中")
        # Never claim "converting" while the dry voice is going out, and show
        # an armed passthrough before the next start too.
        passthrough_live = self._passthrough_enabled() and self._processing_state in (
            "running", "idle", "loading", "starting")
        if passthrough_live:
            name = {"running": "パススルー中", "idle": "待機中・パススルー",
                    "loading": "読込中・パススルー", "starting": "起動中・パススルー"}[self._processing_state]
        self._set_footer_status(name)
        self._set_status(name)
        if hasattr(self, "footer_status_label") and bool(self.footer_status_label.property("passthrough")) != passthrough_live:
            self.footer_status_label.setProperty("passthrough", passthrough_live)
            self.footer_status_label.style().unpolish(self.footer_status_label)
            self.footer_status_label.style().polish(self.footer_status_label)
        reason = self._processing_reason
        detail_name = name
        if not reason and getattr(self, "_monitor_status", ""):
            reason = self._monitor_status
            detail_name = "モニタ"
        # Translate the complete template before taking its one-line summary.
        reason = backend_message_source(reason)
        lines = tr(reason).strip().splitlines()
        summary = lines[-1] if lines else ""
        detail = getattr(self, "processing_detail_label", None)
        if detail is not None:
            detail.setText(tr("{status}: {reason}").format(status=tr(detail_name), reason=tr(summary)))
            detail.setProperty('i18n_toolTip', str(reason))
            detail.setToolTip(tr(str(reason)))
            detail.setVisible(bool(reason))
        self._render_footer_notice()
        self.footer_status_label.setToolTip("")

    def _render_footer_notice(self, *args):
        notice = self.footer_notice_label
        notice.setText(self.statusBar().currentMessage())
        file_mode = self._file_mode_active()
        notice.setVisible(not file_mode and bool(notice._full_text) and self.processing_detail_label.isHidden())
        file_notice = getattr(self, 'file_notice_label', None)
        if file_notice is not None:
            file_notice.setText(self.statusBar().currentMessage())
            file_notice.setVisible(file_mode and bool(file_notice._full_text)
                                   and not self.file_conversion.is_running)

    def _on_dpdfnet_fallback(self, summary=""):
        message = tr("CUDAでAI入力ノイズ除去を実行できないため、CPUに切り替えました。")
        self.statusBar().showMessage(f"{message}  {summary}".strip(), 12000)

    def _on_dpdfnet_status_changed(self, status):
        status = str(status or "disabled")
        self._dpdfnet_backend_status = status
        toggle = getattr(self, "dpdfnet_toggle", None)
        status_label = getattr(self, "dpdfnet_status_label", None)
        if toggle is not None:
            toggle.setEnabled(status not in {"loading", "restarting"})
            desired = None
            if status in {"initialized", "running"}:
                desired = True
            elif status == "disabled":
                desired = False
            if desired is not None and toggle.isChecked() != desired:
                blocked = toggle.blockSignals(True)
                try:
                    toggle.setChecked(desired)
                finally:
                    toggle.blockSignals(blocked)
        if status in {"model_missing", "initialization_failed", "runtime_failed"}:
            if toggle is not None and toggle.isChecked():
                blocked = toggle.blockSignals(True)
                try:
                    toggle.setChecked(False)
                finally:
                    toggle.blockSignals(blocked)
                self.runtime_state = self._collect_runtime_state()
                self._save_ui_state()
        if status_label is not None:
            text = DPDFNET_STATUS_TEXT.get(status, status)
            status_label.setText(text)
            status_label.setToolTip(text)
            running = status == "running"
            self.dpdfnet_status_label.setVisible(not running)
            self.dpdfnet_processing_label.setVisible(running)
            self.dpdfnet_delay_label.setVisible(running)
            self.dpdfnet_processing_label.setText("")
            self.dpdfnet_delay_label.setText("")

    def _set_footer_checked(self, checked):
        action = getattr(self, "footer_action_button", None)
        if action is None or action.isChecked() == bool(checked):
            return
        self._footer_check_guard = True
        try:
            action.setChecked(bool(checked))
        finally:
            self._footer_check_guard = False

    def _set_footer_status(self, value):
        if hasattr(self, "footer_status_label") and not self._file_mode_active():
            self.footer_status_label.setText(value)

    def _on_backend_started(self):
        self._apply_sample_rate_fallback()
        self._confirm_backend_selection()
        self.backend_controller.refresh_processing_status()

    def _apply_sample_rate_fallback(self):
        fallback = getattr(self.backend_controller.engine, 'sample_rate_fallback', None)
        warning = getattr(self, 'sample_rate_warning', None)
        if warning is None:
            return
        # Test doubles / malformed values must not change persisted settings.
        if not (isinstance(fallback, tuple) and len(fallback) == 2
                and all(type(rate) is int and 8000 <= rate <= 384000 for rate in fallback)):
            warning.hide()
            return
        requested, actual = fallback
        with QSignalBlocker(self.sample_mode_group), QSignalBlocker(self.sample_model_rate_radio), \
                QSignalBlocker(self.sample_device_rate_radio), QSignalBlocker(self.sample_rate_combo):
            self.sample_device_rate_radio.setChecked(True)
            self._select_sample_rate(actual)
        message = f'選択した {requested} Hz はデバイスで使用できないため、デバイスの {actual} Hz に自動で切り替えました。'
        warning.setToolTip(message)
        warning.setProperty('i18n_accessibleName', message)
        warning.setAccessibleName(tr(message))
        warning.show()
        # The backend has already rebuilt and opened the correct stream.
        # Persist UI state without emitting another restart/update request.
        self.runtime_state = self._collect_runtime_state()
        self._save_ui_state()

    def _on_backend_stopped(self):
        if hasattr(self, 'sample_rate_warning'):
            self.sample_rate_warning.hide()
        self.backend_controller.refresh_processing_status()
        self._on_backend_metrics(0, 0, 0, -1)

    def _on_backend_error(self, message):
        if hasattr(self, 'sample_rate_warning'):
            self.sample_rate_warning.hide()
        self._restore_confirmed_selection()
        print(f"[Backend] {message}", flush=True)
        self.backend_controller.refresh_processing_status()
        if self._offer_compute_recovery():
            return
        text = str(message).strip()
        display = tr(backend_message_source(text) or "バックエンドの起動に失敗しました。")
        if self.isVisible() and QApplication.instance().platformName() != "offscreen":
            title = "モデル未選択" if text.splitlines()[-1:] == ["モデルを選んでください"] else "バックエンドエラー"
            AppMessageDialog(title, display, self).exec()

    def _on_backend_metrics(
        self,
        rvc_inference_ms,
        dpdfnet_processing_ms,
        dpdfnet_delay_ms,
        total_delay_ms,
    ):
        if hasattr(self, "footer_inference_label"):
            self.footer_inference_label.set_formatted_text("推論\n{ms}ms", ms=int(rvc_inference_ms))
        self._set_output_delay(total_delay_ms if self._processing_state == "running" else -1)
        labels = getattr(getattr(self, "status_bar_widget", None), "value_labels", {})
        if "inference" in labels:
            labels["inference"].setText(f"{int(rvc_inference_ms)} ms")
        if (
            getattr(self, "_dpdfnet_backend_status", "disabled") == "running"
            and hasattr(self, "dpdfnet_status_label")
        ):
            self.dpdfnet_status_label.setText("動作中")
            self.dpdfnet_processing_label.set_formatted_text("処理 {ms}ms", ms=int(dpdfnet_processing_ms))
            self.dpdfnet_delay_label.set_formatted_text("遅延 {ms}ms", ms=int(dpdfnet_delay_ms))
            self.dpdfnet_status_label.setToolTip(
                f"動作中 · 処理 {int(dpdfnet_processing_ms)}ms · 遅延 {int(dpdfnet_delay_ms)}ms")

    def _set_output_delay(self, delay_ms):
        known = int(delay_ms) >= 0
        if hasattr(self, "footer_delay_label"):
            if known:
                self.footer_delay_label.set_formatted_text("総遅延\n約{ms}ms", ms=int(delay_ms))
            else:
                self.footer_delay_label.setText("総遅延\n--")
                self.footer_io_delay_label.setText("入出力\n--")
        labels = getattr(getattr(self, "status_bar_widget", None), "value_labels", {})
        if "latency" in labels:
            labels["latency"].setText(f"~{int(delay_ms)} ms" if known else "--")

    def _on_latency_details(self, io_ms, total_ms):
        known = self._processing_state == "running" and io_ms >= 0 and total_ms >= 0
        if known:
            self.footer_io_delay_label.set_formatted_text("入出力\n約{ms}ms", ms=int(io_ms))
        self._set_output_delay(total_ms if known else -1)

    def on_start_clicked(self):
        if self._file_mode_active():
            return  # tray, hotkeys and auto start are realtime-only; the file mode has its own button
        print("[UI] start clicked", flush=True)
        controller = getattr(self, "backend_controller", None)
        request_id = controller.trace_start_request("ui") if controller is not None else None
        if controller is not None and (controller.is_running or controller.is_starting):
            controller.trace_start_event("ui_start_ignored", request_id,
                                         reason="already_running" if controller.is_running else "already_starting")
            controller.refresh_processing_status()
            return
        if controller is not None:
            controller.trace_start_event("ui_settings_sync_begin", request_id)
        try:
            self._sync_runtime_state()
            self._save_ui_state()
        except Exception as exc:
            if controller is not None:
                controller.trace_start_event("ui_start_failed", request_id, error=str(exc))
            raise
        if controller is not None:
            controller.trace_start_event("ui_settings_ready", request_id)
            controller.start(dict(self.runtime_state), request_id=request_id)
            controller.refresh_processing_status()
        else:
            self._on_processing_status_changed("error", "バックエンドを利用できません。", False)

    def on_stop_clicked(self):
        print("[UI] stop clicked", flush=True)
        self._turn_off_passthrough()
        controller = getattr(self, "backend_controller", None)
        if controller is not None:
            controller.stop()
            controller.refresh_processing_status()
            return
        self._on_processing_status_changed("idle", "", False)

    def on_save_preset_clicked(self):
        self.save_settings_button.reset_feedback()
        preset = self._selected_preset()
        if not preset:
            AppMessageDialog("入力が必要です", "先にプリセットを追加してください。", self).exec()
            return
        updated = deepcopy(self.presets)
        selected = next(item for item in updated if item.get("id") == self.selected_preset_id)
        if self._file_mode_active():
            key = 'text_settings' if getattr(self, '_text_mode', False) else 'file_settings'
            selected[key] = self._file_settings_snapshot()
        else:
            selected["settings"] = encode_settings(self._collect_runtime_state())
        selected["updated_at"] = self._timestamp()
        try:
            _atomic_write_json(PRESETS_PATH, updated)
        except (OSError, ValueError) as exc:
            AppMessageDialog("保存できませんでした", describe_error(exc), self).exec()
            return
        self.presets = updated
        self._set_edit_enabled(True)
        self.save_settings_button.show_saved()

    def _offline_transfer_values(self, preset):
        if preset["id"] == self.selected_preset_id:
            return self._file_settings_snapshot()["values"]
        values = self._resolved_file_settings(preset)
        if getattr(self, "_text_mode", False):
            for key in self.file_noise_checks:
                values.pop(key, None)
        return values

    def export_model_settings(self, path, model_id=None):
        preset = self._target_preset(model_id)
        if preset is None:
            return
        if self._file_mode_active():
            values = self._offline_transfer_values(preset)
            _atomic_write_json(Path(path), encode_offline_transfer(values, text=getattr(self, "_text_mode", False)))
            return
        state = (self._collect_runtime_state() if preset["id"] == self.selected_preset_id
                 else restore_settings(preset.get("settings"), self._model_settings_defaults))
        _atomic_write_json(Path(path), encode_transfer(state))

    def on_export_settings_clicked(self, model_id=None):
        path, _ = QFileDialog.getSaveFileName(self, tr("モデル設定をエクスポート"), "model-settings.json", "JSON (*.json)")
        if not path:
            return
        try:
            self.export_model_settings(path, model_id)
        except (OSError, ValueError) as exc:
            AppMessageDialog("保存できませんでした", tr(describe_error(exc)), self).exec()
            return
        self.statusBar().showMessage(tr("モデル設定をエクスポートしました"), 4000)

    def import_model_settings(self, path, model_id=None):
        preset = self._target_preset(model_id)
        if preset is None:
            return False
        with Path(path).open("rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("モデル設定ファイルが大きすぎます。")
        try:
            document = json.loads(raw.decode("utf-8-sig"))
        except (ValueError, RecursionError) as exc:
            raise ValueError("モデル設定ファイルの形式または値が正しくありません。") from exc
        if self._file_mode_active():
            saved = merge_offline_transfer(document, self._offline_transfer_values(preset), text=getattr(self, "_text_mode", False))
            return self._commit_import(preset, "text_settings" if getattr(self, "_text_mode", False) else "file_settings", saved)
        imported = decode_transfer(document, partial=True)["values"]
        # Keys missing from the file keep the model's current values.
        base = (snapshot(self._collect_runtime_state()) if preset["id"] == self.selected_preset_id
                else restore_settings(preset.get("settings"), self._model_settings_defaults))
        merged = deepcopy(base)
        for key, value in imported.items():
            if key == "parameters":
                merged.setdefault("parameters", {}).update(value)
            else:
                merged[key] = value
        if MODE_KEY not in imported and ({FADE_KEY, LOOKAHEAD_KEY} & imported.get('parameters', {}).keys()):
            merged.pop(MODE_KEY, None)
            merged[MODE_KEY] = read_fade_modes(merged)
        saved = encode_settings(merged)
        for row in self._model_slider_rows():
            value = imported.get("parameters", {}).get(row.title)
            if value is None:
                continue  # Not in the file: the current value is kept unchecked.
            if not row.minimum <= value <= row.maximum:
                raise ValueError("モデル設定の値が範囲外です。")
            steps = (value - row.minimum) / row.step
            if abs(steps - round(steps)) > 1e-6:
                raise ValueError("モデル設定の値が範囲外です。")
        return self._commit_import(preset, "settings", saved)

    def _commit_import(self, preset, key, saved):
        title = tr("モデル設定をインポート")
        if key != "settings":
            title += " · " + tr("Text to RVC" if key == "text_settings" else "ファイル変換")
        if not AppMessageDialog(title, "選択中のモデルの設定を置き換えて保存しますか？", self, confirm=True).exec():
            return False
        updated = deepcopy(self.presets)
        selected = next(item for item in updated if item.get("id") == preset["id"])
        selected[key] = saved
        selected["updated_at"] = self._timestamp()
        _atomic_write_json(PRESETS_PATH, updated)
        self.presets = updated
        if preset["id"] == self.selected_preset_id:
            self.on_restore_settings_clicked()
        self._set_edit_enabled(self._selected_preset() is not None)
        return True

    def on_import_settings_clicked(self, model_id=None):
        path, _ = QFileDialog.getOpenFileName(self, tr("モデル設定をインポート"), "", "JSON (*.json)")
        if not path:
            return
        try:
            imported = self.import_model_settings(path, model_id)
        except (OSError, ValueError, RecursionError) as exc:
            AppMessageDialog("モデル設定を読み込めませんでした", tr(describe_error(exc)), self).exec()
            return
        if imported:
            self.statusBar().showMessage(tr("モデル設定をインポートしました"), 4000)

    def on_reset_clicked(self):
        print("[UI] reset clicked")
        defaults = factory_parameters()
        previous = self._applying_model_settings
        self._applying_model_settings = True
        try:
            for row in self._model_slider_rows():
                row_name = row.title
                if row_name in defaults:
                    row.set_value(defaults[row_name])
            self.fade_controls.load(factory_settings())
        finally:
            self._applying_model_settings = previous
        self._sync_runtime_state()

    def _footer_player(self):
        frame = QFrame()
        frame.setObjectName("bottom_control_bar")
        footer_width = MAIN_CARD_W + MAIN_GRID_GAP + RIGHT_CARD_W
        footer_height = UiMetrics.bottom_bar_height
        frame.setFixedSize(footer_width, footer_height)
        frame.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.footer_frame = frame

        left_zone = QWidget(frame)
        self.footer_left_zone = left_zone
        left_zone.setFixedSize(236, 54)
        left_zone.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        left_zone.setGeometry(22, (footer_height - 54) // 2, 236, 54)
        left_layout = QHBoxLayout(left_zone)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(16)

        self.footer_avatar = avatar(54)
        self.footer_avatar.setObjectName("footer_model_avatar")
        left_layout.addWidget(self.footer_avatar, 0, Qt.AlignVCenter)

        text_box = QVBoxLayout()
        text_box.setContentsMargins(0, 0, 0, 0)
        text_box.setSpacing(0)
        self.footer_status_label = label("待機中", "Text")
        self.footer_model_label = label("", "FooterModelName")
        self.footer_model_label.setFixedHeight(18)
        self.footer_status_label.setFixedHeight(18)
        self.footer_model_label.setProperty("plainTextName", True)
        self.footer_model_label.setTextFormat(Qt.PlainText)
        text_box.addWidget(self.footer_model_label)
        text_box.addWidget(self.footer_status_label)
        text_box.addStretch(1)
        track_widget = QWidget()
        self.footer_track_widget = track_widget
        track_widget.setFixedWidth(158)
        track_widget.setFixedHeight(54)
        track_widget.setLayout(text_box)
        from settings_widgets import InlineErrorLabel
        self.processing_detail_label = InlineErrorLabel(track_widget)
        self.footer_notice_label = InlineErrorLabel(track_widget)
        for message in (self.processing_detail_label, self.footer_notice_label):
            message.setObjectName('SubText')
            message.setFixedHeight(18)
            message.setTextInteractionFlags(Qt.TextSelectableByMouse)
            message.hide()
        left_layout.addWidget(track_widget, 0, Qt.AlignVCenter)
        left_layout.addStretch(1)

        control_group = QWidget(frame)
        self.footer_control_group = control_group
        control_group.setObjectName("bottom_action_group")
        control_group.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        control_gap = 16
        control_group_width = AnimatedConvertButton.WIDTH + control_gap + AnimatedModeSwitch.WIDTH
        control_group_height = AnimatedConvertButton.HEIGHT
        control_group.setFixedSize(control_group_width, control_group_height)
        control_group_x = round((footer_width - control_group_width) / 2)
        control_group.setGeometry(control_group_x, (footer_height - control_group_height) // 2, control_group_width, control_group_height)

        self.footer_action_button = AnimatedConvertButton(control_group)
        self.footer_action_button.setGeometry(0, 0, AnimatedConvertButton.WIDTH, AnimatedConvertButton.HEIGHT)
        self.footer_action_button.toggled.connect(self._on_footer_convert_toggled)
        self.footer_route_group = QWidget(frame)
        self.footer_route_group.setFixedSize(AnimatedModeSwitch.WIDTH, 60)
        self.footer_mode_switch = OutputToggles("raw", self.footer_route_group)
        self.footer_mode_switch.setGeometry(0, 0, AnimatedModeSwitch.WIDTH, AnimatedModeSwitch.HEIGHT)
        for index, name in enumerate(("input", "output", "monitor")):
            slider = FooterGainSlider(self.footer_route_group)
            slider.setGeometry(index * 113, 42, 107, 18)
            slider.hide()
            slider.valueChanged.connect(lambda value, key=name: self._on_footer_gain_changed(key, value))
            setattr(self, "footer_" + name + "_volume_slider", slider)

        metrics_group = QWidget(frame)
        self.footer_metrics_group = metrics_group
        self._footer_blank_surfaces = (frame, left_zone, track_widget, control_group, metrics_group)
        metrics_group.setObjectName("FooterMetricsGroup")
        metrics_group.setFixedSize(372, 46)
        metrics_group.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        metrics_group.setGeometry(control_group_x + control_group_width + 64, (footer_height - 46) // 2, 396, 46)
        metrics_layout = QGridLayout(metrics_group)
        self.footer_metrics_layout = metrics_layout
        metrics_layout.setContentsMargins(0, 0, 0, 0)
        metrics_layout.setSpacing(16)
        self.footer_inference_label = label("推論\n0ms", "SubText")
        self.footer_inference_label.setToolTip(
            'RVC音声ブロック全体の処理時間です。ノイズゲート、入力・出力リサンプリング、HuBERT特徴抽出、Index検索、F0抽出、RVCモデル推論、出力ノイズ除去、音量バランス、SOLA整列、フェード・ボコーダー処理、CPU転送を含みます（有効な処理のみ）。\nAI入力ノイズ除去、音声の蓄積待ち、デバイスの入出力待ちは含みません。')
        self.footer_io_delay_label = label("入出力\n--", "SubText")
        self.footer_io_delay_label.setToolTip(
            "音声コールバックの入力取得時刻から出力予定時刻までの推定値。\n"
            "信号整列と入力ノイズ除去の固定遅延は総遅延に含まれます。推論に要する時間を含む値です。")
        self.footer_delay_label = label("総遅延\n--", "SubText")
        self.footer_delay_label.setToolTip(
            "入力取得からメイン出力までの推定遅延。音声コールバックの時刻と信号整列量を使用します。\n"
            "別のモニタ装置・OBS・スピーカーまでの実測値ではありません。\n"
            "出力オフ、時刻情報なし、音声の途切れ、停止時は -- を表示します。")
        for metric, width in ((self.footer_inference_label, 88),
                              (self.footer_io_delay_label, 124),
                              (self.footer_delay_label, 128)):
            metric.setFixedWidth(width)
            metric.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        metrics_layout.addWidget(self.footer_inference_label, 0, 0)
        metrics_layout.addWidget(self.footer_io_delay_label, 0, 1)
        metrics_layout.addWidget(self.footer_delay_label, 0, 2)
        # Text is a mode-switch surface too; avatars and audio controls are not.
        self._footer_blank_surfaces += (self.footer_model_label, self.footer_status_label,
                                       self.footer_inference_label, self.footer_io_delay_label,
                                       self.footer_delay_label)
        self._layout_footer(footer_width, "wide")
        return frame

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "content_scroll"):
            self.update_responsive_layout(self.width(), self.height())

    def closeEvent(self, event):
        self._shutting_down = True
        timer = getattr(self, '_cpu_recovery_timer', None)
        if timer is not None:
            timer.stop()
        dialog = getattr(self, '_recommendation_dialog', None)
        if dialog is not None and dialog.worker is not None:
            dialog.reject()
        mini = getattr(self, '_mini_window', None)
        if mini is not None:
            mini.hide()
        self.hotkeys.close()
        self._save_ui_state()
        # Drops the file being converted at the next inference segment (the user confirmed in
        # desktop_integration), then frees the models.
        self.shutdown_file_conversion()
        controller = getattr(self, "backend_controller", None)
        if controller is not None:
            controller.shutdown()
        super().closeEvent(event)

    def update_responsive_layout(self, width, height):
        del height
        # Keep one coherent four-column workspace; only its surrounding margins
        # grow. A small work area scrolls instead of breaking the model toolbar.
        breakpoint = "wide"
        outer = UiMetrics.margin_outer_wide
        gap = UiMetrics.card_gap
        wrapper_w = UiMetrics.max_content_width
        right_w = UiMetrics.side_card_width_wide
        left_w = wrapper_w - outer * 2 - gap - right_w
        footer_w = min(wrapper_w - outer * 2, max(600, width - outer * 2))
        self.current_breakpoint = breakpoint
        self.content_wrapper.setFixedWidth(wrapper_w)
        self.content_wrapper.setMaximumWidth(UiMetrics.max_content_width)
        self.cards_grid.setContentsMargins(outer, 0, outer, 0)
        self.cards_grid.setHorizontalSpacing(UiMetrics.card_gap if breakpoint != "narrow" else 0)
        self.cards_grid.setVerticalSpacing(UiMetrics.card_gap)
        self._relayout_cards(breakpoint)
        self._set_card_sizes(left_w, right_w)
        self._update_model_grid_for_breakpoint(breakpoint, left_w)
        self._update_audio_width(right_w, breakpoint)
        self._update_slider_widths(left_w, right_w, breakpoint)
        self._layout_footer(footer_w, breakpoint)

    def _mode_cards(self):
        """(device/files, general, performance) cards of the current mode."""
        if getattr(self, '_text_mode', False):
            return self.text_card_frame, self.file_general_frame, None
        if self._file_mode_active():
            return self.file_card_frame, self.file_general_frame, None
        return self.audio_card_frame, self.general_card_frame, self.performance_card_frame

    def _relayout_cards(self, breakpoint):
        widgets = [self.preset_column, self.audio_card_frame, self.general_card_frame, self.performance_card_frame]
        widgets += [frame for frame in (getattr(self, "file_card_frame", None), getattr(self, "file_general_frame", None),
                                        getattr(self, "file_performance_frame", None),
                                        getattr(self, "text_card_frame", None)) if frame is not None]
        for item in widgets:
            self.cards_grid.removeWidget(item)
        for row in range(4):
            self.cards_grid.setRowMinimumHeight(row, 0)
        side, general, performance = self._mode_cards()
        if breakpoint == "narrow":
            self.cards_grid.addWidget(self.preset_column, 0, 0, Qt.AlignTop)
            self.cards_grid.addWidget(side, 1, 0, Qt.AlignTop)
            self.cards_grid.addWidget(general, 2, 0, Qt.AlignTop)
            if performance is not None:
                self.cards_grid.addWidget(performance, 3, 0, Qt.AlignTop)
        else:
            if performance is None:
                self.cards_grid.addWidget(self.preset_column, 0, 0, Qt.AlignTop)
                self.cards_grid.addWidget(side, 0, 1, 2, 1, Qt.AlignTop)
                self.cards_grid.addWidget(general, 1, 0, Qt.AlignTop)
            elif self.fade_controls.integrated:
                self.cards_grid.addWidget(self.preset_column, 0, 0, Qt.AlignTop)
                self.cards_grid.addWidget(side, 0, 1, Qt.AlignTop)
                self.cards_grid.addWidget(general, 1, 0, Qt.AlignTop)
                self.cards_grid.addWidget(performance, 1, 1, Qt.AlignTop)
            else:
                # Split the top row so Performance starts one control row earlier.
                self.cards_grid.setRowMinimumHeight(1, PERFORMANCE_LIFT - MAIN_GRID_GAP)
                self.cards_grid.addWidget(self.preset_column, 0, 0, 2, 1, Qt.AlignTop)
                self.cards_grid.addWidget(side, 0, 1, Qt.AlignTop)
                self.cards_grid.addWidget(general, 2, 0, Qt.AlignTop)
                self.cards_grid.addWidget(performance, 1, 1, 2, 1, Qt.AlignTop)
        for column in range(2):
            self.cards_grid.setColumnStretch(column, 0)

    def _set_card_sizes(self, left_w, right_w):
        lift = 0 if self.fade_controls.integrated else PERFORMANCE_LIFT
        self.preset_column.setFixedSize(left_w, PRESET_COLUMN_H)
        self.audio_combo_grid.setFixedHeight(self.audio_combo_grid.sizeHint().height())
        self.audio_card_frame.setFixedSize(right_w, PRESET_COLUMN_H - lift)
        self.general_card_frame.setFixedSize(left_w, MAIN_CARD_H)
        self.performance_card_frame.setFixedSize(right_w, MAIN_CARD_H + lift)
        if getattr(self, "file_card_frame", None) is not None:
            self.file_card_frame.setFixedSize(right_w, PRESET_COLUMN_H + MAIN_GRID_GAP + MAIN_CARD_H - 24)
            # File actions share the model actions' baseline; spare space stays
            # below format controls so the destination retains its bottom anchor.
            self.preset_column.layout().activate()
            self.file_card_frame.layout().activate()
            action_top = self.preset_footer_buttons.y()
            list_top = self.file_list.y()
            self.file_list.setFixedHeight(max(140, action_top - list_top - 16))
            self.file_general_frame.setFixedSize(left_w, MAIN_CARD_H - 24)
            if hasattr(self, 'text_card_frame'):
                self.text_card_frame.setFixedSize(self.file_card_frame.size())
                self.text_card_frame.align_editor(self.preset_footer_buttons.geometry().bottom() + 1,
                                                  PRESET_COLUMN_H + MAIN_GRID_GAP)
            for row in self.file_general_frame.findChildren(LinkedSliderRow):
                row.set_available_width(max(320, min(500, left_w - 52)), 126)
            header = self.file_general_frame.layout().itemAt(0).layout()
            header.setContentsMargins(0, 0, max(0, self.file_general_frame.contentsRect().width()
                                                - 52 - row.row_total_width), 0)

    def _update_model_grid_for_breakpoint(self, breakpoint, card_width):
        inner_w = max(1, card_width - 44)
        if breakpoint == "wide":
            columns = UiMetrics.model_columns_wide
            gap = 18
        elif breakpoint == "compact":
            columns = UiMetrics.model_columns_compact
            gap = 18
        else:
            columns = 4 if inner_w >= 535 else 3
            gap = 18
        grid_w = columns * PresetCard.CARD_WIDTH + max(0, columns - 1) * gap
        scroll_w = min(inner_w, grid_w + 16 + 5)
        changed = (
            columns != self.preset_columns
            or gap != self.preset_grid_h_gap
            or scroll_w != self.preset_scroll_w
        )
        self.preset_columns = columns
        self.preset_grid_h_gap = gap
        self.preset_grid_margin_x = 0
        self.preset_scroll_w = scroll_w
        self.preset_footer_buttons.setFixedWidth(scroll_w)
        if hasattr(self, "preset_header"):
            self.preset_header.setFixedWidth(scroll_w)
            # One footer slot: four equal buttons with three 8 px gaps.
            self.passthrough_button.setFixedWidth(round((scroll_w - 3 * 8) / 4))
        if changed and hasattr(self, "preset_layout"):
            self.refresh_preset_area()
        elif hasattr(self, "preset_scroll"):
            self.preset_scroll.setFixedSize(self.preset_scroll_w, PRESET_SCROLL_H)

    def _update_audio_width(self, card_width, breakpoint):
        label_column_width = 72
        combo_gap = 16
        inner_width = max(1, card_width - 52)
        combo_width = max(220, min(430, inner_width) - label_column_width - combo_gap)
        for combo in getattr(self, "audio_combos", []):
            if combo is self.audio_host_combo:
                title = self.audio_header.layout().itemAt(0).widget()
                header_width = label_column_width + combo_gap + combo_width
                text_width = max((combo.fontMetrics().horizontalAdvance(combo.itemText(i))
                                  for i in range(combo.count())), default=0)
                option = QStyleOptionComboBox()
                combo.initStyleOption(option)
                text_rect = combo.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, combo)
                padding = combo.width() - text_rect.width()
                preferred = max(100, text_width + padding + 2)
                space = header_width - self.refresh_devices_button.width() - 24
                full = "オーディオデバイス"
                caption = full if title.fontMetrics().horizontalAdvance(tr(full)) + preferred <= space else "オーディオ"
                if title.text() != tr(caption):
                    title.setText(caption)
                combo.setFixedWidth(min(max(100, space - title.sizeHint().width()), preferred))
                continue
            combo.setFixedWidth(combo_width)
            combo.setMinimumWidth(combo_width)
            combo.setMaximumWidth(combo_width)
            combo.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        if hasattr(self, "audio_combo_grid"):
            self.audio_combo_grid.setFixedWidth(label_column_width + combo_gap + combo_width)
        if hasattr(self, "sample_rate_source_widget"):
            self.sample_rate_source_widget.setFixedWidth(combo_width)
        if hasattr(self, "audio_header"):
            self.audio_header.setFixedWidth(label_column_width + combo_gap + combo_width)
        if hasattr(self, "audio_noise_controls"):
            self.audio_noise_controls.setFixedWidth(label_column_width + combo_gap + combo_width)
        self._audio_row_width = label_column_width + combo_gap + combo_width
        self._align_slider_columns()
        if hasattr(self, "audio_grid_layout"):
            self.audio_grid_layout.setColumnMinimumWidth(1, combo_width)

    def _update_slider_widths(self, left_w, right_w, breakpoint):
        del breakpoint
        general_width = max(320, min(500, left_w - 52))
        performance_width = max(320, min(430, right_w - 52))
        general_rows = self.general_card_frame.findChildren(LinkedSliderRow)
        for row in general_rows:
            row.set_available_width(general_width, 126)
        header = self.general_card_frame.layout().itemAt(0).layout()
        row = general_rows[0]
        value_right = row.row_total_width - row.unit_label.width() - (row.GAP_VALUE_UNIT if row.unit_label.width() else 0)
        header.setContentsMargins(0, 0, max(0, self.general_card_frame.contentsRect().width() - 52 - value_right), 0)
        combo = self.algorithm_combo
        option = QStyleOptionComboBox()
        combo.initStyleOption(option)
        text_rect = combo.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, combo)
        text_width = max(combo.fontMetrics().horizontalAdvance(combo.itemText(i)) for i in range(combo.count()))
        combo.setFixedWidth(text_width + combo.width() - text_rect.width() + 2)
        self._performance_row_width = performance_width
        self._align_slider_columns()

    def _align_slider_columns(self):
        """Keep mute-button clearance; let plain rows fill the available width."""
        audio_rows = self._global_slider_rows()
        performance = getattr(self, "performance_card_frame", None)
        performance_rows = performance.findChildren(LinkedSliderRow) if performance is not None else []
        audio_width = getattr(self, "_audio_row_width", None)
        performance_width = getattr(self, "_performance_row_width", None)
        if audio_width is None:
            return
        self.audio_grid_layout.activate()
        field_left = self.audio_input_combo.x()
        row_left = self.input_volume_row.x()
        mute_left = max(88, field_left - row_left)
        glyph_end = mute_left + MuteButton.GLYPH_LEFT + MuteButton.GLYPH_WIDTH
        value_left = audio_width - LinkedSliderRow.VALUE_WIDTH
        start = max(mute_left + MuteButton.WIDTH, round((glyph_end + value_left - SLIDER_WIDTH) / 2))
        value_gap = LinkedSliderRow.GAP_SLIDER_VALUE
        if audio_width is not None:
            for row in audio_rows:
                row.MAX_SLIDER_WIDTH = audio_width
                row.label_gap.layout().setContentsMargins(mute_left - 72, 0, 0, 0)
                row.set_available_width(audio_width, label_width=72, gap_width=start - 72,
                                        value_gap_width=value_gap)
        performance_rows = [row for row in performance_rows if not row.isHidden()]
        gate = self.noise_gate_row
        titled = [gate] + performance_rows
        # At minimum, the knob's outer edge is the slider widget's left edge.
        track_left = self.audio_input_combo.mapTo(self, QPoint()).x()
        slider_left = track_left - gate.mapTo(self, QPoint()).x()
        advance = lambda row: row.title_label.fontMetrics().horizontalAdvance(row.title_label.text())
        label_width = min(max(72, *(advance(row) for row in titled)), max(1, slider_left - 4))
        # サンプリング長さ stays on one line, so it is never capped (the gap to the slider
        # shrinks instead; the slider itself keeps its start at the device fields).
        one_line = [advance(row) for row in titled if row.title == 'サンプリング長さ']
        if one_line:
            label_width = min(max(label_width, *one_line), max(1, slider_left))
        gap = LinkedSliderRow.GAP_SLIDER_VALUE
        left_gap = slider_left - label_width
        for row in titled:
            row.title_label.setWordWrap(row.title != 'サンプリング長さ')
            row.title_label.setFixedHeight(LinkedSliderRow.ROW_HEIGHT)
        for item in (self.dpdfnet_status_label, self.dpdfnet_processing_label, self.dpdfnet_delay_label):
            item.setFont(self.dpdfnet_toggle.font())
        waiting_width = self.dpdfnet_status_label.fontMetrics().horizontalAdvance(tr('待機中'))
        self.dpdfnet_status_label.setContentsMargins(0, 0, max(0, (LinkedSliderRow.VALUE_WIDTH - waiting_width) // 2), 0)
        # Finish the gate's right gap first, then use its resulting left edge.
        gate.MAX_SLIDER_WIDTH = audio_width
        gate.set_available_width(audio_width, label_width=label_width,
                                 gap_width=left_gap, value_gap_width=gap)
        gate.layout().activate()
        gate_left = gate.slider.mapTo(self, QPoint()).x()
        for row in performance_rows:
            width = performance_width
            if width is None:
                continue
            left_gap = gate_left - row.mapTo(self, QPoint()).x() - label_width
            row.MAX_SLIDER_WIDTH = width
            row.set_available_width(width, label_width=label_width, gap_width=left_gap, value_gap_width=gap)
        if hasattr(self, 'performance_checks'):
            fade_row = next(row for row in performance_rows if row.title == FADE_KEY)
            marker_left = fade_row.title_label.mapTo(self, QPoint()).x() - self.performance_checks.mapTo(self, QPoint()).x()
            checks = self.performance_checks.layout()
            checks.setContentsMargins(max(0, marker_left), 0, 0, 0)
            checks.setSpacing(10)

    def _layout_footer(self, footer_width, breakpoint):
        if not hasattr(self, "footer_frame"):
            return
        control_width = AnimatedConvertButton.WIDTH + 16 + AnimatedModeSwitch.WIDTH
        control_x = (footer_width - control_width) // 2
        margin, gap = 24, 16
        side_width = max(80, control_x - margin - gap)
        # On short desktops the normal minimum width is relaxed. Keep the
        # status and metrics on a separate row above the controls in that case.
        compact = footer_width < 930
        height = 112 if compact else UiMetrics.bottom_bar_height
        control_y = height - AnimatedConvertButton.HEIGHT - 5 if compact else (height - AnimatedConvertButton.HEIGHT) // 2
        status_y = 5 if compact else (height - 54) // 2
        if compact:
            side_width = footer_width - 2 * margin - gap - 244
        self.footer_frame.setFixedSize(footer_width, height)
        self.footer_control_group.setFixedSize(control_width, AnimatedConvertButton.HEIGHT)
        self.footer_control_group.move(control_x, control_y)
        # The route buttons no longer carry gain controls.
        self.footer_route_group.move(control_x + AnimatedConvertButton.WIDTH + 16, control_y if compact else 0)
        route_y = self.footer_route_group.y()
        button_top = control_y - route_y
        self.footer_mode_switch.move(0, button_top)
        slider_center = (button_top + self.footer_mode_switch.height() + height) / 2
        self.footer_route_group.setFixedHeight(height - route_y)
        for name in ("output", "monitor"):
            slider = getattr(self, "footer_" + name + "_volume_slider")
            slider.collapse_editor()
            slider.move(slider.x(), round(slider_center - route_y - slider.height() / 2))
        self.footer_route_group.setVisible(not self._file_mode_active())
        self._sync_footer_gains()
        self.footer_left_zone.show()
        self.footer_left_zone.setFixedSize(side_width, 54)
        self.footer_left_zone.move(margin, status_y)
        self.footer_avatar.show()
        self.footer_track_widget.setFixedWidth(max(20, side_width - 70))
        for message in (self.processing_detail_label, self.footer_notice_label):
            message.setGeometry(0, 36, self.footer_track_widget.width(), 18)
        metrics = (self.footer_inference_label, self.footer_io_delay_label, self.footer_delay_label)
        grid = self.footer_metrics_layout
        while grid.count():
            grid.takeAt(0)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(0)
        width = min(244, side_width)
        self.footer_metrics_group.setFixedSize(width, 46)
        widths = [(width - 8) // 3] * 3
        widths[2] = width - 8 - widths[0] - widths[1]
        for column, (item, item_width) in enumerate(zip(metrics, widths)):
            item.setFixedSize(item_width, 46)
            grid.addWidget(item, 0, column)
        right_start = control_x + control_width
        metrics_x = footer_width - margin - width if compact else right_start + (footer_width - right_start - width) // 2
        self.footer_metrics_group.move(metrics_x, status_y + 4)
        self._update_footer_route()
        self._layout_file_footer()
        self.footer_frame.updateGeometry()

    def _on_footer_convert_toggled(self, checked):
        if self._footer_check_guard:
            return
        if checked:
            self.on_start_clicked()
        else:
            self.on_stop_clicked()

    def _bottom_settings_row(self):
        frame = QFrame()
        frame.setObjectName("settings_row")
        frame.setFixedHeight(BOTTOM_ROW_H)
        frame.setMaximumHeight(BOTTOM_ROW_H)
        frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        layout.addWidget(self._audio_card(), 1)
        layout.addWidget(self._general_card(), 1)
        layout.addWidget(self._performance_card(), 1)
        return frame

    def _audio_card(self):
        frame = card("Card", fixed_height=PRESET_COLUMN_H)
        frame.setFixedWidth(RIGHT_CARD_W)
        frame.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        frame.setProperty("settingsCard", "audio")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(26, 18, 26, 14)
        layout.setSpacing(8)
        self.audio_header = QWidget()
        header = QHBoxLayout(self.audio_header)
        header.setContentsMargins(0, 0, 0, 0)
        header.addWidget(label("オーディオデバイス", "SectionTitle"))
        self.refresh_devices_button = RefreshButton()
        self.refresh_devices_button.setObjectName("refresh_audio")
        self.refresh_devices_button.setStyleSheet(f"""
            QPushButton {{ color: {PRIMARY}; background: transparent; border: none; border-radius: 7px; padding: 0; font-size: 24px; font-weight: 700; }}
            QPushButton:hover {{ background: {FIELD}; }}
            QPushButton:pressed {{ background: {BORDER}; }}
            QPushButton:disabled {{ color: {TEXT_MUTED}; }}
        """)
        self.refresh_devices_button.setToolTip("オーディオを初期化してデバイスを再検索します。変換中なら再開します。他のアプリの音声も一時的に途切れる場合があります。")
        self.refresh_devices_button.setProperty("i18n_accessibleName", "オーディオデバイスを更新")
        self.refresh_devices_button.setAccessibleName(tr("オーディオデバイスを更新"))
        self.refresh_devices_button.clicked.connect(self.on_refresh_audio_devices)
        header.addWidget(self.refresh_devices_button)
        header.addStretch(1)
        layout.addWidget(self.audio_header, 0, Qt.AlignLeft)
        label_column_width = 72
        audio_combo_width = 280
        combo_column_gap = 16
        audio_grid_tail_width = 0
        grid_widget = QWidget()
        grid_widget.setObjectName("audio_combo_grid")
        self.audio_combo_grid = grid_widget
        grid_widget.setFixedWidth(label_column_width + combo_column_gap + audio_combo_width + audio_grid_tail_width)
        grid_widget.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        grid = QGridLayout(grid_widget)
        self.audio_grid_layout = grid
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(combo_column_gap)
        grid.setVerticalSpacing(17)
        host_api_items, audio_devices = self._load_audio_device_data()
        self.audio_host_apis = host_api_items
        self.audio_devices = audio_devices
        audio_popup_width = 360
        self.audio_host_combo = combo_box([item["name"] for item in host_api_items], audio_combo_width, audio_popup_width)
        self.audio_host_combo.setProperty('matchPopupWidth', True)
        for item_index, item in enumerate(host_api_items):
            self.audio_host_combo.setItemData(item_index, item.get("index"))
        self.audio_input_combo = combo_box([], audio_combo_width, audio_popup_width)
        self.audio_output_combo = combo_box([], audio_combo_width, audio_popup_width)
        self.audio_input_combo.setToolTip('変換するマイク入力を選びます。')
        self.audio_output_combo.setToolTip('変換した音声の出力先です。他のアプリへ送る場合は仮想ケーブルを選びます。')
        self.audio_combos = [self.audio_host_combo, self.audio_input_combo, self.audio_output_combo]
        self.audio_host_combo.setObjectName("audio_combo_device")
        self.audio_input_combo.setObjectName("audio_combo_input")
        self.audio_output_combo.setObjectName("audio_combo_output")
        for combo in (self.audio_host_combo, self.audio_input_combo, self.audio_output_combo):
            combo.setFixedWidth(audio_combo_width)
            combo.setMinimumWidth(audio_combo_width)
            combo.setMaximumWidth(audio_combo_width)
            combo.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.audio_host_combo.currentIndexChanged.connect(self._refresh_audio_device_combos)
        self._host_text_before = self._host_text_now = self.audio_host_combo.currentText()
        self.audio_host_combo.currentIndexChanged.connect(self._remember_host_change)
        self.audio_host_combo.activated.connect(self._on_audio_host_activated)
        self.audio_input_combo.currentIndexChanged.connect(
            lambda _index: self._sync_sample_rate_mode_for_host()
        )
        driver_label = label("ドライバー", "SubText")
        driver_label.setToolTip(
            "音声の入出力方式です。ASIOは遅延が最も短い反面、多くの場合1つのアプリでしか使えず、"
            "サンプリングレートもドライバー側で固定されます。WASAPIはWindows標準の方式で、"
            "他のアプリと同時に使えます。MME・DirectSoundは互換性が高い代わりに遅延が長めです。")
        driver_label.setParent(grid_widget)
        driver_label.hide()
        self.audio_host_combo.setToolTip(driver_label.toolTip())
        self.audio_host_combo.setProperty("i18n_accessibleName", "ドライバー")
        self.audio_host_combo.setAccessibleName(tr("ドライバー"))
        self.audio_host_combo.setFixedSize(180, 28)
        self.audio_host_combo.setStyleSheet('QComboBox { padding-right: 4px; }')
        header.addWidget(self.audio_host_combo)
        grid.addWidget(label("入力", "SubText"), 0, 0, Qt.AlignLeft | Qt.AlignVCenter)
        grid.addWidget(self.audio_input_combo, 0, 1, 1, 1, Qt.AlignLeft | Qt.AlignVCenter)
        # Temporary gain controls (dB, global; not part of model settings).
        self.input_mute_button = self._make_mute_button()
        self.input_volume_row = LinkedSliderRow(
            "入力音量", "int", -30, 30, 1, 0,
            available_width=label_column_width + 16 + audio_combo_width, label_width=72,
            leading=self.input_mute_button, leading_pad=MUTE_LEADING_PAD,
        )
        self.input_volume_spin = self.input_volume_row.value_box
        self.input_volume_row.setToolTip('変換前の入力音量です。大きすぎると音が割れる場合があります。')
        self.input_volume_spin.setSuffix(" dB")
        self.input_volume_row.setParent(frame)
        self.input_volume_row.hide()
        gate = next(row for row in GENERAL_PARAMETER_ROWS if row[0] == "ノイズゲート")
        self.noise_gate_row = slider_row(*gate, available_width=label_column_width + 16 + audio_combo_width, label_width=72)
        if gate[0] in PARAMETER_TOOLTIPS:
            self.noise_gate_row.title_label.setToolTip(PARAMETER_TOOLTIPS[gate[0]])
            self.noise_gate_row.setToolTip(PARAMETER_TOOLTIPS[gate[0]])
        grid.addWidget(self.noise_gate_row, 4, 0, 1, 2)
        output_heading = QWidget()
        output_heading_layout = QHBoxLayout(output_heading)
        output_heading_layout.setContentsMargins(0, 0, 0, 0)
        output_heading_layout.setSpacing(5)
        output_heading_layout.addWidget(label("出力", "SubText"))
        self.sample_rate_warning = label('', 'SubText')
        self.sample_rate_warning.setFixedSize(16, 16)
        self.sample_rate_warning.setPixmap(self.style().standardIcon(QStyle.SP_MessageBoxWarning).pixmap(16, 16))
        self.sample_rate_warning.hide()
        output_heading_layout.addWidget(self.sample_rate_warning)
        output_heading_layout.addStretch(1)
        grid.addWidget(output_heading, 2, 0, Qt.AlignLeft | Qt.AlignVCenter)
        grid.addWidget(self.audio_output_combo, 2, 1, 1, 1, Qt.AlignLeft | Qt.AlignVCenter)
        self.output_mute_button = self._make_mute_button()
        self.output_volume_row = LinkedSliderRow(
            "出力音量", "int", -30, 30, 1, 0,
            available_width=label_column_width + 16 + audio_combo_width, label_width=72,
            leading=self.output_mute_button, leading_pad=MUTE_LEADING_PAD,
        )
        self.output_volume_spin = self.output_volume_row.value_box
        self.output_volume_spin.setSuffix(" dB")
        # Shared gain/mute state for restore and mini mode; no duplicate visible control.
        self.output_volume_row.setParent(frame)
        self.output_volume_row.hide()
        self.sample_rate_combo = combo_box(["40000 Hz", "44100 Hz", "48000 Hz"], audio_combo_width, audio_popup_width)
        self.sample_rate_combo.setObjectName("audio_combo_rate")
        self.audio_combos.append(self.sample_rate_combo)
        self.sample_rate_combo.setCurrentText("48000 Hz")
        self.sample_rate_combo.setFixedWidth(audio_combo_width)
        self.sample_rate_combo.setMinimumWidth(audio_combo_width)
        self.sample_rate_combo.setMaximumWidth(audio_combo_width)
        self.sample_rate_combo.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        # Keep the legacy numeric rate as runtime state; only the source is user-selectable.
        self.sample_rate_combo.setParent(grid_widget)
        self.sample_rate_combo.hide()
        self.audio_monitor_combo = combo_box([], audio_combo_width, audio_popup_width)
        self.audio_monitor_combo.setObjectName("audio_combo_monitor")
        self.audio_monitor_combo.setToolTip("ヘッドホンを使用してください。スピーカーやループバック入力はハウリングの原因になります。")
        self.audio_combos.append(self.audio_monitor_combo)
        self.refresh_monitor_devices()
        grid.addWidget(label("モニタ", "SubText"), 3, 0)
        grid.addWidget(self.audio_monitor_combo, 3, 1, 1, 1, Qt.AlignLeft | Qt.AlignVCenter)
        self.monitor_mute_button = self._make_mute_button()
        self.monitor_volume_row = LinkedSliderRow(
            "モニタ音量", "int", MONITOR_DB_RANGE[0], MONITOR_DB_RANGE[1], 1, 0,
            available_width=label_column_width + 16 + audio_combo_width, label_width=72,
            leading=self.monitor_mute_button, leading_pad=MUTE_LEADING_PAD,
        )
        self.monitor_volume_spin = self.monitor_volume_row.value_box
        self.monitor_volume_spin.setSuffix(" dB")
        self.monitor_volume_row.setParent(frame)
        self.monitor_volume_row.hide()
        from click_volume import attach_device_volume
        self.device_volume_buttons = {
            key: attach_device_volume(self, getattr(self, 'audio_' + key + '_combo'), key)
            for key in ('input', 'output', 'monitor')
        }
        grid.addWidget(self._audio_noise_controls(), 5, 0, 1, 2)
        grid.setColumnMinimumWidth(0, label_column_width)
        grid.setColumnMinimumWidth(1, audio_combo_width)
        grid.setColumnMinimumWidth(2, 0)
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 0)
        grid.setColumnStretch(2, 1)
        self._refresh_audio_device_combos()
        layout.addWidget(grid_widget, 0, Qt.AlignLeft)
        self.wasapi_exclusive_check = round_checkbox("WASAPI排他", False)
        self.wasapi_exclusive_check.setParent(frame)
        self.wasapi_exclusive_check.hide()
        sample_mode_group = QButtonGroup(frame)
        sample_mode_group.setExclusive(True)
        model_rate_radio = radio("モデルに合わせる", True)
        device_rate_radio = radio("デバイスに合わせる", False)
        sample_mode_group.addButton(model_rate_radio)
        sample_mode_group.addButton(device_rate_radio)
        frame.sample_mode_group = sample_mode_group
        self.sample_mode_group = sample_mode_group
        self.sample_model_rate_radio = model_rate_radio
        self.sample_device_rate_radio = device_rate_radio
        self.sample_rate_source_widget = QWidget(frame)
        self.sample_rate_source_widget.setFixedHeight(26)
        rate_row = QGridLayout(self.sample_rate_source_widget)
        rate_row.setContentsMargins(0, 0, 0, 0)
        rate_row.setSpacing(0)
        for column, choice in enumerate((model_rate_radio, device_rate_radio)):
            choice.setFixedHeight(24)
            rate_row.addWidget(choice, 0, column, Qt.AlignLeft | Qt.AlignVCenter)
            rate_row.setColumnStretch(column, 1)
        # Preserve the existing runtime bindings; edit the source in Settings > Audio.
        self.sample_rate_source_widget.hide()
        self._sync_sample_rate_mode_for_host()
        layout.addStretch(1)
        return frame

    def _load_audio_device_data(self):
        fallback_host_apis = [
            {"name": "MME", "index": None},
            {"name": "Windows DirectSound", "index": None},
            {"name": "Windows WASAPI", "index": None},
            {"name": "ASIO", "index": None},
        ]
        try:
            import sounddevice as sd

            host_apis = sd.query_hostapis()
            devices = sd.query_devices()
        except Exception as exc:
            self.audio_device_error = str(exc)
            return fallback_host_apis, []

        host_api_items = []
        for index, host_api in enumerate(host_apis):
            name = str(host_api.get("name") or f"Host API {index}")
            host_api_items.append({"name": name, "index": index})
        if not host_api_items:
            host_api_items = fallback_host_apis
        device_items = []
        for index, device in enumerate(devices):
            item = dict(device)
            item["index"] = index
            device_items.append(item)
        return host_api_items, device_items

    def _device_items_for_host(self, host_api_index, direction):
        channel_key = "max_input_channels" if direction == "input" else "max_output_channels"
        items = []
        name_counts = {}
        candidates = []
        for device in getattr(self, "audio_devices", []):
            try:
                if host_api_index is None or device.get("hostapi") != host_api_index:
                    continue
                if int(device.get(channel_key, 0)) <= 0:
                    continue
                name = str(device.get("name") or "").strip()
                if not name:
                    continue
                candidates.append(device)
                name_counts[name] = name_counts.get(name, 0) + 1
            except Exception:
                continue
        for device in candidates:
            name = str(device.get("name") or "").strip()
            index = int(device.get("index"))
            display = f"{name} [#{index}]" if name_counts.get(name, 0) > 1 else name
            items.append({"display": display, "name": name, "index": index,
                          "hostapi_name": self.audio_host_combo.currentText()})
        if items:
            return items
        missing = "入力デバイスが見つかりません" if direction == "input" else "出力デバイスが見つかりません"
        return [{"display": tr(missing), "name": "", "index": None}]

    def _refresh_audio_device_combos(self):
        if not hasattr(self, "audio_host_combo"):
            return
        host_api_index = self.audio_host_combo.currentData()
        host_name = self.audio_host_combo.currentText()

        previous_input = self._combo_device_data(self.audio_input_combo)
        previous_output = self._combo_device_data(self.audio_output_combo)
        desired_input = getattr(self, "_pending_audio_input", "") or previous_input.get("name")
        desired_output = getattr(self, "_pending_audio_output", "") or previous_output.get("name")
        desired_input_index = (getattr(self, "_pending_audio_input_index", None)
                               if getattr(self, "_pending_audio_input", "") else previous_input.get("index"))
        desired_output_index = (getattr(self, "_pending_audio_output_index", None)
                                if getattr(self, "_pending_audio_output", "") else previous_output.get("index"))
        input_items = self._device_items_for_host(host_api_index, "input")
        output_items = self._device_items_for_host(host_api_index, "output")
        self.audio_input_combo.blockSignals(True)
        self.audio_output_combo.blockSignals(True)
        self.audio_input_combo.clear()
        self.audio_output_combo.clear()
        for item in input_items:
            self.audio_input_combo.addItem(item["display"], item)
        for item in output_items:
            self.audio_output_combo.addItem(item["display"], item)
        self._set_combo_device_if_present(self.audio_input_combo, desired_input_index, desired_input, host_name)
        self._set_combo_device_if_present(self.audio_output_combo, desired_output_index, desired_output, host_name)
        self.audio_input_combo.blockSignals(False)
        self.audio_output_combo.blockSignals(False)
        self._populate_monitor_devices()
        self._sync_sample_rate_mode_for_host()
        if hasattr(self, "footer_model_label"):
            self._sync_runtime_state()
    def _general_card(self):
        frame = card("Card", fixed_height=MAIN_CARD_H)
        frame.setFixedWidth(MAIN_CARD_W)
        frame.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        frame.setProperty("settingsCard", "general")
        content_width = 443
        frame.setProperty("sliderContentWidth", content_width)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(26, 18, 26, 14)
        layout.setSpacing(6)
        header = QHBoxLayout()
        header.addWidget(label("一般設定", "SectionTitle"))
        header.addStretch(1)
        self.algorithm_combo = combo_box(["rmvpe", "pm", "harvest", "crepe", "fcpe"], 120)
        self.algorithm_combo.setFixedHeight(28)
        self.algorithm_combo.setStyleSheet('QComboBox { padding-right: 4px; }')
        self.algorithm_combo.setToolTip(ALGORITHM_TOOLTIP)
        self.algorithm_combo.setAccessibleName(tr("アルゴリズム"))
        header.addWidget(self.algorithm_combo)
        layout.addLayout(header)
        for row in GENERAL_PARAMETER_ROWS:
            if row[0] == "ノイズゲート":
                continue
            item = slider_row(*row, available_width=content_width)
            if row[0] in PARAMETER_TOOLTIPS:
                item.title_label.setToolTip(PARAMETER_TOOLTIPS[row[0]])
                item.setToolTip(PARAMETER_TOOLTIPS[row[0]])
            layout.addWidget(item, 0, Qt.AlignLeft)
        algo_widget = QWidget(frame)
        algo_widget.setFixedHeight(28)
        algo = QHBoxLayout(algo_widget)
        algo.setContentsMargins(0, 0, 0, 0)
        algo.setSpacing(14)
        algo_label = label("アルゴリズム", "SubText")
        algo_label.setFixedWidth(112)
        algo.addWidget(algo_label, 0, Qt.AlignVCenter)
        algorithm_group = QButtonGroup(frame)
        algorithm_group.setExclusive(True)
        self.algorithm_group = algorithm_group
        self.algorithm_radios = {}
        for name in ["rmvpe", "pm", "harvest", "crepe", "fcpe"]:
            item = radio(name, name == "rmvpe")
            algorithm_group.addButton(item)
            self.algorithm_radios[name] = item
            algo.addWidget(item, 0, Qt.AlignVCenter)
        algo.addStretch(1)
        frame.algorithm_group = algorithm_group
        algo_widget.hide()
        self.algorithm_combo.currentIndexChanged.connect(self._on_algorithm_combo_changed)
        algorithm_group.buttonToggled.connect(self._sync_algorithm_combo)
        layout.addStretch(1)
        return frame

    def _performance_card(self):
        frame = card("Card", fixed_height=MAIN_CARD_H + PERFORMANCE_LIFT)
        frame.setFixedWidth(RIGHT_CARD_W)
        frame.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        frame.setProperty("settingsCard", "performance")
        content_width = 378
        # Initial value only; _align_slider_columns sets the per-language width so the
        # sliders share start and length with the audio-card volume sliders.
        slider_label_width = PERFORMANCE_LABEL_WIDTH
        frame.setProperty("sliderContentWidth", content_width)
        frame.setProperty("sliderLabelWidth", slider_label_width)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(26, 18, 26, 14)
        layout.setSpacing(6)
        header = QHBoxLayout()
        title = label("性能設定", "SectionTitle")
        title.setFixedHeight(28)
        header.addWidget(title)
        header.addStretch(1)
        layout.addLayout(header)
        rows = {}
        specs = {row[0]: row for row in PERFORMANCE_PARAMETER_ROWS}
        for title in ('サンプリング長さ', 'プロセス数', FADE_KEY, LOOKAHEAD_KEY, '追加推論時間'):
            row = specs[title]
            item = slider_row(*row, available_width=content_width, label_width=slider_label_width)
            item.setToolTip(PARAMETER_TOOLTIPS[row[0]])
            item.title_label.setToolTip(PARAMETER_TOOLTIPS[row[0]])
            rows[row[0]] = item
            layout.addWidget(item, 0, Qt.AlignLeft)
            if title == LOOKAHEAD_KEY:
                layout.addWidget(self._vocoder_row(), 0, Qt.AlignLeft)
        self.fade_controls = FadeControls(rows[FADE_KEY], rows[LOOKAHEAD_KEY],
                                          self.integrated_fade_check, factory_settings(), frame)
        self.fade_controls.changed.connect(self._sync_runtime_state)
        self.fade_controls.mode_changed.connect(self._on_fade_mode_layout)
        layout.addStretch(1)
        return frame

    def _on_fade_mode_layout(self, *args):
        if self.current_breakpoint is not None:
            self.update_responsive_layout(self.width(), self.height())

    def _vocoder_row(self):
        """Fade options share one ordinary control row."""
        self.performance_checks = QWidget()
        self.performance_checks.setFixedHeight(LinkedSliderRow.ROW_HEIGHT)
        checks = QHBoxLayout(self.performance_checks)
        checks.setContentsMargins(0, 0, 0, 0)
        checks.setSpacing(10)
        self.vocoder_check = checkbox("vocoder", False)
        self.vocoder_check.setToolTip('音声ブロックのつなぎ目を位相補正します。追加の計算が必要です。\nフェード長が0.04秒を超えると、声が二重に聞こえたり前後ににじんだりすることがあります。その場合はフェード長を短くするか、ボコーダーをオフにしてください。')
        checks.addWidget(self.vocoder_check, 0, Qt.AlignVCenter)
        self.integrated_fade_check = checkbox('フェード分離(BETA)', False)
        self.integrated_fade_check.setProperty('action_connected', True)
        checks.addWidget(self.integrated_fade_check, 0, Qt.AlignVCenter)
        checks.addStretch(1)
        return self.performance_checks

    def _audio_noise_controls(self):
        self.audio_noise_controls = QWidget()
        checks = QGridLayout(self.audio_noise_controls)
        checks.setContentsMargins(0, 0, 0, 0)
        checks.setHorizontalSpacing(10)
        checks.setVerticalSpacing(6)
        self.dpdfnet_toggle = checkbox("AI入力ノイズ除去", factory_settings()["dpdfnet_enabled"])
        self.dpdfnet_toggle.setToolTip("RVC変換前のマイク入力をAIでノイズ除去します。\nノイズゲート・出力ノイズ除去とは別の機能です。それぞれ個別に有効・無効を切り替えます。")
        self.dpdfnet_status_label = label("オフ", "SubText")
        self.dpdfnet_status_group = QWidget()
        status_layout = QHBoxLayout(self.dpdfnet_status_group)
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(6)
        self.dpdfnet_processing_label = label("", "SubText")
        self.dpdfnet_delay_label = label("", "SubText")
        for item in (self.dpdfnet_status_label, self.dpdfnet_processing_label, self.dpdfnet_delay_label):
            item.setMinimumWidth(0)
            item.setFixedHeight(self.dpdfnet_toggle.minimumHeight())
            item.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            item.setAlignment(Qt.AlignCenter)
            item.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
            status_layout.addWidget(item, 1, Qt.AlignVCenter)
        self.dpdfnet_status_label.setMinimumWidth(LinkedSliderRow.VALUE_WIDTH)
        self.dpdfnet_status_label.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
        self.dpdfnet_status_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        status_layout.setAlignment(self.dpdfnet_status_label, Qt.AlignRight | Qt.AlignVCenter)
        self.dpdfnet_status_label.setWordWrap(False)
        self.dpdfnet_status_group.setFixedHeight(30)
        self.output_noise_check = checkbox("出力ノイズキャンセル", False)
        self.output_noise_check.setToolTip('変換後の音声に残るノイズを抑えます。\nノイズゲート・AI入力ノイズ除去とは別の機能です。それぞれ個別に有効・無効を切り替えます。')
        # These checkboxes occupy separate rows. The grid naturally reserves
        # the wider label and gives the remaining space to the status text.
        checks.setColumnStretch(1, 1)
        checks.addWidget(self.dpdfnet_toggle, 0, 0, Qt.AlignLeft | Qt.AlignVCenter)
        checks.addWidget(self.dpdfnet_status_group, 0, 1)
        checks.addWidget(self.output_noise_check, 1, 0, Qt.AlignLeft | Qt.AlignVCenter)
        return self.audio_noise_controls



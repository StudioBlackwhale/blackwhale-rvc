"""File conversion mode: the main window converts recorded audio files instead of live audio.

The mode places file controls to the right of the shared model selector and
file settings. It replaces the footer's realtime controls with one convert
button. The file-mode widgets are built on the
first switch and are never part of a model's saved (realtime) settings.
"""
import os
from pathlib import Path
import math
from configs import compute_backend

from PySide6.QtCore import Qt, Signal, QSignalBlocker, QSize, QEvent, QObject, QUrl
from PySide6.QtGui import QColor, QIcon, QPainter, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QDialog, QFileDialog, QGridLayout, QHBoxLayout,
                               QListWidget, QListWidgetItem, QProgressBar, QSizePolicy, QVBoxLayout, QWidget)

from design_tokens import BORDER, FIELD, FILE_TITLE, PRIMARY, PURPLE_DARK, REALTIME_TITLE, TEXT
from file_conversion import (FILE_ALGORITHMS, FILE_GENERAL_ROWS, FILE_PERFORMANCE_ROWS, INPUT_SUFFIXES,
                             OUTPUT_FORMATS, OUTPUT_SAMPLE_RATES, SHARED_PARAMETERS, FileConversionController,
                             FileJob, FileSettings, file_algorithm, plan_targets, FILTER_SIZES,
                             protect_to_strength, strength_to_protect, MISSING_INDEX)
from file_media import (FORMAT_CANDIDATES, VIDEO_FORMATS, audio_formats, container_audio_formats,
                        video_muxer, MediaError)
from file_preflight import PreflightController
from file_denoise import NOISE_CONTROLS
from model_settings import restore_settings
from file_dialog_style import NavigationIcon
from ui_i18n import tr, retranslate_tree, with_parameter_aliases, ALGORITHM_TOOLTIP, is_catalog_message
from widgets import AppMessageDialog, LinkedSliderRow, button, card, checkbox, combo_box, label, radio, slider_row

FILE_STATE_KEY = "file_converter"
VIDEO_LABELS = dict(zip(VIDEO_FORMATS, ('音声のみ', '元の動画形式', 'MP4', 'MKV', 'MOV', 'WebM', 'AVI', 'MPEG-TS')))
SAMPLE_RATE_LABELS = {rate: ("モデルと同じ" if rate == 0 else f"{rate} Hz") for rate in OUTPUT_SAMPLE_RATES}
STATUS_TEXT = {"converting": "変換中…", "done": "完了", "failed": "失敗",
               "checking": "検査中…", "ready": "変換可能", "unsupported": "対応不可"}
PATH_ROLE = Qt.UserRole
STATUS_ROLE = Qt.UserRole + 1
DETAIL_ROLE = Qt.UserRole + 2
PARAMETER_TOOLTIPS = {
    "ピッチ": "声の高さを半音単位で調整します。0で元の高さを維持します。",
    "Index使用率": "モデルのIndexを参照する割合です。0でオフ。高すぎると発音が不自然になる場合があります。",
    "子音・息の保護": "右ほど子音や息の特徴を強く保護します。0でオフ。インデックス使用時に適用されます。",
    "音高の平滑化": "Harvest専用。オフ・弱・中・強の4段階です。強くすると素早い音高変化も滑らかになります。",
    "音量バランス": "変換後の声の大きさを決めます。1に近いほどモデル本来の音量、"
                "0に近いほど元の音声の強弱をそのまま反映します。",
}
# Same card geometry as the realtime cards they replace.
PARAMETER_TOOLTIPS = with_parameter_aliases(PARAMETER_TOOLTIPS)
CARD_MARGINS = (26, 18, 26, 14)
GENERAL_CONTENT_W = 443
EXPORT_LABEL_W = 112


def _translated_combo(sources, width, popup_width=None):
    """A combo whose item texts follow the UI language (retranslate_tree calls retranslate)."""
    combo = combo_box([tr(text) for text in sources], width, popup_width)
    for index, text in enumerate(sources):
        combo.setItemData(index, text, Qt.UserRole + 5)

    def retranslate():
        for index in range(combo.count()):
            source = combo.itemData(index, Qt.UserRole + 5)
            if source is not None:
                combo.setItemText(index, tr(source))
    combo.retranslate = retranslate
    return combo


class ExportFolderRow(QWidget):
    """File and text jobs have independent destinations with identical controls."""
    def __init__(self):
        super().__init__()
        self.folder = ''
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(label('書き出し先', 'SubText'))
        self.field = card('Field')
        self.field.setFixedHeight(34)
        self.field.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        field_layout = QHBoxLayout(self.field)
        field_layout.setContentsMargins(12, 0, 12, 0)
        self.path_label = label('', 'FieldText')
        self.path_label.setProperty('literalText', True)
        self.path_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        field_layout.addWidget(self.path_label)
        row.addWidget(self.field, 1)
        self.browse = button('参照', 'Outlined', fixed_height=32)
        self.browse.setToolTip('保存先フォルダーを選択します。')
        self.open_button = button('フォルダーを開く', 'Outlined', fixed_height=32)
        self.open_button.setToolTip('保存先を開く')
        self.open_button.clicked.connect(self.open_folder)
        for control in (self.browse, self.open_button):
            control.setProperty('menuAction', True)
            control.setMinimumWidth(64)
            control.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
            row.addWidget(control)
        self.setFixedHeight(34)
        self.path_label.installEventFilter(self)
        self.set_folder('')

    def eventFilter(self, watched, event):
        if watched is self.path_label and event.type() in (QEvent.Resize, QEvent.Show, QEvent.FontChange):
            self.retranslate()
        return super().eventFilter(watched, event)

    def retranslate(self):
        text = self.path_label
        width = max(1, text.contentsRect().width() - 2)
        text.setText(text.fontMetrics().elidedText(self.folder, Qt.ElideMiddle, width)
                     if self.folder else tr('未選択'))

    def set_folder(self, folder):
        self.folder = str(folder or '')
        self.path_label.setToolTip(self.folder)
        self.open_button.setEnabled(bool(self.folder))
        self.retranslate()

    def open_folder(self):
        if not self.folder:
            return
        if not Path(self.folder).is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder)):
            AppMessageDialog(tr('書き出し先'), tr('保存先フォルダーを開けませんでした。'), self.window()).exec()


class _BaselineAligner(QObject):
    """Keeps a small label's text baseline on a larger heading's baseline.

    Both labels have the same fixed height; the small label's margins are recomputed
    from the current fonts (they change with the language), so no pixel offset is hard-coded.
    """

    EVENTS = (QEvent.FontChange, QEvent.StyleChange, QEvent.Polish, QEvent.Show)

    def __init__(self, heading, small):
        super().__init__(small)
        self.heading, self.small = heading, small
        heading.installEventFilter(self)
        small.installEventFilter(self)
        self.update()

    def eventFilter(self, watched, event):
        if event.type() in self.EVENTS:
            self.update()
        return False

    def update(self):
        rect, big = self.heading.contentsRect(), self.heading.fontMetrics()
        target = rect.y() + (rect.height() - big.height()) // 2 + big.ascent()
        metrics = self.small.fontMetrics()
        top = max(0, target - metrics.ascent())
        bottom = max(0, self.small.height() - top - metrics.height())
        if self.small.contentsMargins().top() != top or self.small.contentsMargins().bottom() != bottom:
            self.small.setContentsMargins(0, top, 0, bottom)


def _set_exact(row, value):
    # LinkedSliderRow.set_value keeps a nearby typed value; copying settings must be exact.
    value = max(row.minimum, min(row.maximum, value))
    row.slider.setValue(int(round((value - row.minimum) / row.step)))


def _clamp(value, minimum, maximum, default, kind):
    try:
        number = int(value) if kind == "int" and not isinstance(value, bool) else float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if isinstance(value, bool) or not math.isfinite(number):
        return default
    return max(minimum, min(maximum, number))


class FileList(QListWidget):
    filesDropped = Signal(list)
    addRequested = Signal()
    EMPTY_HINT = "クリックするか、ここにファイルをドロップしてください。"

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DropOnly)
        self.editable = True
        self._hovered = False
        self._drop_active = False

    def refresh_theme(self):
        from theme_manager import current
        c = current()
        active = self.editable and (self._hovered or self._drop_active)
        background = c['BUTTON_HOVER'] if active else c['FIELD']
        border = c['PRIMARY'] if self.editable and self._drop_active else c['BORDER_2'] if active else c['BORDER']
        self.setStyleSheet(
            f"QListWidget {{ background: {background}; border: 1px solid {border}; border-radius: 13px;"
            f" padding: 4px; color: {c['TEXT']}; font-size: 12px; }}"
            " QListWidget::item { padding: 3px 6px; border-radius: 6px; }"
            f" QListWidget::item:selected {{ background: {c['PURPLE_DARK']}; color: {c['TEXT']}; }}")
        self.viewport().update()

    def enterEvent(self, event):
        self._hovered = True
        self.refresh_theme()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.refresh_theme()
        super().leaveEvent(event)

    def _set_drop_active(self, active):
        if self._drop_active != active:
            self._drop_active = active
            self.refresh_theme()

    def refresh_empty_state(self):
        if not self.editable:
            self._drop_active = False
        self.refresh_theme()
        empty = self.editable and self.count() == 0
        self.viewport().setCursor(Qt.PointingHandCursor if empty else Qt.ArrowCursor)
        tip = self.EMPTY_HINT if empty else ''
        name = 'ファイル追加' if empty else 'ファイル'
        self.setProperty('i18n_toolTip', tip)
        self.setToolTip(tr(tip))
        self.setProperty('i18n_accessibleName', name)
        self.setAccessibleName(tr(name))
        self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.count() or not self.editable:
            return
        center = self.viewport().rect().center()
        from theme_manager import current
        painter = QPainter(self.viewport())
        # Paint on the viewport, so the hint cannot intercept clicks or drops.
        pixmap = QIcon(NavigationIcon('file-add')).pixmap(QSize(48, 48))
        tint = QPainter(pixmap)
        tint.setCompositionMode(QPainter.CompositionMode_SourceIn)
        tint.fillRect(pixmap.rect(), QColor(current()['PRIMARY']))
        tint.end()
        # Use the same centered block for one- and two-line translations.
        hint = tr(self.EMPTY_HINT)
        area = self.viewport().rect().adjusted(12, 0, -12, 0)
        flags = Qt.AlignHCenter | Qt.TextWordWrap
        height = painter.boundingRect(area, flags, hint).height()
        top = center.y() - (48 + 10 + height) // 2
        painter.drawPixmap(center.x() - 24, top, pixmap)
        area.setTop(top + 58)
        painter.setPen(QColor(current()['TEXT_SECONDARY']))
        painter.drawText(area, flags, hint)
        painter.end()

    def _drop_paths(self, event):
        if not self.editable or not event.mimeData().hasUrls():
            return []
        return [url.toLocalFile() for url in event.mimeData().urls()
                if url.isLocalFile() and Path(url.toLocalFile()).is_file()]

    def dragEnterEvent(self, event):
        valid = bool(self._drop_paths(event))
        self._set_drop_active(valid)
        if valid:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dragLeaveEvent(self, event):
        self._set_drop_active(False)
        event.accept()

    def dropEvent(self, event):
        paths = self._drop_paths(event)
        self._set_drop_active(False)
        if paths:
            event.acceptProposedAction()
            self.filesDropped.emit(paths)
        else:
            event.ignore()

    def mouseReleaseEvent(self, event):
        empty_click = self.editable and self.count() == 0 and event.button() == Qt.LeftButton
        super().mouseReleaseEvent(event)
        if empty_click:
            self.addRequested.emit()


class FileModeActions:
    # ----- state ---------------------------------------------------------------------------
    def _file_mode_active(self):
        return bool(getattr(self, "_file_mode", False))

    def _file_saved_state(self):
        state = self.ui_state.get(FILE_STATE_KEY) if isinstance(self.ui_state, dict) else None
        return state if isinstance(state, dict) else {}

    def _file_rows(self):
        rows = []
        for frame in (getattr(self, "file_general_frame", None),):
            if frame is not None:
                rows.extend(frame.findChildren(LinkedSliderRow))
        return tuple(rows)

    def _file_row(self, title):
        return next((row for row in self._file_rows() if row.title == title), None)

    def _file_algorithm(self):
        for name, item in getattr(self, "file_algorithm_radios", {}).items():
            if item.isChecked():
                return name
        return "rmvpe"

    def _file_sample_rate(self):
        return OUTPUT_SAMPLE_RATES[max(0, self.file_rate_combo.currentIndex())]

    def _file_output_format(self):
        return self.file_format_combo.currentData() or OUTPUT_FORMATS[0]

    def _has_file_video(self):
        return any(result.info is not None and result.info.video_codecs
                   for result in self._file_inspections.values())

    def _file_video_format(self):
        return (self.file_video_combo.currentData() or '') if self._has_file_video() else ''

    def _file_settings_snapshot(self):
        values = {'parameters': {row.title: row.value_box.value() for row in self._file_rows()},
                  'algorithm': self._file_algorithm()}
        if not getattr(self, '_text_mode', False):
            values.update({key: control.isChecked() for key, control in self.file_noise_checks.items()})
        return {'version': 1, 'values': values}

    def _saved_file_settings(self, preset=None):
        # Resolve this model only. Do not seed one mode from unsaved edits in another.
        if preset is None:
            preset = self._selected_preset() or {}
        keys = ('file_settings', 'text_settings') if getattr(self, '_text_mode', False) else ('file_settings',)
        settings = {}
        for key in keys:
            saved = preset.get(key)
            if not (isinstance(saved, dict) and type(saved.get('version')) is int
                    and saved['version'] == 1 and isinstance(saved.get('values'), dict)):
                continue
            values = saved['values']
            params = values.get('parameters')
            if isinstance(params, dict):
                settings.setdefault('parameters', {}).update(params)
            if values.get('algorithm') in FILE_ALGORITHMS:
                settings['algorithm'] = values['algorithm']
            if key == 'file_settings':
                settings.update({name: values[name] for name in self.file_noise_checks if name in values})
        return settings

    def _has_saved_offline_settings(self):
        return bool(self._saved_file_settings() or (self._selected_preset() or {}).get('settings'))

    def _store_file_state(self, *args):
        del args
        if getattr(self, "_restoring_file_state", False) or getattr(self, "file_card_frame", None) is None:
            return
        self.ui_state[FILE_STATE_KEY] = {**self._file_saved_state(),
            "export_dir": self._file_export_dir,
            "output_format": self._file_output_format(),
            "video_format": self.file_video_combo.currentData() or '',
            "sample_rate": self._file_sample_rate(),
        }
        self._save_ui_state()

    def _restore_file_state(self):
        saved = self._file_saved_state()
        self._restoring_file_state = True
        try:
            export_dir = saved.get("export_dir")
            self._set_file_export_dir(export_dir if isinstance(export_dir, str) else "")
            # Missing values mean the defaults (e.g. a restored backup without this section).
            output_format = saved.get("output_format")
            if not any(s.key == output_format for s in FORMAT_CANDIDATES):
                output_format = OUTPUT_FORMATS[0]
            self._set_file_audio_formats(audio_formats(), output_format)
            rate = saved.get("sample_rate")
            self.file_rate_combo.setCurrentIndex(
                OUTPUT_SAMPLE_RATES.index(rate) if rate in OUTPUT_SAMPLE_RATES and not isinstance(rate, bool) else 0)
            # A previous queue may have filtered out the restored container.
            video = saved.get("video_format")
            self._populate_video_formats(VIDEO_FORMATS, video if video in VIDEO_FORMATS else "")
            protect = _clamp(saved.get('protect', 0.5), 0.0, 0.5, 0.5, 'float')
            _set_exact(self._file_row('子音・息の保護'), protect_to_strength(protect))
            radius = _clamp(saved.get('filter_radius', 0), 0, 7, 0, 'int')
            # Old values 3..7 all meant a 3-point filter. Preserve that sound.
            level = FILTER_SIZES.index(radius) if saved.get('filter_version') == 2 and radius in FILTER_SIZES else int(radius >= 3)
            _set_exact(self._file_row('音高の平滑化'), level)
            # A live restore changes the fallback for models without a file snapshot.
            self._file_parameter_defaults = {row.title: row.value_box.value() for row in self._file_rows()
                                             if row.title not in SHARED_PARAMETERS}
        finally:
            self._restoring_file_state = False

    def _resolved_file_settings(self, preset):
        """Resolve one model for both offline controls and exports without switching models."""
        saved = self._saved_file_settings(preset)
        # Only the three shared controls are seeded from a saved realtime snapshot.
        defaults = {'parameters': {row[0]: row[5] for row in FILE_GENERAL_ROWS}}
        realtime = restore_settings(preset.get('settings'), defaults)['parameters']
        values = saved.get('parameters', {})
        parameters = {}
        for title, kind, minimum, maximum, step, default, _, decimals in FILE_GENERAL_ROWS + FILE_PERFORMANCE_ROWS:
            fallback = (realtime.get(title, default) if title in SHARED_PARAMETERS
                        else self._file_parameter_defaults.get(title, default))
            value = _clamp(values.get(title, fallback), minimum, maximum, fallback, kind)
            parameters[title] = round(minimum + round((value - minimum) / step) * step, decimals)
        if not str(preset.get('index_path') or '').strip():
            parameters['Index使用率'] = 0.0
        resolved = dict(parameters=parameters, algorithm=file_algorithm(saved.get('algorithm', 'rmvpe')))
        resolved.update({key: saved.get(key) is True for key in self.file_noise_checks})
        return resolved

    def _sync_file_settings_from_model(self):
        """File snapshots are independent; realtime snapshots seed unsaved models only."""
        if getattr(self, "file_card_frame", None) is None:
            return
        resolved = self._resolved_file_settings(self._selected_preset() or {})
        self._restoring_file_state = True
        try:
            for title, value in resolved['parameters'].items():
                _set_exact(self._file_row(title), value)
            self.file_algorithm_radios[resolved['algorithm']].setChecked(True)
            for key, control in self.file_noise_checks.items():
                control.setChecked(resolved[key])
            # Rebuild before restoring: the previous model may have a narrower container filter.
            self._populate_video_formats(VIDEO_FORMATS, self.file_video_combo.currentData())
            self._refresh_file_formats()
        finally:
            self._restoring_file_state = False
        self.file_algorithm_note.hide()
        self._sync_file_index_availability()
        self._sync_file_filter_radius()
        self._sync_file_controls()
        self._set_edit_enabled(self._selected_preset() is not None)
        if self._file_mode_active() and self.file_list.count():
            self._queue_file_preflight()

    def _sync_file_index_availability(self):
        path = str((self._selected_preset() or {}).get("index_path") or "").strip()
        row = self._file_row("Index使用率")
        if row is None:
            return
        # Distinguish an indexless model from a configured file that moved.
        row.setEnabled(bool(path))
        if not path:
            _set_exact(row, 0.0)
        self._sync_file_protect()

    def _sync_file_protect(self, *args):
        row = self._file_row('子音・息の保護')
        index = self._file_row('Index使用率')
        if row is not None and index is not None:
            row.setEnabled(index.isEnabled() and index.value_box.value() > 0)
            reason = PARAMETER_TOOLTIPS['子音・息の保護'] if row.isEnabled() else 'インデックス使用率が0の場合は適用されません。'
            row.setProperty('i18n_toolTip', reason)
            row.setToolTip(tr(reason))

        if not getattr(self, '_restoring_file_state', False) and self._file_mode_active():
            self._sync_offline_action()

    def _sync_offline_action(self):
        self._sync_file_controls()

    def _sync_file_filter_radius(self, button=None, checked=True):
        if not checked:
            return
        with QSignalBlocker(self.file_algorithm_combo):
            self.file_algorithm_combo.setPlaceholderText(tr('アルゴリズムを選択'))
            self.file_algorithm_combo.setCurrentIndex(self.file_algorithm_combo.findText(self._file_algorithm()))
        if compute_backend.active_backend() == compute_backend.WINDOWS_ML and self._file_algorithm() != 'rmvpe':
            self.statusBar().showMessage(tr(compute_backend.UNSUPPORTED_WINML), 6000)
        row = self._file_row("音高の平滑化")
        if row is not None:
            row.setEnabled(self._file_algorithm() == "harvest")
            row.setProperty('i18n_toolTip', PARAMETER_TOOLTIPS['音高の平滑化'])
            row.setToolTip(tr(PARAMETER_TOOLTIPS['音高の平滑化']))
        if not getattr(self, '_restoring_file_state', False) and self._file_mode_active():
            self._sync_offline_action()

    # ----- building ----------------------------------------------------------------------
    def _ensure_file_mode_widgets(self):
        if getattr(self, "file_card_frame", None) is not None:
            return
        self._file_export_dir = ""
        self._file_running_rows = []
        self._file_inspections = {}
        self.file_preflight = PreflightController(self)
        self.file_preflight.inspected.connect(self._on_file_inspected)
        self.file_preflight.settled.connect(self._file_preflight_settled)
        self.file_conversion = FileConversionController(self)
        self._conversion_percent = 0
        self.file_conversion.progress.connect(self._on_conversion_progress)
        self.file_conversion.preparing.connect(self._on_conversion_preparing)
        self.file_conversion.started_file.connect(self._on_file_started)
        self.file_conversion.file_finished.connect(self._on_file_finished)
        self.file_conversion.failed.connect(self._on_file_conversion_failed)
        self.file_conversion.finished.connect(self._on_file_conversion_finished)
        self.file_card_frame = self._file_card()
        self.file_general_frame = self._file_general_card()
        for section in (self.file_card_frame, self.file_general_frame):
            section.setStyleSheet('QFrame#Card { background: transparent; border: 1px solid transparent; }')
            section.setParent(self.content_wrapper)
            section.hide()
        self._build_file_footer()
        self._restore_file_state()
        for combo in (self.file_video_combo, self.file_format_combo, self.file_rate_combo):
            combo.setFixedWidth(220)
            combo.setProperty('matchPopupWidth', True)
        for widget in (self.file_card_frame, self.file_general_frame,
                       self.file_footer_group, self.file_progress_label):
            retranslate_tree(widget)
        self._apply_compute_limits()

    def _section_header(self, layout, title, extra=None):
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        heading = label(title, "SectionTitle")
        heading.setFixedHeight(28)
        heading.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.addWidget(heading, 0, Qt.AlignVCenter)
        header.addStretch(1)
        if extra is not None:
            extra.setFixedHeight(28)
            if hasattr(extra, 'setAlignment'):
                extra.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if title == 'ファイル':
                # The file count sits on the heading's text baseline, whatever the language font.
                extra._baseline_aligner = _BaselineAligner(heading, extra)
            header.addWidget(extra, 0, Qt.AlignRight | Qt.AlignVCenter)
        layout.addLayout(header)

    def _file_card(self):
        frame = card("Card", fixed_height=self.audio_card_frame.height())
        frame.setProperty("settingsCard", "files")
        frame.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(*CARD_MARGINS)
        layout.setSpacing(8)
        self.file_count_label = label("", "SubText")
        self._section_header(layout, "ファイル", self.file_count_label)

        self.file_list = FileList()
        self.file_list.filesDropped.connect(self.add_files)
        self.file_list.addRequested.connect(self.on_add_files_clicked)
        self.file_list.setObjectName("file_list")
        self.file_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.file_list.setMinimumHeight(140)
        self.file_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.file_list.setTextElideMode(Qt.ElideMiddle)
        self.file_list.refresh_theme()
        self.file_list.retranslate = self._refresh_file_items
        self.file_list.itemSelectionChanged.connect(self._sync_file_controls)
        self.file_list.currentItemChanged.connect(self._show_file_inspection)
        layout.addWidget(self.file_list)
        layout.addSpacing(8)
        from settings_widgets import InlineErrorLabel
        self.file_inspection_label = InlineErrorLabel()
        self.file_inspection_label.setObjectName("SubText")
        self.file_inspection_label.setFixedHeight(20)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        self.file_add_button = button("ファイル追加", "Primary", fixed_height=32)
        self.file_remove_button = button("選択を一覧から外す", "Outlined", fixed_height=32)
        self.file_clear_button = button("一覧を空にする", "Outlined", fixed_height=32)
        self.file_add_button.setToolTip('ファイルを追加します。')
        self.file_remove_button.setToolTip('選択したファイルを一覧から外します。元のファイルは残ります。')
        self.file_clear_button.setToolTip('一覧を空にします。元のファイルは残ります。')
        for item in (self.file_add_button, self.file_remove_button, self.file_clear_button):
            item.setProperty("menuAction", True)
            item.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            actions.addWidget(item, 1)
        self.file_add_button.clicked.connect(self.on_add_files_clicked)
        self.file_remove_button.clicked.connect(self.on_remove_files_clicked)
        self.file_clear_button.clicked.connect(self.on_clear_files_clicked)
        layout.addLayout(actions)
        layout.addSpacing(8)

        # Same label-column layout as the audio-device card.
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        grid.setColumnMinimumWidth(0, EXPORT_LABEL_W)
        self._file_media_controls(grid)
        destination = QGridLayout()
        destination.setContentsMargins(0, 0, 0, 0)
        destination.setHorizontalSpacing(16)
        destination.setVerticalSpacing(8)
        destination.setRowMinimumHeight(0, 20)
        self.file_destination = ExportFolderRow()
        self.file_export_field = self.file_destination.field
        self.file_export_label = self.file_destination.path_label
        self.file_export_button = self.file_destination.browse
        self.file_open_button = self.file_destination.open_button
        self.file_export_button.clicked.connect(self.on_choose_export_dir_clicked)
        destination.addWidget(self.file_destination, 1, 0, 1, 2)
        destination.addWidget(self.file_inspection_label, 0, 0, 1, 2)
        self.file_inspection_label.hide()
        grid.addWidget(label("オーディオフォーマット", "SubText"), 1, 0, Qt.AlignLeft | Qt.AlignVCenter)
        self.file_format_combo = combo_box([spec.label for spec in audio_formats()], 220, 240)
        for index, spec in enumerate(audio_formats()):
            self.file_format_combo.setItemData(index, spec.key)
        self.file_format_combo.setObjectName("file_format_combo")
        self.file_format_combo.setToolTip('保存する音声の形式です。動画保存時は対応する形式だけ表示します。')
        grid.addWidget(self.file_format_combo, 1, 1, Qt.AlignLeft | Qt.AlignVCenter)
        grid.addWidget(label("サンプリングレート", "SubText"), 2, 0, Qt.AlignLeft | Qt.AlignVCenter)
        self.file_rate_combo = _translated_combo([SAMPLE_RATE_LABELS[rate] for rate in OUTPUT_SAMPLE_RATES], 170, 170)
        self.file_rate_combo.setObjectName("file_rate_combo")
        self.file_rate_combo.setToolTip("コーデックが指定レートに対応しない場合は、最も近い対応レートで保存します。")
        grid.addWidget(self.file_rate_combo, 2, 1, Qt.AlignLeft | Qt.AlignVCenter)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        noise_row = QHBoxLayout()
        noise_row.setContentsMargins(0, 0, 0, 0)
        noise_row.setSpacing(12)
        self.file_noise_checks = {}
        for key, text, tip in NOISE_CONTROLS:
            control = checkbox(text, False)
            control.setObjectName('file_' + key)
            control.setToolTip(tip)
            self.file_noise_checks[key] = control
            noise_row.addWidget(control)
        noise_row.addStretch(1)
        layout.addLayout(noise_row)
        layout.addStretch(1)
        layout.addSpacing(12)
        layout.addLayout(destination)
        # Match the last general-setting row's bottom inset.
        layout.setContentsMargins(26, 18, 26, 18)
        self.file_format_combo.currentIndexChanged.connect(self._file_output_changed)
        self.file_rate_combo.currentIndexChanged.connect(self._file_output_changed)
        return frame

    def _file_general_card(self):
        frame = card("Card", fixed_height=self.general_card_frame.height())
        frame.setProperty("settingsCard", "file_general")
        frame.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(*CARD_MARGINS)
        layout.setSpacing(6)
        self.file_algorithm_combo = combo_box(list(FILE_ALGORITHMS), 92)
        if compute_backend.active_backend() == compute_backend.WINDOWS_ML:
            # Keep stored choices visible, but don't offer unsupported F0 methods.
            for index, name in enumerate(FILE_ALGORITHMS):
                if name != 'rmvpe':
                    self.file_algorithm_combo.model().item(index).setEnabled(False)
        self.file_algorithm_combo.setFixedHeight(28)
        self.file_algorithm_combo.setStyleSheet('QComboBox { padding-right: 4px; }')
        self.file_algorithm_combo.setProperty('matchPopupWidth', True)
        self.file_algorithm_combo.setProperty('i18n_accessibleName', 'アルゴリズム')
        self.file_algorithm_combo.setAccessibleName(tr('アルゴリズム'))
        tip = ALGORITHM_TOOLTIP
        self.file_algorithm_combo.setProperty('i18n_toolTip', tip)
        self.file_algorithm_combo.setToolTip(tr(tip))
        self._section_header(layout, "一般設定", self.file_algorithm_combo)
        for row in FILE_GENERAL_ROWS + FILE_PERFORMANCE_ROWS:
            item = slider_row(*row, available_width=GENERAL_CONTENT_W)
            # Long translations (e.g. 子音・息の保護) take a second line
            # within the row height instead of running past the title column.
            item.title_label.setWordWrap(True)
            if row[0] == '音高の平滑化':
                item.value_box.set_labels(('オフ', '弱', '中', '強'))
            elif row[0] == '子音・息の保護':
                item.value_box.set_zero_label('オフ')
            if row in FILE_PERFORMANCE_ROWS:
                item.value_box.valueChanged.connect(self._store_file_state)
            if row[0] == 'Index使用率':
                item.value_applied.connect(self._sync_file_protect)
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
        self.file_algorithm_group = QButtonGroup(frame)
        self.file_algorithm_group.setExclusive(True)
        self.file_algorithm_radios = {}
        for name in FILE_ALGORITHMS:
            item = radio(name, name == "rmvpe")
            self.file_algorithm_group.addButton(item)
            self.file_algorithm_radios[name] = item
            algo.addWidget(item, 0, Qt.AlignVCenter)
        algo.addStretch(1)
        self.file_algorithm_group.buttonToggled.connect(self._sync_file_filter_radius)
        algo_widget.hide()
        self.file_algorithm_combo.currentTextChanged.connect(
            lambda name: self.file_algorithm_radios[name].click() if name in self.file_algorithm_radios else None)
        self.file_algorithm_note = label("fcpe はファイル変換に対応していないため rmvpe を使います。", "SubText")
        self.file_algorithm_note.setParent(frame)
        self.file_algorithm_note.hide()
        layout.addStretch(1)
        return frame

    def _file_media_controls(self, grid):
        grid.addWidget(label("ビデオフォーマット", "SubText"), 0, 0)
        self.file_video_combo = _translated_combo([], 220, 240)
        self._populate_video_formats(VIDEO_FORMATS, '')
        self.file_video_combo.setObjectName("file_video_combo")
        self.file_video_combo.setToolTip("すべての音声トラックを変換します。映像は再エンコードせずコピーします。音声のみの場合はトラック別に保存します。")
        self.file_video_combo.currentIndexChanged.connect(self._file_output_changed)
        grid.addWidget(self.file_video_combo, 0, 1, Qt.AlignLeft)

    def _populate_video_formats(self, keys, selected):
        with QSignalBlocker(self.file_video_combo):
            self.file_video_combo.clear()
            for key in keys:
                self.file_video_combo.addItem(tr(VIDEO_LABELS[key]), key)
                self.file_video_combo.setItemData(self.file_video_combo.count() - 1, VIDEO_LABELS[key], Qt.UserRole + 5)
            self.file_video_combo.setCurrentIndex(max(0, self.file_video_combo.findData(selected)))

    def _build_file_footer(self):
        footer = self.footer_frame
        self.file_footer_group = QWidget(footer)
        self.file_footer_group.setObjectName("file_footer_group")
        width = self.footer_control_group.width()
        self.file_footer_group.setFixedSize(width, self.footer_control_group.height())
        row = QHBoxLayout(self.file_footer_group)
        row.setContentsMargins(0, 0, 0, 0)
        self.file_convert_button = button("変換開始", "Primary", fixed_height=self.footer_control_group.height())
        self.file_convert_button.setObjectName("file_convert_button")
        self.file_convert_button.clicked.connect(self.on_file_convert_clicked)
        row.addWidget(self.file_convert_button)
        self.file_progress_label = label("", "SubText")
        self.file_progress_label.setParent(footer)
        self.file_progress_label.setAlignment(Qt.AlignCenter)
        self.file_progress_label.setStyleSheet(f"font-size: 14px; font-weight: 700; color: {TEXT};")
        self.file_progress_bar = QProgressBar(footer)
        self.file_progress_bar.setObjectName("file_progress_bar")
        self.file_progress_bar.setTextVisible(False)
        self.file_progress_bar.setRange(0, 100)
        self.file_progress_bar.setValue(0)
        self.file_progress_bar.setStyleSheet(
            f"QProgressBar {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 4px; }}"
            f"QProgressBar::chunk {{ background: {PRIMARY}; border-radius: 3px; }}")
        self.file_progress_bar.hide()
        from settings_widgets import InlineErrorLabel
        self.file_notice_label = InlineErrorLabel(footer)
        self.file_notice_label.setObjectName('SubText')
        self.file_notice_label.setFixedHeight(18)
        self.file_notice_label.setAlignment(Qt.AlignCenter)
        self.file_notice_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.file_notice_label.hide()
        self.file_footer_group.hide()
        self.file_progress_label.hide()
        self._layout_file_footer()

    def _layout_file_footer(self):
        if getattr(self, "file_footer_group", None) is None:
            return
        self.file_footer_group.setFixedSize(self.footer_control_group.size())
        self.file_footer_group.move(self.footer_control_group.pos())
        rect = self.footer_metrics_group.geometry()
        top = rect.center().y() - 22
        self.file_progress_label.setGeometry(rect.x(), top, rect.width(), 28)
        self.file_progress_bar.setGeometry(rect.x() + 12, top + 34, max(20, rect.width() - 24), 8)
        # Reuse the progress area without adding a row to the footer layout.
        bar = self.file_progress_bar.geometry()
        self.file_notice_label.setGeometry(bar.x(), bar.y() - 5, bar.width(), 18)

    # ----- switching ---------------------------------------------------------------------
    def _apply_mode_title(self):
        title = FILE_TITLE if self._file_mode_active() else REALTIME_TITLE
        # retranslate_tree restores windowTitle from this property on language changes.
        self.setProperty("i18n_windowTitle", title)
        self.setWindowTitle(title)
        bar = getattr(self, "title_bar", None)
        if bar is not None:
            bar.sync_mode_menu()
            bar.file_button.setToolTip('変換モードを選択')
            bar.mini_button.setEnabled(not self._file_mode_active())
            bar._layout_caption()

    def toggle_file_mode(self):
        if self._file_mode_active():
            self.leave_file_mode()
        else:
            self.enter_file_mode()

    def enter_file_mode(self, destination="ファイル変換モード"):
        if self._file_mode_active() or QApplication.activeModalWidget() is not None:
            return False
        if getattr(self, "_mini_mode", False):
            return False
        controller = self.backend_controller
        if controller.is_running or controller.is_starting:
            message = ("リアルタイム変換を停止して、ファイル変換モードに切り替えます。"
                       if destination == "ファイル変換モード" else
                       "リアルタイム変換を停止して、Text to RVCに切り替えます。")
            if AppMessageDialog(destination, message,
                                self, confirm=True).exec() != QDialog.Accepted:
                return False
            self.on_stop_clicked()
        # File conversion loads its own models: free the realtime copy (VRAM) once any
        # background load has really ended. leave_file_mode preloads it again.
        if not self._release_realtime_model(destination):
            return False
        self._turn_off_passthrough()
        self._ensure_file_mode_widgets()
        self._file_mode = True
        self._apply_file_mode_layout()
        self._sync_file_settings_from_model()
        if any(self.file_list.item(i).data(STATUS_ROLE) == "checking" for i in range(self.file_list.count())):
            self._queue_file_preflight()
        return True

    def leave_file_mode(self):
        if not self._file_mode_active() or QApplication.activeModalWidget() is not None:
            return False
        if self.file_conversion.is_running:
            AppMessageDialog("ファイル変換中",
                             "ファイル変換中は切り替えできません。変換が終わるか、キャンセルしてから切り替えてください。",
                             self).exec()
            return False
        self._file_mode = False
        self.file_preflight.suspend()
        # Free the file-conversion models (VRAM) before realtime preloads its own copy.
        # The next file conversion loads them again.
        self.file_conversion.engine.release()
        self._apply_file_mode_layout()
        self._render_processing_status()
        self._request_backend_preload()
        return True

    def _apply_file_mode_layout(self):
        active = self._file_mode_active()
        self.update_responsive_layout(self.width(), self.height())
        for frame in (self.audio_card_frame, self.general_card_frame, self.performance_card_frame):
            frame.setVisible(not active)
        for frame in (self.file_card_frame, self.file_general_frame):
            frame.setVisible(active)
        self.footer_control_group.setVisible(not active)
        self.footer_metrics_group.setVisible(not active)
        self.file_footer_group.setVisible(active)
        self.file_progress_label.setVisible(active)
        self.file_progress_bar.setVisible(active and self.file_conversion.is_running)
        # Realtime-only controls stay where they are but cannot be used from the file mode.
        for control in (self.footer_action_button, self.footer_mode_switch, self.passthrough_button):
            control.setEnabled(not active)
        policy = self.passthrough_button.sizePolicy()
        policy.setRetainSizeWhenHidden(True)  # the model header keeps its height and alignment
        self.passthrough_button.setSizePolicy(policy)
        self.passthrough_button.setVisible(not active)
        self._set_edit_enabled(self._selected_preset() is not None)
        if active:
            self.processing_detail_label.hide()
            self._set_file_export_dir(self._file_export_dir)  # elide for the laid-out width
            self._render_file_status()
        self._render_footer_notice()
        self._apply_mode_title()

    # ----- files -------------------------------------------------------------------------
    def _file_paths(self):
        return [self.file_list.item(index).data(PATH_ROLE) for index in range(self.file_list.count())]

    def add_files(self, paths):
        if self.file_conversion.is_running:
            return 0
        known = {os.path.normcase(os.path.abspath(path)) for path in self._file_paths()}
        added = 0
        for path in paths:
            key = os.path.normcase(os.path.abspath(path))
            if key in known or not Path(path).is_file():
                continue
            known.add(key)
            item = QListWidgetItem()
            item.setData(PATH_ROLE, str(path))
            item.setData(STATUS_ROLE, "")
            self.file_list.addItem(item)
            added += 1
        if added and not self._file_export_dir and self.file_list.count():
            # Outputs carry the model name, so the source folder is a safe default.
            self._set_file_export_dir(str(Path(self.file_list.item(0).data(PATH_ROLE)).parent))
            self._store_file_state()
        if added:
            if self.file_list.currentRow() < 0:
                self.file_list.setCurrentRow(0)
            self._queue_file_preflight()
        else:
            self._refresh_file_items()
        return added

    def _refresh_file_items(self):
        for index in range(self.file_list.count()):
            item = self.file_list.item(index)
            path = Path(item.data(PATH_ROLE))
            status = item.data(STATUS_ROLE) or ""
            item.setText(path.name + ("  —  " + tr(STATUS_TEXT[status]) if status else ""))
            detail = item.data(DETAIL_ROLE) or ""
            item.setToolTip(str(path) + ("\n" + (tr(detail) if status in ("failed", "unsupported") else detail) if detail else ""))
        count = self.file_list.count()
        if count == 1:
            self.file_count_label.setText("1 件")
        else:
            self.file_count_label.set_formatted_text("{count} 件", count=count)
        self._sync_file_controls()

    def on_add_files_clicked(self):
        if self.file_conversion.is_running:
            return
        patterns = " ".join("*" + suffix for suffix in INPUT_SUFFIXES)
        start = str(Path(self._file_paths()[-1]).parent) if self.file_list.count() else ""
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("音声・動画ファイルを選択"), start,
            "%s (%s);;%s (*)" % (tr("メディアファイル"), patterns, tr("すべてのファイル")))
        if paths:
            self.add_files(paths)

    def on_remove_files_clicked(self):
        for item in self.file_list.selectedItems():
            self.file_list.takeItem(self.file_list.row(item))
        self._queue_file_preflight()

    def on_clear_files_clicked(self):
        self.file_list.clear()
        self._queue_file_preflight()

    def _file_output_changed(self, *args):
        if not getattr(self, "_restoring_file_state", False):
            self._refresh_file_formats()
            self._store_file_state()
            self._queue_file_preflight()

    def _refresh_file_formats(self):
        inspected_videos = [r for r in self._file_inspections.values()
                            if r.info is not None and r.info.video_codecs]
        selected_video = self.file_video_combo.currentData() or ''
        if inspected_videos and all(r.video_formats is not None for r in inspected_videos):
            keys = [key for key in VIDEO_FORMATS if all(key in r.video_formats for r in inspected_videos)]
            if keys != [self.file_video_combo.itemData(i) for i in range(self.file_video_combo.count())]:
                self._populate_video_formats(keys, selected_video)
        selected = self._file_output_format()
        video = self._file_video_format()
        formats = audio_formats()
        if video:
            muxers = set()
            for path, result in self._file_inspections.items():
                if result.info is not None and result.info.video_codecs:
                    try:
                        muxers.add(video_muxer(path, video)[0])
                    except MediaError:
                        # Preflight explains unsupported original containers.
                        continue
            for muxer in muxers:
                allowed = {spec.key for spec in container_audio_formats(muxer)}
                formats = tuple(spec for spec in formats if spec.key in allowed)
        self._set_file_audio_formats(formats, selected)
        return selected != self._file_output_format()

    def _set_file_audio_formats(self, formats, selected):
        # An encoder can disappear with a different FFmpeg build. Keep the
        # saved choice visible until the user explicitly selects a replacement.
        if selected not in OUTPUT_FORMATS:
            formats += tuple(spec for spec in FORMAT_CANDIDATES if spec.key == selected)
        keys = [spec.key for spec in formats]
        combo = self.file_format_combo
        with QSignalBlocker(combo):
            if keys != [combo.itemData(i) for i in range(combo.count())]:
                combo.clear()
                for spec in formats:
                    if spec.key in OUTPUT_FORMATS:
                        combo.addItem(spec.label, spec.key)
                    else:
                        combo.addItem(f"{spec.label} ({tr(STATUS_TEXT['unsupported'])})", spec.key)
                        combo.model().item(combo.count() - 1).setEnabled(False)
            preferred = selected if selected in keys else ('m4a' if 'm4a' in keys else 'opus')
            combo.setCurrentIndex(max(0, combo.findData(preferred)))

    def _file_preflight_settled(self):
        if not self._file_mode_active() or getattr(self, '_file_shutting_down', False):
            return
        changed = self._refresh_file_formats()
        if changed or self._file_video_format() != getattr(self, '_file_requested_video_format', ''):
            self._store_file_state()
            self._queue_file_preflight()
        self._sync_file_controls()

    def _queue_file_preflight(self, *args):
        if getattr(self, "file_video_combo", None) is None or self.file_conversion.is_running:
            return
        paths = self._file_paths()
        members = set(paths)
        self._file_inspections = {p: r for p, r in self._file_inspections.items() if p in members}
        self._refresh_file_formats()
        self._file_requested_video_format = self._file_video_format()
        self._file_last = ""
        self._file_results = None
        ready = self.file_preflight.request([(p, 'all') for p in paths],
                                            audio_key=self._file_output_format(), rate=self._file_sample_rate(),
                                            video_format=self._file_requested_video_format)
        for index in range(self.file_list.count()):
            item = self.file_list.item(index)
            path = item.data(PATH_ROLE)
            if path in ready:
                self._file_inspections[path] = ready[path]
                item.setData(STATUS_ROLE, "ready")
            else:
                item.setData(STATUS_ROLE, "checking")
            item.setData(DETAIL_ROLE, "")
        self._refresh_file_items()
        self._render_file_status()

    def _on_file_inspected(self, path, inspection):
        self._file_inspections[path] = inspection
        for index in range(self.file_list.count()):
            item = self.file_list.item(index)
            if item.data(PATH_ROLE) == path:
                item.setData(STATUS_ROLE, "unsupported" if inspection.error else "ready")
                item.setData(DETAIL_ROLE, inspection.error)
                break
        self._refresh_file_items()

    def _show_file_inspection(self, *args):
        if getattr(self, "file_inspection_label", None) is None:
            return
        item = self.file_list.currentItem()
        # Only error rows carry a reason. For a successful row DETAIL_ROLE
        # contains the export path, which does not belong in this line.
        message = ""
        if item is not None and item.data(STATUS_ROLE) in ("failed", "unsupported"):
            message = item.data(DETAIL_ROLE) or ""
        if not message and self.file_list.count() and not self._file_export_dir:
            message = "書き出し先を選択してください。"
        self.file_inspection_label.setText(message)
        self.file_inspection_label.setVisible(bool(message))

    def _set_file_export_dir(self, path):
        self._file_export_dir = str(path or "")
        self.file_destination.set_folder(self._file_export_dir)
        self._sync_file_controls()

    def on_choose_export_dir_clicked(self):
        path = QFileDialog.getExistingDirectory(self, tr("書き出し先を選択"), self._file_export_dir)
        if path:
            self._set_file_export_dir(path)
            self._store_file_state()

    # ----- conversion --------------------------------------------------------------------
    def _file_settings(self):
        preset = self._selected_preset() or {}
        index_row = self._file_row("Index使用率")
        index_path = str(preset.get("index_path") or "")
        return FileSettings(
            model_path=str(preset.get("model_path") or ""),
            index_path=index_path if index_row.isEnabled() else "",
            pitch=int(self._file_row("ピッチ").value_box.value()),
            f0method=self._file_algorithm(),
            index_rate=float(index_row.value_box.value()) if index_row.isEnabled() else 0.0,
            rms_mix_rate=float(self._file_row("音量バランス").value_box.value()),
            protect=strength_to_protect(self._file_row("子音・息の保護").value_box.value()),
            filter_radius=FILTER_SIZES[self._file_row("音高の平滑化").value_box.value()],
            resample_sr=self._file_sample_rate(),
            output_format=self._file_output_format(),
            video_format=self._file_video_format(),
            dpdfnet_enabled=self.file_noise_checks['dpdfnet_enabled'].isChecked(),
            output_noise_cancel=self.file_noise_checks['output_noise_cancel'].isChecked(),
        )

    def _file_model_problem(self):
        if os.environ.get(compute_backend.ENV_BLOCKED):
            return compute_backend.UNAVAILABLE
        if compute_backend.active_backend() == compute_backend.WINDOWS_ML and self._file_algorithm() != 'rmvpe':
            return compute_backend.UNSUPPORTED_WINML
        preset = self._selected_preset()
        if preset is None:
            return "モデルを選択してください。"
        if not Path(str(preset.get("model_path") or "")).is_file():
            return "モデルファイルが見つかりません。"
        index_path = str(preset.get("index_path") or "").strip()
        if (index_path and self._file_row("Index使用率").value_box.value() > 0
                and not Path(index_path).is_file()):
            return MISSING_INDEX
        return ""

    def _file_problem(self):
        problem = self._file_model_problem()
        if problem:
            return problem
        if not self.file_list.count():
            return "変換するファイルを追加してください。"
        if not self._file_export_dir:
            return "書き出し先を選択してください。"
        if self._file_output_format() not in OUTPUT_FORMATS:
            return "出力音声形式に対応していません: " + self._file_output_format()
        if not self.file_format_combo.count():
            return "対応する音声形式がありません。"
        if self.file_preflight.is_running:
            return "メディアの検査が終わるまでお待ちください。"
        for index in range(self.file_list.count()):
            item = self.file_list.item(index)
            inspection = self._file_inspections.get(item.data(PATH_ROLE))
            if item.data(STATUS_ROLE) == "checking" or inspection is None:
                return "メディアの検査が終わるまでお待ちください。"
            if inspection.error:
                return Path(item.data(PATH_ROLE)).name + ": " + tr(inspection.error)
        return ""

    def on_file_convert_clicked(self):
        if self.file_conversion.is_running:
            self.file_conversion.cancel()
            self._file_cancelling = True
            self._sync_file_controls()
            self._render_file_status()
            return
        problem = self._file_problem()
        if problem:
            AppMessageDialog("ファイル変換", problem, self).exec()
            return
        try:
            Path(self._file_export_dir).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            from error_text import describe_error
            AppMessageDialog("書き出し先を作成できません", tr(describe_error(exc)), self).exec()
            return
        settings = self._file_settings()
        sources = self._file_paths()
        targets = plan_targets(sources, self._file_export_dir, (self._selected_preset() or {}).get("name"),
                               settings.output_format, settings.video_format,
                               {p for p, r in self._file_inspections.items() if r.info and r.info.video_codecs})
        for index in range(self.file_list.count()):
            item = self.file_list.item(index)
            item.setData(STATUS_ROLE, "")
            item.setData(DETAIL_ROLE, "")
        self._file_results = {"done": 0, "failed": 0, "total": len(sources)}
        self._file_current = 0
        self._file_cancelling = False
        self._file_failure = ""
        self._conversion_percent = 0
        jobs = [FileJob(source, target, 'all', source_stamp=self._file_inspections[source].info.stamp)
                for source, target in zip(sources, targets)]
        if not self.file_conversion.start(jobs, settings):
            return
        self._file_job_preset_id = self.selected_preset_id
        self._refresh_file_items()
        self._render_file_status()

    def _on_file_started(self, index, total, source):
        del source
        self._file_current = index + 1
        item = self.file_list.item(index)
        if item is not None:
            item.setData(STATUS_ROLE, "converting")
            self.file_list.scrollToItem(item)
        self._refresh_file_items()
        self._render_file_status()

    def _on_file_finished(self, index, target, error):
        item = self.file_list.item(index)
        key = "failed" if error else "done"
        self._file_results[key] += 1
        if item is not None:
            if error:
                # Workers log the exception. Keep only the translatable cause,
                # not the raw exception or an OS path already shown on the row.
                from error_text import FILE_ACCESS_DENIED, FILE_IN_USE, FILE_NOT_FOUND, FILE_IO_FAILED
                head, sep, _ = error.partition(": ")
                if sep and head in (FILE_ACCESS_DENIED, FILE_IN_USE, FILE_NOT_FOUND, FILE_IO_FAILED):
                    error = head + "。"
                if not is_catalog_message(error):
                    error = "音声処理に失敗しました。詳細はログを確認してください。"
            item.setData(STATUS_ROLE, key)
            item.setData(DETAIL_ROLE, error or target)
        self._refresh_file_items()
        self._render_file_status()

    def _on_file_conversion_failed(self, message):
        self._file_failure = message

    def _on_file_conversion_finished(self, cancelled):
        self._file_job_preset_id = None
        if getattr(self, "_file_shutting_down", False):
            return
        for index in range(self.file_list.count()):
            item = self.file_list.item(index)
            if item.data(STATUS_ROLE) == "converting":
                item.setData(STATUS_ROLE, "")
        self._file_cancelling = False
        results = self._file_results
        if cancelled:
            self._file_last = "cancelled"
        elif self._file_failure:
            self._file_last = "failed"
        elif results["failed"]:
            self._file_last = "partial" if results["done"] else "all_failed"
        else:
            self._file_last = "finished"
        self._refresh_file_items()
        self._render_file_status()
        if self._offer_compute_recovery() or cancelled:
            return
        if self._file_failure:
            AppMessageDialog("ファイル変換を開始できませんでした", tr(self._file_failure), self).exec()
        elif results["failed"]:
            title = ("一部のファイルを変換できませんでした" if results["done"]
                     else "ファイルを変換できませんでした")
            reason = self.file_list.item(0).data(DETAIL_ROLE) if self.file_list.count() == 1 else ""
            AppMessageDialog(title, tr(reason or "一覧で失敗したファイルを選択すると、原因を確認できます。"),
                             self).exec()
        else:
            summary = tr("{done} 件のファイルを書き出しました").format(done=results["done"])
            # The footer shows progress instead of notifications while a batch runs.
            if getattr(self.file_conversion.engine, "dpdfnet_cpu_fallback", False) is True:
                self._on_dpdfnet_fallback(summary)
            else:
                self.statusBar().showMessage(summary, 6000)

    def _on_conversion_preparing(self, component):
        if not self.file_conversion.is_running or getattr(self, '_file_shutting_down', False):
            return
        self._conversion_model = {'hubert': 'HuBERT', 'rmvpe': 'RMVPE', 'synth': 'RVC'}.get(component, '')
        self._show_conversion_progress()

    def _on_conversion_progress(self, percent):
        if not self.file_conversion.is_running or getattr(self, '_file_shutting_down', False):
            return
        self._conversion_percent = min(100, max(self._conversion_percent, percent))
        self._show_conversion_progress()

    def _show_conversion_progress(self):
        percent = self._conversion_percent
        if getattr(self, '_text_mode', False):
            mode = getattr(self, '_text_job_mode', 'full')
            if mode == 'preview':
                stage = 'TTS'
            elif mode == 'reuse':
                stage = 'RVC'
            else:
                stage = 'TTS   1 / 2' if self._text_status == '音声合成中…' else 'RVC   2 / 2'
        else:
            results = self._file_results
            total = max(1, results['total'])
            done = results['done'] + results['failed']
            percent = max(percent, 100 * done // total)
            stage = f'{max(1, self._file_current)} / {total}'
        if getattr(self, '_conversion_model', ''):
            stage = self._conversion_model + ' ' + tr('読み込み中…')
        self.file_progress_label.setText(f'{stage}    ·    {percent}%')
        self.file_progress_bar.setValue(percent)

    def _render_file_status(self):
        if not self._file_mode_active():
            return
        running = self.file_conversion.is_running
        results = getattr(self, "_file_results", None)
        if running:
            name = "キャンセル中…" if getattr(self, "_file_cancelling", False) else "ファイル変換中"
            self._show_conversion_progress()
        else:
            name = {"finished": "変換完了", "cancelled": "キャンセルしました",
                    "partial": "一部失敗", "all_failed": "変換失敗",
                    "failed": "エラー"}.get(getattr(self, "_file_last", ""), "待機中")
            if results:
                self.file_progress_label.set_formatted_text(
                    "完了 {done} / 失敗 {failed}", done=results["done"], failed=results["failed"])
            else:
                self.file_progress_label.setText("")
        self.footer_status_label.setText(name)
        self._render_footer_notice()
        successful = (not running and getattr(self, '_file_last', '') == 'finished'
                      and results and results['total'] > 0
                      and results['done'] == results['total'] and not results['failed'])
        if successful:
            self.footer_status_label.set_formatted_text('{check} {status}', check='\u2713', status=tr(name))
        self.file_progress_bar.setVisible(running)
        if successful:
            self.file_progress_bar.setValue(100)
        self._sync_file_controls()

    def _sync_file_controls(self, *args):
        del args
        if getattr(self, "file_card_frame", None) is None:
            return
        running = self.file_conversion.is_running
        for control in (self.file_add_button, self.file_export_button, self.file_format_combo, self.file_rate_combo):
            control.setEnabled(not running)
        self.file_list.editable = not running
        self.file_list.refresh_empty_state()
        self._show_file_inspection()
        self.file_video_combo.setEnabled(not running and self._has_file_video())
        for control in self.file_noise_checks.values():
            control.setEnabled(not running)
        self.file_remove_button.setEnabled(not running and bool(self.file_list.selectedItems()))
        self.file_clear_button.setEnabled(not running and self.file_list.count() > 0)
        self.file_convert_button.setText("キャンセル" if running else "変換開始")
        problem = "" if running else self._file_problem()
        self.file_convert_button.setToolTip(problem or ("ファイル変換を中止します。" if running else "ファイル変換を開始します。"))
        self.file_convert_button.setEnabled(not getattr(self, "_file_cancelling", False) and not problem)
        self.file_convert_button.setProperty("buttonKind", "Outlined" if running else "Primary")
        self.file_convert_button.style().unpolish(self.file_convert_button)
        self.file_convert_button.style().polish(self.file_convert_button)
        bar = getattr(self, "title_bar", None)
        if bar is not None:
            bar.file_button.setEnabled(not running)

    def confirm_quit_during_file_conversion(self):
        """Before the app really quits: True when nothing is converting or the user agrees to stop."""
        controller = getattr(self, "file_conversion", None)
        if controller is None or not controller.is_running:
            return True
        dialog = AppMessageDialog("ファイル変換中",
                                  "ファイルを変換しています。終了すると、変換中のファイルは保存されません。\n終了しますか？",
                                  self, confirm=True)
        dialog.setFixedSize(480, 290)
        return bool(dialog.exec())

    def shutdown_file_conversion(self):
        inspector = getattr(self, "file_preflight", None)
        if inspector is not None:
            inspector.shutdown()
        controller = getattr(self, "file_conversion", None)
        if controller is not None:
            self._file_shutting_down = True  # the late finished signal must not open dialogs while quitting
            controller.shutdown()

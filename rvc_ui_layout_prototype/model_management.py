"""Staged editing of existing per-model snapshots, without touching live audio."""
from copy import deepcopy
import math

from PySide6.QtCore import Qt, QSignalBlocker, QEvent, QCoreApplication, QSize, QRectF
from PySide6.QtGui import QIcon, QPixmap, QPainter, QPainterPath
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout,
                               QTableWidget, QTableWidgetItem, QHeaderView, QScrollArea, QLineEdit, QFrame,
                               QStackedWidget, QToolButton)

from window_presentation import PreparedDialog, dialog_height_limit
from ui_i18n import LocalLabel, tr, retranslate_tree, ALGORITHM_TOOLTIP
from widgets import (button, checkbox, combo_box, slider_row, AppMessageDialog, avatar, FilePickerRow,
                     cover_source_rect, RoundedMenu)
from file_dialog_style import NavigationIcon
from settings_widgets import BackupTable, TableFrame, EqualTabBar
from model_settings import (factory_settings, restore_settings, encode_settings,
                            GENERAL_PARAMETER_ROWS, PERFORMANCE_PARAMETER_ROWS)
from rvc_ui_layout_prototype.realtime_timing import FADE_KEY, LOOKAHEAD_KEY
from fade_modes import MODE_KEY
from fade_controls import FadeControls
from sample_models import is_sample
from file_denoise import NOISE_CONTROLS


EDIT_KEYS = ('hidden', 'settings', 'file_settings', 'name', 'icon_path')


def apply_model_edits(presets, changes):
    """Merge only edited fields; reject stale edits instead of overwriting new saves."""
    updated = deepcopy(presets)
    by_id = {item['id']: item for item in updated}
    for model_id, change in (changes or {}).items():
        item = by_id.get(model_id)
        if item is None:
            raise ValueError('モデル一覧が変更されました。設定を開き直してください。')
        before, after = change['before'], change['after']
        if is_sample(item) and any(key in after for key in ('name', 'icon_path')):
            raise ValueError('モデル一覧が変更されました。設定を開き直してください。')
        for key, value in after.items():
            if key not in EDIT_KEYS or item.get(key) != before.get(key):
                raise ValueError('保存設定が変更されました。設定を開き直してください。')
            if key == 'name' and (not isinstance(value, str) or not value.strip()):
                raise ValueError('モデル名を入力してください。')
            if value is None or (key == 'hidden' and not value):
                item.pop(key, None)
            else:
                item[key] = deepcopy(value)
    return updated


def initial_snapshot(preset, key):
    saved = preset.get(key)
    if key == 'settings':
        return encode_settings(restore_settings(saved, factory_settings()))
    from file_conversion import FILE_GENERAL_ROWS, FILE_PERFORMANCE_ROWS, SHARED_PARAMETERS
    values = {'parameters': {row[0]: row[5] for row in FILE_GENERAL_ROWS + FILE_PERFORMANCE_ROWS},
              'algorithm': 'rmvpe', 'dpdfnet_enabled': False, 'output_noise_cancel': False}
    if (isinstance(saved, dict) and type(saved.get('version')) is int
            and saved['version'] == 1 and isinstance(saved.get('values'), dict)):
        values.update({key: deepcopy(value) for key, value in saved['values'].items()
                       if key in ('parameters', 'algorithm')})
        for key, _, _ in NOISE_CONTROLS:
            values[key] = saved['values'].get(key) is True
    else:
        realtime = restore_settings(preset.get('settings'), factory_settings())
        for name in SHARED_PARAMETERS:
            values['parameters'][name] = realtime['parameters'][name]
    return {'version': 1, 'values': values}


def model_thumbnail(path, size=32):
    source = QPixmap(path) if path else QPixmap()
    result = QPixmap(size, size)
    result.fill(Qt.transparent)
    painter = QPainter(result)
    painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    bounds = QRectF(0, 0, size, size)
    clip = QPainterPath()
    clip.addRoundedRect(bounds, 6, 6)
    if source.isNull():
        from icon_assets import paint_placeholder
        paint_placeholder(painter, bounds, clip, 1.0)
    else:
        painter.setClipPath(clip)
        painter.drawPixmap(bounds, source, cover_source_rect(source, bounds))
    painter.end()
    return QIcon(result)


class SnapshotPage(QWidget):
    def __init__(self, preset, key, parent):
        super().__init__(parent)
        self.key = key
        self.snapshot = initial_snapshot(preset, key)
        values = self.snapshot['values']
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self._wheel_controls = set()
        scroll = self.scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        import design_tokens
        scroll.setStyleSheet(
            'QScrollArea { background: transparent; border: none; } '
            'QScrollBar:vertical { background: transparent; width: 6px; margin: 0; } '
            f'QScrollBar::handle:vertical {{ background: {design_tokens.PRIMARY}; border-radius: 3px; min-height: 30px; }} '
            'QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; } '
            'QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }')
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setSpacing(12)
        if key == 'settings':
            from main_window import PARAMETER_TOOLTIPS
            specs = GENERAL_PARAMETER_ROWS + PERFORMANCE_PARAMETER_ROWS
            algorithms = ('rmvpe', 'pm', 'harvest', 'crepe', 'fcpe')
        else:
            from file_mode import PARAMETER_TOOLTIPS
            from file_conversion import FILE_GENERAL_ROWS, FILE_PERFORMANCE_ROWS, FILE_ALGORITHMS, file_algorithm
            specs = FILE_GENERAL_ROWS + FILE_PERFORMANCE_ROWS
            algorithms = FILE_ALGORITHMS
            values['algorithm'] = file_algorithm(values.get('algorithm'))
        self.rows = {}
        parameters = values.get('parameters', {})
        if not isinstance(parameters, dict):
            parameters = {}
        for spec in specs:
            row = slider_row(*spec, available_width=510, label_width=158)
            value = parameters.get(spec[0], spec[5])
            try:
                valid = type(value) in (int, float) and math.isfinite(value)
            except OverflowError:
                valid = False
            if valid:
                value = min(spec[3], max(spec[2], value))
                row.value_box.setValue(int(value) if spec[1] == 'int' else value)
            self.rows[spec[0]] = row
            if spec[0] == '音高の平滑化':
                row.value_box.set_labels(('オフ', '弱', '中', '強'))
            elif spec[0] == '子音・息の保護':
                row.value_box.set_zero_label('オフ')
            tip = PARAMETER_TOOLTIPS.get(spec[0], '')
            row.setProperty('i18n_toolTip', tip)
            row.setToolTip(tr(tip))
            row.title_label.setToolTip(tip)
            for control in (row.slider, row.value_box, row.value_box.lineEdit()):
                self._wheel_controls.add(control)
                control.installEventFilter(self)
        self.algorithm = combo_box(list(algorithms), 240)
        self.algorithm.setCurrentText(values.get('algorithm', 'rmvpe'))
        self.algorithm.setToolTip(ALGORITHM_TOOLTIP)
        self.flags = {}
        if key == 'settings':
            flag_tips = {
                'dpdfnet_enabled': 'RVC変換前のマイク入力をAIでノイズ除去します。\nノイズゲート・出力ノイズ除去とは別の機能です。それぞれ個別に有効・無効を切り替えます。',
                'output_noise_cancel': '変換後の音声に残るノイズを抑えます。\nノイズゲート・AI入力ノイズ除去とは別の機能です。それぞれ個別に有効・無効を切り替えます。',
                'vocoder': '音声ブロックのつなぎ目を位相補正します。追加の計算が必要です。\nフェード長が0.04秒を超えると、声が二重に聞こえたり前後ににじんだりすることがあります。その場合はフェード長を短くするか、ボコーダーをオフにしてください。',
            }
            for field, text in (('dpdfnet_enabled', 'AI入力ノイズ除去'),
                                ('output_noise_cancel', '出力ノイズキャンセル'), ('vocoder', '位相補正')):
                control = checkbox('')
                control.setChecked(bool(values.get(field)))
                control.setProperty('i18n_accessibleName', text)
                control.setAccessibleName(tr(text))
                control.setToolTip(flag_tips[field])
                self.flags[field] = control
                control.setText(text)
        else:
            for field, text, tip in NOISE_CONTROLS:
                control = checkbox(text, values.get(field) is True)
                control.setToolTip(tip)
                self.flags[field] = control
        if key == 'settings':
            self._section(layout, 'オーディオ')
            layout.addWidget(self.rows['ノイズゲート'])
            layout.addWidget(self.flags['output_noise_cancel'])
            layout.addWidget(self.flags['dpdfnet_enabled'])
        self._section(layout, '一般設定', self.algorithm)
        general = GENERAL_PARAMETER_ROWS if key == 'settings' else FILE_GENERAL_ROWS + FILE_PERFORMANCE_ROWS
        for spec in general:
            if spec[0] != 'ノイズゲート':
                layout.addWidget(self.rows[spec[0]])
        if key == 'file_settings':
            self._section(layout, 'オーディオ')
            for field, _, _ in NOISE_CONTROLS:
                layout.addWidget(self.flags[field])
        if key == 'settings':
            self._section(layout, '性能設定')
            for title in ('サンプリング長さ', 'プロセス数', FADE_KEY):
                layout.addWidget(self.rows[title])
            layout.addWidget(self.rows[LOOKAHEAD_KEY])
            fade_options = QWidget()
            fade_options_layout = QHBoxLayout(fade_options)
            fade_options_layout.setContentsMargins(0, 0, 0, 0)
            fade_options_layout.addWidget(self.flags['vocoder'])
            self.integrated_fade_check = checkbox('フェード分離(BETA)', False)
            fade_options_layout.addWidget(self.integrated_fade_check)
            fade_options_layout.addStretch()
            layout.addWidget(fade_options)
            layout.addWidget(self.rows['追加推論時間'])
            self.fade_controls = FadeControls(self.rows[FADE_KEY], self.rows[LOOKAHEAD_KEY],
                                              self.integrated_fade_check, values, self)
        layout.addStretch()
        scroll.setWidget(body)
        body.setAutoFillBackground(False)
        root.addWidget(scroll, 1)
        self._parameter_tooltips = PARAMETER_TOOLTIPS
        self.algorithm.currentTextChanged.connect(self._sync_availability)
        self.rows['Index使用率'].value_box.valueChanged.connect(self._sync_availability)
        self._sync_availability()
        retranslate_tree(self)

    def _section(self, layout, title, control=None):
        divider = QFrame()
        import design_tokens
        divider.setFixedHeight(1)
        divider.setStyleSheet(f'background: {design_tokens.BORDER}; border: none;')
        layout.addWidget(divider)
        header = QHBoxLayout()
        heading = LocalLabel(title)
        heading.setObjectName('SnapshotSectionTitle')
        font = heading.font()
        font.setBold(True)
        heading.setFont(font)
        header.addWidget(heading)
        header.addStretch()
        if control is not None:
            control.setFixedWidth(140)
            header.addWidget(control)
        layout.addLayout(header)

    def _sync_availability(self, *args):
        for title in ('プロセス数', '音高の平滑化'):
            row = self.rows.get(title)
            if row is not None:
                row.setEnabled(self.algorithm.currentText() == 'harvest')
        protect = self.rows.get('子音・息の保護')
        if protect is not None:
            protect.setEnabled(self.rows['Index使用率'].value_box.value() > 0)
            tip = (self._parameter_tooltips['子音・息の保護'] if protect.isEnabled()
                   else 'インデックス使用率が0の場合は適用されません。')
            protect.setProperty('i18n_toolTip', tip)
            protect.setToolTip(tr(tip))
            protect.title_label.setToolTip(tip)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Wheel and watched in self._wheel_controls:
            # Keep native pixel/angle scrolling; never change a setting with the wheel.
            QCoreApplication.sendEvent(self.scroll.viewport(), event)
            return True
        return super().eventFilter(watched, event)

    def result_snapshot(self):
        result = deepcopy(self.snapshot)
        values = result['values']
        values['parameters'] = dict(values['parameters']) if isinstance(values.get('parameters'), dict) else {}
        values['parameters'].update({name: row.value_box.value() for name, row in self.rows.items()})
        if self.key == 'settings':
            values['parameters'].update(self.fade_controls.parameters())
            values[MODE_KEY] = self.fade_controls.memory()
        values['algorithm'] = self.algorithm.currentText()
        values.update({name: control.isChecked() for name, control in self.flags.items()})
        return result


class SnapshotEditor(PreparedDialog):
    def __init__(self, preset, key, parent):
        super().__init__(parent)
        self.setWindowTitle(tr('保存設定の編集'))
        self.resize(590, min(680, dialog_height_limit(self)))
        self.setMinimumWidth(590)
        self.initial_key = key
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        identity = QHBoxLayout()
        identity.setSpacing(16)
        self.preview_avatar = avatar(72, preset.get('icon_path', ''))
        identity.addWidget(self.preview_avatar)
        fields = QVBoxLayout()
        fields.addWidget(LocalLabel('モデル名'))
        self.name_edit = QLineEdit(preset.get('name', ''))
        self.name_edit.setMinimumHeight(36)
        self.name_edit.setAccessibleName(tr('モデル名'))
        self.name_edit.setStyleSheet(
            'QLineEdit { background: #F7F8FA; border: 1px solid #DFE4EC; border-radius: 10px; '
            'color: #202C3E; font-size: 13px; padding: 0 12px; } '
            'QLineEdit:focus { border-color: #202F49; }')
        self.name_edit.setToolTip('表示名と画像は実時間・ファイル変換で共通です。モデルファイルは変更しません。')
        fields.addWidget(self.name_edit)
        identity.addLayout(fields, 1)
        root.addLayout(identity)
        self.icon_picker = FilePickerRow('アイコン画像', '画像ファイル (*.png *.jpg *.jpeg *.webp)',
                                         preset.get('icon_path', ''), self, allow_clear=True)
        self.icon_picker.hide()
        self.icon_picker.pathChanged.connect(self.preview_avatar.set_icon)
        self.preview_avatar.setCursor(Qt.PointingHandCursor)
        tip = '画像をクリックして変更します。右クリックで画像の指定を解除できます。'
        self.preview_avatar.setProperty('i18n_toolTip', tip)
        self.preview_avatar.setToolTip(tr(tip))
        self.preview_avatar.installEventFilter(self.icon_picker)
        self.preview_avatar.setContextMenuPolicy(Qt.CustomContextMenu)
        self.preview_avatar.customContextMenuRequested.connect(self._image_menu)
        self.edit_image_button = QToolButton(self.preview_avatar)
        self.edit_image_button.setObjectName('ImageEditBadge')
        self.edit_image_button.setFixedSize(22, 22)
        self.edit_image_button.move(50, 0)
        self.edit_image_button.setIconSize(QSize(15, 15))
        self.edit_image_button.setCursor(Qt.PointingHandCursor)
        self.edit_image_button.setProperty('i18n_toolTip', 'クリックして画像を選択・変更')
        self.edit_image_button.setToolTip(tr('クリックして画像を選択・変更'))
        self.edit_image_button.clicked.connect(self.icon_picker.choose_file)
        from theme_manager import current
        colors = current()
        self.edit_image_button.setStyleSheet(
            f'QToolButton {{ background: {colors["FIELD"]}; color: {colors["TEXT"]}; '
            f'border: 1px solid {colors["BORDER"]}; border-radius: 6px; padding: 0; }}')
        self.edit_image_button.refresh_theme = lambda: self.edit_image_button.setIcon(QIcon(NavigationIcon('edit')))
        self.edit_image_button.refresh_theme()
        if is_sample(preset):
            self.name_edit.setReadOnly(True)
            self.preview_avatar.setEnabled(False)
            self.edit_image_button.setEnabled(False)
        self.mode = EqualTabBar()
        self.mode.setExpanding(False)
        self.mode.setCursor(Qt.PointingHandCursor)
        self.mode.setStyleSheet(EqualTabBar.STYLE)
        self.stack = QStackedWidget()
        self.pages = {}
        self._original_snapshots = {}
        for mode_key in ('settings', 'file_settings'):
            index = self.mode.addTab('')
            self.mode.setTabData(index, mode_key)
            page = SnapshotPage(preset, mode_key, self)
            self.pages[mode_key] = page
            self._original_snapshots[mode_key] = page.result_snapshot()
            self.stack.addWidget(page)
        self.mode.setCurrentIndex(0 if key == 'settings' else 1)
        self.stack.setCurrentIndex(self.mode.currentIndex())
        self.mode.currentChanged.connect(self.stack.setCurrentIndex)
        root.addWidget(self.mode, 0, Qt.AlignLeft)
        root.addWidget(self.stack, 1)
        actions = QHBoxLayout()
        save_hint = LocalLabel('確定するには設定画面で保存してください。')
        save_hint.setObjectName('SettingsHint')
        save_hint.setWordWrap(True)
        actions.addWidget(save_hint, 1)
        cancel = button('キャンセル', 'DialogOutlined', fixed_height=40)
        save = button('編集を反映', 'DialogPrimary', fixed_height=40)
        cancel.setToolTip('この編集を破棄して閉じます。')
        save.setToolTip('編集内容を設定画面に反映します。確定するには設定画面でも保存してください。')
        for item in (cancel, save):
            item.setMinimumWidth(100)
        save.setStyleSheet(
            'QPushButton#DialogPrimary { background: #202F49; border: 1px solid #202F49; color: white; }'
            'QPushButton#DialogPrimary:hover { background: #304565; }'
            'QPushButton#DialogPrimary:pressed { background: #0D172A; }')
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self.accept)
        actions.addWidget(cancel)
        actions.addWidget(save)
        root.addLayout(actions)
        retranslate_tree(self)

    @property
    def key(self):
        return self.mode.tabData(self.mode.currentIndex())

    @property
    def rows(self):
        return self.pages[self.key].rows

    @property
    def algorithm(self):
        return self.pages[self.key].algorithm

    @property
    def flags(self):
        return self.pages[self.key].flags

    @property
    def scroll(self):
        return self.pages[self.key].scroll

    def retranslate(self):
        for index, text in enumerate(('リアルタイム', 'ファイル変換')):
            self.mode.setTabText(index, tr(text))

    def _image_menu(self, point):
        menu = RoundedMenu(self)
        action = menu.addAction(tr('画像の指定を解除'))
        action.setEnabled(bool(self.icon_picker.value()))
        action.triggered.connect(self.icon_picker._choose_or_clear)
        menu.exec(self.preview_avatar.mapToGlobal(point))

    def accept(self):
        if not self.name_edit.text().strip():
            AppMessageDialog('入力が必要です', 'モデル名を入力してください。', self).exec()
            self.name_edit.setFocus()
            return
        super().accept()

    def model_details(self):
        if self.name_edit.isReadOnly():
            return {}
        return {'name': self.name_edit.text().strip(), 'icon_path': self.icon_picker.value()}

    def result_snapshot(self):
        return self.pages[self.key].result_snapshot()

    def edited_snapshots(self):
        snapshots = {key: page.result_snapshot() for key, page in self.pages.items()}
        return {key: value for key, value in snapshots.items()
                if key == self.initial_key or value != self._original_snapshots[key]}


class ModelSettingsPanel(QWidget):
    def __init__(self, window, parent=None):
        super().__init__(parent)
        self._owner = window
        self.original = deepcopy(window.presets)
        self.drafts = deepcopy(window.presets)
        # Replace the legacy sample-wide gate with individual flags on Save only.
        # Opening/cancelling the dialog must neither reveal samples nor write data.
        if not window._sample_models_shown():
            from sample_models import is_sample
            for preset in self.drafts:
                if is_sample(preset):
                    preset['hidden'] = True
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        self.mode = EqualTabBar()
        self.mode.setExpanding(False)
        self.mode.setCursor(Qt.PointingHandCursor)
        for text, key in (('リアルタイム', 'settings'), ('ファイル変換', 'file_settings')):
            index = self.mode.addTab(tr(text))
            self.mode.setTabData(index, key)
        visibility_actions = QHBoxLayout()
        visibility_actions.addWidget(self.mode, 0, Qt.AlignLeft)
        visibility_actions.addStretch()
        self.hide_all_button = button('すべて非表示', 'DialogOutlined', fixed_height=32)
        self.show_all_button = button('すべて再表示', 'DialogOutlined', fixed_height=32)
        self.hide_all_button.setToolTip('変換中のモデルを除き、すべて非表示にします。設定画面で保存すると適用されます。')
        self.show_all_button.setToolTip('すべてのモデルを再表示します。保存済みのホットキーも再び有効になります。設定画面で保存すると適用されます。')
        self.hide_all_button.clicked.connect(lambda: self.set_all_visible(False))
        self.show_all_button.clicked.connect(lambda: self.set_all_visible(True))
        visibility_actions.addWidget(self.hide_all_button)
        visibility_actions.addWidget(self.show_all_button)
        root.addLayout(visibility_actions)
        self.table = BackupTable(columns=3)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(48)
        self.table.setIconSize(QSize(32, 32))
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for column, width in ((1, 66), (2, 140)):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.Fixed)
            self.table.setColumnWidth(column, width)
        self.table.setRowCount(len(self.drafts))
        self.visibility = {}
        for row, preset in enumerate(self.drafts):
            item = QTableWidgetItem(preset.get('name', ''))
            item.setToolTip(preset.get('name', ''))
            item.setData(Qt.UserRole, preset['id'])
            self.table.setItem(row, 0, item)
            cell = QWidget()
            cell.setStyleSheet('background: transparent;')
            box = QHBoxLayout(cell)
            box.setContentsMargins(0, 0, 0, 0)
            control = checkbox('')
            control.setChecked(preset.get('hidden') is not True)
            control.setAccessibleName(preset.get('name', ''))
            control.setToolTip('非表示の間だけホットキーを無効にします。割り当ては保持され、再表示すると再び有効になります。')
            control.toggled.connect(lambda shown, p=preset: p.update(hidden=not shown))
            box.addWidget(control, 0, Qt.AlignCenter)
            self.visibility[preset['id']] = control
            self.table.setCellWidget(row, 1, cell)
        root.addWidget(TableFrame(self.table), 1)
        self.table.setObjectName('BackupTable')
        actions = QHBoxLayout()
        self.edit_button = button('設定を編集', 'DialogOutlined', fixed_height=40)
        self.delete_button = button('設定を削除', 'DialogOutlined', fixed_height=40)
        self.edit_button.setToolTip('モデル名・画像と、このモードの保存設定を編集します。実行中の変換には適用しません。')
        self.delete_button.setToolTip('このモードの保存設定だけを削除します。モデルは削除しません。')
        for widget in (self.edit_button, self.delete_button):
            actions.addWidget(widget)
        actions.addStretch()
        root.addLayout(actions)
        self.mode.currentChanged.connect(self.refresh)
        self.table.itemSelectionChanged.connect(self.refresh)
        self.edit_button.clicked.connect(self.edit_snapshot)
        self.delete_button.clicked.connect(self.delete_snapshot)
        self.table.cellDoubleClicked.connect(lambda row, col: self.edit_snapshot() if col != 1 else None)
        if self.drafts:
            self.table.selectRow(0)
        self.refresh()

    def retranslate(self):
        for index, text in enumerate(('リアルタイム', 'ファイル変換')):
            self.mode.setTabText(index, tr(text))
        self.refresh()

    def set_all_visible(self, visible):
        for preset in self.drafts:
            if not visible and self._owner._preset_in_use(preset['id']):
                continue
            self.visibility[preset['id']].setChecked(visible)

    def settings_key(self):
        return self.mode.tabData(self.mode.currentIndex())

    def selected(self):
        row = self.table.currentRow()
        return self.drafts[row] if 0 <= row < len(self.drafts) else None

    def refresh_theme(self):
        self.refresh()

    def refresh(self):
        from theme_manager import is_dark
        blocker = QSignalBlocker(self.table)
        self.table.setHorizontalHeaderLabels([tr(t) for t in ('モデル名', '表示', '変換設定')])
        key = self.settings_key()
        for row, preset in enumerate(self.drafts):
            name = self.table.item(row, 0)
            name.setText(preset.get('name', ''))
            name.setToolTip(preset.get('name', ''))
            path = preset.get('icon_path', '')
            if name.data(Qt.UserRole + 1) != path or name.data(Qt.UserRole + 2) != is_dark():
                name.setIcon(model_thumbnail(path))
                name.setData(Qt.UserRole + 1, path)
                name.setData(Qt.UserRole + 2, is_dark())
            self.visibility[preset['id']].setAccessibleName(preset.get('name', ''))
            item = QTableWidgetItem(tr('保存済み' if preset.get(key) else '未保存'))
            item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row, 2, item)
        preset = self.selected()
        saved = bool(preset and preset.get(key))
        self.edit_button.setText('設定を編集' if saved else '設定を作成')
        self.edit_button.setEnabled(preset is not None)
        self.delete_button.setEnabled(saved)
        self.hide_all_button.setEnabled(bool(self.drafts))
        self.show_all_button.setEnabled(bool(self.drafts))

    def edit_snapshot(self):
        preset = self.selected()
        if preset is None:
            return
        key = self.settings_key()
        dialog = SnapshotEditor(preset, key, self)
        try:
            if dialog.exec():
                preset.update(dialog.edited_snapshots())
                preset.update(dialog.model_details())
                self.refresh()
        finally:
            dialog.deleteLater()

    def delete_snapshot(self):
        preset = self.selected()
        if preset is None:
            return
        if AppMessageDialog('保存設定の削除', 'このモードの保存設定を削除しますか？モデルは削除されません。', self, confirm=True, confirm_text='設定を削除').exec():
            preset.pop(self.settings_key(), None)
            self.refresh()

    def changes(self):
        result = {}
        for original, draft in zip(self.original, self.drafts):
            keys = [key for key in EDIT_KEYS if original.get(key) != draft.get(key)
                    and not (key == 'hidden' and not original.get(key) and not draft.get(key))]
            if keys:
                result[original['id']] = {
                    'before': {key: deepcopy(original.get(key)) for key in keys},
                    'after': {key: deepcopy(draft.get(key)) for key in keys}}
        return result

"""Text-to-RVC UI preview. No TTS imports, downloads, workers or inference.

Uses the existing offline RVC settings and switching guards. Text/engine options
are session drafts; synthesis will be wired separately. Do not claim an engine
is installed merely because its UI option exists.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QFileDialog, QGridLayout,
                               QHBoxLayout, QPlainTextEdit, QSizePolicy, QVBoxLayout, QWidget)

from design_tokens import BORDER, FIELD, PRIMARY, TEXT, WHITE
from file_mode import FileModeActions, CARD_MARGINS, _translated_combo
from ui_i18n import tr, retranslate_tree
from widgets import button, label, slider_row
from rvc_ui_layout_prototype import app_environment


ENGINES = ('MeloTTS', 'Qwen3-TTS 0.6B', 'Chatterbox Multilingual', 'Qwen3-TTS 1.7B')
QWEN_VOICES = ('Sohee', 'Vivian', 'Serena', 'Uncle_Fu', 'Dylan', 'Eric', 'Ryan', 'Aiden', 'Ono_Anna')
LANGUAGES = ('한국어', 'English', '日本語', '中文')
STYLES = ('標準', '会話', 'ナレーション')
EMOTIONS = ('標準', '穏やか', '喜び', '悲しみ', '怒り')
INTONATIONS = ('標準', '柔らかく', '生き生きと')
TEMPOS = ('標準', 'ゆっくり', '速く')
PREVIEW_NOTE = 'UIプレビューです。音声生成はまだ接続されていません。'
CAPABILITY_NOTES = (
    'MeloTTS：速度を数値で調整できます。感情の指示には対応していません。',
    'Qwen 0.6B：話者を選択できます。口調・感情・抑揚の指示には対応していません。',
    'Chatterbox：表現の強さと参照音声を設定できます。感情名や正確な速度倍率の指定には対応していません。',
    'Qwen 1.7B：口調・感情・抑揚・速さを指示できます。追加モデルが必要です。',
)


class TextPanel(QWidget):
    """Capability-aware draft editor, using the client's combos/sliders/theme."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._engine_drafts = {}
        self._active_engine = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*CARD_MARGINS)
        layout.setSpacing(10)
        layout.addWidget(label('Text to RVC', 'SectionTitle'))
        self.editor = QPlainTextEdit()
        self.editor.setProperty('i18n_placeholderText', '読み上げたい文章を入力してください。')
        self.editor.setObjectName('tts_text')
        self.editor.setMinimumHeight(140)
        self.editor.setStyleSheet(
            f'QPlainTextEdit {{ background: {FIELD}; color: {TEXT}; border: 1px solid {BORDER};'
            f' border-radius: 13px; padding: 12px; selection-background-color: {PRIMARY};'
            f' selection-color: {WHITE}; font-size: 13px; }}')
        layout.addWidget(self.editor, 1)
        engine_row = QHBoxLayout()
        engine_row.addWidget(label('TTSエンジン', 'SubText'))
        self.engine = _translated_combo(ENGINES, 252)
        self.engine.setProperty('matchPopupWidth', True)
        self.engine.setProperty('i18n_toolTip', 'エンジンごとに対応する設定が異なります。選択だけではダウンロードや音声生成は始まりません。')
        self.engine.setToolTip('エンジンごとに対応する設定が異なります。選択だけではダウンロードや音声生成は始まりません。')
        engine_row.addWidget(self.engine)
        layout.addLayout(engine_row)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        self.controls = {}
        for index, (key, title, choices) in enumerate((
            ('language', '読み上げ言語', LANGUAGES),
            ('voice', 'TTS話者', ('KR',)),
            ('style', '口調', STYLES), ('emotion', '感情', EMOTIONS),
            ('intonation', '抑揚', INTONATIONS), ('tempo', '話す速さ', TEMPOS),
        )):
            title_label = label(title, 'SubText')
            combo = _translated_combo(choices, None)
            combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            combo.setProperty('matchPopupWidth', True)
            combo.setAccessibleName(tr(title))
            grid.addWidget(title_label, (index // 2) * 2, index % 2)
            grid.addWidget(combo, (index // 2) * 2 + 1, index % 2)
            self.controls[key] = (title_label, combo)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        self.speed = slider_row('速度', 'float', .5, 2., .05, 1., decimals=2,
                                available_width=378, label_width=90)
        self.speed.setToolTip('MeloTTSの速度倍率です。1.00で標準の速さになります。')
        self.expression = slider_row('表現の強さ', 'float', 0., 1., .05, .5, decimals=2,
                                     available_width=378, label_width=90)
        self.expression.setToolTip('Chatterboxの表現の強さです。高くすると話す速さも変わる場合があります。')
        layout.addWidget(self.speed)
        layout.addWidget(self.expression)
        self.reference_path = ''
        self.reference = button('参照音声を選択', 'Outlined', fixed_height=38)
        self.reference.setToolTip('口調の参考にする音声を選択します。最終的な声は左側のRVCモデルで変換します。右クリックで選択を解除できます。')
        self.reference.clicked.connect(self._choose_reference)
        self.reference.setContextMenuPolicy(Qt.CustomContextMenu)
        self.reference.customContextMenuRequested.connect(lambda _: self._set_reference(''))
        layout.addWidget(self.reference)
        self.note = label('', 'SubText')
        self.note.setWordWrap(True)
        self.note.setMinimumHeight(42)
        layout.addWidget(self.note)
        self.preview = label(PREVIEW_NOTE, 'SubText')
        self.preview.setWordWrap(True)
        layout.addWidget(self.preview)
        self.engine.currentIndexChanged.connect(self._engine_changed)
        self._engine_changed(0)
        self.retranslate()

    def _choose_reference(self):
        path, _ = QFileDialog.getOpenFileName(self, tr('参照音声を選択'), self.reference_path,
                                              'Audio (*.wav *.flac *.mp3 *.ogg *.m4a)')
        if path:
            self._set_reference(path)

    def _set_reference(self, path):
        self.reference_path = path
        self.reference.setText('参照音声を変更' if path else '参照音声を選択')
        self.reference.setAccessibleDescription(path)

    def _engine_changed(self, index):
        if self._active_engine is not None:
            self._engine_drafts[self._active_engine] = {
                key: combo.currentIndex() for key, (_, combo) in self.controls.items()}
        self._active_engine = index
        voice = self.controls['voice'][1]
        voice.clear()
        voice.addItems(QWEN_VOICES if index in (1, 3) else ('KR',) if index == 0 else (tr('標準'),))
        if index == 2:
            voice.setItemData(0, '標準', Qt.UserRole + 5)
        for key, (title, combo) in self.controls.items():
            supported = (key == 'language' and index != 0 or key == 'voice' and index in (1, 3)
                         or key in ('style', 'emotion', 'intonation', 'tempo') and index == 3)
            combo.setEnabled(supported)
            title.setEnabled(supported)
            # Keep simple engines compact rather than showing four unusable knobs.
            visible = key in ('language', 'voice') or index == 3
            title.setVisible(visible)
            combo.setVisible(visible)
            combo.setCurrentIndex(self._engine_drafts.get(index, {}).get(key, 0))
            tip = ('自然言語で指定するため、指示への従い方にはばらつきがあります。' if index == 3
                   and key in ('style', 'emotion', 'intonation', 'tempo') else CAPABILITY_NOTES[index])
            combo.setProperty('i18n_toolTip', tip)
            combo.setToolTip(tr(tip))
        self.speed.setVisible(index == 0)
        self.expression.setVisible(index == 2)
        self.reference.setVisible(index == 2)
        self.note.setText(CAPABILITY_NOTES[index])

    def retranslate(self):
        self.editor.setPlaceholderText(tr('読み上げたい文章を入力してください。'))
        self.editor.setAccessibleName(tr('読み上げテキスト'))
        for title, combo in self.controls.values():
            combo.setAccessibleName(title.text())


class TextModeActions(FileModeActions):
    """An offline UI mode; reuse file-mode guards and RVC parameter editor."""
    def select_conversion_mode(self, mode):
        if mode == 'text':
            return self.enter_text_mode()
        if mode == 'file':
            return self.enter_file_mode()
        if mode == 'realtime':
            return self.leave_file_mode()
        return False

    def enter_text_mode(self):
        if not app_environment.PROFILE.development:
            return False
        if getattr(self, '_text_mode', False):
            return True
        if QApplication.activeModalWidget() is not None or getattr(self, '_mini_mode', False):
            return False
        if self._file_mode_active() and self.file_conversion.is_running:
            return False
        # Keep the existing stop/cancel confirmation and model-release safeguards.
        if not self._file_mode_active() and not super().enter_file_mode(destination='Text to RVC'):
            return False
        if not hasattr(self, 'text_card_frame'):
            self.text_card_frame = TextPanel(self.content_wrapper)
            self.text_footer_group = QWidget(self.footer_frame)
            row = QHBoxLayout(self.text_footer_group)
            row.setContentsMargins(0, 0, 0, 0)
            self.text_generate_button = button('音声を生成', 'Outlined', enabled=False)
            self.text_generate_button.setToolTip(PREVIEW_NOTE)
            row.addWidget(self.text_generate_button)
            retranslate_tree(self.text_card_frame)
        self.file_preflight.suspend()
        self._text_mode = True
        self._apply_file_mode_layout()
        return True

    def enter_file_mode(self):
        if not getattr(self, '_text_mode', False):
            return super().enter_file_mode()
        if QApplication.activeModalWidget() is not None:
            return False
        self._text_mode = False
        self._apply_file_mode_layout()
        self._queue_file_preflight()
        return True

    def leave_file_mode(self):
        # Retain the mode if an existing conversion/modal blocks the switch.
        was_text = getattr(self, '_text_mode', False)
        self._text_mode = False
        result = super().leave_file_mode()
        if not result:
            self._text_mode = was_text
        return result

    def _layout_file_footer(self):
        super()._layout_file_footer()
        if hasattr(self, 'text_footer_group'):
            self.text_footer_group.setGeometry(self.footer_control_group.geometry())
            self.text_generate_button.setFixedHeight(self.footer_control_group.height())

    def _apply_file_mode_layout(self):
        super()._apply_file_mode_layout()
        active = getattr(self, '_text_mode', False)
        if hasattr(self, 'text_card_frame'):
            self.text_card_frame.setVisible(active)
            self.text_footer_group.setVisible(active)
        if active:
            self.file_card_frame.hide()
            self.file_footer_group.hide()
            self.file_progress_label.hide()
            self.file_progress_bar.hide()
            self.file_notice_label.hide()
            self._layout_file_footer()
            self._render_file_status()

    def _render_file_status(self):
        if getattr(self, '_text_mode', False):
            self.footer_status_label.setText('UIプレビュー')
            return
        super()._render_file_status()

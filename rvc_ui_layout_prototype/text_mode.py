"""Offline text synthesis followed by the selected file RVC model."""
import os
from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt, QSignalBlocker, Signal
from PySide6.QtWidgets import (QApplication, QFileDialog, QGridLayout,
                               QHBoxLayout, QPlainTextEdit, QSizePolicy, QVBoxLayout, QWidget)

from design_tokens import BORDER, FIELD, PRIMARY, TEXT, WHITE
from file_mode import ExportFolderRow, FileModeActions, CARD_MARGINS, FILE_STATE_KEY, _translated_combo
from file_conversion import FileJob, plan_targets
from tts_options import TtsOptions, edit_options
from tts_take import SpeechTake
from configs import compute_backend
from infer.lib.model_identity import model_file_signature
import tts_bridge
from tts_bridge import ENGINE_KEYS, TextConversionWorker, SynthesisError, runtime_paths, BAD_REFERENCE
from tts_runner import BASIC_LANGUAGES, CHATTERBOX_LANGUAGES, MELO_LANGUAGES, MELO_ENGLISH
from ui_i18n import tr, retranslate_tree
from reference_audio import ReferenceLibrary
from reference_ui import Audition, PresetsDialog, ReferenceDialog, action
from widgets import AppMessageDialog, button, label, slider_row
from rvc_ui_layout_prototype import app_environment


ENGINES = ('MeloTTS', 'Qwen3-TTS 0.6B', 'Chatterbox Multilingual', 'Qwen3-TTS 1.7B')
CHATTERBOX = ENGINE_KEYS.index('chatterbox')
QWEN_VOICES = ('Sohee', 'Vivian', 'Serena', 'Uncle_Fu', 'Dylan', 'Eric', 'Ryan', 'Aiden', 'Ono_Anna')
CHATTERBOX_AUTO = '自動 (韓・英・日・中)'
CHATTERBOX_LANGUAGE_TIP = '自動検出は韓国語・英語・日本語・中国語に対応しています。その他の言語は手動で選んでください。'
STYLES = ('標準', '会話', 'ナレーション')
EMOTIONS = ('標準', '穏やか', '喜び', '悲しみ', '怒り')
INTONATIONS = ('標準', '柔らかく', '生き生きと')
TEMPOS = ('標準', 'ゆっくり', '速く')
LANGUAGE_KEYS = tuple(BASIC_LANGUAGES)
CAPABILITY_NOTES = (
    'MeloTTS：英語を選択すると、5種類の話者から選べます。',
    'Qwen 0.6B：話者を選択できます。口調・感情・抑揚の指示には対応していません。',
    'Chatterbox：表現の強さと参照音声を設定できます。感情名や正確な速度倍率の指定には対応していません。',
    'Qwen 1.7B：口調・感情・抑揚・速さを指示できます。',
)


def text_mode_available():
    return app_environment.PROFILE.development or tts_bridge.bundled_chatterbox()


class TextPanel(QWidget):
    """Capability-aware draft editor, using the client's combos/sliders/theme."""

    take_state_changed = Signal()

    def __init__(self, parent=None, *, data_root=None):
        super().__init__(parent)
        self._engine_drafts = {}
        self._active_engine = None
        layout = QVBoxLayout(self)
        # This plain widget has no 1 px Card frame around the destination row.
        layout.setContentsMargins(*CARD_MARGINS[:3], CARD_MARGINS[3] + 1)
        layout.setSpacing(0)
        self.top = QWidget()
        upper = QVBoxLayout(self.top)
        upper.setContentsMargins(0, 0, 0, 0)
        upper.setSpacing(10)
        heading = QHBoxLayout()
        self.take_heading = label('Text to RVC', 'SectionTitle')
        heading.addWidget(self.take_heading)
        heading.addStretch(1)
        self.data_root = data_root or app_environment.PROFILE.data_root
        self.advanced = TtsOptions.load(self.data_root)
        self.edit_advanced = action('Chatterboxの詳細設定', 'settings', height=32)
        self.edit_advanced.setToolTip('CFG、モデルの再利用、読み方辞書を設定します。')
        self.edit_advanced.clicked.connect(self._edit_options)
        heading.addWidget(self.edit_advanced)
        upper.addLayout(heading)
        self.take = None
        self._take_source = None
        self.using_previous_take = False
        self.make_take = action('生成')
        self.play_take = action('聴く', 'play')
        self.save_take = action('保存')
        self.reconvert = action('RVC変換')
        self.make_take.setToolTip('入力した文章をTTSで読み上げます。RVC変換は行いません。前のTTS音声は置き換わります。')
        self.play_take.setToolTip('RVC変換前のTTS音声をモニターで再生します。')
        self.save_take.setToolTip('RVC変換前のTTS音声を16ビットWAVで保存します。未保存の音声は終了時に消去されます。')
        self.reconvert.setToolTip('最後に生成したTTS音声を現在のRVCモデルと設定で変換し、WAVで保存します。文章は読み直しません。')
        self.play_take.clicked.connect(self._listen)
        self.take_controls = (self.make_take, self.play_take, self.save_take, self.reconvert)
        row = QHBoxLayout()
        row.setSpacing(6)
        for control in self.take_controls:
            # The four columns already set each button's width. Leave room for
            # longer labels and the play icon without shrinking the UI font.
            control.setStyleSheet('padding: 0 2px;')
            control.setCursor(Qt.PointingHandCursor)
            control.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            control.setEnabled(False)
            row.addWidget(control, 5 if control is self.reconvert else 4)
        upper.addLayout(row)
        self.editor = QPlainTextEdit()
        self.editor.setProperty('i18n_toolTip', '下のボタンは文章を読み上げ、選択したモデルで変換します。')
        self.editor.setToolTip(tr(self.editor.property('i18n_toolTip')))
        self.editor.setProperty('i18n_placeholderText', '読み上げたい文章を入力してください。')
        self.editor.setObjectName('tts_text')
        self.editor.setMinimumHeight(140)
        self.editor.setStyleSheet(
            f'QPlainTextEdit {{ background: {FIELD}; color: {TEXT}; border: 1px solid {BORDER};'
            f' border-radius: 13px; padding: 12px; selection-background-color: {PRIMARY};'
            f' selection-color: {WHITE}; font-size: 13px; }}')
        upper.addWidget(self.editor, 1)
        layout.addWidget(self.top)
        self.options = QVBoxLayout()
        self.options.setSpacing(6)
        layout.addLayout(self.options, 1)
        engine_row = QHBoxLayout()
        cpu_backends = (compute_backend.CPU, compute_backend.WINDOWS_ML)
        cpu_tts = (compute_backend.active_backend() in cpu_backends or
                   compute_backend.actual_backend() in cpu_backends)
        self.engine_title = label('TTSエンジン（CPU）' if cpu_tts else 'TTSエンジン', 'SectionTitle')
        self.engine_title.setFixedHeight(28)
        engine_row.addWidget(self.engine_title)
        engine_row.addStretch(1)
        # Keep canonical engine IDs independent of the rows shown by this build.
        rows = range(len(ENGINES)) if app_environment.PROFILE.development else (CHATTERBOX,)
        self.engine = _translated_combo([ENGINES[i] for i in rows], 220)
        for row, engine_id in enumerate(rows):
            self.engine.setItemData(row, engine_id)
        self.engine.setEnabled(len(rows) > 1)
        if tts_bridge.bundled_chatterbox():
            self.engine.setCurrentIndex(rows.index(CHATTERBOX))
        self.engine.setFixedHeight(28)
        self.engine.setProperty('matchPopupWidth', True)
        self.engine.setProperty('i18n_toolTip', 'エンジンごとに対応する設定が異なります。選択だけではダウンロードや音声生成は始まりません。')
        self.engine.setToolTip('エンジンごとに対応する設定が異なります。選択だけではダウンロードや音声生成は始まりません。')
        engine_row.addWidget(self.engine)
        self.options.addLayout(engine_row)
        grid = self.engine_grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        self.controls = {}
        for index, (key, title, choices) in enumerate((
            ('language', '読み上げ言語', ()),
            ('voice', 'TTS話者', ('KR',)),
            ('style', '口調', STYLES), ('emotion', '感情', EMOTIONS),
            ('intonation', '抑揚', INTONATIONS), ('tempo', '話す速さ', TEMPOS),
        )):
            title_label = label(title, 'SubText')
            combo = _translated_combo(choices, None)
            combo.setFixedHeight(32)
            combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            combo.setProperty('matchPopupWidth', True)
            combo.setAccessibleName(tr(title))
            grid.addWidget(title_label, (index // 2) * 2, index % 2)
            grid.addWidget(combo, (index // 2) * 2 + 1, index % 2)
            self.controls[key] = (title_label, combo)
        self.library = ReferenceLibrary(self.data_root)
        self.player = Audition(self, self.window())
        self._dialog = None
        self.reference_path = ''
        self.controls['language'][1].setStyleSheet('QComboBox { padding-right: 20px; }')
        voice = self.controls['voice'][1]
        # The arrow already owns a separate subcontrol. Leave room for localized voice names.
        voice.setStyleSheet('QComboBox { padding-right: 4px; }')
        voice.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        grid.removeWidget(voice)
        group = QHBoxLayout()
        group.setSpacing(6)
        group.addWidget(voice, 1)
        self.voice_play = action('', 'play', 32)
        self.voice_play.setStyleSheet(
            f'QPushButton {{ min-width:30px; max-width:30px; padding:0; border-radius:10px; background:{FIELD}; }}'
            f'QPushButton:hover:enabled {{ border-color:{PRIMARY}; }}')
        self.voice_play.clicked.connect(lambda: self.player.toggle(self.voice_play, self.reference_path))
        group.addWidget(self.voice_play)
        grid.addLayout(group, 1, 1)
        voice.currentIndexChanged.connect(self._reference_selected)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self.options.addLayout(grid)
        self.speed = slider_row('速度', 'float', .5, 2., .05, 1., decimals=2,
                                available_width=378, label_width=90)
        self.speed.setToolTip('MeloTTSの速度倍率です。1.00で標準の速さになります。')
        self.expression = slider_row('表現の強さ', 'float', 0., 2., .05, .5, decimals=2,
                                     available_width=378, label_width=90)
        self.expression.setToolTip('Chatterboxの表現の強さです。高くすると話す速さも変わる場合があります。')
        self.options.addWidget(self.speed)
        self.options.addWidget(self.expression)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 3, 0, 0)
        actions.setSpacing(8)
        self.record = action('直接録音', 'mic')
        self.reference = action('ファイル読込', 'folder')
        self.manage = action('プリセット管理', 'settings')
        self.record.clicked.connect(lambda: self._open_dialog(ReferenceDialog))
        self.reference.clicked.connect(self._choose_reference)
        self.manage.clicked.connect(lambda: self._open_dialog(PresetsDialog))
        for control in (self.record, self.reference, self.manage):
            control.setStyleSheet('padding: 0 3px;')
            control.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            actions.addWidget(control, 1)
        self.options.addLayout(actions)
        self.note = label('', 'SubText')
        self.note.setWordWrap(True)
        self.note.setMinimumHeight(34)
        self.options.addWidget(self.note)
        self.options.addStretch(1)
        self.destination = ExportFolderRow()
        self.browse = self.destination.browse
        self.open_button = self.destination.open_button
        self.options.addWidget(self.destination)
        self._english_voice = MELO_ENGLISH[0]
        self.controls['language'][1].currentIndexChanged.connect(self._language_changed)
        self.editor.textChanged.connect(self._sync_take_labels)
        self.expression.value_applied.connect(self._sync_take_labels)
        self.controls['language'][1].currentIndexChanged.connect(self._sync_take_labels)
        self.engine.currentIndexChanged.connect(self._engine_changed)
        self._engine_changed(self.engine.currentIndex())
        self.retranslate()

    def align_editor(self, button_bottom, general_top):
        self.top.setFixedHeight(button_bottom - CARD_MARGINS[1])
        self.options.setContentsMargins(0, max(0, general_top + CARD_MARGINS[1] - button_bottom), 0, 0)

    @property
    def folder(self):
        return self.destination.folder

    def set_folder(self, path):
        self.destination.set_folder(path)

    def _edit_options(self):
        self.player.cancel()
        options = edit_options(self, self.data_root, self.advanced)
        if options is not None:
            self.advanced = options
            self._sync_take_labels()
            if not options.keep_warm:
                tts_bridge.release_warm()

    def take_source(self):
        # Session-only. RVC controls, export paths and keeping the engine warm
        # do not affect what TTS reads or how it speaks.
        return (self.editor.toPlainText().strip(), self.controls['language'][1].currentData(),
                self.expression.value_box.value(), self.reference_path,
                # Deleting and saving a different preset with the same name
                # reuses its WAV path, but the previous take is still stale.
                model_file_signature(self.reference_path),
                self.advanced.cfg, self.advanced.dictionary)

    def _sync_take_labels(self):
        previous = (self._active_engine == CHATTERBOX and self.take is not None
                    and self._take_source != self.take_source())
        if self.using_previous_take == previous:
            return
        self.using_previous_take = previous
        self.make_take.setText('再生成' if previous else '生成')
        self.take_heading.setToolTip(
            '入力が変わりました。試聴・保存・RVC変換には前回のTTS音声を使います。' if previous else '')
        if self._active_engine == CHATTERBOX:
            self.take_heading.setText('前回のTTS音声' if previous else 'TTS音声（変換前）')
        self.take_state_changed.emit()

    def replace_take(self, take, source=None):
        self.player.cancel()
        if self.take is not None:
            self.take.close()
        self.take = take
        self._take_source = (source or self.take_source()) if take is not None else None
        self._sync_take_labels()

    def _listen(self):
        if self.take is not None:
            self.player.toggle(self.play_take, str(self.take.path))

    def request(self):
        index = self.engine.currentData()
        text = self.editor.toPlainText().strip()
        request = dict(engine=ENGINE_KEYS[index], text=text,
                       language=self.controls['language'][1].currentData(),
                       voice=self.controls['voice'][1].currentText(),
                       speed=float(self.speed.value_box.value()),
                       expression=float(self.expression.value_box.value()),
                       reference=self.reference_path if index == CHATTERBOX else '',
                       delivery={key: self.controls[key][1].currentIndex() for key in
                                 ('style', 'emotion', 'intonation', 'tempo')} if index == 3 else {})
        if index == CHATTERBOX:
            request.update(text=self.advanced.apply(text), cfg=self.advanced.cfg,
                           keep_warm=self.advanced.keep_warm)
        return request

    def hideEvent(self, event):
        self.player.cancel()
        super().hideEvent(event)

    def _open_dialog(self, dialog_type, *args):
        self.player.cancel()
        dialog = self._dialog = dialog_type(self, *args)
        try:
            dialog.exec()
        finally:
            self._dialog = None
            dialog.deleteLater()

    def _choose_reference(self):
        self.player.cancel()
        path, _ = QFileDialog.getOpenFileName(self, tr('参照音声を選択'), '',
                                              tr('音声ファイル') + ' (*.wav *.flac *.mp3 *.ogg *.m4a)')
        if path:
            self._open_dialog(ReferenceDialog, path)

    def _set_reference(self, path):
        self.player.cancel()
        self.reference_path = str(path or '')
        if self._active_engine != 2:
            return
        voice = self.controls['voice'][1]
        with QSignalBlocker(voice):
            voice.clear()
            voice.addItem(tr('デフォルト音声'), '')
            voice.setItemData(0, 'デフォルト音声', Qt.UserRole + 5)
            for name, saved in self.library.presets().items():
                voice.addItem(name, saved)
                voice.setItemData(voice.count() - 1, name, Qt.ToolTipRole)
            temporary = self.library.temporary
            if temporary and temporary != self.reference_path:
                voice.addItem(tr('一時音声'), temporary)
                voice.setItemData(voice.count()-1, '一時音声', Qt.UserRole + 5)
            if self.reference_path and voice.findData(self.reference_path) < 0:
                voice.addItem(tr('一時音声'), self.reference_path)
                voice.setItemData(voice.count()-1, '一時音声', Qt.UserRole + 5)
            voice.setCurrentIndex(voice.findData(self.reference_path))
        self._reference_selected()

    def _reference_selected(self):
        if self._active_engine != 2:
            return
        self.player.cancel()
        voice = self.controls['voice'][1]
        self.reference_path = voice.currentData() or ''
        self.voice_play.setEnabled(bool(self.reference_path))
        tip = '参照音声を試聴' if self.reference_path else 'デフォルト音声には試聴用の録音がありません。'
        self.voice_play.setToolTip(tip)
        self.voice_play.setAccessibleName(tr(tip))
        self._sync_take_labels()

    def _language_changed(self, *args):
        if self._active_engine != 0:
            return
        title, voice = self.controls['voice']
        lang = self.controls['language'][1].currentData()
        if voice.currentText() in MELO_ENGLISH:
            self._english_voice = voice.currentText()
        voice.clear()
        if lang == 'en':
            voice.addItems(MELO_ENGLISH)
            voice.setCurrentText(self._english_voice)
        elif lang == 'auto':
            voice.addItem(tr('自動'))
            voice.setItemData(0, '自動', Qt.UserRole + 5)
        else:
            voice.addItem(MELO_LANGUAGES[lang])
        title.setEnabled(lang == 'en')
        voice.setEnabled(lang == 'en')

    def _engine_changed(self, row):
        index = self.engine.itemData(row)
        if index is None:
            return
        if self._active_engine is not None:
            self._engine_drafts[self._active_engine] = {
                key: combo.currentIndex() for key, (_, combo) in self.controls.items()}
        if self._active_engine == 0 and self.controls['voice'][1].currentText() in MELO_ENGLISH:
            self._english_voice = self.controls['voice'][1].currentText()
        self.player.cancel()
        if self._active_engine == CHATTERBOX and index != CHATTERBOX:
            tts_bridge.release_warm()
        self._active_engine = index
        # Qwen 1.7B shows three pairs of controls. Leave full label height for CJK fonts.
        self.engine_grid.setVerticalSpacing(2 if index == 3 else 4)
        self.options.setSpacing(4 if index == 3 else 6)
        language = self.controls['language'][1]
        choices = CHATTERBOX_LANGUAGES if index == CHATTERBOX else BASIC_LANGUAGES
        with QSignalBlocker(language):
            language.clear()
            auto = CHATTERBOX_AUTO if index == CHATTERBOX else choices['auto']
            for code, name in choices.items():
                language.addItem(tr(auto) if code == 'auto' else name, code)
            language.setItemData(0, auto, Qt.UserRole + 5)
        self.take_heading.setText('TTS音声（変換前）' if index == CHATTERBOX else 'Text to RVC')
        for control in (self.edit_advanced, *self.take_controls):
            control.setVisible(index == CHATTERBOX)
        title, voice = self.controls['voice']
        title.setText('参照音声' if index == 2 else 'TTS話者')
        voice.setAccessibleName(title.text())
        with QSignalBlocker(voice):
            voice.clear()
        if index in (1, 3):
            voice.addItems(QWEN_VOICES)
        elif index == 2:
            self._set_reference(self.reference_path)
        for key, (title, combo) in self.controls.items():
            supported = (key == 'language' or key == 'voice' and index in (1, 2, 3)
                         or key in ('style', 'emotion', 'intonation', 'tempo') and index == 3)
            combo.setFixedHeight(28 if index == 3 else 32)
            combo.setEnabled(supported)
            title.setEnabled(supported)
            # Keep simple engines compact rather than showing four unusable knobs.
            visible = key in ('language', 'voice') or index == 3
            title.setVisible(visible)
            combo.setVisible(visible)
            if key != 'voice' or index in (1, 3):
                combo.setCurrentIndex(self._engine_drafts.get(index, {}).get(key, 0))
            tip = ('自然言語で指定するため、指示への従い方にはばらつきがあります。' if index == 3
                   and key in ('style', 'emotion', 'intonation', 'tempo') else CAPABILITY_NOTES[index])
            if key == 'language':
                tip = (CHATTERBOX_LANGUAGE_TIP if index == CHATTERBOX else
                       '文ごとに言語を自動検出します。判定が異なる場合は言語を指定してください。')
            elif key == 'voice' and index == CHATTERBOX:
                tip = 'TTSが話し方を参考にする音声です。変換先のRVCモデルは左側で選びます。'
            combo.setProperty('i18n_toolTip', tip)
            combo.setToolTip(tr(tip))
        self._language_changed()
        self.speed.setVisible(index == 0)
        self.expression.setVisible(index == 2)
        for control in (self.voice_play, self.record, self.reference, self.manage):
            control.setVisible(index == 2)
        self.note.setVisible(index in (0, 1))
        self.note.setText(CAPABILITY_NOTES[index])
        self._sync_take_labels()

    def retranslate(self):
        self.editor.setPlaceholderText(tr('読み上げたい文章を入力してください。'))
        self.editor.setAccessibleName(tr('読み上げテキスト'))
        for row in range(self.engine.count()):
            self.engine.setItemData(row, tr(CAPABILITY_NOTES[self.engine.itemData(row)]), Qt.ToolTipRole)
        self.set_folder(self.folder)
        for title, combo in self.controls.values():
            combo.setAccessibleName(tr(title._source_text))
        self.voice_play.setAccessibleName(tr(self.voice_play.property('i18n_toolTip') or '参照音声を試聴'))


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
        if not text_mode_available():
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
            # The installed app has no development marker. Store saved voice
            # references next to the user's RVC presets, outside Program Files.
            from main_window import PRESETS_PATH
            self.text_card_frame = TextPanel(self.content_wrapper, data_root=PRESETS_PATH.parent)
            self.text_footer_group = QWidget(self.footer_frame)
            row = QHBoxLayout(self.text_footer_group)
            row.setContentsMargins(0, 0, 0, 0)
            self.text_generate_button = button('TTS生成 + RVC変換', 'Primary')
            self.text_generate_button.clicked.connect(self.on_text_generate)
            panel = self.text_card_frame
            self.text_result_button = action('結果を聴く', 'play', 178, height=36)
            self.text_result_button.setParent(self.footer_frame)
            self.text_result_button.setToolTip('RVC変換後のWAVをモニターで再生します。')
            self.text_result_button.clicked.connect(
                lambda: panel.player.toggle(self.text_result_button, self._text_output))
            self.text_result_button.hide()
            self._pending_take = self._pending_take_source = None
            self._text_job_mode = 'full'
            panel.take_state_changed.connect(self._sync_text_status_label)
            panel.make_take.clicked.connect(lambda: self._start_text_job('preview'))
            panel.save_take.clicked.connect(self._save_take)
            panel.reconvert.clicked.connect(lambda: self._start_text_job('reuse'))
            panel.editor.textChanged.connect(self._sync_text_button)
            panel.engine.currentIndexChanged.connect(self._sync_text_button)
            panel.browse.clicked.connect(self._choose_text_folder)
            self._restore_text_folder()
            self._text_output = ''
            self._text_status = '待機中'
            self._text_error = ''
            row.addWidget(self.text_generate_button, 1)
            retranslate_tree(self.text_card_frame)
        self.file_preflight.suspend()
        self._text_mode = True
        self.statusBar().clearMessage()
        self._apply_file_mode_layout()
        self.save_settings_button.reset_feedback()
        self._sync_file_settings_from_model()
        return True

    def enter_file_mode(self):
        if not getattr(self, '_text_mode', False):
            return super().enter_file_mode()
        if QApplication.activeModalWidget() is not None or self.file_conversion.is_running:
            return False
        tts_bridge.release_warm()
        self._text_mode = False
        self._apply_file_mode_layout()
        self.save_settings_button.reset_feedback()
        self._sync_file_settings_from_model()
        self._queue_file_preflight()
        return True

    def leave_file_mode(self):
        # Retain the mode if an existing conversion/modal blocks the switch.
        was_text = getattr(self, '_text_mode', False)
        if was_text and self.file_conversion.is_running:
            return False
        if was_text:
            tts_bridge.release_warm()
        self._text_mode = False
        result = super().leave_file_mode()
        if not result:
            self._text_mode = was_text
        return result

    def confirm_quit_during_file_conversion(self):
        if not getattr(self, '_text_mode', False):
            return super().confirm_quit_during_file_conversion()
        if not self.file_conversion.is_running:
            return True
        dialog = AppMessageDialog('Text to RVC',
                                  '終了すると処理が中止され、未保存の音声は失われます。\n終了しますか？',
                                  self, confirm=True, confirm_text='中止して終了')
        return bool(dialog.exec())

    def shutdown_file_conversion(self):
        panel = getattr(self, 'text_card_frame', None)
        if panel is not None:
            if panel._dialog:
                panel._dialog.reject()
            panel.player.cancel()
        super().shutdown_file_conversion()
        if panel is not None:
            tts_bridge.release_warm()
            panel.replace_take(None)
            if self._pending_take is not None:
                self._pending_take.close()
                self._pending_take = self._pending_take_source = None
            panel.library.clear_session()

    def _sync_file_settings_from_model(self):
        if getattr(self, '_text_mode', False):
            self.text_card_frame.player.cancel()
        super()._sync_file_settings_from_model()

    def _layout_file_footer(self):
        super()._layout_file_footer()
        if hasattr(self, 'text_footer_group'):
            self.text_footer_group.setGeometry(self.footer_control_group.geometry())
            self.text_generate_button.setFixedHeight(self.footer_control_group.height())
            result = self.text_result_button
            result.move(self.file_progress_label.geometry().center().x() - result.width() // 2,
                        self.footer_metrics_group.geometry().center().y() - result.height() // 2 + 1)

    def _apply_file_mode_layout(self):
        super()._apply_file_mode_layout()
        active = getattr(self, '_text_mode', False)
        if hasattr(self, 'text_card_frame'):
            self.text_card_frame.setVisible(active)
            self.text_footer_group.setVisible(active)
            if not active:
                self.text_result_button.hide()
        if active:
            self.file_card_frame.hide()
            self.file_footer_group.hide()
            self.file_progress_label.hide()
            self.file_progress_bar.hide()
            self.file_notice_label.hide()
            self._layout_file_footer()
            self._render_file_status()

    def _queue_file_preflight(self, *args):
        if not getattr(self, '_text_mode', False):
            super()._queue_file_preflight(*args)

    def _restore_file_state(self):
        super()._restore_file_state()
        if hasattr(self, 'text_card_frame'):
            self._restore_text_folder()

    def _restore_text_folder(self):
        saved = self._file_saved_state().get('text_export_dir')
        self.text_card_frame.set_folder(saved if isinstance(saved, str) else '')

    def _choose_text_folder(self):
        panel = self.text_card_frame
        folder = QFileDialog.getExistingDirectory(self, tr('書き出し先を選択'),
                                                  panel.folder or self._file_export_dir)
        if folder:
            panel.set_folder(folder)
            self.ui_state[FILE_STATE_KEY] = {**self._file_saved_state(), 'text_export_dir': folder}
            self._save_ui_state()
        return bool(folder)

    def _text_problem(self):
        panel = self.text_card_frame
        if panel.engine.currentData() is None:
            return 'TTSエンジンを選択してください。'
        if not panel.editor.toPlainText().strip():
            return '読み上げたい文章を入力してください。'
        return self._file_model_problem()

    def _sync_offline_action(self):
        if getattr(self, '_text_mode', False):
            self._sync_text_button()
        else:
            super()._sync_offline_action()

    def _sync_text_button(self, *args):
        if not getattr(self, '_text_mode', False):
            return
        running = self.file_conversion.is_running
        btn = self.text_generate_button
        problem = '' if running else self._text_problem()
        panel = self.text_card_frame
        available = not running and panel.engine.currentData() == CHATTERBOX
        has_take = available and panel.take is not None
        panel.make_take.setEnabled(available and not os.environ.get(compute_backend.ENV_BLOCKED)
                                   and bool(panel.editor.toPlainText().strip()))
        panel.play_take.setEnabled(has_take)
        panel.save_take.setEnabled(has_take)
        panel.reconvert.setEnabled(has_take and not self._file_model_problem())
        btn.setEnabled(not problem and not getattr(self, '_text_cancelling', False))
        btn.setText('キャンセル' if running else 'TTS生成 + RVC変換')
        hint = 'キャンセル' if running else '文章を新しく読み上げ、選択したRVCモデルで変換してWAVで保存します。前のTTS音声は使いません。'
        btn.setToolTip(hint + ('\n\n' + problem if problem else ''))
        kind = 'Outlined' if running else 'Primary'
        if btn.property('buttonKind') != kind:
            btn.setProperty('buttonKind', kind)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def on_text_generate(self):
        if not getattr(self, '_text_mode', False):
            return
        if self.file_conversion.is_running:
            self._text_cancelling = True
            self.file_conversion.abort()
            self._render_file_status()
        elif not self._text_problem():
            self._start_text_job('full')

    def _text_target(self, source_only=False):
        panel = self.text_card_frame
        if not panel.folder and not self._choose_text_folder():
            return None
        try:
            directory = Path(panel.folder)
            directory.mkdir(parents=True, exist_ok=True)
            name = 'TTS' if source_only else (self._selected_preset() or {}).get('name')
            source_name = ENGINES[panel.engine.currentData()] + '.wav'
            return plan_targets([source_name], directory, name, 'wav')[0]
        except OSError as exc:
            from error_text import describe_error
            AppMessageDialog('書き出し先を作成できません', tr(describe_error(exc)), self).exec()
            return None

    def _save_take(self):
        panel = self.text_card_frame
        if not panel.take or self.file_conversion.is_running:
            return
        panel.player.cancel()
        target = self._text_target(source_only=True)
        if not target:
            return
        try:
            panel.take.export(target)
        except (OSError, RuntimeError, ValueError) as exc:
            from error_text import describe_error
            AppMessageDialog('TTS音声を保存できません', tr(describe_error(exc)), self).exec()
            return
        self._text_status = 'TTS音声を保存しました'
        self._render_file_status()

    def _start_text_job(self, mode):
        if not getattr(self, '_text_mode', False) or self.file_conversion.is_running:
            return
        panel = self.text_card_frame
        preview, reuse = mode == 'preview', mode == 'reuse'
        if os.environ.get(compute_backend.ENV_BLOCKED):
            return
        if mode != 'full' and panel.engine.currentData() != CHATTERBOX:
            return
        panel.player.cancel()
        if reuse:
            if not panel.take or self._file_model_problem():
                return
            if not panel.take.path.is_file():
                panel.replace_take(None)
                self._sync_text_button()
                AppMessageDialog('Text to RVC', tr('TTS音声がありません。もう一度生成してください。'), self).exec()
                return
        else:
            request = panel.request()
            if not request['text']:
                return
            try:
                if request['engine'] != 'melo' or request['language'] != 'auto':
                    runtime_paths(request['engine'], request['language'])
                if request['reference'] and not Path(request['reference']).is_file():
                    raise SynthesisError(BAD_REFERENCE)
            except SynthesisError as exc:
                AppMessageDialog('Text to RVC', tr(str(exc)), self).exec()
                return
        settings = target = None
        if not preview:
            target = self._text_target()
            if not target:
                return
            # Ignore hidden video/codec/noise options from an unrelated file queue.
            settings = replace(self._file_settings(), video_format='', output_format='wav',
                               resample_sr=0, dpdfnet_enabled=False, output_noise_cancel=False)
        take = None
        if reuse:
            # Use the current RVC settings even if the text or voice has since
            # changed. The engine must never see a second synthesis request.
            jobs = [FileJob(str(panel.take.path), target)]
            worker = None
        else:
            jobs = [(request, target)]
            worker = TextConversionWorker
            if request['engine'] == 'chatterbox':
                try:
                    take = SpeechTake()
                except OSError as exc:
                    from error_text import describe_error
                    AppMessageDialog('Text to RVC', tr(describe_error(exc)), self).exec()
                    return
                worker = partial(TextConversionWorker, take=take)
        if not self.file_conversion.start(jobs, settings, worker_type=worker):
            if take:
                take.close()
            return
        self._pending_take = take
        self._pending_take_source = panel.take_source() if take is not None else None
        self._text_job_mode = mode
        self._conversion_model = ''
        self._text_cancelling = False
        self._conversion_percent = 0
        self._text_error = self._text_output = ''
        self._text_status = '変換中…' if reuse else '音声合成中…'
        self.statusBar().clearMessage()
        self._lock_text_controls(True)
        self._render_file_status()

    def _lock_text_controls(self, busy):
        panel = self.text_card_frame
        if busy:
            # Leave Open Folder available. Remember which controls are supported
            # by the current engine rather than enabling everything at the end.
            controls = (self.preset_column, self.file_general_frame, self.title_bar.file_button,
                        panel.editor, panel.engine, panel.browse, panel.reference,
                        panel.record, panel.manage, panel.voice_play, panel.edit_advanced,
                        panel.speed, panel.expression, *(item[1] for item in panel.controls.values()))
            self._locked_text_controls = [item for item in controls if item.isEnabled()]
            for item in self._locked_text_controls:
                item.setEnabled(False)
        else:
            for item in getattr(self, '_locked_text_controls', []):
                item.setEnabled(True)
            self._locked_text_controls = []

    def _on_file_started(self, index, total, source):
        if not getattr(self, '_text_mode', False):
            return super()._on_file_started(index, total, source)
        self._text_status = '変換中…'
        self._render_file_status()

    def _on_file_finished(self, index, target, error):
        if not getattr(self, '_text_mode', False):
            return super()._on_file_finished(index, target, error)
        self._text_error = error
        self._text_output = target

    def _on_file_conversion_failed(self, message):
        if not getattr(self, '_text_mode', False):
            return super()._on_file_conversion_failed(message)
        self._text_error = message

    def _on_file_conversion_finished(self, cancelled):
        if not getattr(self, '_text_mode', False):
            return super()._on_file_conversion_finished(cancelled)
        if getattr(self, '_file_shutting_down', False):
            return
        self._text_cancelling = False
        self._lock_text_controls(False)
        take, self._pending_take = self._pending_take, None
        source, self._pending_take_source = self._pending_take_source, None
        captured = bool(take and (not cancelled or self._text_output) and take.path.is_file())
        if captured:
            self.text_card_frame.replace_take(take, source)
        elif take:
            take.close()
        if self._text_error or cancelled:
            tts_bridge.release_warm()
        self._text_status = ('変換完了' if self._text_output else
                             'キャンセルしました' if cancelled else
                             'TTS音声を生成しました' if self._text_job_mode == 'preview' and captured else 'エラー')
        self._render_file_status()
        if self._text_error and not self._text_output and not cancelled and not self._offer_compute_recovery():
            AppMessageDialog('Text to RVC', tr(self._text_error), self).exec()

    def _sync_text_status_label(self):
        if not getattr(self, '_text_mode', False):
            return
        status = self._text_status
        if getattr(self, '_text_cancelling', False):
            status = 'キャンセル中…'
        elif status == 'TTS音声を生成しました' and self.text_card_frame.using_previous_take:
            status = '入力を変更しました'
        self.footer_status_label.setText(status)

    def _render_file_status(self):
        if not getattr(self, '_text_mode', False):
            return super()._render_file_status()
        running = self.file_conversion.is_running
        self._sync_text_status_label()
        self.file_progress_label.setVisible(running)
        self.text_result_button.setVisible(not running and bool(self._text_output))
        self.text_result_button.raise_()
        self.file_progress_bar.setVisible(running)
        if running:
            self._show_conversion_progress()
        elif self._text_output:
            self.file_progress_bar.setValue(100)
        if running or self._text_output:
            self.file_notice_label.hide()
        self._sync_text_button()

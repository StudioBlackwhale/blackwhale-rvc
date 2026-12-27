"""Optional text guidance and user-specified readings for Chatterbox."""
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re

from PySide6.QtCore import QIODevice, QSaveFile
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QVBoxLayout

from reference_ui import action
from theme_manager import current
from ui_i18n import retranslate_tree, tr
from widgets import AppMessageDialog, checkbox, label, slider_row
from window_presentation import PreparedDialog, dialog_height_limit, keep_dialog_visible


FILENAME = 'chatterbox_options.json'
TITLE = 'Chatterboxの詳細設定'
FORMAT = '表記と読み方を半角の「=」で区切ってください。'
DUPLICATE = '同じ表記がすでにあります。'
WRITE_ERROR = 'Chatterboxの設定を保存できません。保存先の空き容量と書き込み権限を確認してください。'


class ReadingError(ValueError):
    def __init__(self, message, line):
        super().__init__(message)
        self.line = line


def _readings(text):
    result = {}
    for line, row in enumerate(text.splitlines()):
        if not row.strip():
            continue
        key, _, value = row.partition('=')
        key, value = key.strip(), value.strip()
        if not key or not value or '=' in value or '\x00' in row:
            raise ReadingError(FORMAT, line)
        if key in result:
            raise ReadingError(DUPLICATE, line)
        result[key] = value
    return result


@dataclass(frozen=True)
class TtsOptions:
    cfg: float = .5
    keep_warm: bool = False
    dictionary: str = ''

    def __post_init__(self):
        if (type(self.cfg) not in (int, float) or not 0 <= self.cfg <= 1 or
                type(self.keep_warm) is not bool or not isinstance(self.dictionary, str)):
            raise ValueError('Invalid Chatterbox settings')
        _readings(self.dictionary)

    def apply(self, text):
        # Match literal spellings, longest first. Never reprocess a replacement.
        readings = _readings(self.dictionary)
        if not readings:
            return text
        pattern = '|'.join(re.escape(key) for key in sorted(readings, key=len, reverse=True))
        return re.sub(pattern, lambda m: readings[m[0]], text)

    @classmethod
    def load(cls, data_root):
        if data_root:
            try:
                data = json.loads((Path(data_root) / FILENAME).read_text(encoding='utf-8-sig'))
                return cls(**data)
            except (OSError, ValueError, TypeError, RecursionError):
                pass  # Missing or corrupt preferences must not block startup.
        return cls()

    def save(self, data_root):
        # The draft and generated speech are never part of these preferences.
        root = Path(data_root)
        root.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(asdict(self), ensure_ascii=False, indent=2).encode('utf-8')
        output = QSaveFile(str(root / FILENAME))
        if not output.open(QIODevice.WriteOnly):
            raise OSError(output.errorString())
        if output.write(payload) != len(payload) or not output.commit():
            raise OSError(output.errorString())


class TtsOptionsDialog(PreparedDialog):
    def __init__(self, parent, data_root, options):
        super().__init__(parent)
        self.data_root = data_root
        self.options = options
        self.setWindowTitle(TITLE)
        self.setObjectName('TtsOptionsDialog')
        colors = current()
        self.setStyleSheet(f"""
            QDialog#TtsOptionsDialog {{ background:{colors['CARD']}; border:1px solid {colors['BORDER']}; border-radius:16px; }}
            QPlainTextEdit {{ background:{colors['FIELD']}; color:{colors['TEXT']}; font-size:13px;
                              border:1px solid {colors['BORDER']}; border-radius:10px; padding:9px; }}
            QPlainTextEdit:focus {{ border-color:{colors['PRIMARY']}; }}
            QCheckBox {{ font-size:13px; font-weight:600; color:{colors['TEXT']}; }}
        """)
        self.setMinimumWidth(482)
        height = min(492, dialog_height_limit(self))
        compact = height < 460
        self.resize(482, height)
        layout = QVBoxLayout(self)
        inset = 14 if compact else 22
        layout.setContentsMargins(26, inset, 26, inset)
        layout.setSpacing(5 if compact else 7)
        layout.addWidget(label(TITLE, 'SectionTitle'))

        def hint(text):
            info = label(text, 'SubText')
            info.setWordWrap(True)
            layout.addWidget(info)

        self.cfg = slider_row('CFG', 'float', 0., 1., .05, options.cfg, decimals=2,
                              available_width=430, label_width=113)
        layout.addWidget(self.cfg)
        hint('値を上げると、入力文の影響が強くなります。初期値は0.50です。')
        layout.addSpacing(6)
        self.keep_warm = checkbox('モデルを再利用して次の合成を速くする', options.keep_warm)
        layout.addWidget(self.keep_warm)
        hint('90秒間使わないと解放します。GPU使用時は待機中も約3.5 GBのビデオメモリを使います。')
        layout.addSpacing(6)
        layout.addWidget(label('読み方辞書', 'SectionTitle'))
        hint('1行に1件、表記 = 読み方 の形式で入力してください。空欄なら置き換えません。')
        self.editor = QPlainTextEdit()
        self.editor.setAccessibleName(tr('読み方辞書'))
        self.editor.setToolTip(tr('1行に1件、表記 = 読み方 の形式で入力してください。空欄なら置き換えません。'))
        self.editor.setPlaceholderText('例　今日は = きょうは')
        self.editor.setPlainText(options.dictionary)
        self.editor.setMinimumHeight(60 if compact else 92)
        layout.addWidget(self.editor, 1)
        self.error = label('', 'SubText')
        self.error.setStyleSheet(f"color:{colors['ERROR_TEXT']};")
        self.error.setWordWrap(True)
        self.error.hide()
        self.editor.textChanged.connect(self.error.hide)
        layout.addWidget(self.error)
        layout.addSpacing(6)
        row = QHBoxLayout()
        row.addStretch()
        cancel = action('キャンセル', width=94, height=36)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        apply_button = action('適用', width=108, height=36, kind='Primary')
        apply_button.clicked.connect(self.accept)
        row.addWidget(apply_button)
        layout.addLayout(row)
        retranslate_tree(self)

    def accept(self):
        try:
            options = TtsOptions(float(self.cfg.value_box.value()), self.keep_warm.isChecked(),
                                 self.editor.toPlainText())
            if self.data_root:
                options.save(self.data_root)
        except ReadingError as exc:
            self.error.setText(str(exc))
            self.error.show()
            self.layout().activate()
            keep_dialog_visible(self)
            cursor = QTextCursor(self.editor.document().findBlockByNumber(exc.line))
            cursor.select(QTextCursor.BlockUnderCursor)
            self.editor.setTextCursor(cursor)
            self.editor.setFocus()
            return
        except (OSError, UnicodeError):
            AppMessageDialog(TITLE, WRITE_ERROR, self).exec()
            return
        self.options = options
        super().accept()


def edit_options(parent, data_root, current):
    dialog = TtsOptionsDialog(parent, data_root, current)
    try:
        return dialog.options if dialog.exec() else None
    finally:
        dialog.deleteLater()

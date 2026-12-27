"""Per-model hotkey editor using Qt's standard shortcut capture widget."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QDialog, QHBoxLayout, QKeySequenceEdit, QVBoxLayout, QSizePolicy
from widgets import ShortcutEdit as QKeySequenceEdit

from ui_i18n import LocalLabel as QLabel, retranslate_tree, localize_shortcut_editor
from error_text import describe_error
from widgets import ModelPresetDialog, button


class _PresetName(QLabel):
    def __init__(self, name):
        super().__init__()
        self._name = name
        self.setProperty("plainTextName", True)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setAccessibleName(name)
        self.setToolTip(name)
        self.setText(name)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(self._name, Qt.ElideMiddle, self.contentsRect().width()))


class HotkeyDialog(QDialog):
    def __init__(self, preset, save, error="", parent=None):
        super().__init__(parent)
        self.save = save
        self.setWindowTitle("モデルのホットキー")
        self.setObjectName("ModelPresetDialog")
        self.setStyleSheet(ModelPresetDialog._style_sheet(self))
        self.setMinimumSize(480, 210)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.addWidget(_PresetName(preset.get("name", "")))
        row = QHBoxLayout()
        saved = preset.get("hotkey", "")
        self.editor = QKeySequenceEdit(QKeySequence(saved if isinstance(saved, str) else ""))
        self.editor.setMaximumSequenceLength(1)
        localize_shortcut_editor(self.editor)
        self.editor.setToolTip("Ctrl または Alt と、英数字・F1～F24を組み合わせてください。")
        row.addWidget(self.editor, 1)
        clear = button("解除", "DialogOutlined", fixed_width=92)
        clear.setToolTip('割り当てたホットキーを解除します。')
        clear.clicked.connect(self.editor.clear)
        row.addWidget(clear)
        layout.addLayout(row)
        hint = QLabel("Ctrl または Alt と、英数字・F1～F24を組み合わせてください。")
        hint.setWordWrap(True)
        hint.setObjectName("DialogSubText")
        layout.addWidget(hint)
        self.error_label = QLabel(error)
        self.error_label.setTextFormat(Qt.PlainText)
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        layout.addStretch(1)
        actions = QHBoxLayout()
        actions.addStretch(1)
        save_button = button("保存", "DialogPrimary", fixed_width=92)
        save_button.clicked.connect(self.accept)
        cancel = button("キャンセル", "DialogOutlined", fixed_width=92)
        cancel.setToolTip('この編集を破棄して閉じます。')
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        actions.addWidget(save_button)
        self.setTabOrder(cancel, save_button)
        layout.addLayout(actions)
        retranslate_tree(self)

    def accept(self):
        try:
            self.save(self.editor.keySequence().toString(QKeySequence.PortableText))
        except (ValueError, OSError) as exc:
            self.error_label.setText(describe_error(exc))
            return
        super().accept()

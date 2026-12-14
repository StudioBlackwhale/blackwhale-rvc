"""Use Qt's native numeric layout, protecting only the suffix from selection."""
from PySide6.QtWidgets import QSpinBox, QDoubleSpinBox


class UnitField:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._clamping_selection = False
        self.lineEdit().selectionChanged.connect(self._protect_unit)
        self.lineEdit().cursorPositionChanged.connect(self._protect_unit)

    def _protect_unit(self, *args):
        if self._clamping_selection or not self.suffix():
            return
        edit = self.lineEdit()
        text = edit.text()
        if not text.endswith(self.suffix()):
            return
        end = len(text) - len(self.suffix())
        self._clamping_selection = True
        try:
            start = edit.selectionStart()
            if start >= 0:
                stop = start + len(edit.selectedText())
                start, stop = min(start, end), min(stop, end)
                if stop > start:
                    if edit.cursorPosition() < stop:
                        edit.setSelection(stop, start - stop)
                    else:
                        edit.setSelection(start, stop - start)
                else:
                    edit.setCursorPosition(end)
            elif edit.cursorPosition() > end:
                edit.setCursorPosition(end)
        finally:
            self._clamping_selection = False


class IntegerField(UnitField, QSpinBox):
    pass


class DecimalField(UnitField, QDoubleSpinBox):
    pass

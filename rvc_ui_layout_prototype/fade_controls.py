"""Shared timing controls for the main window and staged model editor."""
from copy import deepcopy
from PySide6.QtCore import QObject, Signal, QSignalBlocker

from fade_modes import (COMBINED_MAX, INTEGRATED_HINT, SEPARATE_HINT, INTEGRATED_FADE_TIP,
                        read_fade_modes, mode_pair, switch_fade_mode)
from rvc_ui_layout_prototype.realtime_timing import FADE_KEY, LOOKAHEAD_KEY, FADE_MIN, FADE_MAX
from ui_i18n import tr, with_parameter_aliases


class FadeControls(QObject):
    changed = Signal()
    mode_changed = Signal(bool)

    def __init__(self, fade, future, toggle, state, parent):
        super().__init__(parent)
        self.fade, self.future, self.toggle = fade, future, toggle
        self._separate_tooltip = fade.property('i18n_toolTip') or fade.toolTip()
        self._loading = False
        self.load(state)
        fade.value_applied.connect(self._values_changed)
        future.value_applied.connect(self._values_changed)
        toggle.toggled.connect(self._mode_changed)

    def load(self, state):
        self._memory = read_fade_modes(state)
        self._apply()
        self.mode_changed.emit(self.integrated)

    @property
    def integrated(self):
        return self._memory['integrated']

    def memory(self):
        return deepcopy(self._memory)

    def parameters(self):
        fade, future = mode_pair(self._memory)
        return {FADE_KEY: fade, LOOKAHEAD_KEY: future}

    def _apply(self):
        self._loading = True
        try:
            with QSignalBlocker(self.toggle):
                self.toggle.setChecked(not self.integrated)
            self.fade.set_range(FADE_MIN, COMBINED_MAX if self.integrated else FADE_MAX)
            self.fade.set_value(self._memory['combined'] if self.integrated else self._memory['fade'])
            self.future.set_value(mode_pair(self._memory)[1])
            self.future.setVisible(not self.integrated)
            tip = INTEGRATED_HINT if self.integrated else SEPARATE_HINT
            self.toggle.setToolTip(tr(tip))
            self.toggle.setProperty('i18n_toolTip', tip)
            fade_tip = (with_parameter_aliases({FADE_KEY: INTEGRATED_FADE_TIP})[FADE_KEY]
                        if self.integrated else self._separate_tooltip)
            for item in (self.fade, self.fade.title_label):
                item.setToolTip(tr(fade_tip))
                item.setProperty('i18n_toolTip', fade_tip)
        finally:
            self._loading = False

    def _values_changed(self):
        if self._loading:
            return
        if self.integrated:
            self._memory['combined'] = round(float(self.fade.value_box.value()), 2)
            with QSignalBlocker(self.future):
                self.future.set_value(mode_pair(self._memory)[1])
        else:
            self._memory.update(separate_saved=True, fade=round(float(self.fade.value_box.value()), 2),
                                lookahead=round(float(self.future.value_box.value()), 2))
        self.changed.emit()

    def _mode_changed(self, checked):
        self._memory = switch_fade_mode(self._memory, not checked)
        self._apply()
        self.mode_changed.emit(self.integrated)
        self.changed.emit()

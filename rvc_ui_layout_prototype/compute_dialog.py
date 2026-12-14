"""Processing device (CUDA / DirectML / CPU), GPU and FP32 choice.  [BETA]

Only stages and saves the choice; it takes effect after a restart because the two GPU
backends live in separate runtimes (configs/compute_backend.py).  Never touches audio.
"""
from pathlib import Path
import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QFormLayout, QHBoxLayout, QVBoxLayout

from configs import compute_backend
from design_tokens import SETTINGS_ROW_SPACING
from error_text import describe_error
from ui_i18n import LocalLabel as QLabel, retranslate_tree, tr
from widgets import AppMessageDialog, ModelPresetDialog, button, checkbox, combo_box, settings_detail_hint

MODE_LABELS = (
    (compute_backend.AUTO, '自動'),
    (compute_backend.CUDA, 'NVIDIA（CUDA）'),
    (compute_backend.DIRECTML, 'AMD・Intel（DirectML）'),
    (compute_backend.CPU, 'CPU'),
)
BACKEND_NAMES = {compute_backend.CUDA: 'CUDA', compute_backend.DIRECTML: 'DirectML', compute_backend.CPU: 'CPU'}
RESTART_TITLE = '再起動して適用'
RESTART_MESSAGE = '処理デバイスの変更を適用するため、アプリを再起動します。変換中の場合は停止します。'
CPU_RECOVERY = 'GPUで処理を開始できませんでした。CPUに変更して再起動しますか？処理が遅くなる場合があります。キャンセルすると変換せずに設定を変更できます。'


def offer_cpu_recovery(window, reason):
    from shiboken6 import isValid
    if not isValid(window):
        return
    if QApplication.activeModalWidget() is not None:
        QTimer.singleShot(200, lambda: offer_cpu_recovery(window, reason))
        return
    import main_window as module
    dialog = AppMessageDialog('処理デバイスエラー', tr(CPU_RECOVERY) + '\n\n' + tr(str(reason)), window, confirm=True)
    accepted = dialog.exec() == QDialog.Accepted
    dialog.deleteLater()
    if not accepted:
        return
    previous = compute_backend.load_preference(module.APP_DATA_DIR)
    try:
        compute_backend.save_preference(module.APP_DATA_DIR,
            compute_backend.Preference(compute_backend.CPU, None, previous.force_fp32))
    except OSError as exc:
        window.statusBar().showMessage(describe_error(exc))
        return
    window.restart_for_compute()


def summary(data_dir):
    """One line for the settings row: the saved choice and what is running now."""
    chosen = compute_backend.load_preference(data_dir)
    text = tr(dict(MODE_LABELS)[chosen.mode])
    active = compute_backend.actual_backend()
    if active == 'unavailable' or os.environ.get(compute_backend.ENV_BLOCKED):
        text += ' - ' + tr('使用不可')
    elif active in BACKEND_NAMES:
        text += ' - ' + BACKEND_NAMES[active]
    return text


class ComputeDialog(QDialog):
    def __init__(self, root, data_dir, parent=None, adapters=None):
        super().__init__(parent)
        self.root, self.data_dir = Path(root), Path(data_dir)
        self.restart_requested = False
        self._initial = compute_backend.load_preference(self.data_dir)
        self._adapters = compute_backend.enumerate_adapters() if adapters is None else list(adapters)
        self._dml_available = compute_backend.dml_runtime_available(self.root)
        self.setWindowTitle('デバイス設定（ベータ）')
        self.setObjectName('ModelPresetDialog')
        self.setStyleSheet(ModelPresetDialog._style_sheet(self) + '''
            QComboBox[comboKind="MaterialComboBox"] { background: #F7F8FA; color: #202C3E; border: 1px solid #DFE4EC; border-radius: 13px; padding: 0 34px 0 12px; font-size: 13px; font-weight: 600; }
            QComboBox::drop-down { border: none; width: 0; }
            QComboBox::down-arrow { image: none; }
            QComboBox QAbstractItemView { background: white; color: #202C3E; selection-background-color: #304565; selection-color: white; padding: 6px; border: 1px solid #DFE4EC; }
            QComboBox QAbstractItemView::item { min-height: 30px; }
            QLabel#SettingsHint { color: #63738B; font-size: 12px; }
        ''')
        self.setMinimumSize(520, 330)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        options = QVBoxLayout()
        options.setContentsMargins(0, 0, 0, 0)
        options.setSpacing(4)
        layout.addLayout(options)
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(SETTINGS_ROW_SPACING)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        options.addLayout(form)

        self.mode_combo = combo_box([tr(text) for _, text in MODE_LABELS], expand=True)
        self.mode_combo.setToolTip('自動では NVIDIA GPU があれば CUDA、対応ランタイムとGPUがあれば DirectML、それ以外は CPU を使います。')
        if not self._dml_available:
            item = self.mode_combo.model().item(self._mode_index(compute_backend.DIRECTML))
            item.setEnabled(False)
        self.mode_combo.setCurrentIndex(self._mode_index(self._initial.mode))
        self.mode_label = QLabel('処理方式')
        self.mode_label.setBuddy(self.mode_combo)
        form.addRow(self.mode_label, self.mode_combo)

        self.gpu_combo = combo_box(expand=True)
        self.gpu_combo.setToolTip('複数のGPUがある場合に、使用するGPUを選びます。自動では専用メモリの多いGPUを優先します。')
        self.gpu_label = QLabel('使用するGPU')
        self.gpu_label.setBuddy(self.gpu_combo)
        form.addRow(self.gpu_label, self.gpu_combo)

        self.fp32_check = checkbox('')
        self.fp32_check.setFixedSize(24, 28)
        self.fp32_check.setAccessibleName(tr('FP32を強制'))
        self.fp32_check.setChecked(self._initial.force_fp32)
        self.fp32_label = QLabel('FP32を強制')
        self.fp32_label.setBuddy(self.fp32_check)
        fp32_help = '半精度（FP16）を使わず、常に単精度（FP32）で計算します。処理時間とGPUメモリ使用量が増える場合があります。'
        for control in (self.fp32_label, self.fp32_check):
            control.setToolTip(fp32_help)
        form.addRow(self.fp32_label, self.fp32_check)
        self.fp32_hint = settings_detail_hint(fp32_help)
        options.addWidget(self.fp32_hint)

        self.hint = QLabel('')
        self.hint.setObjectName('SettingsHint')
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.error_label = QLabel('')
        self.error_label.setTextFormat(Qt.PlainText)
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        layout.addStretch(1)
        actions = QHBoxLayout()
        actions.addStretch(1)
        save = button('保存', 'DialogPrimary', fixed_width=92)
        save.clicked.connect(self.accept)
        actions.addWidget(save)
        cancel = button('キャンセル', 'DialogOutlined', fixed_width=92)
        cancel.setToolTip('この編集を破棄して閉じます。')
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        layout.addLayout(actions)
        retranslate_tree(self)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        self._fill_gpus(self._initial.gpu)
        self._sync()

    @staticmethod
    def _mode_index(mode):
        return [key for key, _ in MODE_LABELS].index(mode)

    def _mode(self):
        return MODE_LABELS[self.mode_combo.currentIndex()][0]

    def _backend(self):
        """The backend the staged mode would run on this machine."""
        return compute_backend.resolve_backend(self._mode(), self._adapters, self._dml_available)

    def _fill_gpus(self, selected=None):
        self.gpu_combo.blockSignals(True)
        self.gpu_combo.clear()
        self.gpu_combo.addItem(tr('自動'), None)
        for text, gpu in compute_backend.selectable_adapters(self._adapters, self._backend()):
            self.gpu_combo.addItem(text, gpu)
            if selected == gpu:
                self.gpu_combo.setCurrentIndex(self.gpu_combo.count() - 1)
        if selected and self.gpu_combo.currentIndex() == 0:
            # Preserve a disconnected saved GPU on unrelated edits.
            self.gpu_combo.addItem(tr('使用不可') + ': ' + selected['name'], selected)
            index = self.gpu_combo.count() - 1
            self.gpu_combo.model().item(index).setEnabled(False)
            self.gpu_combo.setCurrentIndex(index)
        self.gpu_combo.blockSignals(False)

    def _mode_changed(self, *args):
        # A GPU the new mode cannot use falls back to 自動 instead of staying
        # selected as a disabled "使用不可" entry (that preservation is for a
        # disconnected saved GPU on unrelated edits, not for a mode switch).
        selected = self.gpu_combo.currentData()
        usable = [gpu for _, gpu in compute_backend.selectable_adapters(self._adapters, self._backend())]
        self._fill_gpus(selected if selected in usable else None)
        self._sync()

    def _sync(self):
        backend = self._backend()
        choosable = self.gpu_combo.count() > 1
        for control in (self.gpu_label, self.gpu_combo):
            control.setVisible(backend != compute_backend.CPU)
            control.setEnabled(choosable)
        # FP16 exists only on CUDA; hide the option where it cannot apply.
        for control in (self.fp32_label, self.fp32_check, self.fp32_hint):
            control.setVisible(backend == compute_backend.CUDA)
        if not self._dml_available:
            self.hint.setText(tr('DirectML用ランタイムがインストールされていないため、DirectMLは選択できません。'))
        elif backend == compute_backend.DIRECTML:
            self.hint.setText(tr('DirectMLはベータ機能です。一部の機能は使用できず、表示されません。変更は再起動後に適用されます。'))
        else:
            self.hint.setText(tr('変更は再起動後に適用されます。'))

    def value(self):
        backend = self._backend()
        gpu = self.gpu_combo.currentData() if backend != compute_backend.CPU else None
        return compute_backend.Preference(self._mode(), gpu, self.fp32_check.isChecked())

    def accept(self):
        chosen = self.value()
        if chosen == self._initial:
            super().accept()
            return
        confirm = AppMessageDialog(RESTART_TITLE, RESTART_MESSAGE, self, confirm=True)
        accepted = confirm.exec() == QDialog.Accepted
        confirm.deleteLater()
        if not accepted:
            return  # keep editing; nothing was saved
        try:
            compute_backend.save_preference(self.data_dir, chosen)
        except OSError as exc:
            self.error_label.setText(describe_error(exc))
            return
        self.restart_requested = True
        super().accept()

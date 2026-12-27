"""Processing device, GPU and FP32 choice.

The staged choice is applied at restart. Never touches audio.
"""
import logging
import os
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QFormLayout, QHBoxLayout, QVBoxLayout

from configs import compute_backend
from design_tokens import SETTINGS_ROW_SPACING
from error_text import describe_error
from onnx_cache_ui import OnnxCachePanel
from ui_i18n import LocalLabel as QLabel, retranslate_tree, tr
from widgets import AppMessageDialog, ModelPresetDialog, button, checkbox, combo_box, settings_detail_hint
from window_presentation import dialog_height_limit, keep_dialog_visible

PROVIDER_NAMES = {compute_backend.VENDOR_AMD: 'AMD MIGraphX', compute_backend.VENDOR_INTEL: 'Intel OpenVINO'}
WINML_LABEL = 'AMD MIGraphX / Intel OpenVINO（ベータ）'
WINML_HINT = 'ベータ版ではv2 F0モデルとRMVPEの組み合わせのみ対応しています。初回の準備には時間がかかります。変更は再起動後に適用されます。'
WINML_RECOVERY = '選択したAMD・Intel GPUを使用できません。GPUとグラフィックスドライバーが対応しているか確認してください。'
AUTO_HINT = '自動ではNVIDIAにCUDA、AMDにMIGraphX、IntelにOpenVINOを使います。対応するGPUがなければCPUを使います。'
NO_CUDA_HINT = 'この構成にはCUDAが含まれていません。自動では対応するAMD・Intel GPUを優先し、使用できない場合はCPUを使います。'
MODE_LABELS = (
    (compute_backend.AUTO, '自動'),
    (compute_backend.CUDA, 'NVIDIA（CUDA）'),
    (compute_backend.WINDOWS_ML, WINML_LABEL),
    (compute_backend.CPU, 'CPU'),
)
BACKEND_NAMES = {compute_backend.CUDA: 'CUDA', compute_backend.CPU: 'CPU', compute_backend.WINDOWS_ML: 'MIGraphX / OpenVINO'}
RESTART_TITLE = '再起動して適用'
RESTART_MESSAGE = '他のタブの変更も保存してアプリを再起動します。変換中の場合は停止します。'
SAVE_RESTART = '保存して再起動'
CPU_RECOVERY = 'GPUで処理を開始できませんでした。CPUに変更して再起動しますか？処理が遅くなる場合があります。キャンセルすると変換せずに設定を変更できます。'


def _can_offer_recovery(window):
    from shiboken6 import isValid
    return (isValid(window) and not QApplication.closingDown()
            and not getattr(window, '_shutting_down', False)
            and not getattr(window, '_showing_cpu_recovery', False))


def schedule_cpu_recovery(window, reason, delay=0):
    """Keep only the most recent failure and one window-owned retry timer."""
    if not _can_offer_recovery(window):
        return
    timer = getattr(window, '_cpu_recovery_timer', None)
    if timer is None:
        timer = window._cpu_recovery_timer = QTimer(window)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: offer_cpu_recovery(window, window._cpu_recovery_reason))
        QApplication.instance().aboutToQuit.connect(timer.stop)
    window._cpu_recovery_reason = reason
    if not timer.isActive():
        timer.start(delay)


def offer_cpu_recovery(window, reason):
    if not _can_offer_recovery(window):
        return
    if QApplication.activeModalWidget() is not None:
        schedule_cpu_recovery(window, reason, 200)
        return
    timer = getattr(window, '_cpu_recovery_timer', None)
    if timer is not None:
        timer.stop()
    window._showing_cpu_recovery = True
    try:
        _show_cpu_recovery(window, reason)
    finally:
        window._showing_cpu_recovery = False


def _show_cpu_recovery(window, reason):
    import main_window as module
    if compute_backend.active_backend() == compute_backend.WINDOWS_ML:
        detail = tr(WINML_RECOVERY)
        logging.getLogger(__name__).warning("ONNX GPU device failure: %s", reason)
    else:
        detail = tr(str(reason))
    dialog = AppMessageDialog('処理デバイスエラー', tr(CPU_RECOVERY) + '\n\n' + detail, window, confirm=True, confirm_text='CPUで再起動')
    accepted = dialog.exec() == QDialog.Accepted
    dialog.deleteLater()
    if not accepted or getattr(window, '_shutting_down', False):
        return
    previous = compute_backend.load_preference(module.APP_DATA_DIR)
    try:
        compute_backend.save_preference(module.APP_DATA_DIR,
            previous._replace(mode=compute_backend.CPU, gpu=None))
    except OSError as exc:
        window.statusBar().showMessage(describe_error(exc))
        return
    window.restart_for_compute()


def summary(data_dir, root=None):
    """One line for the settings row: the saved choice and what is running now."""
    chosen = compute_backend.load_preference(data_dir)
    active = compute_backend.actual_backend()
    adapters = []
    if chosen.mode == compute_backend.WINDOWS_ML or active == compute_backend.WINDOWS_ML:
        adapters = compute_backend.enumerate_adapters()
        if root is not None:
            adapters = compute_backend.runtime_adapters(adapters, compute_backend.cuda_runtime_available(root))
        chosen = compute_backend.load_effective_preference(data_dir, adapters)
    text = tr(dict(MODE_LABELS)[chosen.mode])
    if active == 'unavailable' or os.environ.get(compute_backend.ENV_BLOCKED):
        text += ' - ' + tr('使用不可')
    elif active == compute_backend.WINDOWS_ML and chosen.mode in (compute_backend.AUTO, active):
        vendor = compute_backend.winml_vendor(compute_backend.request_from_environment().gpu, adapters)
        provider = PROVIDER_NAMES.get(vendor)
        if chosen.mode == compute_backend.AUTO:
            text += ' - ' + (provider or BACKEND_NAMES[active])
        elif provider:
            text = provider
    elif active in BACKEND_NAMES and chosen.mode != active:
        text += ' - ' + BACKEND_NAMES[active]
    return text


def _cuda_names():
    # Only needed for duplicate DXGI display names. Do not import torch at startup.
    import torch
    return [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())]


class _CheckLabel(QLabel):
    """Keep the option text clickable when the checkbox occupies its own column."""
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.buddy().click()
            event.accept()
        else:
            super().mouseReleaseEvent(event)


def _add_cuda_option(form, title, description, checked):
    check = checkbox('', checked)
    check.setFixedSize(24, 28)
    label = _CheckLabel(title)
    label.setCursor(Qt.PointingHandCursor)
    label.setBuddy(check)
    check.setAccessibleName(label.text())
    for control in (label, check):
        control.setToolTip(description)
    hint = settings_detail_hint(description)
    form.addRow(label, check)
    form.addRow(hint)
    return label, check, hint


class ComputeDialog(QDialog):
    def __init__(self, root, data_dir, parent=None, adapters=None):
        super().__init__(parent)
        self.root, self.data_dir = Path(root), Path(data_dir)
        self.restart_requested = False
        self._has_cuda = compute_backend.cuda_runtime_available(self.root)
        self._adapters = compute_backend.runtime_adapters(
            compute_backend.enumerate_adapters() if adapters is None else adapters, self._has_cuda)
        self._initial = compute_backend.load_effective_preference(self.data_dir, self._adapters)
        self._invalid_auto = compute_backend.invalid_auto_gpu(self.data_dir)
        self._winml_available = compute_backend.winml_available(self.root)
        self._cuda_choices = None
        self.setWindowTitle('GPU・CPU 設定')
        self.setObjectName('ModelPresetDialog')
        self.setStyleSheet(ModelPresetDialog._style_sheet(self) + '''
            QComboBox[comboKind="MaterialComboBox"] { background: #F7F8FA; color: #202C3E; border: 1px solid #DFE4EC; border-radius: 13px; padding: 0 34px 0 12px; font-size: 13px; font-weight: 600; }
            QComboBox::drop-down { border: none; width: 0; }
            QComboBox::down-arrow { image: none; }
            QComboBox QAbstractItemView { background: white; color: #202C3E; selection-background-color: #304565; selection-color: white; padding: 6px; border: 1px solid #DFE4EC; }
            QComboBox QAbstractItemView::item { min-height: 30px; }
            QLabel#SettingsHint { color: #63738B; font-size: 12px; }
            QPushButton#DialogOutlined:disabled, QPushButton#DialogPrimary:disabled {
                background: #F7F8FA; color: #63738B; border-color: #DFE4EC;
            }
        ''')
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        compact = dialog_height_limit(self) < 470
        inset = 12 if compact else 20
        layout.setContentsMargins(24, inset, 24, inset)
        layout.setSpacing(8 if compact else 14)
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(min(8, SETTINGS_ROW_SPACING) if compact else SETTINGS_ROW_SPACING)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        layout.addLayout(form)

        self.mode_combo = combo_box([tr(text) for _, text in MODE_LABELS], expand=True)
        enabled = self._winml_available and bool(
            compute_backend.selectable_adapters(self._adapters, compute_backend.WINDOWS_ML))
        self.mode_combo.model().item(self._mode_index(compute_backend.WINDOWS_ML)).setEnabled(enabled)
        self.mode_combo.setToolTip(AUTO_HINT if self._has_cuda else NO_CUDA_HINT)
        if not self._has_cuda:
            cuda = self._mode_index(compute_backend.CUDA)
            self.mode_combo.model().item(cuda).setEnabled(False)
            self.mode_combo.setItemData(cuda, tr(NO_CUDA_HINT), Qt.ToolTipRole)
        self.mode_combo.setCurrentIndex(self._mode_index(self._initial.mode))
        self.mode_label = QLabel('処理方式')
        self.mode_label.setBuddy(self.mode_combo)
        form.addRow(self.mode_label, self.mode_combo)

        self.gpu_combo = combo_box(expand=True)
        self.gpu_combo.setToolTip('複数のGPUがある場合に、使用するGPUを選びます。CUDAの自動選択では、対応する最初のGPUを使います。')
        self.gpu_label = QLabel('使用するGPU')
        self.gpu_label.setBuddy(self.gpu_combo)
        form.addRow(self.gpu_label, self.gpu_combo)

        self.fp32_label, self.fp32_check, self.fp32_hint = _add_cuda_option(
            form, 'FP32を強制',
            '半精度（FP16）を使わず、常に単精度（FP32）で計算します。処理時間とGPUメモリ使用量が増える場合があります。',
            self._initial.force_fp32)
        self.dpdfnet_cuda_label, self.dpdfnet_cuda_check, self.dpdfnet_cuda_hint = _add_cuda_option(
            form, 'AI入力ノイズ除去にCUDAを使用',
            'リアルタイム変換とファイル変換に適用されます。CUDAが使えない場合はCPUを使用します。',
            self._initial.dpdfnet_cuda)

        self.hint = QLabel('')
        self.hint.setObjectName('SettingsHint')
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.cache_panel = OnnxCachePanel(getattr(parent, 'window', None), self)
        layout.addWidget(self.cache_panel)
        self.error_label = QLabel('')
        self.error_label.setTextFormat(Qt.PlainText)
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        layout.addWidget(self.error_label)
        layout.addStretch(1)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.save_button = button('保存', 'DialogPrimary')
        self.save_button.clicked.connect(self.accept)
        cancel = button('キャンセル', 'DialogOutlined')
        cancel.setToolTip('この編集を破棄して閉じます。')
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        actions.addWidget(self.save_button)
        self.setTabOrder(cancel, self.save_button)
        self.cache_panel.layout_changed.connect(self._fit_content, Qt.QueuedConnection)
        self.cache_panel.clearing_changed.connect(self.save_button.setDisabled)
        self.cache_panel.clearing_changed.connect(cancel.setDisabled)
        layout.addLayout(actions)
        retranslate_tree(self)
        self._gpu_hint = self.gpu_combo.toolTip()
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        self.gpu_combo.currentIndexChanged.connect(self._sync)
        self.fp32_check.toggled.connect(self._sync_save_action)
        self.dpdfnet_cuda_check.toggled.connect(self._sync_save_action)
        self._fill_gpus(self._initial.gpu, restoring=True)
        self._sync()

    def _mode_index(self, mode):
        return [key for key, _ in MODE_LABELS].index(mode)

    def _mode(self):
        return MODE_LABELS[self.mode_combo.currentIndex()][0]

    def _backend(self):
        """The backend the staged mode would run on this machine."""
        if self._mode() == compute_backend.AUTO and self.gpu_combo.currentData():
            pinned = compute_backend.auto_gpu_backend(self.gpu_combo.currentData(), self._adapters)
            if pinned:
                return pinned
        return compute_backend.resolve_backend(self._mode(), self._adapters, self._winml_available)

    def _gpu_choices(self):
        mode = self._mode()
        if mode == compute_backend.WINDOWS_ML:
            return compute_backend.selectable_adapters(self._adapters, mode) if self._winml_available else []
        if mode == compute_backend.CPU:
            return []
        if self._cuda_choices is None:
            choices = compute_backend.selectable_adapters(self._adapters, compute_backend.CUDA)
            # A virtual display can duplicate a physical GPU in DXGI. Retain
            # same-name CUDA devices only when CUDA can also see them.
            if any(item["ordinal"] for _, item in choices):
                try:
                    names = _cuda_names()
                except (ImportError, OSError, RuntimeError, AssertionError):
                    names = []
                choices = [(label, item) for label, item in choices
                           if compute_backend.match_device(names, item) is not None]
            self._cuda_choices = choices
        if mode == compute_backend.CUDA or not self._winml_available:
            return self._cuda_choices
        choices = compute_backend.selectable_adapters(self._adapters, compute_backend.AUTO)
        return self._cuda_choices + [(label, gpu) for label, gpu in choices
                                     if compute_backend.auto_gpu_backend(gpu, self._adapters) == compute_backend.WINDOWS_ML]

    def _fill_gpus(self, selected=None, *, restoring=False):
        self.gpu_combo.blockSignals(True)
        self.gpu_combo.clear()
        # A migrated device preference with no GPU must remain unpinned when
        # the dialog is merely opened and accepted. New explicit choices pick a GPU.
        if self._mode() != compute_backend.WINDOWS_ML:
            self.gpu_combo.addItem(tr('自動'), None)
        elif restoring and selected is None:
            self.gpu_combo.addItem(tr('使用不可' if os.environ.get(compute_backend.ENV_BLOCKED) else '自動'), None)
            self.gpu_combo.model().item(0).setEnabled(False)
        choices = self._gpu_choices()
        for text, gpu in choices:
            self.gpu_combo.addItem(text, gpu)
            if selected == gpu:
                self.gpu_combo.setCurrentIndex(self.gpu_combo.count() - 1)
        if (restoring and self._invalid_auto) or (selected and selected not in [gpu for _, gpu in choices]):
            # A malformed preference and an explicit reset to Auto both decode
            # to gpu=None. Keep their rows distinct until the user confirms.
            unavailable = tr('使用不可')
            if selected:
                unavailable += ': ' + selected['name']
            self.gpu_combo.addItem(unavailable, selected)
            index = self.gpu_combo.count() - 1
            self.gpu_combo.model().item(index).setEnabled(False)
            self.gpu_combo.setCurrentIndex(index)
        for index in range(self.gpu_combo.count()):
            self.gpu_combo.setItemData(index, self.gpu_combo.itemText(index), Qt.ToolTipRole)
        self.gpu_combo.blockSignals(False)

    def _mode_changed(self, *args):
        # Retain only GPUs the new mode can use on an explicit mode switch.
        selected = self.gpu_combo.currentData()
        usable = [gpu for _, gpu in self._gpu_choices()]
        self._fill_gpus(selected if selected in usable else None)
        self._sync()

    def _winml_vendor(self):
        if not self._winml_available or self._backend() != compute_backend.WINDOWS_ML:
            return None
        gpu = self.gpu_combo.currentData()
        if gpu is None:
            if self.gpu_combo.currentIndex() != 0:
                return None
            if (self._initial.gpu is None and compute_backend.active_backend() == compute_backend.WINDOWS_ML
                    and not os.environ.get(compute_backend.ENV_WINML_PROBE)):
                gpu = compute_backend.request_from_environment().gpu
            else:
                # The highest-VRAM GPU may not be accepted by its provider.
                if len(compute_backend._winml_candidates(self._adapters)) > 1:
                    return None
                gpu = compute_backend._default_gpu(self._adapters)
        return compute_backend.winml_vendor(gpu, self._adapters)

    def _sync(self):
        backend = self._backend()
        missing_cuda = self._mode() == compute_backend.CUDA and not self._has_cuda
        choosable = self.gpu_combo.count() > 1 and not missing_cuda
        # With no connected hardware, Auto can still have a saved GPU to clear.
        show_gpu = backend != compute_backend.CPU or (self._mode() == compute_backend.AUTO and choosable)
        for control in (self.gpu_label, self.gpu_combo):
            control.setVisible(show_gpu)
            control.setEnabled(choosable)
        # Keep both preferences while switching to a backend where they cannot apply.
        for control in (self.fp32_label, self.fp32_check, self.fp32_hint,
                        self.dpdfnet_cuda_label, self.dpdfnet_cuda_check, self.dpdfnet_cuda_hint):
            control.setVisible(backend == compute_backend.CUDA and self._has_cuda)
        if missing_cuda:
            self.hint.setText(tr(NO_CUDA_HINT))
        elif backend == compute_backend.WINDOWS_ML:
            provider = PROVIDER_NAMES.get(self._winml_vendor())
            if (provider is None and self._winml_available and self.gpu_combo.currentIndex() == 0
                    and self.gpu_combo.currentData() is None):
                provider = BACKEND_NAMES[backend]
            self.hint.setText(provider + ' · ' + tr(WINML_HINT) if provider else tr(WINML_RECOVERY))
        else:
            self.hint.setText(tr('変更は再起動後に適用されます。'))
        self.cache_panel.set_device_active(backend == compute_backend.WINDOWS_ML)
        self._sync_save_action()
        # A translated CUDA option can take up most of the label column.
        # Reserve the selected adapter width, but bound unusually long names.
        gpu = self.gpu_combo.currentText() if show_gpu and self.gpu_combo.currentData() else ''
        self.gpu_combo.setToolTip(gpu + '\n' + self._gpu_hint if gpu else self._gpu_hint)
        self.ensurePolished()
        self.gpu_combo.setMinimumWidth(min(350, self.gpu_combo.fontMetrics().horizontalAdvance(gpu) + 48))
        self.setMinimumWidth(max(520, self.layout().minimumSize().width()))
        self._fit_content()

    def _fit_content(self):
        # Fit wrapped explanations and reclaim space when CUDA or cache controls disappear.
        if self.isVisible():
            self.layout().activate()
            hint = self.sizeHint()
            self.resize(max(self.width(), hint.width()), min(hint.height(), dialog_height_limit(self)))
            keep_dialog_visible(self)

    def _show_error(self, reason):
        self.error_label.setText(reason)
        self.error_label.show()
        self._fit_content()

    def _needs_restart(self):
        choice = self.value()
        reset = self._invalid_auto and choice.mode == compute_backend.AUTO and self.gpu_combo.currentIndex() == 0
        return choice != self._initial or reset

    def _sync_save_action(self):
        restart = self._needs_restart()
        self.save_button.setText(SAVE_RESTART if restart else '保存')
        self.save_button.setToolTip(RESTART_MESSAGE if restart else '保存')

    def value(self):
        # Auto can currently resolve to CPU while a saved GPU is disconnected.
        gpu = self.gpu_combo.currentData() if self._mode() != compute_backend.CPU else None
        return compute_backend.Preference(self._mode(), gpu, self.fp32_check.isChecked(),
                                          self.dpdfnet_cuda_check.isChecked())

    def reject(self):
        if not self.cache_panel.clearing:
            super().reject()

    def accept(self):
        if not self.save_button.isEnabled():
            return
        chosen = self.value()
        reset_auto = self._invalid_auto and chosen.mode == compute_backend.AUTO and chosen.gpu is None
        if not self._needs_restart():
            super().accept()
            return
        if chosen.mode == compute_backend.CUDA and not self._has_cuda:
            self._show_error(tr(NO_CUDA_HINT))
            return
        if reset_auto and self.gpu_combo.currentIndex() != 0:
            self._show_error(tr(compute_backend.UNAVAILABLE))
            return
        if chosen.mode == compute_backend.WINDOWS_ML and (
                not self._winml_available or chosen.gpu not in [gpu for _, gpu in self._gpu_choices()]):
            self._show_error(tr(compute_backend.UNAVAILABLE))
            return
        confirm = AppMessageDialog(RESTART_TITLE, RESTART_MESSAGE, self, confirm=True, confirm_text='再起動')
        accepted = confirm.exec() == QDialog.Accepted
        confirm.deleteLater()
        if not accepted:
            return  # keep editing; nothing was saved
        try:
            compute_backend.save_preference(self.data_dir, chosen)
        except OSError as exc:
            self._show_error(describe_error(exc))
            return
        self.restart_requested = True
        super().accept()

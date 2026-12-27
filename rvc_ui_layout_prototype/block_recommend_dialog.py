"""Block-length recommendation dialog: choose a priority, measure, then apply or cancel.

Nothing is saved here. "Apply" only reports the chosen values to the caller,
which sets the sliders; the existing 設定保存 button stores them.
"""
import logging

from PySide6.QtCore import QThread, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout

import design_tokens as colors
from error_text import describe_error
from ui_i18n import (LocalButton as QPushButton, LocalLabel as QLabel, font_family,
                     is_catalog_message, retranslate_tree, tr)
from widgets import radio
from window_presentation import PreparedDialog as QDialog

import block_recommend as rec

log = logging.getLogger(__name__)


class RecommendationWorker(QThread):
    progressed = Signal(str, int)
    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, job, parent=None):
        super().__init__(parent)
        self.job = job

    def run(self):
        try:
            result = self.job.run(progress=lambda stage, value: self.progressed.emit(stage, int(value)))
        except rec.Cancelled:
            self.cancelled.emit()
        except Exception as exc:  # the dialog shows it; nothing was changed
            log.exception("Block recommendation failed")
            self.failed.emit(describe_error(exc) or type(exc).__name__)
        else:
            self.succeeded.emit(result)


def _seconds(ticks):
    return f"{ticks / 100:.2f}"


class BlockRecommendDialog(QDialog):
    """States: intro -> measuring -> result (found / not found / failed)."""

    def __init__(self, model_name, settings, job_factory, parent=None):
        super().__init__(parent)
        self.setModal(True)
        self.setObjectName("BlockRecommendDialog")
        self.setWindowTitle(tr("サンプリング長さの推奨"))
        self.setFixedWidth(460)
        self.settings = settings
        self.job_factory = job_factory
        self.worker = None
        self.job = None
        self._cancel_requested = False
        self._outcome = None
        self.recommendation = None
        self.chosen = None  # {"block_time": float, "processes": int|None} after 適用
        self.setStyleSheet(
            f"""
            QDialog#BlockRecommendDialog {{ background: {colors.CARD}; border: 1px solid {colors.BORDER}; border-radius: 18px; color: {colors.TEXT}; font-family: "{font_family()}"; }}
            QLabel {{ background: transparent; border: none; }}
            QLabel#RecTitle {{ color: {colors.TEXT}; font-size: 20px; font-weight: 800; }}
            QLabel#RecBody {{ color: {colors.TEXT_SECONDARY}; font-size: 13px; font-weight: 500; }}
            QLabel#RecValue {{ color: {colors.TEXT}; font-size: 22px; font-weight: 800; }}
            QPushButton {{ background: {colors.PRIMARY}; border: 1px solid {colors.PRIMARY}; border-radius: 18px; color: {colors.WHITE}; font-size: 13px; font-weight: 800; min-width: 120px; min-height: 36px; padding: 0 16px; }}
            QPushButton:hover {{ background: {colors.PRIMARY_LIGHT}; border-color: {colors.PRIMARY_LIGHT}; }}
            QPushButton:pressed {{ background: {colors.PRIMARY_PRESSED}; border-color: {colors.PRIMARY_PRESSED}; }}
            QPushButton#CancelAction {{ background: {colors.CARD}; border-color: {colors.BORDER_2}; color: {colors.TEXT}; }}
            QPushButton#CancelAction:hover {{ background: {colors.FIELD}; border-color: {colors.PRIMARY}; }}
            QPushButton#CancelAction:pressed {{ background: {colors.PURPLE_DARK}; }}
            QPushButton:disabled {{ background: {colors.BORDER}; border-color: {colors.BORDER}; }}
            """)
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 22)
        root.setSpacing(10)
        title = QLabel("サンプリング長さの推奨")
        title.setObjectName("RecTitle")
        root.addWidget(title)
        self.model_label = QLabel()
        self.model_label.setObjectName("RecBody")
        self.model_label.setTextFormat(Qt.PlainText)
        self.model_label.setWordWrap(True)
        root.addWidget(self.model_label)
        self.model_label.ensurePolished()
        # Qt word wrapping cannot split long model filenames. Keep both ends
        # visible and expose the full, untranslated name on hover.
        self.model_label.setProperty("literalText", True)
        self.model_label.setToolTip(model_name)
        self.model_label.setAccessibleName(model_name)
        margins = root.contentsMargins()
        template = "モデル: {name} / 現在のサンプリング長さ: {block}秒"
        metrics = self.model_label.fontMetrics()
        prefix = tr(template).partition("{name}")[0]
        reserved = margins.left() + margins.right() + metrics.horizontalAdvance(prefix) + 8
        full_width = reserved + metrics.horizontalAdvance(model_name)
        # Widen only when doing so can preserve the full name in a compact dialog.
        if self.width() < full_width <= min(540, self.screen().availableGeometry().width() - 24):
            self.setFixedWidth(full_width)
        available = self.width() - reserved
        name = metrics.elidedText(model_name, Qt.ElideMiddle, available)
        self.model_label.set_formatted_text(template, name=name, block=_seconds(rec.to_ticks(settings.block_time)))
        self.body = QLabel(
            "現在の設定のまま、処理が間に合う最も短いサンプリング長さを測定します。"
            "マイクは使わず、音も出しません。変更されるのはサンプリング長さだけです"
            "（harvestではプロセス数も）。音質の推奨ではありません。")
        self.body.setObjectName("RecBody")
        self.body.setTextFormat(Qt.PlainText)
        self.body.setWordWrap(True)
        root.addWidget(self.body)
        self.stable_radio = radio("安定優先", True)
        self.fast_radio = radio("遅延優先")
        self.stable_radio.setToolTip("処理時間をブロックの70%（瞬間最大90%）以内に抑えます。")
        self.fast_radio.setToolTip("処理時間をブロックの80%（瞬間最大95%）まで許容します。他のアプリの負荷で途切れやすくなります。")
        choices = QHBoxLayout()
        choices.addWidget(self.stable_radio)
        choices.addWidget(self.fast_radio)
        choices.addStretch(1)
        root.addLayout(choices)
        self.hint = QLabel("ゲームやOBSなど、一緒に使うアプリを起動した状態で測定すると、より実際に近い結果になります。")
        self.hint.setObjectName("RecBody")
        self.hint.setWordWrap(True)
        root.addWidget(self.hint)
        self.value_label = QLabel()
        self.value_label.setObjectName("RecValue")
        self.value_label.setAlignment(Qt.AlignCenter)
        self.value_label.hide()
        root.addWidget(self.value_label)
        root.addStretch(1)
        footer = QHBoxLayout()
        footer.addStretch(1)
        self.cancel_button = QPushButton("キャンセル")
        self.cancel_button.setObjectName("CancelAction")
        self.cancel_button.setToolTip("設定を変更せずに閉じます。")
        self.cancel_button.clicked.connect(self._on_cancel)
        self.primary_button = QPushButton("測定開始")
        self.primary_button.setToolTip("マイクや音声出力を使わずに、このモデルの処理時間を測定します。")
        self.primary_button.clicked.connect(self._on_primary)
        for b in (self.cancel_button, self.primary_button):
            b.setAutoDefault(False)
            b.setCursor(Qt.PointingHandCursor)
            footer.addWidget(b)
        footer.addStretch(1)
        root.addLayout(footer)
        self._state = "intro"
        retranslate_tree(self)
        self._fit_content()

    def _fit_content(self):
        self.ensurePolished()
        width = self.width() - self.layout().contentsMargins().left() - self.layout().contentsMargins().right()
        for label in (self.model_label, self.body, self.hint):
            label.setMinimumHeight(max(0, label.heightForWidth(width)))
        self.adjustSize()

    # -- flow --------------------------------------------------------------------------
    def criteria(self):
        return rec.LOW_LATENCY if self.fast_radio.isChecked() else rec.STABLE

    def _on_primary(self):
        if self._state == "intro":
            self._start()
        elif self._state == "found":
            result = self.recommendation
            self.chosen = {"block_time": result.recommended_ticks / 100.0, "processes": result.processes}
            self.accept()
        else:
            self.reject()

    def _on_cancel(self):
        if self._state == "measuring":
            if self._cancel_requested:
                return
            self._cancel_requested = True
            self.cancel_button.setEnabled(False)
            self.body.setText("キャンセルしています…")
            if self.job is not None:
                self.job.cancel()
            return
        self.reject()

    def reject(self):
        if self._state == "measuring":
            self._on_cancel()  # wait for the worker; closing comes from its signal
            return
        super().reject()

    def done(self, code):
        # Escape, native close and direct accept/done must all keep the
        # nested event loop running until the thread has stopped.
        if self.worker is not None:
            self._on_cancel()
            return
        super().done(code)

    def _start(self):
        self._state = "measuring"
        self.cancel_button.setToolTip("測定を中止します。設定は変更しません。")
        self.stable_radio.setEnabled(False)
        self.fast_radio.setEnabled(False)
        self.primary_button.setEnabled(False)
        self.body.setText("モデルを読み込んでいます…")
        self.job = self.job_factory(self.settings, self.criteria())
        self.worker = RecommendationWorker(self.job, self)
        self.worker.progressed.connect(self._on_progress)
        self.worker.succeeded.connect(self._save_result)
        self.worker.failed.connect(self._save_failure)
        self.worker.finished.connect(self._on_worker_finished)
        self.worker.start()

    def _save_result(self, result):
        self._outcome = (self._on_result, result)

    def _save_failure(self, message):
        self._outcome = (self._on_failed, message)

    def _on_worker_finished(self):
        worker = self.worker
        if worker is None:
            return
        # The custom result signal can arrive inside run(). Even finished()
        # can precede native thread cleanup. Poll without blocking Qt.
        if not worker.wait(0):
            QTimer.singleShot(10, self, self._on_worker_finished)
            return
        worker.deleteLater()
        self.worker = self.job = None
        outcome, self._outcome = self._outcome, None
        if self._cancel_requested or outcome is None:
            self._on_cancelled()
        else:
            callback, value = outcome
            callback(value)

    def finish_interrupted_measurement(self):
        # Only reached with an active worker when Qt has already stopped
        # dispatching the modal loop (e.g. OS shutdown). No queued signals
        # or GUI actions are needed by the job to complete cancellation.
        if self.worker is not None:
            self._on_cancel()
            self.worker.wait()

    def _on_progress(self, stage, value):
        if self._cancel_requested:
            return
        if stage == "load":
            self.body.setText("モデルを読み込んでいます…")
        elif stage == "processes":
            self.body.set_formatted_text("プロセス数 {count} を測定中…", count=value)
        elif stage == "confirm":
            self.body.set_formatted_text("{block}秒を長めに再確認中…", block=_seconds(value))
        else:
            self.body.set_formatted_text("{block}秒を測定中…", block=_seconds(value))

    def _finish(self, state, primary_text):
        self._state = state
        self.primary_button.setText(primary_text)
        self.primary_button.setToolTip("適用しても保存はされません。残す場合は「設定を保存」を押してください。" if state == "found" else primary_text)
        self.cancel_button.setToolTip("設定を変更せずに閉じます。")
        self.primary_button.setEnabled(True)
        self.cancel_button.setEnabled(True)
        self.cancel_button.setVisible(state == "found")
        self.hint.hide()
        self._fit_content()

    def _on_result(self, result):
        self.recommendation = result
        if result.found:
            final = result.final
            block_ms = result.recommended_ticks * 10.0
            self.value_label.set_formatted_text("{current}秒 → {recommended}秒",
                                                current=_seconds(result.current_ticks),
                                                recommended=_seconds(result.recommended_ticks))
            self.value_label.show()
            text = tr("95%のブロックを {p95} ms 以内に処理しました（ブロック長 {block} ms の {ratio}%）。最長は {peak} ms です。").format(
                p95=f"{final.p95_ms:.0f}", peak=f"{final.max_ms:.0f}", block=f"{block_ms:.0f}",
                ratio=f"{100 * final.p95_ms / block_ms:.0f}")
            change = result.recommended_ticks - result.current_ticks
            text += "\n" + tr("サンプリング長の変化 {sign}{delta} ms（測定時 {rate} Hz）").format(
                sign="+" if change > 0 else "", delta=change * 10, rate=result.samplerate or "-")
            if result.processes:
                text += "\n" + tr("プロセス数: {count}").format(count=result.processes)
            text += "\n" + tr("適用しても保存はされません。残す場合は「設定を保存」を押してください。")
            self.body.setText(text)
            self._finish("found", "適用")
        else:
            self.body.setText(
                "現在の設定では、余裕を持って処理できるサンプリング長さが見つかりませんでした（2.00秒まで）。"
                if result.reason == "no_passing_block" else
                "処理時間のばらつきが大きく、安定したサンプリング長さを決められませんでした。他のアプリを閉じて再度お試しください。")
            self._finish("none", "閉じる")

    def _on_failed(self, message):
        translated = tr(message)
        if translated == message and not is_catalog_message(message):
            self.body.setText("測定できませんでした。詳細はログを確認してください。")
        else:
            self.body.set_formatted_text("測定できませんでした: {error}", error=translated)
        self._finish("failed", "閉じる")

    def _on_cancelled(self):
        self._state = "closed"
        super().reject()

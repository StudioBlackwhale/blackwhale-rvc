"""Keep the pointer where the user left it; never warp it back afterwards."""
from PySide6.QtCore import QObject, QEvent, Qt
from PySide6.QtWidgets import QApplication, QPushButton, QDialog, QFileDialog
from shiboken6 import delete


class DialogPointerPolicy(QObject):
    def eventFilter(self, obj, event):
        if isinstance(obj, QFileDialog) and event.type() == QEvent.Show:
            from file_dialog_style import prepare_file_dialog
            prepare_file_dialog(obj)
        if isinstance(obj, QDialog) and event.type() in (QEvent.Show, QEvent.WindowActivate):
            for button in obj.findChildren(QPushButton):
                button.setAutoDefault(False)
                button.setDefault(False)
            # Qt 6.10 keeps mainDef after setDefault(False), notably for
            # QFileDialog's constructor-created accept button. Replace that
            # guarded pointer with a temporary hidden button, then destroy it.
            # QObject destruction clears Qt's QPointer; no cursor movement or
            # private-structure access is required.
            temporary = QPushButton(obj)
            temporary.hide()
            temporary.setAutoDefault(False)
            temporary.setDefault(True)
            delete(temporary)
        if isinstance(obj, QPushButton) and event.type() in (QEvent.Polish, QEvent.Show, QEvent.FocusIn):
            # QDialog can move the pointer to its default button. Focused buttons
            # retain normal keyboard activation without an automatic default.
            obj.setAutoDefault(False)
            obj.setDefault(False)
        if isinstance(obj, QPushButton) and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and obj.hasFocus() and obj.isEnabled():
                obj.click()
                return True
        return False


def install_dialog_policy():
    app = QApplication.instance()
    from ui_i18n import install_qt_translations
    install_qt_translations()
    from window_presentation import install_presentation_policy
    install_presentation_policy()
    if not hasattr(app, '_dialog_pointer_policy'):
        # Native file dialogs have their own pointer handling. Do not change the
        # Windows mouse setting; keep this policy local to this application.
        app.setAttribute(Qt.AA_DontUseNativeDialogs, True)
        app._dialog_pointer_policy = DialogPointerPolicy(app)
        app.installEventFilter(app._dialog_pointer_policy)

"""App-wide non-native file dialogs: accessible tools and real Windows locations.

Keep QFileDialog's navigation/selection implementation. Never change OS settings,
move the pointer, scrape Explorer history, or depend on private Windows pin databases.
"""
import os
import math

from PySide6.QtCore import QDir, QEvent, QObject, QPointF, QRect, QRectF, QSize, QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QIcon, QIconEngine, QKeySequence, QPainter, QPainterPath, QPalette, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialogButtonBox, QFileDialog, QFileSystemModel, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListView, QStyledItemDelegate,
                               QSizePolicy, QSplitter, QStackedWidget, QStyle, QStyleOptionComboBox, QToolButton, QTreeView)

from ui_i18n import tr


class NavigationIcon(QIconEngine):
    def __init__(self, kind):
        super().__init__()
        self.kind = kind

    def clone(self):
        return NavigationIcon(self.kind)

    def paint(self, painter, rect, mode, state):
        from theme_manager import current
        colors = current()
        key = 'TEXT_MUTED' if mode == QIcon.Disabled else 'TEXT'
        color = QColor(colors[key])
        if mode == QIcon.Disabled:
            color.setAlpha(145)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(rect.x(), rect.y())
        painter.scale(rect.width()/20.0, rect.height()/20.0)
        painter.setPen(QPen(color, 1.65, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        path = QPainterPath()
        if self.kind in ('back', 'forward', 'up'):
            points = {'back': [(11,4),(5,10),(11,16)],
                      'forward': [(9,4),(15,10),(9,16)],
                      'up': [(4,10),(10,4),(16,10)]}[self.kind]
            path.moveTo(*points[0])
            for point in points[1:]:
                path.lineTo(*point)
            path.moveTo(5,10) if self.kind == 'back' else path.moveTo(15,10) if self.kind == 'forward' else path.moveTo(10,4)
            path.lineTo(16,10) if self.kind == 'back' else path.lineTo(4,10) if self.kind == 'forward' else path.lineTo(10,16)
        elif self.kind == 'edit':
            path.moveTo(3, 17); path.lineTo(4, 12); path.lineTo(13, 3)
            path.lineTo(17, 7); path.lineTo(8, 16); path.closeSubpath()
            path.moveTo(11, 5); path.lineTo(15, 9)
            path.moveTo(4, 12); path.lineTo(8, 16)
        elif self.kind == 'mini':
            painter.drawRoundedRect(QRectF(2, 3, 16, 14), 1.5, 1.5)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(10, 10, 6, 5), .6, .6)
        elif self.kind == 'globe':
            painter.drawEllipse(QRectF(2, 2, 16, 16))
            painter.drawEllipse(QRectF(6, 2, 8, 16))
            painter.drawLine(QPointF(2, 10), QPointF(18, 10))
        elif self.kind == 'settings':
            for index in range(32):
                angle = math.pi * index / 16
                radius = 8 if index % 4 in (1, 2) else 6
                point = QPointF(10 + radius * math.cos(angle), 10 + radius * math.sin(angle))
                path.moveTo(point) if index == 0 else path.lineTo(point)
            path.closeSubpath()
            painter.drawEllipse(QRectF(7, 7, 6, 6))
        elif self.kind == 'file-add':
            painter.setPen(QPen(color, 1.35, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            path.moveTo(4,2); path.lineTo(11,2); path.lineTo(16,7)
            path.lineTo(16,18); path.lineTo(4,18); path.closeSubpath()
            path.moveTo(11,2); path.lineTo(11,7); path.lineTo(16,7)
            path.moveTo(10,10); path.lineTo(10,15)
            path.moveTo(7.5,12.5); path.lineTo(12.5,12.5)
        elif self.kind == 'folder':
            path.moveTo(2,16); path.lineTo(2,4); path.lineTo(7,4)
            path.lineTo(9,6); path.lineTo(18,6); path.lineTo(18,16); path.closeSubpath()
            path.moveTo(2,8); path.lineTo(18,8)
            path.moveTo(10,10); path.lineTo(10,14)
            path.moveTo(8,12); path.lineTo(12,12)
        elif self.kind == 'grid':
            for x in (3,11):
                for y in (3,11):
                    painter.drawRoundedRect(QRectF(x,y,5,5),0.7,0.7)
        else:
            for y in (5,10,15):
                painter.drawLine(QPointF(3,y),QPointF(4,y))
                painter.drawLine(QPointF(8,y),QPointF(17,y))
        painter.drawPath(path)
        painter.restore()

    def pixmap(self, size, mode, state):
        result = QPixmap(size)
        result.fill(Qt.transparent)
        painter = QPainter(result)
        self.paint(painter, QRect(0,0,size.width(),size.height()), mode, state)
        painter.end()
        return result


PLACES = ((QStandardPaths.DesktopLocation, 'デスクトップ'),
          (QStandardPaths.DownloadLocation, 'ダウンロード'),
          (QStandardPaths.DocumentsLocation, 'ドキュメント'),
          (QStandardPaths.PicturesLocation, 'ピクチャ'),
          (QStandardPaths.MusicLocation, 'ミュージック'),
          (QStandardPaths.MoviesLocation, 'ビデオ'))


def sidebar_locations(existing):
    """Respect redirected Windows known folders; preserve extra dialog bookmarks."""
    urls, labels, seen = [], {}, set()
    def add(url, text=None):
        key = url.toString().casefold()
        if key in seen:
            return
        seen.add(key)
        urls.append(url)
        if text:
            labels[key] = text
    add(QUrl('file:'), 'PC')
    for location, text in PLACES:
        path = QStandardPaths.writableLocation(location)
        if path and os.path.isdir(path):
            add(QUrl.fromLocalFile(path), text)
    home = QStandardPaths.writableLocation(QStandardPaths.HomeLocation)
    if home:
        add(QUrl.fromLocalFile(home))
    for drive in QDir.drives():
        add(QUrl.fromLocalFile(drive.absoluteFilePath()))
    for url in existing:
        add(url)
    return urls, labels


class CompactPlacesDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        return QSize(hint.width(), 28)


class FileTypeDelegate(QStyledItemDelegate):
    def displayText(self, value, locale):
        # QFileSystemModel can return this English fallback even with qtbase loaded.
        # This delegate only owns the Type column, never the user's file name.
        if value == 'File Folder':
            return tr('フォルダー：').rstrip('：:').rstrip()
        return super().displayText(value, locale)


class LocationEdit(QLineEdit):
    def paintEvent(self, event):
        # Some Qt styles leave a combo's child editor transparent.
        painter = QPainter(self)
        painter.fillRect(event.rect(), self.palette().color(QPalette.Base))
        painter.end()
        super().paintEvent(event)


class FileDialogStyle(QObject):
    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        tree = dialog.findChild(QTreeView, 'treeView')
        if tree is not None and tree.itemDelegateForColumn(2) is None:
            self.type_delegate = FileTypeDelegate(tree)
            tree.setItemDelegateForColumn(2, self.type_delegate)
        self.buttons = {name: dialog.findChild(QToolButton, name) for name in (
            'backButton','forwardButton','toParentButton','newFolderButton','listModeButton','detailModeButton')}
        # Qt's named layout is optional: don't disturb unfamiliar Qt versions.
        layout = dialog.findChild(QHBoxLayout, 'hboxLayout')
        if layout and self.buttons['backButton'] and self.buttons['forwardButton']:
            for name in ('backButton','forwardButton'):
                layout.removeWidget(self.buttons[name])
            layout.insertWidget(0,self.buttons['backButton'])
            layout.insertWidget(1,self.buttons['forwardButton'])
        self.view_group = QButtonGroup(self)
        self.view_group.setExclusive(True)
        for name in ('listModeButton','detailModeButton'):
            button = self.buttons[name]
            if button:
                button.setCheckable(True)
                self.view_group.addButton(button)
                button.clicked.connect(self.queue_sync_view)
        for stack in dialog.findChildren(QStackedWidget):
            stack.currentChanged.connect(self.queue_sync_view)
        self.labels = {}
        self._translating = False
        self.field_combos = []
        self.location_combo = None
        self.location_edit = None
        self.location_error = None
        self.select_location_on_click = False
        for name in ('lookInCombo', 'fileTypeCombo'):
            combo = dialog.findChild(QComboBox, name)
            if combo:
                if name == 'lookInCombo':
                    self.location_combo = combo
                    # Qt rebuilds the history combo asynchronously, which would erase
                    # text mid-paste in its own editor. Keep the draft independent.
                    self.location_edit = LocationEdit(combo)
                    self.location_edit.setObjectName('locationEdit')
                    self.location_edit.setProperty('i18n_accessibleName', '場所：')
                    grid = dialog.layout()
                    if isinstance(grid, QGridLayout):
                        self.location_error = QLabel(dialog)
                        self.location_error.setObjectName('locationError')
                        self.location_error.setWordWrap(True)
                        self.location_error.hide()
                        grid.addWidget(self.location_error, grid.rowCount(), 0, 1, grid.columnCount())
                    self.location_edit.textChanged.connect(self.clear_location_error)
                    combo.setFocusProxy(self.location_edit)
                    self.location_edit.installEventFilter(self)
                    self.position_location()
                    self.location_edit.show()
                    model = dialog.findChild(QFileSystemModel)
                    if model is not None:
                        model.rootPathChanged.connect(self.show_location)
                    self.show_location(dialog.directory().absolutePath())
                    parent = dialog.parentWidget()
                    if parent is not None and parent.property('focusFileLocation'):
                        # QFileDialog focuses fileNameEdit during show. Wait until it finishes.
                        self.focus_timer = QTimer(self.location_edit)
                        self.focus_timer.setSingleShot(True)
                        self.focus_timer.timeout.connect(self.focus_location)
                        self.focus_timer.start(0)
                    for keys in ('Ctrl+L', 'Alt+D'):
                        shortcut = QShortcut(QKeySequence(keys), dialog)
                        shortcut.activated.connect(self.focus_location)
                combo.setItemDelegate(QStyledItemDelegate(combo))
                combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                combo.setMinimumContentsLength(20)
                combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                combo.setMinimumWidth(120)
                combo.view().setTextElideMode(Qt.ElideMiddle)
                combo.view().setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                combo.installEventFilter(self)
                combo.view().window().installEventFilter(self)
                self.field_combos.append(combo)
        sidebar = dialog.findChild(QListView, 'sidebar')
        if sidebar:
            sidebar.setViewMode(QListView.ListMode)
            sidebar.setFlow(QListView.TopToBottom)
            sidebar.setWrapping(False)
            sidebar.setIconSize(QSize(16, 16))
            sidebar.setSpacing(0)
            sidebar.setUniformItemSizes(True)
            sidebar.setItemDelegate(CompactPlacesDelegate(sidebar))
            sidebar.setMinimumWidth(160)
            sidebar.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            # QFileSystemModel may update names asynchronously after first show.
            sidebar.model().dataChanged.connect(self.retranslate)
        splitter = dialog.findChild(QSplitter, 'splitter')
        if splitter and splitter.count() == 2:
            splitter.setSizes([180, max(360, dialog.width()-200)])
        # ThemeManager already calls this public hook for app-owned widgets.
        dialog.refresh_theme = self.refresh_theme
        dialog.retranslate = self.retranslate
        self.refresh()

    def align_action_rows(self):
        # Qt places the filename and type fields beside a vertical button box.
        # Give both columns identical row heights and spacing.
        box = self.dialog.findChild(QDialogButtonBox, 'buttonBox')
        grid = self.dialog.layout()
        if box is None or not isinstance(grid, QGridLayout):
            return
        spacing = max(6, grid.verticalSpacing())
        fields = (self.dialog.findChild(QLineEdit, 'fileNameEdit'),
                  self.dialog.findChild(QComboBox, 'fileTypeCombo'))
        if any(field is None for field in fields):
            return
        for field in fields:
            field.setFixedHeight(34)
        layout = box.layout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(spacing)
        box.setFixedHeight(68 + spacing)
        grid.setVerticalSpacing(spacing)
        for button in box.buttons():
            button.setFixedSize(100, 34)
            font = button.font()
            font.setBold(False)
            button.setFont(font)

    def refresh(self):
        urls, self.labels = sidebar_locations(self.dialog.sidebarUrls())
        self.dialog.setSidebarUrls(urls)
        self.retranslate()
        self.refresh_theme()
        self.align_action_rows()
        self.sync_view()
        self.fit_width()
        QTimer.singleShot(0, self, self._fit_detail_columns)

    def fit_width(self):
        # Long filter lists must not become the dialog's minimum width. Qt may
        # have restored an oversized geometry before the Show policy ran.
        self.dialog.setMinimumWidth(0)
        if self.dialog.layout():
            self.dialog.layout().invalidate()
            self.dialog.layout().activate()
        screen = self.dialog.screen()
        limit = min(820, screen.availableGeometry().width() - 48) if screen else 820
        # Leave room for all four columns in detail view and localized navigation.
        # Preserve larger sizes within the existing cap and respect the work area.
        preferred = max(self.dialog.width(), 784)
        height = max(456, self.dialog.height())
        if screen:
            height = min(height, max(1, screen.availableGeometry().height() - 56))
        self.dialog.resize(min(preferred, max(self.dialog.minimumSizeHint().width(), limit)), height)
        for combo in self.field_combos:
            combo.view().setMinimumWidth(0)
            combo.view().window().setFixedWidth(combo.width())

    def _fit_detail_columns(self):
        # Distribute unused space once, leaving manual sizes and hidden sections intact.
        tree = self.dialog.findChild(QTreeView, 'treeView')
        if not tree or not tree.isVisible() or getattr(self, '_columns_fitted', False):
            return
        header = tree.header()
        if header.count() != 4:
            return
        self._columns_fitted = True
        spare = tree.viewport().width() - header.length()
        metrics = tree.fontMetrics()
        for column, sample in ((3, '2000-12-31 23:59'), (2, 'audio/vnd.wave'), (1, '000.00 MB')):
            if spare <= 0 or header.isSectionHidden(column):
                continue
            old = header.sectionSize(column)
            extra = min(spare, metrics.horizontalAdvance(sample) + 14 - old)
            if extra > 0:
                header.resizeSection(column, old + extra)
                spare -= extra

    def show_location(self, path):
        self.location_edit.setText(QDir.toNativeSeparators(path) if path else tr('PC'))

    def position_location(self):
        combo = self.location_combo
        option = QStyleOptionComboBox()
        combo.initStyleOption(option)
        rect = combo.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, combo)
        # Include the padding in the edit target, leaving the history arrow alone.
        bounds = combo.rect().adjusted(1, 1, -1, -1)
        bounds.setRight(rect.right())
        self.location_edit.setTextMargins(max(0, rect.left() - bounds.left()), 0, 0, 0)
        self.location_edit.setGeometry(bounds)

    def focus_location(self):
        self.location_edit.setFocus(Qt.ShortcutFocusReason)
        self.location_edit.selectAll()
        self.select_location_on_click = True

    def clear_location_error(self):
        self.location_edit.setAccessibleDescription('')
        self.location_edit.setToolTip(self.location_edit.text())
        if self.location_error is not None:
            self.location_error.hide()

    def show_location_error(self):
        message = tr('この場所を開けません。パスを確認してください。')
        self.location_edit.setAccessibleDescription(message)
        self.location_edit.setToolTip(message)
        if self.location_error is not None:
            self.location_error.setText(message)
            self.location_error.show()
        self.location_edit.selectAll()

    def navigate_to_location(self):
        text = self.location_edit.text().strip()
        if len(text) >= 2 and text.startswith('"') and text.endswith('"'):
            text = text[1:-1]
        if not text:
            self.show_location_error()
            return
        base = self.dialog.directory().absolutePath()
        path = os.path.normpath(os.path.join(base, os.path.expanduser(os.path.expandvars(text))))
        if os.path.isdir(path):
            self.dialog.setDirectory(path)
        else:
            folder, name = os.path.split(path)
            if (self.dialog.fileMode() == QFileDialog.Directory or not os.path.isdir(folder)
                    or (not os.path.isfile(path) and self.dialog.acceptMode() != QFileDialog.AcceptSave)):
                self.show_location_error()
                return
            self.dialog.setDirectory(folder)
            self.dialog.selectFile(name)
            filename = self.dialog.findChild(QLineEdit, 'fileNameEdit')
            if filename is not None:
                filename.setFocus()
                filename.selectAll()
        self.clear_location_error()
        self.show_location(self.dialog.directory().absolutePath())

    def eventFilter(self, watched, event):
        # Qt can deliver child teardown events after Python clears our widget references.
        if not hasattr(self, 'location_edit'):
            return False
        if watched is self.location_combo and event.type() in (QEvent.Show, QEvent.Resize, QEvent.StyleChange):
            self.position_location()
        if watched is self.location_edit:
            if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.navigate_to_location()
                return True
            if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Down and event.modifiers() == Qt.AltModifier:
                self.location_combo.showPopup()
                return True
            if event.type() == QEvent.FocusIn:
                self.select_location_on_click = event.reason() == Qt.MouseFocusReason
            elif event.type() in (QEvent.FocusOut, QEvent.KeyPress):
                self.select_location_on_click = False
            elif event.type() == QEvent.MouseButtonRelease and self.select_location_on_click:
                self.select_location_on_click = False
                if event.button() == Qt.LeftButton and not self.location_edit.hasSelectedText():
                    self.location_edit.selectAll()
        if event.type() in (QEvent.Show, QEvent.Resize):
            for combo in self.field_combos:
                if watched is combo or watched is combo.view().window():
                    combo.view().window().setFixedWidth(combo.width())
                    break
        return super().eventFilter(watched, event)

    def retranslate(self, *args):
        if self._translating:
            return
        self._translating = True
        sidebar = self.dialog.findChild(QListView,'sidebar')
        try:
            accept = ('保存' if self.dialog.acceptMode() == QFileDialog.AcceptSave else
                      '選択' if self.dialog.fileMode() == QFileDialog.Directory else '開く')
            self.dialog.setLabelText(QFileDialog.Accept, tr(accept))
            self.dialog.setLabelText(QFileDialog.Reject, tr('キャンセル'))
            # Some qtbase catalogs omit the field labels or their mnemonics.
            # Use stable, accelerator-free sources even after a language change.
            self.dialog.setLabelText(QFileDialog.LookIn, tr('場所：'))
            if self.location_edit is not None:
                self.location_edit.setAccessibleName(tr('場所：'))
                if self.location_error is not None and not self.location_error.isHidden():
                    self.show_location_error()
            name = 'フォルダー：' if self.dialog.fileMode() == QFileDialog.Directory else 'ファイル名：'
            self.dialog.setLabelText(QFileDialog.FileName, tr(name))
            self.dialog.setLabelText(QFileDialog.FileType, tr('ファイルの種類：'))
            if sidebar:
                model = sidebar.model()
                for row in range(model.rowCount()):
                    index = model.index(row,0)
                    url = index.data(Qt.UserRole + 1)
                    if isinstance(url,QUrl) and url.toString().casefold() in self.labels:
                        text = tr(self.labels[url.toString().casefold()])
                        if index.data() != text:
                            model.setData(index,text,Qt.DisplayRole)
        finally:
            self._translating = False

    def queue_sync_view(self, *args):
        self.sync_view()
        QTimer.singleShot(0, self, self.sync_view)

    def sync_view(self, *args):
        for name, mode in (('listModeButton',QFileDialog.List),('detailModeButton',QFileDialog.Detail)):
            button = self.buttons[name]
            if button:
                # QFileDialog uses setDown(True) for its current view. Without
                # clearing that persistent pressed state, pressed QSS overrides
                # our outline-only checked appearance.
                button.setDown(False)
                button.setChecked(self.dialog.viewMode()==mode)
        self._fit_detail_columns()

    def refresh_theme(self):
        from theme_manager import current
        c = current()
        for kind, name in ((QComboBox, 'lookInCombo'), (QLineEdit, 'fileNameEdit'),
                           (QComboBox, 'fileTypeCombo')):
            field = self.dialog.findChild(kind, name)
            if field is None:
                continue
            field.setStyleSheet(f'''
                QLineEdit, QComboBox {{background: {c['FIELD']}; color: {c['TEXT']};
                    border: 1px solid {c['BORDER']}; border-radius: 6px; padding: 4px 8px;
                    selection-background-color: {c['BUTTON_HOVER']}; selection-color: {c['TEXT']};}}
                QLineEdit:focus, QComboBox:focus {{border-color: {c['PRIMARY']};}}
                QLineEdit:disabled, QComboBox:disabled {{color: {c['TEXT_MUTED']};}}
                QLineEdit#locationEdit {{border: 0; padding: 0; min-height: 0; border-radius: 0; background: {c['FIELD']};}}
            ''')
            if isinstance(field, QComboBox):
                view = field.view()
                palette = view.palette()
                for role, key in ((QPalette.Base, 'FIELD'), (QPalette.Text, 'TEXT'),
                                  (QPalette.Window, 'FIELD'), (QPalette.WindowText, 'TEXT'),
                                  (QPalette.Highlight, 'BUTTON_HOVER'), (QPalette.HighlightedText, 'TEXT')):
                    palette.setColor(role, QColor(c[key]))
                view.setPalette(palette)
                view.viewport().setPalette(palette)
                view.setStyleSheet(f'''
                    QAbstractItemView {{background: {c['FIELD']}; color: {c['TEXT']};
                        border: 1px solid {c['BORDER']};
                        selection-background-color: {c['BUTTON_HOVER']}; selection-color: {c['TEXT']};}}
                    QAbstractItemView::item {{color: {c['TEXT']}; padding: 4px 8px;}}
                    QAbstractItemView::item:selected {{background: {c['BUTTON_HOVER']}; color: {c['TEXT']};}}
                ''')
        kinds = ('back','forward','up','folder','grid','list')
        for (name, button), kind in zip(self.buttons.items(),kinds):
            if button is None:
                continue
            button.setIcon(QIcon(NavigationIcon(kind)))
            button.setIconSize(QSize(20,20))
            button.setFixedSize(32,32)
            button.setStyleSheet(f'''
                QToolButton {{background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 3px;}}
                QToolButton:hover:enabled {{background: {c['BUTTON_HOVER']}; border-color: {c['BORDER_2']};}}
                QToolButton:checked {{background: {c['BG']}; border-color: {c['PRIMARY']};}}
                QToolButton:pressed:enabled {{background: {c['BUTTON_PRESSED']}; border-color: {c['BUTTON_PRESS_BORDER']};}}
            ''')
        box = self.dialog.findChild(QDialogButtonBox, 'buttonBox')
        if box:
            for button in box.buttons():
                button.setStyleSheet(f'''
                    QPushButton {{background: {c['FIELD']}; color: {c['TEXT']}; border: 1px solid {c['BORDER']};
                        border-radius: 8px; padding: 0; font-weight: 400;}}
                    QPushButton:hover:enabled {{background: {c['BUTTON_HOVER']}; border-color: {c['BORDER_2']};}}
                    QPushButton:pressed:enabled {{background: {c['BUTTON_PRESSED']}; border-color: {c['BUTTON_PRESS_BORDER']};}}
                    QPushButton:disabled {{color: {c['TEXT_MUTED']};}}
                ''')


def prepare_file_dialog(dialog):
    policy = getattr(dialog,'_file_dialog_style',None)
    if policy is None:
        dialog._file_dialog_style = FileDialogStyle(dialog)
    else:
        policy.refresh()

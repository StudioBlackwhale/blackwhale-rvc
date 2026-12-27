"""Desktop widgets backed by the project's existing locale catalogs."""
import json
import re
import string
import html
from functools import lru_cache
from pathlib import Path
from PySide6.QtCore import Qt, QCoreApplication, QLibraryInfo, QTranslator, QObject, QEvent
from PySide6.QtGui import QFontDatabase, QFont, QFontMetricsF, QTextLayout, QTextOption
from PySide6.QtWidgets import QLabel, QPushButton, QCheckBox, QRadioButton, QWidget, QLineEdit, QToolTip, QMenu
from press_feedback import FeedbackButton

from design_tokens import FONT_FAMILY, FONT_FAMILY_JA
from installation_defaults import LANGUAGE_NAMES_BY_CODE

LOCALE_ROOT = Path(__file__).resolve().parents[1] / "i18n" / "locale"
SUPPORTED_LANGUAGES = tuple(LANGUAGE_NAMES_BY_CODE)
LANGUAGE_NAMES = tuple(LANGUAGE_NAMES_BY_CODE.values())
_FONT_OVERRIDES = {"ja_JP": FONT_FAMILY_JA, "zh_CN": "Source Han Sans CN", "zh_TW": "Source Han Sans TW"}
LANGUAGE_FONTS = tuple(_FONT_OVERRIDES.get(code, FONT_FAMILY) for code in SUPPORTED_LANGUAGES)
language = "ja_JP"
_catalog = {}
_source_tooltips = {}
_patterns = []
_installed_families = None
_qt_translator = None

DISPLAY_LABELS = {
    '声の太さ': '音色', 'モデル音量': '音量バランス',
    '子音・息の保護': '発音保護', '音高の平滑化': 'ピッチ平滑化',
    'フェードイン/アウト': 'フェード', 'フェード長': 'フェード',
    '後方文脈': '後の音声を参照', '追加推論待機': '後の音声を参照',
    '追加推論時間': '前の音声を参照',
}
PARAMETER_ALIASES = {
    'アルゴリズム': '他のRVCクライアントでは\n「ピッチ方式」と表記される場合があります。',
    '音色': '他のRVCクライアントでは\n「性別係数／声質の太さ」と表記される場合があります。',
    'ピッチ': '他のRVCクライアントでは\n「音程設定」または「ピッチ変更」と表記される場合があります。',
    'Index使用率': '他のRVCクライアントでは\n「検索特徴率」と表記される場合があります。',
    '子音・息の保護': '他のRVCクライアントでは\n「明確な子音と呼吸音を保護」と表記される場合があります。数値の範囲や増減方向は異なる場合があります。',
    '音量バランス': '他のRVCクライアントでは\n「ラウドネス係数」と表記される場合があります。',
    'サンプリング長さ': '他のRVCクライアントでは\n「サンプル長」と表記される場合があります。単位は異なる場合があります。',
    'プロセス数': '他のRVCクライアントでは\n「harvestプロセス数」と表記される場合があります。',
    'フェード長': '他のRVCクライアントでは\n「フェードイン/フェードアウト長」と表記される場合があります。旧クライアントの後方文脈を含む値とは一致しません。',
    '追加推論時間': '他のRVCクライアントでは\n「追加推論時間」と表記される場合があります。単位や計算方法は異なる場合があります。',
    '音高の平滑化': '他のRVCクライアントでは\n「フィルター半径」と表記される場合があります。',
}


def with_parameter_aliases(tooltips):
    return {key: value + ('\n\n' + PARAMETER_ALIASES[key] if key in PARAMETER_ALIASES else '')
            for key, value in tooltips.items()}


ALGORITHM_TOOLTIP = with_parameter_aliases({
    'アルゴリズム': '音高を検出する方式です。方式によって音質と計算量が変わります。'
})['アルゴリズム']


def set_tooltips_enabled(enabled):
    app = QCoreApplication.instance()
    if app is not None:
        app.setProperty('tooltipsEnabled', bool(enabled))
    if not enabled:
        QToolTip.hideText()


def install_qt_translations():
    """Translate Qt-owned dialogs/models too, not just our Local* widgets."""
    global _qt_translator
    app = QCoreApplication.instance()
    if app is None:
        return
    if _qt_translator is not None:
        app.removeTranslator(_qt_translator)
        _qt_translator.deleteLater()
    translator = QTranslator(app)
    # Qt ships region-specific catalogs for Chinese and Brazilian Portuguese.
    suffix = language if language in ("zh_CN", "zh_TW", "pt_BR") else language.partition("_")[0]
    if translator.load("qtbase_" + suffix, QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(translator)
        _qt_translator = translator
    else:
        _qt_translator = None
        translator.deleteLater()


@lru_cache(maxsize=512)
def _format_pattern(source):
    parts = list(string.Formatter().parse(source))
    names = tuple(name for _, name, _, _ in parts if name is not None)
    pattern = "".join(re.escape(literal) + ("(.*?)" if name is not None else "")
                      for literal, name, _, _ in parts)
    return re.compile(pattern, re.DOTALL), names


@lru_cache(maxsize=1)
def _japanese_sources():
    # The Japanese catalog contains overrides. The full source keys are
    # available in each translated catalog, including dynamic messages.
    try:
        with (LOCALE_ROOT / "en_US.json").open(encoding="utf-8") as stream:
            return tuple(json.load(stream)["desktop"])
    except (OSError, ValueError, KeyError):
        return ()


def is_catalog_message(text):
    """Recognize source or localized messages that need no change from tr()."""
    templates = set(_catalog).union(_catalog.values())
    if language == "ja_JP":
        templates.update(_japanese_sources())
    if text in templates:
        return True
    for template in templates:
        if template.endswith(": ") and text.startswith(template):
            return True
        if "{" in template and _format_pattern(template)[0].fullmatch(text):
            return True
    return False


def set_language(value):
    global language, _catalog, _source_tooltips, _patterns
    language = value if value in SUPPORTED_LANGUAGES else "ja_JP"
    with (LOCALE_ROOT / (language + ".json")).open(encoding="utf-8") as stream:
        data = json.load(stream)
        _catalog = data.get("desktop", {})
        _source_tooltips = data.get("desktop_tooltips", {})
    _patterns = []
    for source, target in _catalog.items():
        if "{" in source:
            pattern, names = _format_pattern(source)
            _patterns.append((pattern, names, target))
    install_qt_translations()
    return language


def font_family():
    """UI font family for the current language (needs a QGuiApplication)."""
    global _installed_families
    requested = _FONT_OVERRIDES.get(language, FONT_FAMILY)
    if _installed_families is None:
        _installed_families = set(QFontDatabase.families())
    if requested in _installed_families:
        return requested
    return FONT_FAMILY


def configure_language_combo(combo):
    """Each native language name uses its own bundled font, even before selection."""
    from typography import tune_font
    for index, family in enumerate(LANGUAGE_FONTS):
        font=QFont(family)
        font.setPixelSize(13)
        font.setWeight(QFont.Medium)
        combo.setItemData(index,tune_font(font),Qt.FontRole)


def tr(text):
    text = DISPLAY_LABELS.get(str(text), str(text))
    if language == "ja_JP":
        # Japanese normally uses source text; reviewed help can override it.
        return _source_tooltips.get(text, text).replace('サンプリング長さ', 'サンプリング長')
    if text in _catalog:
        return _catalog[text]
    if '\n\n' in text:
        return '\n\n'.join(tr(part) for part in text.split('\n\n'))
    for pattern, names, target in _patterns:
        match = pattern.fullmatch(text)
        if match:
            # An {error} slot carries a nested source message; names and paths stay verbatim.
            values = {name: tr(value) if name == "error" else value
                      for name, value in zip(names, match.groups())}
            return target.format(**values)
    for source, target in _catalog.items():
        if source.endswith(": ") and text.startswith(source):
            return target + tr(text[len(source):])
    return text


def backend_message_source(message):
    """Use the same source for the popup, the footer and the mini window."""
    text = str(message or "")
    if not text.startswith(("Traceback (most recent call last):", "Traceback\n",
                            "[WinError ", "[Errno ")):
        return text
    from error_text import describe_error
    detail = text.strip().splitlines()[-1]
    cause = detail.partition(": ")[2] or detail
    source = describe_error(RuntimeError(cause))
    if tr(source) != source or is_catalog_message(source):
        return source
    return "音声処理に失敗しました。詳細はログを確認してください。"


def localize_shortcut_editor(editor):
    field = editor.findChild(QLineEdit)
    if field is not None:
        field.setProperty('i18n_placeholderText', 'キーを入力')
        field.setPlaceholderText(tr('キーを入力'))


class LocalizedText:
    def setText(self, text):
        self._formatted_text = None
        self._source_text = str(text)
        literal = self.property("plainTextName") or self.property("literalText")
        super().setText(str(text) if literal else tr(text))

    def retranslate(self):
        if getattr(self, "_formatted_text", None):
            template, values = self._formatted_text
            self.set_formatted_text(template, **values)
        elif hasattr(self, "_source_text"):
            self.setText(self._source_text)

    def set_formatted_text(self, template, **values):
        self._formatted_text = (template, values)
        super().setText(tr(template).format(**values))

    def setToolTip(self, text):
        self.setProperty("i18n_toolTip", str(text))
        literal = self.property("plainTextName") or self.property("literalText")
        super().setToolTip(str(text) if literal else tr(text))


class LocalLabel(LocalizedText, QLabel):
    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self.setText(text)


class LocalButton(LocalizedText, FeedbackButton):
    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self.setText(text)


class LocalCheckBox(LocalizedText, QCheckBox):
    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self.setText(text)


class LocalRadioButton(LocalizedText, QRadioButton):
    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self.setText(text)


def wrapped_text_lines(text, font, width=320):
    """Measure translated text without breaking Korean words unnecessarily."""
    lines = []
    metrics = QFontMetricsF(font)

    def wrap_paragraph(paragraph):
        if not paragraph:
            lines.append('')
            return
        encoded = paragraph.encode('utf-16-le')
        layout = QTextLayout(paragraph, font)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            # Qt offsets count UTF-16 units, unlike Python's Unicode indices.
            start = line.textStart() * 2
            lines.append(encoded[start:start + line.textLength() * 2].decode('utf-16-le').rstrip())
        layout.endLayout()

    for paragraph in str(text).split('\n'):
        # Qt treats Korean syllables as break opportunities. Prefer spaces,
        # while retaining native Japanese/CJK breaking and long-token fallback.
        if re.search(r'[\uac00-\ud7a3]', paragraph) and ' ' in paragraph:
            current = ''
            for word in paragraph.split():
                candidate = (current + ' ' + word).lstrip()
                if current and metrics.horizontalAdvance(candidate) > width:
                    wrap_paragraph(current)
                    current = word
                else:
                    current = candidate
            wrap_paragraph(current)
        else:
            wrap_paragraph(paragraph)
    return lines


def wrapped_tooltip(text, font, width=320):
    """Wrap the displayed translation, keeping source tooltip keys untouched."""
    lines = []
    metrics = QFontMetricsF(font)
    for paragraph in str(text).split('\n'):
        wrapped = wrapped_text_lines(paragraph, font, width)
        # Keep short Korean sentence endings with more than a lone final word.
        if re.search(r'[\uac00-\ud7a3]', paragraph) and len(wrapped) > 1:
            while metrics.horizontalAdvance(wrapped[-1]) < width * 0.3:
                words = wrapped[-2].rsplit(' ', 1)
                if len(words) != 2:
                    break
                previous, word = words
                last = word + ' ' + wrapped[-1]
                if (metrics.horizontalAdvance(last) > width
                        or metrics.horizontalAdvance(previous) < metrics.horizontalAdvance(last)):
                    break
                wrapped[-2], wrapped[-1] = previous, last
        lines.extend(wrapped)
    # Prevent QToolTip's rich-text layout from wrapping these measured lines again.
    body = _japanese_term_spans('\n'.join(html.escape(line) for line in lines))
    return '<qt><p style="white-space:pre; margin:0">' + body.replace('\n', '<br>') + '</p></qt>'


# A quoted Japanese term from another client, e.g. 「検索特徴率(檢索特徵比例)」: kana, or a
# term followed by its translation in parentheses.
JAPANESE_TERM_QUOTE = re.compile(r'「[^」]*(?:[\u3040-\u30ff]|[(（])[^」]*」')


def japanese_term_quotes(text):
    return JAPANESE_TERM_QUOTE.findall(str(text))


def _japanese_term_spans(escaped_text):
    """Traditional Chinese: quoted Japanese terms keep their Japanese glyphs (数, 検, 径...).

    The bundled Source Han Sans TW has no Japanese-only forms, so the whole quote is set
    in the Japanese UI font instead of falling back glyph by glyph. A quote the wrapper
    split over lines ('\\n' here) is closed and reopened around each break.
    """
    if language != 'zh_TW':
        return escaped_text
    opening = '<span style="font-family:\'%s\'">' % FONT_FAMILY_JA

    def span(match):
        return opening + match.group(0).replace('\n', '</span>\n' + opening) + '</span>'
    return JAPANESE_TERM_QUOTE.sub(span, escaped_text)


class TooltipWrapper(QObject):
    def eventFilter(self, watched, event):
        if event.type() == QEvent.ToolTip and QCoreApplication.instance().property('tooltipsEnabled') is False:
            QToolTip.hideText()
            return True
        if event.type() == QEvent.ToolTip and isinstance(watched, QMenu) and watched.toolTipsVisible():
            action = watched.actionAt(event.pos())
            if action and action.toolTip() and action.toolTip() != action.text():
                QToolTip.showText(event.globalPos(), wrapped_tooltip(action.toolTip(), QToolTip.font()),
                                  watched, watched.actionGeometry(action))
                return True
        if event.type() == QEvent.ToolTip and isinstance(watched, QWidget) and watched.toolTip():
            describe = getattr(watched, "hover_description", watched.toolTip)
            QToolTip.showText(event.globalPos(), wrapped_tooltip(describe(), QToolTip.font()), watched)
            return True
        return False


def retranslate_tree(root):
    app = QCoreApplication.instance()
    if app is not None and not hasattr(app, '_tooltip_wrapper'):
        app._tooltip_wrapper = TooltipWrapper(app)
        app.installEventFilter(app._tooltip_wrapper)
    for widget in [root] + root.findChildren(QWidget):
        if hasattr(widget, "retranslate"):
            widget.retranslate()
        if widget.property("plainTextName") or widget.property("literalText"):
            continue
        # Only opt-in names are UI strings. Never translate a preset or a file name.
        accessible = widget.property("i18n_accessibleName")
        if accessible is not None:
            widget.setAccessibleName(tr(accessible))
        for getter, setter in (("toolTip", "setToolTip"), ("windowTitle", "setWindowTitle"),
                               ("placeholderText", "setPlaceholderText")):
            if not hasattr(widget, getter):
                continue
            source = widget.property("i18n_" + getter)
            if source is None:
                source = getattr(widget, getter)()
                widget.setProperty("i18n_" + getter, source)
            getattr(widget, setter)(source if isinstance(widget, LocalizedText) and getter == "toolTip" else tr(source))
        wrap_width = widget.property('messageWrapWidth')
        if isinstance(widget, QLabel) and wrap_width:
            widget.ensurePolished()
            QLabel.setText(widget, '\n'.join(wrapped_text_lines(widget.text(), widget.font(), wrap_width)))

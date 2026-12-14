import html
import os
from pathlib import Path
import re
import unittest

from PySide6.QtGui import QFont, QFontMetricsF, QTextDocument
from PySide6.QtWidgets import QApplication, QLabel
from ui_i18n import wrapped_tooltip


class TooltipWrappingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.font = QFont('Pretendard')
        cls.font.setPixelSize(14)

    def lines(self, text, width=320):
        rendered = wrapped_tooltip(text, self.font, width)
        return [html.unescape(re.sub(r'<[^>]*>', '', line)) for line in rendered.split('<br>')]

    def test_korean_wraps_between_words(self):
        text = '\uc785\ub825 \uc7a5\uce58\ub97c \uc120\ud0dd\ud569\ub2c8\ub2e4. \uc7a5\uce58\uc5d0 \ub9de\ub294 \ub4dc\ub77c\uc774\ubc84\ub97c \uc120\ud0dd\ud574 \uc8fc\uc138\uc694.'
        for width in (120, 200, 320):
            lines = self.lines(text, width)
            self.assertEqual(' '.join(lines), text)
            for line in lines:
                self.assertLessEqual(QFontMetricsF(self.font).horizontalAdvance(line), width)

    def test_explicit_paragraphs_and_escaping_are_preserved(self):
        text = '\uc124\uc815 <WASAPI> & RVC\n\n-60 = \ub054'
        self.assertEqual(self.lines(text), text.split('\n'))

    def test_short_korean_sentence_ending_is_not_left_alone(self):
        text = "타 RVC 클라이언트에서 '추가 추론 시간'에 해당하는 값입니다."
        lines = self.lines(text)
        self.assertEqual(' '.join(lines), text)
        self.assertGreater(len(lines[-1].split()), 1)
        for line in lines:
            self.assertLessEqual(QFontMetricsF(self.font).horizontalAdvance(line), 320)

    def test_rebalancing_does_not_cross_explicit_line_breaks(self):
        first = "타 RVC 클라이언트에서 '추가 추론 시간'에 해당하는 값입니다."
        self.assertEqual(self.lines(first + '\n\n짧은 안내'), self.lines(first) + ['', '짧은 안내'])

    def test_lookahead_translation_explains_wait_before_direct_latency(self):
        from ui_i18n import set_language, tr
        from main_window import PARAMETER_TOOLTIPS
        from realtime_timing import LOOKAHEAD_KEY
        set_language('ko_KR')
        self.addCleanup(set_language, 'ja_JP')
        past = tr(PARAMETER_TOOLTIPS['追加推論時間'])
        future = tr(PARAMETER_TOOLTIPS[LOOKAHEAD_KEY])
        self.assertEqual(len(past.split('\n\n')[0].split('\n')), 2)
        self.assertEqual(len(future.split('\n')), 3)
        self.assertIn('이후 입력되는 음성을 기다려야 하므로 수치만큼', future)
        self.assertIn('연산량이 늘어나 추론 시간이 소폭 증가', past)
        self.assertIn('연산량이 늘어나 추론 시간이 소폭 증가', future)

    def test_long_tokens_and_japanese_remain_bounded(self):
        for text in ('device_' * 50, '\u5165\u529b\u97f3\u58f0\u306e\u30ce\u30a4\u30ba\u3092\u9664\u53bb\u3057\u307e\u3059\u3002' * 8,
                     '\U0001f3b5' * 25 + ' Windows WASAPI'):
            lines = self.lines(text, 160)
            self.assertEqual(''.join(lines).replace(' ', ''), text.replace(' ', ''))
            for line in lines:
                self.assertLessEqual(QFontMetricsF(self.font).horizontalAdvance(line), 161)

    def test_rich_text_does_not_rewrap_measured_lines(self):
        text = '\uc624\ub514\uc624 \ub4dc\ub77c\uc774\ubc84\ub97c \uc120\ud0dd\ud569\ub2c8\ub2e4. Windows WASAPI\ub97c \uc0ac\uc6a9\ud558\uba74 \uc7a5\uce58\uc758 \uc124\uc815\uc744 \ud655\uc778\ud574 \uc8fc\uc138\uc694.'
        document = QTextDocument()
        document.setDefaultFont(self.font)
        document.setHtml(wrapped_tooltip(text, self.font, 220))
        document.setTextWidth(120)
        document.size()
        self.assertEqual(document.begin().layout().lineCount(), len(self.lines(text, 220)))
        preview = QLabel(wrapped_tooltip(text, self.font))
        preview.setFont(self.font)
        preview.setStyleSheet('QLabel { background: #202b3c; color: #edf1f7; padding: 10px; }')
        preview.adjustSize()
        folder = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        folder.mkdir(parents=True, exist_ok=True)
        preview.grab().save(str(folder / 'tooltip.png'))
        preview.deleteLater()

"""Sentence detection and length splitting remain independent of model imports."""
import unittest

from tts_runner import language_runs, phrases, speech_segments


class TtsLanguageBoundaries(unittest.TestCase):
    def test_period_before_closing_quote(self):
        for words in ('“Hello.”', '"Hello."', '(Hello.)', '「Hello.」', '‘Hello.’'):
            with self.subTest(words=words):
                self.assertEqual(list(language_runs(words + ' 안녕하세요.', 'auto')),
                                 [('en', words), ('ko', '안녕하세요.')])

    def test_han_heading_needs_immediate_kana_context(self):
        text = '東京。今日は晴れです。'
        self.assertEqual(list(language_runs(text, 'auto')), [('ja', text)])
        self.assertEqual(list(language_runs(text, 'zh')), [('zh', text)])
        self.assertEqual(list(language_runs('東京。', 'auto')), [('zh', '東京。')])
        self.assertEqual(list(language_runs('東京。\n今日は晴れです。', 'auto')),
                         [('zh', '東京。'), ('ja', '今日は晴れです。')])
        self.assertEqual(list(language_runs('東京。Hello. 今日は晴れです。', 'auto')),
                         [('zh', '東京。'), ('en', 'Hello.'), ('ja', '今日は晴れです。')])

    def test_chinese_and_japanese_sentences_stay_separate(self):
        for greeting in ('你好。', '谢谢。', '中文。', '晚安。', '早上好。', '欢迎来到北京。'):
            with self.subTest(greeting=greeting):
                self.assertEqual(list(language_runs(greeting + '今日は晴れ。你好。', 'auto')),
                                 [('zh', greeting), ('ja', '今日は晴れ。'), ('zh', '你好。')])

    def test_window_does_not_turn_a_decimal_into_a_sentence(self):
        text = '가' * 80 + ' 버전3.14에서 확인하세요.'
        self.assertEqual(list(phrases(text, 85)), ['가' * 80, '버전3.14에서 확인하세요.'])
        for i in (82, 83, 84):
            parts = list(phrases('가' * i + '3.14입니다.', 85))
            self.assertEqual(parts, ['가' * i, '3.14입니다.'])

    def test_dotted_words_and_urls_do_not_break_at_the_boundary(self):
        for word in ('new-model.1.wav', 'v3.1.3', 'https://example.org/a?q=1.2;lang=en'):
            text = '가' * 78 + ' ' + word + ' 확인하세요. Hello.'
            with self.subTest(word=word):
                request = {'text': text, 'language': 'auto'}
                self.assertEqual(list(speech_segments(request, 85)),
                                 [('ko', '가' * 78), ('ko', word + ' 확인하세요.'), ('en', 'Hello.')])

    def test_extra_manual_languages_keep_natural_sentence_breaks(self):
        for language, first, second in [('ar', 'كيف حالك؟', 'أنا بخير اليوم.'),
                                         ('hi', 'नमस्ते दुनिया।', 'आज मौसम अच्छा है।')]:
            request = {'text': first + ' ' + second, 'language': language}
            self.assertEqual(list(speech_segments(request, len(second) + 2)),
                             [(language, first), (language, second)])

    def test_limit_preserves_content_and_quoted_sentence_end(self):
        first = 'The answer was “Hello.”'
        self.assertEqual(list(phrases(first + ' One two three four five six.', 32)),
                         [first, 'One two three four five six.'])
        with self.assertRaises(ValueError):
            list(phrases(first, 0))
        for text in ('한글' * 123, 'https://example.org/' + 'a' * 300, 'v4.0.0.' * 70):
            parts = list(phrases(text, 85))
            self.assertTrue(all(0 < len(part) <= 85 for part in parts))
            self.assertEqual(''.join(parts), text)

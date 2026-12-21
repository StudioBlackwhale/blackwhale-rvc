"""UI-safe preflight errors without model loading or audio hardware."""
import errno
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import file_conversion
import file_media as media
from ui_i18n import SUPPORTED_LANGUAGES, set_language, tr


class MediaErrorUITests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / '音声-테스트.wav'

    def test_moved_and_damaged_files_have_localized_reasons_without_duplicate_paths(self):
        with self.assertLogs('file_media', level='INFO') as diagnostics:
            missing = media.preflight(self.source, video_format='mp4', track='all')
            self.source.write_bytes(b'not audio')
            broken = media.preflight(self.source, track='all')
        self.assertIn(self.source.name, '\n'.join(diagnostics.output))
        self.assertEqual(missing.error, 'ファイルが見つかりません。')
        self.assertEqual(broken.error, '音声データが空か、壊れています。')
        self.addCleanup(set_language, 'ja_JP')
        for code in SUPPORTED_LANGUAGES:
            set_language(code)
            for reason in (missing.error, broken.error, 'ファイルへのアクセス権限がありません。',
                           '音声処理に失敗しました。詳細はログを確認してください。'):
                with self.subTest(locale=code, reason=reason):
                    if code != 'ja_JP':
                        self.assertNotEqual(tr(reason), reason)
                    self.assertNotIn(self.source.name, tr(reason))

    def test_access_and_io_errors_do_not_offer_video_codec_advice(self):
        for number, text in ((errno.EACCES, 'ファイルへのアクセス権限がありません。'),
                             (errno.ENOSPC, 'ディスクの空き容量が不足しています。'),
                             (errno.EIO, 'ファイルを読み書きできませんでした。')):
            failure = OSError(number, 'internal detail', str(self.source))
            with self.subTest(number=number), patch.object(media, 'fingerprint', side_effect=failure), \
                    self.assertLogs('file_media', level='INFO'):
                self.assertEqual(media.preflight(self.source, video_format='mp4').error, text)

    def test_audio_fallback_keeps_technical_details_in_exception_chain(self):
        self.source.touch()
        with self.assertRaises(file_conversion.FileConversionError) as error:
            file_conversion.decode_audio(self.source)
        self.assertEqual(str(error.exception), '音声データが空か、壊れています。')
        self.assertIsNotNone(error.exception.__cause__)

    def test_domain_errors_are_preserved(self):
        message = '音声トラックがありません。'
        with patch.object(media, 'probe', side_effect=media.MediaError(message)):
            self.assertEqual(media.preflight(self.source, video_format='mp4').error, message)

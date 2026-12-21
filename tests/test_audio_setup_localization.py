import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tools import audio_setup_errors as errors, cable_setup as cable
import distribution_setup
import ui_i18n


class AudioSetupLocalizationTests(unittest.TestCase):
    def test_first_launch_heading_is_localized(self):
        key='仮想オーディオの確認を完了できませんでした。詳細を確認してください。この通知は繰り返しません。'
        old=ui_i18n.language
        self.addCleanup(ui_i18n.set_language,old)
        for lang in ui_i18n.SUPPORTED_LANGUAGES:
            ui_i18n.set_language(lang)
            translated=ui_i18n.tr(key)
            self.assertTrue(translated)
            if lang!='ja_JP':
                self.assertNotEqual(translated,key)

    def test_all_codes_have_all_supported_languages_and_no_raw_details(self):
        for code, texts in errors.catalog().items():
            self.assertEqual(set(texts), set(ui_i18n.SUPPORTED_LANGUAGES))
            for language in texts:
                message = errors.report_message({'error_code': code, 'error': 'SECRET raw traceback'}, language, 'audio-setup.json')
                self.assertNotIn('SECRET', message)
                self.assertNotIn('{path}', message)
                self.assertIn('audio-setup.json', message)
                self.assertTrue(texts[language].strip())
                expected = errors.catalog()['failed' if code == 'log' else code][language]
                self.assertEqual(message, expected + '\n' + errors.catalog()['log'][language].format(path='audio-setup.json'))
                if language != 'en_US':
                    self.assertNotEqual(texts[language], texts['en_US'])

    def test_malformed_code_and_language_use_safe_fallback(self):
        for code in ('log', None, {'code': 'raw'}, ['raw']):
            message = errors.report_message({'error_code': code, 'error': 'raw'}, [], 'check.json')
            self.assertEqual(message, errors.localized_message('failed', 'en_US', 'check.json'))

    def test_typed_codes_keep_existing_exception_types_and_details(self):
        with self.assertRaises(ValueError) as caught:
            cable.alias_plan([])
        self.assertEqual(errors.error_report(caught.exception)['error_code'], 'not_ready')
        self.assertIn('Reboot', errors.error_report(caught.exception)['error'])
        self.assertEqual(errors.error_code(RuntimeError('HRESULT: 0x80070005')), 'access_denied')
        self.assertEqual(errors.error_code(RuntimeError('new unknown failure')), 'failed')

    def test_unknown_and_legacy_reports_are_safe(self):
        for report in ({'error_code':'future','error':'raw'}, {'error':'raw'}, [], None):
            message = errors.report_message(report, 'ko_KR', 'test.json')
            self.assertIn('가상 오디오 설정', message)
            self.assertNotIn('raw', message)

    def test_first_launch_uses_current_language_and_keeps_raw_log(self):
        old = ui_i18n.language
        self.addCleanup(ui_i18n.set_language, old)
        for language in ui_i18n.SUPPORTED_LANGUAGES:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                data = root/'data'
                report = data/'logs/audio-setup.json'
                report.parent.mkdir(parents=True)
                (data/'audio-setup-pending').write_text('pending')
                report.write_text(json.dumps({'error_code':'disabled','error':'RAW DETAILS'}))
                ui_i18n.set_language(language)
                with patch.object(distribution_setup.subprocess, 'run') as run:
                    run.return_value.returncode = 1
                    message = distribution_setup.finish_pending_audio(root, data)
                self.assertIn(errors.catalog()['disabled'][language], message)
                self.assertNotIn('RAW', message)
                self.assertIn('RAW DETAILS', report.read_text())
                self.assertFalse((data/'audio-setup-pending').exists())

    def test_timeout_gets_translated_and_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'audio-setup-pending').touch()
            with patch.object(distribution_setup.subprocess,'run',side_effect=distribution_setup.subprocess.TimeoutExpired('helper',45)):
                message=distribution_setup.finish_pending_audio(root,root/'data')
            report=root/'data/logs/audio-setup.json'
            self.assertEqual(json.loads(report.read_text())['error_code'],'timeout')
            self.assertIn(errors.catalog()['timeout'][ui_i18n.language], message)

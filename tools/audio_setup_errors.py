"""Stable audio-setup error codes and a shared installer/client message catalog.

Raw exceptions belong in diagnostic reports, never in user-facing dialogs.
This module has no Qt, audio-device, or elevation side effects.
"""
import json
from functools import lru_cache
from pathlib import Path


class SetupValueError(ValueError):
    def __init__(self, code, detail):
        self.code = code
        super().__init__(detail)


class SetupRuntimeError(RuntimeError):
    def __init__(self, code, detail):
        self.code = code
        super().__init__(detail)


def error_code(error):
    if getattr(error, 'code', None):
        return error.code
    # Windows/broker failures may cross a process boundary as text. Recognize
    # numeric HRESULTs, not OS-localized prose; unknown details remain in logs.
    detail = str(error).lower()
    if getattr(error, 'winerror', None) == 1223 or '관리자 승인이 취소' in detail:
        return 'approval_cancelled'
    if isinstance(error, PermissionError) or getattr(error, 'winerror', None) == 5 or '80070005' in detail or 'e_accessdenied' in detail:
        return 'access_denied'
    if isinstance(error, TimeoutError) or 'within 90 seconds' in detail:
        return 'timeout'
    return 'failed'


def error_report(error):
    return dict(status='error', error_code=error_code(error), error=str(error))


@lru_cache(maxsize=1)
def catalog():
    return json.loads(Path(__file__).with_name('audio_setup_messages.json').read_text(encoding='utf-8'))


def localized_message(code, language, report_path):
    messages = catalog()
    if not isinstance(language, str) or language not in messages['failed']:
        language = 'en_US'
    if not isinstance(code, str) or code == 'log':
        code = 'failed'
    text = messages.get(code, messages['failed'])[language]
    return text + '\n' + messages['log'][language].format(path=report_path)


def report_message(report, language, report_path):
    if not isinstance(report, dict):
        report = {}
    # Older reports are supported without presenting their raw exception.
    code = report.get('error_code') or error_code(RuntimeError(report.get('error', '')))
    return localized_message(code, language, report_path)

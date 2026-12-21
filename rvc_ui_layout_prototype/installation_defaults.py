"""Installer language handoff; never replace unrelated user preferences."""
import json
import os
from pathlib import Path
import uuid

# The first five indices are also used by existing preference dialogs.
LANGUAGE_NAMES_BY_CODE = {
    'ja_JP': '日本語', 'ko_KR': '한국어', 'en_US': 'English', 'zh_CN': '简体中文', 'zh_TW': '繁體中文',
    'es_ES': 'Español', 'pt_BR': 'Português (Brasil)', 'ru_RU': 'Русский', 'fr_FR': 'Français', 'de_DE': 'Deutsch',
}
LANGUAGES = frozenset(LANGUAGE_NAMES_BY_CODE)


def apply_language(state_path, language, overwrite=False):
    if language not in LANGUAGES:
        raise ValueError('Unsupported installer language')
    state_path = Path(state_path)
    before = state_path.read_bytes() if state_path.is_file() else None
    state = json.loads(before.decode('utf-8-sig')) if before is not None else {}
    if not isinstance(state, dict):
        raise ValueError('Existing settings are not a JSON object; left unchanged.')
    if not overwrite and isinstance(state.get('language'), str) and state['language'] in LANGUAGES:
        return False
    if state.get('language') == language:
        return False
    state['language'] = language
    state_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = state_path.with_name('.installer-language-' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write((json.dumps(state, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
            stream.flush()
            os.fsync(stream.fileno())
        if (state_path.read_bytes() if state_path.exists() else None) != before:
            raise RuntimeError('Settings changed during installation; left unchanged.')
        if before is not None:
            recovery = state_path.parent / 'backups' / ('before-install-language-' + uuid.uuid4().hex + '.json')
            recovery.parent.mkdir(parents=True, exist_ok=True)
            with recovery.open('xb') as output:
                output.write(before)
        os.replace(temporary, state_path)
    finally:
        temporary.unlink(missing_ok=True)
    return True


def seed_language(root, state_path):
    """New Windows users inherit installation language, existing users don't."""
    marker = Path(root) / 'install-language.json'
    if not marker.is_file():
        return False
    try:
        settings = json.loads(marker.read_text(encoding='utf-8-sig'))
    except RecursionError as exc:
        raise ValueError('Invalid installation settings') from exc
    if not isinstance(settings, dict):
        raise ValueError('Invalid installation settings')
    language = settings.get('language', 'en_US')
    if not isinstance(language, str):
        raise ValueError('Invalid installation language')
    return apply_language(state_path, language if language in LANGUAGES else 'en_US')

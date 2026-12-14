"""Explicit recovery only: preserve unreadable bytes before replacing known targets."""
from datetime import datetime
from pathlib import Path
import os
import uuid


def restore_protected_pair(module, presets, state, apply_runtime):
    from program_settings import restore_pair
    targets = (module.PRESETS_PATH, module.UI_STATE_PATH)
    journal = module.UI_STATE_PATH.with_name('settings-restore-journal.json')
    sources = list(targets) + [journal]
    sources += [Path(item[0]) for item in module._BLOCKED_SETTINGS.values()]
    sources = list(dict.fromkeys(path.resolve() for path in sources))
    recovery = module.UI_STATE_PATH.parent / ('recovery-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8])
    recovery.mkdir(parents=True, exist_ok=False)
    manifest = {}
    # Failure to read/preserve any existing original aborts before replacement.
    for index, source in enumerate(sources):
        if source.exists():
            content = source.read_bytes()
            dest = recovery / (str(index) + '-' + source.name)
            with dest.open('xb') as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            if dest.read_bytes() != content:
                raise OSError('復旧用コピーを確認できませんでした。')
            manifest[str(source)] = dest.name
    module._write_json_unchecked(recovery / 'manifest.json', manifest)
    # A damaged journal is itself recoverable: retain it byte-for-byte, but do
    # not replay it over the explicitly selected, validated backup.
    parked = recovery / 'previous-journal.json'
    if journal.exists():
        os.replace(journal, parked)
    allowed = {p.resolve() for p in (*targets, journal)}

    def writer(path, value):
        if path.resolve() not in allowed:
            raise OSError('想定外のファイルへの書き込みを中止しました。')
        module._write_json_unchecked(path, value)

    try:
        restore_pair(*targets, presets, state, writer, apply_runtime=apply_runtime)
    except Exception:
        # Never overwrite a new rollback journal if rollback itself failed.
        if parked.exists() and not journal.exists():
            os.replace(parked, journal)
        raise
    return recovery

"""Run by the non-elevated installer frontend in the original user context."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'rvc_ui_layout_prototype'))
sys.path.insert(0, str(ROOT / 'tools'))


def main():
    from installation_defaults import apply_language, LANGUAGES
    from cable_setup import atomic_json, ensure_client_closed
    from PySide6.QtCore import QLockFile
    parser = argparse.ArgumentParser()
    parser.add_argument('--language', required=True, choices=sorted(LANGUAGES))
    parser.add_argument('--report', required=True)
    args = parser.parse_args()
    data = Path(os.environ['LOCALAPPDATA']) / 'NewRVCv2 Realtime Client'
    data.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(data / 'Blackwhale-audio-setup.lock'))
    lock.setStaleLockTime(0)
    try:
        if not lock.tryLock(0):
            raise RuntimeError('Another setup is already running.')
        ensure_client_closed(data)
        changed = apply_language(data / 'ui_state.json', args.language, overwrite=True)
        atomic_json(args.report, dict(status='ok', language=args.language, changed=changed))
        return 0
    except Exception as error:
        atomic_json(args.report, dict(status='error', error=str(error)))
        return 1
    finally:
        lock.unlock()


if __name__ == '__main__':
    raise SystemExit(main())

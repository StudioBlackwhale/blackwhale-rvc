"""Relay only to the official wizard. Python never elevates or writes endpoint names."""
import json
import os
from pathlib import Path
import time
import traceback
import uuid

BROKER = 'BLACKWHALE_SETUP_APPROVAL_DIR'
ALIASES = frozenset(('Blackwhale Mic', 'Blackwhale Output', 'Blackwhale 16ch'))


def approval_directory():
    value = os.environ.get(BROKER)
    if not value or not Path(value).is_absolute() or not Path(value).is_dir():
        raise PermissionError('Changing audio names requires the official setup wizard.')
    return Path(value)


class ElevatedNames:
    def __init__(self, api, data_dir):
        self.api = api
        self.directory = Path(data_dir) / 'logs'
        self.originals = {}

    def enumerate_endpoints(self):
        return self.api.enumerate_endpoints()

    def _validate(self, items):
        # The privileged C# worker independently checks its own live snapshot.
        # The relay accepts only known aliases or the exact prior pair from
        # a successful batch in this same session (for route migration rollback).
        if len(items) > 16:
            raise ValueError('Invalid audio name transaction')
        current = {e['id']: e for e in self.enumerate_endpoints()}
        pending = {}
        for item in items:
            key = item['id']
            device = current.get(key, {})
            if key in pending or device.get('adapter') != 'VB-Audio Virtual Cable':
                raise ValueError('Only distinct VB-CABLE endpoints can be renamed')
            previous = (device['name'], device['description'])
            if previous != (item['name'], item['description']):
                raise ValueError('Audio device names changed before approval')
            name, desc = item['new_name'], item['new_description']
            if not (name in ALIASES and desc == name) and (name, desc) != self.originals.get(key):
                raise ValueError('Invalid target audio name')
            pending[key] = previous
        return pending

    def set_display_names(self, items):
        if not items:
            return
        directory = approval_directory()
        pending = self._validate(items)
        payload = json.dumps(items, ensure_ascii=False).encode('utf-8')
        if len(payload) > 65536:
            raise ValueError('Audio request is too large')
        request = directory / ('audio-admin-' + uuid.uuid4().hex + '.json')
        response = request.with_suffix('.result.json')
        temporary = request.with_suffix('.pending')
        try:
            with temporary.open('xb') as stream:
                stream.write(payload)
            temporary.replace(request)
            deadline = time.monotonic() + 90
            while not response.exists():
                if time.monotonic() >= deadline:
                    raise RuntimeError('Approved setup worker did not return an audio result within 90 seconds')
                time.sleep(0.05)
            report = json.loads(response.read_text(encoding='utf-8'))
            if report.get('status') != 'ok':
                raise RuntimeError(report.get('error') or 'Administrator audio setup failed')
            for key, original in pending.items():
                self.originals.setdefault(key, original)
        except Exception as exc:
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                (self.directory / ('audio-failure-' + uuid.uuid4().hex + '.json')).write_text(
                    json.dumps({'status':'error', 'error':str(exc), 'traceback':traceback.format_exc()}, ensure_ascii=False), encoding='utf-8')
            except OSError:
                pass  # Preserve the original failure.
            raise
        finally:
            for path in (temporary, request, response):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass  # The wizard also owns cleanup of the session directory.


if __name__ == '__main__':
    raise SystemExit('Audio name changes are available through the official setup wizard only.')

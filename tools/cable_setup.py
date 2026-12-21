"""Transactional endpoint aliases for setup, separate from realtime processing."""
import argparse
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))

from audio_setup_errors import SetupValueError, SetupRuntimeError, error_report

APP_NAME = 'Blackwhale RVCv2 Client'
ALIAS_PREFIX = 'Blackwhale'
CABLE_ADAPTER = 'VB-Audio Virtual Cable'


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name('.' + path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_bytes(json_bytes(value))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def installation_action(endpoints, service_present):
    if service_present or any(item.get('adapter') == CABLE_ADAPTER for item in endpoints):
        return 'reuse'
    return 'install'


def alias_plan(endpoints):
    plan = []
    for item in endpoints:
        if item.get('adapter') != CABLE_ADAPTER:
            continue
        if item['direction'] == 'capture':
            role = 'Mic'
        elif item.get('form_factor') == 1:
            role = 'Output'
        elif item.get('form_factor') == 2:
            role = '16ch'
        else:
            raise SetupValueError('ambiguous', 'Unrecognized VB-CABLE endpoint; no display names were changed.')
        plan.append(dict(item, new_name=ALIAS_PREFIX + ' ' + role))
    names = [item['new_name'] for item in plan]
    if len(names) != len(set(names)):
        raise SetupValueError('ambiguous', 'Multiple VB-CABLE endpoints have the same role; no guessing is allowed.')
    if not any(item['direction'] == 'capture' for item in plan) or not any(item['new_name'].endswith(' Output') for item in plan):
        raise SetupValueError('not_ready', 'VB-CABLE is installed but its endpoints are not ready. Reboot Windows and retry audio setup.')
    return plan


def previous_names(endpoint):
    description, adapter = endpoint['description'], endpoint['adapter']
    names = {endpoint['name'], description, '%s (%s)' % (description, adapter),
             '%s(%s)' % (description, adapter)}
    # WinMM exposes at most 31 characters. All default VB-CABLE labels are ASCII.
    return names | {name[:31] for name in names if name}


def migrate_routes(state, plan, inventory):
    result = deepcopy(state)
    for route, direction in (('input', 'capture'), ('output', 'render'), ('monitor', 'render')):
        key = 'audio_' + route
        saved_name = state.get(key)
        host = state.get('audio_monitor_host') if route == 'monitor' else state.get('audio_host')
        if not host:
            host = state.get('audio_host')
        # KS queries the original driver pin directly, unaffected by endpoint aliases.
        if host not in ('Windows WASAPI', 'MME', 'Windows DirectSound') or not saved_name:
            continue
        candidates = [item for item in plan if item['direction'] == direction and saved_name in previous_names(item)]
        if not candidates:
            continue
        if len(candidates) != 1:
            raise SetupValueError('ambiguous', 'Saved device identity is ambiguous; keeping the original names and settings.')
        endpoint = candidates[0]
        new_names = previous_names(dict(endpoint, name=endpoint['new_name'], description=endpoint['new_name']))
        matches = [item for item in inventory if item['host'] == host and item['direction'] == direction and item['name'] in new_names]
        if len(matches) != 1:
            raise SetupValueError('verify_failed', 'The renamed device could not be verified on the saved audio host; rolling back.')
        result[key] = matches[0]['name']
        result[key + '_index'] = matches[0]['index']
    return result


def portaudio_inventory():
    import sounddevice as sd
    hosts = sd.query_hostapis()
    result = []
    for index, device in enumerate(sd.query_devices()):
        for direction, channels in (('capture', 'max_input_channels'), ('render', 'max_output_channels')):
            if device[channels]:
                result.append(dict(index=index, name=device['name'], direction=direction, host=hosts[device['hostapi']]['name']))
    return result


def state_digest(value):
    return hashlib.sha256(value).hexdigest() if value is not None else None


def description_matches(found, description):
    return found.get('adapter') == CABLE_ADAPTER and found.get('description') == description


def journal_name_matches(found, item):
    if found.get('adapter') != CABLE_ADAPTER:
        return False
    if found.get('description') not in (item['description'], item['new_name']):
        return False
    # Derived friendly names may include the adapter with or without a space.
    allowed = previous_names(item) | previous_names(dict(item, name=item['new_name'], description=item['new_name']))
    return found.get('name') in allowed


def original_descriptions_confirmed(api, items):
    current = {e['id']: e for e in api.enumerate_endpoints()}
    return all(description_matches(current.get(item['id'], {}), item['description']) for item in items)


def restore_names(api, items):
    errors = []
    try:
        changes = []
        current = {item['id']: item for item in api.enumerate_endpoints()}
        for item in items:
            found = current.get(item['id'], {})
            if description_matches(found, item['description']):
                continue
            if not description_matches(found, item['new_name']):
                raise RuntimeError('Endpoint changed concurrently; refusing rollback for ' + item['id'])
            changes.append(dict(found, new_name=item['name'], new_description=item['description']))
        if changes and hasattr(api, 'set_display_names'):
            api.set_display_names(changes)
        else:
            for item in reversed(changes):
                try:
                    api.set_display_name(item['id'], item['new_name'], item['new_description'])
                except Exception as error:
                    errors.append(str(error))
        if not original_descriptions_confirmed(api, items):
            errors.append('Rollback was not confirmed by Windows')
    except Exception as error:
        errors.append(str(error))
    return errors


def recover_interrupted_aliases(api, state_path, directory):
    """Recover only a known incomplete transaction; never overwrite user edits."""
    state_path = Path(state_path)
    for path in sorted(Path(directory).glob('cable-names-*.json')):
        journal = json.loads(path.read_text(encoding='utf-8-sig'))
        if journal.get('status') not in ('prepared', 'commit_ready', 'rollback_failed'):
            continue
        before = state_path.read_bytes() if state_path.exists() else None
        digest = state_digest(before)
        current = {item['id']: item for item in api.enumerate_endpoints()}
        items = journal['endpoints']
        if (journal['status'] == 'commit_ready' and digest == journal['ui_state_after_sha256']
                and all(description_matches(current.get(item['id'], {}), item['new_name']) for item in items)):
            journal['status'] = 'committed'
            atomic_json(path, journal)
            continue
        if digest != journal['ui_state_sha256']:
            raise SetupRuntimeError('changed', 'Settings changed after interrupted audio setup. Recovery journal: ' + str(path))
        for item in items:
            found = current.get(item['id'], {})
            if not journal_name_matches(found, item):
                raise SetupRuntimeError('changed', 'An audio device changed after interrupted setup. Recovery journal: ' + str(path))
        errors = restore_names(api, items)
        journal.update(status='rollback_failed' if errors else 'rolled_back', rollback_errors=errors)
        atomic_json(path, journal)
        if errors:
            raise SetupRuntimeError('recovery', 'Audio name recovery needs attention. Recovery journal: ' + str(path))


def reconcile_old_journals(api, directory):
    """Validate old transactions against devices, not a whole-user-settings hash.

    Return historical aliases for field-specific migration after successful setup.
    No user settings or journal status are changed until the new operation succeeds.
    """
    current = {item['id']: item for item in api.enumerate_endpoints()}
    history, pending = [], []
    for path in sorted(Path(directory).glob('cable-names-*.json')):
        journal = json.loads(path.read_text(encoding='utf-8-sig'))
        if journal.get('status') not in ('prepared', 'commit_ready', 'rollback_failed'):
            continue
        for item in journal['endpoints']:
            found = current.get(item['id'])
            if found is None:
                continue  # Device replaced/removed; never alter its replacement by guessing.
            if not journal_name_matches(found, item):
                raise SetupRuntimeError('changed', '장치 이름이 별도로 변경되어 자동 설정을 중단했습니다. VB-CABLE 설정을 해제하면 기존 이름으로 사용할 수 있습니다.')
            history.append(item)
        pending.append((path, journal))
    return history, pending


def apply_aliases(api, state_path, journal_path, inventory_fn=portaudio_inventory, history=()):
    state_path, journal_path = Path(state_path), Path(journal_path)
    before = state_path.read_bytes() if state_path.exists() else None
    state = json.loads(before.decode('utf-8-sig')) if before is not None else {}
    if not isinstance(state, dict):
        raise SetupValueError('invalid_settings', 'Invalid existing client settings; no device names were changed.')
    plan = alias_plan(api.enumerate_endpoints())
    by_id = {item['id']: item for item in plan}
    # Old journals describe the prior long aliases. Map their original names to
    # today's target for the SAME endpoint, never to another similarly named cable.
    history = [dict(item, new_name=by_id[item['id']]['new_name'])
               for item in history if item.get('id') in by_id
               and item.get('adapter') == CABLE_ADAPTER
               and item.get('direction') == by_id[item['id']]['direction']]
    changes = [item for item in plan if item['description'] != item['new_name']]
    if not changes:
        if history:
            updated = state
            inventory = inventory_fn()
            for item in history:
                updated = migrate_routes(updated, [item], inventory)
            if updated != state:
                if (state_path.read_bytes() if state_path.exists() else None) != before:
                    raise SetupRuntimeError('changed', 'Client settings changed during audio setup')
                atomic_json(state_path, updated)
        return dict(status='already_configured', changed=0)
    # Journal is committed before any global endpoint change; keep original bytes.
    journal = dict(version=1, status='prepared', endpoints=changes,
                   ui_state_sha256=state_digest(before),
                   ui_state_original=before.decode('utf-8-sig') if before is not None else None)
    atomic_json(journal_path, journal)
    attempted = []
    names_completed = False
    try:
        if hasattr(api, 'set_display_names'):
            attempted.extend(changes)
            api.set_display_names([dict(item, new_description=item['new_name']) for item in changes])
        else:
            for item in changes:
                attempted.append(item)
                api.set_display_name(item['id'], item['new_name'])
        names_completed = True
        current = {item['id']: item for item in api.enumerate_endpoints()}
        for item in changes:
            found = current.get(item['id'], {})
            if not description_matches(found, item['new_name']):
                raise SetupRuntimeError('verify_failed', 'Windows did not confirm the requested endpoint display name.')
        inventory = inventory_fn()
        updated = migrate_routes(state, changes, inventory)
        for item in history:
            updated = migrate_routes(updated, [item], inventory)
        if (state_path.read_bytes() if state_path.exists() else None) != before:
            raise SetupRuntimeError('changed', 'Client settings changed during audio setup. Close the client and retry.')
        # Hash the exact pending commit so a crash after replace is distinguishable
        # from a crash before it. Recovery never overwrites later user changes.
        after = json_bytes(updated) if before is not None and updated != state else before
        journal['status'] = 'commit_ready'
        journal['ui_state_after_sha256'] = state_digest(after)
        atomic_json(journal_path, journal)
        if before is not None and updated != state:
            atomic_json(state_path, updated)
    except Exception:
        # The elevated batch rolls back in the same privileged process. Do not
        # issue another elevation or undo a concurrent user's name change when
        # that batch rejects the preflight or its approval is cancelled.
        if hasattr(api, 'set_display_names') and not names_completed:
            # The privileged worker owns rollback. Read back without another
            # write or UAC request, including failures before any mutation.
            try:
                rollback_errors = [] if original_descriptions_confirmed(api, attempted) else ['Audio names differ from the original snapshot; recovery needs attention.']
            except Exception as check_error:
                rollback_errors = [str(check_error)]
        else:
            rollback_errors = restore_names(api, attempted)
        journal['status'] = 'rollback_failed' if rollback_errors else 'rolled_back'
        journal['rollback_errors'] = rollback_errors
        try:
            atomic_json(journal_path, journal)
        except OSError:
            pass
        if rollback_errors and (names_completed or not hasattr(api, 'set_display_names')):
            raise SetupRuntimeError('recovery', 'Audio name rollback needs attention. Recovery journal: ' + str(journal_path))
        raise
    journal['status'] = 'committed'
    try:
        atomic_json(journal_path, journal)
    except OSError:
        pass  # commit_ready plus the hash is sufficient for next-launch recovery.
    return dict(status='configured', changed=len(changes), journal=str(journal_path))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('inspect', 'verify', 'alias', 'save-defaults', 'restore-defaults'))
    parser.add_argument('--report', required=True)
    parser.add_argument('--defaults')
    args = parser.parse_args()
    import windows_audio_endpoints as api
    try:
        if args.action == 'save-defaults':
            if not args.defaults:
                raise ValueError('--defaults is required')
            atomic_json(args.defaults, api.default_endpoints())
            report = dict(status='defaults_saved')
        elif args.action == 'restore-defaults':
            if not args.defaults:
                raise ValueError('--defaults is required')
            api.restore_defaults(json.loads(Path(args.defaults).read_text(encoding='utf-8-sig')))
            report = dict(status='defaults_restored')
        elif args.action == 'verify':
            plan = alias_plan(api.enumerate_endpoints())
            if not any(e['direction'] == 'capture' and e['state'] == 1 for e in plan) or not any(
                    e['new_name'].endswith(' Output') and e['state'] == 1 for e in plan):
                raise SetupRuntimeError('disabled', 'VB-CABLE 장치가 비활성화되어 있습니다. Windows 소리 설정에서 활성화하세요.')
            report = dict(status='ok', driver_ready=True)
        elif args.action == 'inspect':
            endpoints = api.enumerate_endpoints()
            report = dict(status='ok', action=installation_action(endpoints, api.cable_service_present()),
                          endpoints=[item for item in endpoints if item.get('adapter') == CABLE_ADAPTER])
        else:
            from audio_elevation import ElevatedNames, approval_directory
            approval_directory()  # No journal/settings migration outside the approved wizard.
            data = Path(os.environ['LOCALAPPDATA']) / 'NewRVCv2 Realtime Client'
            from PySide6.QtCore import QLockFile
            data.mkdir(parents=True, exist_ok=True)
            setup_lock = QLockFile(str(data / 'Blackwhale-audio-setup.lock'))
            setup_lock.setStaleLockTime(0)
            if not setup_lock.tryLock(0):
                raise SetupRuntimeError('busy', 'Another audio setup is already running. Retry after it finishes.')
            try:
                ensure_client_closed(data)
                history, pending = reconcile_old_journals(api, data / 'backups')
                journal = data / 'backups' / ('cable-names-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8] + '.json')
                report = apply_aliases(ElevatedNames(api, data), data / 'ui_state.json', journal, history=history)
                for path, old in pending:
                    old['status'] = 'superseded'
                    old['resolved_by'] = str(journal) if journal.exists() else 'current_names_verified'
                    atomic_json(path, old)
            finally:
                setup_lock.unlock()
        atomic_json(args.report, report)
        return 10 if report.get('action') == 'install' else 0
    except Exception as error:
        atomic_json(args.report, error_report(error))
        return 1


def ensure_client_closed(data):
    from PySide6.QtCore import QLockFile
    for path in Path(data).glob('NewRVCv2-*.lock'):
        lock = QLockFile(str(path))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            raise SetupRuntimeError('client_running', 'Close all running RVC clients from the tray before setting audio names.')
        lock.unlock()


if __name__ == '__main__':
    raise SystemExit(main())

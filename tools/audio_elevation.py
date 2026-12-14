"""Elevate only a bounded VB-CABLE name transaction, never user-settings migration."""
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid
import time
import traceback

# Embedded Python's isolated ._pth does not add the script directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))


def rename_transaction(api, changes):
    inventory = {e['id']: e for e in api.enumerate_endpoints()}
    if not changes or len(changes) > 16:
        raise ValueError('Invalid audio name transaction')
    seen = set()
    for item in changes:
        if item['id'] in seen:
            raise ValueError('Duplicate endpoint in audio transaction')
        seen.add(item['id'])
        current = inventory.get(item['id'], {})
        if current.get('adapter') != 'VB-Audio Virtual Cable':
            raise ValueError('Only VB-CABLE endpoints can be renamed')
        if any(current.get(k) != item[k] for k in ('name', 'description')):
            raise ValueError('Audio device names changed before approval')
        for key in ('new_name', 'new_description'):
            if not isinstance(item[key], str) or not 0 < len(item[key]) <= 256 or '\0' in item[key]:
                raise ValueError('Invalid audio name')
    attempted = []
    try:
        for item in changes:
            attempted.append(item)
            api.set_display_name(item['id'], item['new_name'], item['new_description'])
        current = {e['id']: e for e in api.enumerate_endpoints()}
        for item in changes:
            found = current.get(item['id'], {})
            if (found.get('description') != item['new_description'] or
                    found.get('adapter') != 'VB-Audio Virtual Cable'):
                raise RuntimeError('Windows did not confirm the new audio name')
    except Exception as exc:
        errors = []
        for item in reversed(attempted):
            try:
                current = {e['id']: e for e in api.enumerate_endpoints()}
                found = current.get(item['id'], {})
                if found.get('adapter') != 'VB-Audio Virtual Cable':
                    raise RuntimeError('Rollback endpoint is missing or replaced')
                if found.get('description') == item['description']:
                    continue  # Rejected writes must not trigger another write.
                if found.get('description') != item['new_description']:
                    raise RuntimeError('Concurrent audio edit; rollback did not overwrite it')
                api.set_display_name(item['id'], item['name'], item['description'])
                restored = {e['id']: e for e in api.enumerate_endpoints()}.get(item['id'], {})
                if restored.get('description') != item['description'] or restored.get('adapter') != 'VB-Audio Virtual Cable':
                    raise RuntimeError('Rollback readback failed')
            except Exception as rollback:
                errors.append(str(rollback))
        raise RuntimeError(str(exc) + ('; rollback: '+ '; '.join(errors) if errors else '')) from exc


def run_elevated(executable, arguments):
    class SHELLEXECUTEINFO(c.Structure):
        _fields_ = [('cbSize', w.DWORD), ('fMask', c.c_ulong), ('hwnd', w.HWND),
            ('lpVerb', w.LPCWSTR), ('lpFile', w.LPCWSTR), ('lpParameters', w.LPCWSTR),
            ('lpDirectory', w.LPCWSTR), ('nShow', c.c_int), ('hInstApp', w.HINSTANCE),
            ('lpIDList', c.c_void_p), ('lpClass', w.LPCWSTR), ('hkeyClass', w.HKEY),
            ('dwHotKey', w.DWORD), ('hIcon', w.HANDLE), ('hProcess', w.HANDLE)]
    info = SHELLEXECUTEINFO()
    info.cbSize = c.sizeof(info)
    info.fMask = 0x40 | 0x100  # process handle; suppress shell error UI
    info.lpVerb = 'runas'
    info.lpFile = str(executable)
    info.lpParameters = subprocess.list2cmdline(arguments)
    info.lpDirectory = str(Path(executable).parent)
    info.nShow = 0
    shell = c.WinDLL('shell32', use_last_error=True)
    shell.ShellExecuteExW.argtypes = [c.POINTER(SHELLEXECUTEINFO)]
    shell.ShellExecuteExW.restype = w.BOOL
    if not shell.ShellExecuteExW(c.byref(info)):
        code = c.get_last_error()
        if code == 1223:
            raise PermissionError('관리자 승인이 취소되어 장치 이름은 설정하지 않았습니다. 기존 VB-CABLE 이름으로 사용할 수 있습니다.')
        raise OSError(code, 'Could not start administrator audio setup')
    kernel = c.WinDLL('kernel32', use_last_error=True)
    kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    kernel.GetExitCodeProcess.argtypes = [w.HANDLE, c.POINTER(w.DWORD)]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    try:
        kernel.WaitForSingleObject(info.hProcess, 0xffffffff)
        code = w.DWORD()
        if not kernel.GetExitCodeProcess(info.hProcess, c.byref(code)):
            raise OSError('Cannot read elevated setup exit code')
        return code.value
    finally:
        kernel.CloseHandle(info.hProcess)


class ElevatedNames:
    def __init__(self, api, data_dir):
        self.api = api
        self.directory = Path(data_dir)/'logs'

    def __getattr__(self, name):
        return getattr(self.api, name)

    def set_display_names(self, items):
        if not items:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        broker = os.environ.get('BLACKWHALE_SETUP_APPROVAL_DIR')
        directory = Path(broker) if broker else self.directory
        request = directory/('audio-admin-'+uuid.uuid4().hex+'.json')
        response = request.with_suffix('.result.json')
        try:
            temporary = request.with_suffix('.pending')
            temporary.write_text(json.dumps(items, ensure_ascii=False), encoding='utf-8')
            temporary.replace(request)
            if broker:
                # The original-user installer forwards this bounded name request
                # to the worker approved BEFORE extraction. Never re-prompt here.
                deadline = time.monotonic() + 90
                while not response.exists():
                    if time.monotonic() >= deadline:
                        raise RuntimeError('Approved setup worker did not return an audio result within 90 seconds')
                    time.sleep(0.05)
                code = 0
            else:
                code = run_elevated(sys.executable, ['-B', str(Path(__file__).resolve()), str(request)])
            report = json.loads(response.read_text(encoding='utf-8')) if response.exists() else {}
            if code or report.get('status') != 'ok':
                raise RuntimeError(report.get('error', 'Administrator audio setup did not return a result (exit code %s)' % code))
        except Exception as exc:
            if not isinstance(exc, PermissionError):
                (self.directory / ('audio-failure-' + uuid.uuid4().hex + '.json')).write_text(
                    json.dumps({'status':'error', 'error':str(exc), 'traceback':traceback.format_exc()}, ensure_ascii=False), encoding='utf-8')
            raise
        finally:
            request.unlink(missing_ok=True)
            response.unlink(missing_ok=True)


def main():
    request = Path(sys.argv[1]).resolve()
    if request.suffix != '.json' or not request.name.startswith('audio-admin-'):
        raise ValueError('Invalid request file')
    try:
        import windows_audio_endpoints as api
        rename_transaction(api, json.loads(request.read_text(encoding='utf-8')))
        result, code = {'status':'ok'}, 0
    except Exception as exc:
        result, code = {'status':'error', 'error':str(exc), 'traceback':traceback.format_exc()}, 1
    request.with_suffix('.result.json').write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
    return code


if __name__ == '__main__':
    raise SystemExit(main())

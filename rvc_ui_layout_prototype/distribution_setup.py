"""One-time completion after installing the optional virtual audio driver."""
import json
from pathlib import Path
import subprocess
import sys
from tools.audio_setup_errors import report_message, error_report


def display_error(report, path):
    import ui_i18n
    return report_message(report, ui_i18n.language, path)


def finish_pending_audio(root, data_dir):
    root, data_dir = Path(root), Path(data_dir)
    marker = data_dir / 'audio-setup-pending'
    legacy = not marker.is_file()
    if legacy:
        marker = root / 'audio-setup-pending'
    if not marker.is_file():
        return None
    report = data_dir / 'logs' / 'audio-setup.json'
    report.parent.mkdir(parents=True, exist_ok=True)
    helper = root / 'tools' / 'cable_setup.py'
    defaults = (root if legacy else data_dir) / 'audio-defaults-before-install.json'
    try:
        # Startup never renames global devices or prompts for elevation. Inspect once.
        for action, extra in ([('restore-defaults', ['--defaults', str(defaults)])] if defaults.is_file() else []) + [('verify', [])]:
            process = subprocess.run([sys.executable, '-B', str(helper), action, '--report', str(report)] + extra,
                                     timeout=45, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if process.returncode != 0:
                try:
                    return display_error(json.loads(report.read_text(encoding='utf-8-sig')), report)
                except (OSError, ValueError):
                    return display_error({}, report)
        defaults.unlink(missing_ok=True)
        return None
    except (OSError, subprocess.TimeoutExpired) as error:
        details = error_report(error)
        if isinstance(error, subprocess.TimeoutExpired):
            details['error_code'] = 'timeout'
        try:
            report.write_text(json.dumps(details, ensure_ascii=False, indent=2), encoding='utf-8')
        except OSError:
            import logging
            logging.getLogger(__name__).exception('Could not write audio setup failure report')
        return display_error(details, report)
    finally:
        # Do not trap the user in a launch/reinstall warning loop.
        try:
            marker.unlink(missing_ok=True)
        except OSError:
            # Legacy shared installations may have a read-only marker.
            pass

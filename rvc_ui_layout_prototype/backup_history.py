"""App-managed snapshots, without an index file or automatic deletion."""
from datetime import datetime, timezone
import json
from pathlib import Path
import uuid
import os

LIMIT = 10 * 1024 * 1024


def read_document(path):
    with Path(path).open('rb') as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError('バックアップが大きすぎます。')
    try:
        return json.loads(raw.decode('utf-8-sig'))
    except (ValueError, RecursionError) as exc:
        raise ValueError('バックアップの形式または値が正しくありません。') from exc


def create_snapshot(directory, document, reason, writer):
    directory = Path(directory)
    now = datetime.now(timezone.utc)
    identifier = now.strftime('%Y%m%dT%H%M%S%fZ-') + uuid.uuid4().hex[:8] + '.json'
    value = dict(document, history=dict(created_at=now.isoformat(), reason=reason))
    path = directory / identifier
    writer(path, value)
    return identifier


def snapshot_path(directory, identifier):
    directory = Path(directory).resolve()
    if not isinstance(identifier, str) or Path(identifier).name != identifier or not identifier.endswith('.json'):
        raise ValueError('バックアップを選択してください。')
    path = (directory / identifier).resolve()
    if path.parent != directory:
        raise ValueError('バックアップを選択してください。')
    return path


def list_snapshots(directory):
    records = []
    for path in Path(directory).glob('*.json'):
        try:
            document = read_document(snapshot_path(directory, path.name))
            if document.get('format') != 'blackwhale-client-backup' or document.get('version') != 1:
                continue
            metadata = document['history']
            stamp = datetime.fromisoformat(metadata['created_at']).astimezone()
            records.append(dict(id=path.name, timestamp=stamp, reason=str(metadata.get('reason', '')),
                                title=metadata.get('title', '') if isinstance(metadata.get('title', ''), str) else '',
                                memo=metadata.get('memo', '') if isinstance(metadata.get('memo', ''), str) else '',
                                models=len(document.get('presets', []))))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            # A broken record never hides healthy snapshots or gets deleted.
            continue
    return sorted(records, key=lambda item: item['timestamp'], reverse=True)


def update_title(directory, identifier, title, writer):
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 120 or '\n' in title or '\r' in title:
        raise ValueError('タイトルは1～120文字の1行で入力してください。')
    path = snapshot_path(directory, identifier)
    document = read_document(path)
    if document.get('format') != 'blackwhale-client-backup' or not isinstance(document.get('history'), dict):
        raise ValueError('バックアップの形式または値が正しくありません。')
    document['history']['title'] = title.strip()
    writer(path, document)


def update_memo(directory, identifier, memo, writer):
    if not isinstance(memo, str) or len(memo) > 2000:
        raise ValueError('メモは2000文字以内で入力してください。')
    path = snapshot_path(directory, identifier)
    document = read_document(path)
    if document.get('format') != 'blackwhale-client-backup' or not isinstance(document.get('history'), dict):
        raise ValueError('バックアップの形式または値が正しくありません。')
    document['history']['memo'] = memo.strip()
    writer(path, document)


def delete_snapshot(directory, identifier):
    """Remove from timeline, retaining a recoverable copy outside the scan."""
    path = snapshot_path(directory, identifier)
    read_document(path)  # Never move a directory or unreadable target.
    trash = Path(directory).resolve() / 'deleted'
    trash.mkdir(exist_ok=True)
    if trash.resolve().parent != Path(directory).resolve():
        raise ValueError('バックアップを選択してください。')
    destination = trash / (path.stem + '-' + uuid.uuid4().hex[:8] + '.json')
    os.replace(path, destination)
    return destination

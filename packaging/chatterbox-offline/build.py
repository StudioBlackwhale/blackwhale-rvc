"""Build the Blackwhale offline Chatterbox wheel from the pinned upstream checkout."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
VERSION = '0.1.7+blackwhale.cu132.py314.offline2'
TOKENIZER = 'src/chatterbox/models/tokenizers/tokenizer.py'
TOOLS = {'setuptools-80.10.2-py3-none-any.whl': '95b30ddfb717250edb492926c92b5221f7ef3fbcc2b07579bcd4a27da21d0173',
         'wheel-0.45.1-py3-none-any.whl': '708e7481cc80179af0e556bbf0cc00b8444c7321e2700b8d8580231d13017248'}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def transform(src):
    start = src.index('    def __init__(', src.index('class ChineseCangjieConverter:'))
    end = src.index('    def _cangjie_encode', start)
    zh = (HERE/'offline-converter.txt').read_text('utf8').rstrip()
    src = src[:start] + zh + '\n\n' + src[end:]
    start = src.index('# Global instances for optional dependencies')
    end = src.index('def add_hebrew_diacritics', start)
    jp = (HERE/'japanese.py.txt').read_text('utf8').rstrip()
    return src[:start] + jp + '\n\n\n' + src[end:]


def project(src):
    edits = [
        ('version = "0.1.7"', f'version = "{VERSION}"'),
        ('requires-python = ">=3.10"', 'requires-python = "==3.14.*"'),
        ('"s3tokenizer",', '"s3tokenizer==0.3.0+blackwhale.inference",'),
        ('"safetensors==0.5.3"', '"safetensors==0.8.0"'),
        ('"resemble-perth @ git+https://github.com/resemble-ai/Perth.git@master"', '"resemble-perth==1.1.0"'),
        ('    "gradio==6.8.0",\n', ''),
        ('"pykakasi==2.3.0"', '"sudachipy==0.7.0",\n    "sudachidict-core==20261015"'),
        ('[project.urls]', '[project.optional-dependencies]\ndemo = ["gradio==6.8.0"]\n\n[project.urls]'),
        ('"setuptools>=61.0"', '"setuptools==80.10.2", "wheel==0.45.1"')]
    for a,b in edits:
        if src.count(a) != 1:
            raise ValueError(a)
        src = src.replace(a,b)
    return src


def main():
    ap = argparse.ArgumentParser()
    for arg in ('checkout','tools','uv','output'):
        ap.add_argument(arg, type=Path)
    args = ap.parse_args()
    for name, digest in TOOLS.items():
        if sha((args.tools/name).read_bytes()) != digest:
            raise ValueError(name)
    source = json.loads((HERE/'chatterbox-git.json').read_text('utf8'))['files']
    env = dict(os.environ, UV_PYTHON_DOWNLOADS='never', SOURCE_DATE_EPOCH='1782864000', PYTHONHASHSEED='0')
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()/'source'
        for name,h in source.items():
            path = (root/name).resolve()
            if not path.is_relative_to(root):
                raise ValueError(name)
            raw = (args.checkout/name).read_bytes()
            lf = raw.replace(b'\r\n', b'\n')
            crlf = lf.replace(b'\n',b'\r\n')
            raw = next((data for data in (raw,lf,crlf) if sha(data)==h),None)
            if raw is None:
                raise ValueError(name)
            if name == TOKENIZER:
                raw = transform(lf.decode('utf8')).replace('\n','\r\n').encode('utf8')
            elif name == 'pyproject.toml':
                raw = project(lf.decode('utf8')).encode('utf8')
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(raw)
        out = Path(tmp)/'dist'
        subprocess.run([str(args.uv),'build','--no-config','--offline','--no-index','--find-links',
                        str(args.tools),'--wheel','--python',sys.executable,'--out-dir',str(out),str(root)],
                       env=env, check=True)
        wheel = out/f'chatterbox_tts-{VERSION}-py3-none-any.whl'
        with zipfile.ZipFile(wheel) as z:
            if z.testzip():
                raise ValueError('bad archive')
            modules = {p for p in z.namelist() if p.endswith('.py')}
            if modules != {p[4:] for p in source if p.startswith('src/') and p.endswith('.py')}:
                raise ValueError('module list')
            for name in modules:
                if z.read(name) != (root/'src'/name).read_bytes():
                    raise ValueError(name)
            meta = z.read(next(p for p in z.namelist() if p.endswith('/METADATA'))).decode()
            for dep in ['sudachidict-core==20261015','sudachipy==0.7.0']:
                if 'Requires-Dist: '+dep not in meta:
                    raise ValueError(dep)
            if 'pykakasi' in meta.lower() or b'kakasi' in z.read(TOKENIZER[4:]):
                raise ValueError('unexpected legacy dependency')
        dest = args.output.resolve()/wheel.name
        args.output.mkdir(exist_ok=True,parents=True)
        if dest.exists() and dest.read_bytes()!=wheel.read_bytes():
            raise ValueError('different build exists')
        if not dest.exists():
            dest.write_bytes(wheel.read_bytes())
        print('Built',dest.name,sha(dest.read_bytes()),len(modules),'modules')


if __name__ == '__main__':
    main()

"""Build the Blackwhale PyAV 17.0.1 wheel against local LGPL FFmpeg 8.0.1 DLLs.

This is a packaging operation. It does not load the original wheel or execute DLLs.
Run smoke.py with the intended Windows runtime to check actual DLL selection.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import tarfile
import zipfile

BASE = Path(__file__).resolve().parent
VERSION = '17.0.1+blackwhale.lgpl1'
OLD = 'av-17.0.1.dist-info'
DIST = f'av-{VERSION}.dist-info'
WHEEL = f'av-{VERSION}-cp311-abi3-win_amd64.whl'
PYAV_SHA = '9af524e8632a54032e361d6b88895bd3e7c6212ca560de60f5ccc525323c764c'
FFMPEG_SHA = '05ee0b03119b45c0bdb4df654b96802e909e0a752f72e4fe3794f487229e5a41'
FFMPEG = {'avcodec-62.dll', 'avformat-62.dll', 'avutil-60.dll', 'avdevice-62.dll',
          'avfilter-11.dll', 'swresample-6.dll', 'swscale-9.dll'}
FORBIDDEN = re.compile(r'(?:x264|x265|openh264|fdk[-_]?aac|libxvid|libvidstab)', re.I)
API_DLL = re.compile(r'(?:api|ext)-ms-win-[a-z0-9-]+\.dll')
SYSTEM_DLLS = set("""
advapi32.dll avicap32.dll avrt.dll bcrypt.dll cabinet.dll cfgmgr32.dll
combase.dll comctl32.dll comdlg32.dll crypt32.dll d2d1.dll d3d11.dll
d3d12.dll d3d9.dll dcomp.dll dbghelp.dll dnsapi.dll dsound.dll dwmapi.dll
dwrite.dll dxgi.dll dxva2.dll gdi32.dll imm32.dll iphlpapi.dll kernel32.dll
kernelbase.dll mfcaptureengine.dll mf.dll mfplat.dll mfreadwrite.dll mfuuid.dll
mpr.dll msacm32.dll msvcrt.dll ncrypt.dll netapi32.dll normaliz.dll ntdll.dll
ole32.dll oleaut32.dll opengl32.dll powrprof.dll propsys.dll psapi.dll
rpcrt4.dll secur32.dll setupapi.dll shell32.dll shlwapi.dll strmiids.dll
ucrtbase.dll user32.dll userenv.dll uuid.dll version.dll vfw32.dll winhttp.dll
wininet.dll winmm.dll winspool.drv ws2_32.dll wtsapi32.dll
""".split())


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(data):
    encoded = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode('ascii')
    return 'sha256=' + encoded.rstrip('=')


def info(data):
    return {'size': len(data), 'sha256': sha(data)}


def pe_image(data, label, exports=False):
    pe = pefile.PE(data=data, fast_load=True)
    require(pe.FILE_HEADER.Machine == 0x8664 and pe.OPTIONAL_HEADER.Magic == 0x20b,
            f'{label} must be a Windows x86-64 image')
    pe.parse_data_directories([0, 1, 13] if exports else [1, 13])
    return pe


def imports(pe):
    for directory in ('DIRECTORY_ENTRY_IMPORT', 'DIRECTORY_ENTRY_DELAY_IMPORT'):
        for edge in getattr(pe, directory, ()):
            yield edge.dll.decode('ascii').lower(), edge


def dependencies(pe):
    result = {}
    for name, edge in imports(pe):
        required = result.setdefault(name, set())
        required.update(i.name.decode('ascii') if i.name else '#' + str(i.ordinal)
                        for i in edge.imports)
    return result


def system(name):
    return name in SYSTEM_DLLS or API_DLL.fullmatch(name)


def relink(data, name):
    """Shorten only the import descriptor's DLL name. No instructions are changed."""
    pe = pe_image(data, name)
    require(not pe.OPTIONAL_HEADER.DATA_DIRECTORY[4].Size, f'{name} has a PE signature')
    require(not pe.OPTIONAL_HEADER.CheckSum, f'{name} has a PE checksum')
    require(not hasattr(pe, 'DIRECTORY_ENTRY_DELAY_IMPORT'), f'{name} has delay imports')
    changed = bytearray(data)
    edits = {}
    for source, edge in imports(pe):
        if system(source) or source in {'vcruntime140.dll', 'python3.dll'}:
            continue
        match = re.fullmatch(r'([a-z0-9]+-[0-9]+)-[0-9a-f]{32}\.dll', source)
        target = match.group(1) + '.dll' if match else ''
        require(target in FFMPEG, f'{name} unexpected dependency {source}')
        pos = pe.get_offset_from_rva(edge.struct.Name)
        width = len(edge.dll) + 1
        require(bytes(changed[pos:pos + width]) == edge.dll + b'\0',
                f'{name} mismatched import name {source}')
        changed[pos:pos + width] = target.encode('ascii').ljust(width, b'\0')
        edits[source] = target
    result = bytes(changed)
    expected = {edits.get(lib, lib): syms for lib, syms in dependencies(pe).items()}
    require(dependencies(pe_image(result, name)) == expected, f'{name} import check failed')
    require(len(result) == len(data), f'{name} size changed')
    return result, edits, expected


def bundle(directories, bindings):
    """Copy only transitive PE imports from explicit directories. Never search PATH."""
    entries, graph, exports, pending = {}, {}, {}, sorted(FFMPEG)
    imports_by_module = dict(bindings)
    while pending:
        name = pending.pop()
        if name in graph:
            continue
        require(re.fullmatch(r'[a-z0-9_.+\-]+\.dll', name) and not FORBIDDEN.search(name),
                f'Dependency not allowed: {name}')
        candidates = [p / name for p in directories if (p / name).is_file()]
        require(candidates, f'Missing {name} in supplied bin directories')
        data = candidates[0].read_bytes()
        require(all(p.read_bytes() == data for p in candidates[1:]), f'Conflicting {name}')
        pe = pe_image(data, name, exports=True)
        require(hasattr(pe, 'DIRECTORY_ENTRY_EXPORT'), f'{name} exports missing')
        provided = set()
        for sym in pe.DIRECTORY_ENTRY_EXPORT.symbols:
            if sym.name:
                provided.add(sym.name.decode('ascii'))
            provided.add('#' + str(sym.ordinal))
            require(not sym.forwarder, f'Inspect forwarded exports of {name}')
        exports[name] = provided
        edges = dependencies(pe)
        links = sorted(n for n in edges if not system(n))
        graph[name] = {'imports': links, **info(data)}
        imports_by_module[name] = edges
        pending.extend(links)
        if name in FFMPEG:
            require(b'--enable-version3' in data and b'LGPL version 3' in data,
                    f'{name} does not indicate LGPL version 3')
            for flag in (b'--enable-gpl', b'--enable-nonfree', b'--enable-libx264',
                         b'--enable-libx265', b'--enable-libopenh264'):
                require(flag not in data, f'{name} forbidden build flag {flag!r}')
        entries['av.libs/' + name] = data
    for parent, needed in imports_by_module.items():
        for lib, symbols in needed.items():
            if lib in exports:
                missing = symbols - exports[lib]
                require(not missing, f'{parent} -> {lib}: missing {sorted(missing)}')
    return entries, graph


def ffmpeg_licenses(source):
    require(sha(source.read_bytes()) == FFMPEG_SHA, 'Unexpected FFmpeg source archive')
    with tarfile.open(source, 'r:xz') as archive:
        return {name: archive.extractfile('ffmpeg-8.0.1/' + name).read()
                for name in ('COPYING.LGPLv3', 'COPYING.GPLv3', 'LICENSE.md')}


def add_metadata(data, extra):
    require(data.count(b'Version: 17.0.1\r\n') == 1, 'Unexpected PyAV METADATA')
    data = data.replace(b'Version: 17.0.1\r\n', ('Version: ' + VERSION + '\r\n').encode())
    expression = b'License-Expression: BSD-3-Clause\r\n'
    require(expression in data, 'PyAV upstream license changed')
    data = data.replace(expression, b'License: PyAV BSD-3-Clause, FFmpeg LGPL-3.0-or-later, '
                        b'additional dependencies as described in the distribution notices\r\n')
    fields = ''.join('License-File: ffmpeg/' + name + '\r\n' for name in sorted(extra))
    return data.replace(b'Dynamic: license-file', fields.encode() + b'Dynamic: license-file')


def record(files):
    rows = io.StringIO(newline='')
    writer = csv.writer(rows, lineterminator='\n')
    for name, value in sorted(files.items()):
        writer.writerow((name, digest(value), len(value)))
    writer.writerow((DIST + '/RECORD', '', ''))
    return rows.getvalue().encode()


def write_wheel(path, files):
    files[DIST + '/RECORD'] = record(files)
    with zipfile.ZipFile(path, 'x') as z:
        for name in sorted(files, key=lambda n: (n.startswith(DIST + '/'), n)):
            entry = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            z.writestr(entry, files[name], compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(path, 'r') as z:
        require(len(z.namelist()) == len(files) and not z.testzip(), 'Corrupt wheel')
        for name, value in files.items():
            require(z.read(name) == value, f'{name}: packaging verification failed')


def build(args):
    wheel = args.original
    require(sha(wheel.read_bytes()) == PYAV_SHA, 'Unexpected PyAV 17.0.1 input wheel')
    licenses = ffmpeg_licenses(args.ffmpeg_source)
    licenses['README.txt'] = (
        'This distribution uses FFmpeg 8.0.1 under the LGPL version 3 or later.\n'
        'FFmpeg is a trademark of Fabrice Bellard, originator of the FFmpeg project.\n'
        'The PyAV bindings retain their upstream BSD-3-Clause license. Their Windows '
        'import descriptors reference the shared FFmpeg libraries in av.libs/.\n'
        'You may replace these files with compatible shared libraries and debug such '
        'modifications. See the application distribution notices for third-party terms '
        'and access to corresponding source and build materials.\n'
        'Upstream FFmpeg source: https://ffmpeg.org/releases/ffmpeg-8.0.1.tar.xz\n'
        'Upstream PyAV: https://github.com/PyAV-Org/PyAV/tree/v17.0.1\n'
    ).encode()
    files, edits, bindings = {}, {}, {}
    with zipfile.ZipFile(wheel) as z:
        for member in z.infolist():
            old = member.filename
            if member.is_dir() or old.startswith('av.libs/'):
                continue
            require(old.startswith(('av/', OLD + '/')), f'Unexpected wheel file {old}')
            if old in {OLD + '/RECORD', OLD + '/DELVEWHEEL'}:
                continue
            new = old.replace(OLD + '/', DIST + '/')
            data = z.read(member)
            if old.endswith('.pyd'):
                data, changes, needs = relink(data, old)
                if changes:
                    edits[old] = changes
                bindings[old] = needs
            if old == 'av/about.py':
                data = f'__version__ = "{VERSION}"\r\n'.encode()
            if new == DIST + '/METADATA':
                data = add_metadata(data, licenses)
            if new == DIST + '/WHEEL':
                data = data.replace(b'Generator: setuptools (82.0.1)', b'Generator: Blackwhale PyAV repack 1')
            files[new] = data
    require(len(bindings) == 50, 'Unexpected extension count')
    require({n for changes in edits.values() for n in changes.values()} == FFMPEG,
            'Missing expected PyAV imports')
    dlls, graph = bundle([args.bin, *args.dll_dir], bindings)
    files.update(dlls)
    for name, data in licenses.items():
        files[DIST + '/licenses/ffmpeg/' + name] = data
    details = {'version': VERSION, 'upstream_wheel': PYAV_SHA, 'ffmpeg_source': FFMPEG_SHA,
               'extension_count': len(bindings), 'extension_changes': edits, 'libraries': graph}
    files[DIST + '/BLACKWHALE.json'] = json.dumps(details, indent=2, sort_keys=True).encode()
    args.out.mkdir(exist_ok=True, parents=True)
    report = args.out / 'wheel.json'
    require(not report.exists(), 'Choose an unused output folder')
    dest = args.out / WHEEL
    write_wheel(dest, files)
    result = {'wheel': WHEEL, **info(dest.read_bytes()), 'file_count': len(files),
              'installed_bytes': sum(map(len, files.values())), **details}
    with report.open('x', encoding='utf-8') as fp:
        json.dump(result, fp, ensure_ascii=False, indent=2, sort_keys=True)
    print(f'{dest.name}  sha256:{result["sha256"]}')
    print(f'{len(graph)} DLLs and {len(edits)} of {len(bindings)} extension imports updated.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--original', type=Path, required=True, help='Official PyAV 17.0.1 cp311-abi3 Windows x64 wheel')
    parser.add_argument('--bin', type=Path, required=True, help='Directory containing the shared FFmpeg libraries')
    parser.add_argument('--dll-dir', type=Path, action='append', default=[], help='Explicit additional dependency directory')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--tools', type=Path, help='Isolated site-packages containing pefile')
    parser.add_argument('--ffmpeg-source', type=Path, default=BASE.parent / 'ffmpeg/upstream/ffmpeg-8.0.1.tar.xz')
    args = parser.parse_args()
    if args.tools:
        sys.path.insert(0, str(args.tools.resolve(strict=True)))
    import pefile
    require(pefile.__version__ == '2024.8.26', 'Use pefile 2024.8.26')
    build(args)

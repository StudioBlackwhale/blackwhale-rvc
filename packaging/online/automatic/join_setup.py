"""Join matching, producer-approved Blackwhale 4.0 online wrappers. No network."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess

HERE = Path(__file__).resolve().parent
SITE = 'runtime/lib/site-packages/'
BIN = 'Blackwhale-RVCv2-Client-4.0-Setup-1.bin'
VARIANTS = ('cpu', 'cuda')
SHARED = ('vendor.sha256', 'vendor-files.json', 'character.png', 'character-sad.png',
          'audio_setup_messages.json', 'app.ico')
SELECTED = ('download.json', 'slice.sha256', 'engine.sha256', 'license.txt', 'image')
SHA = re.compile(r'[a-f0-9]{64}')
TAG = re.compile(r'v?[0-9]+(?:\.[0-9]+){1,3}(?:-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?')


def check(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def local(path):
    info = path.lstat()
    check(stat.S_ISREG(info.st_mode) and not (
        getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
          f'Expected a regular file: {path}')
    return path


def inventory(rows, variant, sdk):
    """Identify each staged runtime from its existing release manifest."""
    index = {}
    for row in rows:
        k, h, size = row['path'].casefold(), row['sha256'].lower(), row['size']
        check(k and not set(k.split('/')).intersection(('', '.', '..')) and '\\' not in k
              and ':' not in k and k not in index and type(size) is int and size >= 0
              and SHA.fullmatch(h), f'Invalid or duplicate path: {k}')
        index[k] = (size, h)
    versions = {k for k in index if re.fullmatch(re.escape(SITE) + r'torch-[^/]+\.dist-info/metadata', k)}
    suffix = 'cu132' if variant == 'cuda' else 'cpu'
    check(versions == {SITE + f'torch-2.15.0+{suffix}.dist-info/metadata'}
          and SITE+'torch/lib/torch_cpu.dll' in index, f'Wrong Torch package: {variant}')
    check(SITE+'torch/lib/torch_cuda.dll' in index if variant == 'cuda'
          else SITE+'torch/lib/torch_cuda.dll' not in index, 'Wrong CUDA runtime')
    entries = {item['name'].casefold(): (item['size'], item['sha256']) for item in sdk['files']}
    check(len(entries) >= 23 and 'cudart64_13.dll' in entries, 'Incomplete SDK inventory')
    if variant == 'cuda':
        for name, match in entries.items():
            check(index.get(sdk['path'].casefold()+name) == match, 'Incorrect NVIDIA file: '+name)
    else:
        known = {h for _, h in entries.values()}
        for name, (_, value) in index.items():
            leaf = name.rsplit('/', 1)[-1]
            check(value not in known and leaf not in entries and not (
                leaf.endswith('.dll') and leaf.startswith(('cudnn', 'cublas', 'cudart', 'cusolver',
                    'nvrtc', 'nvjitlink', 'nvperf', 'c10_cuda', 'torch_cuda',
                    'caffe2_nvrtc', 'nvcuda', 'cufft', 'curand', 'cusparse', 'cupti', 'nvtoolsext',
                    'nvtx', 'nvfatbin', 'nvjpeg', 'npp', 'cufile'))),
                  'NVIDIA runtime in CPU package: '+name)
    return index


def compare_pairs(first, second):
    # Permit differences in the Torch distribution, its launchers, signed PE
    # launchers (timestamps), and GPU-specific notices only.
    for name in set(first) | set(second):
        if first.get(name) == second.get(name):
            continue
        if name in ('blackwhalervc.exe', 'start.exe') and name in first and name in second:
            continue
        if name.startswith(('licenses/nvidia/', SITE+'torch/', SITE+'functorch/', SITE+'torchgen/',
                            SITE+'torch-2.15.0+cpu.dist-info/', SITE+'torch-2.15.0+cu132.dist-info/')):
            continue
        check(name in (SITE+'bin/torchrun.exe', SITE+'bin/torchfrtrace.exe',
                       'copyright-notice.txt', 'docs/install-notice.txt', 'docs/readme-ko.txt'),
              'Application or model mismatch: '+name)


def verify_engine(path, engine_hash):
    # Match the original SetupWizard footer checks, including Authenticode alignment.
    data = path.read_bytes()
    check(data[:2] == b'MZ' and len(data) >= 4096, 'Invalid wrapper')
    pe, = struct.unpack_from('<I', data, 60)
    check(data[pe:pe+4] == b'PE\0\0' and data[pe+24:pe+26] == b'\x0b\x02', 'Expected PE32+')
    cert, count = struct.unpack_from('<II', data, pe+24+112+32)
    check((cert == count == 0) or (cert >= 256 and count >= 8 and cert+count == len(data)),
          'Invalid certificate boundary')
    end = cert or len(data)
    for padding in range(8):
        footer = end - padding - 64
        if data[footer:footer+16] != b'BWSETUP-PAYLOAD1' or any(data[footer+64:end]):
            continue
        offset, length, expected = struct.unpack_from('<QQ32s', data, footer+16)
        check(offset >= 4096 and length >= 10000 and offset+length == footer
              and expected.hex() == engine_hash == hashlib.sha256(data[offset:footer]).hexdigest(),
              'Embedded engine mismatch')
        return
    raise ValueError('Missing engine footer')


def verify_catalog(catalog, folder, repository, expected_size, expected_hash):
    check(catalog['version'] == 1 and len(catalog['packages']) == 1, 'Invalid online catalog')
    group, = catalog['packages']
    item, = group['files']
    check(group['id'] == 'setup' and item['path'] == BIN and not item.get('extract')
          and item['size'] == expected_size and item['sha256'] == expected_hash
          and 0 < len(item['parts']) <= 999, 'Catalog does not match installed slice')
    total = 0
    full = hashlib.sha256()
    tags = set()
    for i, part in enumerate(item['parts'], 1):
        h = part['sha256']
        check(SHA.fullmatch(h) and 0 < part['size'] <= 2**30, 'Invalid part')
        name = f'bw-0001-{i:04}-{h}.part'
        head = f'https://github.com/{repository}/releases/download/'
        url = part['url']
        tag = url.removeprefix(head).removesuffix('/'+name)
        check(url == head+tag+'/'+name and TAG.fullmatch(tag) and len(tag) <= 64,
              'Unexpected download origin')
        tags.add(tag)
        source = local(folder/name)
        check(source.stat().st_size == part['size'], 'Unexpected part size')
        sub = hashlib.sha256()
        with source.open('rb') as stream:
            while block := stream.read(2**20):
                sub.update(block)
                full.update(block)
                total += len(block)
        check(sub.hexdigest() == h, 'Offline asset does not match catalog')
    check(len(tags) == 1 and total == expected_size and full.hexdigest() == expected_hash,
          'Parts do not reconstruct the approved slice')
    return tags.pop()


def inspect_payload(out, index, media, repository):
    def read(key):
        return (out/key).read_text('ascii').strip()

    check(read('version') == '4.0.0.0', 'Wrong product version')
    pay, needed, size = (int(read(k)) for k in ('PayloadBytes', 'RequiredBytes', 'SliceBytes'))
    check(pay == sum(n for n, _ in index.values()) and 0 < size <= 1 << 40 and pay > 0,
          'Stage size differs from approved wrapper')
    check(needed == ((pay+max(2**30, (pay+9)//10)+99999999)//100000000)*100000000,
          'Unexpected required space')
    check(read('RequiredGB') == f'{needed/1e9:.1f}'
          and read('TempGB') == f'{((size+219999999)//100000000)/10:.1f}', 'Invalid space data')
    for n in ('engine.sha256', 'slice.sha256', 'vendor.sha256'):
        check(SHA.fullmatch(read(n).lower()), 'Invalid digest')
    check(index['vendor/vb-cable/vbcable_setup_x64.exe'][1] == read('vendor.sha256').lower(),
          'VB-CABLE package mismatch')
    check(index['copyright-notice.txt'][1] == digest(out/'license.txt'), 'Notice mismatch')
    verify_engine(out/'image', read('engine.sha256').lower())
    part_hash = read('slice.sha256').lower()
    tag = verify_catalog(json.loads((out/'download.json').read_bytes()), media, repository, size, part_hash)
    return dict(PayloadBytes=pay, RequiredBytes=needed, SliceBytes=size,
                RequiredGB=read('RequiredGB'), TempGB=read('TempGB'),
                SliceHash=part_hash.upper(), ImageHash=digest(out/'image').upper()), tag


def customize(package, folder):
    """Build against the existing wizard. Refuse unknown or ambiguous integration points."""
    def replace(old, new):
        nonlocal src
        check(src.count(old) == 1, f'Expected exactly one hook in {name}: {old}')
        src = src.replace(old, new)

    for name, keys in [('SetupWizard.cs', ('slice.sha256', 'engine.sha256', 'license.txt')),
                       ('SetupAdmin.cs', ()), ('OnlineSetup.cs', ('slice.sha256',)),
                       ('online/Catalog.cs', ('download.json',))]:
        src = (package/name).read_text('utf-8-sig')
        for k in keys:
            replace(f'Assembly.GetExecutingAssembly().GetManifestResourceStream("{k}")',
                    f'global::SetupPayloadInfo.Resource("{k}")')
        if name == 'OnlineSetup.cs':
            replace('try {plan=ReadCatalog();}',
                    'try {SetupPayloadInfo.CheckDevice();plan=ReadCatalog();}')
        if name == 'SetupWizard.cs':
            replace('const long RequiredSpace=SetupPayloadInfo.RequiredBytes;',
                    'static readonly long RequiredSpace=SetupPayloadInfo.RequiredBytes;')
            replace('using(var source=File.OpenRead(executable))using(var reader=new BinaryReader(source))',
                    'using(var source=SetupPayloadInfo.OpenWrapper())using(var reader=new BinaryReader(source))')
            replace('if(adminReader.ReadString()!=token)',
                    'if(adminReader.ReadString()!=SetupPayloadInfo.Handshake(token))')
        if name == 'SetupAdmin.cs':
            replace('writer.Write(args[3]);writer.Flush();',
                    'writer.Write(SetupPayloadInfo.Handshake(args[3]));writer.Flush();')
        (folder/Path(name).name).write_text(src, encoding='utf-8')


def compiler():
    return Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'


def compile_flags(package, folder, facts):
    customize(package, folder)
    lines = []
    for variant in VARIANTS:
        lines.append('internal static class '+variant.title()+'Payload {')
        for k in ('SliceBytes', 'RequiredBytes', 'PayloadBytes'):
            value = facts[variant][k]
            check(type(value) is int and 0 < value < (1 << 60), 'Invalid size')
            lines.append(f'    internal const long {k} = {value}L;')
        for k in ('TempGB', 'RequiredGB', 'ImageHash', 'SliceHash'):
            value = facts[variant][k]
            pattern = r'[A-F0-9]{64}' if k.endswith('Hash') else r'[0-9]+\.[0-9]'
            check(re.fullmatch(pattern, value), 'Invalid literal')
            lines.append(f'    internal const string {k} = "{value}";')
        lines.append('}')
    check(facts['cpu']['SliceHash'] != facts['cuda']['SliceHash'], 'Duplicate payload')
    (folder/'Facts.cs').write_text('\n'.join(lines)+'\n', encoding='ascii')
    flags = ['/nologo', '/codepage:65001', '/platform:x64', '/optimize+',
             '/define:ONLINE_SETUP', '/define:SINGLE_SLICE', '/define:AUTO_UPGRADE',
             '/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll',
             '/reference:System.Core.dll', '/reference:System.Web.Extensions.dll',
             '/reference:System.IO.Compression.dll']
    for n in SHARED:
        check((folder/'cpu'/n).read_bytes() == (folder/'cuda'/n).read_bytes(), 'Resource mismatch: '+n)
        flags.append(f'/resource:{folder/"cpu"/n},{n}')
    for variant in VARIANTS:
        flags.extend(f'/resource:{folder/variant/n},{variant}.{n}' for n in SELECTED)
    flags.extend(str(folder/n) for n in ('SetupWizard.cs','SetupAdmin.cs','OnlineSetup.cs',
                                         'Catalog.cs','Facts.cs'))
    flags.extend(str(package/'online'/n) for n in ('Storage.cs','WebTransfer.cs','Runner.cs'))
    flags.append(str(HERE/'SetupDisplay.cs'))
    return flags


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for variant in VARIANTS:
        for key in ['wrapper', 'manifest', 'assets']:
            parser.add_argument('--'+variant+'-'+key, type=Path, required=True)
        parser.add_argument('--'+variant+'-sha256', required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--repo', required=True)
    args = parser.parse_args()
    check(re.fullmatch(r'[A-Za-z0-9-]+/[A-Za-z0-9_.-]+', args.repo) and '..' not in args.repo,
          'Invalid repository')
    root = HERE.parents[1]
    work = args.work.resolve()
    work.mkdir()
    check(',' not in str(work), 'Build directory must have no comma')
    os.environ['TEMP'] = os.environ['TMP'] = str(work)
    source = root.parent/'source' if (root.parent/'source').is_dir() else root.parent
    sdk = json.loads((source/'licenses/nvidia/components.json').read_bytes())
    inspect = work/'ReadFacts.exe'
    subprocess.run([compiler(), '/nologo', '/platform:x64', '/codepage:65001',
                    f'/out:{inspect}', HERE/'ReadFacts.cs'], check=True)
    manifests, facts, records = {}, {}, {}
    for v in VARIANTS:
        out = work/v
        out.mkdir()
        image = local(getattr(args, v+'_wrapper'))
        check(0 < image.stat().st_size <= 128 * 1024**2, 'Invalid wrapper size')
        shutil.copyfile(image, out/'image')
        check(digest(out/'image') == getattr(args, v+'_sha256').lower(), 'Input wrapper changed')
        subprocess.run([inspect, out/'image', out], check=True)
        data = local(getattr(args, v+'_manifest')).read_bytes()
        check((out/'pair-mode.txt').read_text('ascii') == 'upgrade-4.0',
              'Both inputs must support upgrades')
        check((out/'payload-manifest.sha256').read_text('ascii') == hashlib.sha256(data).hexdigest().upper(),
              'Stage manifest is not the manifest bound to this installer')
        manifests[v] = inventory(json.loads(data), v, sdk)
        facts[v], tag = inspect_payload(out, manifests[v], getattr(args, v+'_assets'), args.repo)
        records[v] = {'repo': args.repo, 'tag': tag, 'facts': facts[v],
                      'manifest_sha256': hashlib.sha256(data).hexdigest()}
    compare_pairs(manifests['cpu'], manifests['cuda'])
    flags = compile_flags(root, work, facts)
    exe = work/'Setup.exe'
    subprocess.run([compiler(), '/target:winexe', f'/out:{exe}', f'/win32icon:{work/"cpu/app.ico"}',
                    f'/win32manifest:{root/"launcher.manifest"}', *flags], check=True)
    (work/'pair.json').write_text(json.dumps(records, indent=2)+'\n', encoding='utf-8')


if __name__ == '__main__':
    main()

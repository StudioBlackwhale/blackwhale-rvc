"""Offline developer test. Compile a managed library with dummy resources only."""
from pathlib import Path
import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import tempfile
import struct

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('join_setup', HERE/'join_setup.py')
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)


def require_invalid(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise RuntimeError('Failed to reject invalid data')


def prepare(folder):
    inputs = {}
    for label in api.VARIANTS:
        sub = folder/label
        sub.mkdir()
        data = label.encode()
        sha = hashlib.sha256(data).hexdigest()
        name = f'bw-0001-0001-{sha}.part'
        repo = 'example/repo'
        part = dict(size=len(data), sha256=sha,
                    url=f'https://github.com/{repo}/releases/download/v4.0.0/{name}')
        item = dict(size=len(data), sha256=sha, path=api.BIN, parts=[part], extract=[])
        package = dict(id='setup', title='Setup', description='Test', files=[item])
        catalog = dict(version=1, title='Fixture', packages=[package])
        for n in api.SHARED:
            (sub/n).write_bytes(b'fixture')
        # Non-runnable synthetic input with a 10K text section and the same
        # footer boundaries the existing engine reader enforces.
        engine = data * 4096
        image = bytearray(4096)
        image[:2] = b'MZ'
        struct.pack_into('<I', image, 60, 128)
        image[128:132] = b'PE\0\0'
        image[152:154] = b'\x0b\x02'
        image.extend(engine)
        engine_hash = hashlib.sha256(engine)
        image.extend(b'BWSETUP-PAYLOAD1'+struct.pack('<QQ',4096,len(engine))+engine_hash.digest())
        (sub/'image').write_bytes(image)
        (sub/'engine.sha256').write_text(engine_hash.hexdigest().upper(), encoding='ascii')
        (sub/'license.txt').write_bytes(data)
        api.verify_engine(sub/'image', engine_hash.hexdigest())
        require_invalid(api.verify_engine, sub/'image', sha)
        (sub/name).write_bytes(data)
        (sub/'download.json').write_text(json.dumps(catalog), encoding='utf-8')
        (sub/'slice.sha256').write_text(sha.upper(), encoding='ascii')
        api.verify_catalog(catalog, sub, repo, len(data), sha)
        require_invalid(api.verify_catalog, catalog, sub, 'other/repo', len(data), sha)
        (sub/name).write_bytes(bytes(len(data)))
        require_invalid(api.verify_catalog, catalog, sub, repo, len(data), sha)
        inputs[label] = dict(SliceBytes=len(data), RequiredBytes=10000+len(data), PayloadBytes=1000,
                             TempGB='1.0', RequiredGB='2.0', ImageHash=api.digest(sub/'image').upper(), SliceHash=sha.upper())
    return inputs


def test_inventory(sdk):
    rows = []
    def add(name):
        rows.append(dict(path=api.SITE+name, size=1, sha256='a'*64))
    add('torch/lib/torch_cpu.dll')
    add('torch-2.15.0+cpu.dist-info/METADATA')
    cpu = api.inventory(rows, 'cpu', sdk)
    add('torch/lib/torch_cuda.dll')
    require_invalid(api.inventory, rows, 'cpu', sdk)
    rows.pop(1)
    add('torch-2.15.0+cu132.dist-info/METADATA')
    require_invalid(api.inventory, rows, 'cuda', sdk)
    rows.extend(dict(path=sdk['path']+r['name'], size=r['size'], sha256=r['sha256']) for r in sdk['files'])
    cuda = api.inventory(rows, 'cuda', sdk)
    api.compare_pairs(cpu, cuda)
    require_invalid(api.compare_pairs, {**cpu,'assets/hubert/a':(1, 'a')}, cuda)
    require_invalid(api.inventory, rows, 'cpu', sdk)
    require_invalid(api.inventory, rows+rows[:1], 'cuda', sdk)


def run(package, scratch):
    src = package.parent/'source' if (package.parent/'source').is_dir() else package.parent
    sdk = json.loads((src/'licenses/nvidia/components.json').read_bytes())
    test_inventory(sdk)
    tmp = Path(tempfile.mkdtemp(dir=scratch, prefix='fixture-'))
    os.environ['TEMP'] = os.environ['TMP'] = str(tmp)
    launcher = tmp/'Test.cs'
    launcher.write_text('using System.Reflection; internal static class Test {'
                        'static void Main(string[] a){Assembly.LoadFile(a[0]).GetType("SelectorCheck")'
                        '.GetMethod("Run").Invoke(null,null);}}', encoding='ascii')
    subprocess.run([api.compiler(),'/nologo','/platform:x64',f'/out:{tmp/"Test.exe"}',launcher],check=True)
    facts = prepare(tmp)
    flags = api.compile_flags(package, tmp, facts)
    require_invalid(api.compile_flags, package, tmp, {'cpu': facts['cpu'], 'cuda': facts['cpu']})
    # Confine media, cache and transfer tests to this synthetic package.
    setup=tmp/'OnlineSetup.cs'
    original=setup.read_text('utf8')
    for key,replacement in (
        ('string home=Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);','string home=OnlineTestPaths.Home;'),
        ('string basePath=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);','string basePath=OnlineTestPaths.Cache;'),
        ('return Path.Combine(basePath,"StudioBlackwhale","SetupCache",digest.Substring(0,24));','return OnlineTestPaths.Cache;'),
    ):
        if original.count(key)!=1:
            raise ValueError('Offline fixture hook changed')
        original=original.replace(key,replacement)
    setup.write_text(original,encoding='utf8')
    web=package/'online/WebTransfer.cs'
    code=web.read_text('utf-8-sig')
    marker='Uri uri = new Uri(part.url);'
    if code.count(marker)!=1:
        raise ValueError('Transfer hook changed')
    isolated=tmp/'WebTransfer.cs'
    isolated.write_text(code.replace(marker,'if (part != null) throw new InvalidOperationException("No network in offline test"); '+marker),encoding='utf8')
    flags[flags.index(str(web))]=str(isolated)
    # The original detector is tested first. Simulated IDs are confined to this
    # temporary test library and cannot be supplied at runtime.
    for mode in ('native','cpu','cuda'):
        output = tmp/(mode+'.dll')
        inputs = list(flags)
        if mode != 'native':
            source = (HERE/'SetupDisplay.cs').read_text('utf-8')
            key = 'internal static bool HasNvidia() {'
            substitute = key+' return '+('true' if mode=='cuda' else 'false')+'; }\n    static bool ProbeUnused() {'
            if source.count(key) != 1:
                raise ValueError('Detector hook changed')
            (tmp/'Simulated.cs').write_text(source.replace(key,substitute),encoding='utf-8')
            inputs[-1] = str(tmp/'Simulated.cs')
        subprocess.run([api.compiler(),'/target:library',f'/out:{output}',*inputs,HERE/'SelectorCheck.cs'],check=True)
        subprocess.run([tmp/'Test.exe', output],check=True)
    # Validate the signed-input reader on a data-only library, without a setup host.
    record = tmp/'record'
    record.mkdir()
    case = tmp/'cpu'
    (case/'payload-manifest.sha256').write_text('A'*64,encoding='ascii')
    (case/'pair-mode.txt').write_text('upgrade-4.0',encoding='ascii')
    (tmp/'Fixture.cs').write_text('[assembly: System.Reflection.AssemblyVersion("4.0.0.0")]\n'
                                  'internal static class SetupPayloadInfo { public const long PayloadBytes=300, '
                                  'SliceBytes=3,RequiredBytes=1100000000; public const string TempGB="0.2", '
                                  'RequiredGB="1.1"; }', encoding='ascii')
    keys=api.SHARED+api.SELECTED[:-1]+('payload-manifest.sha256','pair-mode.txt')
    subprocess.run([api.compiler(),'/nologo','/target:library','/platform:x64',f'/out:{tmp/"Fixture.dll"}',
                    *(f'/resource:{case/key},{key}' for key in keys),tmp/'Fixture.cs'],check=True)
    subprocess.run([api.compiler(),'/nologo','/platform:x64',f'/out:{tmp/"ReadFacts.exe"}',HERE/'ReadFacts.cs'],check=True)
    subprocess.run([tmp/'ReadFacts.exe', tmp/'Fixture.dll', record],check=True)
    for key in keys:
        if (case/key).read_bytes()!=(record/key).read_bytes():
            raise ValueError(f'Resource mismatch: {key}')
    print('PASS: setup source integration, simulated device routes, native probe, manifests and corruption tests.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scratch', type=Path)
    parser.add_argument('--package', type=Path, default=HERE.parents[1])
    args = parser.parse_args()
    run(args.package.resolve(), args.scratch.resolve())

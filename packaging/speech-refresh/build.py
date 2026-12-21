"""Offline build from two pinned wheels. Python 3.11+ standard library."""
from pathlib import Path
import base64,zipfile,json,hashlib,csv,io,sys,ast,itertools,random,os
HERE=Path(__file__).resolve().parent
IN=HERE/'inputs'
OUT=Path(sys.argv[1]) if len(sys.argv)>1 else HERE/'wheels'
OUT.mkdir(parents=True,exist_ok=True)
pairs=[("s3tokenizer","0.3.0+blackwhale.inference","0.3.0+blackwhale.inference2","18c0a671e438398365e8d33de41898fe96e4cfedf3dd76d82614395da4c2cb0c"),("chatterbox_tts","0.1.7+blackwhale.cu132.py314.offline2","0.1.7+blackwhale.cu132.py314.offline3","88808f55b15cda34d6f7d50e6b515e56d9fd72f766757dfb4a47c557cc7ee94d")]
def sha(b): return hashlib.sha256(b).hexdigest()
def digest(b):return 'sha256='+base64.urlsafe_b64encode(hashlib.sha256(b).digest()).decode().rstrip('=')
def check(w):
    rows=list(csv.reader(w.read(next(x for x in w.namelist() if x.endswith('.dist-info/RECORD'))).decode().splitlines()))
    assert len(rows)==len(w.namelist())==len(set(w.namelist()))
    assert {x[0] for x in rows}==set(w.namelist())
    for path,sig,size in rows:
        if not path.endswith('.dist-info/RECORD'):
            raw=w.read(path);assert sig==digest(raw) and len(raw)==int(size),path
def replaced(b,before,after):
    assert b.count(before)==1,before
    return b.replace(before,after)
def run_helper(b):
    body=ast.parse(b).body
    node=body[-1]
    assert isinstance(node,ast.FunctionDef) and node.name=='merge_tokenized_segments'
    ns={};exec(compile(ast.Module(body=[node],type_ignores=[]),'isolated_helper','exec'),ns)
    return ns[node.name]
def verify(a,b):
    before,after=run_helper(a),run_helper(b)
    r=random.Random(20261222)
    count=0
    def test(widths,ov,hz):
        nonlocal count
        seq=[list(range(i*10000,i*10000+n)) for i,n in enumerate(widths)]
        saved=[x[:] for x in seq]
        ref=before(seq,ov,hz)
        got=after(seq,ov,hz)
        assert got==ref and seq==saved and all(got is not x for x in seq)
        count+=1
    for hz in (25,50):
        cut=2*hz
        for n in (0,1,cut-1,cut,cut+1,2*cut-1,2*cut,2*cut+1,30*hz):
            for m in (0,1,2,3,7):test([hz*30]*m+[n],4,hz)
    for _ in range(2000):
        test([r.randrange(220) for _ in range(r.randrange(9))],r.randrange(13),r.choice([1,25,50]))
    return count
def emit(info,out):
    name,old,new,sig=info
    src=IN/f'{name}-{old}-py3-none-any.whl'
    assert sha(src.read_bytes())==sig
    path=out/f'{name}-{new}-py3-none-any.whl'
    a=f'{name}-{old}.dist-info/'
    b=f'{name}-{new}.dist-info/'
    changes=[];tests=0
    with zipfile.ZipFile(src) as w:
        check(w);files={};rows=[]
        for key in w.namelist():
            if key==a+'RECORD':continue
            import_path=key.replace(a,b)
            raw=original=w.read(key)
            if key==a+'METADATA':
                raw=replaced(raw,f'Version: {old}\r\n'.encode(),f'Version: {new}\r\n'.encode())
                if name=='chatterbox_tts':
                    raw=replaced(raw,b'Requires-Dist: s3tokenizer==0.3.0+blackwhale.inference\r\n',b'Requires-Dist: s3tokenizer==0.3.0+blackwhale.inference2\r\n')
            if key=='s3tokenizer/utils.py':
                text=raw.decode()
                start=text.index('def merge_tokenized_segments(')
                pre=text[:start]
                pre=replaced(pre,'   Copy merge_tokenized_segments() from https://github.com/Mddct/s3tokenizer-long/blob/main/example.py','   Modified by Studio Blackwhale on 2026-12-22. The segment merge helper was independently reimplemented from its behavioral specification.')
                raw=(pre+(HERE/'merge.py').read_text(encoding='utf8').rstrip()+'\n').encode()
                compile(raw,key,'exec')
                tests=verify(original,raw)
            if raw!=original:changes.append(import_path)
            files[import_path]=raw
            rows.append([import_path,digest(raw),len(raw)])
    assert len(changes)==(2 if name=='s3tokenizer' else 1)
    buff=io.StringIO(newline=''); writer=csv.writer(buff,lineterminator='\n')
    writer.writerows(rows);writer.writerow([b+'RECORD','','']);files[b+'RECORD']=buff.getvalue().encode()
    target=io.BytesIO()
    with zipfile.ZipFile(target,'w') as w:
        for member,raw in files.items():
            item=zipfile.ZipInfo(member,(2026,12,22,0,0,0))
            item.create_system=3;item.external_attr=0o100644<<16
            w.writestr(item,raw,compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
    with zipfile.ZipFile(target) as w:check(w)
    result=target.getvalue()
    if path.exists():assert path.read_bytes()==result
    else:path.write_bytes(result)
    return dict(old_file=src.name,old_sha256=sig,old_dist_info=a.rstrip('/'),new_file=path.name,new_sha256=sha(result),new_dist_info=b.rstrip('/'),changes=changes,tests=tests,files=len(files))
if __name__=='__main__':
    assert __debug__
    manifest=[]
    for info in pairs:
        manifest.append(emit(info,OUT))
    metadata=json.loads((IN/'sources.json').read_bytes())
    for (name,old,new,_),row in zip(pairs,manifest):
        entry=metadata[name.replace('_','-')]
        assert entry['version']==old and entry['wheel_sha256']==row['old_sha256']
        entry['version']=new;entry['wheel_sha256']=row['new_sha256']
        for doc in entry['documents'].values():
            doc['source']=doc['source'].replace(row['old_dist_info'],row['new_dist_info'])
        if name=='chatterbox_tts':
            entry['changes']+=' Repacked with the S3Tokenizer inference2 dependency pin. Chatterbox Python files are byte-identical to offline2.'
        else:
            entry['changes']='Build metadata moved pre-commit to the dev extra. On 2026-12-22 Studio Blackwhale replaced the long-audio segment merge helper in utils.py with an independent implementation of its input/output contract. All model files are unchanged.'
    for dest,obj in [(OUT/'sources.json',metadata),(OUT/'manifest.json',manifest)]:
        raw=(json.dumps(obj,indent=2,ensure_ascii=False,sort_keys=True)+'\n').encode()
        if dest.exists():assert dest.read_bytes()==raw
        else:dest.write_bytes(raw)
    print(json.dumps(manifest,indent=2))

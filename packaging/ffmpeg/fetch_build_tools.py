"""Materialize a private UCRT64 build environment without modifying installed tools."""
import os,sys,tarfile,json,hashlib,subprocess,concurrent.futures,re,shutil
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
work=Path(sys.argv[1]).resolve()
folder=Path(__file__).resolve().parent
cache=work/'packages'
tool=work/'tools'
spec=folder/'build-packages.json'
def sha(f):
 with f.open('rb') as r:return hashlib.file_digest(r,'sha256').hexdigest()
def index(name):
 p=cache/(name+'.db')
 root='https://repo.msys2.org/'+('msys/x86_64/' if name=='msys' else 'mingw/ucrt64/')
 db={}
 with tarfile.open(p) as t:
  for m in t:
   if not m.name.endswith('/desc'):continue
   d={a[0].strip('%'):a[1:] for s in t.extractfile(m).read().decode().strip().split('\n\n') if (a:=s.splitlines())}
   filename=d['FILENAME'][0]
   db[d['NAME'][0]]=dict(name=d['NAME'][0],url=root+filename,sha256=d['SHA256SUM'][0],license=d.get('LICENSE'),version=d['VERSION'][0],deps=d.get('DEPENDS',[]),size=int(d['CSIZE'][0]))
 return db
cache.mkdir(parents=True,exist_ok=True);tool.mkdir(parents=True,exist_ok=True)
if not spec.exists() or "--refresh" in sys.argv:
 db=index('ucrt64');msys=index('msys')
 pk={'make':msys['make']}
 def add(n):
  if n in pk:return
  if n not in db:print('unsatisfied',n,flush=True);return
  p=pk[n]=db[n]
  for a in p['deps']:add(re.split('[><=]',a)[0])
 for s in 'gcc nasm pkgconf lame libvorbis libogg speex speexdsp opus opencore-amr dav1d libvpx libwebp libvpl svt-av1 zlib amf-headers ffnvcodec-headers'.split():
  add('mingw-w64-ucrt-x86_64-'+s)
 spec.write_text(json.dumps(pk,indent=2),encoding='utf-8')
else:pk=json.loads(spec.read_bytes())
print('packages',len(pk),sum(d['size'] for d in pk.values())/1e6,flush=True)
def get(info):
 url=info['url'];p=cache/url.split('/')[-1]
 if p.name!=url.split('/')[-1] or not p.name.endswith('.pkg.tar.zst'):raise ValueError(url)
 for domain in ('repo.msys2.org','mirror.msys2.org','mirror.msys2.org'):
  if p.is_file() and sha(p)==info['sha256']:break
  rc=subprocess.run(['curl.exe','--fail','--silent','--show-error','--location','--max-time','150','-o',str(p),url.replace('repo.msys2.org',domain)]).returncode
  if rc==0 and sha(p)==info['sha256']:break
 else:print('FAIL',p.name,flush=True);return False
 print('ok',p.name,flush=True)
 if not (cache/(p.name+'.installed')).exists():
  args=['tar.exe','-xf',str(p),'-C',str(tool)]
  if info['name']=='make':args+=['usr/bin/make.exe']
  elif info['name'].endswith('-cc-libs'):return True
  else:args+=['ucrt64']
  q=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  if q.returncode:print('WARN extract',p.name,q.stderr.decode(errors='replace')[:260],flush=True);return False
  (cache/(p.name+'.installed')).touch()
 return True
with ThreadPoolExecutor(max_workers=6) as pool: success=list(pool.map(get,pk.values()))
print('success',sum(success),len(pk),flush=True)
if not all(success):sys.exit(1)

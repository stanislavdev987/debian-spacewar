#!/usr/bin/env python3
"""Загрузка закреплённого множества Debian trixie по SHA-256 с повторной проверкой кэша."""
import concurrent.futures,hashlib,os,subprocess,sys,urllib.parse,time
from pathlib import Path
base=Path(__file__).resolve().parents[1]/'base'
names=set()
rows=[]
for line in (base/'packages.sha256').read_text().splitlines():
    digest,rel=line.split()
    assert rel.startswith('pool/main/') and '..' not in rel and rel.endswith(('_arm64.deb','_all.deb'))
    f=Path(rel).name
    assert f not in names and len(digest)==64
    names.add(f);rows.append((f,digest,rel))
out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=True)
assert len(names)==824
def fetch(row):
    name,digest,rel=row
    f=out/name
    def ok(p):return p.is_file() and not p.is_symlink() and hashlib.sha256(p.read_bytes()).hexdigest()==digest
    if ok(f):return
    tmp=out/(name+'.part')
    for mirror in ('https://deb.debian.org/debian/','https://snapshot.debian.org/archive/debian/20261215T000000Z/'):
        rc=subprocess.run(['curl','--proto','=https','--proto-redir','=https','-fsSL','--retry','3','--max-time','180','-o',str(tmp),mirror+urllib.parse.quote(rel,safe='/+~')]).returncode
        if not rc and ok(tmp):
            tmp.replace(f);return
    raise RuntimeError(rel)
with concurrent.futures.ThreadPoolExecutor(6) as pool:list(pool.map(fetch,rows))
assert {p.name for p in out.glob('*.deb')}==names
print('SHA256 OK:',len(names))

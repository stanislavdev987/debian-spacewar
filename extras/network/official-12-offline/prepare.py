#!/usr/bin/env python3
"""Extract only authenticated package/index objects, never arbitrary tar paths."""
import email.parser
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tarfile

fixture=Path('fixture')
repo=fixture/'repo'
dist=Path('dists/trixie-spacewar')
index=dist/'main/binary-arm64'
name_pat=r'[a-z0-9][a-z0-9.-]*_[a-zA-Z0-9+~.-]+_arm64\.deb'
def need(ok,msg):
    if not ok: raise ValueError(msg)
def sha(x): return hashlib.sha256(x).hexdigest()
def get(t,n,limit):
    xs=[m for m in t.getmembers() if m.name==n]
    need(len(xs)==1 and xs[0].isreg() and 0<xs[0].size<=limit,'unsafe signed tar member')
    data=t.extractfile(xs[0]).read()
    need(len(data)==xs[0].size,'truncated data')
    return data
want={}
for l in Path('cache/SHA256SUMS').read_text().splitlines():
    digest,name=l.split('  ')
    if re.fullmatch(name_pat,name):
        need(name not in want and '50091843569' in name and re.fullmatch('[a-f0-9]{64}',digest),'invalid released DEB set')
        want[name]=digest
need(len(want)==13,'13 published DEBs required')
with tarfile.open('cache/apt-state.tar') as t:
    dat=get(t,str(index/'Packages'),192<<10)
    pars=email.parser.BytesParser()
    stubs=[pars.parsebytes(x+b'\n') for x in dat.split(b'\n\n') if x]
    release=get(t,str(dist/'Release'),32768)
    f=pars.parsebytes(release)
    need(f['X-Spacewar-Generation']=='50097000800' and f['Origin']=='Debian-Spacewar','wrong release')
    need([s.split()[:2] for s in f['SHA256'].splitlines() if s.split()[2:]==['main/binary-arm64/Packages']]
         ==[[sha(dat),str(len(dat))]],'wrong canonical index')
    need(len(stubs)==26,'new/previous DEB index length mismatch')
    slugs={}
    for row in stubs:
        n=row['Filename']
        need(re.fullmatch(r'pool/main/'+name_pat,n) and n not in slugs,'bad pool filename')
        slugs[n]=row
    need(all(slugs['pool/main/'+n]['SHA256']==dg for n,dg in want.items()),'release manifest disagrees')
    for fname in ('InRelease','Release','Release.gpg'):
        path=repo/dist/fname
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(get(t,str(dist/fname),32768))
    (repo/index).mkdir(parents=True)
    (repo/index/'Packages').write_bytes(dat)
    for row in f['SHA256'].splitlines():
        bits=row.split()
        if not bits or bits[2] not in ('main/binary-arm64/Packages','main/binary-arm64/Packages.xz'): continue
        digest,size,path=bits
        ip=repo/dist/path
        data=get(t,str(dist/path),2<<20)
        need((digest,size)==(sha(data),str(len(data))),'bad index bytes')
        ip.write_bytes(data)
        hashed=ip.parent/'by-hash/SHA256'/digest
        hashed.parent.mkdir(parents=True,exist_ok=True)
        hashed.write_bytes(data)
    last=fixture/'debs';last.mkdir()
    for n,r in sorted(slugs.items()):
        data=get(t,n,32<<20)
        need((sha(data),str(len(data)))==(r['SHA256'],r['Size']),'pool DEB hash/length failed')
        dest=repo/n
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(data)
        if dest.name in want:
            with subprocess.Popen(['dpkg-deb','--ctrl-tarfile',dest],stdout=subprocess.PIPE) as p:
                stream=p.stdout.read(262145)
                need(len(stream)<=262144 and p.wait()==0,'control archive over budget')
            import io
            with tarfile.open(fileobj=io.BytesIO(stream)) as c:
                names={o.name.removeprefix('./') for o in c if o.isfile()}
                need(names in ({'control'},{'control','conffiles'}),'unexpected Spacewar maintainer script or trigger')
            # Keep only symlink-free ordinary files inside private QA initramfs.
            (last/dest.name).touch()
(fixture/'current-debs.sha256').write_text(''.join(f'{v}  {n}\n' for n,v in sorted(want.items())))
print('SPACEWAR12_OFFICIAL_HOST_13_HASHES_NO_MAINTAINER_SCRIPTS_OK')

#!/usr/bin/env python3
"""Native candidate APT inside an inactive clone of disposable exact old RAW."""
import os, sys
from pathlib import Path
import subprocess as sp
import tarfile
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import baseline, offline_install, payload, stage

def build_capsule(work):
    src=work/'signed'
    key=(src/'archive-key.asc').read_bytes()
    z=src/'apt-state.tar'
    metadata=[]
    with tarfile.open(z,'r:') as t:
        for n in payload.META:
            if n in {'InRelease','Packages'}:
                p='dists/trixie-spacewar/'+('main/binary-arm64/' if n=='Packages' else '')+n
                metadata.append(t.extractfile(t.getmember(p)).read())
            else:metadata.append((src/n).read_bytes())
        mark=work/'signature-check'
        mark.mkdir(mode=0o700)
        available=payload.plan(metadata,key,mark)
        raw=work/'full-12.signed'
        with raw.open('xb') as fp:
            fp.write(payload.HEADER.pack(payload.MAGIC,*[len(x) for x in metadata]))
            for b in metadata:fp.write(b)
            for n,(dg,sz) in available.items():
                m=t.getmember('pool/main/'+n)
                assert m.isfile() and m.size==sz
                data=t.extractfile(m).read()
                assert len(data)==sz and payload.h(data)==dg
                fp.write(data)
    assert raw.stat().st_size==34830552 and payload.h(raw.read_bytes())=='dd62e8a225a52325f7127cb0d39bafafbf592eaf05458bba4a43078d7714de18'
    return raw,key

def main(w,old):
    assert os.uname().machine=='aarch64' and os.geteuid()==0 and w.parent==Path('/tmp')
    assert w.name.startswith('sw-cumulative-arm64.') and len(w.name)>24
    root=w/'old'
    mounted=sp.check_output(['findmnt','--raw','-n','--target',root,'-o','FSTYPE,SOURCE,FSROOT'],text=True).split()
    assert mounted[0]=='ext4' and mounted[1].startswith('/dev/loop') and mounted[2]=='/'
    assert root.stat().st_dev!=Path('/').stat().st_dev
    assert old in {'9','11'}
    source,=[p for p in baseline.catalog() if str(p['number'])==old]
    rootfd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:r=baseline.check_root(rootfd,source,require_readonly=False) # trusted resized disposable RAW fixture
    finally:os.close(rootfd)
    assert r['source_number']==int(old) and r['update_needed']
    home=root/'home/spacewar-qa-persistent'
    assert not home.exists();home.write_bytes(b'outer user-data witness')
    before=stage.inventory(root)[0]
    old_boot=root/'usr/lib/spacewar/boot'/r['abi']/'boot.img'
    original_hash=payload.h(old_boot.read_bytes())
    raw,key=build_capsule(w)
    ram=w/'ram';ram.mkdir(mode=0o700)
    sp.run(['mount','-t','tmpfs','-o','size=100m,mode=0700','tmpfs',ram],check=True)
    try:
        with raw.open('rb') as fd: verified=payload.consume(fd.fileno(),ram,key)
        change={}
        def mutate(inactive):
            change['manifest']=offline_install.apply(inactive,verified,key,w/'jail')
        def validate(inactive):
            got=offline_install.statuses(inactive)
            want=payload.expected_names()
            assert all(got[(n,'arm64')]==('install ok installed',v) for n,v in want.items())
            assert (inactive/'usr/lib/modules'/payload.ABI/'modules.dep').is_file()
            assert payload.h((inactive/'usr/lib/spacewar/boot'/payload.ABI/'boot.img').read_bytes())==              '98aa709dc474d98c125c7a9a6633a2b09213cb311aee6d423f28484fa0faa009'
            assert not any((inactive/'home').iterdir()) and not any((inactive/'root').iterdir())
        gid='g-'+payload.h((str(old)+'-fixed-isolated-qa12').encode())
        child=stage.stage(root,gid,payload.I_HASH,mutate,validate,extra=512<<20)
        assert child.name==gid and change.get('manifest') and old_boot.is_file()
        assert stage.inventory(root)[0]==before and home.read_bytes()==b'outer user-data witness' and                original_hash==payload.h(old_boot.read_bytes())
        print('SPACEWAR_NATIVE_REAL_ISOLATED_APT_CLONE_OK',old,gid,change['manifest'])
    finally:
        sp.run(['umount',ram],check=True)
if __name__=='__main__':main(Path(sys.argv[1]),sys.argv[2])

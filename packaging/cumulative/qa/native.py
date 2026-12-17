#!/usr/bin/env python3
"""Native candidate APT inside an inactive clone of disposable exact old RAW."""
import os, sys
from pathlib import Path
import subprocess as sp
import tarfile
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import baseline, generation, normal_shim, offline_install, payload, prepare_generations, stage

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
    assert (w/'working.raw').stat().st_size==8<<30
    backing_size=sp.check_output(['/sbin/blockdev','--getsize64',mounted[1]],text=True).strip()
    assert int(backing_size)==8<<30 and (8<<30)>os.statvfs(root).f_frsize*os.statvfs(root).f_blocks>(7<<30)
    assert old in {'9','11'}
    source,=[p for p in baseline.catalog() if str(p['number'])==old]
    rootfd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:r=baseline.check_root(rootfd,source,require_readonly=False) # trusted exact 8 GiB disposable RAW fixture
    finally:os.close(rootfd)
    assert r['source_number']==int(old) and r['update_needed']
    home=root/'home/spacewar-qa-persistent'
    assert not home.exists();home.write_bytes(b'outer user-data witness')
    # Honor personalization adds exactly this empty file. Exercise it
    # separately from the RAW original hash already verified by the runner.
    growth=root/'etc/spacewar-grow-userdata'
    if not growth.exists():
        growth.write_bytes(b'')
        growth.chmod(0o644)
    assert growth.stat().st_uid==0 and growth.stat().st_size==0
    before=stage.inventory(root)[0]
    old_boot=root/'usr/lib/spacewar/boot'/r['abi']/'boot.img'
    original_hash=payload.h(old_boot.read_bytes())
    raw,key=build_capsule(w)
    ram=w/'ram';ram.mkdir(mode=0o700)
    sp.run(['mount','-t','tmpfs','-o','size=100m,mode=0700','tmpfs',ram],check=True)
    try:
        with raw.open('rb') as fd: verified=payload.consume(fd.fileno(),ram,key)
        from wrapper_composed import receive_full,activate_copy
        whole=receive_full(w,root,raw,ram,verified,key,old_boot)
        verified=whole[0].packages
        dev=mounted[1]
        v=sp.check_output(['/usr/sbin/blkid','-s','UUID','-o','value',dev],text=True).strip()
        old_status=offline_install.statuses(root)
        def disposable(expected,uuid):
            observed=sp.check_output(['findmnt','-rn','--target',root,'-o','FSTYPE,SOURCE,FSROOT'],text=True).split()
            return (observed==mounted and observed[1].startswith('/dev/loop') and
                    expected['source_number']==int(old) and uuid==v and root.stat().st_dev!=Path('/').stat().st_dev)
        info=prepare_generations.prepare(root,v,source,verified,key,w/'jail',disposable)
        assert info['status']=='prepared-not-activated' and old_boot.is_file()
        assert stage.inventory(root)[0]==before and home.read_bytes()==b'outer user-data witness' and \
               original_hash==payload.h(old_boot.read_bytes())
        rootfd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        activate_copy(w,rootfd,v,old_boot.read_bytes(),whole,info)
        view=w/'view';view.mkdir(mode=0o700)
        sp.run(['mount','-t','tmpfs','-o','size=1m,mode=0700','tmpfs',view],check=True)
        try:
            dst=view/'newroot';dst.mkdir()
            destfd=os.open(view,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:
                for i,want in enumerate(('candidate','candidate','fallback')):
                    bid=f'00000000-0000-0000-0000-{i:012d}'
                    attached=False
                    try:
                        with normal_shim.select_root(rootfd,v,bid,destfd) as next_root:
                            attached=True
                            ticket=next_root.ticket
                            assert ticket.role==want
                            fsroot=sp.check_output(['findmnt','-n','--target',dst,'-o','FSROOT'],text=True).strip()
                            assert fsroot=='/.__spacewar_deploy/roots/'+ticket.generation
                            assert (dst/'home/spacewar-qa-persistent').read_bytes()==b'outer user-data witness'
                            s=offline_install.statuses(dst)
                            if want=='fallback':
                                assert s==old_status
                            else:
                                assert all(s[(n,'arm64')]==('install ok installed',ver) for n,ver in payload.expected_names().items())
                                assert (dst/'etc/xdg/autostart/spacewar-keep-generation.desktop').is_file()
                                assert (dst/'etc/spacewar-grow-userdata').read_bytes()==b''
                                assert growth.read_bytes()==b''
                    finally:
                        if attached:sp.run(['umount','-R',dst],check=True)
            finally:os.close(destfd)
        finally:
            os.close(rootfd)
            sp.run(['umount',view],check=True)
        assert stage.inventory(root)[0]==before
        target=w/'candidate-id'
        target.write_text(info['candidate'][0]+'\n',encoding='ascii')
        target.chmod(0o644)
        print('SPACEWAR_NATIVE_REAL_ISOLATED_APT_CLONE_AND_MOUNTED_DUAL_ROOT_OK',old,info['candidate'][0],info['fallback'][0])
    finally:
        sp.run(['umount',ram],check=True)
if __name__=='__main__':main(Path(sys.argv[1]),sys.argv[2])

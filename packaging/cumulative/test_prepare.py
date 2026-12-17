#!/usr/bin/env python3
"""Exercise preparation and durable receipt re-entry; APT callback synthetic."""
import os,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import baseline, generation, payload, prepare_generations as p, stage
base,=[s for s in baseline.catalog() if s['number']==11]
target,=[s for s in baseline.catalog() if s['number']==12]
public=Path(os.environ['SPACEWAR_FROZEN_LINEAGE'])
def blob(row,n):
    return (public/row['signed_tag']/'payload/usr/lib/spacewar/boot'/row['abi']/n).read_bytes()
uuid='83000000-0000-0000-0000-010203040500'
manifest='9'*64
fires=[]
with tempfile.TemporaryDirectory(prefix='sw-dual-stage-fixture-') as t:
    root=Path(t)/'original';root.mkdir(mode=0o755);root.chmod(0o755)
    for n in ('etc','home','root','srv','dev','proc','sys','run','tmp','var/lib/dpkg',
              'usr/lib/systemd','usr/lib/modules/'+base['abi'],'usr/lib/spacewar/boot/'+base['abi']):
        (root/n).mkdir(parents=True,mode=0o755)
    (root/'etc/spacewar-release').write_bytes(b'SPACEDEB13\n')
    (root/'home/preserved-owner').write_bytes(b'user-home-stays')
    (root/'var/lib/dpkg/status').write_text('Package: old-lab\nArchitecture: arm64\nStatus: install ok installed\nVersion: 1\n\n')
    sysd=root/'usr/lib/systemd/systemd'
    sysd.write_bytes(b'\x7fELF\x02\x01'+12*b'\0'+b'\xb7\x00boot-metadata-fixture');sysd.chmod(0o755)
    (root/'usr/lib/modules'/base['abi']/'modules.dep').write_bytes(b'old modules metadata fixture')
    for n in ('manifest.json','boot.img'):
        (root/'usr/lib/spacewar/boot'/base['abi']/n).write_bytes(blob(base,n))
    old=stage.inventory(root)[0]
    def simulate_apt(new,stage_path,key,jail):
        fires.append(True)
        dp=(new/'usr/lib/modules'/payload.ABI);dp.mkdir();(dp/'modules.dep').write_bytes(b'intentionally mock target module proof')
        target_dir=new/'usr/lib/spacewar/boot'/payload.ABI;target_dir.mkdir()
        (target_dir/'boot.img').write_bytes(blob(target,'boot.img'))
        text=''.join(f'Package: {name}\nArchitecture: arm64\nStatus: install ok installed\nVersion: {v}\n\n'
                     for name,v in payload.expected_names().items())
        with (new/'var/lib/dpkg/status').open('a') as fp:fp.write(text)
        return manifest
    p.offline_install.apply=simulate_apt
    try:p.prepare(root,uuid,base,Path('/nonexistent'),b'',Path('/nonexistent'),lambda *_:False)
    except ValueError:pass
    else:raise AssertionError('anything permitted before power/provenance')
    assert not (root/generation.DEPLOY).exists()
    args=(root,uuid,base,Path('/nonexistent'),b'',Path('/nonexistent'),lambda *_:True)
    made=p.prepare(*args)
    assert made['status']=='prepared-not-activated' and stage.inventory(root)[0]==old
    assert p.prepare(*args)==made and fires==[True] # durable retry never repeats staged package mutation
    assert (root/generation.DEPLOY/'boot-saves'/(base['boot_sha256']+'.img')).read_bytes()==blob(base,'boot.img')
    assert (root/'home/preserved-owner').read_bytes()==b'user-home-stays'
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY)
    try:
        with generation.Selector(fd,uuid,payload.I_HASH,payload.ABI) as sel:
            for i,want in enumerate(('candidate','candidate','fallback')):
                ticket,newfd=sel.choose(f'00000000-0000-0000-0000-{i:012d}')
                try:assert ticket.role==want and os.fstat(newfd).st_ino==(root/generation.DEPLOY/'roots'/made[want][0]).stat().st_ino
                finally:os.close(newfd)
    finally:os.close(fd)
print('SPACEWAR_COMPLETE_PREPARE_RECEIPT_RESUME_BACKUP_AND_TRIAL_POLICY_MOCK_APT_OK')

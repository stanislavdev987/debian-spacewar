#!/usr/bin/env python3
"""Run real guarded APT callback before activation of a simulated regular file."""
import hashlib, io, os, runpy, stat, subprocess, sys, tarfile
from pathlib import Path
assert os.uname().machine=='aarch64'
assert b'linux,dummy-virt' in Path('/proc/device-tree/compatible').read_bytes().split(b'\0')
assert Path('/run/spacewar-disposable-vm').is_file()
assert not Path('/dev/vdb').exists() and not Path('/dev/disk/by-partlabel/boot_b').exists()
m=runpy.run_path('/root/sw11-unified/journal-file-only.py')
w=Path('/var/lib/spacewar-unified-qa');w.mkdir(mode=0o700)
a='7.2.9-spacewar49972059687';b='7.2.9-spacewar50016600421'
base=Path('/usr/lib/spacewar/boot')
boot=base/a/'boot.img'
oldbytes=boot.read_bytes()
target,=Path('/root/rc-fixture/reconstructed').glob('spacewar-boot-'+b+'_*.deb')
raw=subprocess.check_output(['/usr/bin/dpkg-deb','--fsys-tarfile',target])
with tarfile.open(fileobj=io.BytesIO(raw),mode='r:') as p:
    member,=(m for m in p if m.name.removeprefix('./')==f'usr/lib/spacewar/boot/{b}/boot.img' and m.isfile())
    assert member.size==13758464
    newbytes=p.extractfile(member).read()
sha=lambda data:hashlib.sha256(data).hexdigest()
old=m['Boot'](len(oldbytes),'6296dcf65266da4c92c515d1e76cf4890355554b7febca6427a286cf8558225a',a)
new=m['Boot'](len(newbytes),'1ad0c609ed4548949c4a4725c1dab786bed94beaabd8db90012a041e8a4a4765',b)
assert sha(oldbytes)==old.digest and sha(newbytes)==new.digest
fake=w/'regular-file-only-not-boot_b'
size=96<<20
with fake.open('xb') as f:
    f.write(oldbytes);f.truncate(size);f.flush();os.fsync(f.fileno())
calls=[]
def admission(identity,desired):
    assert identity=='QEMU-virt-regular-file-only' and desired=='f450c2483e922b1167c67e62d002b0517ccb9c96a42c9c5229446e06c25adfd1'
    assert stat.S_ISREG(fake.lstat().st_mode) and fake.stat().st_nlink==1 and not Path('/dev/vdb').exists()
def install():
    assert not calls and old.matches(fake.read_bytes(),size)
    subprocess.run(['/bin/bash','/root/network-test'],check=True)
    calls.append('apt worked')
def installed():
    assert calls==['apt worked']
    assert sha(boot.read_bytes())==old.digest and sha((base/b/'boot.img').read_bytes())==new.digest
    assert not subprocess.check_output(['/usr/bin/dpkg','--audit'])
journal=m['Reference'](w,fake,old,new,newbytes,size,'QEMU-virt-regular-file-only',
                      'f450c2483e922b1167c67e62d002b0517ccb9c96a42c9c5229446e06c25adfd1',
                      admission,install,installed)
assert journal.advance()=='boot-verified'
assert journal.advance()=='boot-verified' and calls==['apt worked']
assert new.matches(fake.read_bytes(),size)
assert journal.rollback_boot()=='boot-rolled-back' and old.matches(fake.read_bytes(),size)
print('SPACEWAR11_UNIFIED_DURABLE_QEMU_FILE_JOURNAL_AND_EXACT_ROLLBACK_OK',flush=True)

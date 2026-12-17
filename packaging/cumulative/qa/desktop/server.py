#!/usr/bin/python3
"""Real private COW QEMU desktop acceptance fixture, virtual hardware ONLY."""
import os,socket,stat,struct,sys,subprocess
from pathlib import Path
print('SPACEWAR_QA_ACCEPT_FIXTURE_ENTERED',file=sys.stderr,flush=True)
C=Path(__file__).resolve().parent
sys.path.insert(0,str(C))
import accept_guard as real,generation as g
VOL=Path('/run/spacewar-volume/outer')
AUTH='3ff773cc4c9e3b68c8e8326b114298ac7fd16ff603c0ec5dd187d95b05d4da49'
ABI='7.2.9-spacewar50091843569'
assert os.geteuid()==0 and b'linux,dummy-virt' in Path('/proc/device-tree/compatible').read_bytes().split(b'\0')
assert 'spacewar.qemu-gdm-qa=1' in Path('/proc/cmdline').read_text().split()
s=os.stat(Path('/dev/vda'));assert stat.S_ISBLK(s.st_mode) and not Path('/dev/vdb').exists()
assert os.stat('/').st_dev==os.stat(VOL).st_dev==s.st_rdev
gid=(C/'generation').read_text().strip();g.key(gid,g.GEN)
expected='/.__spacewar_deploy/roots/'+gid
layout=subprocess.check_output(['/usr/bin/findmnt','-rn','-o','FSROOT','--target','/'],text=True).strip()
assert layout==expected
uuid=subprocess.check_output(['/usr/sbin/blkid','-s','UUID','-o','value','/dev/vda'],text=True).strip()
bid=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
def virt_layout(c,v,k):
    assert (c,v,k)==(gid,uuid,ABI)
    assert os.stat('/').st_dev==os.stat(VOL).st_dev
with socket.socket(fileno=os.dup(0)) as link:
    link.settimeout(4)
    _pid,uid,_gid=struct.unpack('3i',link.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
    assert link.recv(6)==real.MESSAGE and link.recv(1)==b''
    print('SPACEWAR_QA_ACCEPT_SOCKET_OK',file=sys.stderr,flush=True)
    f=os.open(VOL,os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY|os.O_CLOEXEC)
    try:
        # Seed the guest's own FIRST attempt transiently inside COW only.
        # Native staging QA has already exhausted two simulated attempts.
        with g.Selector(f,uuid,AUTH,ABI) as selector:
            with selector.layout() as (d,_,__):
                active=selector.pair(d)
                assert active['pending'] and active['candidate'][0]==gid
                assert g.UUID.fullmatch(bid)
                selector.write(d,dict(active,last_boot=bid,serial=active['serial']+1))
                obj=g.canonical(dict(format='spacewar-generation-click-v1',boot_id=bid,volume=uuid,authority=AUTH,
                    abi=ABI,generation=gid,role='candidate',receipt_sha256=active['candidate'][1],ledger_serial=active['serial']+1))
        try:real.complete(obj,uid,bid,f,check_layout=virt_layout,check_desktop=real.desktop)
        except BaseException as e:
            print('SPACEWAR_QA_ACCEPT_FIXTURE_REFUSED',type(e).__name__,str(e),file=sys.stderr,flush=True)
            raise
        print('SPACEWAR_QA_ACCEPT_FIXTURE_DURABLE',file=sys.stderr,flush=True)
        with g.Selector(f,uuid,AUTH,ABI) as selector:
            with selector.layout() as (d,_,__):assert not selector.pair(d)['pending']
        (C/'confirmed').write_text('yes\n')
        link.sendall(b'KEPT\n')
    finally:os.close(f)

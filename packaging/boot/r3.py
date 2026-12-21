#!/usr/bin/python3 -IB
# SPDX-License-Identifier: MIT
"""Prepare an ABI-specific R3 from a signed Debian bundle. Never open a partition for writing."""
import re, gzip, os, runpy, struct, tempfile
from pathlib import Path


def unpack(rd):
    data=gzip.decompress(rd)
    entries={}
    off=0
    while True:
        if data[off:off+6]!=b'070701': raise ValueError('not newc')
        size=int(data[off+54:off+62],16)
        n=int(data[off+94:off+102],16)
        off+=110
        name=data[off:off+n-1].decode('ascii')
        if n<2 or data[off+n-1]!=0 or name in entries: raise ValueError('bad newc entry')
        off=(off+n+3)&~3
        if name=='TRAILER!!!':
            if size or any(data[off:]):raise ValueError('unexpected archive tail')
            return entries
        if off+size>len(data):raise ValueError('short archive')
        entries[name]=data[off:off+size]
        off=(off+size+3)&~3


def compose(kit, candidate, original, menu, checker):
    # original is the exact, pinned R3 WITHOUT the per-install trial argument.
    k,r=struct.unpack_from('<I4xI',original,8)
    start=4096+((k+4095)&~4095)
    tools=unpack(original[start:start+r])
    base=unpack(candidate.ram.read_bytes())
    need=kit['require']
    need(base['mode']==b'internal\n' and base['init']==(kit['HERE']/'init').read_bytes(),'unknown internal boot profile')
    names=base['modules'].decode('ascii').splitlines()
    need(names==['/mod/0.ko','/mod/1.ko'],'unexpected boot module set')
    mods={path:base[path[1:]] for path in names}
    mods['evdev']=(candidate.modules/'kernel/drivers/input/evdev.ko').read_bytes()
    for mod in mods.values():
        need(('vermagic='+candidate.abi+' ').encode() in mod,'wrong module ABI')
    uuid,=re.findall(rb'([a-f0-9]{32})53504143454445423133000000000000',tools['init'])
    rd=kit['initrd']('internal',base['bin/busybox'],mods,recovery=(menu,checker or tools['bin/e2fsck']),auto_fsck=True,root_uuid=uuid)
    need(len(rd)<0xf00000,'ramdisk overlaps DTB')
    blob=candidate.blob
    size,=struct.unpack_from('<I',blob,8)
    cmd=blob[64:576].rstrip(b'\0').decode('ascii')
    # Let ABL consume its pending-slot retry budget on early kernel panic.
    need(cmd.split().count('panic=0')==1,'unknown panic policy')
    cmd=cmd.replace(' panic=0 ',' panic=30 ')
    cmd+=' consoleblank=0 spacewar.recovery=r3 systemd.mask=hexagonrpcd.service systemd.mask=spacewar-swap.service'
    return kit['boot_image'](blob[4096:4096+size],rd,candidate.dtb.read_bytes(),cmd)


def stage(manager, kit, original, digest, destination):
    need=manager['need']
    need(manager['sha'](original)==digest,'unexpected recovery seed')
    with manager['exclusive']():
        manager['run']('/usr/lib/spacewar/apt-guard','check')
        release,packages=manager['signed_index'](primary=manager['ARCHIVE_PRIMARY'])
        abi=manager['valid'](manager['regular'](manager['CURRENT']).decode().strip())
        identity=manager['index_identity'](release,packages,abi)
        candidate=manager['Bundle'](manager['ROOT'],abi).verify(identity)
        menu=manager['regular'](kit['HERE']/'recovery/menu',2<<20)
        fsck=manager['ROOT']/'usr/sbin/e2fsck.static'
        checker=manager['regular'](fsck,8<<20) if os.path.lexists(fsck) else None
        if checker is not None:kit['arm64_static'](checker)
        out=compose(kit,candidate,original,menu,checker)
        manager['ensure_state_dir'](destination)
        path=destination/(abi+'.img')
        if path.exists():
            need(manager['regular'](path)==out,'conflicting staged image')
        else:
            with tempfile.TemporaryDirectory(dir=destination) as tmp:
                file=Path(tmp)/'boot.img'
                with file.open('xb') as f:
                    f.write(out);f.flush();os.fsync(f.fileno())
                need(manager['regular'](file)==out,'staged readback mismatch')
                os.rename(file,path)
            manager['fsync_state_dir'](destination)
        print('R3 staged:',abi,manager['sha'](out))
        return identity,out


if __name__=='__main__':
    here=Path('/usr/lib/spacewar/bootkit')
    manager=runpy.run_path('/usr/sbin/spacewar-boot')
    state=Path('/var/lib/spacewar-r3')
    seed=manager['regular'](state/'seed.img')
    stage(manager,runpy.run_path(str(here/'bootimg.py')),seed,
          runpy.run_path('/usr/sbin/spacewar-confirm-boot')['R3_SHA'],state/'staged')

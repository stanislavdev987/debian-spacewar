#!/usr/bin/env python3
"""Identify authenticated immutable boot lineage, not Android or mutable app data."""
import contextlib
import hashlib
import json
import os
import re
import stat
from pathlib import Path

CATALOG_SHA='a887c63655952febdf458a65dcf3a1e6c1440c45c04f8500aa23746c60fcfd75'
B_SIZE=96<<20
HASH=re.compile(r'[a-f0-9]{64}')
ABI=re.compile(r'[0-9]+\.[0-9]+\.[0-9]+-spacewar[0-9]+')
F=os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK

class Refused(ValueError):pass
def need(ok,msg):
    if not ok:raise Refused(msg)
def digest(b):return hashlib.sha256(b).hexdigest()
def catalog():
    p=Path(__file__).with_name('source-profiles.json')
    raw=p.read_bytes()
    need(digest(raw)==CATALOG_SHA,'Source provenance table changed')
    obj=json.loads(raw)
    need(obj['format']=='spacewar-source-profile-v1' and [p['number'] for p in obj['profiles']]==[9,10,11,12],'Wrong support table')
    return obj['profiles']
def identify_boot(held_b_fd):
    """No pathname, no writes; the caller physically attests this is sole B."""
    start=os.fstat(held_b_fd)
    need(stat.S_ISREG(start.st_mode) and start.st_size==B_SIZE and start.st_nlink==1,
         'This reviewer only accepts exact-size file-backed media; physical backend unqualified')
    profiles=catalog();size=profiles[0]['bytes']
    need(all(p['bytes']==size for p in profiles),'Bad authority lengths')
    one=os.pread(held_b_fd,size,0)
    want=digest(one)
    chosen=[p for p in profiles if len(one)==size and p['boot_sha256']==want]
    need(len(chosen)==1,'Unrecognized baseline B; never infer from ABI, name or size')
    for off in range(size,B_SIZE,1<<20):
        n=min(1<<20,B_SIZE-off)
        need(os.pread(held_b_fd,n,off)==bytes(n),'Unrecognized boot tail; no boot write')
    after=os.fstat(held_b_fd)
    need((start.st_dev,start.st_ino,start.st_size,start.st_ctime_ns)==
         (after.st_dev,after.st_ino,after.st_size,after.st_ctime_ns),'Baseline B changed during read')
    return chosen[0]
def check_root(root_fd,r,*,require_readonly=True):
    """Minimal provenance checks; unrelated old package/config bytes may differ.

    This is not whole-filesystem authentication. The caller separately attests
    clean ext4, actual UFS/userdata, power, special mount exclusions and an
    isolated complete system clone before any write.
    """
    st=os.fstat(root_fd)
    need(stat.S_ISDIR(st.st_mode) and st.st_uid==os.geteuid() and not st.st_mode&0o022,'Untrusted root directory')
    if require_readonly:need(os.fstatvfs(root_fd).f_flag&os.ST_RDONLY,'Preflight requires a readonly original root')
    a=r['abi']
    need(type(a) is str and ABI.fullmatch(a),'Untrusted ABI path')
    def read(path,n):
        with contextlib.ExitStack() as x:
            parent=root_fd
            for part in path.split('/')[:-1]:
                parent=os.open(part,F|os.O_DIRECTORY,dir_fd=parent);x.callback(os.close,parent)
                s=os.fstat(parent)
                need(s.st_dev==st.st_dev and s.st_uid==st.st_uid and not s.st_mode&0o022,'Untrusted source directory')
            fd=os.open(path.split('/')[-1],F,dir_fd=parent)
            with os.fdopen(fd,'rb') as f:
                be=os.fstat(f.fileno())
                need(stat.S_ISREG(be.st_mode) and be.st_dev==st.st_dev and be.st_uid==st.st_uid and
                     be.st_nlink==1 and not be.st_mode&0o022 and 0<be.st_size<=n,'Untrusted source identification file')
                b=f.read(n+1);af=os.fstat(f.fileno())
                need(len(b)==be.st_size and (be.st_dev,be.st_ino,be.st_size,be.st_ctime_ns)==
                     (af.st_dev,af.st_ino,af.st_size,af.st_ctime_ns),'Source changed')
                return b
    need(read('etc/spacewar-release',64)==b'SPACEDEB13\n','Not a known Debian-Spacewar filesystem')
    base='usr/lib/spacewar/boot/'+a
    m=read(base+'/manifest.json',192<<10)
    need(digest(m)==r['manifest_sha256'],'Installed immutable ABI manifest disagrees with signed B lineage')
    need(digest(read(base+'/boot.img',20<<20))==r['boot_sha256'],'Local old rollback image does not attest with B')
    # The target payload never reads unrelated old files to reconstruct.
    # A mixed or upgraded APT state is audited separately by offline planning.
    result=dict(source_number=r['number'],abi=a,source_authority=r['signed_manifest_sha256'],
                original_boot_sha256=r['boot_sha256'],update_needed=r['number']<12)
    return result

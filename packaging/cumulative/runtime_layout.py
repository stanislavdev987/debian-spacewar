#!/usr/bin/env python3
"""Principled nested-root compatibility probe; returns no operation authority."""
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
from mount_generation import attest_fsroot

F=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC
OUTER=Path('/run/spacewar-volume/outer')
TARGET_RE=re.compile(r'sd[a-z]+[1-9][0-9]*')
UFS_RE=re.compile(r'0*1d84000\.(ufshc|ufs)')
COMPAT=Path('/sys/firmware/devicetree/base/compatible')

def must(ok,msg):
    if not ok:raise ValueError(msg)

def find(path):
    return subprocess.check_output(['/usr/bin/findmnt','-rn','-o','MAJ:MIN,FSTYPE,FSROOT,VFS-OPTIONS','--target',path],
                                   env={'PATH':'/usr/bin:/bin','LC_ALL':'C'},text=True,timeout=8).strip()
def physical_layout(gid,volume,live_abi):
    """Require genuine compatible board and exact outer volume mount identity.

    Called only by a previously trusted init to check its own established
    generation. This code cannot infer a boot receipt or mark any slot.
    """
    must(os.geteuid()==0 and os.uname().machine=='aarch64' and os.uname().release==live_abi and
         b'nothing,spacewar' in COMPAT.read_bytes().split(b'\0'),'Unrecognized running hardware/kernel')
    must(re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',volume),'Unknown expected volume UUID')
    must(OUTER.parent.is_dir() and not OUTER.is_symlink() and OUTER.resolve(strict=True)==OUTER,'Outer mount missing or relinked')
    parent=OUTER.parent.lstat()
    must(parent.st_uid==0 and stat.S_IMODE(parent.st_mode)==0o700,'Outer volume is not private')
    mm,fs,fsroot,opts=attest_fsroot(find('/'),find(OUTER),gid)
    node=(Path('/sys/dev/block')/mm).resolve(strict=True)
    k=node.name
    must(TARGET_RE.fullmatch(k) and any(UFS_RE.fullmatch(x) for x in node.parts) and
         all(not x.startswith('usb') for x in node.parts) and
         (node/'uevent').read_text().splitlines().count('PARTNAME=userdata')==1,
         'Nested root is not uniquely established internal userdata')
    real=Path('/dev')/k
    st=real.lstat()
    must(stat.S_ISBLK(st.st_mode) and f'{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}'==mm and
         os.stat(OUTER).st_dev==os.stat('/').st_dev==st.st_rdev,'Underlying device vs mounted filesystem disagree')
    got=subprocess.check_output(['/usr/sbin/blkid','-p','-s','UUID','-s','LABEL','-s','TYPE','-o','export',real],
                                env={'PATH':'/usr/bin:/bin','LC_ALL':'C'},text=True,timeout=10).splitlines()
    must(set(x for x in got if not x.startswith('DEVNAME='))=={'UUID='+volume,'LABEL=SPACEDEB13','TYPE=ext4'},
         'Underlying root UUID/label/fstype not the signed boot receipt')
    return node
def verify_shared_swap(outer_fd,size_mib,page):
    """Validate an already-existing outer swap file; no swap activation/create."""
    must(type(size_mib) is int and 1<=size_mib<=65536 and page in {4096,16384,65536},'Unknown swap contract')
    root=os.fstat(outer_fd)
    must(stat.S_ISDIR(root.st_mode) and root.st_uid==os.geteuid(),'Untrusted outer root FD')
    fd=os.open('.spacewar.swap',F,dir_fd=outer_fd)
    try:
        s=os.fstat(fd)
        must(stat.S_ISREG(s.st_mode) and s.st_dev==root.st_dev and s.st_uid==0 and s.st_nlink==1 and
             stat.S_IMODE(s.st_mode)==0o600 and s.st_size==size_mib*(1<<20),
             'Unexpected physical swap file identity')
        ver,last,bad=struct.unpack('<III',os.pread(fd,12,1024))
        must(os.pread(fd,10,page-10)==b'SWAPSPACE2' and ver==1 and
             last==s.st_size//page-1 and bad==0,'Not an existing expected Linux swap header')
        return s.st_dev,s.st_ino,s.st_size
    finally:os.close(fd)

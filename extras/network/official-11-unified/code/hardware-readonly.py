#!/usr/bin/env python3
"""Candidate Linux admission adapter. NO WRITE primitive, mounting or action."""
import fcntl
import os
from pathlib import Path
import re
import runpy
import stat
import struct
import subprocess as sp

g=runpy.run_path(str(Path(__file__).with_name('guard.py')))
need=g['need']
Part=g['Part']
F=os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK
SYS=Path('/sys')
DEV=Path('/dev')
POWER_FIELDS=('type','present','capacity','temp','voltage_now','health','status','online')
BLKGETSIZE64=0x80081272

def text(p,maxlen=8192,missing=False):
    try:
        with p.open('rb') as f: b=f.read(maxlen+1)
    except FileNotFoundError:
        if missing:return None
        raise
    need(len(b)<=maxlen,'Invalid kernel property size')
    return b.decode('ascii').strip()

def unique_properties(s):
    pairs={}
    for l in s.splitlines():
        need('=' in l,'Unexpected sysfs uevent syntax')
        k,v=l.split('=',1)
        need(k not in pairs and re.fullmatch(r'[A-Z0-9_]+',k),'Duplicate or invalid kernel property')
        pairs[k]=v
    return pairs

def coordinates(devsys):
    s=text(devsys/'dev',48)
    need(re.fullmatch(r'(?:0|[1-9][0-9]{0,5}):(?:0|[1-9][0-9]{0,5})',s),'Unknown device identity')
    return tuple(map(int,s.split(':')))

def parts():
    for d in (SYS/'class/block').iterdir():
        if not (d/'partition').is_file(): continue
        props=unique_properties(text(d/'uevent'))
        name=props.get('PARTNAME')
        if name not in {'boot_b','userdata'}: continue
        real=d.resolve(strict=True)
        need(props.get('DEVTYPE')=='partition' and props.get('DEVNAME')==d.name and real.name==d.name and
             (SYS/'devices') in real.parents,'Unsupported UFS partition path')
        rw=text(real/'ro',16)
        need(rw in {'0','1'},'Invalid block read-only attribute')
        yield Part(name,d.name,str(real),int(text(real/'size',32))*512,
                   int(text(real.parent/'queue/logical_block_size',30)),coordinates(real),
                   rw=='1',bool(tuple((real/'holders').iterdir())))

def not_in_use(pt):
    mm=f'{pt.device[0]}:{pt.device[1]}'
    for l in text(Path('/proc/self/mountinfo'),8<<20).splitlines():
        cols=l.split()
        need(len(cols)>=10,'Unexpected kernel mount data')
        need(cols[2]!=mm,'Target device is already mounted in updater namespace')
    # No normal boot swap on userdata or its unsafe external aliases should exist.
    rows=text(Path('/proc/swaps'),65536).splitlines()
    need(len(rows)==1 and rows[0].startswith('Filename'),'A swap device is active')

def fd_part(pt):
    """The only privileged opens available to this adapter are read-only."""
    not_in_use(pt)
    p=DEV/pt.kernelname
    fd=os.open(p,F|os.O_EXCL)
    try:
        s=os.fstat(fd)
        need(stat.S_ISBLK(s.st_mode) and (os.major(s.st_rdev),os.minor(s.st_rdev))==pt.device,
             'Device node changes during check')
        actual_size=struct.unpack('=Q',fcntl.ioctl(fd,BLKGETSIZE64,bytes(8)))[0]
        need(actual_size==pt.byte_size,'Mismatch block ioctl geometry')
        again=[row for row in parts() if row.label==pt.label]
        need(again==[pt],'Changed/duplicate partition after exclusive read-only open')
    except BaseException:
        os.close(fd);raise
    return fd

def power():
    d=SYS/'class/power_supply'
    supplies={}
    # Power admission depends on actual qcom_battmgr sysfs, no overrides.
    for p in d.iterdir():
        values={k:text(p/k,64,missing=True) for k in (POWER_FIELDS if p.name.startswith('qcom-battmgr-') else ('type',))}
        if values.get('type') is not None:supplies[p.name]=values
    return g['usable_power'](supplies)

def exactread(fd,n,offset=0):
    b=bytearray()
    while len(b)<n:
        row=os.pread(fd,min(2<<20,n-len(b)),offset+len(b))
        need(bool(row),'Short block read')
        b+=row
    return b

def admit():
    need(os.geteuid()==0 and os.uname().machine=='aarch64','Needs early ARM64 Spacewar runtime')
    comp=Path('/proc/device-tree/compatible').read_bytes()
    g['loader'](comp,text(Path('/proc/cmdline'),4096),os.uname().release)
    before=power()
    boot,user=g['media'](list(parts()))
    bf=fd_part(boot)
    try:
        uf=fd_part(user)
        try:
            old=g['inspect_boot'](exactread(bf,boot.byte_size))
            count=g['inspect_ext4'](exactread(uf,1024,1024))
            # Pass the checked FD, never a caller-provided path, and never permit
            # journal replay, interactive repair, automatic fixing, or a mount.
            args=['/usr/bin/e2fsck','-fn','/proc/self/fd/'+str(uf)]
            r=sp.run(args,stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL,
                     env={'PATH':'/usr/bin:/bin','LC_ALL':'C'},
                     pass_fds=(uf,),timeout=1200)
            need(r.returncode==0,'Unable to confirm clean ext4 without repair')
            need(g['inspect_ext4'](exactread(uf,1024,1024))==count,'Source changed across read-only check')
            need(g['media'](list(parts()))==(boot,user),'USB/UFS array changed')
            after=power()
            return dict(known_old_boot=old,userdata_blocks=count,power_window_confirmed=bool(before and after))
        finally:os.close(uf)
    finally:os.close(bf)

if __name__=='__main__':
    raise SystemExit('Not a standalone action; integrate only with reviewed transactional caller.')

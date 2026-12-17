#!/usr/bin/env python3
"""Baseline-independent bounded import of exact public signed #12 .debs.

No interface to write userdata, select a slot, run dpkg or reboot. For a
future functional transport the destination is a private directory on tmpfs
owned by the trusted temporary loader. All metadata and DEB names/lengths
are derived from verifier-pinned signed records, not transport filenames.
"""
import ctypes
import email.parser
from email.utils import parsedate_to_datetime
import hashlib
import os
import re
import stat
import struct
import subprocess as sp
import tempfile
import time
from pathlib import Path

ABI='7.2.9-spacewar50091843569'
BUILD='50091843569'
GEN='50097000800'
PRIMARY='E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A'
KEY='69f385856b8e37541e5d22a999b76a4945f24bfbe9de0abd79a1598cd3484045'
I_HASH='3ff773cc4c9e3b68c8e8326b114298ac7fd16ff603c0ec5dd187d95b05d4da49'
P_HASH='a9c4cfca7ba70abcc7b20b449424222fb6d9896d646f886a00b36bd67c1ddfe4'
S_HASH='c008fc48f348ed54d5663ec5fd17d862ac28795756c47edb4764a256e69f7c2b'
MAGIC=b'SWAPT12\0'
HEADER=struct.Struct('>8sIIII')
META=('InRelease','Packages','SHA256SUMS','SHA256SUMS.asc')
LIM=(16384,128<<10,128<<10,8192)
MAX=40<<20
NAME=re.compile(r'[A-Za-z0-9+~._-]{1,180}')
H=re.compile(r'[a-f0-9]{64}')
F=os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK
ENV={'PATH':'/usr/bin:/bin','LC_ALL':'C'}
def req(ok,msg):
    if not ok:raise ValueError(msg)
def h(b):return hashlib.sha256(b).hexdigest()
def safe(n):
    req(type(n) is str and NAME.fullmatch(n) and '..' not in n,'Unsafe signed name')
    return n
def expected_names():
    v='7.2.9+spacewar'+BUILD+'-2'
    rows={n:v for n in ('linux-dtb-spacewar','linux-image-spacewar','spacewar-initramfs','spacewar-boot-manager',
                        'linux-dtb-spacewar-'+ABI,'linux-image-spacewar-'+ABI,'spacewar-initramfs-'+ABI,'spacewar-boot-'+ABI)}
    rows.update({n:'0.1.0-1+ci'+BUILD for n in ('spacewar-desktop','spacewar-hardware','spacewar-system')})
    rows.update({'spacewar-workstation':'0.1.1-1+ci'+BUILD,'spacewar-bootctrl':'0.2.2-3+ci'+BUILD})
    return rows
def signcheck(key,work):
    req(h(key)==KEY,'Different trust key')
    (work/'key.asc').write_bytes(key)
    cmd=['sqv','--keyring',work/'key.asc']
    got=sp.check_output(cmd+['--cleartext',work/'InRelease','--output',work/'Release'],env=ENV,timeout=60)
    req(got.decode('ascii').splitlines()==[PRIMARY],'Different signed InRelease authority')
    got=sp.check_output(cmd+[work/'SHA256SUMS.asc',work/'SHA256SUMS'],env=ENV,timeout=60)
    req(got.decode('ascii').splitlines()==[PRIMARY],'Different signed release manifest authority')
def plan(metadata,key,work,now=None):
    req(len(metadata)==len(META) and all(type(b) is bytes and 0<len(b)<=limit for b,limit in zip(metadata,LIM)),'Wrong metadata size')
    raw,pkgs,sums,_=metadata
    req((h(raw),h(pkgs),h(sums))==(I_HASH,P_HASH,S_HASH),'Not the matched immutable #12 identity')
    for n,b in zip(META,metadata):(work/n).write_bytes(b)
    signcheck(key,work)
    pp=email.parser.BytesParser()
    r=pp.parsebytes((work/'Release').read_bytes())
    req([r[k] for k in ('Origin','Suite','Architectures','Components','X-Spacewar-Generation')]==
        ['Debian-Spacewar','trixie-spacewar','arm64','main',GEN],'Wrong repository or generation')
    a,z=[parsedate_to_datetime(r[k]).timestamp() for k in ('Date','Valid-Until')]
    t=time.time() if now is None else now
    req(a-10<=t<z and 0<z-a<=21*86400,'Expired or unverifiable RTC; no install')
    index=[line.split()[:2] for line in r['SHA256'].splitlines() if line.split()[2:]==['main/binary-arm64/Packages']]
    req(index==[[h(pkgs),str(len(pkgs))]],'Signed Packages bytes disagree')
    sm={}
    for line in sums.decode('ascii').splitlines():
        val,n=line.split('  ')
        n=safe(n)
        req(n not in sm and H.fullmatch(val),'Invalid signed release SHA256SUMS')
        sm[n]=val
    expected=expected_names()
    out={}
    for row in pkgs.split(b'\n\n'):
        if not row.strip():continue
        p=pp.parsebytes(row)
        n,v,arch=[p[k] for k in ('Package','Version','Architecture')]
        if expected.get(n)!=v:continue
        f=safe(f'{n}_{v}_{arch}.deb')
        sha=p['SHA256'];sz=int(p['Size'])
        req(f not in out and arch=='arm64' and p['Filename']=='pool/main/'+f and
            H.fullmatch(sha) and 0<sz<=24<<20 and sm.get(f)==sha,'Unapproved package')
        out[f]=(sha,sz)
    req(len(out)==len(expected)==13 and set(out)=={n for n in sm if n.endswith('_arm64.deb')},
        'Incomplete or mismatched signed closure')
    req(sum(s for _,s in out.values())+HEADER.size+sum(map(len,metadata))<=MAX,'Target exceeds transport bound')
    return dict(sorted(out.items()))
def pread(fd,n,off):
    req(0<n<=MAX and off>=0,'Invalid stream range')
    out=bytearray()
    while len(out)<n:
        b=os.pread(fd,min(1<<20,n-len(out)),off+len(out))
        req(bool(b),'Truncated transport object')
        out.extend(b)
    return bytes(out)
def tmpfs(fd):
    # f_type is the first native long; oversized buffer accommodates both
    # supported native ABIs without computing a C fstatfs struct layout.
    req(os.uname().machine in {'aarch64','x86_64'},'Unreviewed Linux ABI')
    buf=(ctypes.c_long*32)()
    req(ctypes.CDLL(None,use_errno=True).fstatfs(fd,ctypes.byref(buf))==0 and
        buf[0]==0x01021994,'Receiver output is not verified RAM tmpfs')
def fsync_dir(p):
    fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY|F)
    try:os.fsync(fd)
    finally:os.close(fd)
def consume(input_fd,ram_directory,key):
    """Returns committed package-set path after complete verification, or raises.

    Input regular FD is supplied by the temporary transport. Retain no path to
    user storage; stream defined by exact count and no trailing bytes.
    """
    initial=os.fstat(input_fd)
    req(stat.S_ISREG(initial.st_mode) and initial.st_size<=MAX and initial.st_uid==os.geteuid()
        and not initial.st_mode&0o022,'Unsafe transport object')
    magic,*ns=HEADER.unpack(pread(input_fd,HEADER.size,0))
    req(magic==MAGIC and all(0<n<=mx for n,mx in zip(ns,LIM)),'Unexpected capsule header')
    d=Path(ram_directory).resolve(strict=True)
    req(d==Path(ram_directory) and d!=Path('/'),'Untrusted RAM destination')
    root=os.open(d,os.O_RDONLY|os.O_DIRECTORY|F)
    try:
        st=os.fstat(root)
        tmpfs(root)
        req(st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o700,'Untrusted RAM destination permissions')
        anchor=Path('/proc')/str(os.getpid())/'fd'/str(root)
        req(os.stat(anchor).st_ino==st.st_ino and os.stat(anchor).st_dev==st.st_dev,'RAM root descriptor changed')
        req(not os.path.lexists(anchor/'signed-current'),'A verified stage is already retained')
        p=HEADER.size;meta=[]
        for sz in ns:
            meta.append(pread(input_fd,sz,p));p+=sz
        with tempfile.TemporaryDirectory(prefix='.swapt-',dir=anchor) as temp:
            work=Path(temp)
            objects=plan(meta,key,work)
            req(p+sum(s for _,s in objects.values())==initial.st_size,'Truncated capsule or unexpected trailing data')
            out=work/'verified';out.mkdir(mode=0o700)
            for n,b in zip(META,meta):(out/n).write_bytes(b)
            for n,(sha,sz) in objects.items():
                b=pread(input_fd,sz,p);p+=sz
                req(h(b)==sha,'Transport DEB bytes do not match signed authority')
                with (out/n).open('xb') as f:
                    f.write(b);f.flush();os.fsync(f.fileno())
            final=os.fstat(input_fd)
            req((initial.st_dev,initial.st_ino,initial.st_size,initial.st_ctime_ns)==
                (final.st_dev,final.st_ino,final.st_size,final.st_ctime_ns),'Transport input changed')
            fsync_dir(out)
            libc=ctypes.CDLL(None,use_errno=True)
            req(libc.renameat2(-100,os.fsencode(out),root,b'signed-current',1)==0,'No-replace RAM stage commit failed')
            os.fsync(root)
        cur=os.lstat(d)
        req((cur.st_dev,cur.st_ino)==(st.st_dev,st.st_ino),'RAM stage path replacement; do not hand off')
        return d/'signed-current'
    finally:os.close(root)

#!/usr/bin/env python3
"""Generation selector for an authenticated cumulative Spacewar boot shim.

No boot partition, mkfs, resize, fastboot, device or reboot operations. The
caller owns a vetted outer ext4 mount and pinned signed-release authority,
and mounts only the FD returned by open_root(). Paths in untrusted receipts
are never executed. The state API intentionally has no CLI for a phone.
"""
import contextlib
import dataclasses
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat

O=os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK
GEN=re.compile(r'g-[a-f0-9]{64}')
ABI=re.compile(r'[0-9]+\.[0-9]+\.[0-9]+-spacewar[0-9]+')
UUID=re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
HASH=re.compile(r'[a-f0-9]{64}')
TRIALS=2
DEPLOY='.__spacewar_deploy'
READY_FIELDS={'format','generation','role','volume','running_abi','target_authority',
              'source_authority','package_manifest','systemd_sha256','modules_dep_sha256',
              'original_boot_sha256'}

class Refused(ValueError): pass
def need(ok,msg):
    if not ok: raise Refused(msg)
def key(x,rgx):
    need(type(x) is str and rgx.fullmatch(x),'malformed deployment identity')
    return x
def canonical(x):return (json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=True)+'\n').encode()
def digest(b):return hashlib.sha256(b).hexdigest()
def decode(raw):
    obj=json.loads(raw)
    need(type(obj) is dict and canonical(obj)==raw,'Metadata is not byte-canonical')
    return obj
def regular(fd,dev,uid,maxsize,exact_mode=None):
    s=os.fstat(fd)
    need(stat.S_ISREG(s.st_mode) and s.st_dev==dev and s.st_uid==uid and s.st_nlink==1 and
         not s.st_mode&0o022 and 0<s.st_size<=maxsize and
         (exact_mode is None or stat.S_IMODE(s.st_mode)==exact_mode),
         'Invalid staged file ownership, mount or size')
    return s
def read(fd,name,dev,uid,maxsize,mode=None):
    fd=os.open(name,O,dir_fd=fd)
    with os.fdopen(fd,'rb') as f:
        pre=regular(f.fileno(),dev,uid,maxsize,mode)
        b=f.read(maxsize+1)
        after=os.fstat(f.fileno())
        need(len(b)==pre.st_size and (pre.st_dev,pre.st_ino,pre.st_ctime_ns,pre.st_size)==
             (after.st_dev,after.st_ino,after.st_ctime_ns,after.st_size),'Read source changed')
        return b
@contextlib.contextmanager
def directory(parent,name,dev,uid,private=False):
    fd=os.open(name,O|os.O_DIRECTORY,dir_fd=parent)
    try:
        s=os.fstat(fd)
        need(s.st_dev==dev and s.st_uid==uid and not s.st_mode&0o022 and
             (not private or stat.S_IMODE(s.st_mode)==0o700),'Invalid staged directory')
        yield fd
    finally:
        os.close(fd)
@contextlib.contextmanager
def under(root,parts,dev,uid):
    with contextlib.ExitStack() as xs:
        fd=root
        for n in parts:fd=xs.enter_context(directory(fd,n,dev,uid))
        yield fd
def ready(obj):
    need(type(obj) is dict and obj.keys()==READY_FIELDS and obj['format']=='spacewar-ready-v1' and
         obj['role'] in {'candidate','fallback'},'Invalid ready receipt')
    for f,rgx in [('generation',GEN),('volume',UUID),('running_abi',ABI),
                  *[(n,HASH) for n in READY_FIELDS if n.endswith('sha256') or n.endswith('authority') or n=='package_manifest']]:
        key(obj[f],rgx)
    return obj
@dataclasses.dataclass(frozen=True)
class BootTicket:
    generation:str
    role:str
    receipt_sha256:str
    boot_id:str
    ledger_serial:int
@dataclasses.dataclass(frozen=True)
class Health:
    generation:str
    boot_id:str
    same_ext4:bool
    installed_signature_ok:bool
    user_wayland_render_ok:bool

class Selector:
    def __init__(self,outer_fd,volume,release_authority,running_abi):
        self.volume=key(volume,UUID)
        self.authority=key(release_authority,HASH)
        self.abi=key(running_abi,ABI)
        self.state_name='selector-'+self.authority+'.json'
        s=os.fstat(outer_fd)
        need(stat.S_ISDIR(s.st_mode) and s.st_uid==os.geteuid() and not s.st_mode&0o022,'Unsafe outer volume')
        self.outer=os.dup(outer_fd)
        self.uid,self.dev=s.st_uid,s.st_dev
    def __enter__(self):return self
    def __exit__(self,*args):os.close(self.outer)
    @contextlib.contextmanager
    def layout(self):
        with directory(self.outer,DEPLOY,self.dev,self.uid,True) as d,              directory(d,'roots',self.dev,self.uid,True) as roots,              directory(d,'receipts',self.dev,self.uid,True) as receipts:
            yield d,roots,receipts
    @contextlib.contextmanager
    def lock(self,d):
        fd=os.open('selector.lock',O,dir_fd=d)
        try:
            regular(fd,self.dev,self.uid,16,0o600)
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)
    def pair(self,d):
        s=decode(read(d,self.state_name,self.dev,self.uid,5120,0o600))
        need(s.keys()=={'format','volume','authority','abi','candidate','fallback','pending','attempts','serial','last_boot'} and
             s['format']=='spacewar-selector-v1' and s['volume']==self.volume and s['authority']==self.authority and s['abi']==self.abi,
             'Selector does not bind to authenticated runtime, ABI and volume')
        need(type(s['pending']) is bool and type(s['attempts']) is type(s['serial']) is int and
             0<=s['attempts']<=TRIALS and 0<=s['serial']<2**32-1 and s['candidate']!=s['fallback'],'Invalid selector state')
        for side in ('candidate','fallback'):
            need(type(s[side]) is list and len(s[side])==2,'Selector receipt entry malformed')
            key(s[side][0],GEN);key(s[side][1],HASH)
        need(s['candidate'][0]!=s['fallback'][0],'Candidate overlaps fallback')
        if s['last_boot'] is not None:key(s['last_boot'],UUID)
        return s
    def receipt(self,receipts,roots,s,side,*,pinned_pid1=True):
        n,h=s[side]
        raw=read(receipts,n+'.json',self.dev,self.uid,8192,0o600)
        need(digest(raw)==h,'Selector points to different root receipt')
        r=ready(decode(raw))
        need((r['generation'],r['role'],r['volume'],r['running_abi'],r['target_authority'])==
             (n,side,self.volume,self.abi,self.authority),'Receipt binds different generation, role, ABI or source')
        with directory(roots,n,self.dev,self.uid) as root:
            need(stat.S_IMODE(os.fstat(root).st_mode)==0o755,'Normal user cannot traverse generation root')
            with under(root,('etc',),self.dev,self.uid) as etc:
                need(read(etc,'spacewar-release',self.dev,self.uid,64)==b'SPACEDEB13\n','Generation is not Debian-Spacewar')
            with under(root,('usr','lib','systemd'),self.dev,self.uid) as sys:
                data=read(sys,'systemd',self.dev,self.uid,16<<20)
                need(data[:6]==b'\x7fELF\x02\x01' and data[18:20]==b'\xb7\x00' and
                     (not pinned_pid1 or digest(data)==r['systemd_sha256']),'Wrong Arm64 PID1 bytes')
            with under(root,('usr','lib','modules',self.abi),self.dev,self.uid) as mods:
                data=read(mods,'modules.dep',self.dev,self.uid,16<<20)
                need(digest(data)==r['modules_dep_sha256'],'Wrong modules for currently running ABI')
            for n2 in ('home','root','srv'):
                with directory(root,n2,self.dev,self.uid) as holder:
                    need(not os.listdir(holder),'Unexpected user data under a staged bind target')
            return r,os.dup(root)
    def write(self,d,s):
        temporary='.selector-'+secrets.token_hex(16)
        f=os.open(temporary,os.O_EXCL|os.O_CREAT|os.O_WRONLY|os.O_CLOEXEC|os.O_NOFOLLOW,0o600,dir_fd=d)
        try:
            with os.fdopen(f,'wb') as out:
                out.write(canonical(s));out.flush();os.fsync(out.fileno())
            os.replace(temporary,self.state_name,src_dir_fd=d,dst_dir_fd=d)
            os.fsync(d)
        finally:
            try:os.unlink(temporary,dir_fd=d)
            except FileNotFoundError:pass
    def arm(self,candidate,fallback):
        """Install the next release ledger independently of any existing ABI."""
        need(type(candidate) is type(fallback) is list and len(candidate)==len(fallback)==2 and
             candidate[0]!=fallback[0],'Invalid generation pair')
        for n,h in (candidate,fallback): key(n,GEN);key(h,HASH)
        provisional=dict(format='spacewar-selector-v1',volume=self.volume,authority=self.authority,abi=self.abi,
                         candidate=candidate,fallback=fallback,pending=True,attempts=0,serial=0,last_boot=None)
        with self.layout() as (d,roots,receipts),self.lock(d):
            try: self.pair(d)
            except FileNotFoundError: pass
            else: raise Refused('A ledger already exists for this release; do not overwrite its trial history')
            a,fa=self.receipt(receipts,roots,provisional,'candidate')
            try:
                b,fb=self.receipt(receipts,roots,provisional,'fallback')
                try:
                    need((a['source_authority'],a['original_boot_sha256'])==
                         (b['source_authority'],b['original_boot_sha256']),'No shared attested fallback provenance')
                    self.write(d,provisional)
                finally:os.close(fb)
            finally:os.close(fa)

    def choose(self,boot_id):
        """Return (ticket, open root FD) and durably reserve at most one trial."""
        key(boot_id,UUID)
        with self.layout() as (d,roots,receipts),self.lock(d):
            s=self.pair(d)
            fallback,other=self.receipt(receipts,roots,s,'fallback')
            choice=None
            try:
                if not(s['pending'] and s['attempts']>=TRIALS and s['last_boot']!=boot_id):
                    try:
                        candidate,fd=self.receipt(receipts,roots,s,'candidate',pinned_pid1=s['pending'])
                        choice=fd
                        need((candidate['source_authority'],candidate['original_boot_sha256'])==
                             (fallback['source_authority'],fallback['original_boot_sha256']),
                             'Different source for fallback and candidate')
                    except (Refused, FileNotFoundError, OSError):
                        if choice is not None: os.close(choice);choice=None
                side='candidate' if choice is not None else 'fallback'
                if side=='candidate' and s['pending'] and s['last_boot']!=boot_id:
                    s.update(attempts=s['attempts']+1,last_boot=boot_id,serial=s['serial']+1)
                    try:self.write(d,s)
                    except OSError:
                        os.close(choice);choice=None;side='fallback'
                if side=='candidate':
                    r,ret=candidate,choice;choice=None
                else:
                    r,ret=fallback,other;other=None
                return BootTicket(r['generation'],side,s[side][1],boot_id,s['serial']),ret
            finally:
                if choice is not None: os.close(choice)
                if other is not None: os.close(other)

    def healthy(self,ticket,evidence):
        """Accept only evidence validated by the authenticated health service."""
        need(type(ticket) is BootTicket and type(evidence) is Health and ticket.role=='candidate' and
             all(x is True for x in (evidence.same_ext4,evidence.installed_signature_ok,evidence.user_wayland_render_ok)) and
             ticket.generation==evidence.generation and ticket.boot_id==evidence.boot_id,'Physical health is unproven')
        with self.layout() as (d,roots,receipts),self.lock(d):
            s=self.pair(d)
            need(s['pending'] and s['last_boot']==ticket.boot_id and s['serial']==ticket.ledger_serial and
                 s['candidate']==[ticket.generation,ticket.receipt_sha256],'Stale/foreign boot health evidence')
            r,fd=self.receipt(receipts,roots,s,'candidate')
            os.close(fd)
            s.update(pending=False,serial=s['serial']+1)
            self.write(d,s)

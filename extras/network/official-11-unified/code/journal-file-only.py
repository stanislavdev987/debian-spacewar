"""Spacewar temporary update transaction rehearsal. Regular test files only."""
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

PRIMARY = 'E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A'
KNOWN_MANIFEST = 'f450c2483e922b1167c67e62d002b0517ccb9c96a42c9c5229446e06c25adfd1'
OLD11_ABI = '7.2.9-spacewar50016600421'
PHASES = ('staged','packages-writing','packages-verified','boot-write-intent','boot-verified',
          'rollback-write-intent','boot-rolled-back')
DEB_NAME = re.compile(r'[a-z0-9][a-z0-9.-]*_[a-zA-Z0-9+~.-]+_arm64\.deb')
CHUNK = 1 << 20


def need(v, msg):
    if not v:
        raise ValueError(msg)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def open_regular(p, flags=os.O_RDONLY):
    fd = os.open(p, flags | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, 0o600)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        os.close(fd)
        raise ValueError('not an ordinary single-link test file')
    return fd


def exact_read(p, cap):
    with os.fdopen(open_regular(p), 'rb') as f:
        n = os.fstat(f.fileno()).st_size
        need(n <= cap, 'file too large')
        data=f.read(cap+1)
        need(len(data)==n, 'short/changed regular file')
        return data


def package_names(abi):
    version=abi.replace('-spacewar','+spacewar')+'-2'
    out={}
    for stem in ('linux-dtb-spacewar','linux-image-spacewar','spacewar-initramfs'):
        out[stem]=version
        out[stem+'-'+abi]=version
    out['spacewar-boot-'+abi]=version
    out['spacewar-boot-manager']=version
    for stem in ('spacewar-desktop','spacewar-hardware','spacewar-system'):
        out[stem]='0.1.0-1+ci'+abi.split('-spacewar')[1]
    out['spacewar-bootctrl']='0.2.2-3+ci'+abi.split('-spacewar')[1]
    out['spacewar-workstation']='0.1.1-1+ci'+abi.split('-spacewar')[1]
    return frozenset(f'{k}_{v}_arm64.deb' for k,v in out.items())


def release_plan(root, key, *, primary=PRIMARY, expected=KNOWN_MANIFEST, abi=OLD11_ABI):
    """Verify exact pinned bytes/signing primary before treating any DEB as input."""
    plain=exact_read(root/'SHA256SUMS',32<<10)
    sig=exact_read(root/'SHA256SUMS.asc',16<<10)
    certificate=exact_read(key,16<<10)
    need(sha(plain)==expected, 'wrong immutable release manifest')
    # Verify an immutable copy, not concurrently replaceable caller paths.
    with tempfile.TemporaryDirectory(prefix='sw11-pgp-') as name:
        d=Path(name)
        for f,b in [('manifest',plain),('signature',sig),('public.asc',certificate)]:
            (d/f).write_bytes(b)
        signer=subprocess.check_output(['sqv','--keyring',str(d/'public.asc'),str(d/'signature'),
                                        str(d/'manifest')],timeout=30).decode().splitlines()
        need(signer==[primary], 'wrong project signing primary')
    parsed={}
    for row in plain.decode('ascii').splitlines():
        m=re.fullmatch(r'([a-f0-9]{64})  ([a-zA-Z0-9][a-zA-Z0-9_.+~-]*)',row)
        need(m and m[2] not in parsed, 'invalid/duplicate manifest record')
        parsed[m[2]]=m[1]
    debs={n:h for n,h in parsed.items() if DEB_NAME.fullmatch(n)}
    need(set(debs)==package_names(abi), '13 exact ARM64 packages required')
    return debs


def sync_dir(p):
    fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try: os.fsync(fd)
    finally: os.close(fd)


def atomic(p, data):
    nm=None
    try:
        with tempfile.NamedTemporaryFile(dir=p.parent,prefix='txn-file-',delete=False) as f:
            nm=Path(f.name);f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(nm,p);sync_dir(p.parent)
    finally:
        if nm and nm.exists(): nm.unlink()


def stage_exact(root, dest, plan):
    """Stream fully verified DEB inputs into an atomically published private directory.

    Only the data protocol; no dpkg invocation and no disk/partition paths.
    Caller holds the updater lease, with a production release_plan already verified.
    """
    need(len(plan)==13 and all(DEB_NAME.fullmatch(n) and re.fullmatch('[a-f0-9]{64}',h)
                               for n,h in plan.items()),'staging expects exactly 13 pinned DEBs')
    st=dest.parent.lstat()
    need(stat.S_ISDIR(st.st_mode) and st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o700,
         'staging directory is not private')
    if os.path.lexists(dest):
        verify_stage(dest,plan)
        return dest
    tmp=Path(tempfile.mkdtemp(dir=dest.parent,prefix='unsigned-incoming-'))
    try:
        for name,expected in sorted(plan.items()):
            verified_deb(root/name,expected,target=tmp/name)
        atomic(tmp/'verified.json',plan_bytes(plan))
        sync_dir(tmp)
        os.rename(tmp,dest)
        sync_dir(dest.parent)
        return dest
    finally:
        if os.path.lexists(tmp):
            for f in tmp.iterdir(): f.unlink()
            tmp.rmdir()


def plan_bytes(plan):
    return (json.dumps(plan,sort_keys=True,separators=(',',':'))+'\n').encode()


def verified_deb(p, expected, target=None):
    cap=32<<20
    h=hashlib.sha256()
    with os.fdopen(open_regular(p),'rb') as f:
        n=os.fstat(f.fileno()).st_size
        need(0<n<=cap,'package size outside exact target budget')
        def read_data(w=None):
            copied=0
            for b in iter(lambda: f.read(CHUNK),b''):
                copied+=len(b)
                need(copied<=cap,'package grew while reading')
                h.update(b)
                if w:
                    w.write(b)
            need(copied==n and h.hexdigest()==expected,'DEB source digest mismatch: '+p.name)
        if target is None:
            read_data()
        else:
            with os.fdopen(os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),'wb') as w:
                read_data(w)
                w.flush();os.fsync(w.fileno())


def verify_stage(dest, plan):
    st=dest.lstat()
    need(stat.S_ISDIR(st.st_mode) and st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o700,
         'cached staging directory is not private')
    need({p.name for p in dest.iterdir()}==set(plan)|{'verified.json'} and
         exact_read(dest/'verified.json',16<<10)==plan_bytes(plan),'staged package lock changed')
    for n,h in sorted(plan.items()):
        verified_deb(dest/n,h)


@dataclass(frozen=True)
class Boot:
    length: int
    digest: str
    abi: str

    def matches(self, data, capacity):
        return (len(data)==capacity and 0<self.length<=capacity
                and sha(data[:self.length])==self.digest
                and data.count(0,self.length)==capacity-self.length)


class Reference:
    """File-backed journal/commit protocol. Calling code must attest target and package state."""
    def __init__(self, state, medium, old, target, payload, capacity, identity, release_hash,
                 revalidate, install, verify_packages, checkpoint=lambda _:None):
        self.state,self.medium,self.old,self.target=state,medium,old,target
        self.payload,self.capacity,self.identity=payload,capacity,identity
        self.release_hash=release_hash
        self.revalidate,self.install,self.verify_packages=revalidate,install,verify_packages
        self.cut=checkpoint
        # The test accepts regular files only; a real target needs fixed UFS/PARTUUID/B checks.
        st=state.lstat()
        need(stat.S_ISDIR(st.st_mode) and st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o700,
             'state directory is not private')
        need(len(payload)==target.length and sha(payload)==target.digest and
             old.abi!=target.abi and old.digest!=target.digest and len(release_hash)==64, 'wrong target')
        self.seed=dict(identity=identity,release=release_hash,old=old.digest,new=target.digest)
        self.old_path=state/'old.boot'
        self.state_path=state/'journal.json'
        self.guard_path=state/'lock'

    def read(self):
        return exact_read(self.medium,self.capacity)

    def verify_identity(self):
        self.revalidate(self.identity,self.release_hash)

    def guard(self):
        fd=open_regular(self.guard_path,os.O_RDWR|os.O_CREAT)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            return fd
        except BaseException:
            os.close(fd)
            raise

    def mark(self, phase):
        atomic(self.state_path,(json.dumps(dict(self.seed,phase=phase),sort_keys=True)+'\n').encode())
        self.cut('journal:'+phase)

    def phase(self):
        if not os.path.lexists(self.state_path):
            return None
        row=json.loads(exact_read(self.state_path,4096))
        need(isinstance(row,dict) and set(row)==set(self.seed)|{'phase'}
             and all(row[k]==v for k,v in self.seed.items()) and row['phase'] in PHASES,'wrong journal')
        return row['phase']

    def label(self):
        b=self.read()
        if self.old.matches(b,self.capacity): return 'old'
        if self.target.matches(b,self.capacity): return 'target'
        raise ValueError('unknown/torn boot bytes: do not infer, erase, or auto-reboot')

    def validate_backup(self):
        b=exact_read(self.old_path,self.capacity)
        need(len(b)==self.old.length and sha(b)==self.old.digest, 'rollback copy is not exact')
        return b

    def write(self, data):
        # A power loss can interrupt this sole boot copy. No reboot is called here.
        length=max(self.old.length,self.target.length)
        data=data.ljust(length,b'\0')
        fd=open_regular(self.medium,os.O_RDWR|os.O_DSYNC)
        try:
            need(os.fstat(fd).st_size==self.capacity,'test medium geometry changed')
            n=len(data)//2
            need(os.pwrite(fd,data[:n],0)==n,'short first write')
            self.cut('boot:partial')
            need(os.pwrite(fd,data[n:],n)==len(data)-n,'short second write')
            os.fsync(fd)
            self.cut('boot:durable-before-journal')
        finally: os.close(fd)

    def advance(self):
        lock=self.guard()
        try:
            self.verify_identity()
            p=self.phase()
            if p is None:
                b=self.read()
                need(self.old.matches(b,self.capacity),'unknown/dirty starting boot')
                old=b[:self.old.length]
                if os.path.lexists(self.old_path):
                    need(self.validate_backup()==old,'stale rollback data')
                else:
                    atomic(self.old_path,old)
                    self.cut('rollback:copy-durable')
                self.mark('staged');p='staged'
            self.validate_backup()
            want=self.label()  # refuse any unrecognized bytes even on resume
            if p in ('staged','packages-writing','packages-verified'):
                need(want=='old','boot changed before packages were verified')
            if p in ('staged','packages-writing'):
                if p=='staged': self.mark('packages-writing')
                self.install()  # must enforce exact signed copies and handle a partial dpkg transaction
                self.verify_packages()
                self.cut('packages:verified-before-journal')
                self.mark('packages-verified');p='packages-verified'
            if p=='packages-verified':
                self.verify_identity()
                self.verify_packages()  # validate both ABI bundles before any raw media write
                self.mark('boot-write-intent');p='boot-write-intent'
            if p=='boot-write-intent':
                self.verify_identity()
                self.verify_packages()
                if self.label()=='old': self.write(self.payload)
                need(self.label()=='target','new image readback failed')
                self.mark('boot-verified');p='boot-verified'
            if p=='boot-verified':
                need(self.label()=='target','boot verified journal/media mismatch')
                return p
            raise ValueError('rollback transaction is separate; no implicit upgrade repeat')
        finally: os.close(lock)

    def rollback_boot(self):
        lock=self.guard()
        try:
            self.verify_identity()
            p=self.phase()
            need(p in ('boot-verified','rollback-write-intent','boot-rolled-back'),
                 'rollback of a boot image requires prior successful install')
            old=self.validate_backup()
            self.verify_packages()  # also attest old modules/initramfs; does not downgrade userspace
            actual=self.label()
            if p=='boot-rolled-back':
                need(actual=='old','rolled-back journal/media mismatch')
                return p
            if p=='boot-verified':
                need(actual=='target','upgrade journal/media mismatch')
                self.mark('rollback-write-intent')
            if actual=='target': self.write(old)
            need(self.label()=='old','rollback readback failed')
            self.mark('boot-rolled-back')
            return 'boot-rolled-back'
        finally: os.close(lock)

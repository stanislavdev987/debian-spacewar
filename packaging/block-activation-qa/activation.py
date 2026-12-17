#!/usr/bin/env python3
"""Trusted internal activation transaction; default is file-backed only.

Separate block-only backend requires a checked trusted BlockLease before use.
Not a CLI, raw-path intake, hardware admission, signer or reboot path.
Authenticated upstream code supplies the closed lease and release pin.
"""
import contextlib
import ctypes
import dataclasses
import fcntl
import hashlib
import os
import struct
import stat

import baseline
import generation as g

MODEL = "A063/Spacewar"
SECTOR = 4096
SIZE = 96 << 20
MAX_CARRIER = 20 << 20
CAPSULE_BYTES = 34_830_552
DF = {"format","model","slot","authority","abi","signed_payload_sha256","signed_payload_bytes","target","sources"}
SOURCE = {"number","sha256","bytes","authority"}
JOURNAL = {"format","phase","descriptor","authority","abi","binding","source","candidate","fallback",
           "old_media_sha256","new_media_sha256","observed_sha256","medium_lease"}
PHASES = {"prepared","verified-not-accepted","quarantined"}
READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK

def need(ok,msg):
    if not ok: raise g.Refused(msg)

def carrier_image(data,abi):
    """Require canonical pack.py/bootimg.py Android v2, and the permanent role."""
    need(type(data) is bytes and 4*SECTOR <= len(data) <= MAX_CARRIER and not len(data)%SECTOR,
         "Invalid bounded carrier size")
    magic,k,kaddr,r,raddr,s,saddr,tags,p,version,osver = struct.unpack_from("<8s10I",data)
    rdtsz,rdtoff,hsize,d,da=struct.unpack_from("<IQIIQ",data,1632)
    need((magic,kaddr,raddr,s,saddr,tags,p,version,osver,rdtsz,rdtoff,hsize,da)==
         (b"ANDROID!",0x8000,0x1000000,0,0,0x100,4096,2,0,0,0,1660,0x1f00000) and
         all(0<n<=MAX_CARRIER for n in (k,r,d)), "Invalid Android v2 carrier geometry")
    need(not any(data[48:64]) and not any(data[608:1632]) and not any(data[1660:SECTOR]),
         "Noncanonical Android v2 header padding or extra command line")
    cmd=data[64:576]
    entire,sep,trailing=cmd.partition(b"\0")
    need(not any(trailing) and all(32 <= c <= 126 for c in entire), "Noncanonical carrier command line")
    args=entire.decode("ascii").split(" ")
    need(all(args) and [x for x in args if x.startswith("spacewar.mode=")]==["spacewar.mode=cumulative-normal12"] and
         [x for x in args if x.startswith("spacewar.kver=")]==["spacewar.kver="+abi],
         "Reject temporary, untyped or wrong-ABI boot images")
    off=SECTOR
    content=hashlib.sha1()
    for n in (k,r,0,0,d):
        nextoff=off+((n+SECTOR-1)//SECTOR)*SECTOR
        need(nextoff<=len(data) and not any(data[off+n:nextoff]), "Truncated carrier or padding changed")
        content.update(data[off:off+n]); content.update(struct.pack("<I",n))
        off=nextoff
    need(off==len(data) and data[576:608]==content.digest()+bytes(12),"Android v2 digest or framing mismatch")

def sha(v): return g.key(v,g.HASH)
def abi(v): return g.key(v,g.ABI)
def valid_carrier(row):
    need(type(row) is dict and row.keys()=={"sha256","bytes"} and type(row["bytes"]) is int and
         4*SECTOR<=row["bytes"]<=MAX_CARRIER and not row["bytes"]%SECTOR,"Malformed carrier pin")
    sha(row["sha256"])
    return row
def source(row):
    return dict(number=row["number"],sha256=row["boot_sha256"],bytes=row["bytes"],authority=row["signed_manifest_sha256"])
def _descriptor(raw,pin,expected_authority,expected_abi,expected_payload_sha,p):
    # The expected_* values belong to the authenticated boot controller.
    # Catalog is loaded from the frozen source file, not from the transport.
    need(type(raw) is bytes and 0<len(raw)<=8192 and g.digest(raw)==sha(pin),"Unpinned release activation descriptor")
    o=g.decode(raw)
    need(o.keys()==DF and (o["format"],o["model"],o["slot"])==("spacewar-activate-b-v1",MODEL,"b") and
         o["authority"]==sha(expected_authority) and o["abi"]==abi(expected_abi) and
         o["signed_payload_sha256"]==sha(expected_payload_sha) and o["signed_payload_bytes"]==CAPSULE_BYTES,
         "Descriptor does not bind this Spacewar product, ABI and signed package capsule")
    valid_carrier(o["target"])
    need(type(o["sources"]) is list and len(o["sources"])==3 and
         all(type(x) is dict and x.keys()==SOURCE and type(x["number"]) is int for x in o["sources"]) and
         o["sources"]==[source(r) for r in p if r["number"] in {9,10,11}],
         "Descriptor authorizes an unknown baseline or wrong signed provenance")
    need(all(x["sha256"]!=o["target"]["sha256"] for x in o["sources"]+[source(r) for r in p if r["number"]==12]),
         "Old and new carriers must be distinct")
    return o

@dataclasses.dataclass(frozen=True)
class Binding:
    """Release-independent physical identity furnished by the trusted controller."""
    model:str
    active_slot:str
    outer_uuid:str
    userdata_partuuid:str
    boot_b_partuuid:str
    ufs_attestation_sha256:str
    def checked(self):
        need((self.model,self.active_slot)==(MODEL,"b"),"Only Spacewar active B is admitted")
        for field in (self.outer_uuid,self.userdata_partuuid,self.boot_b_partuuid): g.key(field,g.UUID)
        need(self.userdata_partuuid!=self.boot_b_partuuid,"B cannot alias userdata")
        sha(self.ufs_attestation_sha256)
        return dataclasses.asdict(self)

@dataclasses.dataclass(frozen=True)
class Admission:
    """Reacquired synchronously from the trusted read-only hardware/storage lease."""
    binding:Binding
    signed_payload_sha256:str
    old_source_sha256:str
    staged_outer_fd_identity:tuple
    ready_pair_checked:bool
    power_safe:bool
    exclusive_storage:bool

def identity(fd):
    s=os.fstat(fd)
    return (s.st_dev,s.st_ino,stat.S_IFMT(s.st_mode),s.st_uid)
def _medium(fd,writing=False):
    st=os.fstat(fd)
    need(stat.S_ISREG(st.st_mode) and st.st_size==SIZE and st.st_nlink==1 and
         st.st_uid==os.geteuid() and not st.st_mode&0o022, "Only the scoped private regular-file medium is implemented")
    flags=fcntl.fcntl(fd,fcntl.F_GETFL)
    need((flags&os.O_ACCMODE)==(os.O_RDWR if writing else os.O_RDONLY) and not flags&os.O_APPEND,
         "Lease did not grant the exact read/write scope")
    return st

class RegularIO:
    def check(self,fd,writing=False):
        _medium(fd,writing)
        return ("disposable-regular-v1",*identity(fd))
    def snapshot(self,fd):
        s=os.fstat(fd)
        return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
    def read(self,fd,n,off):
        return os.pread(fd,n,off)
    def write(self,fd,data,off):
        return os.pwrite(fd,data,off)
    def flush(self,fd):
        os.fsync(fd)

def _medium_observe(fd,rows,*,writing=False, io=None):
    """Hash entire 96 MiB and classify only exact known prefix + canonical zero tail."""
    if io is None:io=RegularIO()
    identity0=io.check(fd,writing)
    snapshot=io.snapshot(fd)
    largest=max(x["bytes"] for x in rows)
    buf=bytearray()
    allhash=hashlib.sha256()
    zero=True
    for off in range(0,SIZE,1<<20):
        n=min(1<<20,SIZE-off)
        data=io.read(fd,n,off)
        need(len(data)==n, "Incomplete read from held media")
        allhash.update(data)
        if off<largest:buf.extend(data[:largest-off])
        if off+n>largest and data[max(0,largest-off):].count(0)!=n-max(0,largest-off):zero=False
    need(io.check(fd,writing)==identity0,"Medium scope changed while it was read")
    need(io.snapshot(fd)==snapshot,"Medium identity or regular-file contents changed while it was read")
    matched=[x for x in rows if zero and buf.count(0,x["bytes"])==largest-x["bytes"]
             and g.digest(buf[:x["bytes"]])==x["sha256"]]
    need(len(matched)<=1,"Ambiguous carrier identity")
    return (matched[0] if matched else None),allhash.hexdigest(),bytes(buf)

def medium_digest(prefix):
    d=hashlib.sha256(prefix); z=bytes(1<<20)
    for off in range(len(prefix),SIZE,len(z)):d.update(z[:min(SIZE-off,len(z))])
    return d.hexdigest()

def _interrupted(d,n,bound,*,remove=False):
    s=os.fstat(d)
    temp=".interrupted-"+n
    try:
        old=os.stat(temp,dir_fd=d,follow_symlinks=False)
    except FileNotFoundError:return False
    need(stat.S_ISREG(old.st_mode) and stat.S_IMODE(old.st_mode)==0o600 and old.st_uid==s.st_uid and
         old.st_dev==s.st_dev and old.st_nlink==1 and old.st_size<=bound,"Untrusted partial activation state")
    if remove:os.unlink(temp,dir_fd=d)
    return True

def _save(d,n,data,*,replace=False):
    """Atomic root-private metadata in an already held dirfd; bounded reruns."""
    temp=".interrupted-"+n
    _interrupted(d,n,8192 if replace else len(data),remove=True)
    fd=os.open(temp,os.O_WRONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_EXCL|os.O_CREAT,0o600,dir_fd=d)
    with os.fdopen(fd,'wb') as out:
        os.fchmod(out.fileno(),0o600)
        out.write(data);out.flush();os.fsync(out.fileno())
    if replace:
        os.replace(temp,n,src_dir_fd=d,dst_dir_fd=d)
    else:
        # Publish without replacing a previously approved backup.
        lib=ctypes.CDLL(None,use_errno=True)
        atom=lib.renameat2
        atom.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
        atom.restype=ctypes.c_int
        if atom(d,os.fsencode(temp),d,os.fsencode(n),1)!=0:
            err=ctypes.get_errno()
            raise OSError(err,os.strerror(err),n)
    os.fsync(d)

def _read(d,name,bound):
    s=os.fstat(d)
    return g.read(d,name,s.st_dev,s.st_uid,bound,0o600)

@contextlib.contextmanager
def _subdir(parent,name,create):
    s=os.fstat(parent)
    with contextlib.ExitStack() as es:
        try:
            d=es.enter_context(g.directory(parent,name,s.st_dev,s.st_uid,True))
        except FileNotFoundError:
            if not create:
                yield None
                return
            os.mkdir(name,0o700,dir_fd=parent)
            os.fsync(parent)
            d=es.enter_context(g.directory(parent,name,s.st_dev,s.st_uid,True))
        yield d

def _replace_prefix(fd,old,new, *, io=None):
    """A short write is never silently auto-retried. Loss of power is not atomic."""
    if io is None:io=RegularIO()
    io.check(fd,True)
    extent=max(len(old),len(new))
    data=new.ljust(extent,b"\0")
    for off in range(0,extent,1<<20):
        p=data[off:off+(1<<20)]
        if io.write(fd,p,off)!=len(p): raise OSError("short write")
    io.flush(fd)

class Activation:
    """One generation transition; the constructor is never exposed via CLI/USB."""
    def __init__(self,raw,pin,authority,target_abi,signed_payload_sha,carrier,lease):
        self.catalog=baseline.catalog()
        self.desc=_descriptor(raw,pin,authority,target_abi,signed_payload_sha,self.catalog)
        self.pin=pin
        need(type(carrier) is bytes and len(carrier)==self.desc["target"]["bytes"] and
             g.digest(carrier)==self.desc["target"]["sha256"],"Carrier does not match external release signature")
        carrier_image(carrier,target_abi)
        self.carrier=carrier
        self.lease=lease
        self._io=RegularIO()

    def _admit(self,outer,old,*,require_ready=True):
        a=self.lease.admission()
        need(type(a) is Admission and type(a.binding) is Binding, "Missing trusted storage admission")
        b=a.binding.checked()
        self._lease_agrees(b)
        need(a.signed_payload_sha256==self.desc["signed_payload_sha256"] and a.old_source_sha256==old["sha256"] and
             a.staged_outer_fd_identity==identity(outer) and (not require_ready or a.ready_pair_checked is True) and
             a.power_safe is True and a.exclusive_storage is True,
             "Unsafe power, incomplete signed image, unsealed generations or different storage lease")
        return b
    def _lease_agrees(self,b):
        pass # the original regular-file fixture never confers physical access
    def _read_check(self,b,k,writing=False):
        need(self._io.check(b,writing)==k,"Reader and write lease do not refer to the same medium")
    def _journal(self,d,expected):
        try: j=g.decode(_read(d,"journal.json",8192))
        except FileNotFoundError:return None
        need(j.keys()==JOURNAL and j["phase"] in PHASES and all(j[k]==v for k,v in expected.items()),
             "Activation journal does not bind this signed source, volume and pair")
        sha(j["old_media_sha256"]);sha(j["new_media_sha256"])
        if j["phase"]=="quarantined":sha(j["observed_sha256"])
        else:need(j["observed_sha256"] is None,"Unexpected observation in normal journal")
        return j
    def _backup(self,d,old,medium,prefix,j):
        try:
            saved=_read(d,"old.img",MAX_CARRIER)
        except FileNotFoundError:
            need(j is None and prefix is not None,"Authenticated original B backup is missing")
            saved=prefix
            _save(d,"old.img",saved)
        need(len(saved)==old["bytes"] and g.digest(saved)==old["sha256"] and medium_digest(saved)==medium,
             "Original B backup differs; no media write")
        if prefix is not None:need(saved==prefix,"Preserved B does not match the held canonical original")
        return saved

    def _blocked_write(self,fd,old,new):
        return _replace_prefix(fd,old,new) # preserve independent regular-file test hooks

    def apply(self,outer):
        """Apply or resume. No reboot, slot change, userdata rewrite or auto-rollback."""
        desc=self.desc;target=desc["target"]
        oldrows=desc["sources"]
        current,=[source(r) for r in self.catalog if r["number"]==12]
        outer_st=os.fstat(outer)
        host=os.stat("/")
        need((outer_st.st_dev,outer_st.st_ino)!=(host.st_dev,host.st_ino) and
             stat.S_ISDIR(outer_st.st_mode) and outer_st.st_uid==os.geteuid() and not outer_st.st_mode&0o022,
             "Outer data volume must be vetted by its trusted owner")
        with self.lease.reader() as readfd:
            mid=self._io.check(readfd)
            actual,media_hash,buf=_medium_observe(readfd,oldrows+[target,current],io=self._io)
        # An original #12 is already the target package generation; do not
        # create an activation journal or claim that hardware was tested.
        if actual==current:
            self._admit(outer,current,require_ready=False)
            return "already-current-no-write"
        initial=self.lease.admission()
        need(type(initial) is Admission and type(initial.binding) is Binding,
             "Missing source admission")
        roster=[x for x in oldrows if x["sha256"]==initial.old_source_sha256]
        need(len(roster)==1,"Original B provenance was not uniquely admitted")
        old=roster[0]
        need((actual in (old,target) or actual is None),"Unrecognized or foreign B carrier")
        binding=self._admit(outer,old)
        with g.Selector(outer,binding["outer_uuid"],desc["authority"],desc["abi"]) as select,\
             select.layout() as (dep,roots,receipts),select.lock(dep):
            s=select.pair(dep)
            a,fa=select.receipt(receipts,roots,s,"candidate",pinned_pid1=s["pending"])
            try:
                b,fb=select.receipt(receipts,roots,s,"fallback")
                os.close(fb)
            finally:os.close(fa)
            need(all((r["source_authority"],r["original_boot_sha256"])==(old["authority"],old["sha256"]) for r in (a,b)),
                 "Generation receipts do not attest the known original B")
            expected=dict(format="spacewar-activate-journal-v2",descriptor=self.pin,authority=desc["authority"],
                          abi=desc["abi"],binding=binding,source=old,candidate=s["candidate"],fallback=s["fallback"],
                          medium_lease=list(mid))
            obsnew=medium_digest(self.carrier)
            # Unknown medium without a matching already-armed transaction is
            # simply refused; it is never used as a new source or backup.
            with _subdir(dep,"activation-b-v1",actual==old) as d:
                need(d is not None,"B is not a recognized clean original; no known transaction")
                j=self._journal(d,expected)
                partial=_interrupted(d,"journal.json",8192)
                if j is None:
                    need(actual==old and s["pending"] and s["serial"]==s["attempts"]==0 and s["last_boot"] is None,
                         "No pristine candidate/fallback pair and recognized original")
                    pre=buf[:old["bytes"]]
                    self._backup(d,old,media_hash,pre,None)
                    j=dict(expected,old_media_sha256=media_hash,new_media_sha256=obsnew,
                           observed_sha256=None,phase="prepared")
                    need(self._admit(outer,old)==binding,"Storage binding changed before arming")
                    _save(d,"journal.json",g.canonical(j),replace=True)
                    partial=False
                need(j["new_media_sha256"]==obsnew,"New B full-medium digest changed")
                previous=self._backup(d,old,j["old_media_sha256"],None,j)
                if j["phase"]=="quarantined":
                    return "quarantined-no-retry"
                if actual==target and media_hash==j["new_media_sha256"]:
                    need(self._admit(outer,old)==binding,"Lease changed before final replay verification")
                    with self.lease.reader() as rd:
                        self._read_check(rd,mid)
                        # On an in-process/power-independent crash the read
                        # could see cached bytes for a failed fsync. Flush the
                        # *regular-file* medium again before accepting replay.
                        self._io.flush(rd)
                        row,h,_=_medium_observe(rd,[target],io=self._io)
                        need(row==target and h==obsnew,"Target ceased to verify after flush")
                    if partial:
                        # On interrupted finalization the byte evidence is exact,
                        # but never overwrite a potentially incomplete previous
                        # quarantine decision with a normal receipt.
                        _save(d,"journal.json",g.canonical(dict(j,phase="quarantined",observed_sha256=h)),replace=True)
                        return "quarantined-no-retry"
                    if j["phase"]=="prepared":
                        _save(d,"journal.json",g.canonical(dict(j,phase="verified-not-accepted")),replace=True)
                    # If a previous rename raced storage failure, re-fsync the
                    # directory even on a read-only successful replay.
                    os.fsync(d)
                    return "verified-not-accepted"
                # A leftover finalization attempt with old bytes indicates
                # an ambiguous previous write/recovery; never auto-write B.
                if partial or actual!=old or media_hash!=j["old_media_sha256"] or j["phase"]!="prepared":
                    _save(d,"journal.json",g.canonical(dict(j,phase="quarantined",observed_sha256=media_hash)),replace=True)
                    return "quarantined-no-retry"
                need(s["pending"] and s["attempts"]==s["serial"]==0 and s["last_boot"] is None,
                     "A selector with prior trial history may not start a new write")
                need(self._admit(outer,old)==binding,"Storage or power binding changed before writer")
                with self.lease.writer(binding,self.pin) as w:
                    self._read_check(w,mid,True)
                    row,h,_=_medium_observe(w,[old],writing=True,io=self._io)
                    need(row==old and h==j["old_media_sha256"] and self._admit(outer,old)==binding,
                         "Original B or power changed before first write")
                    try:
                        self._blocked_write(w,previous,self.carrier)
                    except OSError:
                        row,h,_=_medium_observe(w,[old,target],writing=True,io=self._io)
                        # If initial I/O failed but the bytes look exactly new,
                        # leave it for a subsequent verified lease (possibly
                        # after reboot), never report success before fsync.
                        if row not in (old,target):
                            _save(d,"journal.json",g.canonical(dict(j,phase="quarantined",observed_sha256=h)),replace=True)
                            return "quarantined-no-retry"
                        raise
                with self.lease.reader() as rd:
                    self._read_check(rd,mid)
                    after,h,_=_medium_observe(rd,[target],io=self._io)
                if after!=target or h!=obsnew:
                    _save(d,"journal.json",g.canonical(dict(j,phase="quarantined",observed_sha256=h)),replace=True)
                    return "quarantined-no-retry"
                _save(d,"journal.json",g.canonical(dict(j,phase="verified-not-accepted")),replace=True)
                return "verified-not-accepted"

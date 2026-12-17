#!/usr/bin/env python3
"""Trusted, explicitly scoped, block-only activation backend.

No CLI, device auto-open, guessed paths, mounts, transport, source-package
install, reboot or automatic recovery. Only previously held direct FDs enter
the I/O engine. A signed controller, never USB input, supplies FD factories and
fresh platform/source/userspace-readiness/power attestation. The genuine
physical platform adapter remains a separate qualification gate.
"""
import array
import binascii
import contextlib
import dataclasses
import fcntl
import hashlib
import mmap
import os
from pathlib import Path
import re
import stat
import struct
import uuid

import activation_file as a
import generation as g

BLKROGET=0x125e
BLKSSZGET=0x1268
BLKPBSZGET=0x127b
BLKGETSIZE64=0x80081272
TYPE_UUID=uuid.UUID(int=0)
ID=re.compile(r'[0-9]+:[0-9]+')
MAXCHUNK=1<<20
FMT=struct.Struct('<8s4I4Q16sQ3I')

def need(ok,msg):
    if not ok:raise g.Refused(msg)
def ioctl_n(fd,cmd,kind):
    val=array.array(kind,[0])
    fcntl.ioctl(fd,cmd,val,True)
    return val[0]
def device(fd,writing=None):
    st=os.fstat(fd)
    need(stat.S_ISBLK(st.st_mode),'Held descriptor is not a block device')
    flags=fcntl.fcntl(fd,fcntl.F_GETFL)
    need(flags&os.O_DIRECT and not flags&os.O_APPEND and not flags&os.O_PATH,
         'A direct nonappend block descriptor is required')
    k=flags&os.O_ACCMODE
    if writing is not None:
        need(k==(os.O_RDWR if writing else os.O_RDONLY),'Exact block access scope required')
        if writing:need(not ioctl_n(fd,BLKROGET,'I'),'Kernel marked the device read-only')
    else:need(k in (os.O_RDONLY,os.O_RDWR),'Must permit direct readback')
    n=ioctl_n(fd,BLKGETSIZE64,'Q')
    logical=ioctl_n(fd,BLKSSZGET,'I')
    physical=ioctl_n(fd,BLKPBSZGET,'I')
    need(0<n and logical in (512,1024,2048,4096) and physical in (512,1024,2048,4096) and
         logical<=physical and n%logical==0, 'Unsupported bounded block geometry')
    return (f'{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}',n,logical,physical)

def aligned(fd,n,offset,limit,lbs,data=None):
    need(type(n) is type(offset) is int and 0<n<=MAXCHUNK and 0<=offset<=limit-n and
         not n%lbs and not offset%lbs,'Block I/O extent or alignment')
    with mmap.mmap(-1,n) as bounce:
        if data is None:
            ret=os.preadv(fd,[bounce],offset)
            if ret!=n:raise OSError(f'Short direct read: {ret} of {n}')
            return bounce[:]
        need(type(data) is bytes and len(data)==n,'Wrong bounded write payload')
        bounce[:]=data
        ret=os.pwritev(fd,[bounce],offset)
        if ret!=n:raise OSError(f'Short direct write: {ret} of {n}')
        return ret

def _sysdev(key):
    need(type(key) is str and ID.fullmatch(key),'Malformed kernel block identity')
    p=(Path('/sys/dev/block')/key).resolve(strict=True)
    need(str(p).startswith('/sys/devices/') and p.joinpath('dev').read_text().strip()==key,
         'sysfs block identity changed')
    return p
def _uevent(p):
    fields={}
    for s in (p/'uevent').read_text().splitlines():
        k,sep,v=s.partition('=')
        need(sep and k and k not in fields,'Malformed sysfs uevent')
        fields[k]=v
    return fields

@dataclasses.dataclass(frozen=True)
class Entry:
    index:int
    label:str
    guid:str
    first:int
    last:int
    type:str

@dataclasses.dataclass(frozen=True)
class Table:
    disk_guid:str
    fingerprint:str
    entries:tuple

def read_gpt(parent):
    """Readonly dual-copy GPT validation through a held parent disk FD."""
    _,n,lbs,_=device(parent,False)
    need(n//lbs>=128,'GPT disk too small')
    last=n//lbs-1
    boot=aligned(parent,lbs,0,n,lbs)
    # One protective MBR entry, never admit a hybrid layout.
    slot=[boot[446+i*16:462+i*16] for i in range(4)]
    used=[r for r in slot if any(r)]
    need(boot[510:512]==b'\x55\xaa' and len(used)==1 and used[0][0]==0 and used[0][4]==0xee and
         struct.unpack_from('<II',used[0],8)==(1,min(last,0xffffffff)), 'Not a protective MBR')
    def take(at,other):
        h=aligned(parent,lbs,at*lbs,n,lbs)
        magic,rev,hs,crc,res,here,away,first,end,gd,eat,count,esize,ecrc=FMT.unpack_from(h)
        need(magic==b'EFI PART' and rev==0x10000 and FMT.size<=hs<=lbs and res==0 and
             here==at and away==other and 2<=first<=end<last and 1<=count<=1024 and
             128<=esize<=1024 and not esize&(esize-1) and gd!=bytes(16),'Invalid GPT header bounds')
        k=bytearray(h[:hs]);k[16:20]=bytes(4)
        need(binascii.crc32(k)==crc,'GPT header CRC mismatch')
        table_n=count*esize;padded=((table_n+lbs-1)//lbs)*lbs;span=padded//lbs
        need((at==1 and 2<=eat and eat+span<=first) or
             (at==last and end<eat and eat+span<=last),'GPT entry slice outside safe bounds')
        t=aligned(parent,padded,eat*lbs,n,lbs)[:table_n]
        need(binascii.crc32(t)==ecrc,'GPT entries CRC mismatch')
        return (first,end,gd,count,esize,t,h)
    left=take(1,last);right=take(last,1)
    need(left[:6]==right[:6],'Primary and backup GPT disagree')
    first,end,gd,count,esize,t,_=left
    entries=[];guids=set();names=set()
    for i in range(count):
        row=t[i*esize:(i+1)*esize]
        if row[:16]==bytes(16):continue
        tg=str(uuid.UUID(bytes_le=row[:16]));pg=str(uuid.UUID(bytes_le=row[16:32]))
        lo,hi,_=struct.unpack_from('<3Q',row,32)
        rawlabel=row[56:128].decode('utf-16le')
        label,sep,trail=rawlabel.partition('\0')
        need((not sep or not trail.strip('\0')) and
             pg!=str(TYPE_UUID) and pg not in guids and first<=lo<=hi<=end,
             'Malformed or duplicate GPT entry')
        # Ambiguous names, including boot_a or userdata duplicates, fail closed.
        if label:
            need(label not in names,'Duplicate GPT label')
            names.add(label)
        guids.add(pg)
        entries.append(Entry(i+1,label,pg,lo,hi,tg))
    order=sorted(entries,key=lambda e:e.first)
    need(all(a0.last<b0.first for a0,b0 in zip(order,order[1:])), 'Overlapping GPT partitions')
    digest=hashlib.sha256(boot+left[6]+right[6]+t).hexdigest()
    return Table(str(uuid.UUID(bytes_le=gd)),digest,tuple(entries))

@dataclasses.dataclass(frozen=True)
class Scope:
    partition_dev:str
    parent_dev:str
    sys_path:str
    parent_sys_path:str
    disk_guid:str
    gpt_sha256:str
    boot_b_guid:str
    boot_b_index:int
    start_bytes:int
    logical:int
    physical:int
    def fingerprint(self):
        return ('spacewar-block-medium-v1',self.partition_dev,self.parent_dev,
                self.disk_guid,self.gpt_sha256,self.boot_b_guid,self.boot_b_index,
                self.start_bytes,self.logical,self.physical)

def inspect(part,parent,*,writing):
    """Read only. Device numbers and topology are derived from held FDs."""
    key,n,lbs,pbs=device(part,writing)
    parent_key,_,parent_lbs,parent_pbs=device(parent,False)
    p=_sysdev(key); disk=_sysdev(parent_key)
    u=_uevent(p); up=_uevent(disk)
    need(key!=parent_key and p.parent==disk and not (disk/'partition').exists() and
         u.get('DEVTYPE')=='partition' and up.get('DEVTYPE')=='disk' and
         u.get('PARTNAME')=='boot_b' and not any((p/'holders').iterdir()) and (p/'ro').read_text().strip()=='0' and
         (n,lbs,pbs)==(a.SIZE,parent_lbs,parent_pbs) and (n//512)==int((p/'size').read_text()),
         'Held block descriptor is not an eligible scoped boot_b GPT partition')
    table=read_gpt(parent)
    matched=[x for x in table.entries if x.label=='boot_b']
    need(len(matched)==1,'GPT lacks a unique boot_b role')
    e=matched[0];start=e.first*lbs
    need(int((p/'partition').read_text())==e.index and u.get('PARTN')==str(e.index) and
         start==int((p/'start').read_text())*512 and start%a.SECTOR==0 and
         (e.last+1-e.first)*lbs==n and
         u.get('PARTUUID',e.guid).lower()==e.guid,'GPT/kernel partition identity disagreement')
    return Scope(key,parent_key,str(p),str(disk),table.disk_guid,table.fingerprint,e.guid,e.index,
                 start,lbs,pbs)

class BlockIO:
    """Raw operations are scoped to the current verified lease; no bypass path."""
    def __init__(self,scope,parent,authorize):
        self.scope=scope
        self.parent=parent
        self.authorize=authorize
        self.held=None
    @contextlib.contextmanager
    def enter(self,fd,writing):
        need(self.held is None,'Overlapping block lease')
        with self.parent() as parent:
            current=inspect(fd,parent,writing=writing)
            need(current==self.scope and self.authorize(current) is True,
                 'No matching independent platform attestation for the held partition')
            self.held=(fd,writing,parent)
            try:yield fd
            finally:self.held=None
    def check(self,fd,writing=False):
        need(self.held is not None and self.held[:2]==(fd,writing),'Descriptor is not held with the required lease access')
        need(inspect(fd,self.held[2],writing=writing)==self.scope and self.authorize(self.scope) is True,
             'Block lease topology, signed role or platform no longer attested')
        return self.scope.fingerprint()
    def snapshot(self,fd):
        self._access(fd)
        s=os.fstat(fd)
        # These are the special node's filesystem timestamps, not the bytes
        # on the medium. The kernel/udev may change them when opening/reading.
        # Scope+exclusive holders and independent full direct byte hashes
        # are the trusted raw-device evidence, not block-node mtime/ctime.
        return (s.st_dev,s.st_ino,stat.S_IFMT(s.st_mode),s.st_rdev,s.st_size)
    def _access(self,fd,writing=False):
        need(self.held is not None and self.held[0]==fd and (not writing or self.held[1]),
             'Direct I/O escaped the authorized descriptor')
        need(device(fd,self.held[1])==(self.scope.partition_dev,a.SIZE,self.scope.logical,self.scope.physical),
             'Device geometry changed during direct I/O')
    def read(self,fd,n,off):
        self._access(fd)
        return aligned(fd,n,off,a.SIZE,self.scope.logical)
    def write(self,fd,data,off):
        self._access(fd,True)
        return aligned(fd,len(data),off,a.SIZE,self.scope.logical,data)
    def flush(self,fd):
        self._access(fd)
        os.fsync(fd)

class BlockLease:
    """Trusted adapter only. Callback locality is a contract, not a sandbox."""
    def __init__(self,scope,parent,read_exclusive,write_exclusive,authorize,admission):
        need(type(scope) is Scope,'Exact previously admitted block scope required')
        self.io=BlockIO(scope,parent,authorize)
        self.read_cap=read_exclusive
        self.write_cap=write_exclusive
        self._status=admission
    def admission(self):
        s=self._status()
        need(type(s) is a.Admission and type(s.binding) is a.Binding and
             s.binding.checked()['boot_b_partuuid']==self.io.scope.boot_b_guid,
             'Physical admission does not bind the exact GPT partition')
        return s
    @contextlib.contextmanager
    def reader(self):
        with self.read_cap() as fd,self.io.enter(fd,False):
            yield fd
    @contextlib.contextmanager
    def writer(self,binding,pin):
        need(self.admission().binding.checked()==binding and g.HASH.fullmatch(pin) is not None,
             'Writer authorization is not bound to the physically admitted device')
        # O_EXCL itself is not introspectable through F_GETFL; the trusted
        # adapter is responsible for the kernel exclusive-open on both paths.
        with self.write_cap(binding,pin) as fd,self.io.enter(fd,True):
            yield fd

class BlockActivation(a.Activation):
    """Separate type: default Activation cannot accept even a valid block FD."""
    def __init__(self,raw,pin,authority,target_abi,signed_payload_sha,carrier,lease):
        need(type(lease) is BlockLease,'No trusted block lease')
        super().__init__(raw,pin,authority,target_abi,signed_payload_sha,carrier,lease)
        self._io=lease.io
    def _lease_agrees(self,b):
        need(b['boot_b_partuuid']==self._io.scope.boot_b_guid and
             b['userdata_partuuid']!=self._io.scope.boot_b_guid,
             'Wrong boot_b/userspace boundary')
    def _blocked_write(self,fd,old,new):
        return a._replace_prefix(fd,old,new,io=self._io)

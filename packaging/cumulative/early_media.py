"""Reviewed read-only A063 early probe adapter; no raw write lease or A/B changes."""
from __future__ import annotations
import contextlib,dataclasses,fcntl,hashlib,os,re,stat,struct,subprocess
from pathlib import Path
import baseline,carrier,early_power

READ=os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK
DATA_SIZE=0x388d5d3000
LOGICAL=4096
HEADER=13758464
UUID=re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\Z')
CTRL=re.compile(r'0*1d84000\.(ufshc|ufs)\Z')
NODE=re.compile(r'sd[a-z][1-9][0-9]{0,2}\Z')
COMMAND_ENV={'PATH':'/usr/bin:/bin','LC_ALL':'C'}
def need(ok,msg):
    if not ok:raise ValueError(msg)
def sysread(p,n=8192):
    with p.open('rb') as f:b=f.read(n+1)
    need(len(b)<=n,'Unexpected kernel property length')
    return b.decode('ascii').strip()
def props(s):
    out={}
    for line in s.splitlines():
        k,sep,v=line.partition('=')
        need(sep and re.fullmatch('[A-Z0-9_]+',k) and k not in out and len(v)<=4096,'Ambiguous kernel property')
        out[k]=v
    return out
def ident_boot_environment(role):
    need(os.geteuid()==0 and os.getpid()==1 and os.uname().machine=='aarch64' and
         os.uname().release==carrier.TARGET_ABI,'Only qualified A063 early PID1 with exact ARM64 kernel')
    x=Path('/proc/device-tree/compatible').read_bytes().split(b'\0')
    need(x[:2]==[b'nothing,spacewar',b'qcom,sm7325'],'Not the exact A063 compatible tree')
    cmd=sysread(Path('/proc/cmdline'),4096).split()
    kv=[a for a in cmd if a.startswith('spacewar.kver=')]
    modes=[a for a in cmd if a.startswith('spacewar.mode=')]
    slots=[a for a in cmd if a.startswith('androidboot.slot_suffix=')]
    need((kv,modes,slots)==(['spacewar.kver='+carrier.TARGET_ABI],['spacewar.mode='+carrier.MODE[role]],
                             ['androidboot.slot_suffix=_b']),'Original Bootloader did not attest exact B runtime')
    if role=='stage':
        need([t for t in cmd if t.startswith('module.sig_enforce=')]==['module.sig_enforce=1'],
             'Staging kernel does not demand signed modules')

@dataclasses.dataclass(frozen=True)
class Part:
    name:str
    node:str
    sysfs:str
    rdev:int
    bytes:int
    start:int
    controller:str

def parts():
    found={}
    for d in Path('/sys/class/block').iterdir():
        if not (d/'partition').is_file():continue
        attrs=props(sysread(d/'uevent'))
        name=attrs.get('PARTNAME')
        if name not in {'userdata','boot_b'}:continue
        real=d.resolve(strict=True)
        c=[str(p) for p in real.parents if CTRL.fullmatch(p.name)]
        mm=sysread(real/'dev',30).split(':')
        need(name not in found and NODE.fullmatch(d.name) and real.name==d.name and
             attrs.get('DEVTYPE')=='partition' and attrs.get('DEVNAME')==d.name and
             len(c)==1 and str(real).startswith('/sys/devices/') and len(mm)==2 and all(i.isdecimal() for i in mm) and
             sysread(real/'ro',16)=='0' and sysread(real.parent/'queue/logical_block_size',16)==str(LOGICAL) and
             not any((real/'holders').iterdir()),'Unexpected duplicate or incompatible physical UFS partition')
        sectors=sysread(real/'size',40);start=sysread(real/'start',40)
        need(sectors.isdecimal() and start.isdecimal() and int(start)>0,'Unknown UFS geometry')
        n=int(sectors)*512
        need(n==(DATA_SIZE if name=='userdata' else baseline.B_SIZE) and int(start)*512%LOGICAL==0,
             'Unexpected exact physical partition size or alignment')
        found[name]=Part(name,d.name,str(real),os.makedev(*map(int,mm)),n,int(start)*512,c[0])
    need(set(found)=={'userdata','boot_b'},'Missing exact userdata or boot_b')
    u,b=found['userdata'],found['boot_b']
    need(u.rdev!=b.rdev and u.controller==b.controller,'Physical UFS identity disagrees')
    return (u,b)
def no_aliases(p):
    mm=f'{os.major(p.rdev)}:{os.minor(p.rdev)}'
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        words=line.split()
        need(len(words)>=10 and words[2]!=mm,'Device is already mounted')
    swap=Path('/proc/swaps').read_text().splitlines()
    need(len(swap)==1 and swap[0].startswith('Filename'),'A swap mapping is active')
def open_ro(p,*,reserve=True):
    if reserve:no_aliases(p)
    fd=os.open('/dev/'+p.node,READ|(os.O_EXCL if reserve else 0))
    try:
        s=os.fstat(fd)
        need(stat.S_ISBLK(s.st_mode) and s.st_rdev==p.rdev and
             struct.unpack('=Q',fcntl.ioctl(fd,0x80081272,bytes(8)))[0]==p.bytes and
             p in parts(),'Partition basename/device binding changed')
        return fd
    except BaseException:os.close(fd);raise
def read_exact(fd,offset,length):
    b=os.pread(fd,length,offset)
    need(len(b)==length,'Short original partition read')
    return b
def known_b(fd):
    d=hashlib.sha256()
    for i in range(0,HEADER,1<<20):
        d.update(read_exact(fd,i,min(1<<20,HEADER-i)))
    row=[p for p in baseline.catalog() if p['bytes']==HEADER and p['boot_sha256']==d.hexdigest()]
    need(len(row)==1,'Unknown B even if name, size or ABI resemble a supported release')
    for i in range(HEADER,baseline.B_SIZE,1<<20):
        n=min(1<<20,baseline.B_SIZE-i)
        need(not any(read_exact(fd,i,n)),'Noncanonical current B tail')
    return row[0]
def with_fd(tool,extra,fd,timeout):
    return subprocess.run(['/usr/bin/'+tool,*extra,'/proc/self/fd/'+str(fd)],pass_fds=(fd,),
        env=COMMAND_ENV,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
        text=True,timeout=timeout)
def gpt_uuid(fd,expected):
    r=with_fd('blkid',['-p','-o','export'],fd,20)
    p=props(r.stdout)
    u=p.get('PART_ENTRY_UUID','').lower()
    need(r.returncode==0 and p.get('PART_ENTRY_SCHEME')=='gpt' and UUID.fullmatch(u) and
         p.get('PART_ENTRY_NAME')==expected,'Read-only libblkid GPT label/PARTUUID unknown')
    return u,p
def geometry(fd,part):
    sb=read_exact(fd,1024,1024)
    lo,=struct.unpack_from('<I',sb,4)
    hi,=struct.unpack_from('<I',sb,0x150)
    bs,=struct.unpack_from('<I',sb,0x18)
    flags,ro=struct.unpack_from('<II',sb,0x60)
    state,=struct.unpack_from('<H',sb,0x3a)
    orphan,=struct.unpack_from('<I',sb,0xe8)
    need(state==1 and not flags&0x4 and not ro&0x10000 and orphan==0,
         'Original ext4 needs journal/orphan recovery; no implicit replay')
    blocks=(hi<<32)|lo
    full=part.bytes//LOGICAL
    need(part.bytes==DATA_SIZE and not part.bytes%LOGICAL and sb[0x38:0x3a]==b'\x53\xef' and
         bs==2 and flags&0x80 and blocks in {8*(1<<30)//LOGICAL,full},
         'Unsupported or partially expanded ext4; refuse without writing')
    return sb
@dataclasses.dataclass(frozen=True)
class Lease:
    source_root_fd:int
    boot_b_fd:int
    userdata:Part
    boot_b:Part
    ext4_uuid:str
    userdata_partuuid:str
    boot_partuuid:str
    profile:dict
    def assert_unchanged(self):
        ident_boot_environment('stage')
        need(parts()==(self.userdata,self.boot_b) and known_b(self.boot_b_fd)==self.profile,
             'Physical source or B changed under held read lease')
        early_power.verify_media(self)
        baseline.check_root(self.source_root_fd,self.profile)

class ReadOnlyHardware:
    """Uniquely acquire original root without journal replay. Never opens O_RDWR."""
    def __init__(self):
        ident_boot_environment('stage')
        self.attested=None
        self.mountpoint=Path('/run/spacewar-private-source')
    @contextlib.contextmanager
    def ro_media(self):
        ident_boot_environment('stage')
        up,bp=parts()
        bf=open_ro(bp)
        reserved=None;mountfd=None;source=None;mounted=False
        try:
            profile=known_b(bf)
            bu,_=gpt_uuid(bf,'boot_b')
            reserved=open_ro(up)
            uu,attrs=gpt_uuid(reserved,'userdata')
            disk_uuid=attrs.get('UUID','').lower()
            need(uu!=bu and attrs.get('TYPE')=='ext4' and attrs.get('LABEL')=='SPACEDEB13' and UUID.fullmatch(disk_uuid),
                 'Unique Spacewar ext4 filesystem and distinct GPT UUIDs required')
            old=geometry(reserved,up)
            check=with_fd('e2fsck',['-fn'],reserved,1200)
            need(check.returncode==0 and geometry(reserved,up)==old,'Filesystem needs recovery; no repair permitted')
            mountfd=open_ro(up,reserve=False)
            os.close(reserved);reserved=None # ext4 must acquire exclusive holder, no services exist at PID1
            no_aliases(up)
            need(parts()==(up,bp) and geometry(mountfd,up)==old,'Media changed at readonly mount transition')
            self.mountpoint.mkdir(mode=0o700,exist_ok=True)
            z=self.mountpoint.lstat()
            need(stat.S_ISDIR(z.st_mode) and z.st_uid==0 and stat.S_IMODE(z.st_mode)==0o700 and
                 self.mountpoint==self.mountpoint.resolve(strict=True) and not any(self.mountpoint.iterdir()),
                 'Private mountpoint refused')
            subprocess.run(['/usr/bin/mount','-n','-t','ext4','-o','ro,noload,nodev,nosuid,noexec',
                            '/proc/self/fd/'+str(mountfd),str(self.mountpoint)],
                           pass_fds=(mountfd,),check=True,timeout=60,stdin=subprocess.DEVNULL,env=COMMAND_ENV)
            mounted=True;source=os.open(self.mountpoint,READ|os.O_DIRECTORY)
            lease=Lease(source,bf,up,bp,disk_uuid,uu,bu,profile)
            lease.assert_unchanged()
            yield lease
            lease.assert_unchanged()
        finally:
            if source is not None:os.close(source)
            try:
                if mounted:
                    subprocess.run(['/usr/bin/umount','-n',str(self.mountpoint)],check=True,timeout=60,
                                   stdin=subprocess.DEVNULL,env=COMMAND_ENV)
                    no_aliases(up)
            finally:
                for fd in (mountfd,reserved,bf):
                    if fd is not None:os.close(fd)
        self.attested=(up,bp,uu,bu,disk_uuid,profile)
    def reattest(self,profile):
        ident_boot_environment('stage')
        need(self.attested is not None and self.attested[-1]==profile,'Nothing to reattest')
        up,bp,uu,bu,du,_=self.attested
        need(parts()==(up,bp),'UFS topology changed')
        uf=open_ro(up);bf=None
        try:
            bf=open_ro(bp)
            anew,p=gpt_uuid(uf,'userdata')
            bnew,_=gpt_uuid(bf,'boot_b')
            need((anew,bnew,p.get('UUID','').lower())==(uu,bu,du) and known_b(bf)==profile,
                 'Changed GPT, ext4 identity or original B')
            geometry(uf,up)
        finally:
            os.close(uf)
            if bf is not None:os.close(bf)

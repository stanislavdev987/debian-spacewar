"""A063-only persistent B lease policy.

This source is not a device command and is not installed in main. It grants
only a short, specific held B descriptor to the separately reviewed direct
I/O transaction engine. It never writes by itself, accepts no device path or
fixture variable, does not alter slots or protected partitions, and has no
application script entry point. No physical qualification is implied.
"""
from __future__ import annotations
import contextlib, dataclasses, fcntl, os, stat, subprocess, time
from pathlib import Path
import authorize_transport as auth
import baseline,carrier,early_controller,early_media,early_power
import generation as g

BLKGETSIZE64=0x80081272
BLKSSZGET=0x1268
BLKPBSZGET=0x127b
MAX_POWER_AGE=12.0
READ_MOUNT='/run/spacewar-private-source'
WRITE_MOUNT='/run/spacewar-staging-outer'
def need(ok,msg):
    if not ok:raise ValueError(msg)
@dataclasses.dataclass(frozen=True)
class Identity:
    userdata:early_media.Part
    boot:early_media.Part
    ext4_uuid:str
    userdata_partuuid:str
    boot_partuuid:str
    source_number:int
    source_sha256:str
    descriptor_sha256:str
    outer_inode:tuple
    media_inode:tuple
    candidate:tuple
    fallback:tuple
    verified_generation:int
    kit_primary:str

def inode(fd,*,block=False):
    s=os.fstat(fd)
    need(stat.S_ISBLK(s.st_mode) if block else stat.S_ISDIR(s.st_mode),'wrong leased object type')
    return (s.st_dev,s.st_ino,s.st_rdev)
def ints(fd,request,n):
    return int.from_bytes(fcntl.ioctl(fd,request,bytes(n)),'little')
def read_kernel_birth(fd):
    info=Path('/proc/self/mountinfo').read_text().splitlines()
    location=os.readlink('/proc/self/fd/'+str(fd))
    st=os.fstat(fd)
    d=f'{os.major(st.st_dev)}:{os.minor(st.st_dev)}'
    rows=[s for s in info if s.split()[2]==d]
    need(len(rows)==1,'Mounted volume must not have aliases/submounts during write admission')
    a,b=rows[0].split(' - ',1)
    u,v=a.split(),b.split()
    expected={'rw','nosuid','nodev'}
    need(location==WRITE_MOUNT and u[3]=='/' and u[4]==WRITE_MOUNT and v[0]=='ext4' and
         expected<=set(u[5].split(',')) and 'rw' in v[2].split(','),
         'Need the actual RW ext4 physical mount, not substituted FSROOT')
    need(not any(s.split()[4].startswith(WRITE_MOUNT+'/') for s in info),'Unexpected nested mount while authorizing B')
    swap=Path('/proc/swaps').read_text().splitlines()
    need(len(swap)==1 and swap[0].startswith('Filename'),'Refuse active swap during B activation')
    return st.st_dev
def recheck_power(profile):
    p=early_power.bounded(early_power.genuine_power,9)
    return early_power.PowerReceipt(profile,**p,sampled_monotonic=time.monotonic())
def check_bound_power(p,identity):
    need(type(p) is early_power.PowerReceipt and p.boot_sha256==identity.source_sha256 and
         0<=time.monotonic()-p.sampled_monotonic<=MAX_POWER_AGE and
         50<=p.percent<=100 and 100<=p.temperature_decic<=400 and
         3500000<=p.battery_uv<=4500000 and 4400000<=p.vbus_uv<=21000000,
         'No current usable original-battery/charging evidence')
def check_pair(fd,uuid,descriptor):
    with g.Selector(fd,uuid,carrier.TARGET_AUTHORITY,carrier.TARGET_ABI) as sel:
        with sel.layout() as (dep,roots,receipts):
            state=sel.pair(dep)
            n=descriptor['sources']
            backups={v['sha256']:v['authority'] for v in n}
            candidate,fall=state['candidate'],state['fallback']
            a,afd=sel.receipt(receipts,roots,state,'candidate')
            os.close(afd)
            b,bfd=sel.receipt(receipts,roots,state,'fallback')
            os.close(bfd)
            need(a['source_authority']==b['source_authority'] and
                 a['original_boot_sha256']==b['original_boot_sha256'] and
                 backups.get(a['original_boot_sha256'])==a['source_authority'],
                 'Prepared pair is not bound to exact signed historical B')
            return tuple(candidate),tuple(fall),a['original_boot_sha256']

def qualify(bundle,outer):
    """Production signed-code entry only; no exported environment/device switch."""
    early_media.ident_boot_environment('stage')
    need(type(bundle) is early_controller.Admitted and
         type(bundle.packages) is auth.Verified,'Missing held authenticated upstream admission')
    memo=bundle.packages
    cfg=early_controller.fixed_leaf('/etc/spacewar-stage.json',8192)
    signed_key=early_controller.fixed_leaf('/etc/spacewar-wrapper-key.asc',65536)
    imm=auth.read_config(cfg,signed_key,required_purpose='production')
    carrier.detached(memo.descriptor,memo.descriptor_signature,signed_key,imm['builder_fingerprint'])
    d=auth.validated_descriptor(memo.descriptor,memo.normal)
    need(memo.signed_payload_sha256==carrier.OFFICIAL_CAPSULE_HASH and
         carrier.h(memo.descriptor)==memo.descriptor_sha256,
         'Exact complete signed payload does not bind target')
    expected=bundle.qualified_original
    need(expected in baseline.catalog() and expected['number'] in {9,10,11},
         'Do not infer historical identity')
    ud,b=early_media.parts()
    data_dev=read_kernel_birth(outer)
    need(data_dev==ud.rdev,'Opened volume does not match authoritative UFS userdata')
    # Read-only descriptor is released before acquiring any exclusive direct
    # writer; the eventual direct transaction rereads the whole medium on
    # that same exclusive writer before performing a single write.
    fd=early_media.open_ro(b)
    try:
        part_uuid,_=early_media.gpt_uuid(fd,'boot_b')
        need(part_uuid==bundle.boot_b_partuuid and part_uuid!=bundle.userdata_partuuid and early_media.known_b(fd)==expected,
             'B is not the signed original; do not rewrite a torn/foreign carrier')
        physical_inode=inode(fd,block=True)
    finally:os.close(fd)
    # Userdata is mounted but is reopened read-only for identity only.
    ufd=early_media.open_ro(ud,reserve=False)
    try:
        uuid,props=early_media.gpt_uuid(ufd,'userdata')
        need(uuid==bundle.userdata_partuuid and props.get('UUID','').lower()==bundle.ext4_uuid and
             props.get('TYPE')=='ext4' and props.get('LABEL')=='SPACEDEB13',
             'Exact mounted physical partition changed')
    finally:os.close(ufd)
    can,back,original=check_pair(outer,bundle.ext4_uuid,d)
    need(original==expected['boot_sha256'],'Prepared pair belongs to another original image')
    i=Identity(ud,b,bundle.ext4_uuid,bundle.userdata_partuuid,bundle.boot_b_partuuid,
                  expected['number'],original,memo.descriptor_sha256,inode(outer),physical_inode,
                  can,back,int(payload_generation()),imm['builder_fingerprint'])
    check_bound_power(recheck_power(original),i)
    return i
def payload_generation():
    import payload
    return payload.GEN
@contextlib.contextmanager
def exclusive_boot_b(identity,outer,descriptor):
    """Narrow direct-I/O FD acquire only. A trusted writer must attest again.

    No environment, relative device paths, write, format, erase, reboot or A.
    """
    early_media.ident_boot_environment('stage')
    need(type(identity) is Identity and inode(outer)==identity.outer_inode and
         early_media.parts()==(identity.userdata,identity.boot) and
         read_kernel_birth(outer)==identity.userdata.rdev,
         'Live exact UFS/root lease changed')
    early_media.no_aliases(identity.boot)
    check_bound_power(recheck_power(identity.source_sha256),identity)
    path=Path('/dev')/identity.boot.node
    flags=os.O_RDWR|os.O_EXCL|os.O_DIRECT|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK
    fd=os.open(path,flags)
    try:
        need(inode(fd,block=True)==identity.media_inode and os.fstat(fd).st_rdev==identity.boot.rdev and
             early_media.parts()==(identity.userdata,identity.boot) and
             ints(fd,BLKGETSIZE64,8)==baseline.B_SIZE and ints(fd,BLKSSZGET,4)==4096 and
             ints(fd,BLKPBSZGET,4)==4096 and flags&os.O_DIRECT,
             'Exact 96MiB 4KiB exclusive B descriptor refused')
        need(carrier.h(descriptor)==identity.descriptor_sha256,'Wrong signed activation scope')
        d=g.decode(descriptor)
        c,f,origin=check_pair(outer,identity.ext4_uuid,d)
        need((c,f,origin)==(identity.candidate,identity.fallback,identity.source_sha256),
             'Prepared roots changed across lease')
        check_bound_power(recheck_power(identity.source_sha256),identity)
        yield fd
    finally:os.close(fd)

@contextlib.contextmanager
def coherent_staging_volume(bundle):
    """Explicit, exact verified-A063 filesystem mount; never formats or resizes."""
    early_media.ident_boot_environment('stage')
    need(type(bundle) is early_controller.Admitted and type(bundle.packages) is auth.Verified,
         'Closed signed preflight must run first')
    uf,boot=early_media.parts()
    old=bundle.qualified_original
    need(old in baseline.catalog() and old['number'] in {9,10,11},'Unknown or current installed baseline')
    need(recheck_power(old['boot_sha256']).sampled_monotonic<=time.monotonic(),'Power cannot be qualified')
    bp=early_media.open_ro(boot)
    flags=early_media.READ
    reserved=mf=None;mounted=False;root=None
    outer=Path(WRITE_MOUNT)
    try:
        b,_=early_media.gpt_uuid(bp,'boot_b')
        need(b==bundle.boot_b_partuuid and early_media.known_b(bp)==old,'Original B changed before mount')
        reserved=early_media.open_ro(uf)
        u,props=early_media.gpt_uuid(reserved,'userdata')
        need(u==bundle.userdata_partuuid and u!=b and props.get('UUID','').lower()==bundle.ext4_uuid and
             props.get('LABEL')=='SPACEDEB13' and props.get('TYPE')=='ext4','Changed userdata identity')
        sb=early_media.geometry(reserved,uf)
        state=int.from_bytes(sb[0x3a:0x3c],'little')
        incompat=int.from_bytes(sb[0x60:0x64],'little')
        need(state&1 and not state&2 and not incompat&4,'Original requires journal recovery; no RW mount')
        need(early_media.with_fd('e2fsck',['-fn'],reserved,1200).returncode==0,'Unclean original ext4')
        mf=early_media.open_ro(uf,reserve=False)
        os.close(reserved);reserved=None
        early_media.no_aliases(uf)
        need(early_media.geometry(mf,uf)==sb and early_media.parts()==(uf,boot),'Changed volume while reserving mount')
        recheck_power(old['boot_sha256'])
        outer.mkdir(mode=0o700)
        subprocess.run(['/usr/bin/mount','-n','-t','ext4','-o','rw,nodev,nosuid',
                        '/proc/self/fd/'+str(mf),str(outer)],pass_fds=(mf,),check=True,timeout=60,
                       env=early_media.COMMAND_ENV,stdin=subprocess.DEVNULL)
        mounted=True
        root=os.open(outer,flags|os.O_DIRECTORY)
        need(read_kernel_birth(root)==uf.rdev,'Verified physical ext4 is not the mounted full volume')
        baseline.check_root(root,old,require_readonly=False)
        # No process may modify the original, except creating the private
        # deployment namespace via the qualified staged package code.
        os.close(bp);bp=None
        yield outer,root
    finally:
        if root is not None:os.close(root)
        try:
            if mounted:
                subprocess.run(['/usr/bin/umount','-n',str(outer)],check=True,timeout=60,
                               env=early_media.COMMAND_ENV,stdin=subprocess.DEVNULL)
                early_media.no_aliases(uf)
        finally:
            for fd in (mf,reserved,bp):
                if fd is not None:os.close(fd)

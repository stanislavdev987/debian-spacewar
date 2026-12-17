"""Read-only physical admission before Spacewar #12 cumulative update.

Trusted early init adapter mechanics are deliberately external. Only reads of
userdata/boot_b, RAM firmware and verified module registration. No flash,
firmware-path override, mount creation/remount, role change or regulator access.
"""
import ctypes
import hashlib
import json
import os
import re
import select
import signal
import socket
import stat
import time
from dataclasses import dataclass
from pathlib import Path

ABI = '7.2.9-spacewar50091843569'
ADSP = 'qcom/sm7325/nothing/spacewar/adsp.mbn'
FW = 'usr/lib/firmware/' + ADSP
FW_SIZE = 18913104
FW_SHA = 'c7d1d081ab5ce0d9bfc40f2a19f41fc195b349c2e37313e9c101e92850c00879'
BOOT_REGION = 96 << 20
BOOT_BYTES = 13758464
BOOT_HASHES = {
    '62107bd42a4b5ba44424d869db31dc48801478b28a21c0b31b0cf8e8d021df15',
    '6296dcf65266da4c92c515d1e76cf4890355554b7febca6427a286cf8558225a',
    '1ad0c609ed4548949c4a4725c1dab786bed94beaabd8db90012a041e8a4a4765',
    '98aa709dc474d98c125c7a9a6633a2b09213cb311aee6d423f28484fa0faa009',
}
MODULES = (
    ('soc/qcom/qcom_pd_mapper',33225,'1b37b19e19aaf9910fe877a4bbae125f48bb30a05c97358c8c48e8000ee1c322'),
    ('remoteproc/qcom_common',20625,'1b26b88d0d46ac58e06571b46be353ef42c3d3135faf51c863c81b47c577d19a'),
    ('remoteproc/qcom_pil_info',8617,'4836f18a54b04802c8e3c08b8ec4503710a273821dd27516d40dba981db22e85'),
    ('remoteproc/qcom_q6v5',16337,'fe516a18b0b3d3a9881f746508e618a812b0d8098903b5d2782b95dc1c0af8db'),
    ('usb/typec/mux/fsa4480',14769,'742c2474402be316b3f83912cea9f1ecc2982c6b174ff4b7f8d176d74aa6fdf3'),
    ('remoteproc/qcom_q6v5_pas',72265,'001d07e606ee0fda56100c7b63339690712801f9f7c642b3fef2b070076b5150'),
)
MODPATH='usr/lib/modules/'+ABI+'/kernel/drivers/'
RD=os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK
D=RD|os.O_DIRECTORY
RAM_FS={0x01021994,0x858458F6}  # tmpfs and ramfs in the trusted early root
SYSFS=0x62656572
DEC=re.compile(r'-?[0-9]{1,9}\Z')
ATTRS=('type','present','status','health','capacity','temp','voltage_now')
UATTRS=('type','online','voltage_now')

class Refused(ValueError):pass
class NotReady(RuntimeError):pass
class CleanupFailure(RuntimeError):pass

def need(ok,why):
    if not ok:raise Refused(why)

def fs_magic(fd):
    b=(ctypes.c_long*32)()
    l=ctypes.CDLL(None,use_errno=True)
    if l.fstatfs(fd,ctypes.byref(b)) != 0:
        err=ctypes.get_errno()
        raise OSError(err,os.strerror(err))
    return b[0]&0xffffffff

def dir_stat(fd,dev=None):
    s=os.fstat(fd)
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022 and
         (dev is None or s.st_dev==dev),'Untrusted source/RAM directory')
    return s

def childdir(fd,n,dev,mkdir=False):
    if mkdir:
        try:os.mkdir(n,mode=0o755,dir_fd=fd)
        except FileExistsError:pass
    new=os.open(n,D,dir_fd=fd)
    try:dir_stat(new,dev)
    except BaseException:
        os.close(new);raise
    return new

def item_fd(root,name,flags,*,mkdir=False):
    dev=dir_stat(root).st_dev
    p=os.dup(root)
    try:
        for part in name.split('/')[:-1]:
            q=childdir(p,part,dev,mkdir)
            os.close(p);p=q
        return os.open(name.split('/')[-1],flags,0o600,dir_fd=p)
    finally:os.close(p)

def exact_file(root,name,sz,sha):
    fd=item_fd(root,name,RD)
    with os.fdopen(fd,'rb') as f:
        def ident(s):return (s.st_dev,s.st_ino,s.st_uid,s.st_ctime_ns,s.st_size)
        b=os.fstat(fd)
        need(stat.S_ISREG(b.st_mode) and b.st_dev==os.fstat(root).st_dev and
             b.st_uid==0 and b.st_nlink==1 and not b.st_mode&0o022 and b.st_size==sz,
             'Untrusted size/ownership/type')
        raw=f.read(sz+1)
        need(len(raw)==sz and ident(b)==ident(os.fstat(fd)) and
             hashlib.sha256(raw).hexdigest()==sha,'Untrusted immutable payload bytes')
        return raw

def mount_path(s):
    return re.sub(r'\\([0-7]{3})',lambda x:chr(int(x[1],8)),s)

def verify_mountinfo(text,mountpoint,dev):
    found=[]
    for line in text.splitlines():
        a,b=line.split(' - ',1)
        x=a.split();y=b.split();p=mount_path(x[4])
        need(not p.startswith(mountpoint.rstrip('/')+'/'),'Unexpected nested source mount')
        if p==mountpoint:
            found.append((x,y))
    need(len(found)==1,'Original medium must have one exact mount')
    x,y=found[0]
    need(x[2]==f'{os.major(dev)}:{os.minor(dev)}' and x[3]=='/' and y[0]=='ext4' and
         {'ro','nosuid','nodev','noexec'}<=set(x[5].split(',')) and
         'ro' in y[2].split(',') and
         {'norecovery','noload'}&set(y[2].split(',')),
         'Original must be ext4, ro,noload,nodev,nosuid,noexec')
    need(sum(line.split()[2]==x[2] for line in text.splitlines())==1,
         'Multiple mount aliases of original medium')

def verify_media(lease):
    # Adapter already verified active B, label+partition identity (PARTUUID/RDEV
    # and internal UFS), clean e2fsck -fn, and immutable root manifest.
    bfd=lease.boot_b_fd
    b=os.fstat(bfd);r=dir_stat(lease.source_root_fd)
    import fcntl,struct
    status=lambda n: fcntl.fcntl(n,fcntl.F_GETFL)
    need(stat.S_ISBLK(b.st_mode) and status(bfd)&os.O_ACCMODE==os.O_RDONLY and
         not status(bfd)&getattr(os,'O_DIRECT',0) and b.st_rdev!=r.st_dev,'Need held read-only distinct block fd B')
    need(struct.unpack('<Q',fcntl.ioctl(bfd,0x80081272,bytes(8)))[0]==BOOT_REGION,'Bad B physical byte length')
    token=lease.profile
    need(token.get('boot_sha256') in BOOT_HASHES,'Unknown signed historical source')
    f=hashlib.sha256()
    for off in range(0,BOOT_BYTES,1<<20):
        sz=min(1<<20,BOOT_BYTES-off)
        v=os.pread(bfd,sz,off)
        need(len(v)==sz,'Short B header payload read')
        f.update(v)
    need(f.hexdigest()==token['boot_sha256'],'B bytes differ from explicit signed profile')
    for off in range(BOOT_BYTES,BOOT_REGION,1<<20):
        size=min(1<<20,BOOT_REGION-off)
        need(os.pread(bfd,size,off)==bytes(size),'Unrecognized B tail')
    m=os.readlink('/proc/self/fd/'+str(lease.source_root_fd))
    need(m.startswith('/') and m!='/' and str(Path(m).resolve(strict=True))==m and
         os.fstatvfs(lease.source_root_fd).f_flag&os.ST_RDONLY,'Unsafe readonly root')
    verify_mountinfo(Path('/proc/self/mountinfo').read_text(),m,r.st_dev)

def empty_ram_firmware(ram):
    # The kernel's verified initramfs lookup starts at /lib/firmware. Permit
    # a plain unmerged initrd /lib with the artifact builder's strict symlinks,
    # or the standard audited /lib -> usr/lib; no other alias/mount/device.
    st=dir_stat(ram)
    link=os.stat('lib',dir_fd=ram,follow_symlinks=False)
    if stat.S_ISLNK(link.st_mode):
        need(os.readlink('lib',dir_fd=ram)=='usr/lib','Unexpected /lib symlink')
        base='usr/lib'
    else:
        need(stat.S_ISDIR(link.st_mode),'No native /lib directory')
        base='lib'
    q=os.dup(ram)
    try:
        for n in base.split('/'):
            nxt=childdir(q,n,st.st_dev)
            os.close(q);q=nxt
        try:
            nxt=childdir(q,'firmware',st.st_dev)
        except FileNotFoundError:
            return base+'/firmware/'+ADSP
        try:need(not os.listdir(nxt),'Unexpected firmware already in trusted RAM')
        finally:os.close(nxt)
        return base+'/firmware/'+ADSP
    finally:os.close(q)

def trusted_loader(ram,module):
    need(os.geteuid()==0 and len(os.listdir('/proc/self/task'))==1 and
         os.uname().machine=='aarch64' and os.uname().release==ABI,'Wrong early boot platform/ABI')
    base=Path('/sys/firmware/devicetree/base/compatible')
    need(base.read_bytes().split(b'\0')[:2]==[b'nothing,spacewar',b'qcom,sm7325'],'Wrong hardware compatible')
    for fd in (ram,module):
        dir_stat(fd)
        need(fs_magic(fd) in RAM_FS,'Trusted runtime is not RAM')
    here,root=os.fstat(ram),os.stat('/')
    need((here.st_dev,here.st_ino)==(root.st_dev,root.st_ino),
         'RAM descriptor is not the actual firmware-lookup root')
    empty_ram_firmware(ram)
    sysdir=os.open('/sys',D)
    try:need(fs_magic(sysdir)==SYSFS,'No genuine sysfs')
    finally:os.close(sysdir)
    sig_enforce=Path('/sys/module/module/parameters/sig_enforce')
    need(sig_enforce.read_text().strip()=='Y','Kernel module signature enforcement is required')
    need(not any(Path('/sys/module',n.rsplit('/',1)[-1]).exists() for n,_,_ in MODULES),
         'A managed target module loaded before its exact firmware check')
    p=Path('/sys/module/firmware_class/parameters/path')
    if p.exists():need(not p.read_text().strip(),'Unexpected firmware lookup override')

def store_adsp(ram,raw):
    # Bytes already verified before the kernel path may exist. The early loader
    # checks modules not already bound; no other DSP firmware is published.
    name=empty_ram_firmware(ram)
    fd=item_fd(ram,name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_CLOEXEC|os.O_NOFOLLOW,mkdir=True)
    with os.fdopen(fd,'wb') as f:
        need(f.write(raw)==len(raw),'Short trusted RAM firmware write')

def exact_modules(root):
    out=[]
    for n,sz,sha in MODULES:
        b=exact_file(root,MODPATH+n+'.ko',sz,sha)
        need(b[:7]==b'\x7fELF\x02\x01\x01' and b[18:20]==b'\xb7\0' and
             ('vermagic='+ABI+' ').encode() in b and b.endswith(b'~Module signature appended~\n'),
             'Invalid module ABI or signature envelope')
        out.append((n.rsplit('/',1)[-1],b))
    return out

def signed_module_fd(name,data):
    import fcntl
    s=os.memfd_create(name,os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING)
    rd=None
    try:
        os.fchmod(s,0o400)
        need(os.write(s,data)==len(data),'Short sealed kernel module write')
        fcntl.fcntl(s,fcntl.F_ADD_SEALS,fcntl.F_SEAL_SEAL|fcntl.F_SEAL_GROW|
                    fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_WRITE)
        mode=os.O_RDONLY|os.O_CLOEXEC
        rd=os.open('/proc/self/fd/'+str(s),mode)
        a,b=os.fstat(s),os.fstat(rd)
        need((a.st_dev,a.st_ino)==(b.st_dev,b.st_ino) and
             fcntl.fcntl(rd,fcntl.F_GETFL)&os.O_ACCMODE==os.O_RDONLY,
             'Unable to reopen private sealed module read-only')
    except BaseException:
        if rd is not None:os.close(rd)
        raise
    finally:os.close(s)
    return rd

def load_one(name,data):
    # Close the last write-open handle before kernel_read_file/deny_write_access.
    rd=signed_module_fd(name,data)
    try:
        l=ctypes.CDLL(None,use_errno=True)
        # __NR_finit_module = 273 in ARM64 asm-generic. No force/modsig flags.
        if l.syscall(ctypes.c_long(273),ctypes.c_int(rd),ctypes.c_char_p(b''),
                     ctypes.c_int(0)) != 0:
            err=ctypes.get_errno()
            raise OSError(err,os.strerror(err))
    finally:os.close(rd)
    need(Path('/sys/module',name).is_dir(),'Kernel did not expose loaded module')

def bounded(fn,seconds):
    # Driver callbacks can block uninterruptibly. Never proceed after a worker
    # which SIGKILL cannot reap. No writes/main transaction from this worker.

    out, inp=socket.socketpair(type=socket.SOCK_SEQPACKET)
    with out,inp:
        pid=os.fork()
        if pid==0:
            inp.close()
            try:
                val={'value':fn()}
            except NotReady:
                val={'not_ready':True}
            except BaseException:
                val={'failed':True}
            try:out.send(json.dumps(val,separators=(',',':')).encode())
            finally:os._exit(0)
        out.close()
        try:
            pfd=os.pidfd_open(pid)
        except OSError as exc:
            try:os.kill(pid,signal.SIGKILL)
            except ProcessLookupError:pass
            os.waitpid(pid,os.WNOHANG)
            raise CleanupFailure('cannot supervise worker; abort') from exc
        reaped=False
        deadline=time.monotonic()+seconds
        try:
            poll=select.poll();poll.register(inp.fileno(),select.POLLIN)
            if not poll.poll(max(0,int((deadline-time.monotonic())*1000))):
                raise NotReady('Kernel callback timed out')
            raw=inp.recv(2048)
            poll=select.poll();poll.register(pfd,select.POLLIN)
            if not poll.poll(max(0,int((deadline-time.monotonic())*1000))):
                raise NotReady('Kernel callback timed out')
            got,status=os.waitpid(pid,os.WNOHANG)
            if got!=pid:raise CleanupFailure('worker exit not observed')
            reaped=True
            need(os.waitstatus_to_exitcode(status)==0 and raw,'I/O worker exited unexpectedly')
            val=json.loads(raw)
            if 'not_ready' in val:raise NotReady('PMIC not available')
            need(set(val)=={'value'},'Module or physical telemetry read failed')
            return val['value']
        finally:
            try:
                if not reaped:
                    try:signal.pidfd_send_signal(pfd,signal.SIGKILL)
                    except ProcessLookupError:pass
                    poll=select.poll();poll.register(pfd,select.POLLIN)
                    if not poll.poll(1200) or os.waitpid(pid,os.WNOHANG)[0]!=pid:
                        raise CleanupFailure('kernel callback still alive; abort')
            finally:os.close(pfd)

def sys_attr(d,n):
    fd=os.open(n,RD,dir_fd=d)
    with os.fdopen(fd,'rb') as f:
        need(fs_magic(fd)==SYSFS,'Foreign power attribute')
        v=f.read(128)
    need(v.endswith(b'\n') and len(v)<128 and v.count(b'\n')==1,'Malformed kernel attribute')
    return v[:-1].decode('ascii')

def power_values(b,u):
    def v(d,name):
        src=d[name]
        need(DEC.fullmatch(src),'Non-integer kernel telemetry')
        return int(src)
    pct=v(b,'capacity');t=v(b,'temp');uv=v(b,'voltage_now');vbus=v(u,'voltage_now')
    need(b['type']=='Battery' and b['present']=='1' and b['health']=='Good' and
         b['status'] in {'Charging','Full'} and 50<=pct<=100 and 100<=t<=400 and
         3300000<=uv<=4700000,'Unsafe or unavailable battery')
    # Contemporary cable VBUS voltage, not the voltage_max capability nor a
    # host's claimed power state. No voltage or regulator values are written.
    need(u['type']=='USB' and u['online']=='1' and 4000000<=vbus<=21000000,
         'No qualified incoming wired VBUS')
    return {'percent':pct,'temperature_decic':t,'battery_uv':uv,'vbus_uv':vbus}

def genuine_power():
    from errno import EAGAIN,ETIMEDOUT
    base=Path('/sys/class/power_supply')
    def supplies():
        out=[];ids=[]
        for n,fields in [('qcom-battmgr-bat',ATTRS),('qcom-battmgr-usb',UATTRS)]:
            q=(base/n).resolve(strict=True)
            need(q.is_relative_to('/sys/devices') and q.name==n and q.parent.name=='power_supply',
                 'Foreign power_supply device')
            aux=q.parent.parent
            need(re.fullmatch(r'pmic_glink\.power-supply\.[0-9]+',aux.name) and
                 (aux/'subsystem').resolve(strict=True)==Path('/sys/bus/auxiliary') and
                 (aux/'driver').resolve(strict=True)==Path('/sys/bus/auxiliary/drivers/qcom_battmgr.pmic_glink_power_supply'),
                 'Not the kernel PMIC auxiliary battery driver')
            d=os.open(q,D)
            try:
                s=os.fstat(d);ids.append((q,aux,s.st_dev,s.st_ino))
                need(fs_magic(d)==SYSFS,'Power supply not sysfs')
                out.append({k:sys_attr(d,k) for k in fields})
            finally:os.close(d)
        need(ids[0][1]==ids[1][1],'Battery and VBUS have different PMIC owners')
        return out,ids
    try:
        rows,lids=supplies()
        adsp=[]
        for p in Path('/sys/class/remoteproc').iterdir():
            q=p.resolve(strict=True)
            need(q.is_relative_to('/sys/devices'),'Foreign remoteproc')
            d=os.open(q,D)
            try:
                f=sys_attr(d,'firmware')
                if f==ADSP:
                    adsp.append(sys_attr(d,'state'))
            finally:os.close(d)
        if adsp!=['running']:
            raise NotReady('Exact ADSP is not running')
        endpoints=[]
        for p in Path('/sys/bus/rpmsg/devices').iterdir():
            q=p.resolve(strict=True)
            need(q.is_relative_to('/sys/devices'),'Foreign RPMSG')
            d=os.open(q,D)
            try:
                if sys_attr(d,'name')=='PMIC_RTR_ADSP_APPS':
                    endpoints.append((q/'driver').resolve(strict=True))
            finally:os.close(d)
        if endpoints!=[Path('/sys/bus/rpmsg/drivers/qcom_pmic_glink_rpmsg')]:
            raise NotReady('Exact PMIC route is not connected')
        for q,parent,dev,ino in lids:
            cur=(base/q.name).resolve(strict=True)
            v=cur.stat()
            need((cur,cur.parent.parent,v.st_dev,v.st_ino)==(q,parent,dev,ino),
                 'PMIC identity changed during read')
        return power_values(*rows)
    except FileNotFoundError as e:
        raise NotReady('Pending ADSP/PMIC sysfs') from e
    except OSError as e:
        if e.errno not in (EAGAIN,ETIMEDOUT):raise
        raise NotReady('ADSP/PMIC not ready') from e

@dataclass(frozen=True)
class PowerReceipt:
    boot_sha256:str
    percent:int
    temperature_decic:int
    battery_uv:int
    vbus_uv:int
    sampled_monotonic:float

def await_samples(wait_s,sampler,clock=time.monotonic,sleep=time.sleep):
    until=clock()+wait_s;consecutive=0
    while clock()<until:
        try:state=sampler(min(14.0,until-clock()))
        except NotReady:consecutive=0
        else:
            consecutive+=1
            if consecutive==2:return state
        sleep(max(0,min(1.0,until-clock())))
    raise Refused('No two fresh genuine PMIC samples; refuse update')

def _run(hardware,ram,modules,wait_s,ops):
    need(5<=wait_s<=90,'Unsafe admission deadline')
    ops.trusted_loader(ram,modules)
    closure=ops.exact_modules(modules)
    with hardware.ro_media() as m:
        m.assert_unchanged()
        ops.verify_media(m)
        source=dict(m.profile)
        blob=ops.exact_file(m.source_root_fd,FW,FW_SIZE,FW_SHA)
        m.assert_unchanged()
    # Context must have closed the original mount before publishing firmware.
    # Any failure to unmount is a hard admission failure of the trusted adapter.
    hardware.reattest(source)
    ops.store_adsp(ram,blob)
    del blob
    for name,data in closure:
        try:ops.bounded(lambda:ops.load_one(name,data),15)
        except NotReady as exc:raise Refused('Target module did not load safely') from exc
    sample=lambda n:ops.bounded(ops.genuine_power,n)
    await_samples(wait_s,sample)
    hardware.reattest(source)
    try:result=sample(9)
    except NotReady as exc:raise Refused('No fresh PMIC at final original-media check') from exc
    return PowerReceipt(source['boot_sha256'],**result,sampled_monotonic=time.monotonic())

def admit(hardware,trusted_ram_root_fd,module_root_fd,wait_s=90):
    """Only an already authenticated pinned early host. Not a write lease.
    The caller must independently verify current power and media immediately
    before any commit. Receipt has no authority to open original read-write.
    """
    from types import SimpleNamespace
    return _run(hardware,trusted_ram_root_fd,module_root_fd,wait_s,SimpleNamespace(
        trusted_loader=trusted_loader,exact_modules=exact_modules,verify_media=verify_media,
        exact_file=exact_file,store_adsp=store_adsp,bounded=bounded,load_one=load_one,
        genuine_power=genuine_power))

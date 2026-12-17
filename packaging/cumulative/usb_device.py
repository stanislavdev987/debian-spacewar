"""Discovered native A063 DEVICE-role FunctionFS adapter; no forced UCSI/role."""
import contextlib,os,select,stat,subprocess,time
from pathlib import Path
import early_media,ffs_stage

PRODUCT='spacewar-cumulative-receiver'
SERIAL='SWCUM12-USB'
CONFIG=Path('/sys/kernel/config')
GADGET=CONFIG/'usb_gadget/spacewar-update'
OPS={'PATH':'/usr/bin:/bin','LC_ALL':'C'}
PORT='a600000.usb'
def need(ok,msg):
    if not ok:raise ValueError(msg)
def exact_role():
    items=[]
    for x in Path('/sys/class/usb_role').iterdir():
        real=x.resolve(strict=True)
        if any(p.name==PORT for p in real.parents):
            items.append(x/'role')
    need(len(items)==1 and early_media.sysread(items[0],16)=='device',
         'No single genuine A063 DEVICE role; never force a role')
def udc():
    items=[]
    for x in Path('/sys/class/udc').iterdir():
        real=x.resolve(strict=True)
        if any(p.name==PORT for p in real.parents):
            items.append(x)
    need(len(items)==1 and len(list(Path('/sys/class/udc').iterdir()))==1,
         'Expected one genuine qualified A063 USB controller')
    exact_role()
    return items[0].name
def await_exact_device(wait=55,lookup=udc,clock=time.monotonic,sleep=time.sleep):
    need(type(wait) is int and 1<=wait<=60,'Invalid UCSI readiness deadline')
    limit=clock()+wait
    while clock()<limit:
        try:return lookup()
        except (FileNotFoundError,ValueError):
            # PMIC ready can precede UCSI/physical role establishment. Poll
            # the real subsystem, without any writes or forced DWC3 role.
            sleep(max(0,min(1,limit-clock())))
    raise ValueError('No genuine ready DEVICE role before strict UCSI deadline')
def text(p,s):p.write_text(s,encoding='ascii')
def command(*args):
    subprocess.run(['/usr/bin/'+args[0],*args[1:]],check=True,timeout=25,env=OPS,stdin=subprocess.DEVNULL)
def empty(d,mode):
    d.mkdir(mode=mode)
    s=d.lstat()
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022 and d==d.resolve(strict=True),
         'Unexpected runtime gadget directory')
def drop(path,isfile=False):
    if isfile:path.unlink(missing_ok=True)
    elif path.exists():path.rmdir()

@contextlib.contextmanager
def gadget():
    early_media.ident_boot_environment('stage')
    name=await_exact_device()
    ram=Path('/run/spacewar-ffs')
    empty(ram,0o700)
    try:
        empty(GADGET,0o755)
    except BaseException:
        drop(ram);raise
    fds=[];bound=mounted=False
    s=GADGET/'strings/0x409'
    c=GADGET/'configs/c.1';cs=c/'strings/0x409'
    fun=GADGET/'functions/ffs.install'
    link=c/'ffs.install'
    try:
        for k,v in [('idVendor','0x1d6b'),('idProduct','0x0104'),('bcdUSB','0x0200'),('max_speed','high-speed')]:text(GADGET/k,v)
        s.mkdir();c.mkdir();cs.mkdir();fun.mkdir()
        for k,v in [('manufacturer','Debian Spacewar'),('product',PRODUCT),('serialnumber',SERIAL)]:text(s/k,v)
        text(cs/'configuration','Signed cumulative payload only')
        command('mount','-n','-t','functionfs','install',str(ram));mounted=True
        common=os.O_NONBLOCK|os.O_CLOEXEC|os.O_NOFOLLOW
        ep0=os.open(ram/'ep0',common|os.O_RDWR);fds.append(ep0)
        ffs_stage.register_ep0(ep0)
        os.symlink(fun,link)
        out=os.open(ram/'ep1',common|os.O_RDONLY);fds.append(out)
        inp=os.open(ram/'ep2',common|os.O_WRONLY);fds.append(inp)
        need(udc()==name,'USB identity changed before bind')
        text(GADGET/'UDC',name);bound=True
        events=select.poll();events.register(ep0,select.POLLIN)
        stop=time.monotonic()+18;enabled=False
        while time.monotonic()<stop and not enabled:
            if events.poll(300):
                data=os.read(ep0,120)
                need(data and len(data)%12==0,'Malformed FunctionFS event')
                for i in range(8,len(data),12):
                    if data[i]==2:enabled=True
                    if data[i] in (1,3):enabled=False
        need(enabled and udc()==name,'Host did not freshly enumerate functional update receiver')
        yield (out,inp)
        need(udc()==name,'Device role changed during transfer')
    finally:
        try:
            if bound:text(GADGET/'UDC','\n')
        finally:
            for fd in reversed(fds):os.close(fd)
            if mounted:command('umount','-n',str(ram))
            drop(link,True)
            for p in (fun,cs,c,s,GADGET,ram):drop(p)

def stage_once(config,kitkey,*,purpose="production"):
    # configfs itself can only be mounted by trusted early PID1, never here.
    from authorize_transport import read_config
    c=read_config(config,kitkey,required_purpose=purpose)
    fd=None
    try:
        with gadget() as (out,inp):
            fd=ffs_stage.supervised_receive(out,inp,expected_sha256=bytes.fromhex(c['transfer_sha256']),
                                            length=c['transfer_length'],timeout_s=180)
        return fd
    except BaseException:
        if fd is not None:os.close(fd)
        raise

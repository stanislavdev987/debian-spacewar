"""Actual closed early admission + verified import; no writes to userdata or B."""
import contextlib,os,time,subprocess
from pathlib import Path
from dataclasses import dataclass
import authorize_transport,carrier,early_media,early_power,ffs_stage,install_status,usb_device

@dataclass(frozen=True)
class Admitted:
    packages:authorize_transport.Verified
    qualified_original:dict
    ext4_uuid:str
    userdata_partuuid:str
    boot_b_partuuid:str
    detected_power:early_power.PowerReceipt
    session:object
    nonce:str

def fixed_leaf(path,limit):
    fd=os.open(path,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        import stat
        s=os.fstat(fd)
        if not (stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1 and
                not s.st_mode&0o022 and 0<s.st_size<=limit):
            raise ValueError('Variant from immutable signed initial image required')
        v=os.read(fd,s.st_size+1)
        if len(v)!=s.st_size:raise ValueError('Immutable staging config changed')
        return v
    finally:os.close(fd)

def load_usb_chain(ramfd):
    required=(
       ('usb/gadget/libcomposite',119569,'95b94737ad0ca18e560dc916b44885e0aec36e70f9ddc256a9788cf2a2fb8531'),
       ('usb/gadget/function/usb_f_fs',76385,'4b5d695436317d267cbdf7b85f76d9210684314c95fa0a1a7da18c97d7b4755c'),
    )
    for path,size,sha in required:
        data=early_power.exact_file(ramfd,early_power.MODPATH+path+'.ko',size,sha)
        name=path.rsplit('/',1)[-1]
        early_power.bounded(lambda:early_power.load_one(name,data),15)

@contextlib.contextmanager
def authenticated_transport():
    """Production-only PID1 preflight. No feature switch for labs/other devices.

    The authenticated owner host may act only on a durable transaction receipt
    after the original ext4 mount has closed. This receiver never writes raw B.
    """
    early_media.ident_boot_environment('stage')
    config=fixed_leaf('/etc/spacewar-stage.json',8192)
    kit=fixed_leaf('/etc/spacewar-wrapper-key.asc',65536)
    apt=fixed_leaf('/etc/spacewar-apt-release-key.asc',65536)
    authorize_transport.read_config(config,kit,required_purpose='production')
    hw=early_media.ReadOnlyHardware()
    fd=os.open('/',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        checked=early_power.admit(hw,fd,fd)
        _,_,uuid,b_uuid,ext4,source=hw.attested
        if checked.boot_sha256!=source['boot_sha256']:
            raise ValueError('Replaced input; no programming promoted')
        load_usb_chain(fd)
    finally:os.close(fd)
    cf='/sys/kernel/config'
    if any(l.split()[4]==cf for l in Path('/proc/self/mountinfo').read_text().splitlines()):
        raise ValueError('Unexpected pre-mounted configfs')
    subprocess.run(['/usr/bin/mount','-n','-t','configfs','configfs',cf],env=early_media.COMMAND_ENV,check=True,timeout=20,
                   stdin=subprocess.DEVNULL)
    try:
        params=authorize_transport.read_config(config,kit,required_purpose='production')
        with usb_device.gadget() as (ep_out,ep_in):
            from abl_receipt import fresh_session
            session=fresh_session()
            td,nonce=ffs_stage.supervised_receive(ep_out,ep_in,expected_sha256=bytes.fromhex(params['transfer_sha256']),
                                           length=params['transfer_length'],timeout_s=180,
                                           session=(session.public,session.epoch))
            try:
                ram=Path('/run/spacewar-received')
                ram.mkdir(mode=0o700)
                package=authorize_transport.receive(td,config,kit,apt,ram)
            finally:os.close(td)
            # Keep the same verified gadget after transport. The separate
            # thread cannot start a command; it reports only fixed status.
            with install_status.emit(ep_out,ep_in,carrier.h(package.normal),wait_ack=90,nonce=nonce) as status:
                hw.reattest(source)
                newer=early_power.bounded(early_power.genuine_power,9)
                refreshed=early_power.PowerReceipt(source['boot_sha256'],**newer,sampled_monotonic=time.monotonic())
                yield Admitted(package,source,ext4,uuid,b_uuid,refreshed,session,nonce),status
    finally:
        subprocess.run(['/usr/bin/umount','-n',cf],env=early_media.COMMAND_ENV,check=True,timeout=20,
                       stdin=subprocess.DEVNULL)

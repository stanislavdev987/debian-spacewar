"""Narrow functional post-transfer status; no command, log, raw access or reboot."""
import contextlib,ctypes,mmap,os,re,select,signal,time
from ffs_stage import _read,_reply,COMMAND_CAP

STATES=(b'verifying',b'verified-not-accepted',b'already-current-no-write',b'refused')
EXACT=re.compile(r'[a-f0-9]{64}\Z')
class Status:
    def __init__(self,buf):
        self.buf=buf
    def finish(self,value):
        tag=value.encode('ascii')
        if tag not in STATES[1:] or self.buf[0]!=0:raise ValueError('One final reviewed install outcome only')
        self.buf[0]=STATES.index(tag)
    @property
    def finished(self):return bool(self.buf[0])
def worker(ep_out,ep_in,buf,image):
    # Allowlist only; isolate inherited descriptors, so USB can never access
    # original media, firmware payload or the authenticated package staging.
    for entry in os.listdir('/proc/self/fd'):
        fd=int(entry)
        if fd not in (ep_out,ep_in):
            try:os.close(fd)
            except OSError:pass
    timeout=time.monotonic()+2700
    while time.monotonic()<timeout:
        try:cmd=_read(ep_out,COMMAND_CAP,timeout)
        except (EOFError,TimeoutError,OSError):return
        code=buf[0]
        if cmd==b'getvar:product':p=b'OKAYspacewar-cumulative-receiver'
        elif cmd==b'getvar:version':p=b'OKAY0.4'
        elif cmd==b'getvar:spacewar-state':p=b'OKAY'+STATES[code]
        elif cmd==b'getvar:spacewar-image-1':p=b'OKAY'+image[:32]
        elif cmd==b'getvar:spacewar-image-2':p=b'OKAY'+image[32:]
        else:p=b'FAILunsupported command'
        try:_reply(ep_in,p,timeout)
        except (EOFError,TimeoutError,OSError):return
        if cmd==b'getvar:spacewar-state' and code!=0:
            buf[1]=1 # read acknowledgement never authorizes a disk action
@contextlib.contextmanager
def emit(ep_out,ep_in,normal_sha,wait_ack=45):
    if not EXACT.fullmatch(normal_sha) or not 0<=wait_ack<=90:raise ValueError('Exact bounded status selector required')
    with mmap.mmap(-1,4096,flags=mmap.MAP_SHARED,prot=mmap.PROT_READ|mmap.PROT_WRITE) as shared:
        # No unsupervised USB worker survives a lost parent. pidfd closes
        # the race between fork and setting the death signal.
        parent=os.pidfd_open(os.getpid(),0)
        try:pid=os.fork()
        except BaseException:os.close(parent);raise
        if pid==0:
            try:
                libc=ctypes.CDLL(None,use_errno=True)
                if libc.prctl(1,signal.SIGKILL,0,0,0)!=0:os._exit(111)
                p=select.poll();p.register(parent,select.POLLIN)
                if p.poll(0):os._exit(111)
                worker(ep_out,ep_in,shared,normal_sha.encode('ascii'))
            finally:os._exit(0)
        os.close(parent)
        outcome=Status(shared)
        try:yield outcome
        finally:
            if not outcome.finished:outcome.finish('refused')
            limit=time.monotonic()+wait_ack
            rc=None
            try:
                while not shared[1] and time.monotonic()<limit:
                    p,st=os.waitpid(pid,os.WNOHANG)
                    if p:rc=st;break
                    time.sleep(0.1)
            finally:
                if rc is None:
                    try:os.kill(pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                    end=time.monotonic()+5
                    while True:
                        p,_=os.waitpid(pid,os.WNOHANG)
                        if p:break
                        if time.monotonic()>=end:raise RuntimeError('Status worker did not exit; force no reboot')
                        time.sleep(0.02)

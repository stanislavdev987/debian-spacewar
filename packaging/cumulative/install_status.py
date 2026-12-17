"""Narrow functional post-transfer status; no command, log, raw access or reboot."""
import base64,contextlib,ctypes,hmac,mmap,os,re,select,signal,struct,time
from ffs_stage import _read,_reply,COMMAND_CAP,NONCE

STATES=(b'verifying',b'verified-not-accepted',b'already-current-no-write',b'refused',b'ready-for-abl-b')
READY=4
RECEIPT_PART=48
RECEIPT_PART_LIMIT=64
RECEIPT_MAX_BYTES=RECEIPT_PART*RECEIPT_PART_LIMIT//4*3
RECEIPT_DATA=4  # status, acknowledgement, big-endian two-byte encoded length
EXACT=re.compile(r'[a-f0-9]{64}\Z')
PART=re.compile(rb'getvar:spacewar-receipt-([0-9]{2})\Z')
ACK=re.compile(rb'getvar:spacewar-receipt-ack:([a-f0-9]{32})\Z')
SIZE=b'getvar:spacewar-receipt-count'

class Status:
    def __init__(self,buf,nonce):
        self.buf=buf
        self.nonce=nonce
    def finish(self,value):
        tag=value.encode('ascii')
        permitted=(b'already-current-no-write',b'refused') if self.nonce is not None else STATES[1:READY]
        if tag not in permitted or self.finished:
            raise ValueError('One final reviewed install outcome only')
        self.buf[0]=STATES.index(tag)
    def publish(self,receipt):
        """Publish immutable signed envelope bytes prepared by trusted parent.

        Size check only: this wire layer cannot authorize host writes,
        generate signatures or validate their trust.
        """
        if self.nonce is None or self.finished or type(receipt) is not bytes or not 1<=len(receipt)<=RECEIPT_MAX_BYTES:
            raise ValueError('One bounded session receipt is required')
        coded=base64.urlsafe_b64encode(receipt).rstrip(bytes((61,)))
        struct.pack_into('>H',self.buf,2,len(coded))
        self.buf[RECEIPT_DATA:RECEIPT_DATA+len(coded)]=coded
        self.buf[0]=READY
    @property
    def finished(self):return bool(self.buf[0])
    @property
    def acknowledged(self):return bool(self.buf[1])


class Wire:
    """State reads, bounded receipt chunks and a consume-only acknowledgement."""
    def __init__(self,buf,image,nonce):
        self.buf=buf
        self.image=image
        self.nonce=nonce
        self.seen=0
    def response(self,cmd):
        code=self.buf[0]
        if cmd==b'getvar:product':p=b'OKAYspacewar-cumulative-receiver'
        elif cmd==b'getvar:version':p=b'OKAY0.4'
        elif cmd==b'getvar:is-userspace':p=b'OKAYyes'
        elif cmd==b'getvar:spacewar-state':p=b'OKAY'+STATES[code]
        elif cmd==b'getvar:spacewar-image-1':p=b'OKAY'+self.image[:32]
        elif cmd==b'getvar:spacewar-image-2':p=b'OKAY'+self.image[32:]
        elif self.nonce is not None:
            part=PART.fullmatch(cmd)
            ack=ACK.fullmatch(cmd)
            if cmd!=SIZE and part is None and ack is None:
                return b'FAILunsupported command'
            if code!=READY:
                return b'FAILreceipt not ready'
            size,=struct.unpack_from('>H',self.buf,2)
            if not 1<=size<=RECEIPT_PART_LIMIT*RECEIPT_PART:
                raise ValueError('corrupt local receipt buffer')
            count=(size+RECEIPT_PART-1)//RECEIPT_PART
            if cmd==SIZE:
                return b'OKAY'+('%02d'%count).encode('ascii')
            if part:
                i=int(part[1])
                if not 1<=i<=count:
                    return b'FAILbad receipt chunk'
                start=(i-1)*RECEIPT_PART
                return b'OKAY'+self.buf[RECEIPT_DATA+start:RECEIPT_DATA+min(start+RECEIPT_PART,size)]
            if hmac.compare_digest(self.nonce,ack[1]) and self.seen==(1<<count)-1:
                return b'OKAYreceived'
            return b'FAILwrong or incomplete receipt'
        else:p=b'FAILunsupported command'
        return p
    def sent(self,cmd,p):
        if not p.startswith(b'OKAY'):return
        if self.nonce is not None and self.buf[0]==READY:
            if part:=PART.fullmatch(cmd):
                self.seen|=1<<(int(part[1])-1)
            elif p==b'OKAYreceived' and ACK.fullmatch(cmd):
                self.buf[1]=1
        elif cmd==b'getvar:spacewar-state' and p in tuple(b'OKAY'+s for s in STATES[1:READY]):
            self.buf[1]=1


def worker(ep_out,ep_in,buf,image,nonce):
    # Allowlist only; isolate inherited descriptors, so USB can never access
    # original media, firmware payload or the authenticated package staging.
    for entry in os.listdir('/proc/self/fd'):
        fd=int(entry)
        if fd not in (ep_out,ep_in):
            try:os.close(fd)
            except OSError:pass
    wire=Wire(buf,image,nonce)
    timeout=time.monotonic()+2700
    while time.monotonic()<timeout:
        try:
            cmd=_read(ep_out,COMMAND_CAP,timeout)
            p=wire.response(cmd)
            _reply(ep_in,p,timeout)
            wire.sent(cmd,p)
        except (EOFError,TimeoutError,OSError):return
@contextlib.contextmanager
def emit(ep_out,ep_in,normal_sha,wait_ack=45,*,nonce=None):
    if not EXACT.fullmatch(normal_sha) or not 0<=wait_ack<=90:raise ValueError('Exact bounded status selector required')
    if nonce is not None:
        if type(nonce) is not str or len(nonce)!=32 or not nonce.isascii():
            raise ValueError('Invalid receipt nonce')
        nonce=nonce.encode('ascii')
        if not NONCE.fullmatch(nonce):raise ValueError('Invalid receipt nonce')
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
                worker(ep_out,ep_in,shared,normal_sha.encode('ascii'),nonce)
            finally:os._exit(0)
        os.close(parent)
        outcome=Status(shared,nonce)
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

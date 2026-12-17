"""Single-payload USB import. No repository, block devices, sysfs or install writes.
Use inside a trusted, temporary updater only. Caller owns signed archive validation,
DEVICE-role/UDC binding, other admission gates, and all eventual writes.
"""
import array, errno, fcntl, hashlib, hmac, os, re, select, signal, socket, stat, struct, time

HARD_CAP = 64 * 1024 * 1024
COMMAND_CAP = 4096  # wire command boundary, not raw payload read size
CHUNK = 64 * 1024
VERBS = {
    b'getvar:version': b'OKAY0.4',
    b'getvar:product': b'OKAYspacewar-cumulative-receiver',
    b'getvar:is-userspace': b'OKAYyes',
}
DOWNLOAD = re.compile(rb'download:([0-9a-fA-F]{8})\Z')
NONCE = re.compile(rb'[a-f0-9]{32}\Z')
PUBLIC = re.compile(rb'[a-f0-9]{64}\Z')
CHALLENGE = re.compile(rb'getvar:spacewar-challenge:([a-f0-9]{32})\Z')
KEY_VARS = (b'getvar:spacewar-session-key-1',b'getvar:spacewar-session-key-2')
EPOCH_VAR = b'getvar:spacewar-epoch'


def session_wire(session):
    """Accept only the public key and epoch, not the signing object."""
    if session is None:
        return None
    if (type(session) is not tuple or len(session) != 2 or
        any(type(s) is not str for s in session)):
        raise ValueError('invalid public session contract')
    pub, epoch = (s.encode('ascii') for s in session)
    if not (PUBLIC.fullmatch(pub) and NONCE.fullmatch(epoch)):
        raise ValueError('invalid public session identity')
    return pub, epoch


SEALS = (fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW |
         fcntl.F_SEAL_WRITE | fcntl.F_SEAL_SEAL)


def descriptors():
    def speed(size):
        interface = bytes((9, 4, 0, 0, 2, 0xff, 0x42, 3, 1))
        ep_out = struct.pack('<BBBBHB', 7, 5, 1, 2, size, 0)
        ep_in = struct.pack('<BBBBHB', 7, 5, 0x82, 2, size, 0)
        return interface + ep_out + ep_in
    parts = speed(64) + speed(512)
    desc = struct.pack('<IIIII', 3, 20 + len(parts), 3, 3, 3) + parts
    label = b'Spacewar signed update import\0'
    strings = struct.pack('<IIIIH', 2, 18 + len(label), 1, 1, 0x0409) + label
    return desc, strings


def register_ep0(ep0):
    """Called before binding UDC. FunctionFS expects one write per structure."""
    for record in descriptors():
        if os.write(ep0, record) != len(record):
            raise OSError('partial FunctionFS descriptor or string write')


def _poll(fd, mask, end):
    p = select.poll()
    p.register(fd, mask)
    while True:
        ms = int(1000 * (end - time.monotonic()))
        if ms <= 0:
            raise TimeoutError('USB import timed out')
        ev = p.poll(ms)
        if not ev:
            raise TimeoutError('USB import timed out')
        flags = ev[0][1]
        if flags & (select.POLLERR | select.POLLNVAL):
            raise OSError(errno.ENODEV, 'USB endpoint disconnected')
        if flags & mask:
            return
        if flags & select.POLLHUP:
            raise EOFError('USB endpoint disconnected')


def _read(fd, n, end):
    while True:
        _poll(fd, select.POLLIN, end)
        try:
            data = os.read(fd, n)
        except BlockingIOError:
            continue
        if not data:
            raise EOFError('USB endpoint short read')
        return data


def _reply(fd, data, end):
    if not 4 <= len(data) <= 64:
        raise ValueError('invalid Fastboot reply')
    while True:
        _poll(fd, select.POLLOUT, end)
        try:
            if os.write(fd, data) != len(data):
                raise OSError('partial Fastboot packet write')
            return
        except BlockingIOError:
            continue


def receive(ep_out, ep_in, *, expected_sha256, length, timeout_s=180, session=None):
    """Return sealed anonymous RAM fd ONLY after exact SHA+length match.

    Control is strictly read-only getvar plus the same single termux-fastboot
    stage payload on the wire. disconnect/error -> no returned FD, reset caller.
    Do not interpret a returned FD as a valid OpenPGP signature or an approved write.
    """
    if type(expected_sha256) is not bytes or len(expected_sha256) != 32:
        raise ValueError('trusted SHA-256 is required')
    if type(length) is not int or not 0 < length <= HARD_CAP:
        raise ValueError('unapproved size')
    if not 0 < timeout_s <= 300:
        raise ValueError('duration outside limit')
    public = session_wire(session)
    nonce = None
    end = time.monotonic() + timeout_s
    # Argument FDs are private endpoint copies, never sockets from the Internet.
    os.set_blocking(ep_out, False)
    os.set_blocking(ep_in, False)
    # A captured loop cannot keep the early boot alive indefinitely.
    for _ in range(32):
        cmd = _read(ep_out, COMMAND_CAP, end)
        want = DOWNLOAD.fullmatch(cmd)
        if cmd in VERBS:
            _reply(ep_in, VERBS[cmd], end)
            continue
        if cmd == b'getvar:max-download-size':
            _reply(ep_in, ('OKAY0x%x' % length).encode('ascii'), end)
            continue
        if public is not None:
            challenge = CHALLENGE.fullmatch(cmd)
            if challenge:
                offered = challenge[1]
                if nonce is not None and not hmac.compare_digest(nonce, offered):
                    _reply(ep_in, b'FAILdifferent challenge', end)
                else:
                    nonce = offered
                    _reply(ep_in, b'OKAY' + nonce, end)
                continue
            if cmd == EPOCH_VAR:
                _reply(ep_in, b'OKAY' + public[1], end)
                continue
            if cmd in KEY_VARS:
                pos = KEY_VARS.index(cmd) * 32
                _reply(ep_in, b'OKAY' + public[0][pos:pos+32], end)
                continue
            if want and nonce is None:
                _reply(ep_in, b'FAILchallenge required', end)
                continue
        if not want:
            _reply(ep_in, b'FAILunsupported command', end)
            continue
        if int(want[1], 16) != length:
            _reply(ep_in, b'FAILunexpected size', end)
            continue
        fd = os.memfd_create('spacewar-signed-import', flags=os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        os.fchmod(fd,0o600)  # importer refuses group/world-writable transport FDs
        try:
            _reply(ep_in, b'DATA' + ('%08x' % length).encode('ascii'), end)
            count, check = 0, hashlib.sha256()
            while count < length:
                chunk = _read(ep_out, CHUNK, end)
                if count + len(chunk) > length:
                    _reply(ep_in, b'FAILoversize payload', end)
                    raise ValueError('oversize payload')
                n = os.write(fd, chunk)
                if n != len(chunk):
                    raise OSError('short RAM payload write')
                count += n
                check.update(chunk)
            if not hmac.compare_digest(check.digest(), expected_sha256):
                _reply(ep_in, b'FAILwrong payload digest', end)
                raise ValueError('wrong payload digest')
            fcntl.fcntl(fd, fcntl.F_ADD_SEALS, SEALS)
            if fcntl.fcntl(fd, fcntl.F_GET_SEALS) != SEALS:
                raise OSError('memfd seals not applied')
            os.lseek(fd, 0, os.SEEK_SET)
            _reply(ep_in, b'OKAY', end)
        except BaseException:
            os.close(fd)
            raise
        return fd if public is None else (fd,nonce.decode('ascii'))
    raise ValueError('too many USB requests')

class TransportCleanupError(RuntimeError):
    """Supervisor cannot prove that the worker exited; forbid further install."""


def _valid_staged(fd, length, expected_sha256, end):
    st = os.fstat(fd)
    if (not stat.S_ISREG(st.st_mode) or st.st_size != length or
        fcntl.fcntl(fd, fcntl.F_GET_SEALS) != SEALS):
        raise ValueError('invalid staged FD')
    check, off = hashlib.sha256(), 0
    while off < length:
        if time.monotonic() >= end:
            raise TimeoutError('staging deadline expired')
        part = os.pread(fd, min(CHUNK, length-off), off)
        if not part:
            raise ValueError('short staged FD')
        check.update(part)
        off += len(part)
    if not hmac.compare_digest(check.digest(), expected_sha256):
        raise ValueError('staged SHA-256 mismatch')


def supervised_receive(ep_out, ep_in, *, expected_sha256, length, timeout_s=180, session=None):
    """Hard deadline with private Unix FD passing. Early single-threaded caller.

    FunctionFS bulk endpoint file_operations do not implement poll and synchronous
    IO may block after polling even with O_NONBLOCK. Parent must never read bulk
    endpoints, waitpid blocking on a live child, or consider incomplete USB valid.
    Caller owns opening endpoints, role/UDC, ep0 state, unbind and public signatures.
    """
    if (type(expected_sha256) is not bytes or len(expected_sha256) != 32 or
        type(length) is not int or not 0 < length <= HARD_CAP or
        not 0 < timeout_s <= 300):
        raise ValueError('incorrect import contract')
    public = session_wire(session)
    # Never return both endpoint FDs and the payload to a worker on a write path.
    sender, receiver = socket.socketpair(type=socket.SOCK_SEQPACKET)
    with sender, receiver:
        pid = os.fork()
        if pid == 0:
            receiver.close()
            # Only endpoint and private IPC descriptors; carrier process must not
            # hold a block writer or writable disk mount at fork.
            for name in os.listdir('/proc/self/fd'):
                i = int(name)
                if i > 2 and i not in (sender.fileno(),ep_out,ep_in):
                    try:
                        os.close(i)
                    except OSError:
                        pass
            try:
                kwargs={} if public is None else {'session':session}
                result=receive(ep_out,ep_in,expected_sha256=expected_sha256,
                               length=length,timeout_s=timeout_s,**kwargs)
                fd,rec = (result,b'S') if public is None else (result[0],b'S'+result[1].encode('ascii'))
                try:
                    sender.sendmsg([rec],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,
                                             array.array('i',[fd]))])
                finally:
                    os.close(fd)
            except BaseException:
                sender.close()
                os._exit(2)
            sender.close()
            os._exit(0)
        sender.close()
        end=time.monotonic() + timeout_s
        got=[]
        pfd=None
        worker_exited=False
        try:
            pfd=os.pidfd_open(pid)
            _poll(receiver.fileno(),select.POLLIN,end)
            packet, ancillary, flags, _=receiver.recvmsg(
                1 if public is None else 33,socket.CMSG_SPACE(4),socket.MSG_CMSG_CLOEXEC)
            for level, typ, data in ancillary:
                if level==socket.SOL_SOCKET and typ==socket.SCM_RIGHTS:
                    a=array.array('i')
                    a.frombytes(data[:len(data)-len(data)%a.itemsize])
                    got.extend(a)
            valid = packet==b'S' if public is None else (
                packet[:1]==b'S' and bool(NONCE.fullmatch(packet[1:])))
            if (not valid or flags & (socket.MSG_CTRUNC|socket.MSG_TRUNC) or
                len(got) != 1):
                raise ValueError('USB worker did not produce a sealed staged file')
            _valid_staged(got[0],length,expected_sha256,end)
            _poll(pfd,select.POLLIN,end)
            ret,status=os.waitpid(pid,os.WNOHANG)
            if ret!=pid:
                raise TransportCleanupError('USB worker exit was not observed')
            worker_exited=True
            if os.waitstatus_to_exitcode(status) != 0:
                raise ValueError('USB worker failed')
            fd=got.pop()
            return fd if public is None else (fd,packet[1:].decode('ascii'))
        finally:
            for fd in got:
                os.close(fd)
            if not worker_exited:
                if pfd is None:
                    # Child PID is still ours and cannot be reused until waitpid.
                    try:
                        os.kill(pid,signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    os.waitpid(pid,os.WNOHANG)
                    raise TransportCleanupError('cannot supervise USB worker')
                try:
                    signal.pidfd_send_signal(pfd,signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    _poll(pfd,select.POLLIN,time.monotonic()+2)
                    ret,_=os.waitpid(pid,os.WNOHANG)
                    if ret!=pid:
                        raise TransportCleanupError('USB worker cleanup not observed')
                except (ValueError, OSError, EOFError, TimeoutError) as exc:
                    raise TransportCleanupError('USB worker still active; stop the updater') from exc
            if pfd is not None:
                os.close(pfd)

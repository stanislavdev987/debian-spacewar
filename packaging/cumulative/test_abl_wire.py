"""Private transport contract tests: no Fastboot flash, USB hardware or mounts."""
import base64, hashlib, mmap, os, socket, unittest
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
import ffs_stage as f
import install_status as o

PUBLIC=('12'*32)
EPOCH=('34'*16)
NONCE=('5a'*16)
NONCE_2=('78'*16)
N=NONCE.encode()
ASK=b'getvar:spacewar-challenge:'
COUNT=b'getvar:spacewar-receipt-count'
PART=b'getvar:spacewar-receipt-'
ACK=b'getvar:spacewar-receipt-ack:'

class Stage(unittest.TestCase):
    def exercise(self,fn):
        with ExitStack() as st:
            host, device=[st.enter_context(s) for s in socket.socketpair(type=socket.SOCK_SEQPACKET)]
            host.settimeout(1)
            data=b'ACTUAL-TEST-SIGNAL'
            tx=lambda b:(host.sendall(b),host.recv(64))[1]
            # Fork occurs in the supervised caller's main thread. The dummy
            # host uses a different process (no simultaneous fork of a thread).
            p=os.fork()
            if p==0:
                try:
                    self.assertEqual(tx(b'getvar:spacewar-session-key-1'),b'OKAY'+PUBLIC[:32].encode())
                    self.assertEqual(tx(b'getvar:spacewar-session-key-2'),b'OKAY'+PUBLIC[32:].encode())
                    self.assertEqual(tx(b'getvar:spacewar-epoch'),b'OKAY'+EPOCH.encode())
                    self.assertEqual(tx(b'download:00000012'),b'FAILchallenge required')
                    self.assertEqual(tx(ASK+N.upper()),b'FAILunsupported command')
                    self.assertEqual(tx(ASK+N),b'OKAY'+N)
                    self.assertEqual(tx(ASK+NONCE_2.encode()),b'FAILdifferent challenge')
                    self.assertEqual(tx(ASK+N),b'OKAY'+N)
                    dl=('%08x'%len(data)).encode()
                    self.assertEqual(tx(b'download:'+dl),b'DATA'+dl)
                    self.assertEqual(tx(data),b'OKAY')
                except BaseException:
                    os._exit(1)
                os._exit(0)
            try:
                fd,nonce=fn(device.fileno(),device.fileno(),length=len(data),
                            expected_sha256=hashlib.sha256(data).digest(),
                            timeout_s=2,session=(PUBLIC,EPOCH))
                st.callback(os.close,fd)
                self.assertEqual(nonce,NONCE)
                self.assertEqual(os.pread(fd,len(data),0),data)
            finally:
                _,rc=os.waitpid(p,0)
                self.assertEqual(os.waitstatus_to_exitcode(rc),0)
    def test_wire(self):self.exercise(f.receive)
    def test_privsep_parent_captures_nonce_with_validated_fd(self):self.exercise(f.supervised_receive)
    def test_bad_trust_inputs(self):
        for x in (('',EPOCH),(PUBLIC,EPOCH.upper().replace('34','CD')),
                  (PUBLIC,' '), (PUBLIC,EPOCH,NONCE), [PUBLIC,EPOCH]):
            with self.subTest(x=x):
                with self.assertRaises((ValueError,TypeError)):f.session_wire(x)

class Receipt(unittest.TestCase):
    def test_before_durable_publication_stale_and_complete(self):
        with mmap.mmap(-1,4096) as mem:
            w=o.Wire(mem,b'1'*64,N)
            s=o.Status(mem,N)
            self.assertEqual(w.response(COUNT),b'FAILreceipt not ready')
            self.assertEqual(w.response(ACK+N),b'FAILreceipt not ready')
            self.assertEqual(w.response(PART+b'01'),b'FAILreceipt not ready')
            self.assertEqual(w.response(b'getvar:spacewar-state'),b'OKAYverifying')
            for invalid in (b'',bytes(o.RECEIPT_MAX_BYTES+1),bytearray(b'x')):
                with self.assertRaises(ValueError):s.publish(invalid)
            with self.assertRaises(ValueError):s.finish('verified-not-accepted')
            fixture=b'{"bounded":"'+b'Z'*1120+b'"}'
            s.publish(fixture)
            self.assertTrue(s.finished)
            with self.assertRaises(ValueError):s.publish(b'new')
            self.assertEqual(w.response(b'getvar:spacewar-state'),b'OKAYready-for-abl-b')
            w.sent(b'getvar:spacewar-state',b'OKAYready-for-abl-b')
            self.assertFalse(s.acknowledged)
            count=int(w.response(COUNT)[4:])
            self.assertEqual(w.response(PART+b'00'),b'FAILbad receipt chunk')
            self.assertEqual(w.response(PART+b'99'),b'FAILbad receipt chunk')
            self.assertEqual(w.response(ACK+N),b'FAILwrong or incomplete receipt')
            pieces={}
            for i in reversed(range(1,count+1)):
                k=PART+('%02d'%i).encode();piece=w.response(k)
                self.assertTrue(piece.startswith(b'OKAY'))
                self.assertLessEqual(len(piece),52)
                pieces[i]=piece[4:]
                if i!=1:w.sent(k,piece)
            self.assertEqual(w.response(ACK+N),b'FAILwrong or incomplete receipt')
            w.sent(PART+b'01',b'OKAY'+pieces[1])
            coded=b''.join(pieces[i] for i in range(1,count+1))
            self.assertEqual(base64.b64decode(coded+b'='*((-len(coded))%4),altchars=b'-_',validate=True),fixture)
            self.assertEqual(w.response(ACK+NONCE_2.encode()),b'FAILwrong or incomplete receipt')
            self.assertFalse(s.acknowledged)
            answer=w.response(ACK+N)
            self.assertEqual(answer, b'OKAYreceived')
            self.assertFalse(s.acknowledged)
            w.sent(ACK+N,answer)
            self.assertTrue(s.acknowledged)
            self.assertEqual(w.response(ACK+N),b'OKAYreceived')
            for forbidden in (b'flash:boot_b',b'reboot',b'reboot-bootloader',
                              b'oem apply',b'getvar:raw',b'getvar:spacewar-receipt-001'):
                self.assertEqual(w.response(forbidden),b'FAILunsupported command')

    def test_child_serves_receipt_while_parent_owns_durable_work(self):
        with ExitStack() as st:
            host, device=[st.enter_context(s) for s in socket.socketpair(type=socket.SOCK_SEQPACKET)]
            host.settimeout(1)
            send=lambda b:(host.sendall(b),host.recv(64))[1]
            with o.emit(device.fileno(),device.fileno(),'a'*64,wait_ack=2,nonce=NONCE) as s:
                self.assertEqual(send(b'getvar:spacewar-state'),b'OKAYverifying')
                self.assertEqual(send(COUNT),b'FAILreceipt not ready')
                s.publish(b'receipt test')
                self.assertEqual(send(COUNT),b'OKAY01')
                self.assertEqual(send(PART+b'01'),b'OKAYcmVjZWlwdCB0ZXN0')
                self.assertEqual(send(ACK+N),b'OKAYreceived')

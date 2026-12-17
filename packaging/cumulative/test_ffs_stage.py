import fcntl, hashlib, os, queue, socket, struct, threading, unittest
import ffs_stage as p


class Wire(unittest.TestCase):
    def run_receiver(self, data, scripted, timeout=0.3):
        host_tx, ep_out = socket.socketpair(type=socket.SOCK_SEQPACKET)
        host_rx, ep_in = socket.socketpair(type=socket.SOCK_SEQPACKET)
        host_rx.settimeout(1)
        result = queue.Queue()
        def run():
            try:
                result.put(p.receive(ep_out.fileno(), ep_in.fileno(),
                           expected_sha256=hashlib.sha256(data).digest(),
                           length=len(data), timeout_s=timeout))
            except Exception as exc:
                result.put(exc)
        for x in (host_tx, ep_out, host_rx, ep_in):
            self.addCleanup(x.close)
        t = threading.Thread(target=run)
        t.start()
        def req(v):
            host_tx.sendall(v)
            return host_rx.recv(64)
        scripted(host_tx, req)
        t.join(1)
        self.assertFalse(t.is_alive(), 'hung USB worker')
        return result.get_nowait()

    def test_descriptors(self):
        a, s = p.descriptors()
        self.assertEqual(struct.unpack_from('<IIIII', a), (3, 66, 3, 3, 3))
        for base, n in ((20,64),(43,512)):
            self.assertEqual(a[base+5:base+8], bytes((0xff,0x42,3)))
            self.assertEqual(struct.unpack_from('<BBBBHB',a,base+9),(7,5,1,2,n,0))
            self.assertEqual(struct.unpack_from('<BBBBHB',a,base+16),(7,5,0x82,2,n,0))
        self.assertEqual(struct.unpack_from('<IIIIH',s), (2,len(s),1,1,0x409))

    def test_allowlist_and_real_stage_packet(self):
        data = b'A'*65536+b'B'*171
        def step(tx, req):
            self.assertEqual(req(b'getvar:product'), b'OKAYspacewar-cumulative-receiver')
            self.assertEqual(req(b'getvar:max-download-size'), b'OKAY0x100ab')
            for v in (b'upload', b'flash:boot_a', b'flash:userdata', b'erase:userdata',
                      b'set_active:a',b'reboot',b'oem shell',b'boot',b'getvar:serialno'):
                self.assertEqual(req(v), b'FAILunsupported command')
            self.assertEqual(req(b'download:000100AB'), b'DATA000100ab')
            tx.sendall(data[:65536])
            self.assertEqual(req(data[65536:]), b'OKAY')
        fd=self.run_receiver(data, step)
        self.assertIsInstance(fd, int)
        self.addCleanup(os.close,fd)
        self.assertEqual(os.read(fd,len(data)),data)
        self.assertEqual(fcntl.fcntl(fd,fcntl.F_GET_SEALS),p.SEALS)
        with self.assertRaises(PermissionError):
            os.pwrite(fd,b'X',0)

    def test_tamper(self):
        def step(tx, req):
            self.assertEqual(req(b'download:00000004'),b'DATA00000004')
            self.assertEqual(req(b'ABXX'),b'FAILwrong payload digest')
        self.assertIsInstance(self.run_receiver(b'ABCD',step),ValueError)

    def test_oversize(self):
        def step(tx, req):
            self.assertEqual(req(b'download:00000005'),b'FAILunexpected size')
            self.assertEqual(req(b'download:00000004'),b'DATA00000004')
            self.assertEqual(req(b'ABCDE'),b'FAILoversize payload')
        self.assertIsInstance(self.run_receiver(b'ABCD',step),ValueError)

    def test_detach_fails_stage(self):
        def step(tx, req):
            self.assertEqual(req(b'download:00000004'),b'DATA00000004')
            tx.sendall(b'ABC')
            tx.shutdown(socket.SHUT_WR)
        self.assertIsInstance(self.run_receiver(b'ABCD',step),EOFError)

    def test_timeout_no_partial_stage(self):
        def step(tx, req):
            self.assertEqual(req(b'download:00000004'),b'DATA00000004')
        self.assertIsInstance(self.run_receiver(b'ABCD',step),TimeoutError)

    def test_command_limit(self):
        def step(tx, req):
            for _ in range(32):
                self.assertEqual(req(b'getvar:product'),b'OKAYspacewar-cumulative-receiver')
        self.assertIsInstance(self.run_receiver(b'ABCD',step),ValueError)

if __name__ == '__main__':
    unittest.main(verbosity=2)

class Supervisor(unittest.TestCase):
    def options(self,data,t=0.25):
        return {'expected_sha256':hashlib.sha256(data).digest(),
                'length':len(data),'timeout_s':t}

    def test_parent_forces_deadline_even_if_bulk_worker_never_wakes(self):
        from unittest.mock import patch
        import time
        def never(*args,**kw):
            time.sleep(20)
        start=time.monotonic()
        with patch.object(p,'receive',never):
            with self.assertRaises(TimeoutError):
                p.supervised_receive(0,1,**self.options(b'ABCD'))
        self.assertLess(time.monotonic()-start,1.5)

    def test_parent_rehashes_sealed_ram(self):
        from unittest.mock import patch
        def fake(*a, **kw):
            fd=os.memfd_create('fixture',flags=os.MFD_ALLOW_SEALING)
            os.write(fd,b'1234')
            fcntl.fcntl(fd,fcntl.F_ADD_SEALS,p.SEALS)
            return fd
        with patch.object(p,'receive',fake):
            with self.assertRaisesRegex(ValueError,'SHA-256'):
                p.supervised_receive(0,1,**self.options(b'ABCD'))
            fd=p.supervised_receive(0,1,**self.options(b'1234'))
            self.addCleanup(os.close,fd)
            self.assertEqual(os.pread(fd,4,0),b'1234')

    def test_parent_rejects_unsealed_fd(self):
        from unittest.mock import patch
        def fake(*a, **kw):
            fd=os.memfd_create('fixture',flags=os.MFD_ALLOW_SEALING)
            os.write(fd,b'ABCD')
            return fd
        with patch.object(p,'receive',fake):
            with self.assertRaisesRegex(ValueError,'invalid staged FD'):
                p.supervised_receive(0,1,**self.options(b'ABCD'))

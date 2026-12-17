"""Socket fixture for fixed functional status verbs, never a hardware test."""
import socket,unittest
import install_status as st
class FixedStatus(unittest.TestCase):
    def test_status_cannot_act_and_only_one_outcome(self):
        a,b=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        try:
            with st.emit(b.fileno(),b.fileno(),'c'*64,wait_ack=2) as status:
                a.settimeout(2)
                def ask(message):a.send(message);return a.recv(100)
                self.assertEqual(ask(b'getvar:spacewar-state'),b'OKAYverifying')
                self.assertEqual(ask(b'getvar:spacewar-image-1'),b'OKAY'+b'c'*32)
                self.assertEqual(ask(b'getvar:spacewar-image-2'),b'OKAY'+b'c'*32)
                for cmd in (b'flash:boot_b',b'erase:userdata',b'oem spacewar-apply',b'reboot',b'download:00000100'):
                    self.assertTrue(ask(cmd).startswith(b'FAIL'))
                status.finish('verified-not-accepted')
                self.assertEqual(ask(b'getvar:spacewar-state'),b'OKAYverified-not-accepted')
                with self.assertRaises(ValueError):status.finish('already-current-no-write')
        finally:a.close();b.close()
if __name__=='__main__':unittest.main(verbosity=2)

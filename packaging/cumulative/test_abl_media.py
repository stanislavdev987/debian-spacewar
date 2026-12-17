"""Offline geometry validation using the actual parser and tiny regular files."""
import os,struct,tempfile,unittest
import early_media as m
class Media(unittest.TestCase):
    def setUp(self):
        self.p=m.Part('userdata','sda1','never-used-fixture',0,m.DATA_SIZE,4096,'test')
    def image(self,n,fs=1,incompat=0x80,ro=0,last=0):
        b=bytearray(1024)
        b[0x38:0x3a]=b'\x53\xef'
        for off,val in ((4,n),(0x150,0),(0x18,2),(0x60,incompat),(0x64,ro),(0xe8,last)):
            struct.pack_into('<I',b,off,val)
        struct.pack_into('<H',b,0x3a,fs)
        with tempfile.TemporaryFile() as x:
            x.write(bytes(1024)+b);x.flush()
            m.geometry(x.fileno(),self.p)
    def test_exact_fresh_full_not_intermediate(self):
        self.image(2097152);self.image(59299283)
        for n in (2097151,2097153,4194304,59299282,59299284):
            with self.subTest(n=n),self.assertRaisesRegex(ValueError,'partially expanded'):self.image(n)
    def test_recovery_orphans_and_errors_never_replay(self):
        for arg in ({'fs':3},{'fs':4},{'incompat':0x84},{'ro':0x10000},{'last':1}):
            with self.subTest(arg=arg),self.assertRaisesRegex(ValueError,'recovery'):
                self.image(2097152,**arg)
if __name__=='__main__':unittest.main()

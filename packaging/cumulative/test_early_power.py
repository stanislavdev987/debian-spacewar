import contextlib,fcntl,hashlib,os,pathlib,tempfile,time,unittest
from types import SimpleNamespace
import early_power as p

SAMPLE={'percent':75,'temperature_decic':280,'battery_uv':4192000,'vbus_uv':5000000}
BOOT={'boot_sha256':'6296dcf65266da4c92c515d1e76cf4890355554b7febca6427a286cf8558225a'}

class Fakes:
    def __init__(self,fail=None):
        self.log=[];self.fail=fail;self.mounted=False
        self.lease=SimpleNamespace(source_root_fd=51,profile=BOOT,assert_unchanged=lambda:self.rec('check'))
        self.ops=SimpleNamespace(trusted_loader=lambda *_:self.rec('platform'),
            exact_modules=lambda *_:(self.rec('modules') or [(x[0].split('/')[-1],bytes([i]))
            for i,x in enumerate(p.MODULES)]),
            verify_media=lambda *_:self.rec('media'),
            exact_file=lambda *a:(self.rec('firmware') or self.firmware(a)),
            store_adsp=lambda *_:self.rec('ram'),bounded=lambda f,*_:f(),
            load_one=lambda name,_:self.rec(name),genuine_power=lambda:self.rec('power') or SAMPLE)
    def rec(self,item):
        self.log.append(item)
        if self.fail==item:raise p.Refused(item)
    def firmware(self,a):
        assert self.mounted and a==(51,p.FW,p.FW_SIZE,p.FW_SHA)
        return b'exact OEM test fake'
    @contextlib.contextmanager
    def ro_media(self):
        self.rec('mount')
        self.mounted=True
        try:yield self.lease
        finally:
            self.mounted=False
            self.rec('unmount')
    def reattest(self,profile):
        assert not self.mounted and profile==BOOT
        self.rec('reattest')

class Gate(unittest.TestCase):
    def run_fake(self,x):
        orig=p.await_samples
        try:
            def two(_,sample):
                return orig(10,sample,clock=lambda:1,sleep=lambda _:None)
            p.await_samples=two
            return p._run(x,70,71,90,x.ops)
        finally:p.await_samples=orig
    def test_order_two_and_last_power(self):
        x=Fakes();v=self.run_fake(x)
        self.assertEqual(x.log,['platform','modules','mount','check','media','firmware','check',
            'unmount','reattest','ram','qcom_pd_mapper','qcom_common','qcom_pil_info','qcom_q6v5',
            'fsa4480','qcom_q6v5_pas','power','power','reattest','power'])
        self.assertEqual(v.boot_sha256,BOOT['boot_sha256'])
        for n,v0 in SAMPLE.items():self.assertEqual(getattr(v,n),v0)
    def test_fail_early_before_any_module(self):
        for f in ('platform','modules','mount','check','media','firmware','unmount','reattest','ram'):
            with self.subTest(f=f):
                x=Fakes(f)
                with self.assertRaises(p.Refused):self.run_fake(x)
                self.assertNotIn('qcom_pd_mapper',x.log)
                self.assertNotIn('power',x.log)
                self.assertFalse(x.mounted)
    def test_mid_module_failure(self):
        x=Fakes('qcom_common')
        with self.assertRaises(p.Refused):self.run_fake(x)
        self.assertNotIn('fsa4480',x.log)
        self.assertNotIn('power',x.log)
    def test_final_power_is_requalified(self):
        x=Fakes()
        def sample():
            if x.log.count('power')==2:raise p.NotReady('removed cable')
            x.rec('power')
            return SAMPLE
        x.ops.genuine_power=sample
        with self.assertRaisesRegex(p.Refused,'No fresh PMIC'):
            self.run_fake(x)
        self.assertEqual(x.log[-1],'reattest')
    def test_sealed_module_fd_readonly(self):
        fd=p.signed_module_fd('fake',b'baseline')
        try:
            self.assertEqual(os.pread(fd,8,0),b'baseline')
            self.assertEqual(fcntl.fcntl(fd,fcntl.F_GETFL)&os.O_ACCMODE,os.O_RDONLY)
            f=fcntl.fcntl(fd,fcntl.F_GET_SEALS)
            self.assertEqual(f,fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_WRITE|fcntl.F_SEAL_SEAL)
        finally:os.close(fd)
    def test_read_same_release_binary_closure(self):
        k=pathlib.Path(__file__).with_name('kernel')
        fd=os.open(k,p.D)
        try:
            # CI QA data extracted by ordinary isolated host uid; require root
            # ownership in physical code, but translate only that test fixture.
            real=p.dir_stat;real_fstat=os.fstat
            def root_fstat(fd):
                s=real_fstat(fd)
                return SimpleNamespace(**({n:getattr(s,n) for n in dir(s) if n.startswith('st_')}|{'st_uid':0}))
            try:
                os.fstat=root_fstat
                result=p.exact_modules(fd)
            finally:os.fstat=real_fstat
            self.assertEqual(len(result),6)
            self.assertEqual([hashlib.sha256(b).hexdigest() for _,b in result],
                             [m[2] for m in p.MODULES])
        finally:os.close(fd)

class Validation(unittest.TestCase):
    def test_actual_samples_allow_only_known_state(self):
        b=dict(type='Battery',present='1',status='Charging',health='Good',capacity='75',
               temp='280',voltage_now='4192000')
        u=dict(type='USB',online='1',voltage_now='5000000')
        self.assertEqual(p.power_values(b,u),SAMPLE)
        for target,n,v in ((0,'capacity','0'),(0,'capacity','49'),(0,'health','Unknown'),
          (0,'present','0'),(0,'status','Discharging'),(0,'temp','401'),(0,'voltage_now','1'),
          (1,'online','0'),(1,'type','Mains'),(1,'voltage_now','0'),(1,'voltage_now','5000')):
            with self.subTest(n=n,v=v),self.assertRaises(p.Refused):
                a,z=dict(b),dict(u)
                (a if target==0 else z)[n]=v
                p.power_values(a,z)
    def test_mount_no_journal_replay_no_alias(self):
        m='77 1 8:12 / /run/orig ro,nosuid,nodev,noexec - ext4 /dev/sda12 ro,norecovery'
        dev=os.makedev(8,12)
        p.verify_mountinfo(m,'/run/orig',dev)
        for bad in (m.replace('norecovery','rw'),m.replace('nosuid,',''),
                    m.replace('8:12','8:9'), m.replace(' / /run',' /a /run'),
                    m+'\n'+m.replace('/run/orig','/run/alias'),
                    m+'\n'+m.replace('/run/orig','/run/orig/nested').replace('8:12','8:13')):
            with self.subTest(bad=bad),self.assertRaises(p.Refused):
                p.verify_mountinfo(bad,'/run/orig',dev)
    def test_callback_timeout_and_success(self):
        start=time.monotonic()
        with self.assertRaises(p.NotReady):
            p.bounded(lambda:time.sleep(10),0.2)
        self.assertLess(time.monotonic()-start,1.8)
        self.assertEqual(p.bounded(lambda:SAMPLE,1),SAMPLE)
    def test_retry_requires_two_measured_snapshots(self):
        r=iter([SAMPLE,None,SAMPLE,SAMPLE]); tk=[0.0]
        def t():return tk[0]
        def sleep(s):tk[0]+=s
        def sample(_):
            v=next(r)
            if v is None:raise p.NotReady()
            return v
        self.assertEqual(p.await_samples(6,sample,t,sleep),SAMPLE)
        self.assertEqual(tk[0],3.0)
    def test_native_ram_firmware_layout_and_collision(self):
        from unittest.mock import patch
        for merged in (False,True):
            with tempfile.TemporaryDirectory() as d:
                path=pathlib.Path(d)
                if merged:
                    (path/'usr/lib').mkdir(parents=True)
                    (path/'lib').symlink_to('usr/lib')
                    base='usr/lib'
                else:
                    (path/'lib').mkdir()
                    base='lib'
                real=os.fstat
                def root_fixture(fd):
                    s=real(fd)
                    return SimpleNamespace(**({n:getattr(s,n) for n in dir(s) if n.startswith('st_')}|{'st_uid':0}))
                with patch('os.fstat',root_fixture):
                    f=os.open(d,p.D)
                    try:
                        self.assertEqual(p.empty_ram_firmware(f),base+'/firmware/'+p.ADSP)
                        (path/base/'firmware').mkdir()
                        self.assertEqual(p.empty_ram_firmware(f),base+'/firmware/'+p.ADSP)
                        ((path/base/'firmware')/'updates').mkdir()
                        with self.assertRaisesRegex(p.Refused,'already'):
                            p.empty_ram_firmware(f)
                    finally:os.close(f)
    def test_open_no_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            path=pathlib.Path(d);(path/'real').mkdir();(path/'symlink').symlink_to('real')
            f=os.open(d,p.D)
            try:
                # This test does not need fake ownership checks to demonstrate
                # the O_NOFOLLOW flag. Use an already open reviewed call site.
                with self.assertRaises(OSError):
                    os.open('symlink',p.D,dir_fd=f)
            finally:os.close(f)

if __name__=='__main__':unittest.main(verbosity=2)

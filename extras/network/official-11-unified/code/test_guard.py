#!/usr/bin/env python3
import dataclasses, hashlib, io, runpy, struct, subprocess, tarfile, unittest
from pathlib import Path
g=runpy.run_path(str(Path(__file__).with_name('guard.py')))
R=g['Refused']; Part=g['Part']
OK=[Part('boot_b','sde4','/sys/devices/platform/soc@0/1d84000.ufshc/x/sde4',g['B_SIZE'],4096,(8,68),False,False),
    Part('userdata','sda10','/sys/devices/platform/soc@0/1d84000.ufshc/x/sda10',g['U_SIZE'],4096,(8,10),False,False)]
class Probe(unittest.TestCase):
    def test_exact_gate(self):
        g['loader'](b'nothing,spacewar\0qcom,sm7325\0',
                    'androidboot.slot_suffix=_b spacewar.mode=offline11 spacewar.kver='+g['NEW'],g['NEW'])
        self.assertEqual(g['media'](OK),tuple(OK))
    def test_bad_loader_inputs(self):
        line=' spacewar.mode=offline11 spacewar.kver='+g['NEW']
        for token in ('androidboot.slot_suffix=_a','androidboot.slot_suffix=b','androidboot.slot_suffix=_b slot_suffix=x',''):
            with self.assertRaises(R):
                g['loader'](b'nothing,spacewar\0',token+line,g['NEW'])
    def test_bad_media(self):
        for target in ('userdata_a','boot_a','userdata','nvme','usb'):
            with self.assertRaises(R):
                g['media'](OK+[dataclasses.replace(OK[1],label=target)] if target=='userdata' else
                           [OK[0],dataclasses.replace(OK[1],label=target)])
        for p in [dataclasses.replace(OK[0], byte_size=1),
                  dataclasses.replace(OK[0], logical_size=512),
                  dataclasses.replace(OK[1], syspath='/sys/devices/platform/usb1/sda10'),
                  dataclasses.replace(OK[0],holders=True),
                  dataclasses.replace(OK[1],device=OK[0].device)]:
            with self.assertRaises(R):
                g['media']([p,OK[1]] if p.label=='boot_b' else [OK[0],p])
    def test_power_never_spoofs(self):
        base={'type':'Battery','present':'1','health':'Good','status':'Charging',
              'capacity':'65','temp':'310','voltage_now':'4030000'}
        power={'qcom-battmgr-bat':base,'qcom-battmgr-usb':{'type':'USB','online':'1'}}
        self.assertEqual(g['usable_power'](power),(65,310,4030000))
        for k,v in [('capacity','0'),('capacity','101'),('temp','600'),('voltage_now',''),('status','Discharging'),('health','Warm')]:
            with self.assertRaises(R):
                g['usable_power'](dict(power,**{'qcom-battmgr-bat':dict(base,**{k:v})}))
        for invalid in ({},{'qcom-battmgr-bat':base},dict(power,**{'qcom-battmgr-usb':{'type':'USB','online':'0'}})):
            with self.assertRaises(R):g['usable_power'](invalid)
    def test_verified_public_boot_bytes_plus_tail_fail(self):
        p=next(Path('work-normalized').glob('spacewar-boot-7.2.9-spacewar49972059687_*.deb'))
        with tarfile.open(fileobj=io.BytesIO(subprocess.check_output(['dpkg-deb','--fsys-tarfile',p]))) as f:
            raw=f.extractfile(next(m for m in f if m.name.endswith('/boot.img'))).read()
        self.assertEqual({len(raw):hashlib.sha256(raw).hexdigest()},g['EXACT_B'])
        m=bytearray(raw)
        m.extend(bytes(g['B_SIZE']-len(m)))
        self.assertEqual(g['inspect_boot'](m),hashlib.sha256(raw).hexdigest())
        m[-1]=42
        with self.assertRaises(R):g['inspect_boot'](m)
        m[-1]=0;m[76]^=1
        with self.assertRaises(R):g['inspect_boot'](m)
    def test_ext4_admission(self):
        def sb(num,state=1,flags=64,csum=0x400):
            b=bytearray(1024)
            for offset,fmt,v in [(0x4,'I',num),(0x18,'I',2),(0x38,'H',0xef53),(0x3a,'H',state),(0x60,'I',flags),(0x64,'I',csum)]:
                struct.pack_into('<'+fmt,b,offset,v)
            b[0x78:0x88]=g['LABEL'];return b
        self.assertEqual(g['inspect_ext4'](sb(2097152)),2097152)
        self.assertEqual(g['inspect_ext4'](sb(59299283)),59299283)
        for b in (sb(5000000),sb(2097152,0),sb(2097152,flags=68),sb(2097152,csum=0),bytes(1024)):
            with self.assertRaises(R):g['inspect_ext4'](b)
if __name__=='__main__':unittest.main(verbosity=2)

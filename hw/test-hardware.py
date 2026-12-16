#!/usr/bin/env python3
"""Без доступа к реальным устройствам, SIM и сетям."""
from pathlib import Path
import tempfile, subprocess, re, os, shutil, runpy, unittest, hashlib
HERE=Path(__file__).resolve().parent
FW=runpy.run_path(HERE/'local-firmware.py')
CHOOSE=runpy.run_path(HERE/'files/usr/lib/spacewar/uim')['choose']
CARD="""Slot [{n}]:
 Card state: 'present'
 Application [1]:
  Application type:  'usim (2)'
  Application state: 'ready'
  Application ID:
    A0:00:00:00:87:10:02
  Personalization state: 'ready'
"""
EMPTY="Primary GW:   session doesn't exist\n"

class Hardware(unittest.TestCase):
    def test_select(self):
        self.assertEqual(CHOOSE(EMPTY+CARD.format(n=2)),('2','A0000000871002'))
    def test_ambiguity(self):
        cards=CARD.format(n=2)+CARD.format(n=1)
        self.assertIsNone(CHOOSE(EMPTY+cards))
        self.assertEqual(CHOOSE(EMPTY+cards,'1'),('1','A0000000871002'))
    def test_preserve(self):
        self.assertIsNone(CHOOSE("Primary GW:   slot '1', application '1'\n"+CARD.format(n=1)))
    def test_missing(self):
        self.assertIsNone(CHOOSE(EMPTY+CARD.format(n=1).replace('present','absent')))
        self.assertIsNone(CHOOSE(EMPTY+CARD.format(n=2).replace('A0','AH')))
    def test_install(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d)/'tree'
            r.mkdir()
            for _ in range(2):
                subprocess.run(['bash',HERE/'install.sh','tree'],cwd=d,check=True)
            u=r/'usr/share/alsa/ucm2'
            card=u/'conf.d/sm8250/NP1.conf'
            self.assertTrue(card.exists())
            self.assertIn('PlaybackChannels 2',(u/'Nothing/spacewar/HiFi.conf').read_text())
            self.assertIn('TX DEC0 MUX',(u/'Nothing/spacewar/HiFi.conf').read_text())
            self.assertEqual(os.readlink(r/'etc/systemd/system/qrtr-ns.service'),'/dev/null')
            self.assertIn('rmtfs -r -P -s',(r/'usr/lib/systemd/system/rmtfs.service.d/spacewar.conf').read_text())
            self.assertFalse(any(p.suffix in ['.mbn','.fw','.bin','.tlv','.acdb'] for p in r.rglob('*')))
            self.assertTrue((r/'etc/systemd/system/ModemManager.service.wants/spacewar-uim.service').is_symlink())
            for p in (r/'usr/lib/spacewar').iterdir():
                self.assertTrue(os.access(p,os.X_OK))
    def test_fw_lock(self):
        rows=[l.split(' ',2) for l in (HERE/'firmware-tree.lock').read_text().splitlines()]
        self.assertEqual(len({n for _,_,n in rows}),877)
        self.assertEqual(sum(int(s) for _,s,_ in rows),209817486)
        for gid,_,name in rows:
            self.assertRegex(gid,'^[0-9a-f]{40}$')
            self.assertFalse('..' in Path(name).parts or Path(name).is_absolute())
        self.assertEqual([x for x in rows if x[2].endswith('focaltech_ts_novatek.bin')][0][0],
                         '168c42affc846bd7e508836368aad6f653822e9f')
    def test_missing_fw(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                FW['from_owner'](Path(d),Path(d))
            with self.assertRaises(ValueError):
                FW['from_debs'](Path(d),Path(d))
            self.assertFalse(list(Path(d).iterdir()))
    def test_fw_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d)/'root'; r.mkdir()
            (r/'usr').symlink_to(Path(d))
            with self.assertRaises(ValueError):
                FW['output'](r,'usr/bad',b'x')
            self.assertFalse((Path(d)/'bad').exists())
    def test_files(self):
        services=list((HERE/'files/usr/lib/systemd/system').glob('*.service'))
        for service in services:
            text=service.read_text()
            command=re.search(r'^ExecStart=(.+)$',text,re.M)[1].split()[0]
            self.assertTrue((HERE/'files'/command.lstrip('/')).is_file())
            self.assertIn('nothing,spacewar',text)
        for p in [HERE/'install.sh',HERE/'files/usr/lib/spacewar/bluetooth',HERE/'files/usr/lib/spacewar/late-dsp',HERE/'files/usr/sbin/spacewar-check-hw']:
            subprocess.run(['bash','-n',p],check=True)
        if shutil.which('udevadm') and int(subprocess.check_output(['udevadm','--version']).strip().split(b'.')[0])>=254:
            subprocess.run(['udevadm','verify',HERE/'files/usr/lib/udev/rules.d/89-spacewar.rules'],check=True)

if __name__=='__main__': unittest.main()

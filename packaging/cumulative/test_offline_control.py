#!/usr/bin/env python3
"""Control assurance without invoking dpkg-jail or using a phone."""
import hashlib, os, sys, tempfile, unittest
from pathlib import Path,PurePosixPath
sys.path.insert(0,str(Path(__file__).resolve().parent))
import offline_install as p
class Exact(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.r=Path(t.name)
        (self.r/'var/lib/dpkg').mkdir(parents=True)
        (self.r/'etc').mkdir()
    def status(self,content):
        (self.r/'var/lib/dpkg/status').write_text(content)
    def test_no_additional_or_removed_packages(self):
        want={'spacewar-desktop':'1.2'}
        okay='Inst spacewar-desktop [1.1] (1.2 local-deb [arm64]) []\nConf spacewar-desktop (1.2 local-deb [arm64])'
        p.exact_solver(okay,want)
        p.exact_solver(okay.replace(' []',''),want)
        for text in (okay.replace(' [1.1] (1.2',' [1.2] (1.1'),
                     okay+'\nRemv other [1]',okay+'\nPurg other [1]',
                     okay+'\nInst unexpected (1.2 local-deb [arm64])',
                     okay.replace(' []',' [other:arm64]'),
                     okay.replace('Conf','Skipped Configuration'),
                     okay.replace('local-deb','foreign'),
                     okay.replace('[arm64]','[amd64]'),
                     okay.replace('Conf spacewar-desktop','Conf foreign-pkg'),
                     okay.split('\n')[0]+'\nConf spacewar-desktop broken'):
            with self.assertRaises(ValueError):p.exact_solver(text,want)
    def test_equal_highwater_requires_signed_release_identity(self):
        self.status('Package: current\nArchitecture: arm64\nStatus: install ok installed\nVersion: 1.0\n\n')
        sig=b'clear signed fixture\n'
        q=self.r/'var/lib/spacewar/apt';q.mkdir(parents=True)
        q=q/'last'
        q.write_text(f'{p.GEN} '+64*'a'+'\n')
        with self.assertRaises(ValueError):p.no_downgrade(self.r,{'current':'2.0'},sig)
        q.write_text(f'{p.GEN} {hashlib.sha256(sig).hexdigest()}\n')
        self.assertEqual(p.no_downgrade(self.r,{'current':'2.0'},sig),{'current':'2.0'})
        with self.assertRaises(ValueError):p.no_downgrade(self.r,{'current':'0.9'},sig)
    def test_preserve_user_changes_absence_and_attrs_not_old_defaults(self):
        self.assertEqual(os.geteuid(),0)
        raw=b'old official default'
        md5=hashlib.md5(raw,usedforsecurity=False).hexdigest()
        names={'default','custom','missing','xattr','legacy'}
        self.status('Package: current\nArchitecture: arm64\nStatus: install ok installed\nVersion: 1.0\nConffiles:\n'+
            ''.join(f' /etc/{n} {md5}\n' for n in sorted(names-{'legacy'}))+' /etc/legacy newconffile\n /etc/not_this_package unspecified extra state\n')
        for n,v in (('default',raw),('custom',b''),('xattr',raw),('legacy',raw)):
            f=self.r/'etc'/n;f.write_bytes(v);f.chmod(0o644)
        os.setxattr(self.r/'etc/xattr','user.fixture',b'owner')
        out=p.saved_conffiles(self.r,{PurePosixPath('etc/'+n) for n in names})
        self.assertEqual(set(out),{PurePosixPath('etc/'+n) for n in {'custom','missing','xattr','legacy'}})
        self.assertIsNone(out[PurePosixPath('etc/missing')])
        self.assertEqual(out[PurePosixPath('etc/custom')][0],hashlib.sha256(b'').hexdigest())
if __name__=='__main__':unittest.main(verbosity=2)

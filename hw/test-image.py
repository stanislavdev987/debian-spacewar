#!/usr/bin/env python3
"""Проверка изолированной копии ext4 на одноразовых тестовых данных; без устройства и mount."""
import os,runpy,tempfile,subprocess,unittest,shutil
from pathlib import Path
from unittest.mock import patch
m=runpy.run_path(Path(__file__).with_name('prepare-private.py'))
class Checks(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work=Path(self.temp.name)
        tree=self.work/'clean'
        for path in ('usr/lib','usr/share/doc','etc','root'): (tree/path).mkdir(parents=True)
        (tree/'root').chmod(0o700)
        (tree/'etc/spacewar-release').write_text('SPACEDEB13\n')
        self.img=self.work/'source.img'
        subprocess.run(['mkfs.ext4','-q','-L','SPACEDEB13','-b','4096','-d',tree,self.img,'48M'],check=True)
        self.sha=m['digest'](self.img)
    def test_ext4(self):
        out=self.work/'copy'
        m['verified_copy'](self.img,out,self.sha)
        p=self.work/'payload/usr/lib/firmware/qcom/sm7325'
        p.mkdir(parents=True)
        (p/'test.bin').write_bytes(b'test data')
        (p/'empty').touch()
        dummy=os.urandom(12).hex()
        with patch.dict(m['password'].__globals__,{'getpass':lambda _:dummy}):
            hash6=m['password']()
        m['inject'](self.work,out,True,hash6)
        self.assertEqual(self.sha,m['digest'](self.img))
        self.assertNotEqual(self.sha,m['digest'](out))
    def test_wrong_hash(self):
        with self.assertRaises(ValueError): m['verified_copy'](self.img,self.work/'copy','0'*64)
    def test_bad_image(self):
        bad=self.work/'bad';bad.write_bytes(b'Not a rootfs')
        with self.assertRaises(ValueError): m['verified_copy'](bad,self.work/'copy',m['digest'](bad))
if __name__=='__main__': unittest.main()

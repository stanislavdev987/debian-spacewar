import os
from pathlib import Path
import runpy
import subprocess
import tempfile
from types import SimpleNamespace
import unittest

S=runpy.run_path(str(Path(__file__).with_name('stage.py')))
G='g-'+'3'*64
A='4'*64
class Cut(BaseException):pass

class FsTest(unittest.TestCase):
    def setUp(self):
        parent=os.environ.get('SPACEWAR_TEST_EXT4')
        if parent:
            kind=subprocess.check_output(['findmnt','-n','-o','FSTYPE','--target',parent]).decode().strip()
            self.assertEqual(kind,'ext4')
        temp=tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temp.cleanup)
        self.r=Path(temp.name)/'source';self.r.mkdir(mode=0o755)
        for q in ('usr/bin','etc','var/lib/dpkg','home/user','root','srv','run','tmp'):
            self.r.joinpath(q).mkdir(parents=True,exist_ok=True)
        self.r.joinpath('var/lib/dpkg/status').write_text('real-format fixture original\n')
        self.r.joinpath('etc/machine.conf').write_text('keep user conffile\n')
        self.r.joinpath('home/user/private').write_text('private fixture\n')
        p=self.r/'usr/bin/orig';p.write_bytes(b'old content')
        os.chmod(p,0o6751)
        os.utime(p,ns=(1750000000000000000,1750000000123456789))
        os.setxattr(p,'user.spacewar-qa',b'xattr\0value')
        os.link(p,self.r/'etc/cross-dir-hardlink')
        self.r.joinpath('etc/saved-symlink').symlink_to('/usr/bin/orig')
        self.r.joinpath('.spacewar.swap').write_bytes(b'do not copy')
        self.calls=0
        self.before=S['inventory'](self.r)[0]
        self.dest=self.r/'.__spacewar_deploy/roots'/G
        # Each isolated file fixture is tiny; only low-space tests override this.
        self.room=lambda p:SimpleNamespace(f_bavail=1024*1024,f_frsize=4096,f_favail=8192)
        if parent and os.geteuid()==0:
            cap=self.r/'usr/bin/cap';cap.write_bytes(Path('/bin/true').read_bytes())
            cap.chmod(0o755)
            subprocess.run(['setcap','cap_net_bind_service=ep',cap],check=True)
            subprocess.run(['setfacl','-m','u:65534:r--',self.r/'etc/machine.conf'],check=True)
            self.before=S['inventory'](self.r)[0]

    def change(self,p):
        self.calls+=1
        self.assertFalse(any((p/'home').iterdir()))
        p.joinpath('var/lib/dpkg/status').write_text('upgraded test package status\n')
        p.joinpath('usr/bin/new').write_text('new dry-run file\n')

    def ok(self,p):
        self.assertEqual(p.joinpath('usr/bin/new').read_text(),'new dry-run file\n')
        self.assertEqual(p.joinpath('var/lib/dpkg/status').read_text(),'upgraded test package status\n')

    def invoke(self,**kw):
        call=dict(extra=0,space=self.room);call.update(kw)
        mut=call.pop('mutate',self.change)
        return S['stage'](self.r,G,A,mut,self.ok,**call)

    def test_isolation_and_metadata(self):
        p=self.invoke()
        old=self.r/'usr/bin/orig';new=p/'usr/bin/orig';ln=p/'etc/cross-dir-hardlink'
        self.assertEqual(new.stat().st_ino,ln.stat().st_ino)
        self.assertNotEqual(new.stat().st_ino,old.stat().st_ino)
        self.assertEqual(os.listxattr(new),os.listxattr(old))
        self.assertEqual(os.getxattr(new,'user.spacewar-qa'),os.getxattr(old,'user.spacewar-qa'))
        self.assertEqual(new.stat().st_mtime_ns,old.stat().st_mtime_ns)
        self.assertEqual(new.stat().st_mode,old.stat().st_mode)
        self.assertEqual((new.stat().st_uid,new.stat().st_gid),(old.stat().st_uid,old.stat().st_gid))
        self.assertEqual(os.readlink(p/'etc/saved-symlink'),'/usr/bin/orig')
        self.assertEqual((p/'etc/machine.conf').read_bytes(),(self.r/'etc/machine.conf').read_bytes())
        for key in os.listxattr(self.r/'etc/machine.conf'):
            self.assertEqual(os.getxattr(p/'etc/machine.conf',key),os.getxattr(self.r/'etc/machine.conf',key))
        if (p/'usr/bin/cap').exists():
            self.assertEqual(os.getxattr(p/'usr/bin/cap','security.capability'),
                             os.getxattr(self.r/'usr/bin/cap','security.capability'))
        self.assertFalse(any((p/'home').iterdir()) or (p/'.spacewar.swap').exists())
        self.assertEqual(S['inventory'](self.r)[0],self.before)
        self.assertEqual(self.invoke(),p)
        self.assertEqual(self.calls,1)

    def test_blocks_and_inodes_rejected_without_store(self):
        for blocks,ins in [(0,8192),(8192*1024,0)]:
            space=lambda _:SimpleNamespace(f_bavail=blocks,f_frsize=4096,f_favail=ins)
            with self.subTest(blocks=blocks,ins=ins),self.assertRaisesRegex(ValueError,'insufficient'):
                self.invoke(space=space)
        self.assertFalse((self.r/'.__spacewar_deploy').exists())

    @unittest.skipUnless('SPACEWAR_TEST_EXT4' in os.environ,'only the disposable ext4 runner')
    def test_actual_free_blocks_and_mount_scope(self):
        outside=self.r.parent/'space-pressure'
        subprocess.run(['fallocate','-l','600M',outside],check=True)
        try:
            with self.assertRaisesRegex(ValueError,'insufficient'):
                self.invoke(space=os.statvfs)
            self.assertFalse((self.r/'.__spacewar_deploy').exists())
        finally:
            outside.unlink()
        point=self.r/'home/user'
        subprocess.run(['mount','--bind',self.r/'etc',point],check=True)
        try:
            with self.assertRaisesRegex(ValueError,'nested/bind'):
                self.invoke(space=os.statvfs)
            self.assertFalse((self.r/'.__spacewar_deploy').exists())
        finally:
            subprocess.run(['umount',point],check=True)
        self.assertEqual(self.invoke(space=os.statvfs),self.dest)

    def test_bad_source_layout_and_corners(self):
        missing=self.r/'var/lib/docker';missing.mkdir()
        (missing/'data').write_text('service data')
        with self.assertRaisesRegex(ValueError,'mutable'):
            self.invoke()
        (missing/'data').unlink()
        (self.r/'etc/spacewar-growth-in-progress').touch()
        with self.assertRaisesRegex(ValueError,'growth'):
            self.invoke()
        (self.r/'etc/spacewar-growth-in-progress').unlink()
        os.link(self.r/'usr/bin/orig',self.r/'home/user/cross')
        with self.assertRaisesRegex(ValueError,'crosses'):
            self.invoke()
        (self.r/'home/user/cross').unlink()
        os.mkfifo(self.r/'usr/bin/fifo')
        with self.assertRaisesRegex(ValueError,'special'):
            self.invoke()
        self.assertFalse((self.r/'.__spacewar_deploy').exists())

    @unittest.skipUnless(os.geteuid()==0,'canonical on-device marker must be root-owned')
    def test_empty_original_growth_intent_is_only_copied(self):
        marker=self.r/'etc/spacewar-grow-userdata'
        marker.write_bytes(b'changed')
        marker.chmod(0o644)
        with self.assertRaisesRegex(ValueError,'growth'):
            self.invoke()
        marker.write_bytes(b'')
        place=self.invoke()
        self.assertEqual(marker.read_bytes(),b'')
        self.assertEqual((place/'etc/spacewar-grow-userdata').read_bytes(),b'')
        self.assertEqual(os.stat(marker).st_mode&0o777,0o644)
        self.assertNotEqual(os.stat(marker).st_ino,os.stat(place/'etc/spacewar-grow-userdata').st_ino)

    def test_reentry_discards_only_interrupted_clone(self):
        def partial(p):
            self.change(p)
            (p/'usr/bin/incomplete').write_text('invalid partial')
            raise Cut()
        with self.assertRaises(Cut): self.invoke(mutate=partial)
        self.assertFalse(self.dest.exists())
        self.assertEqual(S['inventory'](self.r)[0],self.before)
        n=self.invoke()
        self.assertFalse((n/'usr/bin/incomplete').exists())

    def test_durable_rename_not_reexecuted(self):
        def after(point):
            if point=='after-rename': raise Cut()
        with self.assertRaises(Cut): self.invoke(cut=after)
        self.assertTrue(self.dest.is_dir())
        self.assertEqual(self.invoke(),self.dest)
        self.assertEqual(self.calls,1)
        self.assertEqual(S['journal_read'](self.dest.parent/('.'+G+'.journal'))['phase'],'ready')

    def test_verified_but_not_renamed_replayed_safely(self):
        def pre(point):
            if point=='journal/verified': raise Cut()
        with self.assertRaises(Cut): self.invoke(cut=pre)
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.invoke(),self.dest)
        self.assertEqual(self.calls,1)

    def test_forged_content_or_changed_authority_refused(self):
        p=self.invoke()
        (p/'usr/bin/new').write_text('forged')
        with self.assertRaisesRegex(ValueError,'damaged'): self.invoke()
        (self.r/'etc/machine.conf').write_text('changed while offline')
        with self.assertRaisesRegex(ValueError,'identity'): self.invoke()
        self.assertEqual(self.calls,1)

    def test_protected_paths_not_writable_through_stage(self):
        def wrong(p):
            self.change(p);p.joinpath('home/inappropriate').touch()
        with self.assertRaisesRegex(ValueError,'nonempty staged'):
            self.invoke(mutate=wrong)
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.r.joinpath('home/user/private').read_text(),'private fixture\n')

    def test_incoming_symlink_cannot_discard_outside_file(self):
        def early(point):
            if point=='journal/copying': raise Cut()
        with self.assertRaises(Cut): self.invoke(cut=early)
        partial=self.dest.parent/('.'+G+'.incoming')
        partial.symlink_to(self.r/'home/user')
        with self.assertRaisesRegex(ValueError,'plain directory'):
            self.invoke()
        self.assertEqual(self.r.joinpath('home/user/private').read_text(),'private fixture\n')

if __name__=='__main__':unittest.main(verbosity=2)

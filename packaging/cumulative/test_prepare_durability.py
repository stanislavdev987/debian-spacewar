#!/usr/bin/env python3
"""No storage devices: verify exclusive ready/backup creation and interrupted retry."""
import os,signal,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
import prepare_generations as p
from unittest.mock import patch

class Durable(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='sw-durable-proof-')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.data=b'boot or ready data'*65536
        self.name='known-immutable.img'
        self.path=self.root/self.name
        self.pending=self.root/('.pending-'+self.name)
    def cut(self):
        child=os.fork()
        if child==0:
            with patch.object(p,'publish_generation_object',side_effect=lambda *_:os.kill(os.getpid(),signal.SIGKILL)):
                p.durable_file(self.root,self.name,self.data)
            os._exit(10)
        _,status=os.waitpid(child,0)
        self.assertEqual(os.waitstatus_to_exitcode(status),-signal.SIGKILL)
    def test_no_partial_publication_and_bounded_retry(self):
        self.cut()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.pending.read_bytes(),self.data)
        self.pending.write_bytes(b'cut in middle of write')
        self.cut()
        self.assertEqual(list(self.root.iterdir()),[self.pending])
        p.durable_file(self.root,self.name,self.data)
        self.assertEqual(self.path.read_bytes(),self.data)
        self.assertFalse(self.pending.exists())
        st=self.path.stat()
        p.durable_file(self.root,self.name,self.data)
        self.assertEqual(self.path.stat().st_ino,st.st_ino)
    def test_wrong_existing_bytes_or_partial_symlink_refuse(self):
        self.pending.symlink_to('/dev/null')
        with self.assertRaises(ValueError):p.durable_file(self.root,self.name,self.data)
        self.assertTrue(self.pending.is_symlink())
        self.assertFalse(self.path.exists())
        self.pending.unlink()
        self.path.touch(mode=0o600)
        with self.assertRaises(ValueError):p.durable_file(self.root,self.name,self.data)
        self.assertEqual(self.path.stat().st_size,0)
    def test_resumed_clone_does_not_double_count_committed_generation(self):
        stats=('digest',2<<30,20000)
        v=SimpleNamespace(f_bavail=3*1024*1024,f_frsize=1024,f_favail=33000)
        with self.assertRaises(ValueError):
            p.stage.budget(self.root,stats,512<<20,lambda _:v,replicas=2)
        p.stage.budget(self.root,stats,512<<20,lambda _:v,replicas=1)
        v.f_bavail-=1
        with self.assertRaises(ValueError):
            p.stage.budget(self.root,stats,512<<20,lambda _:v,replicas=1)
    def test_destination_not_replaced_on_publication_conflict(self):
        rename=p.publish_generation_object
        def conflict(d,tmp,final):
            self.path.touch(mode=0o600)
            return rename(d,tmp,final)
        with patch.object(p,'publish_generation_object',side_effect=conflict),self.assertRaises(FileExistsError):
            p.durable_file(self.root,self.name,self.data)
        self.assertEqual(self.path.stat().st_size,0)
        self.assertEqual(self.pending.read_bytes(),self.data)
if __name__=='__main__':unittest.main(verbosity=2)

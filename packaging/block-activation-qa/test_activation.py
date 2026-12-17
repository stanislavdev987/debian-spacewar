#!/usr/bin/env python3
"""No phone or block devices; real fsync, processes, short writes and full medium."""
import contextlib
import dataclasses
import json
import os
from pathlib import Path
import signal
import tempfile
import unittest
from unittest.mock import patch

import activation as a
import baseline
import bootimg
import generation as g

ABI="7.2.9-spacewar50091843569"
AUTH="a"*64
EXT="b"*64
H="c"*64
U="10000000-0000-0000-0000-000000000001"
USER="20000000-0000-0000-0000-000000000002"
B="30000000-0000-0000-0000-000000000003"

def carrier(role="cumulative-normal12",*,size=100,fill=b"t"):
    return bootimg.boot_image(fill*size,b"fake-initial-ramdisk",b"fake-dtb",
                             "console=tty1 spacewar.mode="+role+" spacewar.kver="+ABI)
def info(n,b):
    return dict(number=n,boot_sha256=g.digest(b),bytes=len(b),signed_manifest_sha256=("%064x"%n))

class Lease:
    # This resolver exists only in this test file; it accepts disposable path
    # fixtures, not arbitrary device media or permissions.
    def __init__(self,outer,media,old):
        self.media=media
        self.bound=a.Binding(a.MODEL,"b",U,USER,B,H)
        self.current=a.Admission(self.bound,EXT,g.digest(old),a.identity(outer),True,True,True)
        self.opens=0
        self.other=None
    def admission(self):return self.current
    @contextlib.contextmanager
    def reader(self):
        fd=os.open(self.media,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
        try:yield fd
        finally:os.close(fd)
    @contextlib.contextmanager
    def writer(self,binding,pin):
        assert self.bound.checked()==binding and len(pin)==64
        self.opens+=1
        fd=os.open(self.other or self.media,os.O_RDWR|os.O_CLOEXEC|os.O_NOFOLLOW)
        try:yield fd
        finally:os.close(fd)

class TestActivation(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(prefix="sw-activation-unit.")
        self.addCleanup(t.cleanup)
        p=Path(t.name)
        self.outer=p/"outer";self.outer.mkdir()
        self.media=p/"B-regular-fixture"
        verified=getattr(self,"verified_seed",None)
        if verified is None:
            self.target=carrier(size=12114)
            self.old=carrier("internal",size=48100,fill=b"A")
            self.current=carrier("internal",size=1000,fill=b"K")
            self.source_idx=0
            self.profiles=[info(9,self.old),info(10,carrier("internal",fill=b"B")),
                           info(11,carrier("internal",fill=b"C")),info(12,self.current)]
        else:
            self.profiles,self.old,self.current,self.target=verified
            self.source_idx=2
        self.addCleanup(patch.stopall)
        patch("baseline.catalog",return_value=self.profiles).start()
        self.outerfd=os.open(self.outer,os.O_RDONLY|os.O_DIRECTORY)
        self.addCleanup(os.close,self.outerfd)
        self.lease=Lease(self.outerfd,self.media,self.old)
        self.set_medium(self.old)
        self.source=a.source(self.profiles[self.source_idx])
        self.deck=dict(format="spacewar-activate-b-v1",model=a.MODEL,slot="b",authority=AUTH,abi=ABI,
                       signed_payload_sha256=EXT,signed_payload_bytes=a.CAPSULE_BYTES,target=self.pin(self.target),
                       sources=[a.source(r) for r in self.profiles[:3]])
        self.dep=self.outer/g.DEPLOY;self.dep.mkdir(mode=0o700)
        (self.dep/"selector.lock").write_bytes(b"1")
        (self.dep/"selector.lock").chmod(0o600)
        for part in ("receipts","roots"):(self.dep/part).mkdir(mode=0o700)
        pair=[]
        for role,h in (("candidate","d"),("fallback","e")):
            gid="g-"+h*64
            root=self.dep/"roots"/gid;root.mkdir(mode=0o755)
            for leaf in ("home","root","srv","etc","usr/lib/systemd","usr/lib/modules/"+ABI):
                (root/leaf).mkdir(parents=True)
            (root/"etc/spacewar-release").write_bytes(b"SPACEDEB13\n")
            elf=b"\x7fELF\x02\x01"+bytes(12)+b"\xb7\x00"
            deps=b"test.ko:"
            (root/"usr/lib/systemd/systemd").write_bytes(elf)
            (root/"usr/lib/modules"/ABI/"modules.dep").write_bytes(deps)
            rec=dict(format="spacewar-ready-v1",generation=gid,role=role,volume=U,running_abi=ABI,
                target_authority=AUTH,source_authority=self.source["authority"],package_manifest=H,
                systemd_sha256=g.digest(elf),modules_dep_sha256=g.digest(deps),original_boot_sha256=self.source["sha256"])
            raw=g.canonical(rec)
            dest=self.dep/"receipts"/(gid+".json")
            dest.write_bytes(raw);dest.chmod(0o600)
            pair.append([gid,g.digest(raw)])
        with g.Selector(self.outerfd,U,AUTH,ABI) as sel:sel.arm(*pair)
        self.candidate,self.fallback=pair
        self.j=self.dep/"activation-b-v1"/"journal.json"
        self.backup=self.j.with_name("old.img")
        self.oldsum=a.medium_digest(self.old)
    def pin(self,blob):return dict(sha256=g.digest(blob),bytes=len(blob))
    def product(self,deck=None,data=None,pin=None,whole=None):
        raw=g.canonical(self.deck if deck is None else deck)
        return a.Activation(raw,g.digest(raw) if pin is None else pin,AUTH,ABI,EXT if whole is None else whole,
                            self.target if data is None else data,self.lease)
    def set_medium(self,blob):
        with self.media.open("wb") as f:
            f.write(blob);f.truncate(a.SIZE);f.flush();os.fsync(f.fileno())
    def medium_is(self,blob):
        with self.lease.reader() as fd:
            row,h,_=a._medium_observe(fd,[self.pin(blob)])
        self.assertIsNotNone(row);self.assertEqual(h,a.medium_digest(blob))
    def apply(self):return self.product().apply(self.outerfd)
    def journal(self):return json.loads(self.j.read_bytes())
    def refuse(self):
        with self.assertRaises((g.Refused, OSError)):self.apply()
        self.assertEqual(self.lease.opens,0)
    def cut(self,kind):
        pid=os.fork()
        if pid==0:
            # Cut a real child process without exception cleanup. The backing
            # file and directory are accessed in the same way as the main test.
            if kind=="before":
                original=a._save
                def save(d,n,data,**kw):
                    original(d,n,data,**kw)
                    if n=="journal.json":os.kill(os.getpid(),signal.SIGKILL)
                a._save=save
            elif kind=="after":
                original=a._replace_prefix
                def complete(w,old,new):
                    original(w,old,new);os.kill(os.getpid(),signal.SIGKILL)
                a._replace_prefix=complete
            elif kind=="torn":
                def torn(w,old,new):
                    os.pwrite(w,new[:4096],0);os.fsync(w);os.kill(os.getpid(),signal.SIGKILL)
                a._replace_prefix=torn
            elif kind=="file-published-before-journal":
                original=a._save
                def save(d,n,data,**kw):
                    original(d,n,data,**kw)
                    if n=="old.img":os.kill(os.getpid(),signal.SIGKILL)
                a._save=save
            try:self.apply()
            except BaseException:os._exit(99)
            os._exit(98)
        _,rc=os.waitpid(pid,0)
        self.assertTrue(os.WIFSIGNALED(rc),rc)
        self.assertEqual(os.WTERMSIG(rc),signal.SIGKILL)
    def test_full_roundtrip(self):
        self.assertEqual(self.apply(),"verified-not-accepted")
        self.assertEqual(self.apply(),"verified-not-accepted")
        self.assertEqual(self.lease.opens,1)
        self.medium_is(self.target)
        self.assertEqual(self.backup.read_bytes(),self.old)
        self.assertEqual(self.journal()["phase"],"verified-not-accepted")
        name="selector-"+AUTH+".json"
        self.assertEqual(json.loads((self.dep/name).read_text())["attempts"],0)
        self.assertEqual(self.journal()["old_media_sha256"],self.oldsum)
        q=self.backup.stat()
        self.assertEqual((q.st_mode&0o777,q.st_nlink),(0o600,1))
        self.assertEqual(sorted(x.name for x in self.j.parent.iterdir()),["journal.json","old.img"])
    def test_interrupted_durable_journal_then_resume(self):
        self.cut("before")
        self.assertEqual(self.journal()["phase"],"prepared")
        self.medium_is(self.old)
        self.assertEqual(self.apply(),"verified-not-accepted")
        self.assertEqual(self.lease.opens,1)
        self.medium_is(self.target)
    def test_interrupted_durable_medium_then_read_only_reconcile(self):
        self.cut("after")
        self.assertEqual(self.journal()["phase"],"prepared")
        self.medium_is(self.target)
        self.assertEqual(self.apply(),"verified-not-accepted")
        self.assertEqual(self.lease.opens,0)
    def test_interrupted_backup_can_be_reused_only_if_exact(self):
        self.cut("file-published-before-journal")
        self.assertTrue(self.backup.is_file());self.assertFalse(self.j.exists())
        self.medium_is(self.old)
        self.assertEqual(self.apply(),"verified-not-accepted")
        self.assertEqual(self.lease.opens,1)
    def test_interrupted_or_truncated_medium_is_sticky_quarantine(self):
        self.cut("torn")
        self.assertEqual(self.apply(),"quarantined-no-retry")
        self.assertEqual(self.journal()["phase"],"quarantined")
        self.assertEqual(self.backup.read_bytes(),self.old)
        self.set_medium(self.old)
        self.assertEqual(self.apply(),"quarantined-no-retry")
        self.assertEqual(self.lease.opens,0)
    def test_short_io_never_retried(self):
        write=os.pwrite
        n=0
        def once(fd,data,off):
            nonlocal n
            n+=1
            return write(fd,data[:4096],off) if n == 1 else self.fail("Unexpected second I/O")
        with patch("os.pwrite",side_effect=once):
            self.assertEqual(self.apply(),"quarantined-no-retry")
        self.assertEqual(n,1)
        self.assertEqual(self.lease.opens,1);self.assertEqual(self.backup.read_bytes(),self.old)
    def test_current_is_noop(self):
        self.set_medium(self.current)
        self.lease.current=dataclasses.replace(self.lease.current,old_source_sha256=g.digest(self.current),ready_pair_checked=False)
        self.assertEqual(self.apply(),"already-current-no-write")
        self.assertEqual(self.lease.opens,0);self.assertFalse(self.j.parent.exists())
    def test_dirty_tail_unknown_or_no_journal_target(self):
        fd=os.open(self.media,os.O_WRONLY)
        try:os.pwrite(fd,b"x",a.SIZE-1)
        finally:os.close(fd)
        self.refuse()
        self.assertFalse(self.j.parent.exists())
        self.set_medium(self.target);self.refuse()
        self.assertFalse(self.j.parent.exists())
    def test_wrong_receipt_data(self):
        (self.dep/"receipts"/(self.candidate[0]+".json")).write_bytes(g.canonical(dict(wrong=True)))
        self.refuse();self.assertFalse(self.j.parent.exists())
    def test_untrusted_power_or_release_or_malformed_scope(self):
        initial=self.lease.current
        for extras in (dict(power_safe=False),dict(ready_pair_checked=False),dict(exclusive_storage=False),
                       dict(signed_payload_sha256="7"*64),dict(staged_outer_fd_identity=(0,)),
                       dict(binding=dataclasses.replace(initial.binding,active_slot="a")),
                       dict(binding=dataclasses.replace(initial.binding,boot_b_partuuid=USER))):
            self.lease.current=dataclasses.replace(initial,**extras)
            self.refuse();self.assertFalse(self.j.parent.exists())
    def test_bait_switch_writer_does_not_write(self):
        self.lease.other=self.media.with_name("not-B")
        with self.lease.other.open("wb") as f:f.truncate(a.SIZE)
        with self.assertRaises(g.Refused):self.apply()
        with self.lease.other.open("rb") as f:
            self.assertEqual(f.read(len(self.target)),bytes(len(self.target)))
        self.medium_is(self.old)
    def test_swap_inode_after_reentry_not_admitted(self):
        self.cut("before")
        self.media.rename(self.media.with_name("original-inode-retained"))
        self.set_medium(self.old)
        self.refuse();self.medium_is(self.old)
    def test_tampered_original_backup_after_reentry(self):
        self.cut("before")
        self.backup.write_bytes(b"bad")
        self.refuse();self.medium_is(self.old)
    def test_tampered_journal_after_reentry(self):
        self.cut("before")
        j=self.journal();j["candidate"][1]="9"*64
        self.j.write_bytes(g.canonical(j));self.refuse();self.medium_is(self.old)
    def test_malformed_release_descriptor_off_switch_and_role(self):
        with self.assertRaises(g.Refused):self.product(pin="0"*64)
        with self.assertRaises(g.Refused):self.product(whole="0"*64)
        for change in (dict(slot="a"),dict(sources=list(reversed(self.deck["sources"]))),
                       dict(signed_payload_bytes=7<<30),dict(authority="d"*64)):
            with self.assertRaises(g.Refused): self.product(dict(self.deck,**change))
        for bad in (carrier("cumulative-stage12"),carrier("cumulative-normal12 spacewar.mode=cumulative-stage12"),
                    self.target[:-4096], self.target[:-4]+b"dead"):
            with self.assertRaises(g.Refused): self.product(dict(self.deck,target=self.pin(bad)),bad)
        self.assertEqual(self.lease.opens,0)
    def test_late_power_drop_after_durable_prepared(self):
        keep=a._save
        def stop(d,n,data,**kw):
            keep(d,n,data,**kw)
            if n=="journal.json":self.lease.current=dataclasses.replace(self.lease.current,power_safe=False)
        with patch("activation._save",side_effect=stop):self.refuse()
        self.assertEqual(self.journal()["phase"],"prepared")
        self.medium_is(self.old)
    def test_bad_label_or_failed_fs_guard(self):
        (self.dep/"roots"/self.fallback[0]/"etc/spacewar-release").write_bytes(b"OTHER\n")
        self.refuse();self.assertFalse(self.j.parent.exists())
    def test_interrupted_first_journal_clean_original_proceeds(self):
        self.cut("file-published-before-journal")
        tmp=self.j.with_name(".interrupted-journal.json")
        tmp.write_bytes(b'{"format":"spacewar-activate-')
        tmp.chmod(0o600)
        self.assertEqual(self.apply(),"verified-not-accepted")
        self.assertFalse(tmp.exists());self.assertEqual(self.lease.opens,1)
    def test_interrupted_finalization_is_sticky_quarantine(self):
        self.cut("after")
        tmp=self.j.with_name(".interrupted-journal.json")
        tmp.write_bytes(b'{"format":"spacewar-activate-')
        tmp.chmod(0o600)
        self.assertEqual(self.apply(),"quarantined-no-retry")
        self.assertFalse(tmp.exists());self.assertEqual(self.lease.opens,0)
        self.medium_is(self.target)
    def test_untrusted_tmp_link_denies_media_write(self):
        self.cut("before")
        tmp=self.j.with_name(".interrupted-journal.json")
        tmp.symlink_to(self.backup)
        self.refuse();self.assertTrue(tmp.is_symlink())
        self.medium_is(self.old)
    def test_truncated_regular_file_fails_first(self):
        os.truncate(self.media,a.SIZE-4096)
        self.refuse();self.assertFalse(self.j.parent.exists())

if __name__=="__main__": unittest.main(verbosity=2)

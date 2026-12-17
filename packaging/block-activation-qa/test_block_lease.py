#!/usr/bin/env python3
"""Disposable Linux loop GPT only. Root expected on an ephemeral ARM runner.

All device paths come from losetup allocating a new loop for a fresh private
regular file and checked kernel ancestry afterwards. This fixture cannot be
admitted by the production A063 controller. No input arguments or passwords.
"""
import contextlib
import dataclasses
import errno
import hashlib
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import activation as a
import block_lease as b
import generation as g
import test_activation as t

D_GUID='d0000000-0000-0000-0000-000000000001'
OTHER='10000000-0000-0000-0000-000000000004'
EDGE={'boot_a':(1,2048,18431,OTHER),'boot_b':(2,20480,217087,t.B),'userdata':(3,219136,323583,t.USER)}
DISK_BYTES=160<<20
DIRECT=os.O_DIRECT|os.O_CLOEXEC|os.O_NOFOLLOW
if not hasattr(os,'O_DIRECT'):raise RuntimeError('No Linux O_DIRECT')
def require(x,s):
    if not x:raise RuntimeError(s)
def hd(fd,n,off):
    out=hashlib.sha256()
    for at in range(0,n,1<<20):
        want=min(n-at,1<<20)
        payload=os.pread(fd,want,off+at)
        require(len(payload)==want,'Sparse disk read did not complete')
        out.update(payload)
    return out.hexdigest()

class Disposable:
    def __init__(self,raw,old,*,logical=4096,tail=False,damaged_gpt=False):
        self.raw=raw
        self.logical=logical
        self.dev=None
        flags=os.O_RDWR|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_CREAT|os.O_EXCL
        fd=os.open(raw,flags,0o600)
        try:
            require(os.fstat(fd).st_uid==0 and stat.S_ISREG(os.fstat(fd).st_mode),'Must create a new root-owned fixture')
            # First create the GPT on 512-byte logical blocks in a regular file.
            os.ftruncate(fd,DISK_BYTES)
        finally:os.close(fd)
        # sgdisk's file backend assumes logical 512. For 4 KiB logical sectors
        # generate exact equivalent GPT on a smaller *regular* file and
        # relocate just GPT for a 4K-sector view of the large raw seed.
        touch=raw if logical==512 else raw.with_name('table.regular')
        factor=logical//512
        if touch!=raw:
            with touch.open('xb') as f:f.truncate(DISK_BYTES//factor)
        command=['/usr/sbin/sgdisk','--clear','--set-alignment=1','--disk-guid='+D_GUID]
        for label,(ix,lo,hi,guid) in EDGE.items():
            require(lo%factor==0 and (hi+1)%factor==0,'Unaligned fixture edges')
            command += [f'--new={ix}:{lo//factor}:{(hi+1)//factor-1}',
                        f'--change-name={ix}:{label}',f'--partition-guid={ix}:{guid}']
        subprocess.run(command+[str(touch)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        fd=os.open(raw,os.O_RDWR|os.O_CLOEXEC|os.O_NOFOLLOW)
        try:
            if touch!=raw:
                # Preserve real GPT GUIDs/CRCs, rewrite only the bounded entry
                # array's physical-placement pointers/header CRC; the logical
                # layout stays exactly the same. Actual proof is parse/readback
                # by real Linux block layer, not this fixture transform.
                import binascii,struct
                shadow=os.open(touch,os.O_RDONLY|os.O_NOFOLLOW)
                try:
                    last=DISK_BYTES//logical-1
                    raw_mbr=os.pread(shadow,512,0)
                    os.pwrite(fd,raw_mbr,0)
                    size=128*128; sectors=size//logical
                    for lba,where in ((1,2),(last,last-sectors)):
                        h=bytearray(os.pread(shadow,512,lba*512))
                        raw_entry,=struct.unpack_from('<Q',h,72)
                        table=os.pread(shadow,size,raw_entry*512)
                        first,end=struct.unpack_from('<2Q',h,40)
                        # Primary/backup usable bounds remain valid (stricter
                        # than necessary). Entries stay safely within them.
                        require(len(table)==size and first>=2+sectors and end<last-sectors,'Fixture GPT geometry')
                        struct.pack_into('<Q',h,72,where)
                        h[16:20]=bytes(4);header_size=struct.unpack_from('<I',h,12)[0]
                        struct.pack_into('<I',h,16,binascii.crc32(h[:header_size]))
                        os.pwrite(fd,table,where*logical)
                        os.pwrite(fd,bytes(h).ljust(logical,b'\0'),lba*logical)
                finally:os.close(shadow)
            for label,(i,lo,hi,_) in EDGE.items():
                leaf=old if i==2 else label.encode()*333
                require(os.pwrite(fd,leaf,lo*512)==len(leaf),'short fixture seed')
            if tail:
                end=(EDGE['boot_b'][2]+1)*512
                os.pwrite(fd,b'foreign-tail',end-512)
            if damaged_gpt:
                where=(DISK_BYTES//logical-1)*logical+16
                orig=os.pread(fd,1,where)
                os.pwrite(fd,bytes([orig[0]^0xff]),where)
            os.fsync(fd)
        finally:os.close(fd)
        self.before=self.protected()
    def backing(self):
        result=subprocess.check_output(['/usr/sbin/losetup','--find','--show','--partscan',
               '--sector-size',str(self.logical),'--direct-io=on',str(self.raw)],text=True).strip()
        require(re.fullmatch(r'/dev/loop[0-9]+',result) is not None,'Expected fresh loop only')
        self.dev=Path(result)
        return self
    def verified(self):
        require(self.dev is not None and (self.dev.name.startswith('loop')),'No temporary loop fixture')
        p=Path('/sys/class/block')/self.dev.name
        backend=(p/'loop/backing_file').read_text().strip()
        require(backend==str(self.raw) and self.raw.stat().st_uid==0 and self.raw.parent.stat().st_mode&0o777==0o700,
                'Loop does not back the exact private fixture')
        return p.resolve(strict=True)
    def node(self,i):
        d=self.verified();n=self.dev.with_name(self.dev.name+'p'+str(i))
        for _ in range(25):
            try:
                sn=n.stat()
                require(stat.S_ISBLK(sn.st_mode) and os.major(sn.st_rdev) in (7,259),'Expected only loop child')
                q=b._sysdev(f'{os.major(sn.st_rdev)}:{os.minor(sn.st_rdev)}')
                require(q.parent==d and int((q/'partition').read_text())==i,'Not the partition on this disposable loop')
                return n
            except FileNotFoundError:time.sleep(.1)
        raise RuntimeError('No private disposable loop partition arranged by kernel')
    @contextlib.contextmanager
    def parent(self):
        p=self.verified()
        fd=os.open(self.dev,os.O_RDONLY|DIRECT)
        try:
            require(b._sysdev(b.device(fd,False)[0])==p,'Changed loop parent')
            yield fd
        finally:os.close(fd)
    @contextlib.contextmanager
    def part(self,i,write=False,*,direct=True):
        n=self.node(i)
        flags=os.O_CLOEXEC|os.O_NOFOLLOW|os.O_EXCL|(os.O_RDWR|os.O_DSYNC if write else os.O_RDONLY)
        fd=os.open(n,flags|(os.O_DIRECT if direct else 0))
        try:
            st=os.fstat(fd)
            require(stat.S_ISBLK(st.st_mode) and st.st_rdev==self.node(i).stat().st_rdev,'Changed loop child')
            yield fd
        finally:os.close(fd)
    def protected(self):
        fd=os.open(self.raw,os.O_RDONLY|os.O_NOFOLLOW)
        try:
            lo=EDGE['boot_b'][1]*512;hi=(EDGE['boot_b'][2]+1)*512
            return (hd(fd,lo,0),hd(fd,DISK_BYTES-hi,hi))
        finally:os.close(fd)
    def close(self):
        if self.dev is None:return
        self.verified()
        subprocess.run(['/usr/sbin/losetup','-d',str(self.dev)],check=True)
        self.dev=None
    def __enter__(self):
        return self.backing()
    def __exit__(self,*args):
        self.close()

class TestBlock(unittest.TestCase):
    def setUp(self):
        require(os.geteuid()==0 and len(sys.argv)==1,'Private isolated root runner only')
        self.temps=tempfile.TemporaryDirectory(prefix='spacewar-gpt-block12.',dir='/tmp')
        self.addCleanup(self.temps.cleanup)
        self.outer=t.TestActivation('test_full_roundtrip')
        self.outer.setUp()
        self.addCleanup(self.outer.doCleanups)
        self.bind=self.outer.lease.bound
        self.opens=0
        self.permit=True
        self.write_n=2
        self.read_n=2
    @contextlib.contextmanager
    def fixture(self,**kwargs):
        with Disposable(Path(self.temps.name)/'disk.raw',self.outer.old,**kwargs) as d:
            self.d=d
            try:yield d
            finally:self.assertEqual(d.protected(),d.before,'Altered GPT, A, userdata or adjacent guard')
    def product(self,scope=None):
        if scope is None:
            with self.d.parent() as p,self.d.part(2) as x:
                scope=b.inspect(x,p,writing=False)
        def reader():return self.d.part(self.read_n)
        def writer(binding,pin):
            require(binding==self.bind.checked() and pin==g.digest(g.canonical(self.outer.deck)),'Foreign writer token')
            self.opens+=1
            return self.d.part(self.write_n,write=True)
        verify=lambda expected: self.permit is True and expected==scope
        scope_status=lambda:dataclasses.replace(self.outer.lease.current,
            power_safe=self.permit,binding=self.bind)
        raw=g.canonical(self.outer.deck)
        l=b.BlockLease(scope,self.d.parent,reader,writer,verify,scope_status)
        return b.BlockActivation(raw,g.digest(raw),t.AUTH,t.ABI,t.EXT,self.outer.target,l)
    def apply(self,scope=None):return self.product(scope).apply(self.outer.outerfd)
    def direct_sha(self):
        with self.d.part(2) as fd:
            h=hashlib.sha256()
            for off in range(0,a.SIZE,1<<20):h.update(b.aligned(fd,1<<20,off,a.SIZE,self.d.logical))
            return h.hexdigest()
    def cut(self,kind):
        pid=os.fork()
        if pid==0:
            if kind=='prepared':
                _save=a._save
                def interrupted(d,n,data,**kw):
                    _save(d,n,data,**kw)
                    if n=='journal.json':os.kill(os.getpid(),signal.SIGKILL)
                a._save=interrupted
            else:
                _replace=a._replace_prefix
                def interrupted(fd,old,new,**kw):
                    if kind=='complete':_replace(fd,old,new,**kw)
                    else:
                        kw['io'].write(fd,new[:4096],0);kw['io'].flush(fd)
                    os.kill(os.getpid(),signal.SIGKILL)
                a._replace_prefix=interrupted
            try:self.apply()
            except BaseException:os._exit(99)
            os._exit(98)
        _,status=os.waitpid(pid,0)
        self.assertTrue(os.WIFSIGNALED(status),status)
        self.assertEqual(os.WTERMSIG(status),signal.SIGKILL)
    def test_4k_real_gpt_direct_complete_and_idempotent(self):
        with self.fixture():
            self.assertEqual(self.apply(),'verified-not-accepted')
            self.assertEqual(self.apply(),'verified-not-accepted')
            self.assertEqual(self.direct_sha(),a.medium_digest(self.outer.target))
            self.assertEqual(self.outer.backup.read_bytes(),self.outer.old)
            self.assertEqual(self.opens,1)
    def test_4k_cut_at_old_complete_replay(self):
        with self.fixture():
            self.cut('prepared')
            self.assertEqual(self.direct_sha(),a.medium_digest(self.outer.old))
            self.assertEqual(self.apply(),'verified-not-accepted')
            self.assertEqual(self.opens,1)
    def test_4k_cut_after_new_uncached_read_only_reconcile(self):
        with self.fixture():
            self.cut('complete')
            self.assertEqual(self.direct_sha(),a.medium_digest(self.outer.target))
            self.assertEqual(self.apply(),'verified-not-accepted')
            self.assertEqual(self.opens,0)
    def test_4k_cut_mid_write_quarantine_and_verifiable_backup(self):
        with self.fixture():
            self.cut('partial')
            self.assertNotIn(self.direct_sha(),(a.medium_digest(self.outer.old),a.medium_digest(self.outer.target)))
            self.assertEqual(self.apply(),'quarantined-no-retry')
            self.assertEqual(self.apply(),'quarantined-no-retry')
            self.assertEqual(self.outer.backup.read_bytes(),self.outer.old)
            self.assertEqual(self.opens,0)
    def test_short_write_no_retry_no_blind_rollback(self):
        with self.fixture():
            call=os.pwritev
            n=0
            def trunc(fd,buf,pos):
                nonlocal n
                n+=1
                self.assertEqual(n,1)
                with contextlib.ExitStack() as alloc:
                    import mmap
                    mm=alloc.enter_context(mmap.mmap(-1,4096))
                    mm[:]=buf[0][:4096]
                    return call(fd,[mm],pos)
            with patch('os.pwritev',side_effect=trunc):
                self.assertEqual(self.apply(),'quarantined-no-retry')
            self.assertEqual((n,self.opens),(1,1))
    def test_dirty_tail_reject_without_even_opening_writer(self):
        with self.fixture(tail=True):
            h=self.direct_sha()
            with self.assertRaisesRegex(g.Refused,'not a recognized clean original'):self.apply()
            self.assertEqual(self.direct_sha(),h)
            self.assertEqual(self.opens,0)
    def test_foreign_writer_and_wrong_partuuid_rejected(self):
        with self.fixture():
            with self.d.parent() as p,self.d.part(2) as x:
                exact=b.inspect(x,p,writing=False)
            with self.assertRaises(g.Refused):self.apply(dataclasses.replace(exact,boot_b_guid=t.USER))
            self.assertEqual(self.opens,0)
            self.write_n=3
            with self.assertRaises(g.Refused):self.apply()
            self.assertEqual(self.opens,1)
            self.assertEqual(self.direct_sha(),a.medium_digest(self.outer.old))
    def test_os_exclusive_read_and_write_leases_cannot_coexist(self):
        with self.fixture():
            with self.d.part(2) as rd:
                self.assertEqual(b.device(rd,False)[1],a.SIZE)
                with self.assertRaises(OSError) as held:
                    with self.d.part(2,write=True):pass
                self.assertEqual(held.exception.errno,errno.EBUSY)
            with self.d.part(2,write=True) as rw:
                self.assertEqual(b.device(rw,True)[1],a.SIZE)
            self.assertEqual(self.direct_sha(),a.medium_digest(self.outer.old))
    def test_power_and_partition_scope_gates(self):
        with self.fixture():
            self.permit=False
            with self.assertRaises(g.Refused):self.apply()
            self.permit=True
            self.read_n=1
            with self.assertRaises(g.Refused):self.apply()
            self.assertEqual(self.opens,0)
    def test_native_512_sysfs_and_gpt(self):
        with self.fixture(logical=512):
            with self.d.part(2) as x,self.d.parent() as p:
                self.assertEqual(b.inspect(x,p,writing=False).logical,512)
                with self.assertRaises(g.Refused):a.RegularIO().check(x,False)
                with self.assertRaises(g.Refused):b.aligned(x,4095,0,a.SIZE,512)
                with self.assertRaises(g.Refused):b.aligned(x,4096,a.SIZE,a.SIZE,512)
            self.assertEqual(self.apply(),'verified-not-accepted')
            self.assertEqual(self.opens,1)
    def test_corrupt_backup_header_refusal(self):
        with self.fixture(logical=512,damaged_gpt=True):
            with self.d.parent() as p:
                with self.assertRaisesRegex(g.Refused,'GPT header CRC'):b.read_gpt(p)
            self.assertEqual(self.opens,0)
    def test_buffered_fd_and_short_read_not_accepted(self):
        with self.fixture():
            with self.d.part(2,direct=False) as fd,self.d.parent() as p:
                with self.assertRaises(g.Refused):b.inspect(fd,p,writing=False)
            with self.d.part(2) as fd:
                with patch('os.preadv',return_value=4096):
                    with self.assertRaisesRegex(OSError,'Short direct read'):b.aligned(fd,8192,0,a.SIZE,4096)
            self.assertEqual(self.opens,0)

if __name__=='__main__':
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(TestBlock)
    done=unittest.TextTestRunner(verbosity=2).run(suite)
    if not done.wasSuccessful():raise SystemExit(1)
    print("SPACEWAR_REAL_KERNEL_BLOCK_GPT_B96M_DIRECT_OFFLINE_NO_OTHER_WRITES_OK",os.uname().machine)

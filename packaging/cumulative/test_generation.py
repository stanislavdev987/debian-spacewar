#!/usr/bin/env python3
import dataclasses, errno, os, runpy, tempfile, unittest
from pathlib import Path
m=runpy.run_path(str(Path(__file__).with_name('generation.py')))
Selector,Health,Refused,canonical,digest=(m[x] for x in ('Selector','Health','Refused','canonical','digest'))
ABI='7.2.9-spacewar50091843569'; A='a'*64; B='b'*64
VOL='83000000-0000-0000-0000-010203040500'
BOOT=[f'00000000-0000-0000-0000-{i:012d}' for i in range(8)]
C='g-'+'2'*64; F='g-'+'3'*64
class Cases(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.p=Path(t.name)
        self.d=self.p/'.__spacewar_deploy';self.d.mkdir(mode=0o700)
        self.roots=self.d/'roots';self.roots.mkdir(mode=0o700)
        self.receipts=self.d/'receipts';self.receipts.mkdir(mode=0o700)
        self.file(self.d/'selector.lock',b'0',0o600)
        self.home=self.p/'home';self.home.mkdir()
        self.file(self.home/'person.txt',b'untouched',0o600)
        self.fd=os.open(self.p,os.O_RDONLY|os.O_DIRECTORY)
        self.addCleanup(os.close,self.fd)
        self.a=self.fixture(C,'candidate')
        self.b=self.fixture(F,'fallback')
    def file(self,p,data,mode=0o644):p.write_bytes(data);p.chmod(mode)
    def fixture(self,n,role,authority=A,abi=ABI,source=B):
        r=self.roots/n;r.mkdir(mode=0o755,exist_ok=True);r.chmod(0o755)
        sys=r/'usr/lib/systemd';sys.mkdir(parents=True,exist_ok=True)
        dep=r/'usr/lib/modules'/abi;dep.mkdir(parents=True,exist_ok=True)
        for name in ('home','root','srv','etc'):(r/name).mkdir(exist_ok=True)
        fake=b'\x7fELF\x02\x01'+12*b'\0'+b'\xb7\0'+role.encode()
        self.file(sys/'systemd',fake,0o755);self.file(dep/'modules.dep',b'fixture expected',0o644)
        self.file(r/'etc/spacewar-release',b'SPACEDEB13\n')
        obj=dict(format='spacewar-ready-v1',generation=n,role=role,volume=VOL,running_abi=abi,
                 target_authority=authority,source_authority=source,package_manifest='c'*64,
                 systemd_sha256=digest(fake),modules_dep_sha256=digest(b'fixture expected'),original_boot_sha256='d'*64)
        raw=canonical(obj);self.file(self.receipts/(n+'.json'),raw,0o600)
        return [n,digest(raw)]
    def get(self,selector,bid):
        t,fd=selector.choose(bid)
        self.assertEqual(os.fstat(fd).st_ino,(self.roots/t.generation).stat().st_ino)
        os.close(fd)
        return t
    def test_two_distinct_failed_boots_fall_back(self):
        with Selector(self.fd,VOL,A,ABI) as v:
            v.arm(self.a,self.b)
            self.assertEqual(self.get(v,BOOT[0]).generation,C)
            self.assertEqual(self.get(v,BOOT[0]).ledger_serial,1)
            self.assertEqual(self.get(v,BOOT[1]).generation,C)
            self.assertEqual(self.get(v,BOOT[1]).ledger_serial,2)
            self.assertEqual(self.get(v,BOOT[2]).generation,F)
        self.assertEqual((self.home/'person.txt').read_bytes(),b'untouched')
    def test_healthy_matching_real_receipts_only(self):
        with Selector(self.fd,VOL,A,ABI) as v:
            v.arm(self.a,self.b);t=self.get(v,BOOT[0])
            for e in (Health(C,BOOT[0],True,True,False),Health(F,BOOT[0],True,True,True),Health(C,BOOT[1],True,True,True)):
                with self.assertRaises(Refused):v.healthy(t,e)
            v.healthy(t,Health(C,BOOT[0],True,True,True))
            for boot in BOOT[1:]:self.assertEqual(self.get(v,boot).generation,C)
            with self.assertRaises(Refused):v.arm(self.a,self.b)
    def test_confirmed_generation_allows_normal_authenticated_systemd_upgrade(self):
        with Selector(self.fd,VOL,A,ABI) as v:
            v.arm(self.a,self.b)
            t=self.get(v,BOOT[0])
            v.healthy(t,Health(C,BOOT[0],True,True,True))
            init=self.roots/C/'usr/lib/systemd/systemd'
            init.write_bytes(init.read_bytes()+b'official Debian patch fixture')
            self.assertEqual(self.get(v,BOOT[1]).generation,C)
            init.write_bytes(b'bad format even after confirmation')
            self.assertEqual(self.get(v,BOOT[2]).generation,F)
    def test_wrong_abi_or_source_fallback_refuses_before_ledger(self):
        for b in (self.fixture(F,'fallback',abi='7.2.9-spacewar4'),self.fixture(F,'fallback',source='e'*64)):
            with Selector(self.fd,VOL,A,ABI) as v:
                with self.assertRaises((Refused,FileNotFoundError)):v.arm(self.a,b)
                self.assertFalse((self.d/v.state_name).exists())
    def test_no_root_symlinks_and_never_later_boot_original_as_new_kernel(self):
        with Selector(self.fd,VOL,A,ABI) as v:
            v.arm(self.a,self.b)
            (self.roots/C).rename(self.roots/'moved')
            (self.roots/C).symlink_to(self.roots/'moved',target_is_directory=True)
            self.assertEqual(self.get(v,BOOT[0]).generation,F)
            p=self.roots/F/'usr/lib/modules'/ABI/'modules.dep'
            p.write_bytes(b'corrupt fallback')
            with self.assertRaises(Refused):self.get(v,BOOT[1])
    def test_nested_user_state_or_modes_reject_before_activation(self):
        with Selector(self.fd,VOL,A,ABI) as v:
            self.file(self.roots/C/'home/person.txt',b'not blank')
            with self.assertRaises(Refused):v.arm(self.a,self.b)
            (self.roots/C/'home/person.txt').unlink()
            (self.roots/C).chmod(0o700)
            with self.assertRaises(Refused):v.arm(self.a,self.b)
    def test_corrupt_or_unsafe_ledger_not_treated_as_new(self):
        with Selector(self.fd,VOL,A,ABI) as v:
            v.arm(self.a,self.b)
            path=self.d/v.state_name;path.unlink();path.symlink_to(self.home/'person.txt')
            with self.assertRaises(OSError):v.arm(self.a,self.b)
            self.assertEqual((self.home/'person.txt').read_bytes(),b'untouched')
    def test_safe_fallback_if_atomic_state_commit_fails(self):
        with Selector(self.fd,VOL,A,ABI) as v:
            v.arm(self.a,self.b)
            def full(d,s):raise OSError(errno.ENOSPC,'fixture')
            v.write=full
            self.assertEqual(self.get(v,BOOT[0]).generation,F)
    def test_separate_existing_authority_ledger_never_replaced(self):
        with Selector(self.fd,VOL,A,ABI) as v:
            v.arm(self.a,self.b);old=(self.d/v.state_name).read_bytes()
            c=self.fixture('g-'+'7'*64,'candidate',authority=B)
            f=self.fixture('g-'+'8'*64,'fallback',authority=B)
            with Selector(self.fd,VOL,B,ABI) as v2:v2.arm(c,f)
            self.assertEqual((self.d/v.state_name).read_bytes(),old)
if __name__=='__main__': unittest.main(verbosity=2)

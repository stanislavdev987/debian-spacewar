#!/usr/bin/env python3
"""No block device, firmware, production signer or user input is used by these fixtures."""
import contextlib
from copy import deepcopy
from hashlib import sha256
import io
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

SOURCE = Path(__file__).with_name('spacewar-boot')


class RepairTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='sw-adopt-')
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        self.env = runpy.run_path(str(SOURCE))['adopt_repair'].__globals__
        self.e = self.env
        self.desc = self.e['repair_descriptor']()
        self.manager = SOURCE.read_bytes()
        self.version = '7.2.9+spacewar50000123456-2'
        self.pkgs = (f'Package: spacewar-boot-manager\nVersion: {self.version}\nArchitecture: arm64\n'
                     f'X-Spacewar-Repair10-SHA256: {sha256(self.desc).hexdigest()}\n'
                     f'X-Spacewar-Boot-Manager-SHA256: {sha256(self.manager).hexdigest()}\n\n').encode()

    def release(self, packages):
        return ('Origin: Debian-Spacewar\nSuite: trixie-spacewar\nArchitectures: arm64\nComponents: main\n'
                'SHA256:\n '+sha256(packages).hexdigest()+
                f' {len(packages)} main/binary-arm64/Packages\n')

    def authority(self,p=None,m=None,d=None,v=None,r=None):
        p=self.pkgs if p is None else p
        return self.e['repair_record'](self.release(p) if r is None else r,p,self.version if v is None else v,
                         self.manager if m is None else m,self.desc if d is None else d)

    def test_committed_descriptor_matches_exact_delivered_identity(self):
        desc=self.e['REPAIR']
        self.assertEqual(desc['abi'],'7.2.9-spacewar49972059687')
        self.assertEqual(desc['boot'],'bf1043479253d3b499517ff4c7dd7c9eafdec2f6bebb25107c4a4751891e8dc9')
        self.assertEqual(desc['bytes'],13766656)
        self.assertEqual(desc['partition'],'boot_b')
        self.assertEqual(self.e['LIMIT'],96 << 20)
        self.assertEqual(self.authority(),self.e['repair_id']())

    def test_index_tampering_and_same_version_clones(self):
        self.assertEqual(self.authority(),self.e['repair_id']())
        for kw in ({'p':self.pkgs*2}, {'p':self.pkgs.replace(b'spacewar-boot-manager',b'spacewar-system')},
                   {'p':self.pkgs.replace(b'arm64',b'amd64')}, {'m':self.manager+b'# clone'},
                   {'d':self.desc+b' '}, {'v':'7.2.9+spacewar4-2'},
                   {'p':self.pkgs.replace(b'X-Spacewar-Repair10-SHA256',b'X-Unknown')},
                   {'p':self.pkgs.replace(b'X-Spacewar-Boot-Manager-SHA256',b'X-Unknown')},
                   {'r':self.release(self.pkgs).replace('Debian-Spacewar','Debian-Other')},
                   {'r':self.release(self.pkgs+b'tamper')}):
            with self.subTest(kw=list(kw)),self.assertRaises(ValueError):
                self.authority(**kw)

    @unittest.skipUnless((shutil.which('gpg1') or shutil.which('gpg')) and shutil.which('sqv'),
                         'real OpenPGP tooling unavailable')
    def test_real_ephemeral_signature_key_pin_and_modified_cleartext(self):
        home=self.d/'gnupg';home.mkdir(mode=0o700)
        legacy=shutil.which('gpg1')
        g=[legacy or 'gpg','--no-options','--homedir',str(home),'--batch','--no-tty']
        if legacy:
            params=b'Key-Type: RSA\nKey-Length: 2048\nKey-Usage: sign\nName-Real: Spacewar disposable QA\nName-Email: spacewar@example.invalid\nExpire-Date: 1d\n%no-protection\n%commit\n'
            res=subprocess.run(g+['--digest-algo','SHA256','--cert-digest-algo','SHA256','--gen-key'],input=params,capture_output=True,timeout=40)
        else:
            g+=['--pinentry-mode','loopback','--passphrase','']
            res=subprocess.run(g+['--quick-generate-key','Spacewar disposable QA <spacewar@example.invalid>',
                                  'ed25519','sign','1d'],capture_output=True,timeout=25)
        self.assertEqual(res.returncode,0,res.stderr.decode(errors='replace'))
        rows=subprocess.check_output(g+['--with-colons','--fingerprint','--list-keys']).decode().splitlines()
        fp,=[x.split(':')[9] for x in rows if x.startswith('fpr:')]
        key=self.d/'test.asc';key.write_bytes(subprocess.check_output(g+['--armor','--export',fp]))
        lists=self.d/'lists';lists.mkdir(mode=0o700)
        prefix=self.e['INDEX']
        signed=lists/(prefix+'InRelease')
        local_index=lists/(prefix+'main_binary-arm64_Packages')
        local_index.write_bytes(self.pkgs)
        plain=self.d/'Release';plain.write_text(self.release(self.pkgs))
        subprocess.run(g+['--local-user',fp,'--digest-algo','SHA256','--armor','--output',str(signed),'--clearsign',str(plain)],
                       check=True,capture_output=True,timeout=25)
        r,p=self.e['signed_index'](lists,key,primary=fp)
        self.assertEqual(self.authority(p=p,r=r),self.e['repair_id']())
        with self.assertRaises(ValueError):
            self.e['signed_index'](lists,key,primary=self.e['ARCHIVE_PRIMARY'])
        # The correct signer and unchanged signature cannot authenticate a modified index.
        local_index.write_bytes(self.pkgs+b'trailer')
        r,p=self.e['signed_index'](lists,key,primary=fp)
        with self.assertRaises(ValueError):
            self.authority(p=p,r=r)
        signed.write_bytes(signed.read_bytes().replace(b'Origin: Debian-Spacewar',b'Origin: Debian-Fake'))
        with self.assertRaises(subprocess.CalledProcessError):
            self.e['signed_index'](lists,key,primary=fp)

    def test_publisher_refuses_same_version_payload_clones(self):
        apt = SOURCE.parent.parent/'apt'
        with patch.object(sys,'path',[str(apt)]+sys.path):
            inspect=runpy.run_path(str(apt/'archive.py'))['inspect']
        control=(f'Package: spacewar-boot-manager\nVersion: {self.version}\nArchitecture: arm64\n'
                 f'Maintainer: Test <spacewar@example.invalid>\nDescription: Disposable archive fixture\n'
                 f'X-Spacewar-Repair10-SHA256: {sha256(self.desc).hexdigest()}\n'
                 f'X-Spacewar-Boot-Manager-SHA256: {sha256(self.manager).hexdigest()}\n')
        r=self.d/'package'
        p=r/'usr/lib/spacewar/bootkit/repair-10.json'
        m=r/'usr/sbin/spacewar-boot'
        ctl=r/'DEBIAN/control'
        for f in (p,m,ctl):
            f.parent.mkdir(parents=True)
        p.write_bytes(self.desc); p.chmod(0o644)
        m.write_bytes(self.manager); m.chmod(0o755)
        ctl.write_text(control)
        name=f'spacewar-boot-manager_{self.version}_arm64.deb'
        archive=self.d/name
        def build():
            subprocess.run(['dpkg-deb','--root-owner-group','-Zxz','-b',r,archive],
                           stdout=subprocess.DEVNULL,check=True)
        build()
        self.assertEqual(inspect(archive)[:2],('spacewar-boot-manager',self.version))
        p.write_bytes(self.desc+b'x')
        build()
        with self.assertRaisesRegex(ValueError,'differs'):
            inspect(archive)
        p.write_bytes(self.desc)
        m.write_bytes(self.manager+b'# different raw package\n')
        build()
        with self.assertRaisesRegex(ValueError,'differs'):
            inspect(archive)

    def mock_slot(self):
        # Detailed machine gates use existing live() in production, not this fake.
        self.blob=(b'SW exact preview fixture\n').ljust(4096,b'\0')
        b=dict(self.e['REPAIR'],boot=sha256(self.blob).hexdigest(),bytes=len(self.blob))
        self.stack=contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(self.e,REPAIR=b,LIMIT=3*4096,STATE=self.d/'state'))
        def check(blob,base):
            self.e['need'](blob==self.blob,'unknown fake boot bytes')
            return SimpleNamespace(abi=b['abi'],blob=blob,ident=self.e['repair_id']())
        self.stack.enter_context(patch.dict(self.e,repaired_bundle=check))
        self.good=self.blob.ljust(self.e['LIMIT'],b'\0')

    def test_disk_contains_exact_payload_and_no_retained_stock_or_avb_tail(self):
        self.mock_slot()
        self.assertEqual(self.e['verified_live_repair'](self.good,None).blob,self.blob)
        # Model raw flash without erase: Download bytes replace only an old partition prefix.
        stale=bytearray(self.good)
        stale[-4096:-4092]=b'AVBf'
        with self.assertRaisesRegex(ValueError,'после образа'):
            self.e['verified_live_repair'](bytes(stale),None)
        for payload in (b'X'+self.good[1:],self.good[:-1],self.good+b'\0'):
            with self.assertRaises(ValueError):
                self.e['verified_live_repair'](payload,None)

    def setup_adoption(self):
        self.mock_slot()
        self.media=Mock(return_value=self.good)
        self.b=[];pair=('/dev/not-a-device',900)
        @contextlib.contextmanager
        def block(p,writing=False):
            self.assertEqual(p,pair)
            self.b.append(writing)
            self.assertIs(writing,False)
            yield 42
        self.live=Mock(return_value=pair)
        self.auth=Mock(return_value=self.e['repair_id']())
        self.cmd=Mock(return_value=b'')
        self.stack.enter_context(patch.dict(self.e,live=self.live,run=self.cmd,Bundle=Mock(),
            block=block,exclusive=contextlib.nullcontext,repair_authority=self.auth,read_medium=self.media,
            write_medium=Mock(side_effect=AssertionError('a boot write is forbidden in adoption')),
            ))
        fake_uname=SimpleNamespace(release=self.e['REPAIR']['abi'])
        self.stack.enter_context(patch.object(os,'uname',return_value=fake_uname))
        self.stdin=Mock(return_value='adopt-repair B '+self.e['REPAIR']['boot'][:12])
        self.stack.enter_context(patch('builtins.input',self.stdin))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def test_explicit_adoption_is_read_only_and_idempotent(self):
        self.setup_adoption()
        self.e['adopt_repair']()
        state=self.e['STATE']
        self.assertEqual(self.b,[False,False])
        self.assertEqual(self.e['read_state'](state),{'good':self.e['repair_id'](),'pending':None,'previous':None})
        before=[(p.name,p.stat().st_ino,p.stat().st_mtime_ns,p.read_bytes()) for p in sorted(state.iterdir())]
        self.e['adopt_repair']()
        after=[(p.name,p.stat().st_ino,p.stat().st_mtime_ns,p.read_bytes()) for p in sorted(state.iterdir())]
        self.assertEqual(before,after)
        self.assertEqual(self.b,[False,False,False])
        self.stdin.assert_called_once()

    def test_wrong_slot_b_gate_fails_before_read_or_authority(self):
        self.setup_adoption()
        self.live.side_effect=ValueError('not confirmed B')
        with self.assertRaisesRegex(ValueError,'not confirmed B'):
            self.e['adopt_repair']()
        self.auth.assert_not_called()
        self.assertEqual(self.b,[])
        self.assertFalse(self.e['STATE'].exists())

    def test_untrusted_package_proof_fails_before_read(self):
        self.setup_adoption()
        self.auth.side_effect=ValueError('untrusted manager package')
        with self.assertRaisesRegex(ValueError,'untrusted manager package'):
            self.e['adopt_repair']()
        self.assertEqual(self.b,[])
        self.assertFalse(self.e['STATE'].exists())

    def test_state_conflicts_fail_before_media(self):
        self.setup_adoption()
        base=self.e['base_repair_id']()
        ident=dict(base,boot='0'*64)
        for state in ({'good':base,'previous':None,'pending':ident},
                      {'good':ident,'previous':None,'pending':None},
                      {'good':base,'previous':ident,'pending':None}):
            self.e['store'](self.e['STATE'],state)
            with self.assertRaisesRegex(ValueError,'Конфликт'):
                self.e['adopt_repair']()
            self.assertEqual(self.e['read_state'](self.e['STATE']),state)
        self.assertEqual(self.b,[])

    def test_refusal_and_readback_race_leave_no_journal(self):
        self.setup_adoption()
        state=self.e['STATE']
        self.stdin.return_value='anything else'
        with self.assertRaisesRegex(ValueError,'Отменено'):
            self.e['adopt_repair']()
        self.assertFalse(state.exists())
        self.stdin.return_value='adopt-repair B '+self.e['REPAIR']['boot'][:12]
        self.media.side_effect=[self.good,self.good[:-1]+b'!']
        with self.assertRaisesRegex(ValueError,'изменился'):
            self.e['adopt_repair']()
        self.assertFalse(state.exists())

    def test_signature_expires_while_operator_is_confirming(self):
        self.setup_adoption()
        self.auth.side_effect=[self.e['repair_id'](),ValueError('signed index expired')]
        with self.assertRaisesRegex(ValueError,'signed index expired'):
            self.e['adopt_repair']()
        self.assertEqual(self.auth.call_count,2)
        self.assertEqual(self.b,[False,False])
        self.e['write_medium'].assert_not_called()
        self.assertFalse(self.e['STATE'].exists())

    def test_repair_cache_durable_resumption_and_corruption(self):
        self.setup_adoption()
        state=self.e['STATE']
        bundle=self.e['verified_live_repair'](self.good,None)
        self.e['cache_repair'](state,bundle)
        self.assertIsNone(self.e['read_state'](state))
        self.e['adopt_repair']()
        p=state/self.e['REPAIR_CACHE']
        p.write_bytes(b'invalid')
        with self.assertRaisesRegex(ValueError,'копия'):
            self.e['adopt_repair']()
        self.assertEqual(p.read_bytes(),b'invalid')

    @unittest.skipUnless('SW_EXACT_ORIGINAL' in os.environ and 'SW_EXACT_REPARENT' in os.environ,
                         'optional frozen historical package/repair fixture not supplied')
    def test_actual_signed_old_package_contents_and_frozen_repair_against_dirty_tail(self):
        old=Path(os.environ['SW_EXACT_ORIGINAL']).resolve(strict=True)
        repair=Path(os.environ['SW_EXACT_REPARENT']).resolve(strict=True).read_bytes()
        base=self.e['Bundle'](old,self.e['REPAIR']['abi']).verify(self.e['base_repair_id']())
        good=repair.ljust(self.e['LIMIT'],b'\0')
        self.assertEqual(self.e['verified_live_repair'](good,base).ident,self.e['repair_id']())
        dirty=bytearray(good)
        dirty[-64:-60]=b'AVBf'
        with self.assertRaisesRegex(ValueError,'после образа'):
            self.e['verified_live_repair'](bytes(dirty),base)
        # The smaller previously signed but known-broken image is not a repair.
        with self.assertRaises(ValueError):
            self.e['verified_live_repair'](base.blob.ljust(self.e['LIMIT'],b'\0'),base)

    def test_activation_then_rollback_names_repaired_as_last_good(self):
        old=self.e['repair_id']()
        new=dict(old,abi='7.2.9-spacewar50000000000',boot='c'*64,manifest='a'*64)
        initial={'good':old,'previous':None,'pending':None}
        staged,b=self.e['plan']('activate',initial,old,old,new)
        self.assertEqual((staged['pending'],b),(new,new))
        current,b=self.e['plan']('accept',staged,new,new)
        self.assertEqual((current,b),({'good':new,'previous':old,'pending':None},None))
        rollback,b=self.e['plan']('rollback',current,new,new)
        self.assertEqual((rollback['pending'],b),(old,old))


if __name__=='__main__':
    unittest.main()

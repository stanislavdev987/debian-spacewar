#!/usr/bin/env python3
"""Exact #12 V2 ancestry and actual disposable signature tests; no USB or writes to devices."""
import os,stat,sys,tempfile,subprocess,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import carrier as c
import authorize_transport as auth
import payload
from generation import canonical
ROOT=Path(os.environ['SPACEWAR_CARRIER_TEST'])
CAP=ROOT/'official-12.capsule'
BOOT=ROOT/'boot.img'

class CarrierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.official=BOOT.read_bytes()
        cls.cap=CAP.read_bytes()
        cls.rd=c.canonical_initrd([
            ('init',0o100755,b'#!/bin/sh\nexit 37\n'),
            ('etc',0o040755,b''),
            ('etc/lab-test',0o100444,b'no real controller\n')
        ])
        cls.stage=c.build_boot(cls.official,cls.rd,'stage')
        cls.normal=c.build_boot(cls.official,cls.rd,'normal')
        t=tempfile.TemporaryDirectory(prefix='sw-wrapper-throwaway-')
        cls.addClassCleanup(t.cleanup)
        cls.w=Path(t.name)
        (cls.w/'gpg').mkdir(mode=0o700)
        cls.env={'HOME':str(cls.w),'GNUPGHOME':str(cls.w/'gpg'),'PATH':'/usr/bin:/bin','LC_ALL':'C'}
        legacy=os.environ.get("SPACEWAR_CARRIER_TEST_GPG1")
        def pg(*a):
            command=[legacy,'--batch','--no-tty','--digest-algo','SHA256'] if legacy else [
                '/usr/bin/gpg','--batch','--pinentry-mode','loopback','--passphrase','']
            return subprocess.run(command+list(a),env=cls.env,stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE,check=True,timeout=25).stdout
        if legacy:
            k=cls.w/'lab-key.gen'
            k.write_text("Key-Type: RSA\nKey-Length: 2048\nKey-Usage: sign\nName-Real: Standalone QA only\n"
                         "Name-Email: qa@example.invalid\nExpire-Date: 2d\n%no-protection\n%commit\n")
            pg('--gen-key',str(k))
        else:
            pg('--quick-generate-key','Standalone QA only <qa@example.invalid>','ed25519','sign','2d')
        cls.fpr=[l.split(':')[9] for l in pg('--with-colons','--fingerprint').decode().splitlines() if l.startswith('fpr:')][0]
        cls.key=pg('--armor','--export',cls.fpr)
        cls.sign=staticmethod(lambda data,name: cls._sign_file(pg,data,name))
        d=auth.descriptor(cls.normal)
        cls.wire=c.pack_transport(cls.cap,cls.normal,d,cls.sign(d,'demo-desc'))
        cls.meta=c.make_manifest(cls.stage,cls.normal,cls.wire,purpose='lab',release_key=payload.PRIMARY,kit_signer=cls.fpr)
        cls.sig=cls.sign(cls.meta,'kit-meta')
    @classmethod
    def _sign_file(cls,gpg,data,name):
        p=cls.w/name
        p.write_bytes(data)
        return gpg('--output','-','--detach-sign',str(p))
    def check(self,stage=None,normal=None,wire=None,meta=None,sig=None,purpose='lab',pin=None):
        return c.verify_artifacts(meta or self.meta,sig or self.sig,self.key,purpose,payload.PRIMARY,pin or self.fpr,
            stage or self.stage,normal or self.normal,wire or self.wire,self.official)
    def test_genuine_external_detached_signature_and_roles(self):
        stage,normal=self.check()
        self.assertEqual(stage,normal)
        self.assertIn('init',stage)
        self.assertTrue(c.parse_boot(self.stage).cmdline.endswith('module.sig_enforce=1'))
        self.assertNotEqual(c.h(self.stage),c.h(self.normal))
        orig=c.official(self.official)
        for b in (self.stage,self.normal):
            z=c.parse_boot(b)
            self.assertEqual((z.kernel,z.dtb),(orig.kernel,orig.dtb))
    @unittest.skipUnless(os.geteuid()==0 and os.environ.get("SPACEWAR_DISPOSABLE_NAMESPACE")=="yes",
                         "requires disposable private tmpfs")
    def test_complete_trusted_usb_payload_import(self):
        p=self.w/'ram'
        p.mkdir(mode=0o700)
        subprocess.run(['mount','-t','tmpfs','-o','mode=0700,size=128m','tmpfs',str(p)],check=True)
        try:
            release=(ROOT/'archive-key.asc').read_bytes()
            cfg=auth.configure(self.wire,self.fpr,self.key,self.official,purpose='lab')
            fd=auth.sealed(self.wire)
            bad=auth.sealed(self.wire[:-1]+bytes([self.wire[-1]^1]))
            try:
                with self.assertRaises(ValueError):
                    auth.receive(bad,cfg,self.key,release,p,required_purpose='lab')
                with self.assertRaises(ValueError):auth.receive(fd,cfg,self.key,release,p)
                self.assertEqual(list(p.iterdir()),[])
                memo=auth.receive(fd,cfg,self.key,release,p,required_purpose='lab')
                self.assertEqual(memo.normal,self.normal)
                self.assertEqual(memo.descriptor,auth.descriptor(self.normal))
                self.assertEqual(c.h(memo.descriptor),memo.descriptor_sha256)
                self.assertEqual(len(list(memo.packages.glob('*.deb'))),13)
                with self.assertRaises((FileExistsError,ValueError)):
                    auth.receive(fd,cfg,self.key,release,p,required_purpose='lab')
                print('SPACEWAR_WHOLE_WRAPPER_DETACHED_AND_REAL_SIGNED_DEB_DEPOSIT_OK',flush=True)
            finally:
                os.close(fd);os.close(bad)
        finally:subprocess.run(['umount',str(p)],check=True)
    def test_construction_is_reproducible(self):
        self.assertEqual(self.stage,c.build_boot(self.official,self.rd,'stage'))
        self.assertEqual(self.wire,c.pack_transport(*c.unpack_transport(self.wire)))
    def test_changed_stage_normal_transport_manifest_and_wrong_pin(self):
        ta=lambda b:b[:4098]+bytes([b[4098]^1])+b[4099:]
        for kw in ({'stage':ta(self.stage)},{'normal':ta(self.normal)},{'wire':ta(self.wire)},
                   {'meta':self.meta.replace(b'lab',b'prod')},{'sig':self.sig[:60]+bytes([self.sig[60]^1])+self.sig[61:]},
                   {'pin':'1'*40},{'purpose':'production'}):
            with self.assertRaises(ValueError):self.check(**kw)
    def test_resigned_semantic_mix_is_still_refused(self):
        swapped=c.make_manifest(self.normal,self.stage,self.wire,purpose='lab',release_key=payload.PRIMARY,kit_signer=self.fpr)
        with self.assertRaises(ValueError):self.check(stage=self.normal,normal=self.stage,meta=swapped,
                sig=self.sign(swapped,'mixed-role'))
        wire=c.pack_transport(self.cap,self.stage,canonical({'demo':True}),b'x')
        switched=c.make_manifest(self.stage,self.normal,wire,purpose='lab',release_key=payload.PRIMARY,kit_signer=self.fpr)
        with self.assertRaises(ValueError):self.check(wire=wire,meta=switched,sig=self.sign(switched,'wire-forgery'))
    def test_boot_rejects_forged_dtb_appended_content_and_bad_role(self):
        for b in (self.normal+b'\0'*4096,self.normal[:-4096],
                  self.normal[:16]+b'\0'*4+self.normal[20:],
                  self.normal[:576]+bytes([self.normal[576]^1])+self.normal[577:]):
            with self.assertRaises(ValueError):c.parse_boot(b)
        with self.assertRaises(ValueError):c.validate_boot(self.stage,c.official(self.official),'normal')
        with self.assertRaises(ValueError):c.official(self.stage)
    def test_reject_untrustworthy_initrd(self):
        for n,m,b in [('../escape',0o100755,b'x'),('dev/evil',0o20600,b'x'),('run',0o40777,b''),
                       ('link',0o120777,b'/outside'),('init',0o100755,b'bad-duplicate')]:
            with self.assertRaises(ValueError):c.canonical_initrd([('init',0o100755,b'exit'),(n,m,b)])
    def test_truncation_same_length_tamper_and_trailing_transport(self):
        for w in (self.wire[:-1], self.wire+b'e', self.wire[:100]+b'x'+self.wire[101:]):
            with self.assertRaises(ValueError):c.unpack_transport(w)
if __name__=='__main__':unittest.main(verbosity=2)

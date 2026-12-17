"""Off-device ABI/receipt tests; no block or fastboot backend."""
import os,subprocess,tempfile,unittest
from pathlib import Path
import abl_receipt as ar
import baseline,carrier,generation as g
from install_status import RECEIPT_MAX_BYTES

class Ready(unittest.TestCase):
    def setUp(self):
        r=baseline.catalog()[2]
        self.p=dict(nonce='1a'*16,authority=carrier.TARGET_AUTHORITY,abi=carrier.TARGET_ABI,
          old_boot_sha256=r['boot_sha256'],old_boot_bytes=r['bytes'],old_medium_sha256='1'*64,
          source_number=r['number'],source_authority=r['signed_manifest_sha256'],
          descriptor_sha256='2'*64,disk_receipt_sha256='3'*64,normal_sha256='4'*64,
          normal_bytes=16384,normal_medium_sha256='5'*64,candidate='6'*64,fallback='7'*64,
          boot_b_partuuid='a0000000-0000-0000-0000-000000000001',
          userdata_partuuid='a0000000-0000-0000-0000-000000000002',
          ext4_uuid='a0000000-0000-0000-0000-000000000003',
          bootloader_serial_sha256=ar.loader_digest('quiet androidboot.serialno=fixture-abl'))
        self.s=ar.fresh_session()
    def exact(self):
        return ar.sign(self.s,self.p)
    def test_signed_canonical_and_domain_separated(self):
        raw=self.exact(); row=ar.check(raw,nonce=self.p['nonce'],epoch=self.s.epoch,key=self.s.public)
        self.assertEqual(row['disk_receipt_sha256'],'3'*64)
        self.assertLessEqual(len(raw),min(ar.LIMIT,RECEIPT_MAX_BYTES))
        public=bytes.fromhex(self.s.public)
        sig=bytes.fromhex(g.decode(raw)['signature'])
        self.assertFalse(ar.verify_ed25519(public,g.canonical(row),sig))
        with tempfile.TemporaryDirectory() as t:
            d=Path(t)
            (d/'der').write_bytes(bytes.fromhex('302a300506032b6570032100')+public)
            (d/'sig').write_bytes(sig); (d/'body').write_bytes(ar.TAG+g.canonical(row))
            subprocess.run(['/usr/bin/openssl','pkeyutl','-verify','-pubin','-keyform','DER',
                 '-inkey',d/'der','-rawin','-in',d/'body','-sigfile',d/'sig'],check=True,capture_output=True)
    def test_unknown_root_generation_old_b_and_nil_ids(self):
        for k,bad in (('source_number',12),('source_authority','9'*64),('old_boot_sha256','8'*64),
                      ('candidate','7'*64),('userdata_partuuid',self.p['boot_b_partuuid']),
                      ('boot_b_partuuid','00000000-0000-0000-0000-000000000000'),('normal_bytes',16385)):
            with self.subTest(k=k),self.assertRaises(ValueError):ar.sign(self.s,dict(self.p,**{k:bad}))
    def test_tampering_and_cross_session_refuse(self):
        raw=self.exact()
        for arg in ({'nonce':'2a'*16},{'epoch':'2b'*16},{'key':ar.fresh_session().public}):
            with self.assertRaises(ValueError):ar.check(raw,**arg)
        for k in ('candidate','normal_sha256','disk_receipt_sha256','old_medium_sha256'):
            row=g.decode(raw);row['payload'][k]='9'*64
            with self.subTest(k=k),self.assertRaises(ValueError):ar.check(g.canonical(row))
        with self.assertRaises(ValueError):ar.check(b'{"payload":{},'+raw[1:])
    def test_immutable_fsync_reopen_and_safe_new_epoch(self):
        with tempfile.TemporaryDirectory() as t:
            d=os.open(t,os.O_RDONLY|os.O_DIRECTORY)
            try:
                first=self.exact();ar.write_last(d,first)
                self.assertEqual((Path(t)/'abl-receipt.json').read_bytes(),first)
                second=ar.sign(ar.fresh_session(),self.p);ar.write_last(d,second)
                self.assertEqual((Path(t)/'abl-receipt.json').read_bytes(),second)
                self.assertNotEqual(first,second)
                (Path(t)/'.pending-abl-receipt.json').symlink_to('abl-receipt.json')
                with self.assertRaises(ValueError):ar.write_last(d,first)
                self.assertEqual((Path(t)/'abl-receipt.json').read_bytes(),second)
            finally:os.close(d)
    def test_original_loader_serial_not_a_host_echo(self):
        for line in ('quiet','androidboot.serialno=bad;token',
                     'androidboot.serialno=A063 androidboot.serialno=A063','androidboot.serialno='):
            with self.subTest(line=line),self.assertRaises(ValueError):ar.loader_digest(line)
        self.assertNotEqual(ar.loader_digest('androidboot.serialno=Fixture-ABL'),self.p['bootloader_serial_sha256'])

if __name__=='__main__':unittest.main()

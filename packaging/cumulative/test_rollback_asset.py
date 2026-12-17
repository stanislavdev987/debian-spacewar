from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
import unittest
import rollback_asset as a

FIX=Path('/tmp/sw-provenance.hwlhkbim')
KEY=(FIX/'canonical.asc').read_bytes()
R=[r for r in a.baseline.catalog()]
U='194f98be-16f7-4cff-939a-e28a5e658a08'
def receipt(r):
    return a.ObservedOldB(a.BOARD,'b','boot_b',U,r['boot_sha256'],
                          r['bytes'],a.baseline.B_SIZE,True)
class Check(unittest.TestCase):
    def test_all_four_exact_signed_historical_assets(self):
        for r in R:
          with self.subTest(tag=r['signed_tag']),ExitStack() as handles:
            d=FIX/r['signed_tag']
            deb=handles.enter_context((d/a.package_name(r)).open('rb'))
            img=handles.enter_context((d/'payload/usr/lib/spacewar/boot'/r['abi']/'boot.img').open('rb'))
            live=receipt(r);desc=a.make_descriptor(live)
            got=a.verify(img.fileno(),deb.fileno(),desc,live,
                          (d/'SHA256SUMS').read_bytes(),(d/'SHA256SUMS.asc').read_bytes(),KEY)
            self.assertEqual((got.archive,got.payload_sha256,got.partuuid),
                             (r['signed_tag'],r['boot_sha256'],U))
    def test_no_default_or_a(self):
        original=receipt(R[0])
        for changes in (dict(active_slot='a'),dict(partition='boot_a'),dict(partition='userdata'),
          dict(partuuid='00000000-0000-0000-0000-000000000000'),dict(payload_sha256='0'*64),
          dict(canonical_zero_tail=False),dict(compatible='qcom,sm7325')):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                a.make_descriptor(replace(original,**changes))
    def test_no_valid_but_wrong_source(self):
        desc=a.make_descriptor(receipt(R[1]))
        self.assertRaises(ValueError,a.verify_descriptor,desc,receipt(R[0]))
        original=receipt(R[1])
        self.assertRaises(ValueError,a.verify_descriptor,desc.replace(b'"slot":"b"',b'"slot":"a"'),original)
        self.assertRaises(ValueError,a.verify_descriptor,desc.replace(b'\n',b' \n'),original)
        d=FIX/R[0]['signed_tag'];other=FIX/R[1]['signed_tag']; r=R[0];live=receipt(r)
        with (d/a.package_name(r)).open('rb') as deb,(other/'payload/usr/lib/spacewar/boot'/R[1]['abi']/'boot.img').open('rb') as img:
            with self.assertRaisesRegex(ValueError,'Retained rollback'):
                a.verify(img.fileno(),deb.fileno(),a.make_descriptor(live),live,(d/'SHA256SUMS').read_bytes(),(d/'SHA256SUMS.asc').read_bytes(),KEY)
    def test_complete_old_partition_image_no_short_stale_tail(self):
        import tempfile
        r=R[0];d=FIX/r['signed_tag'];live=receipt(r)
        with (d/a.package_name(r)).open('rb') as deb,(d/'payload/usr/lib/spacewar/boot'/r['abi']/'boot.img').open('rb') as img:
            signed=a.verify(img.fileno(),deb.fileno(),a.make_descriptor(live),live,
                       (d/'SHA256SUMS').read_bytes(),(d/'SHA256SUMS.asc').read_bytes(),KEY)
            with tempfile.TemporaryDirectory() as root:
                raw=Path(root)/'rollback.raw'
                raw.write_bytes(img.read())
                with raw.open('rb') as opened,self.assertRaisesRegex(ValueError,'96 MiB'):
                    a.verify_full_partition_asset(opened.fileno(),signed)
                with raw.open('r+b') as opened:opened.truncate(a.baseline.B_SIZE)
                with raw.open('rb') as opened:self.assertEqual(a.verify_full_partition_asset(opened.fileno(),signed),signed.canonical_raw_partition_sha256)
                with raw.open('r+b') as opened:
                    opened.seek(r['bytes']+1);opened.write(b'X')
                with raw.open('rb') as opened,self.assertRaisesRegex(ValueError,'zero tail'):
                    a.verify_full_partition_asset(opened.fileno(),signed)
    def test_signature_and_key_no_fallback(self):
        r=R[0];d=FIX/r['signed_tag'];live=receipt(r)
        sums=(d/'SHA256SUMS').read_bytes();sig=(d/'SHA256SUMS.asc').read_bytes()
        with (d/a.package_name(r)).open('rb') as deb,(d/'payload/usr/lib/spacewar/boot'/r['abi']/'boot.img').open('rb') as img:
            for x,y,z in ((sums+b' ',sig,KEY),(sums,sig,b'x'*22),(sums,b'bad signer'*10,KEY)):
               with self.subTest(one=len(x),two=len(y),three=len(z)),self.assertRaises(ValueError):
                  a.verify(img.fileno(),deb.fileno(),a.make_descriptor(live),live,x,y,z)
if __name__=='__main__':unittest.main(verbosity=2)

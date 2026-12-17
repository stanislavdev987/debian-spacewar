import io,os,tempfile,unittest,zipfile
from unittest.mock import patch
from pathlib import Path
import assemble_abl_kit as a,carrier,generation as g
class Assemble(unittest.TestCase):
    def test_exact_single_flat_file(self):
        members={n:n.encode('ascii') for n in a.NAMES if n!='SHA256SUMS'}
        one=a.package(members);two=a.package(dict(reversed(list(members.items()))))
        self.assertEqual(one,two)
        with zipfile.ZipFile(io.BytesIO(one)) as z:
            self.assertEqual(tuple(z.namelist()),a.NAMES)
            for s in z.read('SHA256SUMS').decode().splitlines():
                h,sep,n=s.partition('  ')
                self.assertEqual(g.digest(z.read(n)),h)
            self.assertEqual(z.getinfo('install-spacewar12-abl.sh').external_attr>>16,0o100755)
        for mod in (dict(members,extra=b'bad'),{k:v for k,v in members.items() if k!='rollback-9.img'}):
            with self.assertRaises(ValueError):a.package(mod)
    def test_unrelated_or_repinning_certificate_rejected(self):
        old=(a.C/'host/install-spacewar12-abl.sh').read_bytes()
        with self.assertRaises(ValueError):a.inject_verified_certificate(old,carrier.RELEASE_PRIMARY,'a'*64)
        new=a.inject_verified_certificate(old,'4'*40,'a'*64)
        self.assertIn(b"readonly APPROVED_CERT_SHA256='"+b'a'*64+b"'",new)
        with self.assertRaises(ValueError):a.inject_verified_certificate(new,'5'*40,'b'*64)
    def test_preview_cannot_bypass_missing_release_authority(self):
        with tempfile.TemporaryDirectory() as t:
            fd=os.open(t,os.O_RDONLY|os.O_DIRECTORY)
            try:
                with self.assertRaisesRegex(ValueError,'No approved external production signing authority'):
                    a.assemble(b'x',b'y',b'z',b'w',b'v',b'u',b't',fd,b'q')
            finally:os.close(fd)
    def test_publisher_pin_is_not_physical_ABL_qualification(self):
        with tempfile.TemporaryDirectory() as t:
            fd=os.open(t,os.O_RDONLY|os.O_DIRECTORY)
            try:
                for gate in ('','0'*64,'not-a-pin'):
                    with self.subTest(gate=gate),patch.multiple(a.production_recipe,
                        APPROVED_PRODUCTION_SIGNER='f'*40,APPROVED_PRODUCTION_CERT_SHA=carrier.h(b'z'),
                        APPROVED_ABL_PERSISTENCE_SHA256=gate),patch.object(carrier,'verify_artifacts') as call:
                        with self.assertRaisesRegex(ValueError,'No independently qualified persistent A063 B boot'):
                            a.assemble(b'x',b'y',b'z',b'w',b'v',b'u',b't',fd,b'q')
                        call.assert_not_called()
            finally:os.close(fd)
if __name__=='__main__':unittest.main()

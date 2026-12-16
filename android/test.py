#!/usr/bin/env python3
"""Автономные проверки без загрузки SDK, паролей, ключей и телефона."""
import contextlib
import io
import runpy
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

here = Path(__file__).resolve().parent
heap = runpy.run_path(str(here/'prepare-lmg.py'))['heap']
verify = runpy.run_path(str(here/'verify.py'))['verify']


class AndroidProfile(unittest.TestCase):
    def test_raise_weak(self):
        self.assertIn('-Xmx4096m', heap('org.gradle.jvmargs=-Xmx2560m -Dfile.encoding=UTF-8', '4096'))

    def test_keep_large(self):
        self.assertIn('-Xmx6144m', heap('org.gradle.jvmargs=-Xmx6G -Dfile.encoding=UTF-8', '4096'))

    def test_reject_low_or_ambiguous(self):
        with self.assertRaises(ValueError):
            heap('org.gradle.jvmargs=-Xmx4096m', '2048')
        with self.assertRaises(ValueError):
            heap('org.gradle.jvmargs=-Xmx4G -Xmx1G', '4096')

    def test_lock(self):
        entries = [line.split() for line in (here/'hosts.sha256').read_text().splitlines()]
        self.assertEqual(len(entries), 6)
        self.assertEqual(len(set(n for h, n in entries)), 6)
        for h, n in entries:
            self.assertRegex(h, '^[a-f0-9]{64}$')
            self.assertNotIn('/', n)

    def test_unsigned_probe_elf(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            mapping = base/'mapping/release/mapping.txt'
            mapping.parent.mkdir(parents=True)
            mapping.write_text('# compiler: R8\n')
            apk = base/'apk/release/test.apk'
            apk.parent.mkdir(parents=True)
            for arch in (183, 62):
                with ZipFile(apk, 'w') as z:
                    z.writestr('classes.dex', b'dex\n')
                    z.writestr('lib/arm64-v8a/libjni.so', b'\x7fELF\x02\x01' + bytes(12) + bytes([arch, 0]))
                if arch == 183:
                    with contextlib.redirect_stdout(io.StringIO()):
                        verify(base)
                else:
                    with self.assertRaises(ValueError):
                        verify(base)
            mapping.write_text('')
            with self.assertRaisesRegex(ValueError, 'R8'):
                verify(base)


if __name__ == '__main__':
    unittest.main()

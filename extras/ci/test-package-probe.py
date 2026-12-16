#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline artifact packager tests with synthetic bytes, not a Linux boot test."""
import gzip
import hashlib
import json
from pathlib import Path
import runpy
import struct
import subprocess
import tempfile
import unittest

REPO=Path(__file__).resolve().parents[2]
BOOT=runpy.run_path(str(REPO/'boot/bootimg.py'))


def digest(b):
    return hashlib.sha256(b).hexdigest()


class Artifact(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home=Path(tmp.name)
        repo=home/'git'
        repo.mkdir()
        (repo/'extras/ci').mkdir(parents=True)
        (repo/'extras/probe').mkdir()
        self.pack=repo/'extras/ci/package-probe.sh'
        self.pack.write_bytes((REPO/'extras/ci/package-probe.sh').read_bytes())
        qpath='extras/probe/qemu-probe.py'
        (repo/qpath).write_bytes((REPO/qpath).read_bytes())
        subprocess.run(['git','-C',str(repo),'init','-q','--initial-branch=main'],
                       check=True,capture_output=True)
        subprocess.run(['git','-C',str(repo),'-c','user.name=Offline CI',
                        '-c','user.email=ci@example.invalid','-c','commit.gpgsign=false','-c','core.hooksPath=/dev/null',
                        'commit','--allow-empty','-qm','Isolated packaging fixture'],
                       check=True,capture_output=True)
        self.boot=home/'boot'
        self.boot.mkdir()
        self.k=home/'kernel'
        self.k.mkdir()
        self.out=home/'output'
        self.report=home/'result.json'
        version='7.2.9-spacewar2'
        raw=bytearray(4096)
        struct.pack_into('<Q',raw,16,len(raw))
        raw[56:60]=b'ARM\x64'
        dtb=bytes(range(16))
        rd=gzip.compress(b'synthetic non-bootable fixture',mtime=0)
        gz=gzip.compress(raw,mtime=0)
        self.image=BOOT['boot_image'](gz+dtb,rd,dtb,'spacewar.mode=probe spacewar.kver='+version)
        (self.k/'spacewar.dtb').write_bytes(dtb)
        (self.k/'kernel.release').write_text(version+'\n')
        (self.k/'Image.gz').write_bytes(gz)
        (self.boot/'probe.img').write_bytes(self.image)
        (self.boot/'initrd-probe.gz').write_bytes(rd)
        (self.boot/'SHA256SUMS.boot').write_text(digest(self.image)+'  probe.img\n'+digest(rd)+'  initrd-probe.gz\n')
        self.evidence={'kernel_release':version,'kernel_normalized_sha256':digest(raw),
                       'initrd_sha256':digest(rd),'wrong_dtb_refused':True,
                       'test_compatible_dtb_ram_probe':True,'spacewar_hardware_run':False}
        self.report.write_text(json.dumps(self.evidence))

    def cmd(self):
        return subprocess.run(['bash',str(self.pack),str(self.boot),str(self.k),
                               str(self.report),str(self.out)],capture_output=True)

    def test_exact_payload_and_no_overwrite(self):
        r=self.cmd()
        self.assertEqual(r.returncode,0,r.stderr.decode())
        self.assertEqual({p.name for p in self.out.iterdir()},
                         {'probe.img','QEMU-RESULT.json','SOURCE.txt','SHA256SUMS.boot','SHA256SUMS'})
        self.assertEqual((self.out/'probe.img').read_bytes(),self.image)
        self.assertEqual((self.out/'SHA256SUMS.boot').read_text(),digest(self.image)+'  probe.img\n')
        subprocess.run(['sha256sum','-c','--strict','SHA256SUMS'],cwd=self.out,check=True,capture_output=True)
        self.assertNotEqual(self.cmd().returncode,0)

    def test_refuses_mismatched_qemu_evidence(self):
        for k,bad in [('initrd_sha256','0'*64),('kernel_normalized_sha256','0'*64),
                      ('kernel_release','other'),('spacewar_hardware_run',True),
                      ('wrong_dtb_refused',False),('test_compatible_dtb_ram_probe',False)]:
            with self.subTest(field=k):
                self.report.write_text(json.dumps(self.evidence|{k:bad}))
                self.assertNotEqual(self.cmd().returncode,0)
                self.assertFalse(self.out.exists())

    def test_refuses_mismatched_image(self):
        image=self.boot/'probe.img'
        img=bytearray(self.image)
        img[-1]^=1
        image.write_bytes(img)
        self.assertNotEqual(self.cmd().returncode,0)
        self.assertFalse(self.out.exists())


if __name__=='__main__':unittest.main()

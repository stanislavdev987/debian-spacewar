#!/usr/bin/python3 -IB
# SPDX-License-Identifier: MIT
import gzip
from pathlib import Path
import runpy
import sys
import tempfile
import unittest

assert len(sys.argv) == 3, "expected original #10 boot.img and final reviewed DTB"
original=Path(sys.argv.pop(1)).read_bytes()
fixed=Path(sys.argv.pop(1)).read_bytes()
api=runpy.run_path(str(Path(__file__).with_name("pack.py")))
old=api["split_boot"](original)
data,manifest=api["build"](original,fixed)


class ExactRelease(unittest.TestCase):
    def test_original_compressed_kernel_and_cmdline(self):
        head,k,rd,dtb=api["split_boot"](data)
        self.assertEqual(dtb,fixed)
        self.assertEqual(k[:-len(dtb)],old[1][:-len(old[3])])
        self.assertEqual(head[64:576],old[0][64:576])
        self.assertEqual(manifest["abi"],api["ABI"])
        self.assertEqual(manifest["boot_repair"],api["h"](data))
        self.assertEqual(manifest["boot_original"],api["h"](original))

    def test_no_test_os_remote_access_or_data_mutation(self):
        baseline=api["cpio"](gzip.decompress(old[2]))
        newer=api["cpio"](gzip.decompress(api["split_boot"](data)[2]))
        self.assertEqual([k for k,v in baseline.items() if newer[k]!=v],["init"])
        self.assertEqual(set(newer)-set(baseline),{"repair-10",*("repair-10/"+x for x in api["RUNTIME"])})
        for name in newer:
            self.assertFalse(name.startswith(("diag","usbdiag","recovery")))
        self.assertIn(b'exec switch_root /root /sbin/init',newer["init"][1])
        self.assertNotIn(b'LIBGL_ALWAYS_SOFTWARE',newer["repair-10/gnome-native.conf"][1])

    def test_outputs_deterministic_and_wrong_origins_rejected(self):
        self.assertEqual(api["build"](original,fixed),(data,manifest))
        damaged=original[:-1]+bytes([original[-1]^1])
        with self.assertRaisesRegex(ValueError,"подписанным"):
            api["build"](damaged,fixed)
        with self.assertRaisesRegex(ValueError,"оба исправления"):
            api["build"](original,old[3])

    def test_tampered_or_extra_dtb_changes_rejected(self):
        for wrong in (fixed.replace(b"Nothing_Spacewar\0",b"Generic_Spacewar\0",1),
                      fixed.replace(b"qcom,wcn6750-wifi\0",b"qcom,wcn6850-wifi\0",1),
                      fixed+b"\0"):
            self.assertNotEqual(wrong,fixed)
            with self.assertRaises(ValueError):
                api["build"](original,wrong)

    def test_runtime_policy_matches_digest(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            for name in api["RUNTIME"]:
                (folder/name).write_bytes((api["HERE"]/name).read_bytes())
            f=folder/"gnome-native.conf"
            f.write_bytes(f.read_bytes()+b'Environment=LIBGL_ALWAYS_SOFTWARE=1\n')
            with self.assertRaisesRegex(ValueError,"runtime policy"):
                api["build"](original,fixed,runtime=folder)


if __name__=="__main__":
    unittest.main()

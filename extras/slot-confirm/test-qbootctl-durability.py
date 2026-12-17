#!/usr/bin/env python3
"""Prove qbootctl write/flush error propagation using disposable regular-file GPTs."""
import argparse
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode=True
HERE=Path(__file__).resolve().parent
P=HERE/"qbootctl-no-false-success.patch"
SPEC=importlib.util.spec_from_file_location("fixture",HERE.parent/"ci/test-spacewar-qbootctl.py")
F=importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(F)
S=512
A={"boot_a":F.SUCCESS,"boot_b":F.SLOT_ACTIVE,"abl_a":F.SUCCESS,"modem_a":F.SUCCESS,"tz_a":F.SUCCESS}
WORK=None
ORIG=None
PATCHED=None

def build(source,files,dest):
    dest.mkdir()
    modes=("qbootctl.c","bootctrl_impl.c","gpt-utils.c","ufs-bsg.c","crc32.c")
    for p in source.iterdir():
        if p.suffix in {".c",".h"}:
            c=p.read_text().replace('"/dev/disk/by-partlabel"',f'"{files}/labels"')
            (dest/p.name).write_text(c)
    h=F.HOOK
    start=h.index("int __wrap_open")
    end=h.index("int __wrap_ioctl",start)
    (dest/"durability-hooks.c").write_text(h[:start]+(HERE/"durability-fixture-hooks.c").read_text()+h[end:])
    cmd=["cc","-O1","-g","-std=gnu11","-Wall","-Wextra","-Wno-unused-parameter",
         *["-Wl,--wrap="+n for n in ("open","ioctl","geteuid","fsync","close","read","write")],
         "-o",str(dest/"qbootctl"),*(str(dest/k) for k in modes),str(dest/"durability-hooks.c")]
    subprocess.run(cmd,check=True,capture_output=True,text=True)
    return dest/"qbootctl"

def run(base,patched,attrs=None,sec=S,kind="",lun="",n=0,deny=""):
    f=base/"disks";f.mkdir()
    data=A if attrs is None else attrs
    F.make_layout(f,sec,data)
    binary=build(PATCHED if patched else ORIG,f,base/"build")
    env={"FIXTURE_ROOT":str(f),"FIXTURE_SECTOR":str(sec),"FIXTURE_DENY":deny,
         "DURABILITY_FAULT":kind,"DURABILITY_DISK":lun,"DURABILITY_CALL":str(n),
         "PATH":"/usr/bin:/bin","LC_ALL":"C"}
    p=subprocess.run([str(binary),"-m","b"],capture_output=True,text=True,timeout=10,env=env)
    return f,p

class Durability(unittest.TestCase):
    def box(self):
        return Path(tempfile.mkdtemp(prefix="case-",dir=WORK))

    def injection(self,proc,kind,lun,n):
        self.assertEqual(proc.stderr.count(f"INJECTED {kind} {lun} #{n}\n"),1,proc.stderr)
        self.assertNotIn("DUPLICATE GPT CLOSE",proc.stderr)

    def no_success(self,p):
        self.assertNotEqual(p.returncode,0,p)
        self.assertNotIn("Marked boot successful",p.stdout)

    def test_exact_success_bytes_512_and_4096(self):
        for size in (512,4096):
            f,p=run(self.box(),True,sec=size)
            self.assertEqual(p.returncode,0,p)
            F.verified_same(f,size,F.changed(A,F.LISTED))

    def test_upstream_false_success_late_fsync(self):
        f,p=run(self.box(),False,kind="fsync",lun="sde",n=5)
        self.injection(p,"fsync","sde",5)
        self.assertEqual(p.returncode,0,p)
        self.assertIn("Marked boot successful",p.stdout)
        F.verified_same(f,S,F.changed(A,F.LISTED))

    def test_fail_closed_late_fsync(self):
        f,p=run(self.box(),True,kind="fsync",lun="sde",n=5)
        self.injection(p,"fsync","sde",5)
        self.no_success(p)
        self.assertIn("Final GPT fsync failed",p.stderr)
        F.verified_same(f,S,A,{"sda","sdf"})
        F.verified_same(f,S,F.changed(A,{"abl_b"}),{"sde"})

    def test_upstream_false_success_close(self):
        f,p=run(self.box(),False,kind="close",lun="sde",n=1)
        self.injection(p,"close","sde",1)
        self.assertEqual(p.returncode,0,p)
        self.assertIn("Marked boot successful",p.stdout)
        F.verified_same(f,S,F.changed(A,F.LISTED))

    def test_fail_closed_close_without_double_close(self):
        f,p=run(self.box(),True,kind="close",lun="sde",n=1)
        self.injection(p,"close","sde",1)
        self.no_success(p)
        self.assertIn("Closing GPT disk failed",p.stderr)
        F.verified_same(f,S,A,{"sda","sdf"})
        F.verified_same(f,S,F.changed(A,{"abl_b"}),{"sde"})

    def test_per_write_fsync_still_stops(self):
        f,p=run(self.box(),True,kind="fsync",lun="sde",n=1)
        self.injection(p,"fsync","sde",1)
        self.no_success(p)
        self.assertIn("GPT write fsync failed",p.stderr)
        F.verified_same(f,S,A,{"sda","sdf"})

    def test_positive_short_read(self):
        f,p=run(self.box(),True,kind="short-read",lun="sda",n=1)
        self.injection(p,"short-read","sda",1)
        self.no_success(p)
        self.assertIn("short GPT read",p.stderr)
        F.verified_same(f,S,A)

    def test_positive_short_write(self):
        f,p=run(self.box(),True,kind="short-write",lun="sde",n=1)
        self.injection(p,"short-write","sde",1)
        self.no_success(p)
        self.assertIn("short GPT write",p.stderr)
        F.verified_same(f,S,A,{"sda","sdf"})

    def test_existing_partial_lun_error_stop(self):
        f,p=run(self.box(),True,deny="sdf")
        self.no_success(p)
        F.verified_same(f,S,A,{"sda","sdf"})
        F.verified_same(f,S,F.changed(A,{"abl_b"}),{"sde"})

    def test_no_auto_clear_unbootable(self):
        a={**A,**{k:A.get(k,0)|F.UNBOOTABLE for k in F.LISTED}}
        f,p=run(self.box(),True,attrs=a)
        self.no_success(p)
        self.assertIn("refusing to mark an unbootable slot successful",p.stderr)
        F.verified_same(f,S,a)

def main():
    global WORK,ORIG,PATCHED
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream-dir",type=Path)
    opts=parser.parse_args()
    if not __debug__: parser.error("assertions must be active")
    with tempfile.TemporaryDirectory(prefix="spacewar-qbootctl-durability-") as work:
        WORK=Path(work)
        ORIG=WORK/"original"; PATCHED=WORK/"patched"
        F.prepare_sources(ORIG,opts.upstream_dir)
        shutil.copytree(ORIG,PATCHED)
        patch=subprocess.run(["patch","--batch","--fuzz=0","-p1","-i",str(P)],cwd=PATCHED,
                             capture_output=True,text=True,check=True,timeout=10)
        print(patch.stdout,flush=True)
        suite=unittest.defaultTestLoader.loadTestsFromTestCase(Durability)
        result=unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1

if __name__=="__main__":
    sys.exit(main())

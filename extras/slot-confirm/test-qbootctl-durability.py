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

def run(base,patched,attrs=None,sec=S,kind="",lun="",n=0,deny="",slot="b",suffix=True):
    f=base/"disks";f.mkdir()
    data=A if attrs is None else attrs
    F.make_layout(f,sec,data)
    if slot=="a": (f/"cmdline").write_text("console=none androidboot.slot_suffix=_a ro\n")
    if not suffix:(f/"cmdline").write_text("spacewar.mode=internal spacewar.recovery=r3 spacewar.trial="+"a"*32+"\n")
    binary=build(PATCHED if patched else ORIG,f,base/"build")
    env={"FIXTURE_ROOT":str(f),"FIXTURE_SECTOR":str(sec),"FIXTURE_DENY":deny,
         "DURABILITY_FAULT":kind,"DURABILITY_DISK":lun,"DURABILITY_CALL":str(n),
         "PATH":"/usr/bin:/bin","LC_ALL":"C"}
    p=subprocess.run([str(binary),"-m",slot],capture_output=True,text=True,timeout=10,env=env)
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

    def test_b_role_guid(self):
        import zlib,struct
        from unittest.mock import patch
        t=self.box(); d=t/'d'; d.mkdir()
        pairs=['boot','dtbo','abl','modem','tz']
        attrs={n+'_'+s:F.SUCCESS|(F.SLOT_ACTIVE if s=='a' else 0) for n in pairs for s in 'ab'}
        with patch.dict(F.BASICS,sda=F.BASICS['sda']+('dtbo_a','dtbo_b')):
            F.make_layout(d,4096,attrs)
        (d/'cmdline').write_text('androidboot.slot_suffix=_a ro\n')
        data=bytearray((d/'sda').read_bytes())
        def crc(raw):return struct.pack('<I',zlib.crc32(raw))
        offsets=((4096,8192),(len(data)-4096,len(data)-8192))
        for h,v in offsets:
            data[v:v+16]=F.guid('active');data[v+128:v+144]=F.guid('inactive')
            data[h+88:h+92]=crc(data[v:v+4096]);data[h+16:h+20]=bytes(4)
            data[h+16:h+20]=crc(data[h:h+92])
        (d/'sda').write_bytes(data)
        src=t/'c';src.mkdir()
        for p in PATCHED.iterdir():
            if p.suffix in ('.c','.h'):
                (src/p.name).write_text(p.read_text().replace('/dev/disk/by-partlabel/',str(d/'labels')+'/'))
        # Never open the real BSG device in the fixture.
        (src/'ufs-bsg.c').write_text('#include <stdint.h>\nint ufs_bsg_dev_open(void){return 0;} int32_t set_boot_lun(uint8_t id){return id==2?0:-1;}')
        exe=build(src,d,t/'obj')
        r=F.invoke(exe,d,4096,'-s','b')
        self.assertEqual(r.returncode,0,r)
        after=(d/'sda').read_bytes()
        for h,v in offsets:
            self.assertEqual(after[v:v+16],F.guid('inactive'))
            self.assertEqual(after[v+128:v+144],F.guid('active'))
            self.assertEqual(after[h+88:h+92],crc(after[v:v+4096]))
            self.assertEqual(after[v+16:v+48],data[v+16:v+48])
            self.assertEqual(after[v+144:v+176],data[v+144:v+176])

    def test_exact_success_bytes_512_and_4096(self):
        for size in (512,4096):
            f,p=run(self.box(),True,sec=size)
            self.assertEqual(p.returncode,0,p)
            F.verified_same(f,size,F.changed(A,F.LISTED))

    def test_a_confirmation_preserves_b(self):
        attrs={**dict.fromkeys(F.LISTED,F.SUCCESS),"boot_a":F.SLOT_ACTIVE}
        for size in (512,4096):
            f,p=run(self.box(),True,attrs,sec=size,slot="a")
            self.assertEqual(p.returncode,0,p)
            F.verified_same(f,size,F.changed(attrs,{n[:-1]+"a" for n in F.LISTED}))

    def test_explicit_a_without_suffix(self):
        attrs={**dict.fromkeys(F.LISTED,F.SUCCESS),"boot_a":F.SLOT_ACTIVE}
        for size in (512,4096):
            f,p=run(self.box(),True,attrs,sec=size,slot="a",suffix=False)
            self.assertEqual(p.returncode,0,p)
            F.verified_same(f,size,F.changed(attrs,{n[:-1]+"a" for n in F.LISTED}))

    def test_fastboot_pending_boot_a_only(self):
        attrs={**dict.fromkeys(F.LISTED,0x7b<<48),**{n[:-1]+"a":0x107f<<48 for n in F.LISTED},
               "boot_a":0x37<<48,"boot_b":0x62<<48}
        f,p=run(self.box(),True,attrs,sec=4096,slot="a",suffix=False)
        self.assertEqual(p.returncode,0,p)
        F.verified_same(f,4096,F.changed(attrs,{"boot_a"}))

    def test_b_confirmation_preserves_failed_a(self):
        attrs={**A,"boot_a":F.UNBOOTABLE}
        for size in (512,4096):
            f,p=run(self.box(),True,attrs,sec=size)
            self.assertEqual(p.returncode,0,p)
            F.verified_same(f,size,F.changed(attrs,F.LISTED))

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

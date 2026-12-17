#!/usr/bin/env python3
"""Offline tests for the preflight, exact diff and refusal policy."""
import dataclasses
import importlib.machinery
import importlib.util
import pathlib
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
sys.dont_write_bytecode=True
HERE=pathlib.Path(__file__).resolve().parent
def load(name,path):
    loader=importlib.machinery.SourceFileLoader(name,str(path))
    spec=importlib.util.spec_from_loader(name,loader)
    mod=importlib.util.module_from_spec(spec);sys.modules[name]=mod;loader.exec_module(mod)
    return mod
p=load("slot_confirm",HERE/"spacewar-confirm-boot")
f=load("fixture",HERE.parent/"ci/test-spacewar-qbootctl.py")
SRC=pathlib.Path(sys.argv.pop(1)).resolve() if len(sys.argv)>1 and not sys.argv[1].startswith("-") else None

def parse(buf,sec):
    return p.snapshot(lambda off,n:buf[off:off+n],sec,len(buf)//sec)

def fixtures():
    return {"boot_a":p.SUCCESS,"boot_b":p.ACTIVE,"abl_a":p.SUCCESS,"modem_a":p.SUCCESS,"tz_a":p.SUCCESS}

class Policy(unittest.TestCase):
    def test_exact_abl_cmdline(self):
        prefix="console=tty1 spacewar.mode=internal "
        tok="androidboot.slot_suffix=_b "
        self.assertTrue(p.cmdline_ok(prefix+tok+"ro\n"))
        for bad in (prefix+"ro",prefix+tok.rstrip()+"\n",prefix+tok+"androidboot.slot_suffix=_a ro",
                    prefix+"androidboot.slot_suffix=_a ro",prefix+"slot_suffix=_b ro",
                    prefix+tok+("x"*4096),prefix+tok+"spacewar.mode=internal ro",
                    "spacewar.mode=probe "+tok+"ro",prefix+"fake.androidboot.slot_suffix=_b ro"):
            self.assertFalse(p.cmdline_ok(bad),bad[:80])

    def test_slot_sanity(self):
        p.slot_gates(p.SUCCESS,p.ACTIVE,[p.ACTIVE,0])
        for a,b,flags in ((0,p.ACTIVE,[]),(p.SUCCESS|p.ACTIVE,p.ACTIVE,[]),
                          (p.SUCCESS|p.BAD,p.ACTIVE,[]),(p.SUCCESS,0,[]),
                          (p.SUCCESS,p.ACTIVE|p.BAD,[]),(p.SUCCESS,p.ACTIVE,[p.BAD])):
            with self.assertRaises(p.Refused):
                p.slot_gates(a,b,flags)

    def test_reject_partial_prior_confirmation(self):
        p.success_consistency(p.ACTIVE,[0,p.ACTIVE])
        p.success_consistency(p.ACTIVE|p.SUCCESS,[p.SUCCESS,p.ACTIVE|p.SUCCESS])
        for a,b in ((p.ACTIVE,[p.SUCCESS,0]),(p.ACTIVE|p.SUCCESS,[p.SUCCESS,0]),(0,[])):
            with self.assertRaises(p.Refused):
                p.success_consistency(a,b)

    def test_read_only_updater_path(self):
        class Patch:
            def __init__(self): self.flags=[]
            def run(self,require_gnome):
                self.flags.append(require_gnome);return {"targets":[]}, {}
        m=Patch(); old=p.plan; args=sys.argv[:]
        try:
            p.plan=m.run
            sys.argv=["helper","--check-successful"]
            p.main()
            self.assertEqual(m.flags,[False])
        finally:
            p.plan=old;sys.argv=args

    def test_both_gpt_sector_sizes(self):
        for sec in (512,4096):
            a=fixtures()
            old=parse(f.disk("sda",f.BASICS["sda"],sec,a),sec)
            self.assertEqual(old.attrs("boot_a"),p.SUCCESS)
            self.assertEqual(old.attrs("boot_b"),p.ACTIVE)
            exp=old.expected(["boot_b"])
            target=parse(f.disk("sda",f.BASICS["sda"],sec,{**a,"boot_b":p.ACTIVE|p.SUCCESS}),sec)
            self.assertEqual(exp,(target.headers,target.arr))
            self.assertEqual(old.boundary("userdata"),target.boundary("userdata"))
            self.assertEqual(old.attrs("userdata"),target.attrs("userdata"))

    def test_reject_crc_fail(self):
        for off in (512,512+16,1024,512*(f.N-1)+16):
            d=bytearray(f.disk("sda",f.BASICS["sda"],512,fixtures()))
            d[off]^=1
            with self.assertRaises(p.Refused):parse(d,512)

    def test_reject_individually_valid_but_different_gpts(self):
        x=bytearray(f.disk("sda",f.BASICS["sda"],512,fixtures()))
        y=f.disk("sda",f.BASICS["sda"],512,{**fixtures(),"boot_b":p.ACTIVE|p.SUCCESS})
        table_at=(f.N-1-(f.COUNT*f.ENT)//512)*512
        x[table_at:]=y[table_at:]
        with self.assertRaisesRegex(p.Refused,"primary and backup"):
            parse(x,512)

    def test_reject_duplicate_gpt_name(self):
        with self.assertRaisesRegex(p.Refused,"duplicate"):
            parse(f.disk("sda",("boot_a","boot_b","boot_b"),512,fixtures()),512)

    def test_success_and_detect_unexpected_a_change(self):
        old=parse(f.disk("sda",f.BASICS["sda"],512,fixtures()),512)
        ready=parse(f.disk("sda",f.BASICS["sda"],512,{**fixtures(),"boot_b":p.ACTIVE|p.SUCCESS}),512)
        bad=parse(f.disk("sda",f.BASICS["sda"],512,{**fixtures(),"boot_a":0,"boot_b":p.ACTIVE|p.SUCCESS}),512)
        calls=[]
        def execute(c,timeout):
            calls.append(c);self.assertEqual(timeout,60)
        e={"/fixture/sda":old.expected(["boot_b"])}
        p.verify_operation("/fixture/qbootctl",e,execute,lambda d:ready)
        self.assertEqual(calls, [["/fixture/qbootctl","-m","b"]])
        with self.assertRaisesRegex(p.Refused,"do not retry"):
            p.verify_operation("/fixture/qbootctl",e,execute,lambda d:bad)
        self.assertEqual(len(calls),2)

    def test_failed_mark_is_not_retried_or_repaired(self):
        calls=[]
        def failed(c,timeout):
            calls.append(c);raise subprocess.CalledProcessError(1,c)
        def impossible(_):
            self.fail("read/repair attempted after upstream failure")
        with self.assertRaisesRegex(p.Refused,"partly updated"):
            p.verify_operation("/fixture/qbootctl",{"x":None},failed,impossible)
        self.assertEqual(calls,[["/fixture/qbootctl","-m","b"]])

    def test_policy_predicts_upstream_512_and_4096(self):
        with tempfile.TemporaryDirectory(prefix="spacewar-policy-fixture-") as tmp:
            t=pathlib.Path(tmp); source=t/"upstream"
            f.prepare_sources(source,SRC)
            hook=t/"hook.c";hook.write_text(f.HOOK)
            for sec in (512,4096):
                d=t/f"d-{sec}";d.mkdir()
                f.make_layout(d,sec,fixtures())
                binary=f.compile_upstream(source,hook,d,t/f"build-{sec}")
                before={lun:parse((d/lun).read_bytes(),sec) for lun in f.BASICS}
                intended={lun:g.expected([name for name in f.LISTED if name in g.names])
                          for lun,g in before.items()}
                def execute(argv,timeout):
                    self.assertEqual(argv,[str(binary),"-m","b"])
                    result=f.invoke(binary,d,sec,"-m","b")
                    if result.returncode:raise subprocess.CalledProcessError(result.returncode,argv)
                p.verify_operation(binary,intended,execute,lambda lun:parse((d/lun).read_bytes(),sec))
                for lun,g in before.items():
                    now=parse((d/lun).read_bytes(),sec)
                    self.assertEqual(now.names,g.names)

if __name__=="__main__":
    unittest.main(verbosity=2)

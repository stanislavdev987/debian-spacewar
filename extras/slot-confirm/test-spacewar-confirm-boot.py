#!/usr/bin/env python3
"""Offline tests for the preflight, exact diff and refusal policy."""
import dataclasses
import importlib.machinery
import importlib.util
import pathlib
import json
import zipfile
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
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
    def test_desktop_rotation_only(self):
        sock=Mock()
        sock.lstat.return_value=Mock(st_mode=p.stat.S_IFSOCK,st_uid=1000)
        with patch.object(p.Path,'glob',return_value=[sock]),patch.object(p.Path,'lstat',sock.lstat), \
             patch.object(p,'desktop_processes',return_value=True) as processes:
            for kind,de,display in [('wayland','kde',''),('x11','xfce',':0')]:
                self.assertFalse(p.desktop_ready(1000,kind,de,display,False))
                self.assertTrue(p.desktop_ready(1000,kind,de,display,True))
                self.assertFalse(p.desktop_ready(1001,kind,de,display,True))
            self.assertFalse(p.desktop_ready(1000,'x11','xfce','localhost:10',True))
            processes.return_value=False
            self.assertFalse(p.desktop_ready(1000,'wayland','kde','',True))
            self.assertFalse(p.desktop_ready(1000,'x11','xfce',':0',True))

    def test_emergency_ro_overrides_rw(self):
        p.check_root_mount("ext4 rw,noatime,errors=remount-ro\n")
        for line in ("ext4 rw,noatime,errors=remount-ro,emergency_ro", "ext4 ro", "ext4 rw,ro", ""):
            with self.assertRaises(p.Refused): p.check_root_mount(line)

    def test_exact_abl_cmdline(self):
        prefix="console=tty1 spacewar.mode=internal "
        tok="androidboot.slot_suffix=_b "
        self.assertTrue(p.cmdline_ok(prefix+tok+"ro\n"))
        self.assertTrue(p.cmdline_ok(prefix+tok.rstrip()+"\n"))
        for bad in (prefix+"ro",prefix+tok+"androidboot.slot_suffix=_a ro",
                    prefix+"androidboot.slot_suffix=_a ro",prefix+"slot_suffix=_b ro",
                    prefix+tok+("x"*4096),prefix+tok+"spacewar.mode=internal ro",
                    "spacewar.mode=probe "+tok+"ro",prefix+"fake.androidboot.slot_suffix=_b ro"):
            self.assertFalse(p.cmdline_ok(bad),bad[:80])

    def test_backup_only_without_suffix(self):
        cmd="spacewar.mode=internal "
        flags={"boot_a":p.SUCCESS,"boot_b":p.ACTIVE|p.SUCCESS}
        g=Mock();g.attrs.side_effect=flags.__getitem__
        with patch.object(p,"text",return_value=cmd) as line, patch.object(p,"check_system") as check, \
             patch.object(p,"inventory",return_value=({"ufs":g},dict.fromkeys(flags,"ufs"))), \
             patch.object(p,"disk",return_value=g) as disk,patch.object(p,"baseline",return_value="a"*64), \
             patch.object(p,"verify_operation") as write:
            self.assertIs(p.backup_receipt()[-1],False)
            for opts in ({},{"capture":True},{"trial":"a"*64},{"returned":"a"*64}):
                with self.assertRaises(p.Refused):p.plan(**opts)
            check.assert_called_once_with(cmd,False)
            line.return_value=cmd+"androidboot.slot_suffix=_b ro"
            self.assertIs(p.backup_receipt()[-1],True)
            for arg in ("spacewar.recovery=r1","spacewar.image=clip10-a1","spacewar.mode=usb",
                        "androidboot.slot_suffix=_a","androidboot.slot_suffix=_b androidboot.slot_suffix=_b"):
                line.return_value=cmd+arg
                with self.assertRaises(p.Refused):p.backup_receipt()
            rescue='a'*32
            line.return_value=cmd+'spacewar.recovery=r3 spacewar.rescue='+rescue
            with patch.object(p,'role_headers'),patch.object(p,'boot_a_digest'):
                p.backup_receipt(stage=True,rescue=rescue)
                for opts in ({},{'stage':True},{'rescue':rescue},{'stage':True,'rescue':'b'*32}):
                    with self.assertRaises(p.Refused):p.backup_receipt(**opts)
                line.return_value+=' spacewar.trial='+rescue
                with self.assertRaises(p.Refused):p.backup_receipt(stage=True,rescue=rescue)
            line.return_value=cmd
            for bits in (p.ACTIVE,p.SUCCESS,p.SUCCESS|p.BAD|p.ACTIVE):
                flags["boot_b"]=bits
                with self.assertRaises(p.Refused):p.backup_receipt()
            flags["boot_b"]=p.ACTIVE|p.SUCCESS
            disk.return_value=Mock()
            with self.assertRaises(p.Refused):p.backup_receipt()
            write.assert_not_called()

    def test_ab_audit(self):
        g=Mock(sec=4096)
        sizes={f"{k}_{s}":m*256 for k,m in (("boot",96),("vendor_boot",96),("dtbo",24)) for s in "ab"}
        g.boundary.side_effect=lambda n:(0,sizes[n]-1)
        where=dict.fromkeys(sizes,"ufs")
        for slot,peer in (("a","b"),("b","a")):
            cmd=f"spacewar.mode=internal androidboot.slot_suffix=_{slot} ro"
            self.assertEqual(p.cmdline_ok(cmd),slot=="b")  # default is B only
            self.assertFalse(p.cmdline_ok(cmd+" spacewar.mode=usb",slot))
            flags=dict.fromkeys(where,p.ACTIVE|p.SUCCESS)
            flags["boot_"+peer]=p.SUCCESS
            g.attrs.side_effect=flags.__getitem__
            with patch.object(p,"text",return_value=cmd) as line, patch.object(p,"check_system") as check, \
                 patch.object(p,"inventory",return_value=({"ufs":g},where)):
                result=p.audit_ab()
                check.assert_called_once_with(cmd,False)
                self.assertEqual((result["running"],result["inactive"]),(slot,peer))
                self.assertEqual(result["peer_image"],"unverified")
                flags["boot_"+slot]=p.ACTIVE
                self.assertFalse(p.audit_ab()["running_successful"])
                flags["boot_"+slot],flags["boot_"+peer]=p.SUCCESS,p.ACTIVE
                result=p.audit_ab()
                self.assertEqual((result["running"],result["active"]),(slot,peer))
                flags["boot_"+slot]|=p.BAD
                self.assertFalse(p.audit_ab()["slots"][slot]["bootable"])
                for source in ("spacewar.mode=internal",cmd+" spacewar.rescue=test"):
                    line.return_value=source
                    self.assertIsNone(p.audit_ab()["running"])
                line.return_value=cmd
                for current,other in ((p.ACTIVE,p.ACTIVE),(0,0)):
                    flags["boot_"+slot],flags["boot_"+peer]=current,other
                    with self.assertRaises(p.Refused): p.audit_ab()
                flags["boot_"+slot]=p.ACTIVE
                with patch.dict(sizes,{"dtbo_a":1}),self.assertRaises(p.Refused): p.audit_ab()
                with patch.dict(where):
                    del where["vendor_boot_b"]
                    with self.assertRaises(p.Refused): p.audit_ab()

    def test_audit_never_commits(self):
        with patch.object(p,"audit_ab",return_value={}), patch.object(p,"plan") as plan, \
             patch.object(sys,"argv",["helper","--audit-ab"]),patch("builtins.print"):
            p.main()
            for option in ("--commit","--check-successful"):
                with patch.object(sys,"argv",["helper","--audit-ab",option]),self.assertRaises(SystemExit) as err:
                    p.main()
                self.assertEqual(err.exception.code,2)
            plan.assert_not_called()

    def test_fallback_is_opt_in_and_b_only(self):
        names=("boot_a","boot_b","vendor_boot_a","vendor_boot_b","dtbo_a","dtbo_b")
        pin="a"*64
        def layout(a,b,dtbo):
            attrs={"boot_a":a,"boot_b":b,"dtbo_b":dtbo}
            g=parse(f.disk("sde",names,4096,attrs),4096)
            return {"sde":g},dict.fromkeys(names,"sde")
        with patch.object(p,"inventory") as inv,patch.object(p,"health",return_value=("id","session")), \
             patch.object(p,"baseline",return_value=pin):
            inv.return_value=layout(p.SUCCESS,p.ACTIVE|p.SUCCESS,p.SUCCESS)
            self.assertEqual(p.plan(capture=True)[0]["baseline"],pin)
            for a in (0,p.BAD):
                inv.return_value=layout(a,p.ACTIVE,0)
                with self.assertRaises(p.Refused):p.plan(require_gnome=False)
                with self.assertRaises(p.Refused):p.plan(capture=True)
                with self.assertRaises(p.Refused):p.plan(returned="b"*64)
                state,expected=p.plan(returned=pin)
                self.assertEqual(state["targets"],["boot_b","dtbo_b"])
                self.assertEqual(expected["sde"],inv.return_value[0]["sde"].expected(state["targets"]))
                inv.return_value=layout(a,p.ACTIVE|p.SUCCESS,p.SUCCESS)
                self.assertEqual(p.plan(returned=pin)[0]["targets"],[])
            for flags in ((p.ACTIVE,p.ACTIVE,0),(p.BAD,0,0),(0,p.ACTIVE|p.BAD,0),(0,p.ACTIVE,p.SUCCESS)):
                inv.return_value=layout(*flags)
                with self.assertRaises(p.Refused):p.plan(returned=pin)

    def test_r2_role_swap_preserves_original_pin(self):
        names=[base+'_'+slot for base in p.BOOT_MIB for slot in 'ab']
        g=parse(f.disk('sde',names,4096,{}),4096)
        where=dict.fromkeys(names,'sde')
        arr=bytearray(g.arr)
        for name in names:
            pos=g.names[name];arr[pos:pos+16]=f.guid(name)
        def disks():return {'sde':dataclasses.replace(g,arr=bytes(arr))}
        roles=p.role_headers(disks(),where)
        def pin(saved=None):
            return p.baseline(disks(),where,roles=saved)
        head=bytearray(1<<20);head[:8]=b'ANDROID!'
        struct.pack_into('<II',head,36,4096,2)
        cmd=b'spacewar.mode=internal spacewar.kver='+p.os.uname().release.encode()
        head[64:64+len(cmd)]=cmd
        with patch.object(p,'BOOT_MIB',dict.fromkeys(p.BOOT_MIB,1)), patch.object(p,'partition',return_value=(pathlib.Path('sde35'),'sde',0,2048)), \
             patch.object(p.Snapshot,'boundary',return_value=(0,255)),patch.object(p.os,'open',return_value=99),patch.object(p.os,'close'), \
             patch.object(p.os,'fstat',return_value=Mock(st_mode=p.stat.S_IFBLK)),patch.object(p,'sys_node',return_value=pathlib.Path('sde35')), \
             patch.object(p.os,'pread',return_value=head):
            original=pin()
            for base in p.BOOT_MIB:
                a,b=(g.names[base+'_'+slot] for slot in 'ab')
                arr[a:a+16],arr[b:b+16]=arr[b:b+16],arr[a:a+16]
                self.assertNotEqual(original,pin())
                self.assertEqual(original,pin(roles))
            head[-1]=1
            self.assertNotEqual(original,pin(roles))
        for name in names:
            for off in (0,16,32,40):
                pos=g.names[name]+off;arr[pos]^=1
                with self.assertRaises(p.Refused):p.verify_roles(disks(),where,roles)
                arr[pos]^=1

    def test_capture_refuses_role_dependent_type_guids(self):
        names=tuple(f"{base}_{slot}" for base in p.BOOT_MIB for slot in "ab")
        flags={"boot_a":p.SUCCESS,"boot_b":p.ACTIVE|p.SUCCESS,"dtbo_b":p.SUCCESS}
        g=parse(f.disk("sde",names,4096,flags),4096)
        where=dict.fromkeys(names,"sde")
        p.check_pair_types({"sde":g},where)
        for n in names:
            arr=bytearray(g.arr);arr[g.names[n]]^=1
            ds={"sde":dataclasses.replace(g,arr=bytes(arr))}
            with patch.object(p,"inventory",return_value=(ds,where)), patch.object(p,"health",return_value=("id","session")), \
                 patch.object(p,"baseline") as pin, self.assertRaisesRegex(p.Refused,"slot change"):
                p.plan(capture=True)
            pin.assert_not_called()

    def test_temporary_menu_cannot_confirm_b_even_with_suffix(self):
        for marker in ("spacewar.recovery=r2","spacewar.image=clip10-a1"):
            cmd="spacewar.mode=internal androidboot.slot_suffix=_b "+marker
            with patch.object(p,"text",return_value=cmd),patch.object(p,"check_system") as check:
                for opts in ({},{"capture":True},{"returned":"a"*64}):
                    with self.assertRaisesRegex(p.Refused,"temporary"):p.plan(**opts)
                check.assert_not_called()

    def test_honor_uses_saved_receipt_without_writer(self):
        app=load("honor",HERE/"prepare-r2.py")
        sums={f"{base}_{slot}":"2"*64 for base in p.BOOT_MIB for slot in "ab"}
        pin="c"*64
        record={"baseline_b":pin,"images":sums,"scope":"backup-only","abl_cmdline_ok":False,"candidate_sha256":p.R2_SHA}
        with tempfile.TemporaryDirectory() as tmp, patch.object(app,"backup_hashes",return_value=sums), \
             patch.object(app,"collect",return_value=["returned-b",pin,["boot_b"]]) as ssh,patch("builtins.print"):
            home=pathlib.Path(tmp);path=home/"np1-r2/rollback.json";path.parent.mkdir()
            path.write_text(json.dumps(record))
            app.build(home/"test.pyz",sums["boot_b"])
            with zipfile.ZipFile(home/"test.pyz") as z:reader=z.read("audit")
            self.assertNotIn(b"verify_operation(",reader)
            args=(home,home,reader,"host","alias","returned-b")
            app.audit_saved(*args)
            compile(ssh.call_args.args[1],"payload","exec")
            ssh.return_value=["returned-b",pin,["boot_a"]]
            with self.assertRaises(ValueError):app.audit_saved(*args)
            ssh.reset_mock()
            for bad in (dict(record,scope="install"),dict(record,images={}),dict(record,abl_cmdline_ok=1)):
                path.write_text(json.dumps(bad))
                with self.assertRaises(ValueError):app.audit_saved(*args)
            ssh.assert_not_called()

    def test_saved_receipt_is_not_boot_evidence(self):
        pin="1"*64
        images={f"{base}_{slot}":"2"*64 for base in p.BOOT_MIB for slot in "ab"}
        g=Mock();g.fingerprint.return_value="gpt"
        state={"baseline":pin,"targets":[],"disks":[("ufs","gpt")]}
        def read(ds,where,slot,*,hashes):
            hashes.update({n:h for n,h in images.items() if n.endswith("_"+slot)})
        with patch.object(p,"plan",return_value=(state,{})) as plan, \
             patch.object(p,"inventory",return_value=({"ufs":g},{})),patch.object(p,"disk",return_value=g) as disk, \
             patch.object(p,"read_images",side_effect=read),patch.object(p,"text") as cmd, \
             patch.object(p,"verify_operation") as write:
            p.check_saved("before-a",pin,images)
            plan.assert_called_once_with(capture=True)
            with self.assertRaises(p.Refused):p.check_saved("before-a","3"*64,images)
            with self.assertRaises(p.Refused):p.check_saved("before-a",pin,{**images,"boot_a":"4"*64})
            disk.return_value=Mock()
            with self.assertRaises(p.Refused):p.check_saved("before-a",pin,images)
            cmd.return_value="spacewar.recovery=r1"
            with self.assertRaises(p.Refused):p.check_saved("trial-a",pin,images)
            cmd.return_value="spacewar.recovery=r2"
            p.check_saved("trial-a",pin,images)
            plan.assert_called_with(trial=pin)
            p.check_saved("returned-b",pin,images)
            plan.assert_called_with(returned=pin)
            with self.assertRaises(p.Refused):p.check_saved("commit",pin,images)
            write.assert_not_called()

    def test_baseline_reads_whole_partitions(self):
        names=("boot_b","dtbo_b","vendor_boot_b")
        g=Mock(sec=512,arr=bytes(384),names=dict(zip(names,(0,128,256))))
        g.boundary.return_value=(0,2047)
        head=bytearray(1<<20);head[:8]=b"ANDROID!"
        struct.pack_into("<II",head,36,4096,2)
        cmd=b"spacewar.mode=internal spacewar.kver="+p.os.uname().release.encode()
        head[64:64+len(cmd)]=cmd
        def digest(last):
            read.side_effect=[bytes(head),bytes(1<<20),last]
            return p.baseline({"ufs":g},dict.fromkeys(names,"ufs"))
        with patch.object(p,"BOOT_MIB",dict.fromkeys(("boot","dtbo","vendor_boot"),1)), \
             patch.object(p,"partition",return_value=(pathlib.Path("sde35"),"ufs",0,2048)), \
             patch.object(p.os,"open",return_value=99),patch.object(p.os,"close"), \
             patch.object(p.os,"fstat",return_value=Mock(st_mode=p.stat.S_IFBLK)), \
             patch.object(p,"sys_node",return_value=pathlib.Path("sde35")),patch.object(p.os,"pread") as read:
            a=digest(bytes(1<<20))
            self.assertNotEqual(a,digest(bytes((1<<20)-1)+b"!"))
            with self.assertRaises(p.Refused):digest(b"")
            hashes={}
            names_ab=names+tuple(n[:-1]+"a" for n in names)
            g.names.update({n:0 for n in names_ab[3:]})
            read.side_effect=[bytes(head)]+[bytes(1<<20)]*5
            self.assertEqual(a,p.baseline({"ufs":g},dict.fromkeys(names_ab,"ufs"),hashes))
            self.assertEqual(set(hashes),set(names_ab))
            self.assertEqual(hashes["boot_b"],p.sha(bytes(head)))
            self.assertEqual(hashes["boot_a"],p.sha(bytes(1<<20)))
            head[0]=0
            with self.assertRaises(p.Refused):digest(bytes(1<<20))

    def test_return_cli_never_writes_on_dry_run_or_changed_session(self):
        state={"targets":["boot_b"],"session":"1"}
        pin="a"*64
        with patch.object(p,"plan",return_value=(state,{})) as plan, patch.object(p,"verify_operation") as write, \
             patch.object(sys,"argv",["helper","--returned-b",pin]),patch("builtins.print"):
            p.main()
            plan.assert_called_once_with(returned=pin)
            sys.argv[1]="--confirm-return-b"
            plan.side_effect=[(state,{}),({**state,"session":"2"},{})]
            with patch.object(sys.stdin,"isatty",return_value=True),patch.object(sys.stdout,"isatty",return_value=True), \
                 patch.object(p.os,"open"),patch.object(p.os,"fdopen"),patch.object(p.fcntl,"flock"), \
                 patch.object(p.os,"fstat",return_value=Mock(st_mode=p.stat.S_IFREG,st_uid=0)), \
                 patch.object(p,"pinned_binary"),patch("builtins.input",side_effect=lambda msg:msg[13:-2]):
                with self.assertRaisesRegex(p.Refused,"live state changed"):p.main()
            write.assert_not_called()

    def test_a_plan_requires_pinned_b_and_consistent_flags(self):
        names=tuple(f"{base}_{slot}" for base in p.BOOT_MIB for slot in "ab")
        pin="a"*64
        def layout(**flags):
            attrs={"boot_a":p.ACTIVE,"boot_b":p.SUCCESS,"dtbo_b":p.SUCCESS,**flags}
            g=parse(f.disk("sde",names,4096,attrs),4096)
            return {"sde":g},dict.fromkeys(names,"sde")
        with patch.object(p,"inventory",return_value=layout()) as inv, \
             patch.object(p,"health",return_value=("id","session")) as health, \
             patch.object(p,"baseline",return_value=pin),patch.object(p,"check_trial_image") as image:
            state,expected=p.plan(require_gnome=False,trial=pin)
            health.assert_called_once_with(require_gnome=True,slot="a")
            image.assert_called_once()
            self.assertEqual(state["targets"],["boot_a","dtbo_a"])
            g=layout(boot_a=p.ACTIVE|p.SUCCESS,dtbo_a=p.SUCCESS)[0]["sde"]
            self.assertEqual(expected["sde"],(g.headers,g.arr))
            with self.assertRaises(p.Refused):p.plan(trial="b"*64)
            with self.assertRaises(p.Refused):p.plan(trial=pin,capture=True)
            inv.return_value=layout(boot_a=p.ACTIVE|p.SUCCESS,dtbo_a=p.SUCCESS)
            self.assertEqual(p.plan(trial=pin)[0]["targets"],[])
            for flags in ({"boot_b":0},{"boot_b":p.BAD|p.SUCCESS},{"boot_b":p.ACTIVE|p.SUCCESS},
                          {"boot_a":0},{"boot_a":p.ACTIVE|p.BAD},{"dtbo_b":0},
                          {"dtbo_a":p.SUCCESS},{"dtbo_a":p.BAD}):
                inv.return_value=layout(**flags)
                with self.subTest(flags=flags),self.assertRaises(p.Refused):p.plan(trial=pin)

    def test_fastboot_only_cleared_boot_a(self):
        flags={"boot_a":0x37<<48,"boot_b":0x62<<48}
        for base in ("dtbo","vendor_boot","abl"):
            flags[base+"_a"]=0x7f<<48
            flags[base+"_b"]=0x7b<<48
        def layout():
            return parse(f.disk("sde",tuple(flags),4096,flags),4096)
        opts=dict(trial="a"*64,roles={},tag="1"*32)
        with patch.object(p,"inventory",side_effect=lambda _:({"sde":layout()},dict.fromkeys(flags,"sde"))), \
             patch.object(p,"health",return_value=("id","session")),patch.object(p,"baseline",return_value=opts["trial"]), \
             patch.object(p,"check_trial_image") as image:
            state,expected=p.plan(**opts)
            self.assertEqual(state["targets"],["boot_a"])
            self.assertEqual(expected["sde"],layout().expected(["boot_a"]))
            image.assert_called_once()
            with self.assertRaises(p.Refused):p.plan(trial=opts["trial"])
            for name,bit in (("abl_a",p.SUCCESS),("dtbo_a",p.ACTIVE),("abl_b",p.ACTIVE),
                             ("vendor_boot_b",p.BAD),("dtbo_b",p.SUCCESS)):
                with patch.dict(flags,{name:flags[name]^bit}),self.assertRaises(p.Refused):p.plan(**opts)

    def test_a_requires_image_on_disk_and_marker(self):
        cmd="spacewar.image=clip10-a1 systemd.mask=hexagonrpcd.service systemd.mask=spacewar-swap.service"
        g=Mock(sec=4096)
        g.boundary.side_effect=lambda n:(0,p.BOOT_MIB[n[:-2]]*256-1)
        where={base+"_a":"ufs" for base in p.BOOT_MIB}
        with patch.object(p,"text",return_value=cmd) as args, \
             patch.object(p.os,"uname",return_value=Mock(release="7.2.9-spacewar49972059687")), \
             patch.object(p,"partition",return_value=(pathlib.Path("sde35"),"ufs",0,96*2048)), \
             patch.object(p.os,"open",return_value=99),patch.object(p.os,"close"), \
             patch.object(p.os,"fstat",return_value=Mock(st_mode=p.stat.S_IFBLK)), \
             patch.object(p,"sys_node",return_value=pathlib.Path("sde35")), \
             patch.object(p,"A1_SIZE",3),patch.object(p,"A1_SHA",p.sha(b"abc")), \
             patch.object(p.os,"pread",return_value=b"abc") as read:
            p.check_trial_image({"ufs":g},where)
            read.assert_called_once_with(99,3,0)
            for bad in (b"abd",b"ab"):
                read.return_value=bad
                with self.assertRaises(p.Refused):p.check_trial_image({"ufs":g},where)
            read.return_value=b"abc"
            for bad in ("",cmd+" spacewar.image=clip10-a1",cmd.split()[0]):
                args.return_value=bad
                with self.assertRaises(p.Refused):p.check_trial_image({"ufs":g},where)

            r1="spacewar.recovery=r1"
            with patch.object(p,"R1_SIZE",4),patch.object(p,"R1_SHA",p.sha(b"menu")):
                args.return_value=r1
                read.return_value=b"menu"
                p.check_trial_image({"ufs":g},where)
                read.assert_called_with(99,4,0)
                for marker,data in ((r1,b"abc"),(r1,b"men!"),(cmd,b"menu"),
                                    (r1+" "+cmd,b"abc"),(r1+" "+r1,b"menu"),("spacewar.recovery=r2",b"menu")):
                    args.return_value=marker
                    read.return_value=data
                    with self.subTest(marker=marker,data=data),self.assertRaises(p.Refused):
                        p.check_trial_image({"ufs":g},where)

            r2=cmd.replace("spacewar.image=clip10-a1","spacewar.recovery=r2")
            with patch.object(p,"R2_SIZE",4),patch.object(p,"R2_SHA",p.sha(b"next")):
                args.return_value=r2
                read.return_value=b"next"
                p.check_trial_image({"ufs":g},where)
                for marker,data in ((r2,b"menu"),(r2.split()[0],b"next"),(r2+" "+r1,b"next")):
                    args.return_value=marker
                    read.return_value=data
                    with self.assertRaises(p.Refused):p.check_trial_image({"ufs":g},where)

    def test_a_cli_explicit_only(self):
        pin="a"*64
        state={"targets":["boot_a"],"session":"1"}
        with patch.object(p,"plan",return_value=(state,{})) as plan,patch.object(p,"verify_operation") as write, \
             patch.object(sys,"argv",["helper","--trial-a",pin]),patch("builtins.print"), \
             patch.object(sys.stdin,"isatty",return_value=True),patch.object(sys.stdout,"isatty",return_value=True), \
             patch.object(p.os,"open"),patch.object(p.os,"fdopen"),patch.object(p.fcntl,"flock"), \
             patch.object(p.os,"fstat",return_value=Mock(st_mode=p.stat.S_IFREG,st_uid=0)), \
             patch.object(p,"pinned_binary",return_value="bin"),patch("builtins.input",return_value="CONFIRM B") as ask:
            p.main()
            plan.assert_called_once_with(trial=pin)
            ask.assert_not_called()
            sys.argv[1]="--confirm-a"
            with self.assertRaises(p.Refused):p.main()
            ask.side_effect=lambda prompt: prompt[13:-2]
            plan.side_effect=[(state,{}),({**state,"session":"2"},{})]
            with self.assertRaisesRegex(p.Refused,"live state changed"):p.main()
            write.assert_not_called()
            plan.side_effect=None
            p.main()
            self.assertIn("CONFIRM A ",ask.call_args.args[0])
            write.assert_called_once_with("bin",{},slot="a")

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

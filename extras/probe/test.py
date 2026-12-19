#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline probe and host regression tests. No real ADB/Fastboot commands."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import runpy
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import host as H
import phone as F
import preflight as P

HERE=Path(__file__).resolve().parent
Q=runpy.run_path(str(HERE/'qemu-probe.py'))
VER='7.2.9-spacewar2'
END='[   54.123456] reboot: Power down\n'
GOOD=('Spacewar Debian 13 / '+VER+' / probe\r\n'
      'RAM PROBE / no filesystem mounted from storage\r\nDRM:\r\nUSB roles:\r\nPower:\r\n'
      'SPACEWAR: End of probe\r\n'+END)
BAD='SPACEWAR: wrong-dtb\r\n'+END
T='/dev/bus/usb/001/001'
SERIAL='TEST-PRIVATE-42'


def reply(stdout='',stderr='',code=0):
    return H.Reply(code,stdout.encode(),stderr.encode())


def args(**values):
    return SimpleNamespace(**({'host':'linux','adb_bin':None,'fastboot_bin':None,'termux_usb_bin':None}|values))


class Trace(unittest.TestCase):
    def test_correct_positive_and_negative(self):
        Q['result'](GOOD,True,VER)
        Q['result'](BAD,False,VER)

    def test_panic_no_powerdown_and_mismatches(self):
        for log,ok in [(GOOD,False),(BAD,True),(GOOD.replace(VER,'7.2.9-other'),True),
                       (GOOD.replace(END,''),True),(BAD.replace(END,''),False),
                       (GOOD.replace('DRM:','Kernel panic'),True),
                       (GOOD.replace('Power:','Power:\nCheck /mod/file.ko'),True),
                       (GOOD.replace('Power:','Power:\nChecking /dev/sda'),True),
                       (BAD+GOOD,False)]:
            with self.subTest(log=log,expected_ok=ok),self.assertRaises(ValueError):
                Q['result'](log,ok,VER)


class Host(unittest.TestCase):
    def test_chooses_rootless_linux_and_override(self):
        self.assertEqual(H.platform_mode({'PREFIX':'/data/data/com.termux/files/usr'},'/tmp/bin/python'),'termux')
        self.assertEqual(H.platform_mode({'TERMUX_VERSION':'x'},'/tmp/bin/python'),'termux')
        self.assertEqual(H.platform_mode({},'/data/user/10/com.termux/files/usr/bin/python'),'termux')
        self.assertEqual(H.platform_mode({'PREFIX':'/data/user/20/com.termux/files/usr'},'/usr/bin/python3'),'termux')
        self.assertEqual(H.platform_mode({'PREFIX':'/data/user/20/com.termux.other/files/usr'},'/usr/bin/python'),'linux')
        self.assertEqual(H.platform_mode({'PREFIX':'/data/data/com.termux'},'/usr/bin/python'),'termux')
        self.assertEqual(H.platform_mode({'PREFIX':'/usr'},'/usr/bin/python3'),'linux')
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            names=('termux-adb','termux-fastboot','adb','fastboot','custom-escape')
            for n in names:
                f=base/n
                f.touch()
                f.chmod(0o755)
            with patch.dict(H.os.environ,{'PATH':d}):
                self.assertEqual(Path(H.Tools(args(host='termux')).executable('adb')).name,'termux-adb')
                self.assertEqual(Path(H.Tools(args(host='termux')).executable('fastboot')).name,'termux-fastboot')
                self.assertEqual(Path(H.Tools(args()).executable('adb')).name,'adb')
                self.assertEqual(Path(H.Tools(args()).executable('fastboot')).name,'fastboot')
                custom=H.Tools(args(host='termux',fastboot_bin=str(base/'custom-escape')))
                self.assertEqual(Path(custom.executable('fastboot')).name,'custom-escape')
                (base/'termux-fastboot').unlink()
                with self.assertRaisesRegex(H.HostError,'rootless'):
                    H.Tools(args(host='termux')).executable('fastboot')

    def test_real_pipes_and_explicit_executable_no_shell(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'fake tool'
            p.write_text('#!/bin/sh\nprintf "%s\\n" "$1"\nprintf "stderr-marker\\n" >&2\n')
            p.chmod(0o700)
            r=H.Tools(args(adb_bin=str(p))).call('adb','literal; exit 99')
            self.assertEqual(r,(H.Reply(0,b'literal; exit 99\n',b'stderr-marker\n')))
            self.assertEqual(H.USB_TIMEOUT,60)
            self.assertEqual(H.SCAN_BUDGET,180)

    def test_short_timeout_is_an_error_not_another_tool(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'fake'
            p.write_text('#!/bin/sh\nsleep 30\n')
            p.chmod(0o700)
            with self.assertRaisesRegex(H.HostError,'Таймаут') as e:
                H.Tools(args(adb_bin=str(p))).call('adb',SERIAL,timeout=.05)
            self.assertNotIn(SERIAL,str(e.exception))

    def test_termux_getvar_failed_with_zero_exit(self):
        key='has-slot:vendor_boot'
        r=reply(stderr=f"getvar:{key}    FAILED (remote: 'GetVar Variable Not found')\nFinished. Total time: 0.003s",code=0)
        self.assertIsNone(H.fastboot_value(r,key,optional=True))
        with self.assertRaises(H.HostError):H.fastboot_value(r,key)
        mixed=H.Reply(0,b'has-slot:vendor_boot: yes\n',r.stderr)
        self.assertIsNone(H.fastboot_value(mixed,key,optional=True))

    def test_fastboot_channels_conflict_network_or_failure(self):
        self.assertEqual('no', H.fastboot_value(reply(stderr='(bootloader) is-userspace: no\nFinished.'),'is-userspace'))
        self.assertIsNone(H.fastboot_value(reply(stderr='FAILED (remote: GetVar Variable not found)',code=1),'unlocked',optional=True))
        for r in (reply('product: spacewar','product: different'),
                  reply('product: spacewar','FAILED (remote: denied)',1),
                  reply('product: spacewar arbitrary')):
            with self.assertRaises(H.HostError): H.fastboot_value(r,'product')
        with self.assertRaises(H.HostError): H.serial_rows(reply('tcp:10.1.1.2:5555 fastboot'),adb=False)

    def test_termux_api_no_authorization_without_explicit_request(self):
        t=H.Tools(args(host='termux'))
        with patch.object(t,'call',return_value=reply(json.dumps([T]))) as call:
            scan,status=P.usb_report(t,None)
            self.assertEqual((status,scan['attached_usb_devices']),('usb-inventory',1))
            self.assertEqual(call.call_args_list[0].args,('termux-usb','-l'))
            self.assertEqual(call.call_count,1)
        with patch.object(t,'call',side_effect=[reply(json.dumps([T])),
                                               reply(stderr='Permission granted.')]) as call:
            scan,_=P.usb_report(t,T)
            self.assertEqual(call.call_args_list[1].args,('termux-usb','-r',T))
            self.assertEqual(scan['host_usb_permission'],'granted')
            self.assertNotIn(T,json.dumps(scan))
        with patch.object(t,'call',return_value=reply(json.dumps([T,'/dev/bus/usb/001/002']))) as call:
            with self.assertRaises(H.HostError): P.usb_report(t,T)
            self.assertEqual(call.call_count,1)
        with patch.object(t,'call',side_effect=[reply(json.dumps([T])),reply(stderr='Permission denied.',code=1)]):
            with self.assertRaisesRegex(H.HostError,'не подтверждено'): P.usb_report(t,T)


class Preflight(unittest.TestCase):
    def test_adb_usb_only_stdout_or_stderr_and_scrub(self):
        t=H.Tools(args())
        vals={'ro.product.device':'spacewar','ro.product.vendor.device':'SECRET.0123456',
              'ro.build.version.release':'15','ro.build.version.sdk':'35',
              'ro.build.id':'AB3C.260101.001','ro.product.model':'NAME-PRIVATE',
              'ro.boot.slot_suffix':'_b','ro.boot.flash.locked':'0'}
        def call(*cmd):
            if cmd==('adb','-d','get-state'):return reply('device',stderr='* daemon started successfully')
            self.assertEqual(cmd[:4],('adb','-d','shell','getprop'))
            return reply(stderr=vals.get(cmd[-1],'')+'\r\n')
        with patch.object(t,'call',side_effect=call) as mocked:
            facts,result=P.adb_report(t)
        self.assertEqual(result,'continue-read-only')
        self.assertEqual(mocked.call_count,len(P.ADB_PROPS)+1)
        self.assertEqual(facts['slot_hint'],'b')
        for s in ('0123456','NAME-PRIVATE','daemon'):self.assertNotIn(s,json.dumps(facts))
        with patch.object(t,'call',return_value=reply(stderr='error: device unauthorized',code=1)) as mocked:
            with self.assertRaisesRegex(H.HostError,'не подтверждена'):P.adb_report(t)
            self.assertEqual(mocked.call_count,1)

    def test_fastboot_commands_safe_and_scrubbed(self):
        t=H.Tools(args())
        vals={'product':'spacewar','current-slot':'a','is-userspace':'no','slot-count':'2',
              'unlocked':'yes','partition-size:boot_a':'0x06000000','partition-size:userdata':'cafe-serial',
              'snapshot-update-status':'Merging','slot-successful:a':'yes','slot-unbootable:a':'no',
              'slot-unbootable:b':'slot-private-value'}
        def call(*cmd):
            if cmd==('fastboot','devices'):return reply(stderr=SERIAL+' fastboot')
            self.assertEqual(cmd[:4],('fastboot','-s',SERIAL,'getvar'))
            return reply(stderr=f'(bootloader) {cmd[4]}: {vals.get(cmd[4],"n/a")}')
        with patch.object(t,'call',side_effect=call) as mocked:
            facts,result=P.fastboot_report(t)
        self.assertEqual(result,'continue-read-only')
        self.assertEqual(mocked.call_count,len(P.FB_KEYS)+len(P.FB_SIZES)+1)
        self.assertEqual(facts['partition_sizes_bytes']['boot_a'],96<<20)
        self.assertEqual(facts['partition_sizes_bytes']['userdata'],'unknown')
        self.assertEqual(facts['snapshot_update_status'],'merging')
        self.assertEqual(facts['boot_slots'],{'a':{'successful':'yes','unbootable':'no'},
                                             'b':{'successful':'unknown','unbootable':'unknown'}})
        self.assertNotIn('slot-private-value',json.dumps(facts))
        for s in (SERIAL,'cafe-serial','n/a'):self.assertNotIn(s,json.dumps(facts))
        with patch.object(t,'call',return_value=reply(SERIAL+' fastboot\nSECOND fastboot')) as mocked:
            with self.assertRaises(H.HostError):P.fastboot_report(t)
            self.assertEqual(mocked.call_count,1)

    def test_recovery_b_read_only(self):
        t=H.Tools(args(host='termux'))
        vals={'product':'a063','current-slot':'b','is-userspace':'no','slot-count':'2','unlocked':'yes',
              'snapshot-update-status':'none','slot-successful:b':'yes','slot-unbootable:b':'no',
              'slot-successful:a':'no','slot-unbootable:a':'no','slot-retry-count:a':'3'}
        for name,kind,size in F.parts():
            vals['partition-size:'+name]=hex(size)
            vals['has-slot:'+kind]='yes'
        def call(*cmd):
            if cmd==('fastboot','devices'):return reply(SERIAL+' fastboot')
            self.assertEqual(cmd[:4],('fastboot','-s',SERIAL,'getvar'))
            key=cmd[4]
            if vals.get(key) is None and key in vals:
                return reply(stderr=f"getvar:{key}    FAILED (remote: 'GetVar Variable Not found')\nFinished. Total time: 0.003s")
            return reply(stderr=f'{key}: {vals.get(key,"unknown")}')
        def check(status):
            facts,result=P.fastboot_report(t,recovery=True)
            self.assertEqual(result,status)
            self.assertNotIn(SERIAL,json.dumps(facts))
        with patch.object(t,'call',side_effect=call):
            check('b-already-active')
            with patch.dict(vals,{'product':'Spacewar','has-slot:vendor_boot':None,'has-slot:dtbo':None}):
                check('b-already-active')
                for key,bad in [('has-slot:boot',None),('has-slot:dtbo','no'),('has-slot:vendor_boot','unknown'),
                                ('partition-size:dtbo_a','0x200'),('partition-size:vendor_boot_b','')]:
                    with patch.dict(vals,{key:bad}):check('b-fallback-unconfirmed')
            with patch.dict(vals,{'slot-successful:b':'no'}):
                check('b-active-not-confirmed')
                vals['current-slot']='a'
                check('b-fallback-unconfirmed')
            for key,bad in [('snapshot-update-status','merging'),('slot-successful:b','unknown'),
                            ('slot-unbootable:b','yes'),('partition-size:boot_b','0x200'),
                            ('has-slot:dtbo','no'),('is-userspace','yes'),('product','other')]:
                with patch.dict(vals,{key:bad}):check('b-fallback-unconfirmed')
            vals['current-slot']='a'
            check('a-trial-pending')
            vals['slot-retry-count:a']='0'
            check('a-retries-exhausted')
            vals['slot-retry-count:a']='?'
            check('a-trial-unconfirmed')
            def changed(*cmd):
                result=call(*cmd)
                if cmd[-1]=='current-slot':vals['current-slot']='b'
                return result
            t.call.side_effect=changed
            with self.assertRaises(H.HostError):P.fastboot_report(t,recovery=True)

    def test_new_log_0600_no_symlink_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/'report'
            P.write_report(target,{'checked':True})
            self.assertEqual(stat.S_IMODE(target.stat().st_mode),0o600)
            self.assertEqual(json.loads(target.read_text()),{'checked':True})
            with self.assertRaises(FileExistsError):P.write_report(target,{})
            link=Path(d)/'link'
            link.symlink_to(target)
            with self.assertRaises(FileExistsError):P.write_report(link,{})


class Phone(unittest.TestCase):
    def setUp(self):
        wd=tempfile.TemporaryDirectory()
        self.addCleanup(wd.cleanup)
        self.temp=Path(wd.name)
        (self.temp/'stage.json').write_text('{}')
        self.a=args(action='install',serial=SERIAL,tools=H.Tools(args(host='termux')),
                    apply=True,bulk_timeout=3600,backup_dir=self.temp,images=Path('.'),bootloader_seen=False)
        self.vars={'current-slot':'b','product':'spacewar','unlocked':'yes','is-userspace':'no',
                   'partition-size:userdata':hex(200<<30),'slot-count':'2',
                   'snapshot-update-status':'none','slot-successful:a':'yes','slot-unbootable:a':'no'}
        self.vars.update({'partition-size:'+n:hex(s) for n,_,s in F.parts()})
        self.ops=[]
        for name,value in [('manifest','a'),('checked_image','/boot.img'),('checked_root','/rootfs.img'),
                           ('stage_receipt',{}),('ask',True)]:
            q=patch.object(F,name,return_value=value);self.addCleanup(q.stop);setattr(self,name,q.start())
        q=patch.object(self.a.tools,'call',side_effect=self.transport);self.addCleanup(q.stop);q.start()

    def transport(self,*cmd,**kw):
        if cmd==('fastboot','devices'):return reply(SERIAL+' fastboot')
        self.assertEqual(cmd[:3],('fastboot','-s',SERIAL))
        op=cmd[3:]
        if op[0]=='getvar':return reply(stderr=op[1]+': '+self.vars[op[1]])
        self.ops.append((op,kw))
        if op[0]=='set_active':self.vars['current-slot']=op[1]
        return reply(stderr='OKAY')

    def run_action(self,action='install'):
        self.a.action=action
        with redirect_stdout(io.StringIO()):
            F.main(self.a)

    def test_dry_runs_do_not_write(self):
        self.a.apply=False
        self.ask.return_value=False
        for action in ('install','restore','usb','check'):self.run_action(action)
        self.vars['current-slot']='a'
        self.run_action('probe')
        self.assertEqual(self.ops,[])

    def trial(self):
        self.a.baseline_b='1'*64
        self.vars.update({k:'unknown' for k in P.FB_KEYS if k not in self.vars})
        for part in P.FB_SIZES:self.vars.setdefault('partition-size:'+part,'unknown')
        self.vars.update({'current-slot':'a','slot-successful:a':'no','slot-retry-count:a':'6',
                          'slot-successful:b':'yes','slot-unbootable:b':'no','slot-retry-count:b':'6',
                          'has-slot:boot':'yes','has-slot:dtbo':'yes','has-slot:vendor_boot':'yes'})

    def test_return_b_only_switches_once(self):
        self.trial()
        def switch(*cmd,**kw):
            if cmd[3:]==('set_active','b'):self.vars['slot-successful:b']='no'
            return self.transport(*cmd,**kw)
        self.a.tools.call.side_effect=switch
        self.run_action('return-b')
        with self.assertRaises(ValueError):self.run_action('return-b')
        self.assertEqual([op for op,_ in self.ops],[('set_active','b')])
        self.manifest.assert_not_called()

    def test_return_b_refuses_unverified_trial(self):
        self.trial()
        self.a.apply=False
        self.run_action('return-b')
        self.a.apply=True
        with patch.dict(self.vars,{'current-slot':'b'}):self.run_action('return-b')
        for k,v in [('snapshot-update-status','merging'),('slot-successful:a','yes'),
                    ('slot-successful:b','no'),('slot-unbootable:b','yes'),('slot-retry-count:a','8')]:
            with patch.dict(self.vars,{k:v}),self.assertRaises(ValueError):self.run_action('return-b')
        with patch.object(self.a,'baseline_b',None),self.assertRaises(ValueError):self.run_action('return-b')
        with patch.object(self.a,'serial','OTHER'),self.assertRaises(H.HostError):self.run_action('return-b')
        self.ask.assert_not_called()
        self.ask.side_effect=lambda *_: self.vars.update({'slot-retry-count:a':'0'}) or True
        with self.assertRaises(ValueError):self.run_action('return-b')
        self.assertEqual(self.ops,[])

    def test_return_b_never_retries_ambiguous_result(self):
        self.trial()
        def fail(*cmd,**kw):
            r=self.transport(*cmd,**kw)
            return reply(stderr='OKAY\nset_active FAILED') if self.ops else r
        self.a.tools.call.side_effect=fail
        with self.assertRaises(H.HostError):self.run_action('return-b')
        self.assertEqual(len(self.ops),1)

    def test_bulk_window_only_for_userdata(self):
        self.run_action()
        self.assertEqual(self.ops,[(('erase','userdata'),{'timeout':60}),
                                   (('-S','128M','flash','userdata','/rootfs.img'),{'timeout':3600}),
                                   (('flash','boot_b','/boot.img'),{'timeout':60}),
                                   (('set_active','b'),{'timeout':60})])

    def test_every_persistent_action_stops_for_unfinished_ota(self):
        for action in ('install','restore','stage-probe','usb','probe'):
            self.vars['snapshot-update-status']='snapshotted'
            with self.subTest(action=action),self.assertRaisesRegex(ValueError,'OTA'):
                self.run_action(action)
            self.ask.assert_not_called()
            self.assertEqual(self.ops,[])

    def test_abort_no_retry_no_fallback(self):
        def fail(*cmd,**kw):
            r=self.transport(*cmd,**kw)
            return reply(stderr='FAILED (remote: Transfer aborted)',code=1) if cmd[3:7]==('-S','128M','flash','userdata') else r
        self.a.tools.call.side_effect=fail
        with self.assertRaises(H.HostError):self.run_action()
        self.assertEqual(len(self.ops),2)
        self.assertEqual(self.ops[-1][0][2:],('flash','userdata','/rootfs.img'))

    def test_wrong_device_or_slot_never_mutates(self):
        self.vars['product']='NEITHER'
        with self.assertRaises(ValueError):self.run_action()
        self.assertEqual(self.ops,[])

    def test_missing_getvar_overrides_cannot_authorize_write(self):
        for key in ('product','is-userspace','unlocked'):
            with self.subTest(key=key):
                def refused(*cmd,**kw):
                    if cmd[3:]==('getvar',key):
                        return reply(stderr='FAILED (remote: GetVar Variable not found)',code=1)
                    return self.transport(*cmd,**kw)
                self.a.tools.call.side_effect=refused
                self.a.bootloader_seen=True
                with self.assertRaises(H.HostError): self.run_action()
                self.assertEqual(self.ops,[])

    def test_empty_success_is_never_an_acknowledgement(self):
        def empty(*cmd,**kw):
            r=self.transport(*cmd,**kw)
            return reply(stderr='Finished. Total time: 0.000s') if cmd[3:5]==('erase','userdata') else r
        self.a.tools.call.side_effect=empty
        with self.assertRaisesRegex(H.HostError,'OKAY'): self.run_action()
        self.assertEqual([x for x,_ in self.ops],[('erase','userdata')])

    def test_transport_swap_aborts_before_next_command(self):
        def swap(*cmd,**kw):
            if self.ops and cmd==('fastboot','devices'):
                return reply('OTHER-PRIVATE-24 fastboot')
            return self.transport(*cmd,**kw)
        self.a.tools.call.side_effect=swap
        with self.assertRaisesRegex(ValueError,'ровно одно'):self.run_action()
        self.assertEqual([x for x,_ in self.ops],[('erase','userdata')])

    def test_restore_keeps_protected_partitions_untouched(self):
        self.run_action('restore')
        self.assertEqual([x[:2] for x,_ in self.ops],[('set_active','a'),('flash','vendor_boot_b'),('flash','dtbo_b'),('flash','boot_b')])


class RetiredBootCli(unittest.TestCase):
    def test_legacy_apply_stops_before_touching_usb(self):
        for action in ('backup','probe','stage-probe','usb','install','restore'):
            with self.subTest(action=action):
                r=subprocess.run([sys.executable,'-B',str(HERE.parents[1]/'boot/phone.py'),
                                  action,'--serial',SERIAL,'--apply'],capture_output=True,timeout=10)
                self.assertEqual(r.returncode,2)
                self.assertIn(b'extras/probe/README.md',r.stderr)
                self.assertNotIn(SERIAL.encode(),r.stdout+r.stderr)


class RamBackup(unittest.TestCase):
    """Use real local manifests and hashes; no executable talks to USB."""
    def setUp(self):
        wd=tempfile.TemporaryDirectory()
        self.addCleanup(wd.cleanup)
        self.temp=Path(wd.name)
        self.backup=self.temp/'backup'
        self.backup.mkdir(mode=0o700)
        q=patch.dict(F.SIZES,{'boot':64,'vendor_boot':32,'dtbo':16},clear=True)
        self.addCleanup(q.stop)
        q.start()
        self.a=args(action='probe',serial=SERIAL,tools=H.Tools(args(host='termux')),
                    apply=True,bulk_timeout=3600,backup_dir=self.backup,
                    images=self.temp,bootloader_seen=False)
        self.vars={'current-slot':'a','product':'spacewar','unlocked':'yes','is-userspace':'no',
                   'slot-count':'2','snapshot-update-status':'none','slot-successful:a':'yes','slot-unbootable:a':'no'}
        self.vars.update({'partition-size:'+n:hex(s) for n,_,s in F.parts()})
        self.ops=[]
        q=patch.object(self.a.tools,'call',side_effect=self.transport)
        self.addCleanup(q.stop)
        q.start()
        # The real local boot-profile validator runs, but this fixture
        # only has header fields and is not an executable boot image.
        data=bytearray(4096)
        data[:8]=b'ANDROID!'
        F.struct.pack_into('<II',data,36,4096,2)
        cmdline=b'spacewar.mode=probe'
        data[64:64+len(cmdline)]=cmdline
        self.img=self.temp/'probe.img'
        self.img.write_bytes(data)
        (self.temp/'SHA256SUMS.boot').write_text(F.digest(self.img)+'  probe.img\n')
        self.reset_backup()

    def reset_backup(self):
        self.m={'device':'spacewar','id':F.digest_bytes(SERIAL.encode()),'android':'a','sha256':{}}
        for name,kind,size in F.parts():
            f=self.backup/(name+'.img')
            if f.is_symlink():f.unlink()
            f.write_bytes(F.MAGIC[kind].ljust(size,b'\0'))
            self.m['sha256'][name]=F.digest(f)
        self.write_manifest()

    def write_manifest(self):
        p=self.backup/'backup.json'
        if p.is_symlink():p.unlink()
        p.write_text(json.dumps(self.m))

    def transport(self,*cmd,**kw):
        if cmd==('fastboot','devices'):return reply(SERIAL+' fastboot')
        self.assertEqual(cmd[:3],('fastboot','-s',SERIAL))
        op=cmd[3:]
        if op[0]=='getvar':return reply(stderr=op[1]+': '+self.vars[op[1]])
        self.ops.append((op,kw))
        return reply(stderr='OKAY')

    def test_complete_backup_allows_only_one_simulated_ram_boot(self):
        out=io.StringIO()
        with patch.object(F,'ask',return_value=True) as confirm, redirect_stdout(out):
            F.main(self.a)
        confirm.assert_called_once_with(self.a,'RAM probe')
        self.assertEqual(self.ops,[(('boot',str(self.img)),{'timeout':60})])
        self.assertNotIn(SERIAL,out.getvalue())

    def test_check_and_probe_refuse_incomplete_or_corrupt_backup(self):
        f=self.backup/'boot_a.img'
        for action in ('check','probe'):
            self.a.action=action
            for case in ('missing','short','hash','header','link','manifest-missing',
                         'manifest-link','manifest-incomplete','manifest-identity'):
                with self.subTest(action=action,case=case):
                    self.reset_backup()
                    if case=='missing':f.unlink()
                    if case=='short':f.write_bytes(F.MAGIC['boot'])
                    if case=='hash':f.write_bytes(F.MAGIC['boot'].ljust(64,b'x'))
                    if case=='header':
                        f.write_bytes(bytes(64))
                        self.m['sha256']['boot_a']=F.digest(f)
                        self.write_manifest()
                    if case=='link':
                        f.unlink()
                        f.symlink_to(self.backup/'boot_b.img')
                    if case=='manifest-missing':(self.backup/'backup.json').unlink()
                    if case=='manifest-link':
                        p=self.backup/'backup.json'
                        p.replace(self.temp/'copy.json')
                        p.symlink_to(self.temp/'copy.json')
                    if case=='manifest-incomplete':
                        del self.m['sha256']['boot_b']
                        self.write_manifest()
                    if case=='manifest-identity':
                        self.m['id']=F.digest_bytes(b'OTHER')
                        self.write_manifest()
                    out=io.StringIO()
                    with patch.object(F,'ask',return_value=True) as confirm, redirect_stdout(out):
                        with self.assertRaises(ValueError) as error:F.main(self.a)
                    confirm.assert_not_called()
                    self.assertEqual(self.ops,[])
                    self.assertNotIn(SERIAL,out.getvalue()+str(error.exception))

    def test_probe_rejects_mismatched_live_slot_or_partition_size(self):
        for key,bad in [('current-slot','b'),('partition-size:vendor_boot_b','0x1')]:
            for after_prompt in (False,True):
                with self.subTest(key=key,after_prompt=after_prompt):
                    old=self.vars[key]
                    if not after_prompt:self.vars[key]=bad
                    def confirm(*_):
                        self.vars[key]=bad
                        return True
                    try:
                        with patch.object(F,'ask',side_effect=confirm) as ask, redirect_stdout(io.StringIO()):
                            with self.assertRaises(ValueError):F.main(self.a)
                        self.assertEqual(ask.call_count,int(after_prompt))
                        self.assertEqual(self.ops,[])
                    finally:self.vars[key]=old

    def test_probe_rejects_unknown_ota_without_showing_raw_output(self):
        def missing(*cmd,**kw):
            if cmd[3:]==('getvar','snapshot-update-status'):
                return reply(stderr='FAILED (remote: GetVar Variable not found) RAW-SERIAL: '+SERIAL,code=1)
            return self.transport(*cmd,**kw)
        out=io.StringIO()
        with patch.object(self.a.tools,'call',side_effect=missing), redirect_stdout(out):
            with self.assertRaises(H.HostError) as error:F.main(self.a)
        self.assertNotIn(SERIAL,out.getvalue()+str(error.exception))
        self.assertEqual(self.ops,[])

    def test_probe_rejects_ota_or_bad_slot_before_and_after_confirmation(self):
        rows=[('slot-count','1'),('snapshot-update-status','merging'),
              ('snapshot-update-status','unknown'),('slot-successful:a','no'),
              ('slot-unbootable:a','yes')]
        for key,bad in rows:
            for after_prompt in (False,True):
                with self.subTest(key=key,after_prompt=after_prompt):
                    old=self.vars[key]
                    if not after_prompt:self.vars[key]=bad
                    def confirm(*_):
                        self.vars[key]=bad
                        return True
                    try:
                        with patch.object(F,'ask',side_effect=confirm) as ask, redirect_stdout(io.StringIO()):
                            with self.assertRaises(ValueError):F.main(self.a)
                        self.assertEqual(ask.call_count,int(after_prompt))
                        self.assertEqual(self.ops,[])
                    finally:self.vars[key]=old

    def test_probe_rechecks_backup_after_confirmation(self):
        def confirm(*_):
            (self.backup/'dtbo_b.img').unlink()
            return True
        with patch.object(F,'ask',side_effect=confirm), redirect_stdout(io.StringIO()):
            with self.assertRaises(ValueError):F.main(self.a)
        self.assertEqual(self.ops,[])


if __name__=='__main__':unittest.main()

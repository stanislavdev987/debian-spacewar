#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Сухие испытания, adb/fastboot не запускаются даже при ошибке."""
import contextlib, io, unittest, tempfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import phone as p

class Guards(unittest.TestCase):
    def setUp(self):
        for name in ['execute','manifest','checked_image','checked_root','ask','stage_receipt']:
            q=patch.object(p,name)
            self.addCleanup(q.stop)
            setattr(self,name,q.start())
        x=patch.object(p.subprocess,'run',side_effect=AssertionError('Запуск внешнего процесса запрещён'))
        self.addCleanup(x.stop)
        x.start()
        self.manifest.return_value='a'
        self.checked_image.return_value='boot.img'
        self.checked_root.return_value='root.img'
        self.ask.return_value=True
        self.stage_receipt.return_value={}
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp=Path(d.name)
        (self.tmp/'stage.json').write_text('{}')
        self.a=SimpleNamespace(serial='TEST1234',action='install',images=Path('.'),backup_dir=self.tmp,bootloader_seen=False)
        self.vars={'current-slot':'b','product':'spacewar','unlocked':'yes','is-userspace':'no',
                   'partition-size:userdata':hex(200<<30)}
        for name,_,size in p.parts():self.vars['partition-size:'+name]=hex(size)
        self.events=[]
        self.execute.side_effect=self.transport
    def transport(self,*args,**kwargs):
        if args==('fastboot','devices'):return 'TEST1234 fastboot'
        self.assertEqual(args[:3],('fastboot','-s','TEST1234'))
        cmd=args[3:]
        if cmd[0]=='getvar':
            key=cmd[1]
            return key+': '+self.vars[key]
        self.events.append(cmd)
        if cmd[0]=='set_active':self.vars['current-slot']=cmd[1]
        return 'OK'
    def check(self,act=None):
        if act:self.a.action=act
        with contextlib.redirect_stdout(io.StringIO()):
            p.main(self.a)
    def test_bad_slot(self):
        self.vars['current-slot']='a'
        with self.assertRaises(ValueError):self.check()
        self.assertFalse(self.events)
    def test_bad_vars(self):
        self.a.bootloader_seen=True
        for key,bad in [('product','different'),('unlocked','no'),('is-userspace','yes'),('current-slot','x'),('partition-size:boot_a','0x0')]:
            with patch.dict(self.vars,{key:bad}):
                with self.assertRaises(ValueError):self.check()
                self.assertFalse(self.events)
    def test_dry(self):
        self.ask.return_value=False
        for act in ['install','restore','usb','probe','check']:
            self.check(act)
            self.assertFalse(self.events)
    def test_short_data(self):
        self.checked_root.side_effect=ValueError('Ошибка образа')
        with self.assertRaises(ValueError):self.check()
        self.assertFalse(self.events)
    def test_ram(self):
        self.check('probe')
        self.assertEqual(self.events,[('boot','boot.img')])
    def test_windows(self):
        self.check()
        self.assertEqual(self.events,[('erase','userdata'),('-S','128M','flash','userdata','root.img'),('flash','boot_b','boot.img'),('set_active','b')])
    def test_no_receipt(self):
        (self.tmp/'stage.json').unlink()
        with self.assertRaises(ValueError):self.check()
        self.assertFalse(self.events)
    def test_stage(self):
        (self.tmp/'stage.json').unlink()
        self.vars['current-slot']='a'
        self.check('stage-probe')
        self.assertEqual(self.events,[('flash','boot_b','boot.img'),('erase','dtbo_b'),('erase','vendor_boot_b'),('set_active','b')])
    def test_restore(self):
        self.check('restore')
        self.assertEqual([x[:2] for x in self.events],[('set_active','a'),('flash','vendor_boot_b'),('flash','dtbo_b'),('flash','boot_b')])
    def test_reject_usb_switch(self):
        self.execute.side_effect=lambda *x,**kw:'one fastboot\ntwo fastboot'
        with self.assertRaises(ValueError):self.check()
        self.assertFalse(self.events)
    def test_abort(self):
        def fail(*args,**kw):
            s=self.transport(*args,**kw)
            if args[3:5]==('erase','userdata'):raise RuntimeError('no connection')
            return s
        self.execute.side_effect=fail
        with self.assertRaises(RuntimeError):self.check()
        self.assertEqual(self.events,[('erase','userdata')])

if __name__=='__main__':unittest.main()

#!/usr/bin/env python3
"""Actual generation ledger with synthetic loginctl facts. No display/device."""
import dataclasses,os,tempfile,unittest
from pathlib import Path
import accept_guard as guard,accept_runtime as runtime,generation as g
import test_generation as t

class Acceptance(unittest.TestCase):
    def setUp(self):
        self.fixture=t.Cases('test_healthy_matching_real_receipts_only')
        self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
    def candidate(self):
        x=self.fixture
        with g.Selector(x.fd,t.VOL,t.A,t.ABI) as sel:
            sel.arm(x.a,x.b)
            token,fd=sel.choose(t.BOOT[0]);os.close(fd);return token
    def encoded(self,ticket):
        return g.canonical(dict(format='spacewar-generation-click-v1',volume=t.VOL,authority=t.A,abi=t.ABI,
                                **dataclasses.asdict(ticket)))
    def complete(self,obj,boot,excluded=None):
        def layout(name,uuid,k):
            if excluded=='layout' or (name,uuid,k)!=(t.C,t.VOL,t.ABI):raise ValueError('Wrong physical mount')
        def session(uid):
            if uid!=1000 or excluded=='session':raise ValueError('Wrong local active user')
        guard.complete(obj,1000,boot,self.fixture.fd,check_layout=layout,check_desktop=session)
    def test_explicit_click_only_and_durable_persistence(self):
        tok=self.candidate()
        x=self.fixture
        for boot,excluded in ((t.BOOT[1],None),(t.BOOT[0],'layout'),(t.BOOT[0],'session')):
            with self.assertRaises(ValueError):self.complete(self.encoded(tok),boot,excluded)
        with g.Selector(x.fd,t.VOL,t.A,t.ABI) as sel,sel.layout() as (d,_,__):
            self.assertTrue(sel.pair(d)['pending'])
        self.complete(self.encoded(tok),t.BOOT[0])
        with g.Selector(x.fd,t.VOL,t.A,t.ABI) as sel,sel.layout() as (d,_,__):
            self.assertFalse(sel.pair(d)['pending'])
            for boot in t.BOOT[1:]:
                chosen,fd=sel.choose(boot);os.close(fd)
                self.assertEqual(chosen.generation,t.C)
            with self.assertRaises(ValueError):self.complete(self.encoded(tok),t.BOOT[0])
        self.assertEqual((x.home/'person.txt').read_bytes(),b'untouched')
    def test_logind_all_required_for_graphical_choice(self):
        v=dict(Active='yes',State='active',Remote='no',Type='wayland',Class='user',Seat='seat0',User='1000',Desktop='GNOME')
        read=lambda _: '\n'.join(k+'='+i for k,i in v.items())
        guard.desktop_sessions(1000,'8 1000 fixture',read,lambda u: u==1000,lambda u:u==1000)
        for k,bad in (('Class','greeter'),('Remote','yes'),('State','closing'),('Seat','seat7'),
                      ('Type','x11'),('User','1001'),('Desktop','shell')):
            prev=v[k];v[k]=bad
            with self.subTest(k=k),self.assertRaises(ValueError):
                guard.desktop_sessions(1000,'8 1000 fixture',read,lambda u: u==1000,lambda u:u==1000)
            v[k]=prev
        for listing,valid_socket in (('8 1000 fixture\n9 1000 other',True),('8 1000 fixture',False)):
            with self.assertRaises(ValueError):
                guard.desktop_sessions(1000,listing,read,lambda u:valid_socket,lambda u:u==1000)
        v['Desktop']='' # stock Debian 13 logind live QA
        guard.desktop_sessions(1000,'8 1000 fixture',read,lambda _:True,lambda _:True)
        with self.assertRaises(ValueError):
            guard.desktop_sessions(1000,'8 1000 fixture',read,lambda _:True,lambda _:False)
    @unittest.skipUnless(os.geteuid()==0,'Desktop candidate must have root-owned files')
    def test_candidate_launchers_are_readable_but_local(self):
        view=self.fixture.roots/t.C
        other=self.fixture.roots/t.F
        runtime.install_desktop(view)
        runtime.install_desktop(view)
        files=[view/'etc/xdg/autostart/spacewar-keep-generation.desktop',
               view/'usr/local/share/applications/spacewar-keep-generation.desktop']
        for f in files:
            text=f.read_text()
            self.assertIn('Оставить эту версию Debian',text)
            self.assertEqual(f.stat().st_mode&0o777,0o644)
            self.assertFalse((other/f.relative_to(view)).exists())
        self.assertFalse((self.fixture.p/'etc/xdg/autostart/spacewar-keep-generation.desktop').exists())
        files[0].write_text('local customized launcher')
        with self.assertRaises(ValueError):runtime.install_desktop(view)
if __name__=='__main__':unittest.main()

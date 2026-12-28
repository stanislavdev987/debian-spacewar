#!/usr/bin/env python3
"""Без доступа к реальным устройствам, SIM и сетям."""
from pathlib import Path
import tempfile, subprocess, re, os, shutil, runpy, unittest, hashlib
HERE=Path(__file__).resolve().parent
FW=runpy.run_path(HERE/'local-firmware.py')
CHOOSE=runpy.run_path(HERE/'files/usr/lib/spacewar/uim')['choose']
CARD="""Slot [{n}]:
 Card state: 'present'
 Application [1]:
  Application type:  'usim (2)'
  Application state: 'ready'
  Application ID:
    A0:00:00:00:87:10:02
  Personalization state: 'ready'
"""
EMPTY="Primary GW:   session doesn't exist\n"
def held(tray, state='ready'):
    """Primary GW на лотке tray, приложение в состоянии state."""
    return (f"Primary GW:   slot '{tray}', application '1'\n"
            "Secondary GW: session doesn't exist\n" +
            CARD.format(n=tray).replace("Application state: 'ready'", f"Application state: '{state}'"))

class Modem:
    """Имитация qmicli: одна карта или две, detected до смены питания лотка."""
    def __init__(self, tray=2, state='detected', revived='ready', assigns=True, two=False, extra=''):
        self.tray, self.state, self.revived = tray, state, revived
        self.assigns, self.two, self.extra = assigns, two, extra
        self.primary = True
        self.sec = 0
        self.log = []
        self.fail = {}
    def clock(self):
        return self.sec
    def wait(self, t):
        self.sec += t
    def slots(self):
        return ''.join(f'  Physical slot {n}:\n     Card status: {"present" if self.two or n==self.tray else "absent"}\n'
                       f'     Slot status: active\n    Logical slot: {n}\n' for n in (1,2))
    def status(self):
        text = held(self.tray, self.state) + self.extra
        if not self.primary:
            text = text.replace(f"slot '{self.tray}', application '1'", "session doesn't exist", 1)
            text = text.replace("Primary GW:   session doesn't exist", "Primary GW:   session doesn't exist", 1)
        return text
    def __call__(self, op, timeout):
        if op == UIM['STATUS']:
            return self.status()
        if op == UIM['SLOTS']:
            return self.slots()
        self.log.append((self.sec, op))
        if self.fail.get(op.split('=')[0]):
            self.fail[op.split('=')[0]] -= 1
            return None
        if 'power-off' in op:
            self.state = 'unknown'
        elif 'power-on' in op:
            self.state, self.primary = self.revived, self.assigns
        elif 'activate=yes' in op:
            self.primary = True
        return ''
    def select(self, slot='auto', idle=lambda: True):
        return UIM['select'](slot, self, self.clock, self.wait, idle)
    def ops(self):
        return [op.split(',')[0] for _, op in self.log]

class Hardware(unittest.TestCase):
    def test_select(self):
        self.assertEqual(CHOOSE(EMPTY+CARD.format(n=2)),('2','A0000000871002'))
    def test_ambiguity(self):
        cards=CARD.format(n=2)+CARD.format(n=1)
        self.assertIsNone(CHOOSE(EMPTY+cards))
        self.assertEqual(CHOOSE(EMPTY+cards,'1'),('1','A0000000871002'))
    def test_preserve(self):
        self.assertIsNone(CHOOSE("Primary GW:   slot '1', application '1'\n"+CARD.format(n=1)))
    def test_missing(self):
        self.assertIsNone(CHOOSE(EMPTY+CARD.format(n=1).replace('present','absent')))
        self.assertIsNone(CHOOSE(EMPTY+CARD.format(n=2).replace('A0','AH')))
    def test_install(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d)/'tree'
            r.mkdir()
            for _ in range(2):
                subprocess.run(['bash',HERE/'install.sh','tree'],cwd=d,check=True)
            u=r/'usr/share/alsa/ucm2'
            card=u/'conf.d/sm8250/NP1.conf'
            self.assertTrue(card.exists())
            self.assertIn('PlaybackChannels 2',(u/'Nothing/spacewar/HiFi.conf').read_text())
            self.assertIn('TX DEC0 MUX',(u/'Nothing/spacewar/HiFi.conf').read_text())
            self.assertEqual(os.readlink(r/'etc/systemd/system/qrtr-ns.service'),'/dev/null')
            self.assertEqual(os.readlink(r/'etc/systemd/system/hexagonrpcd.service'),'/dev/null')
            conf=(r/'usr/lib/systemd/system/hexagonrpcd.service.d/spacewar.conf').read_text().splitlines()
            self.assertIn('Environment=hexagonrpcd_fw_dir=/usr/share/qcom/sm7325/Nothing/spacewar',conf)
            self.assertIn('ConditionPathIsDirectory=/usr/share/qcom/sm7325/Nothing/spacewar/sensors',conf)
            self.assertIn('rmtfs -r -P -s',(r/'usr/lib/systemd/system/rmtfs.service.d/spacewar.conf').read_text())
            self.assertFalse(any(p.suffix in ['.mbn','.fw','.bin','.tlv','.acdb'] for p in r.rglob('*')))
            self.assertTrue((r/'etc/systemd/system/ModemManager.service.wants/spacewar-uim.service').is_symlink())
            self.assertTrue((r/'etc/systemd/system/multi-user.target.wants/spacewar-sim-hotswap.service').is_symlink())
            for p in (r/'usr/lib/spacewar').iterdir():
                self.assertTrue(os.access(p,os.X_OK))
    def test_fw_lock(self):
        rows=[l.split(' ',2) for l in (HERE/'firmware-tree.lock').read_text().splitlines()]
        self.assertEqual(len({n for _,_,n in rows}),877)
        self.assertEqual(sum(int(s) for _,s,_ in rows),209817486)
        for gid,_,name in rows:
            self.assertRegex(gid,'^[0-9a-f]{40}$')
            self.assertFalse('..' in Path(name).parts or Path(name).is_absolute())
        self.assertEqual([x for x in rows if x[2].endswith('focaltech_ts_novatek.bin')][0][0],
                         '168c42affc846bd7e508836368aad6f653822e9f')
    def test_missing_fw(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                FW['from_owner'](Path(d),Path(d))
            with self.assertRaises(ValueError):
                FW['from_debs'](Path(d),Path(d))
            self.assertFalse(list(Path(d).iterdir()))
    def test_fw_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d)/'root'; r.mkdir()
            (r/'usr').symlink_to(Path(d))
            with self.assertRaises(ValueError):
                FW['output'](r,'usr/bad',b'x')
            self.assertFalse((Path(d)/'bad').exists())
    def test_files(self):
        services=list((HERE/'files/usr/lib/systemd/system').glob('*.service'))
        for service in services:
            text=service.read_text()
            command=re.search(r'^ExecStart=(.+)$',text,re.M)[1].split()[0]
            self.assertTrue((HERE/'files'/command.lstrip('/')).is_file())
            self.assertIn('nothing,spacewar',text)
        for p in [HERE/'install.sh',HERE/'files/usr/lib/spacewar/bluetooth',HERE/'files/usr/lib/spacewar/late-dsp',HERE/'files/usr/sbin/spacewar-check-hw']:
            subprocess.run(['bash','-n',p],check=True)
        if shutil.which('udevadm') and int(subprocess.check_output(['udevadm','--version']).strip().split(b'.')[0])>=254:
            subprocess.run(['udevadm','verify',*(HERE/'files/usr/lib/udev/rules.d').glob('*.rules')],check=True)

UIM=runpy.run_path(HERE/'files/usr/lib/spacewar/uim')
SWAP=runpy.run_path(HERE/'files/usr/lib/spacewar/sim-hotswap')
AUDIO=runpy.run_path(HERE/'files/usr/lib/spacewar/audio-reprobe')
class Runtime(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.r=Path(d.name)
    def write(self,path,value):
        f=self.r/path
        f.parent.mkdir(parents=True,exist_ok=True)
        f.write_bytes(value if isinstance(value,bytes) else value.encode())
        return f
    def qmi(self,replies,success=True,timeout=False):
        calls=[]
        sec=[0]
        def wait(t):
            sec[0]+=t
        def ask(op,t):
            calls.append(op)
            if timeout:
                wait(t)
                return None
            return next(answers)
        answers=iter(replies)
        if success:
            msg=UIM['select']('auto',ask,lambda:sec[0],wait)
            self.assertNotIn('A000',msg)
        else:
            with self.assertRaises(RuntimeError):
                UIM['select']('auto',ask,lambda:sec[0],wait)
        self.assertLessEqual(sec[0],38)
        return [s for s in calls if s not in (UIM['STATUS'],UIM['SLOTS'])]
    def test_no_atr_empty_slot(self):
        c=EMPTY+"Slot [1]:\n\tCard state: 'error: no-atr-received (3)'\n"+CARD.format(n=2)
        slots=''.join(f'  Physical slot {n}:\n     Card status: {state}\n'
                      f'     Slot status: active\n    Logical slot: {n}\n'
                      for n,state in [(1,'absent'),(2,'present')])
        ok=held(2)
        self.assertIsNone(CHOOSE(c))
        self.assertEqual(len(self.qmi([c,slots,c,slots,None,ok,ok])),1)
        for bad in (None,slots*2,slots.replace('absent','present'),slots.replace('active','inactive'),
                    slots.replace('Logical slot: 2','Logical slot: 1'),slots.replace('present','absent')):
            self.assertEqual(self.qmi([c,slots,c,bad]*3),[])
        self.assertIsNone(CHOOSE(c.replace('no-atr-received','power-down'),physical=slots))
    def test_confirm_usim(self):
        c=EMPTY+CARD.format(n=2)
        ok=held(2)
        changes=self.qmi([c,c,None,ok,ok])
        self.assertEqual(len(changes),1)
        self.assertTrue(changes[0].endswith('slot=2,aid=A0000000871002'))
        self.assertEqual(self.qmi([ok]),[])
    def test_dds_only_for_single_primary(self):
        from unittest.mock import Mock, patch
        status="Primary GW: slot '2', application '1'\nSecondary GW: session doesn't exist\n"
        slots=''.join(f'  Physical slot {n}:\n     Card status: {state}\n'
                      f'     Slot status: active\n    Logical slot: {n}\n'
                      for n,state in [(1,'absent'),(2,'present')])
        get,change=UIM['GET_DDS'],UIM['SWITCH_DDS']
        with patch('subprocess.check_output',return_value='42 1 0 0 75 DSD'),patch('time.sleep'):
            for readings,dds,commands in [
                    ([status,slots]*2,[2,None,1],[get,change,get]),
                    ([status,slots],[1],[get]),
                    ([status,slots,status,slots.replace('absent','present')],[2],[get]),
                    ([status,slots.replace('absent','present')],[],[]),
                    ([status.replace("session doesn't exist","slot '1', application '1'")],[],[])]:
                query=Mock(side_effect=dds)
                UIM['align_data']('auto',Mock(side_effect=readings),query)
                self.assertEqual([args.args for args in query.call_args_list],[(75,m) for m in commands])
            # Карта в первом лотке: данные тоже на подписку Primary GW.
            first="Primary GW: slot '1', application '1'\nSecondary GW: session doesn't exist\n"
            tray1=slots.replace('absent','x').replace('present','absent').replace('x','present')
            for preferred,expected in [('auto',[get,change,get]),('1',[get,change,get]),('2',[])]:
                query=Mock(side_effect=[2,None,1])
                UIM['align_data'](preferred,Mock(side_effect=[first,tray1]*2),query)
                self.assertEqual([args.args[1] for args in query.call_args_list],expected)
            query=Mock()
            UIM['align_data']('auto',Mock(side_effect=[first,slots]),query)
            query.assert_not_called()                  # Primary GW не на том лотке, где карта
            query=Mock(side_effect=[2,None,2])
            with self.assertRaises(RuntimeError):
                UIM['align_data']('auto',Mock(side_effect=[status,slots]*2),query)
            self.assertEqual(query.call_count,3)
    def test_dds_wire(self):
        from unittest.mock import patch
        import struct,socket
        with patch.object(socket,'AF_QIPCRTR',42,create=True),patch('socket.socket') as factory:
            sock=factory.return_value.__enter__.return_value
            for extra in (b'',struct.pack('<BHI',17,4,0)):
                body=struct.pack('<BHIBHI',2,4,0,16,4,2)+extra
                reply=struct.pack('<BHHH',2,1,0x4f,len(body))+body
                sock.recvfrom.return_value=(reply,(0,75))
                self.assertEqual(UIM['dsd'](75,UIM['GET_DDS']),2)
                sock.recvfrom.return_value=(reply,(0,76))
                with self.assertRaises(ValueError):
                    UIM['dsd'](75,UIM['GET_DDS'])
    def test_no_retry_after_ambiguous_activation(self):
        c=EMPTY+CARD.format(n=1)
        self.assertEqual(len(self.qmi([c,c,None,None],False)),1)
        self.assertEqual(len(self.qmi([c,c,'success',EMPTY],False)),1)
        self.assertEqual(self.qmi([],False,True),[])
    def test_no_sim_and_unstable(self):
        n=EMPTY+"Slot [1]:\n\tCard state: 'absent'\n"
        a,b=[EMPTY+CARD.format(n=i) for i in [1,2]]
        self.assertEqual(self.qmi([n]*6),[])
        self.assertEqual(self.qmi([a,b,a,b,n,n]),[])
        for card in [a+a, a+CARD.format(n=2).split('Application')[0],
                     a.replace('A0:00','AA:0'),a+EMPTY,a.replace('Card state','Card status')]:
            self.assertIsNone(CHOOSE(card))
    def dsp(self,name='adsp',state='running'):
        d='sys/class/remoteproc/remoteproc-'+name+'/'
        fw='qcom/sm7325/nothing/spacewar/'+name+'.mbn'
        self.write(d+'firmware',fw+'\n')
        self.write('usr/lib/firmware/'+fw,'fixture')
        return self.write(d+'state',state+'\n')
    def platform(self):
        self.dsp()
        self.write('proc/device-tree/compatible',b'nothing,spacewar\0qcom,sm7325\0')
        p='sys/bus/platform/'
        c=p+'devices/3370000.codec/'
        self.write(c+'of_node/compatible',b'qcom,sc7280-lpass-va-macro\0')
        self.write(c+'driver_override','(null)\n')
        (self.r/p/'drivers/va_macro').mkdir(parents=True,exist_ok=True)
        return self.write(p+'drivers_probe',''),self.r/c
    def test_audio_success_and_repeat(self):
        probe,_=self.platform()
        def tick(t):
            if probe.read_text():
                self.write('proc/asound/card2/id','NP1\n')
        AUDIO['run'](self.r,tick)
        self.assertEqual(probe.read_text(),'3370000.codec\n')
        probe.write_text('')
        AUDIO['run'](self.r,lambda _:self.fail('Карта уже обнаружена'))
        self.assertFalse(probe.read_text())
    def test_voice(self):
        voice=runpy.run_path(HERE/'files/usr/lib/spacewar/voice')
        self.write('pcm0p/info','id: MultiMedia1 (*)\n')
        for n in (6,3):
            for side in 'pc':
                self.write(f'pcm{n}{side}/info','id: CS-Voice (*)\n')
            if n==6:
                self.assertEqual(voice['device'](self.r),'hw:NP1,6')
        with self.assertRaises(RuntimeError):
            voice['device'](self.r)

    def test_voice_dbus(self):
        from unittest.mock import Mock, patch
        voice = runpy.run_path(HERE/'files/usr/lib/spacewar/voice')
        gio, glib, alsa = Mock(), Mock(), Mock()
        glib.Error = RuntimeError
        alsa.ALSAAudioError = OSError
        manager = gio.DBusObjectManagerClient.new_for_bus_sync.return_value
        manager.get_interface.return_value = None  # Calls are exported separately.
        signals = {}
        manager.connect.side_effect = lambda name, cb: signals.update({name: cb})
        modem = Mock()
        manager.get_objects.return_value = [modem]
        props = {'Plugin': 'other', 'Calls': ['/call1']}
        modem.get_interface.return_value.get_cached_property.side_effect = (
            lambda key: Mock(unpack=lambda: props[key]))
        states = {'/call1': 3, '/call2': 1}
        callbacks = {}
        def proxy(bus, flags, info, name, path, iface, cancellable):
            self.assertEqual(iface, voice['MM']+'.Call')
            if path not in states:
                raise glib.Error('Call not exported yet')
            obj = Mock()
            obj.get_cached_property.side_effect = lambda key: Mock(unpack=lambda: states[path])
            obj.connect.side_effect = lambda event, cb: callbacks.update({path: cb})
            return obj
        gio.DBusProxy.new_sync.side_effect = proxy
        first, capture, playback = Mock(), Mock(), Mock()
        alsa.PCM.side_effect = [first, OSError('busy'), capture, playback]
        with patch.dict('sys.modules', {'alsaaudio': alsa, 'gi.repository': Mock(Gio=gio, GLib=glib)}), \
             patch.dict(voice['main'].__globals__, device=lambda: 'hw:NP1,6'):
            voice['main']()
            self.assertFalse(callbacks)
            update = signals['interface-proxy-properties-changed']
            props['Plugin'] = 'qcom-soc'
            update()
            self.assertIn('/call1', callbacks)
            alsa.PCM.assert_not_called()  # звонит, ответа ещё нет
            states['/call1'] = 4
            callbacks['/call1']()
            first.close.assert_called_once()
            update()
            glib.timeout_add.assert_called_once()
            glib.timeout_add.call_args.args[1]()
            self.assertEqual(alsa.PCM.call_count, 4)
            for opened in alsa.PCM.call_args_list:
                self.assertEqual(opened.kwargs['periodsize'], 1024)
                self.assertEqual(opened.kwargs['device'], 'hw:NP1,6')
            props['Calls'].append('/call2')
            update()
            states['/call1'] = 5
            callbacks['/call1']()
            states['/call2'] = 2
            callbacks['/call2']()
            capture.close.assert_not_called()
            states['/call2'] = 7
            callbacks['/call2']()
            capture.close.assert_called_once()
            playback.close.assert_called_once()
            alsa.PCM.side_effect = OSError('busy')
            states['/call1'] = 4
            callbacks['/call1']()
            manager.get_objects.return_value = []
            signals['object-removed']()
            glib.source_remove.assert_called_once_with(glib.timeout_add.return_value)
            self.assertEqual(alsa.PCM.call_count, 5)

            manager.get_objects.return_value = [modem]
            props['Calls'] = ['/call3']
            update()
            self.assertNotIn('/call3', callbacks)
            states['/call3'] = 6  # ожидающий звонок
            glib.timeout_add.call_args.args[1]()
            self.assertIn('/call3', callbacks)
            self.assertEqual(alsa.PCM.call_count, 5)

    def hotswap(self,**kw):
        """Watch на поддельном qmicli: qmi — ответы, modem — (State, есть звонок)."""
        self.qmi_text={UIM['STATUS']:EMPTY+CARD.format(n=2),UIM['SLOTS']:self.slots('absent','present')}
        self.modem=(8,False)
        self.attempts=0
        self.reads=0
        self.now=0
        def request(op,_):
            self.reads+=1
            return self.qmi_text[op]
        def action():
            self.attempts+=1
        state=lambda: self.modem if len(self.modem)==3 else (*self.modem,False)
        return SWAP['Watch'](UIM,state,kw.pop('action',action),request=request,**kw)
    @staticmethod
    def slots(*states):
        return ''.join(f'  Physical slot {n}:\n     Card status: {s}\n'
                       f'     Slot status: active\n    Logical slot: {n}\n' for n,s in enumerate(states,1))
    def polls(self,watch,count):
        for _ in range(count):
            self.now+=SWAP['POLL']
            watch.poll(self.now)
        return self.attempts
    def test_hotswap_once(self):
        w=self.hotswap()
        self.polls(w,3)
        self.assertEqual(self.reads,0)                 # исправный модем не опрашиваем
        self.modem=(-1,False)
        self.assertEqual(self.polls(w,1),0)            # одного чтения мало
        self.assertEqual(self.polls(w,1),1)
        self.assertEqual(self.polls(w,200),1)          # остался failed: повторов нет
        # Кратко ожил и снова упал: это не новая замена.
        self.modem=(8,False); self.polls(w,3)
        self.modem=(-1,False)
        self.assertEqual(self.polls(w,200),1)
        # Карту вынули и вставили: новая замена, снова одна попытка.
        self.qmi_text[UIM['SLOTS']]=self.slots('absent','absent')
        self.polls(w,2)
        self.qmi_text[UIM['SLOTS']]=self.slots('absent','present')
        self.assertEqual(self.polls(w,50),2)
        # Быстрая замена после 10 минут исправной работы.
        self.modem=(8,False); self.polls(w,SWAP['STABLE']//SWAP['POLL']+2)
        self.modem=(-1,False)
        self.assertEqual(self.polls(w,50),3)
    def test_hotswap_boot_is_not_a_swap(self):
        w=self.hotswap()
        self.modem=(-1,False)
        self.assertEqual(self.polls(w,50),0)
    def test_hotswap_leaves_alone(self):
        cards=lambda *n: EMPTY+''.join(CARD.format(n=i) for i in n)
        one=self.slots('absent','present')
        for status,slots in [(cards(1,2),self.slots('present','present')),
                             (cards(2),self.slots('present','present')),
                             ("Primary GW:   slot '2', application '1'\n"+CARD.format(n=2),one),
                             (cards(1),one),(cards(2),one.replace('Logical slot: 2','Logical slot: 1')),
                             (cards(2).replace('usim (2)','isim (5)'),one),
                             (None,one),(cards(2),None)]:
            with self.subTest(status=status,slots=slots):
                w=self.hotswap(); self.polls(w,1)
                self.qmi_text.update({UIM['STATUS']:status,UIM['SLOTS']:slots})
                self.modem=(-1,False)
                self.assertEqual(self.polls(w,20),0)
        w=self.hotswap(slot='1'); self.polls(w,1)
        self.modem=(-1,False)
        self.assertEqual(self.polls(w,20),0)
        for modem in [(None,False),(0,False),(2,False)]:
            w=self.hotswap(); self.polls(w,1)
            self.modem=modem
            self.assertEqual(self.polls(w,20),0)
            self.assertEqual(self.reads,0)
    def test_hotswap_call(self):
        w=self.hotswap(); self.polls(w,1)
        self.modem=(-1,True)
        self.assertEqual(self.polls(w,20),0)
        self.assertEqual(self.reads,0)
        self.modem=(-1,False)
        self.assertEqual(self.polls(w,20),1)           # после звонка попытка ещё доступна
        # Звонок начался между чтением SIM и перезапуском.
        w=self.hotswap(); self.polls(w,1)
        self.modem=(-1,False); self.polls(w,1)
        read=w.request
        def ring(op,t):
            if op==UIM['STATUS']:
                self.modem=(-1,True)
            return read(op,t)
        w.request=ring
        self.assertEqual(self.polls(w,5),0)
    def test_hotswap_snapshot(self):
        from unittest.mock import Mock
        value=lambda v: None if v is None else Mock(unpack=lambda:v)
        def manager(modems):
            objects=[]
            for props in modems:
                iface=Mock(get_cached_property=lambda k,p=props: value(p.get(k)))
                objects.append(Mock(get_interface=lambda _,i=iface:i))
            # Как в настоящем ObjectManager: объектов звонков в нём нет.
            return Mock(get_objects=lambda:objects,get_interface=lambda *_: None)
        own={'Plugin':'qcom-soc','State':-1}
        usb={'Plugin':'other','State':8,'Calls':['c']}
        snap=lambda modems,calls={}: SWAP['snapshot'](manager(modems),calls.get)
        self.assertEqual(snap([own]),(-1,False,False))
        self.assertEqual(snap([dict(own,StateFailedReason=2)]),(-1,False,True))
        self.assertEqual(snap([dict(own,StateFailedReason=3)]),(-1,False,False))
        self.assertEqual(snap([]),(None,False,False))
        self.assertEqual(snap([own,own]),(None,False,False))
        for state in (None,0,1,2,3,4,5,6):
            self.assertEqual(snap([own,usb],{'c':state}),(-1,True,False))
        # Завершённый звонок остаётся в списке ModemManager и не должен мешать.
        self.assertEqual(snap([own,usb],{'c':7}),(-1,False,False))
    def test_hotswap_recover(self):
        sequence=[['stop','ModemManager.service'],['restart','spacewar-uim.service'],
                  ['--job-mode=ignore-requirements','start','ModemManager.service']]
        for broken in (None,'stop','restart'):
            calls=[]
            pauses=[]
            def run(cmd,check):
                calls.append(cmd[1:])
                if cmd[1]==broken:
                    raise subprocess.CalledProcessError(1,cmd)
            def pause(t):
                pauses.append((t,len(calls)))
            w=self.hotswap(action=lambda: SWAP['recover'](run,pause)); self.polls(w,1)
            self.modem=(-1,False); self.polls(w,50)
            # При любом сбое ModemManager запускается обратно, второй попытки нет.
            self.assertEqual(calls,[c for c in sequence if broken!='stop' or c[0]!='restart'])
            # qmicli запускается только после паузы за остановкой ModemManager.
            self.assertEqual(pauses,[] if broken=='stop' else [(SWAP['SETTLE'],1)])
    def test_hotswap_fake_qmicli(self):
        self.write('qmicli','#!/bin/sh\nfor op; do :; done\ncat "$(dirname "$0")/$op"\n').chmod(0o755)
        self.write(UIM['STATUS'],EMPTY+CARD.format(n=2))
        self.write(UIM['SLOTS'],self.slots('absent','present'))
        from unittest.mock import patch
        w=self.hotswap(); w.request=UIM['call']; self.polls(w,1)
        self.modem=(-1,False)
        with patch.dict(UIM['call'].__globals__,QMI=(str(self.r/'qmicli'),'--silent','-p')):
            self.assertEqual(self.polls(w,3),1)
    def test_session_is_not_enough(self):
        # Сессия есть, но карта ещё не ready: ждать, питание не трогать.
        m=Modem()
        def wait(t):
            m.sec+=t
            if m.sec>=6:
                m.state='ready'
        m.wait=wait
        self.assertEqual(m.select(),'USIM: ready в слоте 2')
        self.assertEqual((m.sec,m.log),(6,[]))
    def test_power_cycle_each_tray(self):
        for tray in (1,2):
            with self.subTest(tray=tray):
                m=Modem(tray)
                self.assertEqual(m.select(),f'USIM: ready в слоте {tray}')
                self.assertEqual(m.ops(),[f'--uim-sim-power-off={tray}',f'--uim-sim-power-on={tray}'])
                self.assertEqual([t for t,_ in m.log],[10,18])   # 10 с в detected, 8 с без питания
    def test_power_cycle_only_once(self):
        m=Modem(revived='detected')
        with self.assertRaisesRegex(RuntimeError,'после перезапуска'):
            m.select()
        self.assertEqual(m.ops(),['--uim-sim-power-off=2','--uim-sim-power-on=2'])
        self.assertLessEqual(m.sec,18+UIM['READY_WAIT'])
    def test_power_cycle_without_own_session(self):
        # Модем не назначил Primary GW сам: одна активация, не раньше чем через 5 с.
        m=Modem(assigns=False)
        self.assertEqual(m.select(),'USIM: ready в слоте 2')
        self.assertEqual(m.ops()[2:],['--uim-change-provisioning-session=activate=yes'])
        self.assertGreaterEqual(m.log[2][0]-m.log[1][0],5)
    def test_power_cycle_without_session_before(self):
        m=Modem()
        m.primary=False
        self.assertEqual(m.select(),'USIM: ready в слоте 2')
        self.assertEqual(m.ops(),['--uim-change-provisioning-session=activate=yes',
                                  '--uim-sim-power-off=2','--uim-sim-power-on=2'])
    def test_power_cycle_forbidden(self):
        for state in UIM['LOCKED']:
            with self.subTest(state=state):
                m=Modem(state=state)
                self.assertIn('PIN',m.select())
                self.assertEqual(m.log,[])
        for name,m,idle in [('PIN1 blocked',Modem(extra="  PIN1 state: 'blocked'\n"),True),
                            ('PIN1 не введён',Modem(extra="  PIN1 state: 'enabled-not-verified'\n"),True),
                            ('две карты',Modem(two=True),True),
                            ('ModemManager работает',Modem(),False),
                            ('illegal',Modem(state='illegal'),True)]:
            with self.subTest(name):
                try:
                    m.select(idle=lambda i=idle: i)
                except RuntimeError:
                    pass
                self.assertEqual(m.log,[])
                self.assertLessEqual(m.sec,38)
        m=Modem(tray=2)
        with self.assertRaises(RuntimeError):
            m.select('1')                                  # выбран другой лоток
        self.assertEqual(m.log,[])
    def test_power_on_is_never_skipped(self):
        m=Modem()
        m.fail={'--uim-sim-power-off':1,'--uim-sim-power-on':2}
        self.assertEqual(m.select(),'USIM: ready в слоте 2')
        self.assertEqual(m.ops(),['--uim-sim-power-off=2']+['--uim-sim-power-on=2']*3)
        m=Modem()
        def wait(t):
            if t==UIM['POWER_PAUSE']:
                raise KeyboardInterrupt
            m.sec+=t
        m.wait=wait
        with self.assertRaises(KeyboardInterrupt):
            m.select()
        self.assertEqual(m.ops()[-1],'--uim-sim-power-on=2')
    def test_manager_stopped(self):
        from unittest.mock import patch
        for code,stopped in [(0,False),(3,True)]:
            with patch('subprocess.run',return_value=subprocess.CompletedProcess([],code)):
                self.assertEqual(UIM['manager_stopped'](),stopped)
        with patch('subprocess.run',side_effect=OSError):
            self.assertFalse(UIM['manager_stopped']())
    def test_unit_waits_long_enough(self):
        unit=(HERE/'files/usr/lib/systemd/system/spacewar-uim.service').read_text()
        limit=int(re.search(r'^TimeoutStartSec=(\d+)$',unit,re.M)[1])
        # Худший случай: detected, отказы включения, карта так и не ready, затем DDS.
        m=Modem(revived='detected')
        m.fail={'--uim-sim-power-on':3}
        with self.assertRaises(RuntimeError):
            m.select()
        self.assertGreater(limit,m.sec+3*5+5+18)
    def test_hotswap_sim_missing_after_boot(self):
        for status in (held(2,'detected'),
                       held(2,'detected').replace("slot '2', application '1'","session doesn't exist")):
            w=self.hotswap(); self.qmi_text[UIM['STATUS']]=status
            self.modem=(-1,False,True)
            self.assertEqual(self.polls(w,1),0)          # detected должен продержаться
            self.assertEqual(self.polls(w,1),1)
            self.assertEqual(self.polls(w,200),1)
    def test_hotswap_sim_missing_leaves_alone(self):
        one=self.slots('absent','present')
        for name,status,slots,modem,kw in [
                ('причина другая',held(2,'detected'),one,(-1,False,False),{}),
                ('карта ready',held(2),one,(-1,False,True),{}),
                ('pin',held(2,'pin1-or-upin-pin-required'),one,(-1,False,True),{}),
                ('две карты',held(2,'detected'),self.slots('present','present'),(-1,False,True),{}),
                ('звонок',held(2,'detected'),one,(-1,True,True),{}),
                ('другой лоток выбран',held(2,'detected'),one,(-1,False,True),{'slot':'1'})]:
            with self.subTest(name):
                w=self.hotswap(**kw)
                self.qmi_text.update({UIM['STATUS']:status,UIM['SLOTS']:slots})
                self.modem=modem
                self.assertEqual(self.polls(w,20),0)
    def test_hotswap_swapped_card_detected(self):
        w=self.hotswap(); self.polls(w,1)
        self.qmi_text[UIM['STATUS']]=held(2,'detected')
        self.modem=(-1,False)
        self.assertEqual(self.polls(w,2),1)
    def test_audio_unsafe(self):
        probe,c=self.platform()
        for path,value in [(c/'driver','busy'),(c/'driver_override','other'),
                           (c/'of_node/compatible','unknown'),(self.r/'proc/device-tree/compatible','other'),
                           (self.r/'sys/class/remoteproc/remoteproc-adsp/state','offline')]:
            self.write(path,value)
            with self.assertRaises(RuntimeError):
                AUDIO['run'](self.r,lambda _:None)
            self.assertFalse(probe.read_text())
            path.unlink()
            self.platform()
    def shell(self,script,**env):
        # Исполняется только после замены всех точек доступа на локальные фикстуры.
        src=(HERE/'files/usr/lib/spacewar'/script).read_text()
        for d in ('/sys/','/etc/machine-id','/usr/lib/firmware/'):
            src=src.replace(d,str(self.r)+d)
        return subprocess.run(['bash','-c',src],check=True,capture_output=True,
            env={'PATH':str(self.r)+':/usr/bin:/bin','DIR':str(self.r),**env})
    def test_cdsp_only(self):
        nodes={n:self.dsp(n,'offline') for n in ('cdsp','adsp','modem','wpss')}
        self.shell('late-dsp')
        for n,p in nodes.items():
            self.assertEqual(p.read_text(),'start\n' if n=='cdsp' else 'offline\n')
        self.dsp('cdsp')
        self.shell('late-dsp')
        self.assertEqual(nodes['cdsp'].read_text(),'running\n')
    def test_bt_only_unconfigured_integrated(self):
        self.write('etc/machine-id','12345678'*4+'\n')
        f=self.write('btmgmt',"""#!/bin/bash
[[ -p /dev/stdin ]] && read -r || exit 1
case "$3" in
config) echo "missing options: $OPTIONS ";;
public-addr) printf '%s %s\\n' "$2" "$4" >> "$DIR/issued"
             echo "hci$2 Set Public Address complete, options: $LEFT";;
*) exit 1;;
esac
""")
        f.chmod(0o755)
        base=self.r/'sys/class/bluetooth'
        base.mkdir(parents=True)
        for i,parent in [(0,'usb1/dongle'),(1,'serial/test'),(2,'other')]:
            d='sys/devices/'+parent+'/'
            self.write(d+'of_node/compatible',b'qcom,wcn6750-bt\0' if i!=2 else b'other\0')
            (base/('hci'+str(i))).symlink_to(self.r/d)
        for option in ('','external public-address'):
            self.shell('bluetooth',OPTIONS=option)
            self.assertFalse((self.r/'issued').exists())
        self.shell('bluetooth',OPTIONS='public-address')
        self.assertRegex((self.r/'issued').read_text(),r'^1 02(:[0-9a-f]{2}){5}\n$')
        with self.assertRaises(subprocess.CalledProcessError):
            self.shell('bluetooth',OPTIONS='public-address',LEFT='public-address')
        self.assertEqual(len((self.r/'issued').read_text().splitlines()),2)
    def test_iw_frequencies(self):
        path='sys/class/ieee80211/phy0/device/of_node/compatible'
        self.write(path,b'qcom,wcn6750-wifi\0')
        body=(HERE/'files/usr/sbin/spacewar-check-hw').read_text().split('function bands()',1)[1].split('function hci()',1)[0]
        script='timeout(){ [[ $2 == iw ]] && cat; }\nfunction bands()'+body.replace('/sys/',str(self.r)+'/sys/')+'\nbands'
        for freq,ok in [('5180.0',True),('5180',True),('5955',False),('5180.0 MHz (disabled)',False)]:
            data=f'* 2412.0 MHz [1]\n* {freq} MHz [36]\n'
            self.assertEqual(subprocess.run(['bash','-c',script],input=data,text=True).returncode==0,ok)
    def test_units_and_idle(self):
        units=HERE/'files/usr/lib/systemd/system'
        ims=(units/'81voltd.service.d/spacewar.conf').read_text().splitlines()
        self.assertIn('PrivateNetwork=no',ims)
        self.assertIn('RestrictAddressFamilies=AF_UNIX AF_QIPCRTR',ims)
        for x in ('rmtfs','tqftpserv'):
            cfg=(units/(x+'.service.d')/'spacewar.conf').read_text()
            self.assertIn('StartLimitBurst=5',cfg)
            self.assertIn('StartLimitIntervalSec=infinity',cfg)
        self.assertIn('OnActiveSec=3s',(units/'spacewar-audio-reprobe.timer').read_text())
        rule=(HERE/'files/usr/share/wireplumber/wireplumber.conf.d/51-np1.conf').read_text()
        self.assertEqual(rule.count('session.suspend-timeout-seconds = 5'),2)

    def test_radio_no_sensitive_data(self):
        report=runpy.run_path(HERE/'files/usr/sbin/spacewar-radio-report')
        props={'State':'i 11','Plugin':'s "qcom-soc"','PowerState':'u 3',
               'AccessTechnologies':'u 49152'}
        def call(*args):
            if 'tree' in args:
                return '/org/freedesktop/ModemManager1/Modem/3'
            if args[0]=='iw':
                return 'Power save: on'
            if args[0]=='systemctl':
                return '2'
            self.assertIn('--auto-start=no',args)
            self.assertIn('get-property',args)
            return props[args[-1]]
        self.write('proc/asound/card0/id','NP1')
        self.write('proc/asound/card0/pcm1p/sub0/status','closed')
        self.write('proc/asound/card0/pcm3c/sub0/status','state: RUNNING\nowner_pid: 12345\n')
        phy='sys/class/ieee80211/phy0'
        self.write(phy+'/device/of_node/compatible','qcom,wcn6750-wifi\0')
        self.write(phy+'/device/power/runtime_status','suspended')
        wifi=self.r/'sys/class/net/privateName'
        wifi.mkdir(parents=True)
        (wifi/'phy80211').symlink_to(self.r/phy)
        self.dsp('modem')
        out=report['snapshot'](self.r,call)
        self.assertEqual(out['modem'],dict(state='connected',power='on',reported_lte=True,reported_nr=True))
        self.assertEqual(out['wifi'],[dict(pm={'runtime_status':'suspended'},station_ps=[True])])
        self.assertEqual(out['alsa'],{'playback:closed':1,'capture:RUNNING':1})
        self.assertEqual(out['automatic_restarts']['rmtfs'],2)
        self.assertNotIn('privateName',str(out))
        self.assertNotIn('12345',str(out))
        props.update(State='i -1',StateFailedReason='u 2',AccessTechnologies='u 4294967295')
        self.assertEqual(report['modem'](call),dict(state='failed',power='on',failure='sim-missing'))
        props['Plugin']='s "other"'
        self.assertIsNone(report['modem'](call))
    def test_no_dbus(self):
        report=runpy.run_path(HERE/'files/usr/sbin/spacewar-radio-report')
        out=report['snapshot'](self.r,lambda *args:'')
        self.assertIsNone(out['modem'])
        self.assertEqual(out['wifi'],[])
        self.assertTrue(all(v is None for v in out['automatic_restarts'].values()))

KERNEL=runpy.run_path(HERE/'verify-kernel.py')


class VoiceIntegrity(unittest.TestCase):
    def test_voice_services_and_dai(self):
        apr = '/soc@0/remoteproc@3700000/glink-edge/apr'
        services = {}
        for number, name in enumerate(('q6mvm', 'q6cvs', 'q6cvp'), 9):
            services[f'{apr}/apr-service@{number:x}'] = {
                'compatible': f'qcom,{name}\0'.encode(),
                'reg': number.to_bytes(4, 'big'),
                'qcom,protection-domain': b'avs/audio\0msm/adsp/audio_pd\0',
            }
        link = '/sound/cs-voice-dai-link'
        handle = (123).to_bytes(4, 'big')
        tree = {
            **services,
            apr + '/apr-service@9/dais': {
                'compatible': b'qcom,q6voice-dais\0', 'phandle': handle,
                '#sound-dai-cells': (1).to_bytes(4, 'big'),
            },
            link: {'link-name': b'CS-Voice\0'},
            link + '/cpu': {'sound-dai': handle + bytes(4)},
        }
        check = KERNEL['verify_voice']
        check(tree)
        for path in services:
            with self.subTest(service=path), self.assertRaisesRegex(ValueError, 'ADSP'):
                check({key: node for key, node in tree.items() if key != path})
        for dai in (bytes(8), handle, handle + (1).to_bytes(4, 'big')):
            with self.subTest(dai=dai), self.assertRaisesRegex(ValueError, 'CS_VOICE'):
                check({**tree, link + '/cpu': {'sound-dai': dai}})


class UsbIntegrity(unittest.TestCase):
    def setUp(self):
        dwc,phy,pmic,port,mux=[KERNEL[k] for k in ('USB_DWC3','USB2_PHY','USB_PMIC','USB_C','USB_MUX')]
        self.tree={}
        def node(path,**props):
            parent=''
            for part in path.removeprefix('/').split('/'):
                parent+=('/'+part) if part else ''
                self.tree.setdefault(parent,{})
            self.tree.setdefault('',{})
            self.tree[path].update(props)
        self.cell=lambda n:n.to_bytes(4,'big')
        node(dwc,compatible=b'qcom,sc7280-dwc3\0',phys=self.cell(11),
             **{'dr_mode':b'otg\0','maximum-speed':b'high-speed\0',
                'usb-role-switch':b'','phy-names':b'usb2-phy\0'})
        node(phy,compatible=b'qcom,sc7280-usb-hs-phy\0',phandle=self.cell(11),
             **{'#phy-cells':bytes(4)})
        node(pmic,compatible=b'qcom,sm7325-pmic-glink\0')
        node(port,compatible=b'usb-c-connector\0',reg=bytes(4),
             **{'power-role':b'dual\0','data-role':b'dual\0'})
        node(mux,compatible=b'fcs,fsa4480\0',reg=self.cell(0x42),
             **{'mode-switch':b'','orientation-switch':b''})
        for n,(a,b) in enumerate(KERNEL['USB_EDGES'],20):
            node(a,phandle=self.cell(2*n),**{'remote-endpoint':self.cell(2*n+1)})
            node(b,phandle=self.cell(2*n+1),**{'remote-endpoint':self.cell(2*n)})
        self.config='\n'.join('CONFIG_'+name+'=y' for name in sorted(KERNEL['USB_REQUIRED_Y']))+'\n'

    def test_closed_graph(self):
        KERNEL['verify_usb_device'](self.tree)

    def test_otg_links_must_be_reciprocal(self):
        for a,b in KERNEL['USB_EDGES']:
            for path in (a,b):
                with self.subTest(path=path):
                    changed={n:props.copy() for n,props in self.tree.items()}
                    changed[path]['remote-endpoint']=self.cell(999)
                    with self.assertRaisesRegex(ValueError,'remote-endpoint'):
                        KERNEL['verify_usb_device'](changed)

    def test_reject_disabled_provider_wrong_phy_and_ambiguous_link(self):
        dwc,phy,pmic,mux=[KERNEL[k] for k in ('USB_DWC3','USB2_PHY','USB_PMIC','USB_MUX')]
        for path,key,value in ((mux,'status',b'disabled\0'),(pmic,'status',b'disabled\0'),
                               (dwc,'phys',self.cell(99)),(dwc,'dr_mode',b'peripheral\0'),
                               (mux,'orientation-switch',b'bad')):
            with self.subTest(path=path,key=key):
                changed={n:props.copy() for n,props in self.tree.items()}
                changed[path][key]=value
                with self.assertRaises(ValueError):
                    KERNEL['verify_usb_device'](changed)
        self.tree['/bogus']={'phandle':self.tree[phy]['phandle']}
        with self.assertRaisesRegex(ValueError,'phys'):
            KERNEL['verify_usb_device'](self.tree)

    def test_usb_configuration_and_module_aliases(self):
        check,loaded=KERNEL['verify_usb_config'],KERNEL['verify_usb_module']
        self.assertEqual(check(self.config+'CONFIG_TYPEC_MUX_FSA4480=y\n'),'y')
        self.assertEqual(check(self.config+'CONFIG_TYPEC_MUX_FSA4480=m\n'),'m')
        for bad in (self.config,self.config.replace('CONFIG_USB_ROLE_SWITCH=y','CONFIG_USB_ROLE_SWITCH=m')
                    +'CONFIG_TYPEC_MUX_FSA4480=m\n'):
            with self.assertRaises(ValueError):
                check(bad)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            loaded('y',p,set())  # A future built-in mux has no .ko or module alias.
            rel=KERNEL['FSA_MODULE']
            with self.assertRaisesRegex(ValueError,'fsa4480.ko'):
                loaded('m',p,{rel})
            mod=p/rel
            mod.parent.mkdir(parents=True)
            mod.touch()
            (p/'modules.alias').write_text('alias i2c:fsa4480 fsa4480\n')
            with self.assertRaisesRegex(ValueError,'OF/I²C'):
                loaded('m',p,{rel})
            (p/'modules.alias').write_text(''.join(f'alias {name} fsa4480\n' for name in KERNEL['FSA_ALIASES']))
            with self.assertRaisesRegex(ValueError,'modules.dep'):
                loaded('m',p,set())
            loaded('m',p,{rel})


if __name__=='__main__': unittest.main()

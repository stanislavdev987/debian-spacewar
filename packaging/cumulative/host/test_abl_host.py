#!/usr/bin/python3
"""Rootless Termux host commit E2E with fake USB/ABL and real OpenPGP/Ed25519.

Takes *exact immutable signed legacy #11* public inputs; never opens real USB.
"""
from pathlib import Path
import base64,dataclasses,hashlib,json,os,shlex,shutil,struct,subprocess as sp,sys,tempfile
C=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(C))
import abl_receipt as ar,baseline,carrier,generation as g,rollback_asset

def check(x):
    if not x:raise AssertionError('Fixture precondition')
def writetool(path,b):
    path.write_text(b);path.chmod(0o700)
def root(path):return Path(path).resolve(strict=True)
def exact_old(repo):
    r,=[r for r in baseline.catalog() if r['number']==11]
    p=repo/rollback_asset.package_name(r)
    with p.open('rb') as raw:
        return rollback_asset.get_assets(r,raw.fileno(),(repo/'SHA256SUMS').read_bytes(),
             (repo/'SHA256SUMS.asc').read_bytes(),(C.parent/'apt/archive-key.asc').read_bytes())

def configure(d,old,gpg,gpgv):
    temp=d/'fixture/app';tool=temp/'usr/bin';tool.mkdir(parents=True)
    (temp/'usr/tmp').mkdir();(temp/'home').mkdir(); (d/'kit').mkdir()
    signer=d/'gpg';signer.mkdir(mode=0o700)
    env={'PATH':'/usr/bin:/bin','LC_ALL':'C'}
    def gn(*args,**kw):
        return sp.check_output([gpg,'--no-options','--batch','--homedir',signer,*args],env=env,stderr=sp.DEVNULL,**kw)
    gn('--gen-key',input=(b'%no-protection\nKey-Type: RSA\nKey-Length: 2048\nKey-Usage: sign\n'
                         b'Subkey-Type: RSA\nSubkey-Length: 2048\nSubkey-Usage: sign\n'
                         b'Name-Real: Spacewar internal host fixture\nName-Email: qa@example.invalid\nExpire-Date: 1d\n%commit\n'))
    ids=[x.split(':')[9] for x in gn('--with-colons','--fingerprint','--fingerprint').decode().splitlines() if x.startswith('fpr:')]
    check(len(ids)==2 and len(ids[0])==40 and ids[0]!=ids[1])
    kit=d/'kit'
    pub=gn('--armor','--export',ids[0]);(kit/'wrapper-key.asc').write_bytes(pub)
    stage=bytes(16<<10); normal=b'HONOR fixture, not a boot image'.ljust(16<<10,b'\0')
    desc=b'fixture-only full transport has a separately signed canonical descriptor in native QA\n'
    dsig=b'abcdefgh'
    cap=carrier.OFFICIAL_CAPSULE_SIZE
    length=28+cap+len(normal)+len(desc)+len(dsig)
    pad=(17-length)%512
    content=carrier.WIRE.pack(carrier.WIRE_MAGIC,cap,len(normal),len(desc),len(dsig),pad)+bytes(cap)+normal+desc+dsig+bytes(pad)
    (kit/'temporary-v2.img').write_bytes(stage);(kit/'normal-b-v2.img').write_bytes(normal)
    (kit/'transfer-12.bin').write_bytes(content);(kit/'rollback-11.img').write_bytes(old)
    manifest=carrier.make_manifest(stage,normal,content,purpose='production',release_key=carrier.RELEASE_PRIMARY,kit_signer=ids[0])
    (kit/'wrapper-manifest.json').write_bytes(manifest)
    gn('--yes','--digest-algo','SHA256','--local-user',ids[1]+'!','--output',kit/'wrapper-manifest.sig',
       '--detach-sign',kit/'wrapper-manifest.json')
    script=(C/'host/install-spacewar12-abl.sh').read_text()
    script=script.replace("readonly TERMUX_ROOT='/data/data/com.termux/files'",'readonly TERMUX_ROOT='+shlex.quote(str(temp)))
    script=script.replace("readonly APPROVED_KIT_PRIMARY=''","readonly APPROVED_KIT_PRIMARY='"+ids[0]+"'")
    script=script.replace("readonly APPROVED_CERT_SHA256=''","readonly APPROVED_CERT_SHA256='"+g.digest(pub)+"'")
    for name in ('GADGET_WAIT','RESULT_WAIT','ABL_WAIT'):
        import re
        script=re.sub(r'^readonly '+name+r'=\d+', 'readonly '+name+'=4',script,flags=re.M)
    writetool(d/'host-trust-only',script)
    script=script.replace("readonly APPROVED_ABL_PERSISTENCE_SHA256=''",
                          "readonly APPROVED_ABL_PERSISTENCE_SHA256='"+g.digest(b'physical liveness synthetic fixture')+"'")
    writetool(d/'host',script)
    for n in ('mkdir','rmdir','rm','flock','mktemp','realpath','stat','dd','sha256sum','chmod','cmp','cat','timeout',
              'awk','sleep','openssl','od','base64','tr','sync','mv','truncate','date','jq','gpg','gpgv'):
        actual=gpgv if n=='gpgv' else Path('/usr/bin')/n
        check(actual.is_file())
        args='0.1' if n=='sleep' else '"$@"'
        writetool(tool/n,'#!/bin/bash\nexec '+shlex.quote(str(actual))+' '+args+'\n')
    fixtures={'old_medium':ar.medium_digest(old),'normal_medium':ar.medium_digest(normal),'old_hash':g.digest(old),
              'normal_hash':g.digest(normal),'normal_bytes':len(normal),'descriptor_sha256':g.digest(desc)}
    (d/'fixtures').write_bytes(g.canonical(fixtures))
    for n in ('termux-fastboot','termux-usb'):
        writetool(tool/n, '#!/bin/bash\nexec /usr/bin/python3 -B '+shlex.quote(str(Path(__file__).resolve()))+
                       ' --fixture '+shlex.quote(str(d))+' '+n+' "$@"\n')
    return temp,kit

def fake(d,api,argv):
    mode=(d/'case').read_text()
    step=(d/'step').read_text()
    config=g.decode((d/'fixtures').read_bytes())
    with (d/'trace').open('a') as trace: trace.write(json.dumps([api,*argv])+'\n')
    serial='fixture-ABL'
    expected={'init':'002','booted':'003','staged':'003','returned':'004','recovered':'005'}
    device='SWCUM12-USB' if step in ('booted','staged') else serial
    addr=expected[step]
    if api=='termux-usb':
        check(argv==['-l'])
        if mode=='return-disconnected' and step=='returned': print('[]');return
        if mode=='return-alien-bus' and step=='returned': print('["/dev/bus/usb/002/004"]');return
        if mode=='duplicate-abl' and step=='init': print('["/dev/bus/usb/001/001","/dev/bus/usb/001/002"]');return
        print(json.dumps(['/dev/bus/usb/001/'+addr]));return
    if mode=='return-alien-serial' and step=='returned':device='new-foreign-serial'
    if argv==['devices','-l']:
        port='' if mode=='no-port' else ' usb:1-1'
        if mode=='return-alien-port' and step=='returned':port=' usb:1-2'
        print(device+' fastboot'+port);return
    check(argv[:2]==['-s',device])
    if argv[2]=='boot':
        check(step=='init' and Path(argv[3]).name=='temporary-v2.img'); (d/'step').write_text('booted')
        s=ar.fresh_session(); (d/'session').write_bytes(g.canonical(dict(public=s.public,epoch=s.epoch,seed=s._seed.hex())))
        print("Sending 'boot.img' OKAY\nBooting OKAY");return
    if argv[2]=='stage':
        check(step=='booted' and Path(argv[3]).name=='transfer-12.bin'); (d/'step').write_text('staged')
        sess=g.decode((d/'session').read_bytes()); s=ar.Session(sess['public'],sess['epoch'],bytes.fromhex(sess['seed']))
        nonce=(d/'nonce').read_text()
        r,=[r for r in baseline.catalog() if r['number']==11]
        fields=dict(nonce=nonce,authority=carrier.TARGET_AUTHORITY,abi=carrier.TARGET_ABI,
          old_boot_sha256=config['old_hash'],old_boot_bytes=r['bytes'],old_medium_sha256=config['old_medium'],
          source_number=11,source_authority=r['signed_manifest_sha256'],descriptor_sha256=config['descriptor_sha256'],
          disk_receipt_sha256='e1'*32,normal_sha256=config['normal_hash'],normal_bytes=config['normal_bytes'],
          normal_medium_sha256=config['normal_medium'],boot_b_partuuid='a0000000-0000-0000-0000-000000000001',
          userdata_partuuid='a0000000-0000-0000-0000-000000000002',ext4_uuid='a0000000-0000-0000-0000-000000000003',
          candidate='ca'*32,fallback='fa'*32,bootloader_serial_sha256=ar.loader_digest('androidboot.serialno='+serial))
        if mode=='wrong-nonce':fields['nonce']='dd'*16
        if mode=='wrong-serial-receipt':fields['bootloader_serial_sha256']='dd'*32
        if mode=='wrong-target-receipt':fields['normal_sha256']='dd'*32
        if mode=='wrong-full-target':fields['normal_medium_sha256']='dd'*32
        if mode=='wrong-descriptor':fields['descriptor_sha256']='dd'*32
        if mode=='wrong-old-full':fields['old_medium_sha256']='dd'*32
        raw=ar.sign(s,fields)
        if mode=='tampered-sig':
            o=g.decode(raw); o['signature']='aa'*64;raw=g.canonical(o)
        (d/'ready').write_bytes(raw)
        print('Sending staged data OKAY');return
    if argv[2:5]==['-S','0','flash']:
        check(len(argv)==7 and step in ('returned','recovered') and argv[5]=='boot_b')
        st=g.decode((d/'fixture/app/home/.spacewar-12-abl-v1/state.json').read_bytes())
        target=Path(argv[6])
        k='old_medium' if target.name=='rollback.full' else 'normal_medium'
        check((st['phase'],k) in (('flash-attempted','normal_medium'),('rollback-attempted','old_medium')))
        check(target.stat().st_size==baseline.B_SIZE)
        with target.open('rb') as fd: check(hashlib.file_digest(fd,'sha256').hexdigest()==config[k])
        if mode=='flash-failure':
            print("Writing 'boot_b' FAILED: fixture timeout",file=sys.stderr);raise SystemExit(1)
        if mode=='wrong-ack':
            print("Writing 'userdata' OKAY",file=sys.stderr);return
        if k=='normal_medium':(d/'flashed').write_text('yes')
        print("Writing 'boot_b'                                     OKAY [  0.100s]",file=sys.stderr);return
    check(argv[2]=='getvar' and len(argv)==4)
    q=argv[3]
    if step in ('init','returned','recovered'):
        values={'product':'Spacewar','serialno':serial,'unlocked':'yes','current-slot':'b','snapshot-update-status':'none',
        'is-userspace':'no','partition-size:boot_b':'0x06000000','partition-size:userdata':'0x388D5D3000',
        'max-download-size':'0x10000000','has-slot:boot_b':'no','is-logical:boot_b':'no',
        'slot-successful:b':'yes','slot-unbootable:b':'no'}
        if mode=='initial-b-not-successful' and step=='init':values['slot-successful:b']='no'
        if mode=='initial-b-unbootable' and step=='init':values['slot-unbootable:b']='yes'
        if mode=='return-b-not-successful' and step=='returned':values['slot-successful:b']='no'
        if mode in {'post-flash-b-not-successful','post-flash-conflicting'} and step=='returned' and (d/'flashed').exists():
            if mode=='post-flash-conflicting' and q=='slot-successful:b':
                print('slot-successful:b: yes\nslot-successful:b: no',file=sys.stderr);return
            values['slot-successful:b']='no'
        if mode=='initial-b-unknown' and step=='init' and q=='slot-successful:b':
            print("getvar:slot-successful:b FAILED (remote: 'GetVar Variable Not found')",file=sys.stderr);return

        if mode=='cap-only-stage':values['max-download-size']='0x2000000'
        if mode=='return-a' and step=='returned':values['current-slot']='a'
        if mode=='return-fastbootd' and step=='returned':values['is-userspace']='yes'
        if mode=='logical-boot':values['is-logical:boot_b']='yes'
        if mode in {'optional-unknown','optional-unknown-exit0'} and q in {'has-slot:boot_b','is-logical:boot_b'}:
            print(f"getvar:{q} FAILED (remote: 'GetVar Variable Not found')",file=sys.stderr)
            raise SystemExit(0 if mode.endswith('exit0') else 1)
        if mode=='optional-conflicting' and q in {'has-slot:boot_b','is-logical:boot_b'}:
            print(f"{q}: yes\ngetvar:{q} FAILED (remote: 'GetVar Variable Not found')",file=sys.stderr)
            raise SystemExit(0)
        if mode=='optional-io-error' and q in {'has-slot:boot_b','is-logical:boot_b'}:
            raise SystemExit(2)
        value=values[q]
    else:
        vals={'product':'spacewar-cumulative-receiver','is-userspace':'yes','version':'0.4'}
        s=g.decode((d/'session').read_bytes())
        vals.update({'spacewar-session-key-1':s['public'][:32],'spacewar-session-key-2':s['public'][32:],
                     'spacewar-epoch':s['epoch']})
        if q.startswith('spacewar-challenge:'):
            v=q.split(':')[1]; (d/'nonce').write_text(v);value=v
        elif q.startswith('spacewar-receipt-ack:'):
            check(q.split(':')[1]==(d/'nonce').read_text())
            receipt=d/'fixture/app/home/.spacewar-12-abl-v1/receipt.json'
            check(receipt.read_bytes()==(d/'ready').read_bytes())
            if mode=='ack-disconnected':raise SystemExit(1)
            (d/'step').write_text('returned'); value='received'
        elif q=='spacewar-state':
            value={'stage-refused':'refused','already':'already-current-no-write'}.get(mode,'ready-for-abl-b')
        elif q in vals:value=vals[q]
        else:
            raw=base64.urlsafe_b64encode((d/'ready').read_bytes()).rstrip(b'=').decode()
            parts=[raw[i:i+48] for i in range(0,len(raw),48)]
            if q=='spacewar-receipt-count':value=f'{len(parts):02d}'
            else:
                m=int(q.rsplit('-',1)[1]); value=parts[m-1]
                if mode=='wrong-wire' and m==2:value='x'+value[1:]
    print(f'{q}: {value}\nFinished. Total time: 0.01s',file=sys.stderr)

def run(gpg,gpgv,repo):
    check(os.geteuid()!=0)
    old=exact_old(repo)
    with tempfile.TemporaryDirectory(prefix='sw-honor-abl-host-') as t:
        d=Path(t); temp,kit=configure(d,old,gpg,gpgv)
        tests={'ok':(0,1,1,1),'no-port':(0,1,1,1),'optional-unknown':(0,1,1,1),'optional-unknown-exit0':(0,1,1,1),'optional-io-error':(1,0,0,0),'optional-conflicting':(1,0,0,0),'cap-only-stage':(1,0,0,0),'logical-boot':(1,0,0,0),
            'initial-b-not-successful':(1,0,0,0),'initial-b-unknown':(1,0,0,0),'initial-b-unbootable':(1,0,0,0),
            'return-b-not-successful':(1,1,1,0),'post-flash-b-not-successful':(1,1,1,1),'post-flash-conflicting':(1,1,1,1),
            'duplicate-abl':(1,0,0,0),'return-alien-bus':(1,1,1,0),'return-alien-serial':(1,1,1,0),
            'return-alien-port':(1,1,1,0),'return-disconnected':(1,1,1,0),'return-a':(1,1,1,0),'return-fastbootd':(1,1,1,0),
            'wrong-nonce':(1,1,1,0),'wrong-serial-receipt':(1,1,1,0),'wrong-target-receipt':(1,1,1,0),
            'wrong-full-target':(1,1,1,0),'wrong-old-full':(1,1,1,0),'wrong-descriptor':(1,1,1,0),'wrong-wire':(1,1,1,0),
            'tampered-sig':(1,1,1,0),'flash-failure':(1,1,1,1),'wrong-ack':(1,1,1,1),
            'ack-disconnected':(1,1,1,0),'stage-refused':(1,1,1,0),'already':(0,1,1,0)}
        def exec_host(mode,op='install',script=None):
            code=sp.run(['/bin/bash',script or d/'host',op,kit],text=True,stdout=sp.PIPE,stderr=sp.PIPE,timeout=22,
                        env={'PATH':'/usr/bin:/bin','LC_ALL':'C'})
            return code
        def commands():
            return [x for x in (json.loads(l) for l in (d/'trace').read_text().splitlines()) if x[0]=='termux-fastboot']
        def counts():
            lines=commands()
            return (sum(x[3:4]==['boot'] for x in lines),sum(x[3:4]==['stage'] for x in lines),
                    sum(x[3:6]==['-S','0','flash'] for x in lines))
        for mode,(rc,boots,stages,flashes) in tests.items():
            ledger=temp/'home/.spacewar-12-abl-v1'
            if ledger.exists():shutil.rmtree(ledger)
            (d/'flashed').unlink(missing_ok=True)
            (d/'case').write_text(mode);(d/'step').write_text('init');(d/'trace').write_text('')
            c=exec_host(mode)
            if (c.returncode,*counts())!=(rc,boots,stages,flashes):
                raise AssertionError((mode,(rc,boots,stages,flashes),(c.returncode,*counts()),c.stdout,c.stderr,commands()[-14:]))
            if mode in ('flash-failure','wrong-ack'):
                # Unknown flash cannot be retried by a resume; separate ABL reconnect only.
                assert exec_host(mode,'resume').returncode==1 and counts()[2]==1
                assert exec_host(mode,'rollback').returncode==1 and counts()[2]==1
                (d/'case').write_text('ok');(d/'step').write_text('recovered')
                r=exec_host('ok','rollback')
                assert r.returncode==0 and counts()[2]==2,(r.stdout,r.stderr)
            if mode.startswith('initial-b-'):assert not ledger.exists()
            if mode=='return-b-not-successful':assert g.decode((ledger/'state.json').read_bytes())['phase']=='staged'
            if mode.startswith('post-flash-'):
                assert g.decode((ledger/'state.json').read_bytes())['phase']=='abl-acknowledged'
                assert exec_host(mode,'resume').returncode==1 and counts()[2]==1
                (d/'case').write_text('return-b-not-successful')
                r=exec_host('return-b-not-successful','rollback')
                assert r.returncode==0 and counts()[2]==2,(r.stdout,r.stderr)
                assert g.decode((ledger/'state.json').read_bytes())['phase']=='rollback-acknowledged'
            for call in commands():
                assert not any(token in {'set_active','--set-active','erase','reboot','reboot-bootloader','continue'} for token in call[3:])
            print('PASS',mode,flush=True)
        (d/'trace').write_text('')
        assert exec_host('no-trust',script=C/'host/install-spacewar12-abl.sh').returncode==1 and not commands()
        rc=exec_host('trust-only',script=d/'host-trust-only')
        assert rc.returncode==1 and 'Постоянная загрузка B' in rc.stderr and not commands()
        print('SPACEWAR_HONOR_ABL_HOST_FIXTURE_OK',len(tests)+2)

if __name__=='__main__':
    if len(sys.argv)>4 and sys.argv[1]=='--fixture':fake(Path(sys.argv[2]),sys.argv[3],sys.argv[4:])
    elif len(sys.argv)==5 and sys.argv[1]=='--test':run(*[root(x) for x in sys.argv[2:]])
    else:raise SystemExit(64)

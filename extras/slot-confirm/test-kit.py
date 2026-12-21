#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run the actual isolated Termux zipapp under a PTY, only temporary files and fake transports."""
import hashlib,json,os,pty,runpy,subprocess,sys,tempfile,zipfile
from pathlib import Path

ab=runpy.run_path(str(Path(__file__).with_name('spacewar-ab.py')))
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp); work=root/'Download/Telegram';work.mkdir(parents=True)
    backup=root/'np1-backup.example/boot';backup.mkdir(parents=True)
    saved=root/'np1-r2';saved.mkdir();sums={}
    for part,n in [('boot',96),('vendor_boot',96),('dtbo',24)]:
        for slot in 'ab':
            name=part+'_'+slot
            with (backup/(name+'.img')).open('wb') as f:f.truncate(n<<20)
            sums[name]=hashlib.sha256(bytes(n<<20)).hexdigest()
    app=work/'spacewar.pyz';ab['build'](app,sys.argv[1],sums['boot_b'])
    with zipfile.ZipFile(app) as z:
        assert z.testzip() is None
        text=z.read('receipt.py').decode();legacy=text.split("R2='")[1].split("'")[0]
    (saved/'rollback.json').write_text(json.dumps(dict(scope='backup-only',baseline_b='1'*64,images=sums,abl_cmdline_ok=False,candidate_sha256=legacy)))
    (root/'ssh').write_text('''#!/usr/bin/python3
import sys,base64,ast,zlib,json
from pathlib import Path
x=sys.argv[-1].split('b64decode("')[1].split('"')[0]
outer=base64.b64decode(x);raw=zlib.decompress(base64.b64decode(ast.literal_eval(ast.parse(outer).body[1].value.args[0].args[0].args[0])))
compile(raw,'remote','exec')
assert 'StrictHostKeyChecking=yes' in sys.argv
if b'result=prepare_trial(' in raw:
 assert b'spacewar.recovery=r3' in raw and not Path('ops').exists()
 if Path('ram').exists(): assert b",'ABC')" in raw
 print('NP1='+json.dumps(['1'*64,False,False,'ABC']))
else:
 assert b'expected_tag=' in raw and Path('active').exists()
 assert (b'enable=True' in raw)==Path('opt-in').exists()
 print('NP1='+json.dumps('1'*64))
''')
    (root/'termux-fastboot').write_text('''#!/usr/bin/python3
import sys
from pathlib import Path
args=sys.argv[1:]
if args==['devices']:print('ABC fastboot');sys.exit()
assert args[:2]==['-s','ABC'];cmd,key=args[2:4];a=Path('active').exists()
if cmd=='getvar':
 d={'current-slot':'a' if a else 'b','slot-count':'2','unlocked':'yes','product':'spacewar','is-userspace':'no','snapshot-update-status':'none','slot-retry-count:a':'6','slot-successful:a':'no' if a else 'yes','slot-successful:b':'yes','slot-unbootable:a':'no','slot-unbootable:b':'no'}
 if key.startswith('partition-size:'):v=hex((24 if 'dtbo' in key else 96)<<20)
 elif key in ('has-slot:vendor_boot','has-slot:dtbo'):
  print('getvar:'+key+" FAILED (remote: 'GetVar Variable Not found')");sys.exit(1)
 else:v=d.get(key,'yes')
 print(key+': '+v);sys.exit()
assert not a
if cmd=='boot':
 cmdline=Path(key).read_bytes()[64:576]
 assert b'spacewar.rescue=' in cmdline and b'spacewar.trial=' not in cmdline
 Path('ram').touch()
 print('Booting OKAY [ 0.021s]');sys.exit()
if cmd=='flash':assert b'spacewar.trial=' in Path(args[4]).read_bytes()[64:576]
if cmd=='set_active':Path('active').touch()
with open('ops','a') as f:print(cmd,key,file=f)
print({'flash':'Writing','erase':'Erasing','set_active':'Setting current slot to'}[cmd]+" '"+key+"' OKAY [ 0.031s]")
''')
    for exe in ('ssh','termux-fastboot'):(root/exe).chmod(0o700)
    def invoke(keys,ok,*opts,apply=True):
        m,s=pty.openpty()
        try:
            with subprocess.Popen([sys.executable,'-I',app,*(('--apply',) if apply else ()),*opts],cwd=work,env={'HOME':tmp,'TERMUX_VERSION':'fixture','PATH':tmp},stdin=s,stdout=subprocess.PIPE,stderr=subprocess.STDOUT) as p:
                os.write(m,keys);out=p.communicate(timeout=40)[0]
                assert (p.returncode==0)==ok,out
                if ok:assert (b'R3 RAM / GNOME OK' if '--ram-only' in opts else b'A CONFIRMED / B MATCHES') in out,out
        finally:os.close(m);os.close(s)
    invoke(b'\n',False,'--ram-only')
    invoke(b'\n',False,'--from-ram',apply=False)
    invoke(b'\n',False,'--retire',apply=False)
    invoke(b'\nR3\n\n',True,'--ram-only',apply=False)
    folder=root/'np1-r3'
    assert (work/'ram').exists() and not (work/'ops').exists() and list(folder.iterdir())==[folder/'ram.ok']
    invoke(b'ARM\n\nCANCEL\n',False,'--from-ram')
    assert (folder/'pending.id').read_text()==(folder/'ram.ok').read_text().split()[0]
    assert not (work/'ops').exists()
    (work/'ram').unlink()
    invoke(b'ARM\n\nCANCEL\n',False);assert not (work/'ops').exists()
    invoke(b'CANCEL\n',False,'--rescue');assert not (work/'ram').exists()
    invoke(b'R3\n\nARM\n\nTRIAL A\n\n',True,'--rescue');assert (work/'ram').exists()
    invoke(b'\n',False,'--rescue');invoke(b'\n',True)
    invoke(b'\n',False,'--from-ram')
    invoke(b'\n',True,apply=False)
    invoke(b'\n',False,'--retire')
    invoke(b'\n',True,'--retire',apply=False)
    invoke(b'\n',False,'--enable-ab',apply=False)
    (work/'opt-in').touch()
    invoke(b'\n',True,'--enable-ab')
    assert (work/'ops').read_text().splitlines()==['flash boot_a','erase vendor_boot_a','erase dtbo_a','set_active a']
    print('PTY Termux: abort, complete migration, status-only reentry OK')

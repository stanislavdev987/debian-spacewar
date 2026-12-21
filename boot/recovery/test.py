#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
import platform, hashlib, struct, subprocess as sp, sys, tempfile
from pathlib import Path
import build
from test_boot import entries

if not __debug__:
    raise SystemExit('Tests require assertions')
source=Path(__file__).parent
with tempfile.TemporaryDirectory() as tmp:
    sim=Path(tmp)/'sim'
    auto=len(sys.argv)>1 and b'spacewar.recovery=r3' in Path(sys.argv[1]).read_bytes()[64:576].split()
    sp.run(['cc',*(['-DAUTO_FSCK'] if auto else []),'-Wall','-Werror','-DSIM',source/'menu.c','-o',sim],check=True)
    menu='1110'
    repair=menu+'104'
    cases=[('',10), ('0'*140+'111',10), ('1',10), ('11',10), ('3'*140,10),
           ('0'*137+'111',12), ('111',12), ('1114',12), (menu+'4',10),
           (menu+'204',11), (menu+'222204',11), (menu+'20204',12),
           (menu+'10104',13), (menu+'304',10), (repair+'02',12),
           (repair+'1'*65,12), (repair+'0'+'1'*59,12), (repair+'0'+'1'*60,14),
           (repair+'0'+'1'*40+'0'+'1'*40,12), (repair+'03',12), ('/',1)]
    for seq,expected in cases:
        test=sp.run([sim],input=seq.encode(),capture_output=True,timeout=2)
        assert test.returncode==expected,(seq,test.returncode,expected)
        if not seq:
            assert test.stdout.count(b'SPACEWAR R3' if auto else b'SPACEWAR R2')==7
            assert b'Debian in 1 s' in test.stdout
    for seq,rc in [('',12),('04',11),('0104',12),('0204',12),('020204',13)]:
        assert sp.run([sim,'--failed'],input=seq.encode(),capture_output=True).returncode==rc
    print(len(cases)+5,'button scenarios OK')
    if len(sys.argv)>1:
        img=Path(sys.argv[1]).read_bytes()
        args=img[64:576].rstrip(b'\0').split()
        assert (b'spacewar.recovery=r3' if auto else b'spacewar.recovery=r2') in args and b'slot_suffix' not in img[64:576]
        assert b'systemd.mask=hexagonrpcd.service' in args and b'systemd.mask=spacewar-swap.service' in args
        ks,rs=struct.unpack_from('<I4xI',img,8)
        offset=4096+((ks+4095)&~4095)
        files=entries(img[offset:offset+rs])
        assert files['modules'].endswith(b'/mod/2.ko\n')
        assert b'name=evdev\0' in files['mod/2.ko']
        init=files['init']
        assert b'13) /bin/busybox reboot -f; stop reboot' in init and (b'11|14|auto)' if auto else b'11|14') in init
        assert b'stop wrong-node' in init
        if auto:
            assert b'auto_fsck=1' in init and b'SPACEWAR R3' in files['bin/menu']
            assert init.index(b'stop mounted')<init.index(b'stop wrong-id')<init.index(b'/bin/e2fsck -fp')
            assert init.index(b'/bin/e2fsck -fn')<init.index(b'stop unsafe-to-mount')<init.index(b'stop root-changed')<init.index(b'mount -t ext4')
        assert init.index(b'/bin/menu')<init.index(b'/bin/e2fsck -fp')<init.index(b'blockdev --setro')<init.index(b'/bin/e2fsck -fn')<init.index(b'mount -t ext4')
        assert init.count(b'/bin/e2fsck')==2 and b'--setrw' not in init
        for name in ('busybox','menu','e2fsck'):
            exe=Path(tmp)/name
            exe.write_bytes(files['bin/'+name]);exe.chmod(0o700)
            build.b.arm64_static(exe.read_bytes())
        q=[] if platform.machine()=='aarch64' else ['qemu-aarch64-static']
        sp.run([*q,tmp+'/busybox','sh','-n'],input=init,check=True)
        sp.run([*q,tmp+'/e2fsck','-V'],check=True)
        if auto:
            gate=init[init.index(b'result=STOP'):init.index(b'            echo "$n" >/checked-node')]
            harness=b'''stop() { exit 42; }; umount() { return "$u"; }
hex() { case "$1" in 1082) echo "$state";; 1120) echo "$flags";; esac; }
scale=clock; cat() { echo "$clock"; }
action=auto; p=$1; v=$2; state=$3; flags=$4; u=$5; clock=${6:-0}
'''+gate+b'fi\n'
            for p,v,state,flags,u in [(0,0,'0100','c2',0),(1,0,'0100','c2',0),(2,0,'0100','c2',0),
                                      (4,0,'0100','c2',0),(0,4,'0100','c2',0),(0,0,'0100','c6',0),
                                      (0,0,'0300','c2',0),(0,0,'0100','c2',1)]:
                rc=sp.run([*q,tmp+'/busybox','sh','-c',harness.decode(),'check',str(p),str(v),state,flags,str(u)],capture_output=True).returncode
                assert rc==(0 if p in (0,1) and not v and state=='0100' and flags=='c2' and not u else 42),rc
            assert sp.run([*q,tmp+'/busybox','sh','-c',harness.decode(),'check','0','0','0100','c2','0','1'],capture_output=True).returncode==42
            clock=init[init.index(b'guard_clock()'):init.index(b'        holders=')]
            check='stop() { exit 42; }; sleep() { :; }; cat() { read -r line < "$1"; echo "$line"; }; action=auto; scale=$1; '+clock.decode()
            f=Path(tmp)/'scale'
            for value in (None,'0','1','bad'):
                if value is not None:f.write_text(value)
                result=sp.run([*q,tmp+'/busybox','sh','-c',check,'test',str(f)],capture_output=True)
                assert result.returncode==(0 if value in ('0','1') else 42),result
                if not result.returncode:assert f.read_text().strip()=='0'
            print('9 ARM64 auto-mount gates + 4 UFS clock cases OK')
        print('ARM64 init/CPIO OK',hashlib.sha256(img).hexdigest())

#!/usr/bin/env python3
import os, runpy, subprocess, tempfile
from pathlib import Path
m=runpy.run_path(str(Path(__file__).with_name('mount_generation.py')))
g='g-'+'e'*64
assert m['attest_fsroot']('8:1 ext4 /.__spacewar_deploy/roots/'+g+' rw,nosuid','8:1 ext4 / rw,nosuid',g)[0]=='8:1'
for r,o in [('8:1 ext4 / rw','8:1 ext4 / rw'),('8:9 ext4 /.__spacewar_deploy/roots/'+g+' rw','8:1 ext4 / rw'),
            ('8:1 ext4 /.__spacewar_deploy/roots/'+g+' ro','8:1 ext4 / rw')]:
    try:m['attest_fsroot'](r,o,g)
    except m['Refused']:pass
    else:raise AssertionError('unsafe root proof accepted')
# This entry is only run within a disposable unshared mount namespace.
assert os.geteuid()==0 and os.environ.get('SPACEWAR_DISPOSABLE_NAMESPACE')=='yes'
with tempfile.TemporaryDirectory(prefix='spacewar-bind-test-') as t:
    p=Path(t);v=p/'vol';v.mkdir();pr=p/'initramfs';pr.mkdir()
    subprocess.run(['mount','-t','tmpfs','-o','mode=0755,size=2m','tmpfs',v],check=True)
    subprocess.run(['mount','-t','tmpfs','-o','mode=0700,size=2m','tmpfs',pr],check=True)
    done=False
    try:
        node=v/'.__spacewar_deploy'/'roots'/g;node.mkdir(parents=True,mode=0o755);node.chmod(0o755)
        (pr/'newroot').mkdir()
        for f in ('home','root','srv'):(v/f).mkdir();(node/f).mkdir()
        (v/'home/saved').write_bytes(b'owner-home')
        (v/'usr').mkdir();(v/'usr/old-only').write_bytes(b'kept original system')
        (node/'usr').mkdir();(node/'usr/candidate').write_bytes(b'new')
        a=os.open(v,m['READ']);b=os.open(node,m['READ']);d=os.open(pr,m['READ'])
        try:
            nested=v/'home'/'nested';nested.mkdir()
            subprocess.run(['mount','-t','tmpfs','-o','size=1m','tmpfs',nested],check=True)
            try:
                try:m['assemble'](a,b,d,'newroot')
                except m['Refused']:pass
                else:raise AssertionError('recursive shared mount was silently omitted')
            finally:subprocess.run(['umount',nested],check=True)
            c=m['assemble'](a,b,d,'newroot')
            done=True
            assert os.fstat(c).st_ino==node.stat().st_ino
            os.close(c)
            assert (pr/'newroot/home/saved').read_bytes()==b'owner-home'
            assert (pr/'newroot/usr/candidate').read_bytes()==b'new'
            assert not (pr/'newroot/usr/old-only').exists()
            assert (v/'usr/old-only').read_bytes()==b'kept original system'
            rows=subprocess.check_output(['findmnt','--raw','--noheadings','--target',pr/'newroot',
                                          '--output','FSTYPE,FSROOT'],text=True).split()
            assert rows==['tmpfs','/.__spacewar_deploy/roots/'+g],rows
            print('SPACEWAR_GENERATION_OPEN_TREE_MOVED_BIND_SHARED_HOME_AND_REAL_FSROOT_OK')
        finally:
            os.close(d);os.close(b);os.close(a)
    finally:
        if done:subprocess.run(['umount','-R',pr/'newroot'],check=True)
        subprocess.run(['umount',pr],check=True)
        subprocess.run(['umount',v],check=True)

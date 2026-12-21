#!/usr/bin/python3 -IB
# SPDX-License-Identifier: MIT
"""Run against a signed archive snapshot, extracted ABI and frozen R3; no device I/O."""
from contextlib import nullcontext
from pathlib import Path
import runpy, sys, tempfile, shutil, subprocess
here=Path(__file__).resolve().parent
manager=runpy.run_path(str(here/'spacewar-boot'))
r3=runpy.run_path(str(here/'r3.py'))
kit=runpy.run_path(str(here.parents[1]/'boot/bootimg.py'))
archive,tree,seed=map(lambda s:Path(s).resolve(strict=True),sys.argv[1:])
abi,=(tree/'usr/lib/modules').iterdir()
blob=seed.read_bytes()
digest=runpy.run_path(str(here.parents[1]/'extras/slot-confirm/spacewar-confirm-boot'))['R3_SHA']
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp); current=root/'candidate';current.write_text(abi.name+'\n')
    lists=root/'var/lib/apt/lists';lists.mkdir(parents=True)
    key=root/'etc/apt/keyrings/spacewar.asc';key.parent.mkdir(parents=True)
    shutil.copyfile(here.parent/'apt/archive-key.asc',key)
    for f,name in [('InRelease','InRelease'),('Packages','main_binary-arm64_Packages')]:
        shutil.copyfile(archive/f,lists/(manager['INDEX']+name))
    guard=runpy.run_path(str(here.parent/'apt/apt-guard'))['update']
    guard(root,manager['INDEX'],'record')
    index=manager['signed_index']
    manager.update(ROOT=tree,CURRENT=current,exclusive=nullcontext,
                   run=lambda *a:guard(root,manager['INDEX'],'check'),
                   signed_index=lambda **kw:index(lists,key,**kw))
    def stage(data):
        identity,image=r3['stage'](manager,kit,data,digest,root/'output')
        assert identity==manager['Bundle'](tree,abi.name).verify().ident
        assert image==(root/'output'/(abi.name+'.img')).read_bytes()
    stage(blob);stage(blob)
    path=root/'output'/(abi.name+'.img')
    assert b'panic=30' in path.read_bytes()[64:576].split()
    subprocess.run([sys.executable,'-B',here.parents[1]/'boot/recovery/test.py',path],check=True)
    checker=tree/'usr/sbin/e2fsck.static'
    checker.write_bytes(b'bad')
    try:stage(blob)
    except ValueError:pass
    else:raise AssertionError('invalid checker accepted')
    checker.unlink()
    path.unlink();stage(blob)
    for action in ('seed','cache','index'):
        if action=='cache':path.write_bytes(b'bad')
        if action=='index':
            path.unlink();(lists/(manager['INDEX']+'main_binary-arm64_Packages')).write_bytes(b'bad')
        try:stage(blob[:-1] if action=='seed' else blob)
        except ValueError:pass
        else:raise AssertionError('accepted damaged '+action)
    assert not path.exists()

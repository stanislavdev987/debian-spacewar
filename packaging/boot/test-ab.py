#!/usr/bin/python3 -IB
# SPDX-License-Identifier: MIT
"""Dry A/B update with synthetic GPTs and files. No device access."""
from pathlib import Path
from contextlib import nullcontext
from dataclasses import replace
import tempfile,json,runpy
from unittest.mock import patch
here=Path(__file__).resolve().parent
repo=here.parents[1]
a=runpy.run_path(str(here/'ab.py'));m=runpy.run_path(str(here/'spacewar-boot'))
v=runpy.run_path(str(repo/'extras/slot-confirm/spacewar-confirm-boot'))
f=runpy.run_path(str(repo/'extras/ci/test-spacewar-qbootctl.py'))
run=a['transaction'];g=run.__globals__
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp);g['STATE']=root
    from hashlib import sha1,sha256
    fw=root/'usr/lib/firmware/updates/test';fw.parent.mkdir(parents=True);fw.write_bytes(b'abc')
    abi='7.2.9-spacewar11'
    kit=root/m['BOOT']/abi;kit.mkdir(parents=True)
    (kit/'firmware-tree.lock').write_text(sha1(b'blob 3\0abc').hexdigest()+' 3 lib/firmware/postmarketos/test\n')
    (kit/'firmware-debian.lock').write_text('pkg '+sha256(b'new').hexdigest()+' usr/lib/firmware/test\n')
    (fw.parent.parent/'test').write_bytes(b'new')
    a['firmware'](m,abi,stage=True,root=root)
    assert (fw.parent/abi/'test').read_bytes()==b'new' and fw.read_bytes()==b'abc'
    (fw.parent.parent/'test').write_bytes(b'later')
    a['firmware'](m,abi,root=root)
    fw.write_bytes(b'bad')
    try:a['firmware'](m,abi,root=root)
    except ValueError:pass
    else:raise AssertionError('corrupt firmware')
    g['firmware']=lambda *args,**kwargs:None
    names=('boot_a','boot_b','dtbo_a','dtbo_b','persist','userdata')
    flags={n:v['SUCCESS']|(v['ACTIVE'] if n.endswith('_a') else 0) for n in names[:4]}
    disk=f['disk']('sda',names,4096,flags)
    initial=v['snapshot'](lambda off,n:disk[off:off+n],4096,len(disk)//4096)
    ds={'d':initial};where={n:'d' for n in names[:4]}
    tag='1'*32;(root/'tag').write_text(tag)
    old='7.2.9-spacewar10';new='7.2.9-spacewar11'
    def img(abi):return (bytes(64)+('spacewar.mode=internal spacewar.recovery=r3 spacewar.kver='+abi).encode()).ljust(4096,b'\0')
    images={'a':a['stamp'](img(old),tag),'b':bytes(4096)};start=images.copy();events=[]
    journal=root/'updates';state=journal/'state.json'
    identity={abi:dict(abi=abi,manifest=m['sha'](abi.encode())) for abi in (old,new)}
    good=dict(phase='good',good=dict(slot='a',abi=old,bundle=identity[old],tag=tag,hash=m['sha'](images['a'])),reserve=m['sha'](images['b']))
    class Bundle:
        def __init__(self,root,abi):self.abi=abi
        def verify(self,pin):
            assert pin==identity[self.abi]
            if (fault,self.abi) in (('missing-reserve',old),('missing-modules',new)):
                raise ValueError('missing modules')
    m['Bundle']=Bundle
    def update_gpt(expected):
        headers,arr=expected['d'];ds['d']=replace(ds['d'],headers=headers,arr=arr)
    def switch(cmd,timeout):
        assert cmd==['q','-s','b'];events.append('switch');update_gpt(a['switch_plan'](v,ds,where,'b'))
    def confirm(binary,expected,slot):
        assert binary=='q' and slot=='b';events.append('confirm');update_gpt(expected)
    (root/'roles.json').write_text('{}')
    v.update(wait_boot_partitions=lambda:events.append('settled'),verify_roles=lambda *a:None,inventory=lambda bases:(ds,where),pinned_binary=lambda:'q',read_regular=lambda p:v['DURABILITY_PATCH_SHA256'].encode(),
             partition=lambda name:(name,None,None,None),run=switch,disk=ds.get,verify_operation=confirm)
    m.update(LIMIT=4096,power=lambda:None,boot_device=lambda s:('boot_'+s,s),block=lambda pair,slot,writing=False:nullcontext(slot),read_medium=images.get)
    def write(s,data):
        assert s=='b';events.append('write');images[s]=data
        if fault=='short' and len(events)==1:raise OSError('short write')
    m['write_medium']=write
    probe=dict(text=lambda _: '305.00 40.00',run=lambda cmd:'failed' if 'show' in cmd else '')
    assert a['failed_display'](probe)
    assert not a['failed_display'](dict(probe,run=lambda cmd:'failed' if 'show' in cmd else '1 1000 user'))
    assert not a['failed_display'](dict(probe,text=lambda _: '90.00 5.00'))
    g.update(check_lun=lambda v,s:None,health=lambda *args,**kw:('new' if 'switch' in events else 'old','gnome'),
             failed_display=lambda v:fault=='display')
    for name,data in [('confirmed','ok'),('attempt','ok'),('seed.img','seed'),('baseline','pin')]:
        (root/name).write_text(data)
    def plan(trial,roles,tag):
        assert trial=='pin' and roles=={} and tag=='1'*32
        return {'targets':targets},None
    enroll=dict(m,exclusive=nullcontext,check_packages=lambda:None,REPAIR={'abi':old},base_repair_id=lambda:identity[old])
    verifier=dict(v,plan=plan,R3_SHA=m['sha'](b'seed'),platform_values=lambda _:[])
    flag=root/'enable-ab'
    fault='success'
    for targets in (['boot_a'],[]):
        if targets:
            try:a['enable'](enroll,verifier)
            except ValueError as e:assert 'not confirmed' in str(e) and not flag.exists()
            else:raise AssertionError('allowed unconfirmed A')
        else:
            a['enable'](enroll,verifier)
            assert flag.read_text()==tag and not events and images==start
    protected=b'\n'.join(b'APT::NeverAutoRemove:: '+row.strip() for row in
                         (here/'retention.conf').read_bytes().splitlines() if row.strip().startswith(b'"'))
    def command(*args):
        if args==('/usr/bin/dpkg','--audit'):return b'unconfigured' if fault=='dpkg' else b''
        if args==('/usr/bin/apt-config','dump'):return b'' if fault=='autoremove' else protected
        assert args==('/usr/bin/sync','-f','/')
        if fault=='sync':raise OSError('ext4 writeback')
    m['run']=m['check_packages'].__globals__['run']=command
    for fault in ('dpkg','autoremove','sync','short','tamper','fallback','late-tamper','display','missing-reserve','missing-modules','success'):
        ds['d']=initial;images.update(start);events.clear();m['store'](journal,good)
        if fault=='tamper':images['b']=b'bad'
        try:run(m,v,(identity[new],img(new)))
        except (OSError,ValueError):
            if fault in ('dpkg','autoremove','sync','missing-reserve'):
                assert not events and images==start and json.loads(state.read_bytes())==good
                continue
            assert fault in ('short','tamper') and 'switch' not in events
            if fault=='short':
                assert images==start and json.loads(state.read_bytes())['phase']=='restored'
            continue
        assert fault not in ('dpkg','autoremove','sync','short','tamper','missing-reserve')
        assert events==['write','switch','settled'] and images['a']==start['a'] and json.loads(state.read_bytes())['phase']=='pending'
        if fault=='fallback':ds['d']=initial
        if fault=='missing-modules':
            try:run(m,v)
            except ValueError as e:assert str(e)=='missing modules' and 'confirm' not in events
            else:raise AssertionError('confirmed without modules')
            assert json.loads(state.read_bytes())['phase']=='pending'
            continue
        if fault=='display':
            with patch.object(g['time'],'sleep'),patch.dict(v,run=lambda cmd:events.append(cmd)):
                run(m,v);run(m,v)
                assert events[3:]==[['/usr/bin/systemctl','--no-block','reboot']]
                assert json.loads(state.read_bytes())['phase']=='pending'
                ds['d']=initial
        if fault=='late-tamper':
            with patch.object(g['time'],'sleep',side_effect=lambda _:images.update(a=b'changed')):
                try:run(m,v)
                except ValueError:assert 'confirm' not in events
                else:raise AssertionError('changed fallback confirmed')
            continue
        with patch.object(g['time'],'sleep'):run(m,v)
        result=json.loads(state.read_bytes())
        if fault in ('fallback','display'):assert result['phase']=='rolled-back' and 'confirm' not in events
        else:assert result['good']['slot']=='b' and events[-1]=='confirm'
    for phase in ('writing','switching','confirming','rolled-back','restored'):
        try:a['outcome']({'phase':phase},'a')
        except ValueError:pass
        else:raise AssertionError(phase)
    try:a['enable'](enroll,verifier)
    except ValueError as e:assert 'journal already exists' in str(e)
    else:raise AssertionError('re-enrollment after switch')
    print('A/B rotation, rollback, restore and no-retry gates OK')

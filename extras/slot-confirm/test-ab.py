# Offline tests: no real USB, SSH, systemd or block devices.
import hashlib,runpy,sys,tempfile,zipfile
from pathlib import Path
from unittest.mock import Mock,patch

ab=runpy.run_path(str(Path(__file__).with_name('spacewar-ab.py')))
with tempfile.TemporaryDirectory() as tmp:
    home=Path(tmp);app=home/'ab.pyz';img=home/'test.img';tag='a'*32
    data=Path(sys.argv[1]).read_bytes()
    img.write_bytes(data)
    folder=home/'np1-r3';folder.mkdir()
    ab['build'](app,img,'a'*64);sys.path.insert(0,str(app))
    import host,receipt,preflight
    assert receipt.R3==hashlib.sha256(data).hexdigest()
    with zipfile.ZipFile(app) as z:src=z.read('trial')
    scope={'__name__':'__main__'};exec(compile(src,'trial','exec'),scope)
    pin='1'*64
    def ssh(host,request,alias):
        assert alias=='192.0.2.2'
        import zlib,base64,ast
        raw=zlib.decompress(base64.b64decode(ast.literal_eval(ast.parse(request).body[1].value.args[0].args[0].args[0])))
        compile(raw,'remote','exec');assert raw.startswith(src)
        return [pin,False,False,'ABC']
    with patch.object(receipt,'collect',ssh):assert ab['arm']('host',pin,{},src,False,tag)==('ABC',False,False)
    def simulate(case,count):
        marker=folder/'trial.attempt';marker.unlink(missing_ok=True)
        ops=[];tools=Mock()
        def scan(tools,*,recovery,expected_serial):
            assert recovery and expected_serial=='ABC'
            if ops and ops[-1]==('set_active','a'):return {'a_retries':6},'a-trial-pending'
            return {'has_slot':{'boot':'yes'},'boot_slots':{'a':{'successful':'yes','unbootable':'no'}}},('b-fallback-unconfirmed' if case=='bad-b' or case=='switch' and ops else 'b-already-active')
        def call(*cmd,**kwargs):
            if cmd==('fastboot','devices'):return host.Reply(0,b'ABC fastboot',b'')
            assert cmd[:3]==('fastboot','-s','ABC');op=cmd[3:5];ops.append(op)
            if op[0]=='flash':assert Path(cmd[5]).read_bytes()==ab['personalized'](data,tag)
            action={'flash':'Writing','erase':'Erasing','set_active':'Setting current slot to'}[op[0]]
            msg=f"{action} '{op[1]}' OKAY [ 0.123s]"
            if op[1]==case:msg+='\nFAILED'
            return host.Reply(0,b'',msg.encode())
        tools.call.side_effect=call
        with patch.object(preflight,'fastboot_report',scan),patch.object(sys.stdin,'isatty',return_value=True),patch('builtins.input',return_value='TRIAL A'):
            try:ab['deploy'](tools,home,'ABC',case=='staged',data,tag)
            except ValueError:assert case not in ('ok','staged')
            else:assert case in ('ok','staged')
        expected=[('flash','boot_a'),('erase','vendor_boot_a'),('erase','dtbo_a'),('set_active','a')]
        assert ops==expected[:count],case
    for name,count in [('ok',4),('staged',4),('bad-b',0),('switch',1),('boot_a',1),('vendor_boot_a',2),('dtbo_a',3),('a',4)]:simulate(name,count)
    images={name+'_'+slot:'1'*64 for name in scope['BOOT_MIB'] for slot in 'ab'}
    with patch.dict(scope,{'pinned_binary':Mock(),'platform_values':lambda k:[],'backup_receipt':Mock(),'inventory':Mock(return_value=({},{})),
                           'text':lambda p:'androidboot.serialno=ABC'}),patch.object(scope['os'],'uname',return_value=Mock(release='7.2.9-spacewar49972059687')):
        for target,staged,valid in [('boot_a',True,True),('boot_a',False,False),('dtbo_b',True,False),('vendor_boot_a',False,False)]:
            scope['backup_receipt'].return_value=(pin,{**images,target:'2'*64,'r2_present':staged,'roles':{}},receipt.R3,False)
            try:scope['prepare_trial'](pin,images,b'',False,tag)
            except scope['Refused']:assert not valid
            else:assert valid
        scope['backup_receipt'].return_value=(pin,{**images,'r2_present':False,'roles':{}},receipt.R3,False)
        with patch.object(Path,'mkdir') as mkdir:
            try:scope['prepare_trial'](pin,images,b'',True,'')
            except scope['Refused'] as exc:assert 'trial ID' in str(exc)
            else:raise AssertionError('empty trial ID accepted')
            mkdir.assert_not_called()
            with patch.dict(scope,check_system=Mock(side_effect=scope['Refused']('no GNOME'))) as env:
                for serial,why in [('XYZ','differs from USB'),('ABC','no GNOME')]:
                    scope['backup_receipt'].return_value=(pin,{**images,'r2_present':False,'roles':{}},receipt.R3,False)
                    try:scope['prepare_trial'](pin,images,b'',True,tag,serial)
                    except scope['Refused'] as exc:assert why in str(exc)
                    else:raise AssertionError('unsafe rescue')
                env['check_system'].assert_called_once()
            mkdir.assert_not_called()
    marked=ab['personalized'](data,tag)
    cmd=marked[64:576].rstrip(b'\0').decode()
    bound=scope['bound_profile'];bound(cmd,tag);bound(cmd+' androidboot.slot_suffix=_a ro',tag)
    for bad in (cmd[:-1],cmd+' spacewar.trial='+tag,cmd+' androidboot.slot_suffix=_b ro',
                cmd.replace('internal','usb'),cmd.replace('r3','r2'),cmd.split(' spacewar.trial')[0]):
        try:bound(bad,tag)
        except scope['Refused']:pass
        else:raise AssertionError(bad)
    os=scope['os'];g=Mock(sec=4096);g.boundary.return_value=(0,96*256-1)
    with patch.dict(scope,partition=lambda n:(Path('sde35'),'ufs',0,96*2048),sys_node=lambda st:Path('sde35')), \
         patch.object(os,'open',return_value=90),patch.object(os,'close'),patch.object(os,'fstat',return_value=Mock(st_mode=0o060000)), \
         patch.object(os,'pread',return_value=marked) as read:
        def digest():return scope['boot_a_digest']({'ufs':g},{'boot_a':'ufs'},len(marked),tag)
        assert digest()==receipt.R3
        read.return_value=marked[:-1]+b'!';assert digest()!=receipt.R3
        for bad in (data,ab['personalized'](data,'b'*32),marked[:-1]):
            read.return_value=bad
            try:digest()
            except scope['Refused']:pass
            else:raise AssertionError('unexpected image')
    units=home/'units';units.mkdir()
    root=home/'spacewar-r3';root.mkdir(mode=0o700)
    (root/'seed.img').write_bytes(data)
    for name in ('attempt','confirmed'):(root/name).write_bytes(b'id')
    for version in ('r2','r3'):
        script=home/('spacewar-'+version)/'trial.py'
        script.parent.mkdir(exist_ok=True);script.write_bytes(b'script')
        (units/('spacewar-'+version+'.service')).write_text('ConditionKernelCommandLine=spacewar.recovery='+version+'\nExecStart=/usr/bin/python3 -IB '+str(script)+'\n')
    with patch.dict(scope,ROOT=root,read_regular=lambda p,*a:p.read_bytes(),run=lambda cmd:'inactive'):
        archive=root/scope['retire_trials'](units)
        assert len(list(archive.iterdir()))==4 and not list(units.iterdir())
        assert scope['retire_trials'](units) is None and (root/'seed.img').exists()
    write=Mock();state={'targets':['boot_a'],'boot':'uuid'}
    scope.update(ROOT=home,save_seed=Mock(),platform_values=lambda k:[],read_regular=lambda p:{'roles.json':b'{}','tag':tag.encode(),'baseline':pin.encode()}[p.name],health=Mock(),pinned_binary=lambda:'binary',verify_operation=write,
                 text=lambda p:cmd,plan=Mock(return_value=(state,{})))
    fd=home/'lock';fd.touch(mode=0o600);real_open=scope['os'].open
    def opened(path,*args):return real_open(fd if str(path).startswith('/run/') else path,*args)
    with patch.object(scope['os'],'open',opened),patch.object(scope['time'],'sleep'),patch.object(Path,'iterdir',return_value=[]),patch.object(scope['os'],'fstat',return_value=Mock(st_mode=0o100600,st_uid=0)):
        with patch.dict(scope,run=lambda argv:'failed'):
            try:scope['confirmation_result']()
            except scope['Refused'] as e:assert 'No R3 write marker' in str(e)
            else:raise AssertionError('missing confirmation')
            (home/'attempt').touch()
            try:scope['confirmation_result']()
            except scope['Refused'] as e:assert 'do not retry' in str(e)
            else:raise AssertionError('incomplete confirmation')
            (home/'attempt').unlink()
        scope['confirm_trial']();write.assert_called_once_with('binary',{},slot='a')
        with patch.dict(scope,read_regular=Path.read_bytes,run=Mock()) as env:
            scope['confirmation_result']()
            args=env['run'].call_args.args[0]
            assert args[:4]==['/usr/bin/udevadm','wait','--settle','--timeout=8']
            assert {Path(s).name for s in args[4:]}==set(images)
            env['run'].side_effect=OSError('udev timeout')
            try:scope['confirmation_result']()
            except OSError:pass
            else:raise AssertionError('udev timeout ignored')
        try:scope['confirm_trial']()
        except scope['Refused'] as e:assert 'do not retry' in str(e)
        else:raise AssertionError('second confirmation')
        write.assert_called_once()
    print('A/B package, SSH payload, USB sequencing and single-use confirmation OK')

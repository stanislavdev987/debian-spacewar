# SPDX-License-Identifier: MIT
# Appended to the pinned verifier, not installed by APT.
import time

ROOT=Path('/var/lib/spacewar-r3')
UNIT='spacewar-r3.service'
SERVICE=b'''[Unit]
Description=Confirm one Spacewar R3 trial after local GNOME login
After=display-manager.service
ConditionKernelCommandLine=spacewar.recovery=r3
ConditionKernelCommandLine=spacewar.trial
ConditionPathExists=!/var/lib/spacewar-r3/attempt
[Service]
Type=exec
ExecStart=/usr/bin/python3 -IB /var/lib/spacewar-r3/trial.py
TimeoutStartSec=0
UMask=0077
[Install]
WantedBy=graphical.target
'''

def put(path,data):
    with path.open('xb') as f:
        f.write(data);f.flush();os.fsync(f.fileno())
    fd=os.open(path.parent,os.O_DIRECTORY|os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)

def platform_values(key):
    values=[]
    for path in ('/proc/bootconfig','/proc/device-tree/chosen/bootargs'):
        try:raw=Path(path).read_bytes().rstrip(b'\0').decode('ascii')
        except FileNotFoundError:continue
        for m in re.finditer(r'(?:^|\s)androidboot\.'+re.escape(key)+r'\s*=\s*([^\s]*)',raw):
            values.append(m[1].strip('"'))
    return values

def prepare_trial(pin,images,script,apply,tag,rescue_serial=None):
    pinned_binary()
    current,live,_,abl=backup_receipt(stage=True,rescue=tag if rescue_serial is not None else None)
    staged=live.pop('r2_present')
    roles=live.pop('roles')
    must(re.fullmatch('[0-9a-f]{32}',tag),'invalid trial ID')
    must(set(platform_values('slot_suffix'))<={'_b'},'conflicting B platform slot')
    must(set(live)==set(images) and current==pin and all(live[n]==images[n] for n in live if n!='boot_a'),'saved B or companion partitions changed')
    must(staged or live['boot_a']==images['boot_a'],'unknown boot_a; no retry')
    ds,where=inventory((*MATCHED,"vendor_boot"))
    for name,d in where.items():
        if name.endswith('_b') and name!='vendor_boot_b':
            flags=ds[d].attrs(name)
            must(flags&SUCCESS and not flags&BAD,'unsafe fallback entry: '+name)
    must(os.uname().release=='7.2.9-spacewar49972059687','unexpected kernel')
    serials=[t.split('=',1)[1] for t in text('/proc/cmdline').split() if t.startswith('androidboot.serialno=')]
    serials=sorted(set(serials+platform_values('serialno')))
    if not serials:
        serials=[Path('/proc/device-tree/serial-number').read_bytes().rstrip(b'\0').decode('ascii')]
    must(len(serials)==1 and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{1,127}',serials[0]),'no unique serial')
    must(rescue_serial is None or serials==[rescue_serial],'SSH device differs from USB')
    if rescue_serial is not None:check_system(text('/proc/cmdline'),True)
    if apply:
        must(not os.path.lexists('/var/lib/spacewar-r2/attempt'),'old R2 confirmation attempt')
        for path in ('/usr/bin/python3','/usr/bin/systemctl','/usr/bin/loginctl','/usr/bin/findmnt','/usr/sbin/blkid'):
            must(os.access(path,os.X_OK),'missing '+path)
        must(not os.path.lexists('/etc/spacewar-growth-in-progress'),'unfinished filesystem growth')
        os.umask(0o077)
        ROOT.mkdir(mode=0o700,exist_ok=True)
        st=ROOT.lstat()
        must(stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o077,'unsafe service directory')
        must(not os.path.lexists(ROOT/'attempt'),'unresolved confirmation attempt')
        for path,data in ((ROOT/'tag',tag.encode()),(ROOT/'trial.py',script),(ROOT/'baseline',pin.encode()),
                          (ROOT/'roles.json',json.dumps(roles,sort_keys=True).encode()),(Path('/etc/systemd/system')/UNIT,SERVICE)):
            if os.path.lexists(path):must(read_regular(path,65536)==data,'different previous installation')
            else:put(path,data)
        old=Path('/etc/systemd/system/spacewar-r2.service')
        if old.exists():
            must(b'ConditionKernelCommandLine=spacewar.recovery=r2' in read_regular(old),'unknown R2 service')
            run(['/usr/bin/systemctl','disable',old.name])
        run(['/usr/bin/systemctl','daemon-reload'])
        run(['/usr/bin/systemctl','enable',UNIT])
        must(run(['/usr/bin/systemctl','is-enabled',UNIT]).strip()=='enabled','service not enabled')
    return [current,staged,abl,serials[0]]

def trial_plan(pin):
    must(set(platform_values('slot_suffix'))<={'_a'},'conflicting A platform slot')
    return plan(trial=pin,roles=json.loads(read_regular(ROOT/'roles.json')),tag=read_regular(ROOT/'tag').decode('ascii'))

def save_seed(tag):
    ds,where=inventory(BOOT_MIB)
    blob=boot_a_bytes(ds,where,R3_SIZE,tag)
    must(sha(blob)==R3_SHA,'R3 seed mismatch')
    path=ROOT/'seed.img'
    if not os.path.lexists(path):put(path,blob)
    must(read_regular(path,R3_SIZE)==blob,'R3 seed readback failed')

def confirm_trial():
    cmd=text('/proc/cmdline')
    tag=read_regular(ROOT/'tag').decode('ascii')
    bound_profile(cmd,tag)
    pin=read_regular(ROOT/'baseline').decode('ascii')
    must(re.fullmatch('[0-9a-f]{64}',pin),'invalid B baseline')
    # Wait for graphical login only; never retry a GPT operation.
    for _ in range(120):
        try:health(slot='a',tag=tag);break
        except (Refused,subprocess.CalledProcessError):time.sleep(5)
    else: raise Refused('no healthy GNOME session')
    fd=os.open('/run/spacewar-confirm-boot.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    with os.fdopen(fd,'rb') as lock:
        st=os.fstat(fd)
        must(stat.S_ISREG(st.st_mode) and st.st_uid==0 and not st.st_mode&0o077,'invalid lock')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        must(not any(os.path.lexists(ROOT/n) for n in ('attempt','confirmed')),'prior R3 confirmation, do not retry')
        binary=pinned_binary()
        state,expected=trial_plan(pin)
        must(state['targets'] and 'boot_a' in state['targets'] and all(n.endswith('_a') for n in state['targets']),'not pending A')
        time.sleep(10)
        must(trial_plan(pin)[0]==state and pinned_binary()==binary,'state changed')
        must(all(text(node/'state').strip()=='not attached' for node in Path('/sys/class/udc').iterdir()),
             'disconnect USB before native boot')
        save_seed(tag)
        put(ROOT/'attempt',state['boot'].encode())
        verify_operation(binary,expected,slot='a')
        put(ROOT/'confirmed',state['boot'].encode())
        print('R3 confirmed; GPT matches exact plan')

def wait_boot_partitions():
    # udev may still be recreating UFS partition nodes after a GPT change.
    run(['/usr/bin/udevadm','wait','--settle','--timeout=8',
         *(str(L/(base+'_'+slot)) for base in BOOT_MIB for slot in 'ab')])

def retire_trials(units=Path('/etc/systemd/system')):
    # Keep the seed, receipts, rollback journal and all boot media intact.
    import tempfile
    confirmed=read_regular(ROOT/'confirmed')
    must(confirmed and confirmed==read_regular(ROOT/'attempt'),'incomplete trial')
    must(sha(read_regular(ROOT/'seed.img',R3_SIZE))==R3_SHA,'invalid seed')
    must(not os.path.lexists(ROOT.with_name('spacewar-r2')/'attempt'),'unresolved R2 trial')
    paths=[]
    for version in ('r2','r3'):
        unit=units/('spacewar-'+version+'.service')
        if not os.path.lexists(unit):continue
        script=ROOT.with_name('spacewar-'+version)/'trial.py'
        st=script.parent.lstat()
        must(stat.S_ISDIR(st.st_mode) and st.st_uid==os.geteuid() and not st.st_mode&0o022,'unsafe trial directory')
        body=read_regular(unit)
        must(b'ConditionKernelCommandLine=spacewar.recovery='+version.encode() in body.splitlines()
             and b'ExecStart=/usr/bin/python3 -IB '+bytes(script) in body.splitlines(),'different trial unit')
        must(run(['/usr/bin/systemctl','show',unit.name,'-p','ActiveState','--value']).strip()
             in ('inactive','failed'),'trial still running')
        read_regular(script,65536)
        paths.append((unit,script))
    if not paths:return
    archive=Path(tempfile.mkdtemp(prefix='retired-',dir=ROOT))
    for unit,script in paths:
        if run(['/usr/bin/systemctl','show',unit.name,'-p','ActiveState','--value']).strip()=='failed':
            run(['/usr/bin/systemctl','reset-failed',unit.name])
        run(['/usr/bin/systemctl','disable',unit.name])
        unit.rename(archive/unit.name)
        script.rename(archive/(unit.stem+'.py'))
    run(['/usr/bin/systemctl','daemon-reload'])
    return archive.name

def confirmation_result():
    for _ in range(45):
        if os.path.lexists(ROOT/'confirmed'):break
        if run(['/usr/bin/systemctl','show',UNIT,'-p','ActiveState','--value']).strip()=='failed':break
        time.sleep(2)
    if os.path.lexists(ROOT/'confirmed'):
        confirmed=read_regular(ROOT/'confirmed')
        must(confirmed and confirmed==read_regular(ROOT/'attempt'),'incomplete trial confirmation')
        wait_boot_partitions()
        return
    if os.path.lexists(ROOT/'attempt'):
        raise Refused('R3 write attempted without verified completion. Preserve GPT and do not retry')
    raise Refused('No R3 write marker. Check sudo journalctl -b -u '+UNIT+' before proceeding')

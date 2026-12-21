#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""One-time migration: Debian #10 B -> R3 A, with the original B as fallback."""
import argparse, base64, hashlib, os, re, sys, tempfile, zipfile
from pathlib import Path


def build(output,image,boot_b,host='192.0.2.1',alias='192.0.2.2'):
    from ipaddress import IPv4Address
    host,alias=map(IPv4Address,(host,alias))
    here=Path(__file__).resolve().parent
    if not re.fullmatch('[0-9a-f]{64}',boot_b):raise ValueError('boot_b digest')
    source,sep,_=(here/'spacewar-confirm-boot').read_text().partition('def main():')
    if not sep:raise ValueError('unexpected verifier layout')
    source+=(here/'trial-r3.py').read_text()
    if len(source.encode())>64000:raise ValueError('service payload too large')
    digest=re.search(r'^R3_SHA="([0-9a-f]{64})"$',source,re.M)[1]
    data=Path(image).read_bytes()
    if hashlib.sha256(data).hexdigest()!=digest:raise ValueError('not pinned R3')
    compile(source,'trial','exec')
    with zipfile.ZipFile(output,'x',compression=zipfile.ZIP_DEFLATED) as z:
        z.write(__file__,'__main__.py')
        z.writestr('receipt.py',(here/'prepare-r2.py').read_text().replace('@BOOT_B@',boot_b)
                   +f'\nR3={digest!r}\nHOST="{host}"\nALIAS="{alias}"\n')
        z.writestr('trial',source)
        z.writestr('R3',data)
        for name in ('host.py','preflight.py','phone.py'):z.write(here.parent/'probe'/name,name)


def personalized(data,tag,*,rescue=False):
    from receipt import require,R3
    require(hashlib.sha256(data).hexdigest()==R3 and re.fullmatch('[0-9a-f]{32}',tag),'bad R3 or trial ID')
    cmd=data[64:576].rstrip(b'\0')
    require(b'spacewar.recovery=r3' in cmd.split() and b'spacewar.trial' not in cmd and b'\0' not in cmd,'invalid R3 cmdline')
    cmd+=(b' spacewar.rescue=' if rescue else b' spacewar.trial=')+tag.encode('ascii')
    require(len(cmd)<512,'trial ID does not fit')
    return data[:64]+cmd.ljust(512,b'\0')+data[576:]


def rescue_boot(tools,home,data,tag,expected=None):
    from host import lines,serial_rows
    from preflight import fastboot_report
    from receipt import require
    devices=serial_rows(tools.call('fastboot','devices'),adb=False)
    require(len(devices)==1,'connect one Spacewar in Fastboot')
    serial=devices[0][0]
    require(expected is None or serial==expected,'USB serial differs from Debian')
    state,status=fastboot_report(tools,recovery=True,expected_serial=serial)
    require(status=='b-already-active' and state['has_slot']['boot']=='yes','unsafe B')
    require(sys.stdin.isatty() and input('Boot R3 in RAM on '+serial+'? Automatic repair may write userdata. Type R3: ')=='R3','cancelled')
    with tempfile.TemporaryDirectory(dir=home) as d:
        image=Path(d)/'rescue.img';image.write_bytes(personalized(data,tag,rescue=True))
        require(fastboot_report(tools,recovery=True,expected_serial=serial)==(state,status),'USB state changed')
        result=tools.call('fastboot','-s',serial,'boot',str(image),timeout=120)
        rows=lines(result)
        require(not result.code and not any(re.search('(?i)FAILED|error:',x) for x in rows) and
                any(re.fullmatch(r'Booting\s+OKAY(?:\s+\[.*\])?',x) for x in rows),'RAM boot not confirmed')
    input('Disconnect USB. Log in to GNOME, wait for Wi-Fi, then press Enter here: ')
    return serial


def arm(host,pin,sums,source,apply,tag,rescue_serial=None):
    from receipt import ALIAS,collect,require
    script=source+b'\nconfirm_trial()\n'
    # Reconstruct the installed script from the exact verified package, never from a remote path.
    payload=source+f'''
try:
    result=prepare_trial({pin!r},{sums!r},{script!r},{apply!r},{tag!r},{rescue_serial!r})
    print('NP1='+json.dumps(result))
except (Refused,OSError,ValueError,subprocess.SubprocessError) as e:
    sys.exit('STOP: '+str(e))
'''.encode()
    import zlib
    request=b'import zlib,base64;exec(zlib.decompress(base64.b64decode('+repr(base64.b64encode(zlib.compress(payload))).encode()+b')))'
    current,staged,abl,serial=collect(host,request,ALIAS)
    require(current==pin and type(staged) is bool and type(abl) is bool and
            isinstance(serial,str) and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{1,127}',serial),'invalid device receipt')
    return serial,staged,abl


def deploy(tools,home,serial,staged,data,tag):
    from host import lines,serial_rows
    from preflight import fastboot_report
    from receipt import require
    data=personalized(data,tag)
    folder=home/'np1-r3'
    require(staged or not os.path.lexists(home/'np1-r2/boot-a.attempt'),'unresolved old write')
    def scan():
        state,status=fastboot_report(tools,recovery=True,expected_serial=serial)
        require(status=='b-already-active' and state['has_slot']['boot']=='yes','expected healthy active B')
        return state
    before=scan()
    require(staged or before['boot_slots']['a']=={'successful':'yes','unbootable':'no'},'unexpected A')
    require(sys.stdin.isatty() and input('Replace A boot chain, select A, arm automatic confirmation on '+serial+'? Type TRIAL A: ')=='TRIAL A','cancelled')
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        image=Path(tmp)/'r3.img';image.write_bytes(data)
        require(scan()==before,'device state changed')
        with (folder/'trial.attempt').open('x') as f:
            f.write(serial+'\n');f.flush();os.fsync(f.fileno())
        fd=os.open(folder,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
        ops=[('flash','boot_a',str(image))]
        ops.extend([('erase','vendor_boot_a'),('erase','dtbo_a'),('set_active','a')])
        # Only the original migration can erase Android companion partitions.
        for op in ops:
            require(serial_rows(tools.call('fastboot','devices'),adb=False)==[(serial,'fastboot')],'USB changed')
            print(*op[:2],flush=True)
            res=tools.call('fastboot','-s',serial,*op,timeout=120)
            rows=lines(res)
            action={'flash':'Writing','erase':'Erasing','set_active':'Setting current slot to'}[op[0]]
            pattern=rf'''(?i){action}\s+['"]?{op[1]}['"]?\s+OKAY\b'''
            require(not res.code and not any(re.search('(?i)FAILED|error:',x) for x in rows)
                    and any(re.fullmatch(pattern+r'.*',x) for x in rows),'unconfirmed '+op[0])
            if op[0]!='set_active':scan()
        after,status=fastboot_report(tools,recovery=True,expected_serial=serial)
        require(status=='a-trial-pending' and 1<=after['a_retries']<=7,'trial state not confirmed')
        print('TRIAL A READY. Disconnect USB. Select START. Log in to GNOME within 10 min.')


def main():
    from host import Tools,add_options
    from receipt import ALIAS,HOST,require,saved,R3
    parser=argparse.ArgumentParser(allow_abbrev=False);add_options(parser)
    parser.add_argument('--ip',default=HOST)
    parser.add_argument('--check-local',action='store_true',help='Verify the kit and offline backups without SSH or USB')
    parser.add_argument('--retire',action='store_true',help='Archive the one-shot installer units after verified migration')
    parser.add_argument('--backup',type=Path,help='Directory with the six original boot images')
    parser.add_argument('--enable-ab',action='store_true',help='Authorize future signed A/B rotations after a verified trial')
    parser.add_argument('--apply',action='store_true');parser.add_argument('--return-b',action='store_true')
    parser.add_argument('--rescue',action='store_true',help='Start with temporary R3 over USB before SSH; requires --apply')
    parser.add_argument('--ram-only',action='store_true',help='Test R3 via fastboot boot only. Automatic ext4 repair may write userdata.')
    parser.add_argument('--from-ram',action='store_true',help='Continue in the verified --ram-only session without a second RAM boot')
    args=parser.parse_args();home=Path.home();folder=home/'np1-r3'
    require(not args.retire or (os.path.lexists(folder/'trial.attempt') and not any(
        (args.apply,args.return_b,args.ram_only,args.from_ram,args.rescue,args.enable_ab,args.check_local))),
        '--retire requires an existing trial and no other operation')
    require(not args.from_ram or not (args.ram_only or args.check_local or args.return_b or args.rescue or args.enable_ab),
            'incompatible --from-ram options')
    require(not args.ram_only or not (args.apply or args.check_local or args.return_b or args.rescue),
            '--ram-only cannot be combined with another operation')
    require(not args.check_local or not (args.apply or args.return_b or args.rescue),'local check only')
    require(not args.enable_ab or (args.apply and not args.return_b),'--enable-ab requires --apply and a verified trial')
    backups=[args.backup] if args.backup else list(home.glob('np1-backup.*/boot'))
    require(len(backups)==1,'select the original backup with --backup')
    pin,sums=saved(home,backups[0])
    with zipfile.ZipFile(sys.argv[0]) as z:data=z.read('R3');source=z.read('trial')
    require(hashlib.sha256(data).hexdigest()==R3,'wrong R3 image')
    if args.check_local:
        compile(source,'trial','exec')
        print('R3 and six original backups match. No SSH or USB access.')
        return
    tools=Tools(args)
    if not args.retire:tools.executable('fastboot')
    require(not os.path.lexists(home/'np1-r2/trial.attempt'),'old R2 attempt; check current slot')
    if args.apply or args.ram_only:folder.mkdir(mode=0o700,exist_ok=True)
    if os.path.lexists(folder):
        st=folder.lstat()
        require(not folder.is_symlink() and folder.is_dir() and st.st_uid==os.getuid() and not st.st_mode&0o077,'unsafe state directory')
    require(not args.rescue or (args.apply and not args.return_b and not os.path.lexists(folder/'trial.attempt')),'invalid rescue state')
    if args.return_b:
        import phone
        args.action='return-b';args.tools=tools;args.baseline_b=pin
        args.serial=(folder/'trial.attempt').read_text().strip()
        return phone.main(args)
    prior=os.path.lexists(folder/'trial.attempt')
    receipt=folder/'ram.ok'
    if args.ram_only:
        require(not prior and not os.path.lexists(home/'np1-r2/boot-a.attempt'),'unresolved trial')
        tag=os.urandom(16).hex()
        serial,_,_=arm(args.ip,pin,sums,source,False,tag)
        input('B verified. Shut down Debian normally. Enter Fastboot, connect USB to HONOR, then press Enter: ')
        rescue_boot(tools,home,data,tag,expected=serial)
        arm(args.ip,pin,sums,source,False,tag,serial)
        with tempfile.NamedTemporaryFile(dir=folder,delete=False) as f:
            f.write((tag+' '+serial).encode('ascii'));f.flush();os.fsync(f.fileno())
        os.replace(f.name,receipt)
        print('R3 RAM / GNOME OK. Boot images unchanged. No slot selected or confirmed.')
        return
    rescue_serial=None
    if args.from_ram:
        require(not prior and not receipt.is_symlink() and receipt.is_file() and receipt.stat().st_size<=161,
                'missing RAM receipt or existing trial')
        ram_tag,rescue_serial=receipt.read_text('ascii').split()
        require(re.fullmatch('[0-9a-f]{32}',ram_tag) and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{1,127}',rescue_serial),
                'invalid RAM receipt')
    if not args.apply and not prior:print('Read-only check. No service install or Fastboot writes.',flush=True)
    if args.apply and not prior and not args.rescue:
        print('Replaces boot_a, ERASES vendor_boot_a and dtbo_a, then activates A. Android A will no longer boot.')
        require(sys.stdin.isatty() and input('Install one-shot root service on Debian for A confirmation? Type ARM: ')=='ARM','cancelled')
    # Reuse the ID only before any Fastboot write (e.g. cancelled USB prompt).
    pending=folder/'pending.id'
    tag=ram_tag if args.from_ram else os.urandom(16).hex()
    if prior:require(os.path.lexists(pending),'missing original trial ID')
    if args.apply or prior:
        if os.path.lexists(pending):
            require(not pending.is_symlink() and pending.is_file() and pending.stat().st_size==32,'invalid pending ID')
            saved_tag=pending.read_text('ascii')
            require(not args.from_ram or saved_tag==tag,'another trial already prepared')
            tag=saved_tag
        else:
            with pending.open('x') as f:
                f.write(tag);f.flush();os.fsync(f.fileno())
    personalized(data,tag)
    if not prior:
        if args.rescue:
            require(not os.path.lexists(home/'np1-r2/boot-a.attempt'),'unresolved old write')
            rescue_serial=rescue_boot(tools,home,data,tag)
            print('Next: prepare A. TRIAL A replaces boot_a and erases vendor_boot_a and dtbo_a; Android A will no longer boot.')
            require(input('Install one-shot root service for A confirmation? Type ARM: ')=='ARM','cancelled')
        serial,staged,abl=arm(args.ip,pin,sums,source,args.apply,tag,rescue_serial)
        require(rescue_serial in (None,serial),'wrong device')
        print('B verified. Legacy R2 staged:',staged,'B cmdline suffix:',abl)
        if not abl:print('No B suffix. Using per-install R3 ID + boot_a readback, GPT and saved B.')
        if not args.apply:return
        require(staged or not os.path.lexists(home/'np1-r2/boot-a.attempt'),'unresolved old write')
        input('Enter Fastboot on this Nothing, connect USB to HONOR, then press Enter: ')
        deploy(tools,home,serial,staged,data,tag)
        input('After GNOME login, press Enter here for the confirmation result: ')
    else:
        print('Existing trial: verify result without repeating Fastboot.')
    from receipt import collect
    status=source+f'\nexpected_tag={tag!r}\nenable={args.enable_ab!r}\nretire={args.retire!r}\nexpected_pin={pin!r}\n'.encode()+b'''
try:
    boot=text('/proc/sys/kernel/random/boot_id').strip()
    must(read_regular(ROOT/'tag').decode('ascii')==expected_tag,'different trial installation')
    bound_profile(text('/proc/cmdline'),expected_tag)
    confirmation_result()
    must(read_regular(ROOT/'baseline').decode()==expected_pin,'unexpected B baseline')
    state,_=trial_plan(expected_pin)
    must(not state['targets'] and state['boot']==boot,'not confirmed')
    if retire:
        print('Installer archive:',retire_trials() or 'already retired')
    if enable:
        if not os.path.lexists(ROOT/'enable-ab'):put(ROOT/'enable-ab',expected_tag.encode())
        must(read_regular(ROOT/'enable-ab')==expected_tag.encode(),'different A/B activation')
    print('NP1='+json.dumps(state['baseline']))
except (OSError,Refused,ValueError,subprocess.SubprocessError) as e:
    sys.exit('STOP: '+str(e))
'''
    import zlib
    request=b'import zlib,base64;exec(zlib.decompress(base64.b64decode('+repr(base64.b64encode(zlib.compress(status))).encode()+b')))'
    require(collect(args.ip,request,ALIAS)==pin,'B changed')
    print('A CONFIRMED / B MATCHES')
    if args.enable_ab:print('A/B rotation authorized')


if __name__=='__main__':
    if not zipfile.is_zipfile(sys.argv[0]):build(*sys.argv[1:])
    else:
        from host import HostError
        os.umask(0o077)
        try:main()
        except (ValueError,TypeError,KeyError,OSError,HostError,EOFError,KeyboardInterrupt) as e:
            warning='; no automatic retry. Do not reboot after a possible partial write.' if os.path.lexists(Path.home()/'np1-r3/trial.attempt') else ''
            sys.exit('STOP: '+str(e)+warning)

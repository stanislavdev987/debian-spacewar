#!/usr/bin/env python3
"""Build or run the HONOR boot_a stager. No slot switch, erase or reboot."""
import argparse, hashlib, os, re, sys, tempfile, zipfile
from pathlib import Path


def build(output,boot_b):
    here=Path(__file__).resolve().parent
    if not re.fullmatch('[0-9a-f]{64}',boot_b): raise ValueError('expected full boot_b digest')
    with zipfile.ZipFile(output,'x',compression=zipfile.ZIP_DEFLATED) as z:
        z.write(__file__,'__main__.py')
        z.writestr('receipt.py',(here/'prepare-r2.py').read_text().replace('@BOOT_B@',boot_b))
        for name in ('host.py','preflight.py'): z.write(here.parent/'probe'/name,name)


def stage(tools,home,image,apply):
    from host import lines,serial_rows
    from preflight import fastboot_report
    from receipt import R2,require,saved
    saved(home,home/'np1-backup.example/boot')
    require(not image.is_symlink() and image.is_file() and image.stat().st_size==14913536,'expected R2 image')
    data=image.read_bytes()
    require(hashlib.sha256(data).hexdigest()==R2,'R2 checksum mismatch')
    devices=serial_rows(tools.call('fastboot','devices'),adb=False)
    require(len(devices)==1,'connect only the intended phone')
    serial=devices[0][0]
    def scan():
        state,status=fastboot_report(tools,recovery=True,expected_serial=serial)
        require(status=='b-already-active' and state['has_slot']['boot']=='yes','expected healthy active B in bootloader')
        return state
    before=scan()
    require(before['boot_slots']['a']=={'successful':'yes','unbootable':'no'},'unexpected initial A state')
    print('R2 -> boot_a only. Current slot B. No activation or reboot.')
    if not apply:return
    require(sys.stdin.isatty() and input('Replace original boot_a on '+serial+'? Type FLASH A: ')=='FLASH A','cancelled')
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        private=Path(tmp)/'r2.img'
        private.write_bytes(data)
        require(scan()==before,'device state changed')
        # Keep the intent after any ambiguous result: no automatic retry.
        with (home/'np1-r2/boot-a.attempt').open('x') as f:
            f.write(R2+'\n');f.flush();os.fsync(f.fileno())
        result=tools.call('fastboot','-s',serial,'flash','boot_a',str(private),timeout=120)
        reply=lines(result)
        require(not result.code and not any(re.search(r'(?i)FAILED|error:',s) for s in reply)
                and any(re.search(r"(?i)Writing\s+['\"]?boot_a['\"]?\s+OKAY\b",s) for s in reply),
                'boot_a write not confirmed; do not repeat or activate A')
        scan()
        print('Fastboot reported boot_a written. B still selected. No readback.')


if __name__=='__main__':
    if not zipfile.is_zipfile(sys.argv[0]):
        build(*sys.argv[1:])
    else:
        from host import Tools,HostError,add_options
        parser=argparse.ArgumentParser(allow_abbrev=False)
        add_options(parser);parser.add_argument('--apply',action='store_true')
        args=parser.parse_args()
        os.umask(0o077)
        try: stage(Tools(args),Path.home(),Path(sys.argv[0]).resolve().with_name('np1-r2.img'),args.apply)
        except (OSError,ValueError,HostError,EOFError,KeyboardInterrupt) as e:
            sys.exit('STOP: '+str(e)+'; do not retry automatically or activate A')

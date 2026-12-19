#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build a read-only Termux zipapp; the backup stays on HONOR."""
import hashlib, ipaddress, json, os, re, subprocess, sys, tempfile, zipfile
from pathlib import Path


def require(ok,why):
    if not ok: raise ValueError(why)


R2='4bd4439fd4ef60e14ebfc271fe3c47a219aa5256acb089c2c744ad154b3344d8'
BOOT_B='@BOOT_B@'


def build(output,boot_b):
    require(re.fullmatch("[0-9a-f]{64}",boot_b),"expected original boot_b SHA-256")
    source=Path(__file__).with_name('spacewar-confirm-boot').read_text()
    reader,sep,_=source.partition('def check_trial_image(')
    require(sep and 'os.O_RDWR' not in reader and 'os.O_WRONLY' not in reader,'unexpected reader layout')
    reader+='''
try:
    print("NP1="+json.dumps(backup_receipt()))
except (Refused,OSError,ValueError,subprocess.SubprocessError) as e:
    sys.exit("STOP: "+str(e))
'''
    audit,sep,_=source.partition('def verify_operation(')
    require(sep and 'os.O_RDWR' not in audit and 'os.O_WRONLY' not in audit,'unexpected audit layout')
    audit+="""
try:
    pinned_binary()
    state=check_saved(mode,pin,images)
    print('NP1='+json.dumps([mode,state['baseline'],state['targets']]))
except (Refused,OSError,ValueError,subprocess.SubprocessError) as e:
    sys.exit('STOP: '+str(e))
"""
    compile(audit,'audit','exec')
    compile(reader,'reader','exec')
    with zipfile.ZipFile(output,'x',compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('__main__.py',Path(__file__).read_text().replace('@BOOT_B@',boot_b))
        z.writestr('reader',reader)
        z.writestr('audit',audit)


def collect(host,reader,alias):
    import base64
    ip=ipaddress.IPv4Address(host)
    require(ip.is_private and not ip.is_loopback and not ip.is_unspecified,'invalid hotspot IP')
    payload=base64.b64encode(reader).decode('ascii')
    cmd=f'''sudo -p "[sudo] password: \n" /usr/bin/python3 -IB -c 'import base64;exec(base64.b64decode("{payload}"))' '''
    args=['ssh','-t','-o','StrictHostKeyChecking=yes','-o','HostKeyAlias='+str(ipaddress.IPv4Address(alias)),
          '-o','ConnectTimeout=10','spacewar@'+str(ip),cmd]
    with subprocess.Popen(args,stdout=subprocess.PIPE) as proc:
        rows=[]; failure=None
        for line in iter(proc.stdout.readline,b''):
            if line.startswith(b'NP1='): rows.append(line[4:])
            elif line.startswith(b'STOP: '):
                failure=line[6:].decode(errors='replace').strip() or 'remote refusal'
            else: print(line.decode(errors='replace').strip(),flush=True)
        code=proc.wait()
        require(not failure,failure)
        require(code==0 and len(rows)==1,'SSH / incomplete response')
    return json.loads(rows[0])


def backup_hashes(backup):
    require(backup.is_dir() and not backup.is_symlink(),'missing boot backup')
    sums={}
    for base,mib in [('boot',96),('dtbo',24),('vendor_boot',96)]:
        for slot in 'ab':
            name=base+'_'+slot
            path=backup/(name+'.img')
            require(not path.is_symlink() and path.is_file() and path.stat().st_size==mib<<20,'backup: '+name)
            with path.open('rb') as f:
                h=hashlib.sha256()
                for chunk in iter(lambda:f.read(1<<20),b''): h.update(chunk)
                sums[name]=h.hexdigest()
    require(sums['boot_b']==BOOT_B,'unexpected Debian B backup')
    return sums


def unique(pairs):
    obj=dict(pairs)
    require(len(obj)==len(pairs),'duplicate receipt field')
    return obj


def saved(home,backup):
    path=home/'np1-r2/rollback.json'
    require(not path.parent.is_symlink() and not path.is_symlink() and path.is_file()
            and path.stat().st_size<=4096,'missing or invalid receipt')
    record=json.loads(path.read_bytes(),object_pairs_hook=unique)
    require(isinstance(record,dict) and set(record)=={'scope','abl_cmdline_ok','baseline_b','images','candidate_sha256'}
            and record['scope']=='backup-only' and type(record['abl_cmdline_ok']) is bool
            and record['candidate_sha256']==R2,'unexpected receipt')
    pin=record['baseline_b']
    require(isinstance(pin,str) and re.fullmatch('[0-9a-f]{64}',pin),'bad B fingerprint')
    sums=backup_hashes(backup)
    require(record['images']==sums,'offline backup changed')
    return pin,sums


def audit_saved(home,backup,reader,host,alias,mode):
    require(mode in ('before-a','trial-a','returned-b'),'unknown mode')
    if mode=='before-a':
        image=Path(sys.argv[0]).resolve().with_name('np1-r2.img')
        require(not image.is_symlink() and image.is_file() and image.stat().st_size==14913536
                and hashlib.sha256(image.read_bytes()).hexdigest()==R2,'wrong or missing R2 next to zipapp')
    pin,sums=saved(home,backup)
    # No receipt flag authorizes a switch. Always require fresh, native ABL evidence.
    prefix=f'mode,pin,images={mode!r},{pin!r},{sums!r}\n'.encode()
    label,live,targets=collect(host,prefix+reader,alias)
    require(label==mode and live==pin and isinstance(targets,list) and
            all(isinstance(t,str) and re.fullmatch('[a-z0-9_]+_'+('a' if mode=='trial-a' else 'b'),t)
                for t in targets) and (mode!='before-a' or not targets),'invalid audit reply')
    print(mode,'B matches; pending flags:',len(targets),'(read only)')


def prepare(home,backup,reader,host,alias):
    dest=home/'np1-r2'
    require(not os.path.lexists(dest),'~/np1-r2 exists; not replaced')
    sums=backup_hashes(backup)
    pin,live,image,abl=collect(host,reader,alias)
    require(type(abl) is bool,"invalid slot evidence")
    require(live==sums,'backup and phone differ')
    require(re.fullmatch('[0-9a-f]{64}',pin) and image==R2,'invalid receipt')
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        stage=Path(tmp)/'r2'
        stage.mkdir(mode=0o700)
        record={'scope':'backup-only','abl_cmdline_ok':abl,'baseline_b':pin,'images':sums,'candidate_sha256':image}
        with (stage/'rollback.json').open('x') as f:
            json.dump(record,f,sort_keys=True,indent=2)
            f.flush();os.fsync(f.fileno())
        stage.rename(dest)
    print('SAVED ~/np1-r2/rollback.json', 'ABL_OK' if abl else 'GPT_ONLY')


if __name__=='__main__':
    try:
        os.umask(0o077)
        if not zipfile.is_zipfile(sys.argv[0]):
            build(*sys.argv[1:])
        else:
            require(len(sys.argv) in (4,5),'usage: prepare.pyz BACKUP IP ORIGINAL_IP [before-a|trial-a|returned-b]')
            audit=len(sys.argv)==5
            with zipfile.ZipFile(sys.argv[0]) as z: reader=z.read('audit' if audit else 'reader')
            (audit_saved if audit else prepare)(Path.home(),Path(sys.argv[1]),reader,*sys.argv[2:])
    except (OSError,ValueError,TypeError,KeyError) as e:
        sys.exit('STOP: '+str(e))

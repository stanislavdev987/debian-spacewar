"""Non-distributable full-binary carrier build; requires exact stock RAW disposable fixture.

No production signing key, publisher, device or standalone user install entry.
The tested ARM64 images carry the reviewed runtime and an intentional lab PID1
interlock. Real package installation/boot-media activation is a separate,
composed native fixture using exactly the signed artifact bytes built here.
"""
from __future__ import annotations
import hashlib,os,re,stat,subprocess,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import authorize_transport as auth
import carrier,payload,early_power
C=Path(__file__).resolve().parent.parent
PY='python3.13'
READ_ENV={'PATH':'/usr/bin:/bin','LC_ALL':'C'}
PY_LEAF={'__future__','abc','argparse','ast','base64','bisect','bz2','calendar','codecs','collections','contextlib',
 'contextvars','copy','copyreg','ctypes','dataclasses','difflib','dis','email','encodings','enum','fnmatch','functools',
 'genericpath','gettext','glob','gzip','hashlib','heapq','hmac','importlib','inspect','io','ipaddress','json','keyword',
 'linecache','locale','lzma','ntpath','numbers','opcode','operator','os','pathlib','pickle','platform','posixpath',
 'pprint','quopri','queue','random','reprlib','re','select','selectors','secrets','shutil','signal','socket','stat','string',
 'struct','subprocess','sysconfig','tarfile','tempfile','textwrap','threading','token','tokenize','traceback','types',
 'typing','uuid','warnings','weakref','_weakrefset','_collections_abc','_opcode_metadata','_compression',
 '_compat_pickle','_threading_local','_pyio','_sitebuiltins','_strptime','zipfile'}
# The project uses SHA-256/512 via CPython's pinned built-in hashes, not TLS.
# Do not pull the large libcrypto DSO merely for optional _hashlib.
NORMAL_NOT_NEEDED={'email','tarfile','zipfile','quopri','calendar','pprint','queue','_pyio','sysconfig'}
EXT={'_bisect','_blake2','_bz2','_ctypes','_heapq','_lzma','_md5','_opcode','_posixsubprocess','_random',
     '_sha1','_sha2','_sha3','_socket','_struct','_uuid','array','binascii','fcntl','math','mmap','select',
     'zlib','_datetime','_decimal','unicodedata'}
NORMAL_CODE=('accept_runtime.py','accept_guard.py','accept_ui.py','production_entry.py','carrier.py','normal_shim.py','normal_reconcile.py','authorize_transport.py','abl_receipt.py','early_media.py','early_power.py','generation.py','baseline.py','source-profiles.json','mount_generation.py','runtime_layout.py')
STAGE_CODE=('accept_runtime.py','carrier.py','authorize_transport.py','abl_receipt.py','early_media.py','early_power.py','ffs_stage.py',
            'generation.py','baseline.py','source-profiles.json','mount_generation.py','runtime_layout.py',
            'offline_install.py','early_controller.py','install_status.py','production_entry.py','persistent_policy.py','stage_ready.py','stage_for_abl.py','payload.py','prepare_generations.py','stage.py','usb_device.py')
# LAB and PRODUCTION are deliberately not interchangeable. No program below
# reads process input or calls a hardware adapter from the generated PID1.
LAB_INIT=(b'#!/bin/busybox sh\n'
          b'/bin/busybox echo "SPACEWAR INTERNAL SOFTWARE FIXTURE - NOT A DEVICE INSTALLER"\n'
          b'while :; do /bin/busybox sleep 600; done\n')
def need(ok,reason):
    if not ok:raise ValueError(reason)
def data(root,p,*,empty_python=False):
    target=root/p
    resolved=target.resolve(strict=True)
    need(resolved.is_relative_to(root),'Runtime source link escaped verified tree')
    s=resolved.lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022 and (1 if not empty_python else 0)<=s.st_size<=24<<20 and
         (not empty_python or resolved.suffix=='.py'),
         'Unsafe immutable executable/runtime source: '+str(p))
    return resolved.read_bytes()
def arm64(blob,n):
    need(len(blob)>=64 and blob[:6]==b'\x7fELF\x02\x01' and blob[18:20]==b'\xb7\x00',
         'Non-ARM64 runtime object '+n)
def build_initrd(root,modules,original,kit,role,jail,verifier,challenge,config=None):
    need(role in {'normal','stage'} and os.uname().machine=='aarch64','Use native ARM64 exact root package fixture')
    need(root.resolve(strict=True)==root and root!=Path('/'),'Offline verified raw root only')
    items={}
    elf=[]
    def add(n,b,m):
        need(n not in items,'Duplicate runtime item')
        items[n]=(m,b)
        pp=Path(n).parent
        while pp.parts:
            items.setdefault(pp.as_posix(),(0o040755,b''))
            pp=pp.parent
    def binary(n,b):
        arm64(b,n);add(n,b,0o100755);elf.append((n,b))
    add('init',LAB_INIT,0o100755)
    add('tmp',b'',0o040755)
    add('etc/spacewar-lab-not-for-device',b'No device writer; never publish or use as installation.\n',0o100444)
    add('etc/spacewar-wrapper-key.asc',kit,0o100444)
    binary('bin/busybox',data(root,'usr/bin/busybox'))
    binary('usr/bin/'+PY,data(root,'usr/bin/'+PY))
    binary('usr/bin/sqv',verifier.read_bytes())
    libroot=root/'usr/lib/aarch64-linux-gnu'
    loader=data(root,'usr/lib/aarch64-linux-gnu/ld-linux-aarch64.so.1')
    binary('lib/ld-linux-aarch64.so.1',loader)
    # Packed runtime is explicitly curated; the exact packaged interpreter
    # imports and exercises this projection below, not host Python.
    pyroot=root/'usr/lib'/PY
    for q in sorted(pyroot.rglob('*.py')):
        rel=q.relative_to(pyroot)
        leaf=rel.parts[0].removesuffix('.py')
        if q.is_file() and (role=='stage' or leaf in PY_LEAF-NORMAL_NOT_NEEDED) and '__pycache__' not in q.parts:
            add(q.relative_to(root).as_posix(),data(root,q.relative_to(root),empty_python=True),0o100644)
    ext=(EXT if role=='stage' else EXT-{'_bz2','_lzma','_decimal','_uuid','unicodedata','_blake2','_sha3'})
    for p in sorted((root/'usr/lib'/PY/'lib-dynload').glob('*.so')):
        if p.name.split('.')[0] in ext:binary(p.relative_to(root).as_posix(),data(root,p.relative_to(root)))
    if role=='stage':
        need(config is not None and len(config)<8000,'Missing exact authenticated runtime transfer pins')
        add('etc/spacewar-stage.json',config,0o100444)
        for name,paths in {'mount':('usr/bin/mount',),'umount':('usr/bin/umount',),'cp':('usr/bin/cp',),
                           'findmnt':('usr/bin/findmnt',),'blkid':('usr/sbin/blkid','usr/bin/blkid'),
                           'e2fsck':('usr/sbin/e2fsck',),'dpkg':('usr/bin/dpkg',),
                           'dpkg-deb':('usr/bin/dpkg-deb',)}.items():
            match=next(x for x in paths if (root/x).is_file())
            binary('usr/bin/'+name,data(root,match))
        binary('usr/libexec/spacewar-dpkg-jail',jail.read_bytes())
        add('etc/spacewar-apt-release-key.asc',
            (C.parent/'apt'/'archive-key.asc').read_bytes(),0o100444)
        ff=(('usb/gadget/libcomposite',119569,'95b94737ad0ca18e560dc916b44885e0aec36e70f9ddc256a9788cf2a2fb8531'),
            ('usb/gadget/function/usb_f_fs',76385,'4b5d695436317d267cbdf7b85f76d9210684314c95fa0a1a7da18c97d7b4755c'))
        for n,sz,want in (*early_power.MODULES,*ff):
            rel=early_power.MODPATH+n+'.ko'
            b=data(modules,rel)
            arm64(b,rel)
            need(len(b)==sz and carrier.h(b)==want,'Signed hardware module bytes differ')
            add(rel,b,0o100644)
    if role=='normal':
        for name,paths in {'blkid':('usr/sbin/blkid','usr/bin/blkid'),'e2fsck':('usr/sbin/e2fsck',)}.items():
            match=next(x for x in paths if (root/x).is_file())
            binary('usr/bin/'+name,data(root,match))
    for n in (STAGE_CODE if role=='stage' else NORMAL_CODE):
        add('usr/lib/spacewar-cumulative/'+n,(C/n).read_bytes(),0o100644)
    # Ed25519 state is local and short-lived. Use the pinned Debian
    # libhogweed from this exact verified ARM64 root, not a local crypto module.
    lib='usr/lib/aarch64-linux-gnu/libhogweed.so.6'
    binary(lib,data(root,lib))
    # Resolve the actual ARM64 ELF DT_NEEDED closure using the verified parent
    # RAW packages; do not populate any host /lib or account credentials.
    import tempfile
    with tempfile.TemporaryDirectory(prefix='sw-inspect-elf-') as t:
        q=Path(t)/'elf'
        pos=0;seen={'libhogweed.so.6'}
        while pos<len(elf):
            n,b=elf[pos];pos+=1
            q.write_bytes(b)
            elfinfo=subprocess.check_output(['/usr/bin/readelf','-d',str(q)],text=True,env=READ_ENV)
            for lib in re.findall(r'\(NEEDED\).*?\[([A-Za-z0-9.+_-]+)\]',elfinfo):
                if lib in seen:continue
                seen.add(lib)
                if lib=='ld-linux-aarch64.so.1':continue
                rel=(libroot/lib).relative_to(root)
                binary('usr/lib/aarch64-linux-gnu/'+lib,data(root,rel))
    # Exercise the exact packaged ARM64 interpreter/loader and Python
    # dependency projection in an empty chroot. Do not invoke any user
    # startup, read host devices/FS, or run the qualified hardware entry.
    with tempfile.TemporaryDirectory(prefix='sw-lab-runtime-') as d:
        p=Path(d)
        for item,(m,b) in sorted(items.items()):
            x=p/item
            if stat.S_ISDIR(m):x.mkdir()
            else:x.write_bytes(b)
            x.chmod(stat.S_IMODE(m))
        probe=("import sys;sys.path.insert(0,'/usr/lib/spacewar-cumulative');"
               "import carrier,generation,mount_generation,runtime_layout,hashlib,uuid,array,mmap;assert hashlib.sha256(b'a').hexdigest()=='ca978112ca1bbdcafac231b39a23dc4da786eff8147c4e72b9807785afee48bb';")
        if role=='stage':
            probe+="import early_controller,authorize_transport,abl_receipt,stage_for_abl,stage_ready,production_entry;print('SPACEWAR_ARM64_STAGE_BUNDLED_PYTHON_OK')"
        else:probe+="import normal_shim,normal_reconcile,production_entry,abl_receipt;print('SPACEWAR_ARM64_NORMAL_BUNDLED_PYTHON_OK')"
        chosen='stage_for_fastboot' if role=='stage' else 'boot_normal'
        metadata_absence=("import sys;sys.path.insert(0,'/usr/lib/spacewar-cumulative')\n"
                          "from production_entry import "+chosen+"\n"
                          "try:\n "+chosen+"()\n"
                          "except ValueError as e:\n"
                          " assert str(e)=='Only qualified A063 early PID1 with exact ARM64 kernel'\n"
                          " print('SPACEWAR_ACTUAL_PRODUCTION_ENTRY_REFUSED_MISSING_PHYSICAL_METADATA')\n"
                          "else:\n raise AssertionError('Production hardware gates unexpectedly opened')\n")
        probe+=";a=abl_receipt.fresh_session();assert abl_receipt.verify_ed25519(bytes.fromhex(a.public),b'x',bytes.fromhex(a.sign(b'x')));"
        sp=subprocess.run(['/usr/sbin/chroot',d,'/usr/bin/'+PY,'-ISB','-c',probe],
              env=READ_ENV,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=30)
        if sp.returncode:
            raise ValueError('Genuine bundled ARM64 runtime dependency check failed: '+sp.stderr[-3000:]+sp.stdout[-1000:])
        print(sp.stdout.strip(),flush=True)
        prod=subprocess.run(['/usr/sbin/chroot',d,'/usr/bin/'+PY,'-ISB','-c',metadata_absence],
              env=READ_ENV,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=30)
        if prod.returncode:raise ValueError('Genuine production-entry refusal failed: '+prod.stderr[-3000:])
        print(prod.stdout.strip(),role,flush=True)
        challenge_body,sig,fingerprint=challenge
        (p/'challenge').write_bytes(challenge_body)
        (p/'challenge.sig').write_bytes(sig)
        tool=subprocess.run(['/usr/sbin/chroot',d,'/usr/bin/sqv','--keyring','/etc/spacewar-wrapper-key.asc',
                             '--signature-file','/challenge.sig','/challenge'],check=True,
                            env=READ_ENV,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                            text=True,timeout=25)
        need(tool.stdout.strip()==fingerprint,'Exact packed ARM64 OpenPGP runtime did not authenticate challenge')
        print('SPACEWAR_ARM64_BUNDLED_DETACHED_SIGNATURE_OK',role,flush=True)
        if role=='normal':
            for binary,flag in (('blkid','-V'),('e2fsck','-V')):
                subprocess.run(['/usr/sbin/chroot',d,'/usr/bin/'+binary,flag],env=READ_ENV,
                    check=True,timeout=20,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            print('SPACEWAR_ARM64_BUNDLED_NORMAL_MEDIA_TOOLS_OK',flush=True)
    rd=carrier.canonical_initrd((n,m,b) for n,(m,b) in items.items())
    print('SPACEWAR_FULL_ARM64_LAB_INITRD_MEASURED',role,len(rd),len(items),len(elf),flush=True)
    ans=carrier.build_boot(original,rd,role)
    if role=='normal':need(len(ans)<=auth.NORMAL_LIMIT,
            'Normal image exceeds safe permanent B envelope: '+str(len(ans)))
    return ans

class LabSigner:
    def __init__(self,folder):
        self.folder=Path(folder)
        self.home=self.folder/'gnupg';self.home.mkdir(mode=0o700)
        self.env={**READ_ENV,'HOME':str(self.home),'GNUPGHOME':str(self.home)}
        self.gpg('--quick-generate-key','Isolated spacewar CI lab <qa@example.invalid>','ed25519','sign','1d')
        self.fpr=next(l.split(':')[9] for l in self.gpg('--with-colons','--fingerprint').decode().splitlines() if l.startswith('fpr:'))
        need(self.fpr!=payload.PRIMARY,'Refuse production key')
        self.pub=self.gpg('--armor','--export',self.fpr)
    def gpg(self,*args):
        return subprocess.run(['/usr/bin/gpg','--batch','--pinentry-mode','loopback','--passphrase','',*args],
            check=True,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,env=self.env,timeout=30).stdout
    def sign(self,data,n):
        path=self.folder/n
        path.write_bytes(data)
        return self.gpg('--output','-','--detach-sign',str(path))
def pack(root,modules,original,cap,jail,verifier,signer):
    plain=('verified exact #12 original boot sha256 '+carrier.OFFICIAL_HASH+'\n').encode()
    challenge=(plain,signer.sign(plain,'runtime-challenge'),signer.fpr)
    normal=build_initrd(root,modules,original,signer.pub,'normal',jail,verifier,challenge)
    desc=auth.descriptor(normal)
    wire=carrier.pack_transport(cap,normal,desc,signer.sign(desc,'b-descriptor'))
    cfg=auth.configure(wire,signer.fpr,signer.pub,original,purpose='lab')
    stage=build_initrd(root,modules,original,signer.pub,'stage',jail,verifier,challenge,cfg)
    meta=carrier.make_manifest(stage,normal,wire,purpose='lab',release_key=payload.PRIMARY,kit_signer=signer.fpr)
    sig=signer.sign(meta,'wrapper-manifest')
    carrier.verify_artifacts(meta,sig,signer.pub,'lab',payload.PRIMARY,signer.fpr,stage,normal,wire,original)
    print('SPACEWAR_COMPLETE_ARM64_LAB_WRAPPERS_SIGNATURE_AND_ROLE_OK',len(stage),len(normal),len(wire),
          carrier.h(stage),carrier.h(normal),carrier.h(wire),flush=True)
    return stage,normal,wire,cfg,meta,sig

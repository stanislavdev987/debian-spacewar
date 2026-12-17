#!/usr/bin/env python3
"""Measure a standalone ARM64 staging runtime + embedded capsule; emit no boot image."""
import gzip, hashlib, io, os, re, shutil, stat, struct, subprocess as sp, tarfile
from pathlib import Path
src=Path('tool-root').resolve(strict=True)
dst=Path('candidate-runtime-v5').resolve(strict=False)
assert not dst.exists()
dst.mkdir(mode=0o700)
base=Path('work-normalized')
toolnames=['python3.13','gzip','xz','zstd','sqv','e2fsck']
u=dst/'usr/bin';u.mkdir(parents=True)
libpath=dst/'usr/lib/aarch64-linux-gnu';libpath.mkdir(parents=True)
py=dst/'usr/lib/python3.13';shutil.copytree(src/'usr/lib/python3.13',py,symlinks=True,
                                       ignore=shutil.ignore_patterns('__pycache__','test','tests','tkinter','idlelib','turtledemo',
                                       'pydoc_data','xml','http','multiprocessing','asyncio','unittest','_pyrepl','turtle.py'))
dyn_keep={'_bz2','_lzma','_ctypes','_contextvars','_queue','resource','mmap','_uuid'}
for p in (py/'lib-dynload').glob('*.so'):
    if p.name.split('.')[0] not in dyn_keep:p.unlink()
for n in toolnames:
    shutil.copyfile(src/'usr'/('sbin' if n=='e2fsck' else 'bin')/n,u/n)
    (u/n).chmod(0o755)
dst.joinpath('lib').symlink_to('usr/lib')
boot=next(base.glob('spacewar-boot-7.2.9-spacewar50016600421_*.deb'))
kernel=next(base.glob('linux-image-spacewar-7.2.9-spacewar50016600421_*.deb'))
def tar(deb):
    return tarfile.open(fileobj=io.BytesIO(sp.check_output(['dpkg-deb','--fsys-tarfile',deb])),mode='r:')
with tar(boot) as t:
    for m in t:
        if m.name.endswith('/boot.img'):
            blob=t.extractfile(m).read()
            break
else_=None
assert hashlib.sha256(blob).hexdigest()=='1ad0c609ed4548949c4a4725c1dab786bed94beaabd8db90012a041e8a4a4765'
k,r,page,fmt=[struct.unpack_from('<I',blob,q)[0] for q in (8,16,36,40)]
assert page==4096 and fmt==2
s=page+k+(-k%page)
original=blob[s:s+r]
nspace=dst/'adsp-read-only-modules';nspace.mkdir()
modnames={'qcom_pd_mapper.ko','qcom_q6v5_pas.ko','qcom_common.ko','qcom_pil_info.ko','qcom_q6v5.ko','fsa4480.ko'}
with tar(kernel) as t:
    for m in t:
        name=m.name.rsplit('/',1)[-1]
        if m.isfile() and name in modnames:
            assert not (nspace/name).exists()
            (nspace/name).write_bytes(t.extractfile(m).read())
assert {p.name for p in nspace.iterdir()}==modnames
rh=rootlib=src/'usr/lib/aarch64-linux-gnu'
want=list(u.iterdir())+[p for p in py.rglob('*.so') if p.is_file()]
known={}
missing=set()
count=0
while want:
    p=want.pop()
    with p.open('rb') as f:
        assert f.read(6)==b'\x7fELF\x02\x01'
        f.seek(18);assert f.read(2)==b'\xb7\x00'
    count+=1
    dyn=sp.check_output(['readelf','-d',p],text=True)
    ph=sp.check_output(['readelf','-l',p],text=True)
    for interp in re.findall(r'Requesting program interpreter: (/lib/[a-zA-Z0-9._-]+)\]',ph):
        libname=interp.rsplit('/',1)[-1]
        q=rootlib/libname
        if not q.exists(): missing.add(libname);continue
        d=dst/'usr/lib'/libname
        if not d.exists():d.symlink_to('aarch64-linux-gnu/'+libname)
        if libname not in known:
            known[libname]=q
            shutil.copyfile(q,libpath/libname)
            (libpath/libname).chmod(0o755)
            want.append(libpath/libname)
    for soname in re.findall(r'Shared library: \[([A-Za-z0-9._+-]+)\]',dyn):
        if soname in known:continue
        q=rootlib/soname
        if not q.exists():missing.add(soname);continue
        known[soname]=q
        shutil.copyfile(q,libpath/soname)
        want.append(libpath/soname)
assert not missing, f'UNCLOSED ELF dependency: {missing}'
extra=dst/'sw11'
extra.mkdir()
shutil.copytree('capsule',extra/'capsule')
for name in ('reconstruct.py','transforms.py','guard.py','hardware-readonly.py'):
    shutil.copyfile(Path('code')/name,extra/name)
# Real state machine source leaves all hardware adapter calls disabled in this rehearsal.
j=Path('/workspace/scratch/2844b1b4f821/spacewar-offline-11-protocol/transaction-reference-v2.py')
if j.is_file():shutil.copyfile(j,extra/j.name)
# Real original BusyBox, original v2 initrd content/modules; avoid double counting here.
old=gzip.decompress(original)
def old_cpio(data):
    off=0
    paths=set()
    while data[off:off+6]==b'070701':
        h=[int(data[off+6+i*8:off+14+i*8],16) for i in range(13)]
        n=data[off+110:off+109+h[11]].decode('ascii')
        off=off+110+h[11];off+=-off%4
        off+=h[6];off+=-off%4
        if n=='TRAILER!!!':
            assert not any(data[off:])
            return paths
        assert n not in paths
        paths.add(n)
    raise ValueError('Unsafe original CPIO')
stock=old_cpio(old)
buf=bytearray();count2=0
def cpio(name,mode,contents):
    global count2
    count2+=1
    p=name.encode()+b'\0'
    fields=count2,mode,0,0,1,0,len(contents),0,1,0,0,len(p),0
    buf.extend(b'070701'+''.join(f'{x:08x}' for x in fields).encode()+p)
    buf.extend(b'\0'*(-len(buf)%4));buf.extend(contents);buf.extend(b'\0'*(-len(buf)%4))
for f in sorted(dst.rglob('*')):
    name=f.relative_to(dst).as_posix()
    st=f.lstat()
    assert name not in stock, 'Boot files changed by runtime overlay: '+name
    if stat.S_ISDIR(st.st_mode):cpio(name,stat.S_IFDIR|0o755,b'')
    elif f.is_symlink():cpio(name,stat.S_IFLNK|0o777,os.readlink(f).encode())
    elif f.is_file():cpio(name,stat.S_IFREG|(0o755 if (name.startswith('usr/bin/') or name.endswith('/ld-linux-aarch64.so.1')) else 0o644),f.read_bytes())
    else:raise ValueError(name)
cpio('TRAILER!!!',0,b'')
archive=gzip.compress(bytes(buf),compresslevel=6,mtime=0)
total=len(original)+len(archive)
margin=(15<<20)-total
ld=dst/'lib/ld-linux-aarch64.so.1'
assert ld.is_symlink() and (ld.stat().st_mode & 0o777)==0o755
print('EXACT_STAGING_TOOLS_CLOSURE',count,'ELF,',len(known),'SONAME files,',len(modnames),'signed ADSP/mux modules')
print('COMPRESSED_RAMDISK_COMPONENTS existing_exact_boot11=',len(original),'runtime_and_capsule=',len(archive),
      'total=',total,'bytes, margin_to_15MiB=',margin,flush=True)
print('NO_ANDROID_BOOT_EMITTED; size for staging runtime only; apply, power and physical boot remain separate',flush=True)
assert margin>0

#!/usr/bin/env python3 -I
"""Staging-only exact-build utility. No block paths, mounts, dpkg or boot in this module."""
import base64, contextlib, ctypes, email.parser, json, os, re, runpy, selectors
import stat, struct, subprocess as sp, sys, tempfile, time, zlib
from email.utils import parsedate_to_datetime
from hashlib import sha256
from pathlib import Path, PurePosixPath
P='E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A'
KEY_SHA='69f385856b8e37541e5d22a999b76a4945f24bfbe9de0abd79a1598cd3484045'
OLD='7.2.9-spacewar49972059687'
NEW='7.2.9-spacewar50016600421'
GEN='50020025288'
INRELEASE_SHA='e9631eb7700f484163b6cd63f0bc585706e9461a19a1cac3f6817dcbca0e5722'
PACKAGES_SHA='25a4c8afca95574414f3c2141cf0accc47fe6f23059b5e8da7a0fcc50fd58bb6'
SAFE=re.compile(r'[A-Za-z0-9._+~-]+')
HASH=re.compile(r'[0-9a-f]{64}')
KEYS={'linux-image-spacewar','spacewar-boot','spacewar-initramfs'}
MAX=128<<20
FL=os.O_NOFOLLOW|os.O_CLOEXEC
ENV={'PATH':'/usr/bin:/bin','LC_ALL':'C'}
def req(ok,s):
    if not ok: raise ValueError(s)
def sha(b):return sha256(b).hexdigest()
def exactkeys(obj,keys):
    req(type(obj) is dict and obj.keys()==set(keys),'Unexpected record keys')
def namesub(p,pattern):
    req(isinstance(p,str) and pattern.fullmatch(p),'Unsafe filename')
    return p
def exact_authority(cap, key, work):
    req(sha(key)==KEY_SHA,'Missing or changed pinned public APT key')
    kp=work/'release-key.asc'
    kp.write_bytes(key)
    req(sha((cap/'InRelease').read_bytes())==INRELEASE_SHA,'Not the immutable #11 InRelease')
    clear=work/'Release'
    sig=sp.check_output(['sqv','--keyring',kp,'--output',clear,'--cleartext',cap/'InRelease'],env=ENV,timeout=60)
    req(sig.decode().splitlines()==[P],'Wrong signed repository authority')
    r=email.parser.BytesParser().parsebytes(clear.read_bytes())
    req([r[k] for k in ('Origin','Suite','Architectures','Components','X-Spacewar-Generation')]==
        ['Debian-Spacewar','trixie-spacewar','arm64','main',GEN], 'Wrong exact #11 signed release')
    start,end=[parsedate_to_datetime(r[k]).timestamp() for k in ('Date','Valid-Until')]
    req(start-10<=time.time()<end and 0<end-start<=21*86400,'Expired or clock: do not use historical metadata')
    z=(cap/'Packages').read_bytes()
    (h,)= [l.split() for l in r['SHA256'].splitlines() if l.split()[2:]==['main/binary-arm64/Packages']]
    req(h[:2]==[PACKAGES_SHA,str(len(z))] and sha(z)==PACKAGES_SHA,'Unauthenticated exact Packages')
    out={}
    for s in z.split(b'\n\n'):
        if not s.strip():continue
        row=email.parser.BytesParser().parsebytes(s)
        p,v,a=[row[k] for k in ('Package','Version','Architecture')]
        if NEW.split('spacewar')[-1] not in v:continue
        n=f'{p}_{v}_{a}.deb'
        req(row['Filename']=='pool/main/'+namesub(n,SAFE) and a=='arm64' and n not in out,'Wrong package record')
        out[n]=(namesub(row['SHA256'],HASH),int(row['Size']))
    req(len(out)==13,'Expected 13 exact signed packages')
    return out
def safe_source(path):
    req(isinstance(path,str) and len(path)<=256 and '/'.join(PurePosixPath(path).parts)==path and
        all(p not in ('.','..') and SAFE.fullmatch(p) for p in path.split('/')),
        'Invalid path in public base recipe')
    r=re.escape(OLD)
    req(re.fullmatch(r'boot/(?:vmlinuz|config|initrd\.img)-'+r, path) or
        path.startswith((f'usr/lib/modules/{OLD}/',f'usr/lib/spacewar/boot/{OLD}/',
                         f'usr/lib/spacewar-initramfs/{OLD}/',
                         f'usr/share/doc/linux-image-spacewar-{OLD}/',
                         f'usr/share/doc/spacewar-boot-{OLD}/',
                         f'usr/share/doc/spacewar-initramfs-{OLD}/')) or
        re.fullmatch(r'usr/lib/spacewar-initramfs/(?:'+r+r'|initrd-'+r+r'\.gz)',path),
        'Source path outside approved base kernel/boot/initramfs closure: '+path)
    return path.split('/')
def rootread(rootfd,path,n,digest=None,admin=False):
    if admin:
        req(path in ('etc/spacewar-release','etc/apt/keyrings/spacewar.asc',
                     'var/lib/dpkg/status','var/lib/spacewar/apt/last'),'Unknown public authority path')
        parts=path.split('/')
    else:parts=safe_source(path)
    req(type(n) is int and 0<n<=MAX,'Recipe read cap')
    with contextlib.ExitStack() as xs:
        fd=rootfd
        for part in parts[:-1]:
            fd=os.open(part,os.O_RDONLY|os.O_DIRECTORY|FL,dir_fd=fd)
            xs.callback(os.close,fd)
        f=os.open(parts[-1],os.O_RDONLY|os.O_NONBLOCK|FL,dir_fd=fd)
        with os.fdopen(f,'rb') as s:
            pre=os.fstat(s.fileno())
            req(stat.S_ISREG(pre.st_mode) and pre.st_nlink==1 and not pre.st_mode&0o022 and
                0<pre.st_size<=n and (admin or pre.st_size==n),'Unsafe or mismatched installed source: '+path)
            b=s.read(n+1);post=os.fstat(s.fileno())
            req(len(b)==pre.st_size and (pre.st_dev,pre.st_ino,pre.st_size,pre.st_ctime_ns)==
                (post.st_dev,post.st_ino,post.st_size,post.st_ctime_ns),'Base changed during read')
        if digest is not None:req(sha(b)==namesub(digest,HASH),'Installed base bytes unknown: '+path)
        return b
def bounded(cmd,output_cap,*,input=None):
    req(type(output_cap) is int and 0<output_cap<=MAX,'Bad decoder output limit')
    with (tempfile.TemporaryFile() if input is not None else open(os.devnull,'rb')) as src:
        if input is not None:src.write(input);src.seek(0)
        with sp.Popen(cmd,env=ENV,stdin=src,stdout=sp.PIPE,stderr=sp.DEVNULL) as p:
            b=bytearray()
            finish=time.monotonic()+900
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(p.stdout,selectors.EVENT_READ)
                    while True:
                        left=finish-time.monotonic()
                        req(left>0 and selector.select(left),'Decoder timeout')
                        chunk=os.read(p.stdout.fileno(),min(65536,output_cap+1-len(b)))
                        if not chunk:break
                        b+=chunk
                        req(len(b)<=output_cap,'Decoder output budget exceeded')
                    req(p.wait(timeout=max(1,finish-time.monotonic()))==0,'Decoder error')
            finally:
                if p.poll() is None:
                    p.kill();p.wait(timeout=15)
    return bytes(b)
def zin(p,limit=MAX):
    return bounded(['zstd','-qd','--memory=256MB','-c',p],limit)
def read_regular(cap,name,maxsize):
    req(SAFE.fullmatch(name) and '..' not in name,'Unsafe capsule member')
    q=cap/name
    st=q.lstat()
    req(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and 0<st.st_size<=maxsize,'Capsule link/type/size rejected')
    return q
def from_gzip_plain(b,method,lev,h):
    req(method in ('gzip','zlib') and type(lev) is int and 1<=lev<=9 and re.fullmatch('[a-f0-9]{20}',h),'Unknown inner serialization')
    hdr=bytes.fromhex(h);req(hdr[:4]==b'\x1f\x8b\x08\x00','Unexpected gzip header');
    if method=='gzip':return hdr+bounded(['gzip','-n','-c','-'+str(lev)],MAX,input=b)[10:]
    c=zlib.compressobj(lev,zlib.DEFLATED,-15)
    return hdr+c.compress(b)+c.flush()+struct.pack('<II',zlib.crc32(b),len(b)&0xffffffff)
def extract_gzip(old,spans):
    # Old splice metadata is derived on-device from the independently pinned base tar bytes,
    # by the same pure transform as the CPU-only builder. Never executes guest programs.
    transform=runpy.run_path(str(Path(__file__).with_name('transforms.py')))['reversible_transform']
    return transform(old)
def read_old_tar(rootfd,cap,k,budget):
    head=bytearray(zin(cap/(k+'.tarhead.zst'),budget))
    refs=json.loads(zin(cap/(k+'.refs.zst'),512<<10))
    req(type(refs) is list and 0<len(refs)<=4096,'Invalid number of base file refs')
    end=0;seen=set()
    for pos,n,p,dig in refs:
        req(type(pos) is type(n) is int and end<=pos<pos+n<=len(head) and p not in seen,'Bad reference range or repeat')
        seen.add(p)
        req(not any(head[pos:pos+n]),'A base file reference must fill a zero region')
        head[pos:pos+n]=rootread(rootfd,p,n,dig)
        end=pos+n
    return bytes(head)
def package(rootfd,cap,item,w,limit):
    k=item['kind']
    exactkeys(item,['deb','kind','normalized','old_tar_sha256','old_tar_head_size_hint'])
    req(k in KEYS,'Unexpected delta type')
    budget=item['old_tar_head_size_hint']
    req(type(budget) is int and 0<budget<=MAX,'Wrong base tar size budget')
    old=read_old_tar(rootfd,cap,k,budget)
    req(sha(old)==namesub(item['old_tar_sha256'],HASH),'Reassembled old package tar is not exact')
    exactkeys(item['normalized'],['old','new'])
    oldn=extract_gzip(old,k)
    req(len(oldn)==item['normalized']['old'],'Unexpected normalized base length')
    pa=w/(k+'.base');pa.write_bytes(oldn)
    newn=bounded(['zstd','-qd','--memory=256MB','--patch-from='+str(pa),'-c',cap/(k+'.delta.zst')],
                 item['normalized']['new'])
    pa.unlink()
    req(len(newn)==item['normalized']['new'],'Normalized target length')
    rec=json.loads(zin(cap/(k+'.recipe.zst'),256<<10))
    exactkeys(rec,['recipe','ar_prefix','ar_tail','expected_deb_sha256'])
    req(rec['expected_deb_sha256']==limit[0],'Recipe is not authorized by signed Packages')
    tgt=bytearray();low=0
    req(type(rec['recipe']) is list and len(rec['recipe'])<=8,'Nested gzip count')
    for pos,size,packed,enc,h,name in rec['recipe']:
        req(type(pos) is type(size) is type(packed) is int and low<=pos<pos+size<=len(newn) and
            0<packed<=MAX and isinstance(name,str),'Nested gzip range')
        req(type(enc) is list and len(enc)==3,'Missing exact gzip recipe')
        tgt+=newn[low:pos];chunk=from_gzip_plain(newn[pos:pos+size],*enc)
        req(len(chunk)==packed and sha(chunk)==namesub(h,HASH),'Reencoded gzip bytes are not exact')
        tgt+=chunk;low=pos+size
    tgt+=newn[low:]
    p=base64.b64decode(rec['ar_prefix'],validate=True)
    t=base64.b64decode(rec['ar_tail'],validate=True)
    req(p.startswith(b'!<arch>\n') and t in (b'',b'\n') and len(p)<262144,'Invalid AR envelope')
    archive=p+bounded(['xz','-c','-4','-T+1','--no-adjust','--check=crc64'],limit[1],input=tgt)+t
    req(len(archive)==limit[1] and sha(archive)==limit[0],'Reencoded DEB is not the signed exact package')
    return archive
def installed(rootfd):
    req(rootread(rootfd,'etc/spacewar-release',64,admin=True)==b'SPACEDEB13\n','Not a verified Spacewar Debian root')
    d=rootread(rootfd,'var/lib/dpkg/status',8<<20,admin=True)
    records=[email.parser.BytesParser().parsebytes(a) for a in d.split(b'\n\n') if a.strip()]
    kversion=OLD.replace('-spacewar','+spacewar')+'-2'
    build=OLD.split('spacewar')[-1]
    expected={f'{name}-{OLD}':kversion for name in
              ('linux-image-spacewar','linux-dtb-spacewar','spacewar-initramfs','spacewar-boot')}
    expected.update(dict.fromkeys(('linux-image-spacewar','linux-dtb-spacewar','spacewar-initramfs','spacewar-boot-manager'),kversion))
    expected.update(dict.fromkeys(('spacewar-desktop','spacewar-hardware','spacewar-system'),'0.1.0-1+ci'+build))
    expected['spacewar-workstation']='0.1.1-1+ci'+build
    expected['spacewar-bootctrl']='0.2.2-3+ci'+build
    observed={}
    for r in records:
        n=r['Package']
        if n not in expected:continue
        req(n not in observed and r['Status']=='install ok installed'
            and r['Architecture']=='arm64','Unknown, duplicate or held baseline package: no stage applied')
        observed[n]=r['Version']
    req(observed==expected,'Unknown exact baseline package versions: no stage applied')
    try: h=rootread(rootfd,'var/lib/spacewar/apt/last',256,admin=True).decode().split()
    except FileNotFoundError: h=[]
    if h:req(len(h)==2 and re.fullmatch(r'[0-9]{10,18}',h[0]) and HASH.fullmatch(h[1]) and int(h[0])<=int(GEN),
             'Would roll back observed secure archive generation')
def main(root,cap,dest,manifest_sha):
    root,cap,dest=map(Path,(root,cap,dest))
    req(root.is_absolute() and cap.is_absolute() and dest.is_absolute() and root!=Path('/') and
        root.resolve(strict=True)==root and cap.resolve(strict=True)==cap and
        dest.parent.resolve(strict=True)==dest.parent and not os.path.lexists(dest) and
        not dest.is_relative_to(root) and not dest.is_relative_to(cap),'Unsafe staging locations')
    capdata=read_regular(cap,'capsule.json',256<<10).read_bytes()
    req(sha(capdata)==namesub(manifest_sha,HASH),'Untrusted capsule manifest bytes')
    m=json.loads(capdata)
    exactkeys(m,['format','base_abi','target_abi','generation','items','files'])
    req((m['format'],m['base_abi'],m['target_abi'],m['generation'])==('spacewar-offline11-delta-v1',OLD,NEW,GEN),
        'No exact supported baseline/target contract')
    req(type(m['files']) is dict and len(m['files'])<=30 and
        {p.name for p in cap.iterdir()}=={'capsule.json',*m['files']},'Capsule tree mismatch')
    total=0
    for p,r in m['files'].items():
        exactkeys(r,['sha256','size'])
        q=read_regular(cap,p,15<<20)
        data=q.read_bytes(); total+=len(data)
        req(len(data)==r['size'] and sha(data)==namesub(r['sha256'],HASH),'Capsule content mismatch')
    req(total+(256<<10) < 15<<20,'Capsule meets no checked RAM loader budget')
    rootfd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|FL)
    try:
        # No writes have been issued to installed root or any boot path.
        installed(rootfd)
        key=rootread(rootfd,'etc/apt/keyrings/spacewar.asc',128<<10,admin=True)
        with tempfile.TemporaryDirectory(prefix='.sw11-staging-',dir=dest.parent) as tmp:
            w=Path(tmp); out=w/'verified';out.mkdir(mode=0o700)
            manifest=exact_authority(cap,key,w)
            req(type(m['items']) is list and len(m['items'])==13,'Invalid item count')
            req({i['deb'] for i in m['items']}==manifest.keys(),'Wrong entire signed target closure')
            for item in m['items']:
                n=namesub(item['deb'],SAFE)
                if item['kind']=='literal':
                    exactkeys(item,['deb','kind'])
                    b=read_regular(cap,n,15<<20).read_bytes()
                else:
                    b=package(rootfd,cap,item,w,manifest[n])
                h,expected=manifest[n]
                req(len(b)==expected and sha(b)==h,'Literal or reconstructed package differs from signed exact package')
                with (out/n).open('xb') as f:
                    f.write(b);f.flush();os.fsync(f.fileno())
                print('VERIFIED_STAGE_PACKAGE',n,h,flush=True)
            fd=os.open(out,os.O_RDONLY|os.O_DIRECTORY|FL)
            try:os.fsync(fd)
            finally:os.close(fd)
            rc=ctypes.CDLL(None,use_errno=True).renameat2(-100,os.fsencode(out),-100,os.fsencode(dest),1)
            req(rc==0,'Atomic no-replace destination commit refused')
            fd=os.open(dest.parent,os.O_RDONLY|os.O_DIRECTORY|FL)
            try:os.fsync(fd)
            finally:os.close(fd)
    finally:
        os.close(rootfd)
    print('SPACEWAR11_EXACT_SIGNED_STAGING_DONE packages=13 no_dpkg_no_reboot_no_boot_write')
if __name__=='__main__':
    os.umask(0o077)
    req(len(sys.argv)==5,'usage: reconstruct.py ROOT_RO CAPSULE DEST_NEW CAPSULE_MANIFEST_SHA256')
    main(*sys.argv[1:])

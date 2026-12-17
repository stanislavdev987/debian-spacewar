"""Authenticate an independently observed old boot_b recovery asset. No writer.

Use only explicit trustworthy current-B admission evidence from a verified
carrier. This does not trust a guessed version, a directory name, a successful
wire write, a prior chat, or a device response of unknown provenance. Generating
this receipt is separate and must occur before any boot_b change.
"""
import dataclasses
import fcntl
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import tarfile
from pathlib import Path

import baseline
import carrier
import payload

FMT='spacewar-old-b-asset-v1'
BOARD='nothing,spacewar'
SLOT='b'
PART='boot_b'
MAX_DEB=24<<20
MAX_TAR=28<<20
MAX_IMAGE=14<<20
UUID=re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\Z')
SHA=re.compile(r'[a-f0-9]{64}\Z')
FNAME=re.compile(r'[a-zA-Z0-9+_.-]{1,180}\Z')
FIELDS={'schema','compatible','slot','partition','partuuid','raw_partition_bytes',
        'payload_bytes','boot_sha256','signed_release','signed_manifest_sha256'}
PATHENV={'PATH':'/usr/bin:/bin','LC_ALL':'C'}

@dataclasses.dataclass(frozen=True)
class ObservedOldB:
    """Fact supplied by the independently authenticated pre-write reader.

    Never instantiate from only a manifest, host file, asserted selection or
    unauthenticated USB link. The receipt mechanism outside this module owns
    physically binding it to the one B part and live pre-write bytes.
    """
    compatible:str
    active_slot:str
    partition:str
    partuuid:str
    payload_sha256:str
    payload_bytes:int
    raw_partition_bytes:int
    canonical_zero_tail:bool

@dataclasses.dataclass(frozen=True)
class AuthenticatedAsset:
    archive:str
    abi:str
    partuuid:str
    payload_sha256:str
    payload_bytes:int
    signer_primary:str
    canonical_raw_partition_sha256:str


def need(ok,why):
    if not ok:raise ValueError(why)
def hash_bytes(b):return hashlib.sha256(b).hexdigest()
def canon(obj):
    return (json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=True)+'\n').encode('ascii')
def shint(x):return type(x) is str and SHA.fullmatch(x) is not None

def profile_for(receipt):
    need(type(receipt) is ObservedOldB and
         (receipt.compatible,receipt.active_slot,receipt.partition)==(BOARD,SLOT,PART) and
         type(receipt.partuuid) is str and UUID.fullmatch(receipt.partuuid) and
         receipt.partuuid!='00000000-0000-0000-0000-000000000000' and
         shint(receipt.payload_sha256) and type(receipt.payload_bytes) is int and
         receipt.raw_partition_bytes==baseline.B_SIZE and receipt.canonical_zero_tail is True,
         'Missing qualified pre-write old B evidence')
    r=[p for p in baseline.catalog() if p['boot_sha256']==receipt.payload_sha256 and
       p['bytes']==receipt.payload_bytes]
    need(len(r)==1,'Unknown old B; no default rollback asset')
    return r[0]

def make_descriptor(receipt):
    r=profile_for(receipt)
    return canon(dict(schema=FMT,compatible=BOARD,slot=SLOT,partition=PART,
        partuuid=receipt.partuuid,raw_partition_bytes=receipt.raw_partition_bytes,
        payload_bytes=r['bytes'],boot_sha256=r['boot_sha256'],signed_release=r['signed_tag'],
        signed_manifest_sha256=r['signed_manifest_sha256']))

def verify_descriptor(blob,receipt):
    need(type(blob) is bytes and 64<=len(blob)<=2048,'Invalid old-B descriptor length')
    found=json.loads(blob.decode('ascii'))
    need(type(found) is dict and set(found)==FIELDS and canon(found)==blob,
         'Noncanonical, re-encoded or ambiguous old-B descriptor')
    need(make_descriptor(receipt)==blob,'Descriptor does not match independently observed exact B')
    return profile_for(receipt)

def read_fd(fd,limit):
    st=os.fstat(fd)
    need(stat.S_ISREG(st.st_mode) and st.st_nlink in (0,1) and
         fcntl.fcntl(fd,fcntl.F_GETFL)&os.O_ACCMODE==os.O_RDONLY and
         0<st.st_size<=limit,'Require bounded, held read-only regular asset')
    out=bytearray()
    while len(out)<st.st_size:
        a=os.pread(fd,min(1<<20,st.st_size-len(out)),len(out))
        need(bool(a),'Short retained asset')
        out.extend(a)
    statid=lambda n:(n.st_dev,n.st_ino,n.st_size,n.st_mtime_ns,n.st_ctime_ns)
    need(statid(st)==statid(os.fstat(fd)),'Retained asset changed during read')
    return bytes(out)

def package_name(r):
    v=r['abi'].replace('-spacewar','+spacewar',1)+'-2'
    return 'spacewar-boot-'+r['abi']+'_'+v+'_arm64.deb'

def get_assets(r,deb_fd,manifest,signature,pin):
    need(type(manifest) is bytes and 128<=len(manifest)<=16<<10 and
         hash_bytes(manifest)==r['signed_manifest_sha256'],'Not frozen historical release manifest')
    need(type(pin) is bytes and hash_bytes(pin)==payload.KEY,
         'Unexpected inherited archive key bytes')
    carrier.detached(manifest,signature,pin,payload.PRIMARY)
    names={}
    for raw in manifest.decode('ascii').splitlines():
        m=re.fullmatch(r'([a-f0-9]{64})  ([a-zA-Z0-9+_.-]{1,180})',raw)
        need(m and m[2] not in names,'Malformed or duplicate signed source manifest entry')
        names[m[2]]=m[1]
    pk=package_name(r)
    need(pk in names,'No exact signed boot asset for the identified B')
    data=read_fd(deb_fd,MAX_DEB)
    need(hash_bytes(data)==names[pk],'Retained DEB differs from signed historical source')
    # Ar/DEB is already authenticated. Only decompress tar data, never execute
    # any package maintainer script, mount an image, or access a block device.
    t=subprocess.run(['/usr/bin/dpkg-deb','--fsys-tarfile','-'],input=data,
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=PATHENV,timeout=30,check=True).stdout
    need(0<len(t)<=MAX_TAR,'Unexpected authenticated DEB data bound')
    prefix='usr/lib/spacewar/boot/'+r['abi']+'/'
    found={}
    want={prefix+'boot.img':MAX_IMAGE,prefix+'manifest.json':256<<10}
    with tarfile.open(fileobj=io.BytesIO(t),mode='r:') as a:
        for f in a:
            n=f.name[2:] if f.name.startswith('./') else f.name
            if n not in want:continue
            need(f.isreg() and n not in found and 0<f.size<=want[n] and f.uid==0,
                 'Duplicate or non-regular exact boot package payload')
            b=a.extractfile(f).read(want[n]+1)
            need(len(b)==f.size,'Truncated exact boot package content')
            found[n]=b
    need(set(found)==set(want),'Incomplete exact boot source package')
    img=found[prefix+'boot.img'];raw=found[prefix+'manifest.json']
    need(len(img)==r['bytes'] and hash_bytes(img)==r['boot_sha256'] and
         hash_bytes(raw)==r['manifest_sha256'],'Boot package differs from frozen old-B descriptor')
    m=json.loads(raw)
    need(m.get('kernel')==r['abi'] and m.get('sha256',{}).get(prefix+'boot.img')==r['boot_sha256'],
         'Immutable kernel/DTB manifest disagrees with old boot')
    carrier.parse_boot(img)
    return img

def verify(asset_fd,source_deb_fd,descriptor,observed_old_b,manifest,signature,pinned_key):
    """Verify a retained separate complete boot.img. No CLI, USB, GPT or writes."""
    r=verify_descriptor(descriptor,observed_old_b)
    expected=get_assets(r,source_deb_fd,manifest,signature,pinned_key)
    kept=read_fd(asset_fd,MAX_IMAGE)
    need(kept==expected,'Retained rollback boot.img differs from observed B and signed source')
    d=hashlib.sha256(kept)
    tail=baseline.B_SIZE-len(kept)
    zero=bytes(1<<20)
    for i in range(0,tail,len(zero)): d.update(zero[:min(len(zero),tail-i)])
    return AuthenticatedAsset(r['signed_tag'],r['abi'],observed_old_b.partuuid,
                              r['boot_sha256'],r['bytes'],payload.PRIMARY,d.hexdigest())



def verify_full_partition_asset(raw_fd,authenticated):
    """Compare retained complete regular image, not live USB/block or a writer.

    A successful shorter flash does not restore the canonical padding contract.
    This boundary verifies exact digest and 96 MiB bytes only; it certifies
    neither that a given bootloader will write them nor automatic rollback.
    """
    need(type(authenticated) is AuthenticatedAsset and
         shint(authenticated.canonical_raw_partition_sha256),'Missing signed source authority')
    a=os.fstat(raw_fd)
    need(stat.S_ISREG(a.st_mode) and a.st_nlink in (0,1) and a.st_size==baseline.B_SIZE and
         fcntl.fcntl(raw_fd,fcntl.F_GETFL)&os.O_ACCMODE==os.O_RDONLY,
         'Expected complete retained read-only regular 96 MiB image')
    d=hashlib.sha256()
    for i in range(0,baseline.B_SIZE,1<<20):
        n=min(1<<20,baseline.B_SIZE-i)
        x=os.pread(raw_fd,n,i)
        need(len(x)==n,'Short complete rollback image')
        d.update(x)
    b=os.fstat(raw_fd)
    ident=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_ctime_ns,s.st_mtime_ns)
    need(ident(a)==ident(b) and d.hexdigest()==authenticated.canonical_raw_partition_sha256,
         'Complete rollback image differs from signed old B + attested zero tail')
    return d.hexdigest()

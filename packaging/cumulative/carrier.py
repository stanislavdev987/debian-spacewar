#!/usr/bin/env python3
"""Whole Android v2 image and detached authenticated cumulative wrapper.

This is an artifact builder/verifier, never a device, mount or activation API.
No signing key here. The verify caller owns an independently pinned key and
trust edition. Role membership, whole bytes and inherited signed #12 ancestry
are checked; a valid shape alone never makes an artifact eligible to flash.
"""
from __future__ import annotations
import dataclasses, gzip, hashlib, os, re, stat, struct, subprocess, tempfile, zlib
from pathlib import Path,PurePosixPath
import generation as g

PAGE=4096
RD_CAP=0xf00000
BOOT_MAX=96<<20
TRANSFER_MAX=64<<20
CPIO_CAP=80<<20
OFFICIAL_SIZE=13758464
OFFICIAL_HASH="98aa709dc474d98c125c7a9a6633a2b09213cb311aee6d423f28484fa0faa009"
OFFICIAL_MANIFEST="2188d064d41ba50618820f84046a079e3848faf6a767e8d36cb5f10b1ded1889"
OFFICIAL_CAPSULE_SIZE=34830552
OFFICIAL_CAPSULE_HASH="dd62e8a225a52325f7127cb0d39bafafbf592eaf05458bba4a43078d7714de18"
TARGET_ABI="7.2.9-spacewar50091843569"
TARGET_AUTHORITY="3ff773cc4c9e3b68c8e8326b114298ac7fd16ff603c0ec5dd187d95b05d4da49"
RELEASE_PRIMARY="E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A"
M="spacewar-cumulative-wrapper-v1"
MODE={"stage":"cumulative-stage12","normal":"cumulative-normal12"}
FILES={"stage":"temporary-v2.img","normal":"normal-b-v2.img","transfer":"transfer-12.bin"}
WIRE_MAGIC=b"SWCUM12\x01"
WIRE=struct.Struct(">8sIIIII")
CPIO_NAME=re.compile(r"[A-Za-z0-9_.+@/-]{1,240}\Z")
SIG_KEY=re.compile(r"[0-9A-F]{40}\Z")
ELF_INTERP=3
TEMPLATE_BOOT_FIELDS=(0x8000,0x1000000,0,0,0x100,PAGE,2,0)

def need(condition,msg):
    if not condition:raise ValueError(msg)
def h(a):return hashlib.sha256(a).hexdigest()
def padded(a,n=PAGE):return a+b"\0"*(-len(a)%n)
def off(i,n=PAGE):return (i+n-1)//n*n
def cstr(a):
    s,pad=a.split(b"\0",1)
    need(not any(pad),"non-canonical boot string")
    return s.decode("ascii")
def bounded_gzip(p,limit,tail=False):
    z=zlib.decompressobj(wbits=31)
    result=z.decompress(p,limit+1)
    need(z.eof and len(result)<=limit and not z.unconsumed_tail and (tail or not z.unused_data),
         "truncated, oversized or concatenated gzip")
    return result,z.unused_data
def cpio_rule(path):
    x=PurePosixPath(path)
    return (CPIO_NAME.fullmatch(path) and not x.is_absolute() and x.as_posix()==path and
            all(p not in {".",".."} for p in x.parts))
def canonical_initrd(items):
    """An explicit root-owned set of in-memory directory/file/symlink entries."""
    assembled=bytearray()
    seen=set()
    for i,(name,mode,body) in enumerate(sorted(items),1):
        need(cpio_rule(name) and name not in seen and name!="TRAILER!!!","invalid/repeated initrd name")
        path=PurePosixPath(name)
        need(path.parent.as_posix()=="." or path.parent.as_posix() in seen,"unlisted parent")
        kind=stat.S_IFMT(mode)
        need(kind in {stat.S_IFDIR,stat.S_IFREG,stat.S_IFLNK} and not mode&0o7000 and
             (not mode&0o022 or kind==stat.S_IFLNK),"initrd special/writable entry")
        need(type(body) is bytes and (kind!=stat.S_IFDIR or not body),"noncanonical initrd item")
        if kind==stat.S_IFLNK:
            target=body.decode("ascii")
            need(cpio_rule(target) and "/" not in target,"only explicit same-directory initrd symlinks")
        seen.add(name)
        _newc(assembled,i,name,mode,body)
        need(len(assembled)<=CPIO_CAP,"initrd runtime uncompressed limit")
    need("init" in seen, "missing PID1")
    _newc(assembled,len(seen)+1,"TRAILER!!!",0,b"")
    b=gzip.compress(padded(assembled,512),compresslevel=9,mtime=0)
    need(len(b)<RD_CAP,"real ABL v2 initrd address window exceeded")
    inspect_initrd(b)
    return b
def _newc(dst,i,n,m,b):
    p=n.encode("ascii")+b"\0"
    fields=(i,m,0,0,1,0,len(b),0,1,0,0,len(p),0)
    dst.extend(b"070701"+b"".join(f"{a:08x}".encode() for a in fields))
    dst.extend(p);dst.extend(b"\0"*(-len(dst)%4))
    dst.extend(b);dst.extend(b"\0"*(-len(dst)%4))
def inspect_initrd(rd):
    raw,_=bounded_gzip(rd,CPIO_CAP+512)
    n=0; rows={}; dirs={"."}
    while True:
        need(raw[n:n+6]==b"070701" and n+110<=len(raw),"invalid newc header")
        x=tuple(int(raw[n+6+i*8:n+14+i*8],16) for i in range(13))
        i,m,uid,gid,links,mtime,sz,dm,dn,rm,rn,l,ck=x
        need(i==len(rows)+1 and (uid,gid,links,mtime,dm,dn,rm,rn,ck)==(0,0,1,0,0,1,0,0,0)
             and 2<=l<=241 and n+110+l<=len(raw),"noncanonical initrd ownership/bounds")
        n+=110
        name=raw[n:n+l-1].decode("ascii")
        start=off(n+l,4);end=start+sz;o=off(end,4)
        need(raw[n+l-1]==0 and o<=len(raw) and not any(raw[n+l:start]+raw[end:o]),"initrd padding")
        if name=="TRAILER!!!":
            need(m==sz==0 and not any(raw[o:]) and "init" in rows and rows["init"][0]==0o100755,
                 "initrd trailer or PID1 mode")
            return rows
        kind=stat.S_IFMT(m);path=PurePosixPath(name)
        need(cpio_rule(name) and name not in rows and path.parent.as_posix() in dirs and
             kind in {stat.S_IFDIR,stat.S_IFREG,stat.S_IFLNK} and not m&0o7000 and
             (not m&0o022 or kind==stat.S_IFLNK),"initrd source path or mode")
        if kind==stat.S_IFLNK:
            target=raw[start:end].decode("ascii")
            need(cpio_rule(target) and "/" not in target,"unsafe initrd symlink")
        if kind==stat.S_IFDIR:
            need(sz==0,"initrd directories must have no body")
            dirs.add(name)
        rows[name]=(m,h(raw[start:end]),sz)
        n=o

@dataclasses.dataclass(frozen=True)
class Boot:
    kernel:bytes
    ramdisk:bytes
    dtb:bytes
    cmdline:str

def parse_boot(image,max_rd=RD_CAP):
    need(4*PAGE<=len(image)<=BOOT_MAX and len(image)%PAGE==0 and image[:8]==b"ANDROID!",
         "Android boot v2 complete canonical image")
    k,ka,r,ra,ss,sa,t,p,v,osv=struct.unpack_from("<10I",image,8)
    need((ka,ra,ss,sa,t,p,v,osv)==TEMPLATE_BOOT_FIELDS and 0<k<32<<20 and 0<r<max_rd,
         "unsupported offsets or ABL kernel/ramdisk sizes")
    recovery,offset,header,d=struct.unpack_from("<IQII",image,1632)
    da,=struct.unpack_from("<Q",image,1652)
    need((recovery,offset,header,da)==(0,0,1660,0x1f00000) and 36<d<2<<20,
         "unsupported v2 companion block")
    need(not any(image[48:64]+image[608:1632]+image[1660:PAGE]),"nonzero header reserved data")
    p1=PAGE;p2=p1+off(k);p3=p2+off(r);end=p3+off(d)
    need(end==len(image),"trailing, incomplete or extra boot partition data")
    need(not any(image[p1+k:p2]+image[p2+r:p3]+image[p3+d:end]),"nonzero boot padding")
    ker,rd,dtb=image[p1:p1+k],image[p2:p2+r],image[p3:p3+d]
    need(ker.endswith(dtb) and struct.unpack_from(">2I",dtb)==(0xd00dfeed,d),
         "header and appended DTB copies differ")
    ident=hashlib.sha1()
    for x in (ker,rd,b"",b"",dtb):ident.update(x);ident.update(struct.pack("<I",len(x)))
    need(image[576:608]==ident.digest()+b"\0"*12,"incorrect Android boot-v2 digest")
    cmd=cstr(image[64:576])
    need(all(32<=ord(c)<127 for c in cmd),"noncanonical boot command line")
    return Boot(ker,rd,dtb,cmd)

def official(blob):
    need(len(blob)==OFFICIAL_SIZE and h(blob)==OFFICIAL_HASH,"not exact official signed #12 boot")
    x=parse_boot(blob)
    need(x.cmdline.split().count("spacewar.mode=internal")==1 and
         x.cmdline.split().count("spacewar.kver="+TARGET_ABI)==1,"unexpected official boot identity")
    return x

def cmd_for(role):
    need(role in MODE,"undefined wrapper role")
    return ("console=tty1 loglevel=6 fbcon=font:TER16x32 panic=0 spacewar.mode="+MODE[role]+
            " spacewar.kver="+TARGET_ABI+(" module.sig_enforce=1" if role=="stage" else ""))

def build_boot(orig,initrd,role):
    x=official(orig)
    need(role in MODE,"undefined wrapper role")
    inspect_initrd(initrd)
    cmd=cmd_for(role)
    ident=hashlib.sha1()
    for p in (x.kernel,initrd,b"",b"",x.dtb):ident.update(p);ident.update(struct.pack("<I",len(p)))
    head=struct.pack("<8s10I16s512s",b"ANDROID!",len(x.kernel),0x8000,len(initrd),0x1000000,
                     0,0,0x100,PAGE,2,0,b"",cmd.encode())
    head+=struct.pack("<32s1024sIQIIQ",ident.digest(),b"",0,0,1660,len(x.dtb),0x1f00000)
    ans=b"".join(padded(p) for p in (head,x.kernel,initrd,x.dtb))
    validate_boot(ans,x,role)
    return ans
def validate_boot(blob,parent,role):
    b=parse_boot(blob)
    need((b.kernel,b.dtb)==(parent.kernel,parent.dtb),"original signed kernel/DTB changed")
    expected=cmd_for(role)
    need(b.cmdline==expected,"invalid, mixed or forged boot operation")
    return inspect_initrd(b.ramdisk)
def row(name,b):return dict(name=name,size=len(b),sha256=h(b))
def row_ok(x,n,lim):
    need(type(x) is dict and set(x)=={"name","sha256","size"} and x["name"]==n and
         type(x["size"]) is int and 0<x["size"]<=lim and type(x["sha256"]) is str and
         g.HASH.fullmatch(x["sha256"]),"invalid artifact descriptor")
def make_manifest(stage,normal,wire,*,purpose,release_key,kit_signer):
    need(purpose in {"lab","production"} and SIG_KEY.fullmatch(release_key) and SIG_KEY.fullmatch(kit_signer),
         "authority format rejected")
    need(purpose!="lab" or kit_signer!=release_key, "lab must never accept production signer")
    data=dict(format=M,purpose=purpose,model="nothing,spacewar",slot="b",authority=TARGET_AUTHORITY,
              abi=TARGET_ABI,official_boot_sha256=OFFICIAL_HASH,official_manifest_sha256=OFFICIAL_MANIFEST,
              release_key=release_key,kit_signer=kit_signer,
              artifacts={r:row(FILES[r],b) for r,b in (("stage",stage),("normal",normal),("transfer",wire))})
    return g.canonical(data)
def check_manifest(data,*,purpose,release_key,kit_signer):
    need(purpose in {"lab","production"} and (purpose!="lab" or kit_signer!=release_key),"wrong expected trust edition")
    x=g.decode(data)
    need(x.keys()=={"format","purpose","model","slot","authority","abi","official_boot_sha256",
                    "official_manifest_sha256","release_key","kit_signer","artifacts"} and
         (x["format"],x["purpose"],x["model"],x["slot"],x["authority"],x["abi"],
         x["official_boot_sha256"],x["official_manifest_sha256"],x["release_key"],x["kit_signer"])==
         (M,purpose,"nothing,spacewar","b",TARGET_AUTHORITY,TARGET_ABI,OFFICIAL_HASH,OFFICIAL_MANIFEST,
          release_key,kit_signer),"wrong model, release, role, publishing edition or trusted signer")
    need(x["artifacts"].keys()==FILES.keys(),"wrong complete artifact set")
    for role,n in FILES.items():row_ok(x["artifacts"][role],n,TRANSFER_MAX if role=="transfer" else BOOT_MAX)
    return x
def detached(raw,sig,key,fingerprint,verify="/usr/bin/sqv"):
    """Use actual detached OpenPGP. Fingerprint is an input from trusted policy, not metadata."""
    need(type(fingerprint) is str and SIG_KEY.fullmatch(fingerprint) and
         1<=len(raw)<=32768 and 1<=len(sig)<=32768 and 20<=len(key)<=65536,"OpenPGP limits/pin")
    with tempfile.TemporaryDirectory(prefix="sw-wrapper-verify-") as d:
        p=Path(d)
        for n,b in (("manifest",raw),("signature",sig),("anchor.asc",key)):(p/n).write_bytes(b)
        v=subprocess.run([verify,"--keyring",str(p/"anchor.asc"),"--signature-file",
                          str(p/"signature"),str(p/"manifest")],
                         cwd=p,env={"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":d},
                         stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=25)
        need(v.returncode==0 and v.stdout.strip()==fingerprint,"detached signature does not authenticate pinned publisher")
def pack_transport(cap,normal,descriptor,signature):
    need(len(cap)==OFFICIAL_CAPSULE_SIZE and h(cap)==OFFICIAL_CAPSULE_HASH,"not exact signed #12 payload")
    need(4*PAGE<=len(normal)<=BOOT_MAX and 1<=len(descriptor)<=32768 and 1<=len(signature)<=32768,
         "permanent carrier/manifest bounds")
    fields=tuple(map(len,(cap,normal,descriptor,signature)))
    # FFS issues a 64KiB-sized read. Force a real short final USB packet
    # at both FS=64 and HS=512; do not depend on a host's zero-length packet.
    short=(17-WIRE.size-sum(fields))%512
    ans=WIRE.pack(WIRE_MAGIC,*fields,short)+cap+normal+descriptor+signature+b"\0"*short
    need(len(ans)<=TRANSFER_MAX and len(ans)%512==17,"transfer exceeds supervised FF/42/03 cap")
    return ans
def unpack_transport(w):
    need(type(w) is bytes and WIRE.size<len(w)<=TRANSFER_MAX,"transfer length")
    magic,c,b,m,s,short=WIRE.unpack_from(w)
    end=WIRE.size+c+b+m+s
    need(magic==WIRE_MAGIC and c==OFFICIAL_CAPSULE_SIZE and 4*PAGE<=b<=BOOT_MAX and
         1<=m<=32768 and 1<=s<=32768 and short==(17-end)%512 and len(w)==end+short and
         not any(w[end:]),"transfer record is not canonical")
    p=WIRE.size
    out=w[p:p+c],w[p+c:p+c+b],w[p+c+b:p+c+b+m],w[end-s:end]
    need(h(out[0])==OFFICIAL_CAPSULE_HASH,"official capsule changed")
    return out
def verify_artifacts(manifest,sig,kit_key,purpose,release_key,kit_signer,stage,normal,wire,original):
    detached(manifest,sig,kit_key,kit_signer)
    obj=check_manifest(manifest,purpose=purpose,release_key=release_key,kit_signer=kit_signer)
    p=official(original)
    checked={r:row(FILES[r],b) for r,b in (("stage",stage),("normal",normal),("transfer",wire))}
    need(obj["artifacts"]==checked,"complete artifact bytes differ from signed contract")
    _,nb,d,sd=unpack_transport(wire)
    detached(d,sd,kit_key,kit_signer)
    need(nb==normal,"wire normal Boot differs from independently signed full kit bytes")
    return validate_boot(stage,p,"stage"),validate_boot(normal,p,"normal")

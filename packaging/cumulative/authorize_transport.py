#!/usr/bin/env python3
"""Authenticate one complete FF/42/03 transfer from a sealed RAM fd.

The caller holds the directly embedded trusted build manifest and independently
fixed keys. This module only imports the exact authenticated DEBs into a
genuine tmpfs; never opens a block device, service, ABL or external network.
"""
from __future__ import annotations
import dataclasses, fcntl, os, stat
from pathlib import Path
import baseline, carrier, generation

SEALS=(fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_GROW|fcntl.F_SEAL_WRITE|fcntl.F_SEAL_SEAL)
CFG="spacewar-cumulative-stage-config-v1"
ACTIVE="spacewar-activate-b-v1"
NORMAL_LIMIT=20<<20

@dataclasses.dataclass(frozen=True)
class Verified:
    normal:bytes
    descriptor:bytes
    descriptor_sha256:str
    descriptor_signature:bytes
    packages:Path
    signed_payload_sha256:str

def need(condition,msg):
    if not condition:raise ValueError(msg)

def configure(transfer,build_fpr,kitkey,original,*,purpose):
    need(purpose in {"lab","production"} and carrier.SIG_KEY.fullmatch(build_fpr) and
         (purpose!="lab" or build_fpr!=carrier.RELEASE_PRIMARY) and 0<len(kitkey)<=65536,
         "invalid trusted updater edition/key pin")
    x=carrier.official(original)
    return generation.canonical(dict(format=CFG,purpose=purpose,builder_fingerprint=build_fpr,
        builder_certificate_sha256=carrier.h(kitkey),signed_release_primary=carrier.RELEASE_PRIMARY,
        abi=carrier.TARGET_ABI,authority=carrier.TARGET_AUTHORITY,
        transfer_length=len(transfer),transfer_sha256=carrier.h(transfer),
        kernel_sha256=carrier.h(x.kernel),dtb_sha256=carrier.h(x.dtb)))

def profile_sources():
    return [dict(number=p["number"],sha256=p["boot_sha256"],bytes=p["bytes"],
                 authority=p["signed_manifest_sha256"]) for p in baseline.catalog() if p["number"] in {9,10,11}]

def descriptor(normal):
    return generation.canonical(dict(format=ACTIVE,model="A063/Spacewar",slot="b",
        authority=carrier.TARGET_AUTHORITY,abi=carrier.TARGET_ABI,
        signed_payload_sha256=carrier.OFFICIAL_CAPSULE_HASH,signed_payload_bytes=carrier.OFFICIAL_CAPSULE_SIZE,
        target=dict(sha256=carrier.h(normal),bytes=len(normal)),sources=profile_sources()))

def validated_descriptor(d,normal):
    need(len(normal)<=NORMAL_LIMIT and descriptor(normal)==d,
         "signed descriptor does not bind exact normal image/official payload/known source profiles")
    need(carrier.parse_boot(normal).cmdline==carrier.cmd_for("normal"),"nonpersistent/transient role not B image")
    return generation.decode(d)

def read_config(raw,kitkey,*,required_purpose):
    obj=generation.decode(raw)
    fields={"format","purpose","builder_fingerprint","builder_certificate_sha256","signed_release_primary",
            "abi","authority","transfer_length","transfer_sha256","kernel_sha256","dtb_sha256"}
    need(required_purpose in {"lab","production"} and obj.keys()==fields and
         (obj["format"],obj["purpose"],obj["signed_release_primary"],obj["authority"],obj["abi"])==
         (CFG,required_purpose,carrier.RELEASE_PRIMARY,carrier.TARGET_AUTHORITY,carrier.TARGET_ABI),
         "unsupported effective immutable mode or release")
    need(carrier.SIG_KEY.fullmatch(obj["builder_fingerprint"]) and
         (required_purpose!="lab" or obj["builder_fingerprint"]!=carrier.RELEASE_PRIMARY) and
         carrier.h(kitkey)==obj["builder_certificate_sha256"],
         "updater key does not match immutable boot configuration")
    need(type(obj["transfer_length"]) is int and carrier.OFFICIAL_CAPSULE_SIZE<obj["transfer_length"]<=carrier.TRANSFER_MAX and
         all(type(obj[n]) is str and generation.HASH.fullmatch(obj[n]) for n in
             ("transfer_sha256","kernel_sha256","dtb_sha256")),"noncanonical transfer build pins")
    return obj

def sealed_bytes(fd,size,digest):
    before=os.fstat(fd)
    need(stat.S_ISREG(before.st_mode) and before.st_mode&0o777==0o600 and before.st_nlink==0 and
         before.st_uid==os.geteuid() and before.st_size==size and
         fcntl.fcntl(fd,fcntl.F_GET_SEALS)&SEALS==SEALS,
         "transfer input is not private immutable RAM")
    p=0;contents=[]
    while p<size:
        block=os.pread(fd,min(1<<20,size-p),p)
        need(block,"incomplete transport fd")
        p+=len(block)
        contents.append(block)
    raw=b"".join(contents)
    need(len(raw)==size and carrier.h(raw)==digest,"signed exact transfer pin mismatch")
    return raw

def sealed(data):
    f=os.memfd_create("authenticated-debs12",os.MFD_ALLOW_SEALING|os.MFD_CLOEXEC)
    try:
        os.fchmod(f,0o600)
        with os.fdopen(os.dup(f),"wb") as o:o.write(data);o.flush()
        fcntl.fcntl(f,fcntl.F_ADD_SEALS,SEALS)
        os.lseek(f,0,os.SEEK_SET)
        return f
    except BaseException:
        os.close(f)
        raise

def receive(fd,config,kitkey,release_key,private_ram,*,required_purpose="production"):
    import payload
    need((carrier.TARGET_ABI,carrier.TARGET_AUTHORITY,carrier.RELEASE_PRIMARY)==
         (payload.ABI,payload.I_HASH,payload.PRIMARY),'Independently pinned capsule and wrapper identities diverge')
    cfg=read_config(config,kitkey,required_purpose=required_purpose)
    raw=sealed_bytes(fd,cfg["transfer_length"],cfg["transfer_sha256"])
    cap,normal,d,sd=carrier.unpack_transport(raw)
    carrier.detached(d,sd,kitkey,cfg["builder_fingerprint"])
    validated_descriptor(d,normal)
    b=carrier.parse_boot(normal)
    need(carrier.h(b.kernel)==cfg["kernel_sha256"] and carrier.h(b.dtb)==cfg["dtb_sha256"],
         "normal wrapper does not bind to authenticated original kernel and board")
    carrier.inspect_initrd(b.ramdisk)
    inner=sealed(cap)
    try:deposit=payload.consume(inner,private_ram,release_key)
    finally:os.close(inner)
    return Verified(normal,d,carrier.h(d),sd,deposit,carrier.h(cap))

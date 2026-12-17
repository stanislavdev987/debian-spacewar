"""Deterministic private two-phase build, before any release approval/signing.

No key creation, read of a secret, signing, GitHub, flashing or publication
from this module. The production host pins remain independently unconfigured.
Caller must supply the exact reviewed runtime whose contents were tested.
"""
from __future__ import annotations
import hashlib,os,re,stat
from pathlib import PurePosixPath
import authorize_transport as auth
import carrier
import production_entry

# Deliberately no signer here. Even a structurally valid local signed bundle
# cannot be advertised as a production release without independent approval.
APPROVED_PRODUCTION_SIGNER=""
APPROVED_PRODUCTION_CERT_SHA=""
# Separately reviewed, exact physical persistent-boot evidence is required.
# 1045 clears SUCCESSFUL on a standard boot_b flash. There is NO accepted
# mechanism within the current policy to establish durable B after this.
# Adding a publisher key alone must never turn this work into a release.
APPROVED_ABL_PERSISTENCE_SHA256=""

def need(ok,msg):
    if not ok:raise ValueError(msg)

def full_runtime(rd):
    index=carrier.inspect_initrd(rd)
    raw,_=carrier.bounded_gzip(rd,carrier.CPIO_CAP+512)
    i=0;result={}
    for n,(mode,h,sz) in index.items():
        l=int(raw[i+94:i+102],16)
        name_start=i+110
        start=carrier.off(name_start+l,4)
        end=start+sz
        need(raw[name_start:name_start+l]==n.encode('ascii')+b'\0' and carrier.h(raw[start:end])==h,
             'Canonical runtime inventory disagreement')
        result[n]=(mode,raw[start:end])
        i=carrier.off(end,4)
    return result

def launcher(role):
    need(role in {'normal','stage'},'Unknown exact role')
    entry='boot_normal' if role=='normal' else 'stage_for_fastboot'
    # Early exec never opens an interactive shell. A stage result can only
    # be delivered by the verified read-only status sideband; no reboot.
    py=("import sys,time\n"
        "sys.path.insert(0,'/usr/lib/spacewar-cumulative')\n"
        "try:\n from production_entry import "+entry+"\n "+entry+"()\n"
        "except BaseException:\n pass\n"
        "while True:\n time.sleep(600)\n")
    return ("""#!/bin/busybox sh
set -eu
trap 'while :; do /bin/busybox sleep 600; done' EXIT
/bin/busybox mkdir -p /dev /proc /sys /run /tmp
/bin/busybox mount -t devtmpfs devtmpfs /dev
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t tmpfs -o mode=0755,nosuid,nodev tmpfs /run
"""+"exec /usr/bin/python3.13 -ISB - <<'SW_RELEASE_PID1'\n"+py+"SW_RELEASE_PID1\n").encode('ascii')
def fix_config(items,key,filename,value):
    need(filename in {'spacewar-stage.json','spacewar-normal.json'} and
         type(key) is bytes and 0<len(key)<=65536 and value.endswith(b'\n'),
         'Closed and bounded deployment config')
    items['etc']=(0o040755,b'')
    items['etc/spacewar-wrapper-key.asc']=(0o100444,key)
    for mode in ('stage','normal'):items.pop('etc/spacewar-'+mode+'.json',None)
    items['etc/'+filename]=(0o100444,value)
def materialize(role,rd,key,config):
    rows=full_runtime(rd)
    scope={'init','bin/busybox','usr/bin/python3.13','usr/bin/sqv',
           'usr/bin/e2fsck','usr/bin/blkid','usr/lib/spacewar-cumulative/production_entry.py'}
    if role=='stage':
        scope.update({'etc/spacewar-apt-release-key.asc','usr/libexec/spacewar-dpkg-jail',
                      'usr/lib/spacewar-cumulative/stage_for_abl.py',
                      'usr/lib/spacewar-cumulative/abl_receipt.py',
                      'usr/lib/spacewar-cumulative/install_status.py'})
    else:
        scope.update({'usr/lib/spacewar-cumulative/normal_reconcile.py','usr/lib/spacewar-cumulative/normal_shim.py'})
    need(scope<=rows.keys(),'Required exact role runtime tools missing')
    need(not any('spacewar-cumulative/'+x in n for n in rows for x in
                 ('physical_activation.py','activation_file.py','block_lease.py')),
         'Direct B writer must not be in ABL-assisted carriers')
    rows.pop('etc/spacewar-lab-not-for-device',None)
    rows['init']=(0o100755,launcher(role))
    fix_config(rows,key,'spacewar-'+role+'.json',config)
    return carrier.canonical_initrd((p,m,b) for p,(m,b) in rows.items())
def unsigned_normal(original,normal_runtime,independently_supplied_public_key,primary):
    row=production_entry.normal_config(independently_supplied_public_key,primary)
    rd=materialize('normal',normal_runtime,independently_supplied_public_key,row)
    normal=carrier.build_boot(original,rd,'normal')
    d=auth.descriptor(normal)
    auth.validated_descriptor(d,normal)
    return normal,d
def stage_after_external_signature(original,stage_runtime,normal,d,detached,official_capsule,key,primary):
    """Manifest candidate is not release-approved, even if descriptor verifies."""
    carrier.detached(d,detached,key,primary)
    auth.validated_descriptor(d,normal)
    carrier.validate_boot(normal,carrier.official(original),'normal')
    transfer=carrier.pack_transport(official_capsule,normal,d,detached)
    config=auth.configure(transfer,primary,key,original,purpose='production')
    rd=materialize('stage',stage_runtime,key,config)
    temporary=carrier.build_boot(original,rd,'stage')
    manifest=carrier.make_manifest(temporary,normal,transfer,purpose='production',release_key=carrier.RELEASE_PRIMARY,
                                   kit_signer=primary)
    return temporary,transfer,manifest
def confirm_release_control(manifest,detached,key,stage,normal,transfer,original):
    """Fail closed until independently reviewed publication pins are set.

    No publish primitive even after verification. Never reuse CI lab keys.
    """
    need(APPROVED_PRODUCTION_SIGNER and APPROVED_PRODUCTION_CERT_SHA and
         carrier.h(key)==APPROVED_PRODUCTION_CERT_SHA,'No approved external production signing authority')
    need(re.fullmatch(r'[a-f0-9]{64}',APPROVED_ABL_PERSISTENCE_SHA256) and
         APPROVED_ABL_PERSISTENCE_SHA256!='0'*64,'No independently qualified persistent A063 B boot')
    return carrier.verify_artifacts(manifest,detached,key,'production',carrier.RELEASE_PRIMARY,
                                    APPROVED_PRODUCTION_SIGNER,stage,normal,transfer,original)

"""Production staging only. No raw writer, ABL command or ability to reboot."""
from pathlib import Path
import os
import abl_receipt as ar
import authorize_transport as au
import carrier,early_media,generation as g,persistent_policy as pp

def need(ok,msg):
    if not ok:raise ValueError(msg)

def save(bundle,ready,binding,holder,proof,memo,home_abl_digest):
    """Persist only durable intent for the exact separately signed next B.

    Must never publish this to the host before after_clean_unmount succeeds.
    """
    early_media.ident_boot_environment('stage')
    need(type(binding) is pp.Identity and type(memo) is au.Verified and
          pp.inode(holder)==binding.outer_inode and ready['status']=='prepared-not-activated' and
          tuple(ready['candidate'])==binding.candidate and tuple(ready['fallback'])==binding.fallback,
          'Need exact durable verified clones and physical data lease')
    declared=au.validated_descriptor(memo.descriptor,memo.normal)
    fd=early_media.open_ro(binding.boot)
    try:
        boot=early_media.known_b(fd)
        guid,_=early_media.gpt_uuid(fd,'boot_b')
        need((boot['boot_sha256'],boot['number'],guid)==(binding.source_sha256,binding.source_number,binding.boot_partuuid),
             'Old B or GPT changed before ready intent')
        raw=early_media.read_exact(fd,0,boot['bytes'])
    finally:os.close(fd)
    s=os.fstat(holder)
    with g.under(holder,(g.DEPLOY,'boot-saves'),s.st_dev,s.st_uid) as backup:
        old=g.read(backup,boot['boot_sha256']+'.img',s.st_dev,s.st_uid,20<<20,0o600)
    need(old==raw and g.digest(raw)==boot['boot_sha256'],'No durable backup of the complete original carrier')
    need(declared['target']['sha256']==carrier.h(memo.normal),'Unverified future boot')
    payload=dict(nonce=bundle.nonce,authority=carrier.TARGET_AUTHORITY,abi=carrier.TARGET_ABI,
          old_boot_sha256=boot['boot_sha256'],old_boot_bytes=len(raw),old_medium_sha256=ar.medium_digest(raw),
          source_number=boot['number'],source_authority=boot['signed_manifest_sha256'],
          descriptor_sha256=binding.descriptor_sha256,normal_sha256=declared['target']['sha256'],
          normal_bytes=len(memo.normal),normal_medium_sha256=ar.medium_digest(memo.normal),
          boot_b_partuuid=binding.boot_partuuid,userdata_partuuid=binding.userdata_partuuid,
          ext4_uuid=binding.ext4_uuid,candidate=binding.candidate[1],fallback=binding.fallback[1],
          bootloader_serial_sha256=home_abl_digest)
    expected=Path(pp.WRITE_MOUNT)/g.DEPLOY/'signed-boot-transition'/binding.descriptor_sha256
    need(proof==expected,'Unexpected path for durable descriptor anchor')
    with g.under(holder,(g.DEPLOY,'signed-boot-transition',binding.descriptor_sha256),s.st_dev,s.st_uid) as d:
        disk=g.read(d,'ready.json',s.st_dev,s.st_uid,8192,0o600)
        payload['disk_receipt_sha256']=g.digest(disk)
        result=ar.sign(bundle.session,payload)
        ar.write_last(d,result)
    return result

def after_clean_unmount(binding,bundle,result):
    """Re-open clean source *read only* and attest original B + signed intent."""
    early_media.ident_boot_environment('stage')
    record=ar.check(result,nonce=bundle.nonce,epoch=bundle.session.epoch,key=bundle.session.public)
    need(early_media.parts()==(binding.userdata,binding.boot),'Target media changed after staging')
    hw=early_media.ReadOnlyHardware()
    with hw.ro_media() as lease:
        need((lease.profile,lease.ext4_uuid,lease.userdata_partuuid,lease.boot_partuuid)==
             (bundle.qualified_original,binding.ext4_uuid,binding.userdata_partuuid,binding.boot_partuuid),
             'Media or identity changed after durable staging')
        s=os.fstat(lease.source_root_fd)
        with g.under(lease.source_root_fd,(g.DEPLOY,'signed-boot-transition',binding.descriptor_sha256),s.st_dev,s.st_uid) as d:
            need(g.read(d,'abl-receipt.json',s.st_dev,s.st_uid,ar.LIMIT,0o600)==result,
                 'Durable readiness bytes do not survive unmount')
            need(g.digest(g.read(d,'descriptor.json',s.st_dev,s.st_uid,8192,0o600))==binding.descriptor_sha256,
                 'Independently signed descriptor was replaced')
            need(g.digest(g.read(d,'ready.json',s.st_dev,s.st_uid,8192,0o600))==record['disk_receipt_sha256'],
                 'Exact durable generation proof changed')
    hw.reattest(bundle.qualified_original)
    pp.check_bound_power(pp.recheck_power(binding.source_sha256),binding)

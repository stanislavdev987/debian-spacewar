"""Read-only reconciliation when exact new B completed before receipt update.

Never modifies the raw boot medium, changes A/B metadata, or clears a
quarantine. Kernel model and actual read-only volume gate belong to caller.
"""
import os,stat
from pathlib import Path
import authorize_transport,carrier,generation as g,activation_file

def need(ok,msg):
    if not ok:raise ValueError(msg)
def verify_commit(outer_fd,uuid,normal_bytes,kit_public,kit_fingerprint,descriptor_pin):
    """Trust anchors are supplied only by the authenticated normal runtime."""
    g.key(descriptor_pin,g.HASH)
    st=os.fstat(outer_fd)
    need(stat.S_ISDIR(st.st_mode) and st.st_uid==os.geteuid() and not st.st_mode&0o022,
         'Need held admitted original volume')
    with g.directory(outer_fd,g.DEPLOY,st.st_dev,st.st_uid,True) as dep:
        with g.under(dep,('signed-boot-transition',descriptor_pin),st.st_dev,st.st_uid) as f:
            descriptor=g.read(f,'descriptor.json',st.st_dev,st.st_uid,8192,0o600)
            signature=g.read(f,'descriptor.sig',st.st_dev,st.st_uid,16384,0o600)
            witness=g.decode(g.read(f,'ready.json',st.st_dev,st.st_uid,8192,0o600))
        need(carrier.h(descriptor)==descriptor_pin,'Durable descriptor differs from signed active normal image')
        carrier.detached(descriptor,signature,kit_public,kit_fingerprint)
        parsed=authorize_transport.validated_descriptor(descriptor,normal_bytes)
        fields={'format','generation','volume','descriptor_sha256','candidate','fallback','old_boot'}
        need(witness.keys()==fields and
             (witness['format'],witness['generation'],witness['volume'],witness['descriptor_sha256'])==
             ('spacewar-boot-transition-v1',carrier.TARGET_AUTHORITY,uuid,descriptor_pin),
             'Wrong volume or transition witness')
        originals=[x for x in parsed['sources'] if x['sha256']==witness['old_boot']]
        need(len(originals)==1,'No safely identified old recovery asset')
        old=originals[0]
        with g.directory(dep,'activation-b-v1',st.st_dev,st.st_uid,True) as store:
            journal=g.decode(g.read(store,'journal.json',st.st_dev,st.st_uid,8192,0o600))
            recovery=g.read(store,'old.img',st.st_dev,st.st_uid,20<<20,0o600)
        need(len(recovery)==old['bytes'] and g.digest(recovery)==old['sha256'],'Missing exact durable original B')
        need(journal.keys()==activation_file.JOURNAL and journal.get('format')=='spacewar-activate-journal-v2' and
             journal.get('phase') in {'prepared','verified-not-accepted'} and
             journal.get('descriptor')==descriptor_pin and type(journal.get('binding')) is dict and
             journal['binding'].get('outer_uuid')==uuid and journal['binding'].get('active_slot')=='b' and
             journal['binding'].get('model')=='A063/Spacewar' and
             journal.get('authority')==carrier.TARGET_AUTHORITY and journal.get('abi')==carrier.TARGET_ABI and
             journal.get('candidate')==witness['candidate'] and journal.get('fallback')==witness['fallback'] and
             journal.get('source')==old and
             journal.get('old_media_sha256')==activation_file.medium_digest(recovery) and
             journal.get('new_media_sha256')==activation_file.medium_digest(normal_bytes),
             'Torn, foreign or quarantined activation journal cannot launch candidate')
    with g.Selector(outer_fd,uuid,carrier.TARGET_AUTHORITY,carrier.TARGET_ABI) as sel:
        with sel.layout() as (dep,roots,receipts):
            pair=sel.pair(dep)
            for role in ('candidate','fallback'):
                need(pair[role]==witness[role],'Ready root no longer corresponds to authenticated activation')
                receipt,root=sel.receipt(receipts,roots,pair,role,pinned_pid1=pair['pending'])
                os.close(root)
                need(receipt['original_boot_sha256']==old['sha256'] and receipt['source_authority']==old['authority'],
                     'Ready source rollback proof disagrees')
    return tuple(witness['candidate']),tuple(witness['fallback'])

def attest_held_normal(b_fd,outer_fd,uuid,kit_public,kit_fingerprint,descriptor_pin):
    """Read exact installed Android normal V2 on the actual safe held B."""
    import early_media
    import fcntl
    early_media.ident_boot_environment('normal')
    g.key(descriptor_pin,g.HASH)
    st=os.fstat(b_fd)
    if not stat.S_ISBLK(st.st_mode) or fcntl.fcntl(b_fd,fcntl.F_GETFL)&os.O_ACCMODE!=os.O_RDONLY:
        raise ValueError('Actual already-held read-only boot_b block fd needed')
    _,bp=early_media.parts()
    need(st.st_rdev==bp.rdev,'Read-only normal fd does not describe exact boot_b')
    with g.directory(outer_fd,g.DEPLOY,os.fstat(outer_fd).st_dev,os.geteuid(),True) as dep:
        with g.under(dep,('signed-boot-transition',descriptor_pin),os.fstat(outer_fd).st_dev,os.geteuid()) as f:
            d=g.read(f,'descriptor.json',os.fstat(outer_fd).st_dev,os.geteuid(),8192,0o600)
    need(g.digest(d)==descriptor_pin,'Unknown local descriptor')
    size=g.decode(d)['target']['bytes']
    need(type(size) is int and 4*carrier.PAGE<=size<=authorize_transport.NORMAL_LIMIT and size%carrier.PAGE==0,
         'Current B size out of qualified bounds')
    raw=early_media.read_exact(b_fd,0,size)
    answer=verify_commit(outer_fd,uuid,raw,kit_public,kit_fingerprint,descriptor_pin)
    for offset in range(size,early_media.baseline.B_SIZE,1<<20):
        n=min(1<<20,early_media.baseline.B_SIZE-offset)
        need(early_media.read_exact(b_fd,offset,n)==bytes(n),'Physical B tail was not canonical')
    need(early_media.parts()[1]==bp,'Normal B physical identity changed across readback')
    return answer

def discover_active_receipt(b_fd,outer_fd,uuid,kit_public,kit_fingerprint):
    """Resolve exact signed active normal B without embedding its own digest.

    Only the immutable independent signer is pinned in the boot image. A
    unique current whole-image hash from an authenticated durable descriptor
    selects the matching recipe; old receipts are never guessed or rewritten.
    """
    import early_media
    import fcntl
    early_media.ident_boot_environment('normal')
    st=os.fstat(b_fd)
    need(stat.S_ISBLK(st.st_mode) and fcntl.fcntl(b_fd,fcntl.F_GETFL)&os.O_ACCMODE==os.O_RDONLY
         and st.st_rdev==early_media.parts()[1].rdev,'No exact held normal boot_b')
    origin=os.fstat(outer_fd)
    need(os.fstatvfs(outer_fd).f_flag&os.ST_RDONLY,'Recipe discovery must mount original read only')
    found=[]
    with g.directory(outer_fd,g.DEPLOY,origin.st_dev,os.geteuid(),True) as dep:
        with g.directory(dep,'signed-boot-transition',origin.st_dev,os.geteuid(),True) as anchors:
            names=sorted(os.listdir(anchors))
            need(1<=len(names)<=16 and all(g.HASH.fullmatch(n) for n in names),
                 'Unexpected durable normal-recipe layout')
            for n in names:
                with g.directory(anchors,n,origin.st_dev,os.geteuid(),True) as p:
                    try:
                        d=g.read(p,'descriptor.json',origin.st_dev,os.geteuid(),8192,0o600)
                        sig=g.read(p,'descriptor.sig',origin.st_dev,os.geteuid(),16384,0o600)
                    except FileNotFoundError:continue  # incomplete staging never authoritative
                    need(g.digest(d)==n,'Recipe dirname and actual detached payload differ')
                    carrier.detached(d,sig,kit_public,kit_fingerprint)
                    x=g.decode(d)
                    target=x.get('target')
                    if not (type(target) is dict and target.keys()=={'sha256','bytes'}):
                        raise ValueError('Wrong signed recipe target')
                    length=target['bytes']
                    need(type(length) is int and 4*carrier.PAGE<=length<=authorize_transport.NORMAL_LIMIT and
                         length%carrier.PAGE==0 and g.HASH.fullmatch(target['sha256']),
                         'Signed normal target exceeds whole boot region bounds')
                    prefix=early_media.read_exact(b_fd,0,length)
                    if g.digest(prefix)!=target['sha256']:continue
                    authorize_transport.validated_descriptor(d,prefix)
                    found.append(n)
    need(len(found)==1,'No uniquely signed exact currently active B recipe')
    return found[0],attest_held_normal(b_fd,outer_fd,uuid,kit_public,kit_fingerprint,found[0])

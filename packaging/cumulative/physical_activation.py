"""Trusted A063 production-only binding for the block activation engine.

No entrypoint or settings flag admits hardware from QA. Do not call on
physical devices without the separate device/qualification release gate.
"""
import contextlib,os,re,stat,time
from pathlib import Path
import activation_file as state
import block_lease as dev
import carrier,early_media,persistent_policy
import generation as g

def need(ok,msg):
    if not ok:raise ValueError(msg)

def bind(identity,holder,memo):
    early_media.ident_boot_environment('stage')
    need(type(identity) is persistent_policy.Identity and carrier.h(memo.descriptor)==identity.descriptor_sha256,
         'Prepared identity and signed target disagree')
    proof=carrier.h(memo.normal)
    need(proof==persistent_policy.auth.validated_descriptor(memo.descriptor,memo.normal)['target']['sha256'],
         'Normal holder image changed')
    source=Path(identity.boot.sysfs)
    parent_path=source.parent
    need(re.fullmatch(r'sd[a-z]',parent_path.name) and source.name==identity.boot.node,
         'Only kernel-discovered internal UFS parent')
    initial=Path('/dev')/identity.boot.node
    def refresh():
        early_media.ident_boot_environment('stage')
        need(early_media.parts()==(identity.userdata,identity.boot) and
             persistent_policy.read_kernel_birth(holder)==identity.userdata.rdev and
             persistent_policy.inode(holder)==identity.outer_inode,
             'Ready data and exact UFS medium changed')
        c,f,s=persistent_policy.check_pair(holder,identity.ext4_uuid,g.decode(memo.descriptor))
        need((c,f,s)==(identity.candidate,identity.fallback,identity.source_sha256),'Prepared ready proof changed')
        p=persistent_policy.recheck_power(identity.source_sha256)
        persistent_policy.check_bound_power(p,identity)
        return p
    @contextlib.contextmanager
    def parent():
        early_media.ident_boot_environment('stage')
        fd=os.open(Path('/dev')/parent_path.name,os.O_RDONLY|os.O_DIRECT|os.O_CLOEXEC|os.O_NOFOLLOW)
        try:
            key,_,ls,ps=dev.device(fd,False)
            need(dev._sysdev(key)==parent_path and ls==ps==4096,'Read-only direct UFS parent mismatch')
            yield fd
        finally:os.close(fd)
    @contextlib.contextmanager
    def reader():
        early_media.ident_boot_environment('stage')
        early_media.no_aliases(identity.boot)
        fd=os.open(initial,os.O_RDONLY|os.O_EXCL|os.O_DIRECT|os.O_CLOEXEC|os.O_NOFOLLOW)
        try:
            need(persistent_policy.inode(fd,block=True)==identity.media_inode,'Original direct B inode changed')
            yield fd
        finally:os.close(fd)
    with reader() as bf,parent() as pg:
        scope=dev.inspect(bf,pg,writing=False)
    need(scope.boot_b_guid==identity.boot_partuuid and scope.boot_b_guid!=identity.userdata_partuuid and
         scope.logical==scope.physical==4096 and scope.sys_path==identity.boot.sysfs and
         scope.start_bytes==identity.boot.start,'Qualified original GPT mismatch')
    def data_gpt():
        p=Path(identity.userdata.sysfs).parent
        need(re.fullmatch(r'sd[a-z]',p.name),'Unknown internal userdata parent')
        fd=os.open(Path('/dev')/p.name,os.O_RDONLY|os.O_DIRECT|os.O_CLOEXEC|os.O_NOFOLLOW)
        try:
            key,_,ls,ps=dev.device(fd,False)
            need(dev._sysdev(key)==p and ls==ps==4096,'Read-only direct userdata parent mismatch')
            t=dev.read_gpt(fd)
            matches=[e for e in t.entries if e.label=='userdata']
            need(len(matches)==1,'No unique userdata in both GPT headers')
            row=matches[0]
            need(row.guid==identity.userdata_partuuid and row.first*ls==identity.userdata.start and
                 (row.last+1-row.first)*ls==identity.userdata.bytes,'Authoritative userdata GPT entry changed')
            return t.fingerprint
        finally:os.close(fd)
    original_data_gpt=data_gpt()
    ufs_pair=g.digest(g.canonical(dict(boot_b=scope.gpt_sha256,userdata=original_data_gpt,
                                      boot_b_partuuid=identity.boot_partuuid,
                                      userdata_partuuid=identity.userdata_partuuid)))
    a=state.Binding(state.MODEL,'b',identity.ext4_uuid,identity.userdata_partuuid,identity.boot_partuuid,ufs_pair)
    @contextlib.contextmanager
    def writer(binding,pin):
        need(binding==a.checked() and pin==identity.descriptor_sha256,'Unexpected write descriptor authority')
        with persistent_policy.exclusive_boot_b(identity,holder,memo.descriptor) as fd:
            yield fd
    def authorize(observed):
        need(observed==scope and data_gpt()==original_data_gpt,'A GPT proof changed during direct transfer')
        refresh()
        return True
    def verified_state():
        refresh()
        return state.Admission(a,memo.signed_payload_sha256,identity.source_sha256,state.identity(holder),True,True,True)
    lease=dev.BlockLease(scope,parent,reader,writer,authorize,verified_state)
    return dev.BlockActivation(memo.descriptor,memo.descriptor_sha256,carrier.TARGET_AUTHORITY,
                               carrier.TARGET_ABI,memo.signed_payload_sha256,memo.normal,lease)

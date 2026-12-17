"""Production-only A063 PID1 entrypoints; no CLI or lab shortcuts.

Not invoked in this tree or bundled into a customer image. Dispatcher must be
an independently authenticated release with the hardware gates qualified.
"""
import os,stat,subprocess
from pathlib import Path
import carrier,early_media,generation as g

NORMAL_CFG='spacewar-production-normal-cfg-v1'

def need(condition,text):
    if not condition:raise ValueError(text)
def normal_config(key,fingerprint):
    need(carrier.SIG_KEY.fullmatch(fingerprint) and fingerprint!=carrier.RELEASE_PRIMARY,'Invalid or nonindependent normal verifier')
    return g.canonical(dict(format=NORMAL_CFG,abi=carrier.TARGET_ABI,authority=carrier.TARGET_AUTHORITY,
                            purpose='production',signer=fingerprint,key_sha256=carrier.h(key)))

def stage_for_fastboot():
    """Stage verified ext4 files and release intent; only Honor can commit B."""
    early_media.ident_boot_environment('stage')
    import abl_receipt
    import early_controller,stage_for_abl,stage_ready
    lineage=abl_receipt.loader_digest(early_media.sysread(Path('/proc/cmdline'),4096))
    with early_controller.authenticated_transport() as (bundle,notify):
        if bundle.qualified_original['number']==12:
            stage_ready.verify_installed_current_without_writes(bundle)
            notify.finish('already-current-no-write')
            return dict(status='already-current-no-write',source=12,desktop_validated=False)
        with stage_ready.prepare_qualified(bundle) as (ready,binding,holder,proof,memo):
            result=stage_for_abl.save(bundle,ready,binding,holder,proof,memo,lineage)
        stage_for_abl.after_clean_unmount(binding,bundle,result)
        notify.publish(result)
        return dict(status=abl_receipt.OUTCOME,source=binding.source_number,descriptor=binding.descriptor_sha256)

def mount_control(fd,path,opts):
    subprocess.run(['/bin/busybox','mount','-n','-t','ext4','-o',opts,'/proc/self/fd/'+str(fd),str(path)],pass_fds=(fd,),
                   check=True,timeout=60,env=early_media.COMMAND_ENV,stdin=subprocess.DEVNULL)
def detach(path,part):
    subprocess.run(['/bin/busybox','umount',str(path)],check=True,timeout=60,env=early_media.COMMAND_ENV,
                   stdin=subprocess.DEVNULL)
    early_media.no_aliases(part)

def boot_normal():
    """Authenticate the exact active signed normal B, then switch to Debian.

    Discovery is read-only and no A/B or raw boot writes occur. Only the
    same authenticated userdata is mounted read-write for normal Debian.
    """
    early_media.ident_boot_environment('normal')
    import normal_reconcile,normal_shim
    conf=os.open('/etc',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        dev=os.fstat(conf).st_dev
        key=g.read(conf,'spacewar-wrapper-key.asc',dev,0,65536)
        cfg=g.decode(g.read(conf,'spacewar-normal.json',dev,0,8192))
    finally:os.close(conf)
    need(cfg.keys()=={'format','authority','abi','purpose','signer','key_sha256'} and
         cfg.get('format')==NORMAL_CFG and cfg.get('purpose')=='production' and
         g.canonical(cfg)==normal_config(key,cfg.get('signer')),'Missing immutable independently signed normal policy')
    signer=cfg['signer']
    up,bp=early_media.parts()
    bf=early_media.open_ro(bp);uf=mfd=outerfd=parentfd=None
    canonical=None
    rootdir=Path('/outer')
    mounted=False
    try:
        b_uuid,_=early_media.gpt_uuid(bf,'boot_b')
        uf=early_media.open_ro(up)
        u_uuid,ext4=early_media.gpt_uuid(uf,'userdata')
        uuid=ext4.get('UUID','').lower()
        need(u_uuid!=b_uuid and early_media.UUID.fullmatch(uuid) and ext4.get('LABEL')=='SPACEDEB13' and
             ext4.get('TYPE')=='ext4','Unknown original UFS root')
        old=early_media.geometry(uf,up)
        # No automatic repair. e2fsck used for qualification, not recovery.
        need(early_media.with_fd('e2fsck',['-fn'],uf,1200).returncode==0,'Normal root never performs implicit repair')
        mfd=early_media.open_ro(up,reserve=False)
        os.close(uf);uf=None
        early_media.no_aliases(up)
        rootdir.mkdir(mode=0o700,exist_ok=True)
        z=rootdir.lstat()
        need(stat.S_ISDIR(z.st_mode) and z.st_uid==0 and not z.st_mode&0o022 and not any(rootdir.iterdir()),
             'Private normal mountpoint is not empty')
        mount_control(mfd,rootdir,'ro,noload,nodev,nosuid,noexec');mounted=True
        outerfd=os.open(rootdir,early_media.READ|os.O_DIRECTORY)
        early_power_info=Path('/proc/self/mountinfo').read_text()
        import early_power
        early_power.verify_mountinfo(early_power_info,str(rootdir),up.rdev)
        canonical,targets=normal_reconcile.discover_active_receipt(bf,outerfd,uuid,key,signer,boot_guid=b_uuid,data_guid=u_uuid)
        os.close(outerfd);outerfd=None
        detach(rootdir,up);mounted=False
        need(early_media.parts()==(up,bp) and early_media.geometry(mfd,up)==old and
             early_media.gpt_uuid(mfd,'userdata')[0]==u_uuid and early_media.gpt_uuid(bf,'boot_b')[0]==b_uuid,
             'Physical UFS changed between verified mount modes')
        mount_control(mfd,rootdir,'rw,nodev,errors=remount-ro');mounted=True
        outerfd=os.open(rootdir,early_media.READ|os.O_DIRECTORY)
        need(os.fstat(outerfd).st_dev==up.rdev and
             normal_reconcile.attest_held_normal(bf,outerfd,uuid,key,signer,canonical,boot_guid=b_uuid,data_guid=u_uuid)==targets,
             'Signed prepared generation changed on remount')
        os.close(bf);bf=None
        os.close(mfd);mfd=None
        boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        parentfd=os.open('/',early_media.READ|os.O_DIRECTORY)
        Path('/newroot').mkdir(mode=0o755,exist_ok=True)
        with normal_shim.select_root(outerfd,uuid,boot_id,parentfd) as next_root:
            normal_shim.handoff_pid1(next_root,outerfd,uuid)
    finally:
        for f in (outerfd,parentfd,uf,mfd,bf):
            if f is not None:os.close(f)
        if mounted and Path('/proc/self/mountinfo').is_file():
            if any(row.split()[4]==str(rootdir) for row in Path('/proc/self/mountinfo').read_text().splitlines()):
                detach(rootdir,up)

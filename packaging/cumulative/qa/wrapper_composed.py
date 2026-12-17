"""Genuine whole bytes in the native disposable loop-ext4 pipeline only."""
from __future__ import annotations
import contextlib,hashlib,os,stat,subprocess as sp,sys
from pathlib import Path
import activation_file as a
import authorize_transport as auth
import carrier,payload,production_recipe
from wrapper_lab import LabSigner,pack
from stage_ready import store_boot_proof

SYS_UUID='b1290000-0000-0000-0000-00005ace0a63'
B_UUID='b1290000-0000-0000-0000-00005aceb001'

def selected_target(root,original_verified,work,candidate):
    n='spacewar-boot-'+payload.ABI+'_'+payload.expected_names()['spacewar-boot-'+payload.ABI]+'_arm64.deb'
    path=original_verified/n
    package_target=work/'public-boot-release'
    package_target.mkdir(mode=0o700)
    sp.run(['/usr/bin/dpkg-deb','-x',str(path),str(package_target)],check=True,timeout=40)
    art=package_target/'usr/lib/spacewar/boot'/payload.ABI/'boot.img'
    blob=art.read_bytes()
    carrier.official(blob)
    assert root.parent==work and candidate.read_bytes()!=blob # exact older releases
    return blob

def extract_signed_modules(verified,work):
    package='linux-image-spacewar-'+payload.ABI
    n=package+'_'+payload.expected_names()[package]+'_arm64.deb'
    root=work/'public-kernel-release'
    root.mkdir(mode=0o700)
    sp.run(['/usr/bin/dpkg-deb','-x',str(verified/n),str(root)],check=True,timeout=40)
    return root

def receive_full(work,root,cap,ram,verified,actual_key,old):
    assert os.geteuid()==0 and os.uname().machine=='aarch64' and work.parent==Path('/tmp')
    assert work.name.startswith('sw-cumulative-arm64.')
    assert root==work/'old' and ram==work/'ram' and (work/'working.raw').stat().st_size==8<<30
    original=selected_target(root,verified,work,old)
    kernel=extract_signed_modules(verified,work)
    # Remove only first verification RAM transaction while composing genuine
    # transport. Do not touch the original copied ext4 outside the staged APIs.
    import shutil
    shutil.rmtree(verified)
    signer_root=work/'wrapper-lab';signer_root.mkdir(mode=0o700)
    signer=LabSigner(signer_root)
    verifier=Path(os.environ['SW_EXACT_VERIFIER'])
    assert verifier.is_absolute() and verifier.name=='sqv'
    temporary,normal,wire,cfg,_,_=pack(root,kernel,original,cap.read_bytes(),work/'jail',verifier,signer)
    if len(os.environ.get('SPACEWAR_QA_COMPLETE_PRIVATE_ARCHIVE',''))==3 and os.environ.get('SPACEWAR_QA_COMPLETE_PRIVATE_ARCHIVE')=='yes':
        import assembled_lab
        assembled_lab.prepare(work,temporary,normal,wire,signer,actual_key)

    release_b,recipe=production_recipe.unsigned_normal(original,carrier.parse_boot(normal).ramdisk,signer.pub,signer.fpr)
    recipe_sig=signer.sign(recipe,'private-unsigned-recipe')
    release_stage,release_wire,release_manifest=production_recipe.stage_after_external_signature(
        original,carrier.parse_boot(temporary).ramdisk,release_b,recipe,recipe_sig,cap.read_bytes(),signer.pub,signer.fpr)
    try:production_recipe.confirm_release_control(release_manifest,b'',signer.pub,release_stage,release_b,release_wire,original)
    except ValueError:pass
    else:raise AssertionError('Private stand-in signature obtained release authority')
    for part in (release_stage,release_b):
        idx=carrier.inspect_initrd(carrier.parse_boot(part).ramdisk)
        assert 'etc/spacewar-lab-not-for-device' not in idx and 'init' in idx
    print('SPACEWAR_EXACT_PRODUCTION_RECIPE_PRIVATE_UNSIGNED_MEASURED_RELEASE_BLOCKED',
          len(release_stage),len(release_b),len(release_wire),flush=True)
    bad=auth.sealed(wire[:-1]+bytes([wire[-1]^1]))
    try:
        try:auth.receive(bad,cfg,signer.pub,actual_key,ram,required_purpose='lab')
        except ValueError:pass
        else:raise AssertionError('tampered whole package authorized')
    finally:os.close(bad)
    assert not list(ram.iterdir())
    actual=auth.sealed(wire)
    try:
        try:auth.receive(actual,cfg,signer.pub,actual_key,ram)
        except ValueError:pass
        else:raise AssertionError('disposable signer qualified for production')
        msg=auth.receive(actual,cfg,signer.pub,actual_key,ram,required_purpose='lab')
    finally:os.close(actual)
    assert msg.normal==normal and len(list(msg.packages.glob('*.deb')))==13 and msg.descriptor==auth.descriptor(normal)
    shutil.rmtree(msg.packages)
    # Verify actual production-shaped bytes from independent disposable key;
    # release control was independently refused above, so cannot publish.
    release_cfg=auth.configure(release_wire,signer.fpr,signer.pub,original,purpose='production')
    actual=auth.sealed(release_wire)
    try:msg=auth.receive(actual,release_cfg,signer.pub,actual_key,ram)
    finally:os.close(actual)
    assert msg.normal==release_b and len(list(msg.packages.glob('*.deb')))==13 and msg.descriptor==recipe
    print('SPACEWAR_REAL_SIGNED_WHOLE_CARRIER_TO_PACKAGE_DEPOSIT_OK',flush=True)
    return msg,signer.pub,signer.fpr

def activate_copy(work,outer_fd,volume,old,bundle,prepared):
    """Emulate HOST ABL commit on isolated loop B, not the removed PID1 writer."""
    verified,key,fpr=bundle
    import abl_receipt as ar,baseline,generation as g,normal_reconcile
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'boot'))
    from test_block_lease import Disposable,EDGE
    assert work.parent==Path('/tmp') and work.name.startswith('sw-cumulative-arm64.')
    assert prepared['status']=='prepared-not-activated'
    proof=store_boot_proof(work/'old',prepared,verified)
    src=hashlib.sha256(old).hexdigest()
    profile,=[r for r in baseline.catalog() if r['boot_sha256']==src]
    sess=ar.fresh_session()
    bg,dg=EDGE['boot_b'][3],EDGE['userdata'][3]
    assert (work/'old'/g.DEPLOY/'boot-saves'/(src+'.img')).read_bytes()==old
    old_medium=ar.medium_digest(old)
    new_medium=ar.medium_digest(verified.normal)
    raw=ar.sign(sess,dict(nonce='1a'*16,authority=carrier.TARGET_AUTHORITY,abi=carrier.TARGET_ABI,
        old_boot_sha256=src,old_boot_bytes=len(old),old_medium_sha256=old_medium,
        source_number=profile['number'],source_authority=profile['signed_manifest_sha256'],
        descriptor_sha256=verified.descriptor_sha256,normal_sha256=g.digest(verified.normal),
        normal_bytes=len(verified.normal),normal_medium_sha256=new_medium,boot_b_partuuid=bg,userdata_partuuid=dg,
        ext4_uuid=volume,candidate=prepared['candidate'][1],fallback=prepared['fallback'][1],
        disk_receipt_sha256=g.digest((proof/'ready.json').read_bytes()),bootloader_serial_sha256=ar.loader_digest(
        'androidboot.serialno=fixture-abl')))
    with open_directory(proof) as d:ar.write_last(d,raw)
    assert ar.check(raw,nonce='1a'*16,epoch=sess.epoch,key=sess.public)['normal_sha256']==g.digest(verified.normal)
    p=work/'separate-disposable-gpt';p.mkdir(mode=0o700)
    assert verified.normal[0:8]==b'ANDROID!'
    with Disposable(p/'disk.raw',old,logical=4096) as disk:
        import block_lease as block
        with disk.parent() as parent,disk.part(2) as fd:
            scope=block.inspect(fd,parent,writing=False)
        io=block.BlockIO(scope,disk.parent,lambda x:x==scope)
        with disk.part(2) as fd,io.enter(fd,False):
            lookup,found,_=a._medium_observe(fd,[{'sha256':src,'bytes':len(old)}],io=io)
            assert lookup is not None and found==old_medium and disk.protected()==disk.before
        for wrong in ((verified.normal,'00000000-0000-0000-0000-000000000033'),(old,bg)):
            data,guid=wrong
            try:normal_reconcile.verify_abl_commit(outer_fd,volume,data,key,fpr,verified.descriptor_sha256,
                                                   boot_guid=guid,data_guid=dg)
            except ValueError:pass
            else:raise AssertionError('Refused incorrect ABL result admitted')
        # Separate explicit FIXTURE behind actual loop-backed 4K GPT. No
        # production device or raw writer API is invoked by the stage side.
        with disk.part(2,write=True) as medium,io.enter(medium,True):
            image=verified.normal+bytes(a.SIZE-len(verified.normal))
            for offset in range(0,len(image),block.MAXCHUNK):
                data=image[offset:offset+block.MAXCHUNK]
                assert io.write(medium,data,offset)==len(data)
            os.fsync(medium)
        with disk.part(2) as fd,io.enter(fd,False):
            row,dig,current=a._medium_observe(fd,[{'sha256':g.digest(verified.normal),'bytes':len(verified.normal)}],io=io)
        assert row is not None and dig==new_medium and current==verified.normal and disk.protected()==disk.before
        ready=normal_reconcile.verify_abl_commit(outer_fd,volume,current,key,fpr,verified.descriptor_sha256,
                                                 boot_guid=bg,data_guid=dg)
        assert ready==(tuple(prepared['candidate']),tuple(prepared['fallback']))
        print('SPACEWAR_ABL_STAGING_SIGNATURE_SEPARATE_FROM_DISPOSABLE_B_COMMIT_OK',flush=True)

@contextlib.contextmanager
def open_directory(path):
    d=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY|os.O_CLOEXEC)
    try:yield d
    finally:os.close(d)

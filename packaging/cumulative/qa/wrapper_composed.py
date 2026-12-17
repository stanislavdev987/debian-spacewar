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
    print('SPACEWAR_REAL_SIGNED_WHOLE_CARRIER_TO_PACKAGE_DEPOSIT_OK',flush=True)
    return msg,signer.pub,signer.fpr

def activate_copy(work,outer_fd,volume,old,bundle,prepared):
    verified,key,fpr=bundle
    import normal_reconcile
    import block_lease as block
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'boot'))
    from test_block_lease import Disposable,EDGE
    assert work.parent==Path('/tmp') and work.name.startswith('sw-cumulative-arm64.')
    assert prepared['status']=='prepared-not-activated'
    store_boot_proof(work/'old',prepared,verified)
    p=work/'separate-disposable-gpt';p.mkdir(mode=0o700)
    src=hashlib.sha256(old).hexdigest()
    with Disposable(p/'disk.raw',old,logical=4096) as disk:
        with disk.parent() as parent,disk.part(2) as bf:
            scope=block.inspect(bf,parent,writing=False)
        assert scope.logical==scope.physical==4096 and scope.boot_b_guid==EDGE['boot_b'][3]
        binding=a.Binding(a.MODEL,'b',volume,EDGE['userdata'][3],scope.boot_b_guid,scope.gpt_sha256)
        writes=0
        def writer(signed,pin):
            nonlocal writes
            assert signed==binding.checked() and pin==verified.descriptor_sha256
            writes+=1
            return disk.part(2,write=True)
        def admission():
            return a.Admission(binding,verified.signed_payload_sha256,src,a.identity(outer_fd),True,True,True)
        lease=block.BlockLease(scope,disk.parent,lambda:disk.part(2),writer,lambda p:p==scope,admission)
        worker=block.BlockActivation(verified.descriptor,verified.descriptor_sha256,payload.I_HASH,payload.ABI,
                                 verified.signed_payload_sha256,verified.normal,lease)
        worker.apply(outer_fd)
        assert writes==1
        worker.apply(outer_fd)
        assert writes==1
        with lease.reader() as fd:
            row,dig,_=a._medium_observe(fd,[{'sha256':carrier.h(verified.normal),'bytes':len(verified.normal)}],io=lease.io)
        assert row is not None and dig==a.medium_digest(verified.normal) and disk.protected()==disk.before
        backup=work/'old'/'.__spacewar_deploy/activation-b-v1/old.img'
        assert backup.read_bytes()==old
        ready=normal_reconcile.verify_commit(outer_fd,volume,verified.normal,key,fpr,verified.descriptor_sha256)
        assert ready==(tuple(prepared['candidate']),tuple(prepared['fallback']))
        print('SPACEWAR_NORMAL_AUTHENTICATED_READY_CARRIER_READONLY_RECONCILE_OK',flush=True)
        print('SPACEWAR_REAL_SIGNED_NORMAL_WRAPPER_AND_FULL_LEDGER_DIRECT_GPT_BLOCK_B_OK',flush=True)

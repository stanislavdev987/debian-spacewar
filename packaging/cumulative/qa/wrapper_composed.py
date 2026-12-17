"""Genuine whole bytes in the native disposable loop-ext4 pipeline only."""
from __future__ import annotations
import contextlib,hashlib,os,stat,subprocess as sp
from pathlib import Path
import activation_file as a
import authorize_transport as auth
import carrier,payload
from wrapper_lab import LabSigner,pack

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
    _,normal,wire,cfg,_,_=pack(root,kernel,original,cap.read_bytes(),work/'jail',verifier,signer)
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
    return msg

def activate_copy(work,outer_fd,volume,old,verified,prepared):
    assert work.parent==Path('/tmp') and work.name.startswith('sw-cumulative-arm64.')
    assert prepared['status']=='prepared-not-activated'
    media=work/'confirmed-old-B-disposable.media'
    with media.open('xb') as f:
        f.write(old);f.truncate(a.SIZE);f.flush();os.fsync(f.fileno())
    st=media.stat()
    source=hashlib.sha256(old).hexdigest()
    binding=a.Binding(a.MODEL,'b',volume,SYS_UUID,B_UUID,'b'*64)
    class Lease:
        writes=0
        def admission(self):
            # This is a strictly disposable hardware surrogate only. All
            # package/original/descriptor/ledger/mount checks are genuine.
            return a.Admission(binding,verified.signed_payload_sha256,source,a.identity(outer_fd),True,True,True)
        @contextlib.contextmanager
        def reader(self):
            fd=os.open(media,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
            try:yield fd
            finally:os.close(fd)
        @contextlib.contextmanager
        def writer(self,expected,pin):
            assert expected==binding.checked() and pin==verified.descriptor_sha256
            fd=os.open(media,os.O_RDWR|os.O_NOFOLLOW|os.O_CLOEXEC)
            s=os.fstat(fd)
            assert stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_ino==st.st_ino and s.st_dev==st.st_dev
            self.writes+=1
            try:yield fd
            finally:os.close(fd)
    l=Lease()
    worker=a.Activation(verified.descriptor,verified.descriptor_sha256,payload.I_HASH,payload.ABI,
                        verified.signed_payload_sha256,verified.normal,l)
    worker.apply(outer_fd)
    assert l.writes==1
    worker.apply(outer_fd)
    assert l.writes==1
    with l.reader() as fd:
        row,dig,_=a._medium_observe(fd,[{'sha256':carrier.h(verified.normal),'bytes':len(verified.normal)}])
    assert row is not None and dig==a.medium_digest(verified.normal)
    backup=work/'old'/'.__spacewar_deploy/activation-b-v1/old.img'
    assert backup.read_bytes()==old
    print('SPACEWAR_REAL_SIGNED_NORMAL_WRAPPER_AND_FULL_LEDGER_FILE_B_ACTIVATION_OK',flush=True)

"""Closed production controller up through the sealed dual-root/boot proof.

No boot-sector write implementation lives here. A separately qualified media
transaction may request the exact signed B lease after the ready proof.
"""
import contextlib,os,time
from pathlib import Path
import authorize_transport,carrier,early_controller,early_media,generation,persistent_policy,prepare_generations

def store_boot_proof(outer,prepared,memo):
    if (type(memo) is not authorize_transport.Verified or
        prepared.get('status')!='prepared-not-activated' or prepared.get('authority')!=carrier.TARGET_AUTHORITY):
        raise ValueError('Both exact signed ready generations are mandatory')
    if carrier.h(memo.descriptor)!=memo.descriptor_sha256:
        raise ValueError('Descriptor bytes differ from immutable release anchor')
    d=authorize_transport.validated_descriptor(memo.descriptor,memo.normal)
    source={r['sha256'] for r in d['sources']}
    if prepared.get('old_boot') not in source:
        raise ValueError('Prepared old recovery does not correspond to descriptor')
    deploy=outer/generation.DEPLOY
    controls=prepare_generations.make_private(deploy,'signed-boot-transition')
    # Ready digests and key binding are durable before any raw B write.
    path=prepare_generations.make_private(controls,memo.descriptor_sha256)
    prepare_generations.durable_file(path,'descriptor.json',memo.descriptor)
    prepare_generations.durable_file(path,'descriptor.sig',memo.descriptor_signature)
    prepare_generations.durable_file(path,'ready.json',generation.canonical(dict(
        format='spacewar-boot-transition-v1',generation=carrier.TARGET_AUTHORITY,
        volume=prepared['volume'],descriptor_sha256=memo.descriptor_sha256,
        candidate=prepared['candidate'],fallback=prepared['fallback'],old_boot=prepared['old_boot'])))
    return path

@contextlib.contextmanager
def prepare_qualified(bundle):
    """Real approved code up to readiness; never auto-write B or reboot.

    Hardware PMIC and Device role are real and forcibly unavailable in lab.
    Completion still requires independently qualified direct-I/O transaction.
    """
    early_media.ident_boot_environment('stage')
    if type(bundle) is not early_controller.Admitted:raise ValueError('Signed functional transfer must complete first')
    with persistent_policy.coherent_staging_volume(bundle) as (outer,holder):
        apt=early_controller.fixed_leaf('/etc/spacewar-apt-release-key.asc',65536)
        reader,boot=early_media.parts()
        old=bundle.qualified_original
        def check(source,fstype_uuid):
            early_media.ident_boot_environment('stage')
            if early_media.parts()!=(reader,boot) or persistent_policy.read_kernel_birth(holder)!=reader.rdev or (
               source['original_boot_sha256'],fstype_uuid)!=(old['boot_sha256'],bundle.ext4_uuid):
                return False
            if not 0<=time.monotonic()-persistent_policy.recheck_power(old['boot_sha256']).sampled_monotonic<=12:
                return False
            fd=early_media.open_ro(boot)
            try:
                b,_=early_media.gpt_uuid(fd,'boot_b')
                return b==bundle.boot_b_partuuid and early_media.known_b(fd)==old
            finally:os.close(fd)
        ready=prepare_generations.prepare(outer,bundle.ext4_uuid,old,bundle.packages.packages,apt,
                                          Path('/usr/libexec/spacewar-dpkg-jail'),check)
        binding=persistent_policy.qualify(bundle,holder)
        path=store_boot_proof(outer,ready,bundle.packages)
        yield ready,binding,holder,path,bundle.packages

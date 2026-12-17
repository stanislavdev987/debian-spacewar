"""Private assembled archive rehearsal; hard-closed to any execution/release."""
import os,subprocess,sys,zipfile,io
from pathlib import Path
C=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(C))
import assemble_abl_kit as a,baseline,carrier,generation as g,rollback_asset

def prepare(work,stage,normal,wire,signer,apt_key):
    assert work.parent==Path('/tmp') and work.name.startswith('sw-cumulative-arm64.')
    assert os.geteuid()==0 and os.uname().machine=='aarch64' and len(apt_key)<=65536
    assert carrier.inspect_initrd(carrier.parse_boot(stage).ramdisk).get('etc/spacewar-lab-not-for-device')
    assert carrier.inspect_initrd(carrier.parse_boot(normal).ramdisk).get('etc/spacewar-lab-not-for-device')
    # Public signed boot histories. No distribution of firmware, archives,
    # ephemeral signer, or even the final built lab bytes from this runner.
    root=work/'known-legacy';root.mkdir(mode=0o700)
    for r in baseline.catalog():
        if r['number'] not in {9,10,11}:continue
        d=root/str(r['number']); d.mkdir(mode=0o700)
        tag=r['signed_tag']
        for n in ('SHA256SUMS','SHA256SUMS.asc',rollback_asset.package_name(r)):
            url='https://github.com/stanislavdev987/debian-spacewar/releases/download/'+tag+'/'+n
            subprocess.run(['curl','--proto','=https','--proto-redir','=https','-fLsS','--max-time','60',
                            '--max-filesize','25165824','--retry','2',url,'-o',str(d/n)],
                            check=True,stdin=subprocess.DEVNULL,timeout=150)
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:old={f"rollback-{r['number']}.img":a.signed_asset_for(fd,r,apt_key) for r in baseline.catalog() if r['number'] in {9,10,11}}
    finally:os.close(fd)
    manifest=carrier.make_manifest(stage,normal,wire,purpose='lab',release_key=carrier.RELEASE_PRIMARY,kit_signer=signer.fpr)
    signature=signer.sign(manifest,'standalone-private-lab-archive')
    source=(C/'host/install-spacewar12-abl.sh').read_bytes()
    assert b"readonly APPROVED_KIT_PRIMARY=''" in source and b"readonly APPROVED_CERT_SHA256=''" in source
    data=dict(old,**{'install-spacewar12-abl.sh':source,'wrapper-manifest.json':manifest,
                    'wrapper-manifest.sig':signature,'wrapper-key.asc':signer.pub,'temporary-v2.img':stage,
                    'normal-b-v2.img':normal,'transfer-12.bin':wire,
                    a.DOC:b'INERT PRIVATE QA, NOT FOR ANY PHONE.\n'})
    result=a.package(data)
    with zipfile.ZipFile(io.BytesIO(result),'r') as z:
        assert len(z.namelist())==12 and z.testzip() is None
        assert carrier.check_manifest(z.read('wrapper-manifest.json'),purpose='lab',release_key=carrier.RELEASE_PRIMARY,kit_signer=signer.fpr)['purpose']=='lab'
        carrier.detached(z.read('wrapper-manifest.json'),z.read('wrapper-manifest.sig'),z.read('wrapper-key.asc'),signer.fpr)
        for n,b in old.items():assert g.digest(z.read(n))==g.digest(b)
    print('SPACEWAR_SINGLE_INERT_KIT_PRIVATE_LAB_VERIFIED_NOT_PUBLISHED',len(result),g.digest(result),flush=True)

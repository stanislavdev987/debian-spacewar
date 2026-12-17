"""One reproducible release file after independent authorization; no signing or upload.

Production verification is deliberately unavailable without both previously
reviewed independent publisher pins. This helper never invents them.
"""
from pathlib import Path
import io,os,re,stat,zipfile
import baseline,carrier,generation as g,payload,production_recipe,rollback_asset

C=Path(__file__).resolve().parent
RELEASE_LIMIT=160<<20
DOC='README-RU.md'
NAMES=tuple(sorted({'install-spacewar12-abl.sh','wrapper-manifest.json','wrapper-manifest.sig',
                    'wrapper-key.asc','temporary-v2.img','normal-b-v2.img','transfer-12.bin',
                    'rollback-9.img','rollback-10.img','rollback-11.img',DOC,'SHA256SUMS'}))
DATE=(2026,12,17,0,0,0)
def need(ok,msg):
    if not ok:raise ValueError(msg)
def read(parent,n,maximum):
    f=os.open(n,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=parent)
    try:return rollback_asset.read_fd(f,maximum)
    finally:os.close(f)
def inject_verified_certificate(source,keypin,certificate_sha256):
    need(type(source) is bytes and source.startswith(b'#!/data/data/com.termux/files/usr/bin/bash\n') and
         keypin!=payload.PRIMARY and carrier.SIG_KEY.fullmatch(keypin) and
         re.fullmatch(r'[a-f0-9]{64}',certificate_sha256),'Independent approved kit-only signer required')
    fields=(('APPROVED_KIT_PRIMARY',keypin),('APPROVED_CERT_SHA256',certificate_sha256))
    for k,v in fields:
        old=("readonly "+k+"=''\n").encode()
        need(source.count(old)==1,'Host trust must be inserted into the exact reviewed script, once')
        source=source.replace(old,("readonly "+k+"='"+v+"'\n").encode())
    return source

def package(member_bytes):
    """Only deterministic data formatting; not an authority check or exporter."""
    need(type(member_bytes) is dict and set(member_bytes)==set(NAMES)-{'SHA256SUMS'} and
         all(type(x) is bytes and len(x)>0 for x in member_bytes.values()),
         'Whole kit must be flat, unambiguous and complete')
    need(sum(len(x) for x in member_bytes.values())<RELEASE_LIMIT,'Bounded physical download')
    hashes=''.join(g.digest(member_bytes[n])+'  '+n+'\n' for n in sorted(member_bytes)).encode('ascii')
    values=dict(member_bytes,SHA256SUMS=hashes)
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_STORED,allowZip64=False) as archive:
        for n in NAMES:
            row=zipfile.ZipInfo(n,DATE);row.create_system=3
            mode=0o100755 if n=='install-spacewar12-abl.sh' else 0o100644
            row.external_attr=mode<<16
            archive.writestr(row,values[n])
    result=out.getvalue()
    with zipfile.ZipFile(io.BytesIO(result),'r') as archive:
        need(tuple(archive.namelist())==NAMES and archive.testzip() is None,'New archive failed full CRC inspection')
        for n in NAMES:
            need(g.digest(archive.read(n))==g.digest(values[n]),'Archive re-read digest changed')
    return result

def signed_asset_for(parent,profile,apt_key):
    d=os.open(str(profile['number']),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=parent)
    try:
        index=read(d,'SHA256SUMS',16<<10)
        signature=read(d,'SHA256SUMS.asc',16<<10)
        f=os.open(rollback_asset.package_name(profile),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=d)
        try:return rollback_asset.get_assets(profile,f,index,signature,apt_key)
        finally:os.close(f)
    finally:os.close(d)

def assemble(manifest,detached,kit_key,stage,normal,wire,official,history_fd,apt_key):
    """Return one verified ZIP only if exact scoped authorization already exists.

    The caller must additionally authenticate resulting entire ZIP or host
    command before execution. Signing only its nested manifest does not prove
    an unpacked shell script is genuine. No publication is performed here.
    """
    s=os.fstat(history_fd)
    need(stat.S_ISDIR(s.st_mode) and not s.st_mode&0o022 and s.st_uid in {0,os.geteuid()},'Need privately staged history')
    production_recipe.confirm_release_control(manifest,detached,kit_key,stage,normal,wire,official)
    cap,n,d,sg=carrier.unpack_transport(wire)
    import authorize_transport as transport
    transport.validated_descriptor(d,normal)
    need(normal==n and len(cap)==carrier.OFFICIAL_CAPSULE_SIZE and g.digest(cap)==carrier.OFFICIAL_CAPSULE_HASH,
         'Signed transport and standalone normal image mismatch')
    carrier.detached(d,sg,kit_key,production_recipe.APPROVED_PRODUCTION_SIGNER)
    need(g.digest(apt_key)==payload.KEY,'Historical archive signed key bytes changed')
    assets={f'rollback-{p["number"]}.img':signed_asset_for(history_fd,p,apt_key) for p in baseline.catalog() if p['number'] in {9,10,11}}
    src=(C/'host/install-spacewar12-abl.sh').read_bytes()
    host=inject_verified_certificate(src,production_recipe.APPROVED_PRODUCTION_SIGNER,production_recipe.APPROVED_PRODUCTION_CERT_SHA)
    return package(dict(assets,**{'install-spacewar12-abl.sh':host,'wrapper-manifest.json':manifest,
                   'wrapper-manifest.sig':detached,'wrapper-key.asc':kit_key,'temporary-v2.img':stage,
                   'normal-b-v2.img':normal,'transfer-12.bin':wire,DOC:(C/'ABL-INSTALL-REVIEW-RU.md').read_bytes()}))

#!/usr/bin/env bash
# Build the standalone development candidate on native Linux ARM64.
# No install hooks and no enabled systemd service.
set -euo pipefail
export LC_ALL=C SOURCE_DATE_EPOCH=1797033600
here=$(cd -- "$(dirname -- "$0")" && pwd)
[[ $(dpkg --print-architecture) == arm64 ]] || { echo "A native Debian ARM64 build host is required" >&2; exit 1; }
[[ $# == 1 ]] || { echo "usage: $0 EXISTING_ARTIFACT_DIR" >&2; exit 2; }
out=$(realpath -- "$1")
version=$(python3 -IB "$here/../ci/public.py" --version spacewar-bootctrl)
[[ -d "$out" && ! -e "$out/spacewar-bootctrl_${version}_arm64.deb" ]] || exit 1
python3 -B - "$here" "$out" "$version" <<'PY'
import hashlib,runpy,subprocess,sys,tempfile
from pathlib import Path
srcdir=Path(sys.argv[1]);out=Path(sys.argv[2]);version=sys.argv[3]
helper=runpy.run_path(str(srcdir.parent/'ci/test-spacewar-qbootctl.py'))
with tempfile.TemporaryDirectory(prefix='spacewar-bootctrl-deb-') as tmp:
    t=Path(tmp);src=t/'upstream'
    helper['prepare_sources'](src,None)
    durability=srcdir/'qbootctl-no-false-success.patch'
    patch_bytes=durability.read_bytes()
    patch_hash=hashlib.sha256(patch_bytes).hexdigest()
    if patch_hash!="cbebceb265cf2c2c039bd9cd297350e7aa8daf740fb509c735783bc5b0a1c2c7":
        raise ValueError('Unexpected durability patch hash')
    subprocess.run(['patch','--batch','--fuzz=0','-p1','-i',str(durability)],cwd=src,check=True)
    root=t/'pkg';usr=root/'usr';sbin=usr/'sbin';sbin.mkdir(parents=True)
    lib=usr/'lib/spacewar-bootctrl';lib.mkdir(parents=True)
    doc=usr/'share/doc/spacewar-bootctrl';doc.mkdir(parents=True)
    (root/'DEBIAN').mkdir()
    q=lib/'qbootctl'
    # Relative input names keep assert/__FILE__ free of random build paths.
    subprocess.run(['cc','-O2','-fstack-protector-strong','-Wl,-z,now','-Wl,-z,relro',
                    '-std=gnu11','-o',str(q),
                    'qbootctl.c','bootctrl_impl.c','gpt-utils.c','ufs-bsg.c','crc32.c'],cwd=src,check=True)
    raw=q.read_bytes()
    assert len(raw)>64 and raw[:6]==b'\x7fELF\x02\x01' and int.from_bytes(raw[18:20],'little')==183
    (lib/'qbootctl.sha256').write_text(hashlib.sha256(raw).hexdigest()+'\n')
    (lib/'qbootctl.patch.sha256').write_text(patch_hash+'\n')
    (doc/'qbootctl-no-false-success.patch').write_bytes(patch_bytes)
    p=sbin/'spacewar-confirm-boot';p.write_bytes((srcdir/'spacewar-confirm-boot').read_bytes());p.chmod(0o755)
    (doc/'README-RU.md').write_bytes((srcdir/'README-RU.md').read_bytes())
    # Upstream source + instrumented developer test are different things.
    # Include the exact complete C/header source needed to reconstruct the binary.
    import tarfile
    copy=doc/'qbootctl-source.tar'
    with tarfile.open(copy,'w') as archive:
        for f in sorted(src.iterdir()):
            info=archive.gettarinfo(str(f),arcname=f.name);info.mtime=0;info.uid=info.gid=0;info.uname=info.gname='root'
            with f.open('rb') as data:archive.addfile(info,data)
    common=Path('/usr/share/common-licenses/GPL-3')
    (doc/'copyright').write_bytes(
        b'Source: https://github.com/linux-msm/qbootctl\nVersion: 0.2.2 (39a6e6daaf029fb0a083777679a15ea2c18f72de), with local durability patch\nLicense: GPL-3.0-or-later\n\n'
        +common.read_bytes())
    (root/'DEBIAN/control').write_text(
        f'Package: spacewar-bootctrl\nVersion: {version}\nArchitecture: arm64\n'
        'Maintainer: Debian Spacewar developers <root@localhost>\n'
        'Depends: libc6, python3, systemd, util-linux, fdisk\n'
        'Description: Manually verify and confirm a healthy Spacewar Debian B boot\n'
        ' No automatic board changes, service, upgrade hook or reboot.\n')
    subprocess.run(['dpkg-deb','--root-owner-group','--build',str(root),str(out/f'spacewar-bootctrl_{version}_arm64.deb')],check=True)
PY

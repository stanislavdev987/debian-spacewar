#!/bin/bash
set -euo pipefail
export LC_ALL=C
umask 077
[[ "$(uname -m)" == aarch64 && $EUID -ne 0 ]]
[[ ${SPACEWAR_BUILD_ID:-} == 49995545312 ]]
mkdir -m 700 fixture fixture/{debs,old,proofs} cache
python3 -B - <<'PY'
from pathlib import Path
import sys,shutil
sys.path.insert(0,'packaging/apt')
from publish import current_files,validate_input
src=Path('input-rc')
names=current_files()
assert len(names)==13
validate_input(src,names)
for p in sorted(names):
    shutil.copyfile(src/p,Path('fixture/debs')/p)
print('SPACEWAR_RC_EXACT_13_SOURCE_AND_DEB_HASHES_OK')
PY
(cd input-image
 grep -E '^[0-9a-f]{64}  rootfs\.img\.zst\.[0-9]{2}$' SHA256SUMS | sha256sum --strict --quiet -c -
 cat rootfs.img.zst.[0-9][0-9] | zstd -qdc | dd of=rootfs.img iflag=fullblock bs=4M conv=sparse status=none
 sha256sum --strict -c SHA256SUMS.raw)
curlget() { curl --proto '=https' --proto-redir '=https' -fLsS --max-time 45 --retry 2 "$1" -o "$2"; }
pages=https://stanislavdev987.github.io/debian-spacewar/apt
dist=$pages/dists/trixie-spacewar
curlget "$dist/InRelease" fixture/proofs/InRelease
gpg --no-options --batch --no-tty --dearmor -o cache/spacewar.gpg packaging/apt/archive-key.asc
gpgv --keyring "$PWD/cache/spacewar.gpg" --status-fd=1 -o cache/Release fixture/proofs/InRelease >cache/gpg.stat
grep -Eq '^\[GNUPG:\] VALIDSIG .* E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A$' cache/gpg.stat
read -r sha size < <(awk '$3=="main/binary-arm64/Packages" && length($1)==64 {print $1,$2}' cache/Release)
[[ $sha =~ ^[0-9a-f]{64}$ && $size =~ ^[0-9]{1,8}$ ]]
curlget "$dist/main/binary-arm64/by-hash/SHA256/$sha" fixture/proofs/Packages
printf '%s  fixture/proofs/Packages\n' "$sha" | sha256sum --strict -c -
[[ $(stat -c %s fixture/proofs/Packages) == "$size" ]]
f=spacewar-workstation_0.1.1-1+ci49972059687_arm64.deb
curlget "$pages/pool/main/$f" "fixture/old/$f"
echo "a23e6c904df550060b855ccad4a8ba1126f311fe3310108481847d025455caae  fixture/old/$f" | sha256sum --strict -c -
echo SPACEWAR_PUBLIC_SIGNED_BASE_INDEX_OK
f=busybox-static_1.37.0-6+b9_arm64.deb
for host in https://deb.debian.org/debian https://snapshot.debian.org/archive/debian/20261215T000000Z; do
 if curlget "$host/pool/main/b/busybox/$f" "cache/$f"; then break; fi
done
echo "c833be48abfa16bc19c4966ec93e289ff1ce5d2f1476cad3a57bd105378cd15c  cache/$f" | sha256sum --strict -c -

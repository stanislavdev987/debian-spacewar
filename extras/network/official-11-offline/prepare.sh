#!/bin/bash
set -euo pipefail
export LC_ALL=C
umask 077
[[ $(uname -m) == aarch64 && $EUID -ne 0 &&
 ${GITHUB_REF:-} == refs/heads/qa/official-11-apt-offline &&
 ! -v GH_TOKEN && ! -v GITHUB_TOKEN && ! -v APT_SIGNING_SUBKEY_B64 ]]
mkdir -m 700 cache fixture
curlget() { curl --proto '=https' --proto-redir '=https' -fLsS --max-time 120 --max-filesize "$3" --retry 2 "$1" -o "$2"; }
host=https://github.com/stanislavdev987/debian-spacewar/releases/download/apt-50020025288
curlget "$host/apt-state.tar" cache/apt-state.tar 69713920
curlget "$host/apt-state.tar.asc" cache/apt-state.tar.asc 659
curlget "$host/SHA256SUMS" cache/SHA256SUMS 2764
curlget "$host/SHA256SUMS.asc" cache/SHA256SUMS.asc 659
sha256sum --strict -c <<'S'
4afc02af004a642d2afe6190d78fc31e5b72e0392f0c648195fe26db06205026  cache/apt-state.tar
ff2773a52c195f18eec65341d250b7898ed455814168b02910515fc71a1ad283  cache/apt-state.tar.asc
f450c2483e922b1167c67e62d002b0517ccb9c96a42c9c5229446e06c25adfd1  cache/SHA256SUMS
f69c9d9bb5ca4edb10f28a04bfe97177d78b9da1bb350530741b5f61e898ec71  cache/SHA256SUMS.asc
69f385856b8e37541e5d22a999b76a4945f24bfbe9de0abd79a1598cd3484045  packaging/apt/archive-key.asc
S
gpg --no-options --batch --dearmor -o cache/trusted.gpg packaging/apt/archive-key.asc
primary=E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A
verified() { 
 gpgv --keyring "$PWD/cache/trusted.gpg" --status-fd=1 "$@" >cache/gpg.stat
 grep -Eq "^\[GNUPG:\] VALIDSIG .* $primary$" cache/gpg.stat
}
verified cache/apt-state.tar.asc cache/apt-state.tar
verified cache/SHA256SUMS.asc cache/SHA256SUMS
python3 -IB extras/network/official-11-offline/prepare.py
verified --output cache/Release fixture/repo/dists/trixie-spacewar/InRelease
cmp cache/Release fixture/repo/dists/trixie-spacewar/Release
echo SPACEWAR11_OFFICIAL_HOST_SIGNATURES_OK
(
 cd input-image
 grep -E '^[0-9a-f]{64}  rootfs\.img\.zst\.[0-9]{2}$' SHA256SUMS | sha256sum --quiet --strict -c -
 shopt -s nullglob
 parts=(rootfs.img.zst.[0-9][0-9])
 [[ ${#parts[@]} -gt 0 ]]
 cat -- "${parts[@]}" | zstd -qdc | dd of=rootfs.img iflag=fullblock bs=4M count=2049 conv=sparse status=none
 [[ $(stat -c %s rootfs.img) == 8589934592 ]]
 sha256sum --strict -c SHA256SUMS.raw
)
f=busybox-static_1.37.0-6+b9_arm64.deb
for mirror in https://deb.debian.org/debian https://snapshot.debian.org/archive/debian/20261215T000000Z; do
    if curlget "$mirror/pool/main/b/busybox/$f" "cache/$f" 1048576; then break; fi
done
printf '%s  cache/%s\n' c833be48abfa16bc19c4966ec93e289ff1ce5d2f1476cad3a57bd105378cd15c "$f" | sha256sum --strict -c -

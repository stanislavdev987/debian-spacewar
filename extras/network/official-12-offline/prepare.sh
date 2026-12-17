#!/bin/bash
set -euo pipefail
export LC_ALL=C
umask 077
[[ $(uname -m) == aarch64 && $EUID -ne 0 &&
 ${GITHUB_REF:-} == refs/heads/qa/official-12-apt-offline &&
 ! -v GH_TOKEN && ! -v GITHUB_TOKEN && ! -v APT_SIGNING_SUBKEY_B64 ]]
mkdir -m 700 cache fixture
curlget() { curl --proto '=https' --proto-redir '=https' -fLsS --max-time 120 --max-filesize "$3" --retry 2 "$1" -o "$2"; }
host=https://github.com/stanislavdev987/debian-spacewar/releases/download/apt-50097000800
curlget "$host/apt-state.tar" cache/apt-state.tar 69724160
curlget "$host/apt-state.tar.asc" cache/apt-state.tar.asc 659
curlget "$host/SHA256SUMS" cache/SHA256SUMS 2764
curlget "$host/SHA256SUMS.asc" cache/SHA256SUMS.asc 659
sha256sum --strict -c <<'S'
69b6cf5fa974d827f6ca3a685f5d6b57fac17fd0f03126f14103e8c9742213e4  cache/apt-state.tar
a8459c7e064f313b2156977eb7c81b982ab8515f798505fa7a6f410c8098c951  cache/apt-state.tar.asc
c008fc48f348ed54d5663ec5fd17d862ac28795756c47edb4764a256e69f7c2b  cache/SHA256SUMS
e3a45deca93d38be3677517f3f3470614038dd9c2443af8354629ae9910d2a31  cache/SHA256SUMS.asc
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
python3 -IB extras/network/official-12-offline/prepare.py
verified --output cache/Release fixture/repo/dists/trixie-spacewar/InRelease
cmp cache/Release fixture/repo/dists/trixie-spacewar/Release
echo SPACEWAR12_OFFICIAL_HOST_SIGNATURES_OK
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

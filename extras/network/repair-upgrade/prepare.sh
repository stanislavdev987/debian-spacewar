#!/bin/bash
# Prepare a private QA workspace. No GitHub write, App secret, key export, device or mount.
set -euo pipefail
export LC_ALL=C
umask 077
[[ $(uname -m) == aarch64 && $EUID -ne 0 && ${GITHUB_ACTIONS:-} == true &&
   ${GITHUB_REPOSITORY_ID:-} == 1499586202 &&
   ${GITHUB_REPOSITORY:-} == stanislavdev987/debian-spacewar &&
   ${GITHUB_REF:-} == refs/heads/* && ${GITHUB_REF:-} != refs/heads/main &&
   ! -v APT_SIGNING_SUBKEY_B64 && ! -v APT_PRIMARY_FINGERPRINT && ! -v GNUPGHOME &&
   ! -v GH_TOKEN && ! -v GITHUB_TOKEN ]]
here=$(cd -- "$(dirname -- "$0")" && pwd -P)
mkdir -m 700 fixture fixture/{debs,old,proofs,repair-source} cache cache/signed-10

# GitHub tool in the preceding step already pinned the original ZIP. Never
# treat a ZIP's embedded rootfs manifest as the only copy of the digest.
(
    cd input-image
    [[ ! -e rootfs.img ]]
    test "$(cat SHA256SUMS.raw)" == "bc316bbf4c83961208142093346947ff2e853daf0ec1a1fffda6fbdb3b61c510  rootfs.img"
    grep -E '^[0-9a-f]{64}  rootfs\.img\.zst\.[0-9]{2}$' SHA256SUMS |
        sha256sum --strict --quiet -c -
    shopt -s nullglob
    parts=(rootfs.img.zst.[0-9][0-9])
    [[ ${#parts[@]} -gt 0 ]]
    cat -- "${parts[@]}" | zstd -qdc | dd of=rootfs.img iflag=fullblock bs=4M count=2049 conv=sparse status=none
    [[ $(stat -c %s rootfs.img) == 8589934592 ]]
    sha256sum --strict -c SHA256SUMS.raw
)
curlget() {
    curl --proto '=https' --proto-redir '=https' -fLsS --max-time 120 --retry 2 \
         --max-filesize "$3" "$1" -o "$2"
}
released=https://github.com/stanislavdev987/debian-spacewar/releases/download/apt-49975607627
curlget "$released/apt-state.tar" cache/signed-10/apt-state.tar 69693440
curlget "$released/apt-state.tar.asc" cache/signed-10/apt-state.tar.asc 659
sha256sum --strict -c <<'SUMS'
f1dad02296e498874c13921ff239d656ac03ba7fc4418a948dbe2fc25ec890be  cache/signed-10/apt-state.tar
c3a014861ac40dc044de31c5a77c23d2015a9492ec1a2db7484edd855d29301f  cache/signed-10/apt-state.tar.asc
SUMS

src=https://raw.githubusercontent.com/stanislavdev987/debian-spacewar/35dc7bb99b94131f2ad0632823e122a7ea0cbdc2/desktop/repair-10
(
    cd fixture/repair-source
    while read -r sha file; do
        curlget "$src/$file" "$file" 12000
        printf '%s  %s\n' "$sha" "$file" | sha256sum --strict -c -
    done <<'RUNTIME'
0ac7aefafdd05690ada02811295861250c15438e94c5dd0f3d734cbbb7f1e234 pack.py
23ca5f41fcb2b3dc03d03bc88f752dd292ac7d8d2b8a14d4f4fcf0fa175068e0 spacewar-dtb-production.py
3bd8b45e725c918daf1108bf9f05b22224e5f6293ebb5032e2b8fb44eef29150 runtime-stage.sh
757e236abcb6415c80f040627737529a389d323ff233430d4f90520e4e66001a spacewar-swap
d8e16a8c5555d344c7aa94c1b0e442c1a442046a8bf34bcea70b7d38072c9ce4 storage.conf
8fb58fd906666f00dc12a97e2edf2853cd2c51e017c79752e6d2243b923e0f9b start-native-gnome
217445ece2ed3f43e04bd07553be258a3631a2d3b96dc1e42c4d5863e95af1bb gnome-native.conf
1c08db6ed3af873f227589fa2f28f0308452713b861baed88f2fbcd47f6a65c9 native-defaults
RUNTIME
)
printf '%s\n' SPACEWAR_COMBINED_QA_EXACT_REPAIR_SOURCES_VERIFIED
python3 -IB "$here/sign-fixture.py"
f=busybox-static_1.37.0-6+b9_arm64.deb
for host in https://deb.debian.org/debian https://snapshot.debian.org/archive/debian/20261215T000000Z; do
    if curlget "$host/pool/main/b/busybox/$f" "cache/$f" 1048576; then break; fi
done
echo "c833be48abfa16bc19c4966ec93e289ff1ce5d2f1476cad3a57bd105378cd15c  cache/$f" | sha256sum --strict -c -
printf '%s\n' SPACEWAR_COMBINED_QA_HOST_READY

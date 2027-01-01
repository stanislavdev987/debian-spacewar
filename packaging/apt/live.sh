#!/bin/bash
# SPDX-License-Identifier: MIT
# Read-only GitHub job after Pages. No token, signing material or device access.
set -euo pipefail
export LC_ALL=C
operation=${1:?publish or refresh}
[[ $operation == publish || $operation == refresh ]]
[[ $GITHUB_RUN_ID =~ ^[1-9][0-9]+$ && $GITHUB_REPOSITORY == stanislavdev987/debian-spacewar ]]
d=apt/dists/trixie-spacewar
url="https://stanislavdev987.github.io/debian-spacewar/$d"
assets="https://github.com/$GITHUB_REPOSITORY/releases/download/apt-$GITHUB_RUN_ID"
t=$(mktemp -d)
trap 'rm -rf -- "$t"' EXIT
fetch() { curl --fail --silent --show-error --retry 3 --max-time 120 --proto '=https' --proto-redir '=https' -L "$1" -o "$2"; }
gpg --batch --dearmor --output "$t/key.gpg" packaging/apt/archive-key.asc
verify() { gpgv --keyring "$t/key.gpg" "$@"; }
(
    cd "$t"
    for f in SHA256SUMS SHA256SUMS.asc apt-state.tar apt-state.tar.asc; do fetch "$assets/$f" "$f"; done
    verify SHA256SUMS.asc SHA256SUMS
    grep -E '^[0-9a-f]{64}  apt-state\.tar(\.asc)?$' SHA256SUMS | sha256sum --strict -c -
    verify apt-state.tar.asc apt-state.tar
    # Compare exact signed Release bytes. Allow propagation but never accept an older generation.
    tar -xOf apt-state.tar dists/trixie-spacewar/InRelease > signed
    for i in {1..15}; do
        if fetch "$url/InRelease" InRelease && cmp -s signed InRelease; then break; fi
        sleep 12
    done
    cmp signed InRelease
    verify --output Release InRelease
    grep -Fx "X-Spacewar-Generation: $GITHUB_RUN_ID" Release
    grep -Fx 'Origin: Debian-Spacewar' Release
    grep -Fx 'Suite: trixie-spacewar' Release
    exp=$(sed -n 's/^Valid-Until: //p' Release)
    [[ $(date -ud "$exp" +%s) -gt $(date -u +%s) ]]
    for name in Packages Packages.xz; do
        sha=$(awk -v path="main/binary-arm64/$name" '$3==path {print $1}' Release)
        [[ $sha =~ ^[a-f0-9]{64}$ ]]
        fetch "$url/main/binary-arm64/by-hash/SHA256/$sha" "$name"
        echo "$sha  $name" | sha256sum --strict -c -
    done
    xz -dc Packages.xz | cmp - Packages
    echo "SPACEWAR_APT_PAGES_OK expires=$exp"
)
[[ $operation == publish ]] || exit 0
test "$(uname -m)" = aarch64
cd input-image
grep -Fx "$GITHUB_SHA" SOURCE.txt
grep -Fx 'Профиль: full' SOURCE.txt
grep -E '  rootfs\.img\.zst\.[0-9]{2}$' SHA256SUMS | sha256sum --strict -c -
cat rootfs.img.zst.* | zstd -qd --sparse -o rootfs.img
test "$(stat -c %s rootfs.img)" = 8589934592
grep -E '^[a-f0-9]{64}  rootfs\.img$' SHA256SUMS.raw | sha256sum --strict -c -
# Compare the exact package payloads against the signed asset manifest and
# the approved image. No package is installed and the host APT state is unused.
awk '$2 ~ /_arm64\.deb$/ {print}' SHA256SUMS | sort > "$t/from-image"
awk '$2 ~ /_arm64\.deb$/ {print}' "$t/SHA256SUMS" | sort > "$t/from-release"
test -s "$t/from-image"
cmp "$t/from-image" "$t/from-release"
mkdir root
sudo unshare --pid --fork --mount --propagation private bash -euo pipefail -s -- "$GITHUB_RUN_ID" "$t/from-image" <<'INSIDE'
m=$PWD/root
mount -o loop,nosuid,nodev rootfs.img "$m"
trap 'umount -R "$m"' EXIT
cmp "$m/etc/apt/keyrings/spacewar.asc" ../packaging/apt/archive-key.asc
test -x "$m/usr/lib/spacewar/apt-guard"
test -s "$m/etc/apt/apt.conf.d/94spacewar"
# Temporary image copy on a clean ARM64 runner, not the release or a device.
mount -t proc -o ro,nosuid,noexec,nodev proc "$m/proc"
for f in null urandom random; do
    test -e "$m/dev/$f" || touch "$m/dev/$f"
    mount --bind "/dev/$f" "$m/dev/$f"
done
if [[ -L $m/etc/resolv.conf ]]; then unlink "$m/etc/resolv.conf"; fi
install -m644 /etc/resolv.conf "$m/etc/resolv.conf"
install -m644 "$2" "$m/tmp/expected-debs"
chroot "$m" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C /bin/bash -euo pipefail -s -- "$1" <<'APT'
test "$(dpkg --print-architecture)" = arm64
opts=(-o Dir::Etc::sourcelist=/etc/apt/sources.list.d/spacewar.sources -o Dir::Etc::sourceparts=- -o Acquire::Retries=3 -o APT::Update::Error-Mode=any)
apt-get "${opts[@]}" update
/usr/lib/spacewar/apt-guard check
printf "SPACEWAR_INDEX %s\n" /var/lib/apt/lists/*spacewar*binary-arm64_Packages*
test "$(awk '{print $1}' /var/lib/spacewar/apt/last)" = "$1"
apt-cache "${opts[@]}" policy spacewar-initramfs | tee /tmp/policy
grep -Fq 'https://stanislavdev987.github.io/debian-spacewar/apt' /tmp/policy
# APT displays the host-wide -1 alongside a 500 per-package allowlist.
# Prove the latter selects an upgrade without changing the actual dpkg status.
python3 -B - <<'PIN'
from pathlib import Path
import re
s=Path('/var/lib/dpkg/status').read_text()
s,count=re.subn(r'(^Package: spacewar-system\n(?:[^\n]+\n)*?Version: )[^\n]+',r'\g<1>0~ci-probe',s,flags=re.M)
assert count==1
Path('/tmp/spacewar-test.status').write_text(s)
PIN
apt-get "${opts[@]}" -o Dir::State::status=/tmp/spacewar-test.status -s full-upgrade > /tmp/plan
grep -F 'Inst spacewar-system [0~ci-probe]' /tmp/plan
! grep -q '^Remv ' /tmp/plan || exit 1
echo SPACEWAR_APT_PIN_UPGRADE_OK
install -d -o _apt -m755 /tmp/spacewar-check
cd /tmp/spacewar-check
# An isolated /dev lacks fd/63: avoid process substitution and fail on empty input.
awk -F'  |_' '{print $2 "=" $3}' /tmp/expected-debs > /tmp/selection
mapfile -t selection < /tmp/selection
test "${#selection[@]}" = 14
grep -Fx "spacewar-camera=$(dpkg-query -W -f='${Version}' spacewar-camera)" /tmp/selection
apt-get "${opts[@]}" download "${selection[@]}"
sha256sum --strict -c /tmp/expected-debs
printf '%s\n' "$PWD"/*.deb | /usr/lib/spacewar/apt-guard install
echo "SPACEWAR_APT_ARM64_LIVE_OK packages=${#selection[@]} generation=$1"
APT
INSIDE

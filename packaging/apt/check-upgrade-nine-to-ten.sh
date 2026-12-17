#!/bin/bash
# SPDX-License-Identifier: MIT
# One-off read-only public production QA. Only the disposable copy is writable.
set -euo pipefail
export LC_ALL=C
[[ $(uname -m) == aarch64 ]]
gpg --batch --dearmor --output "$RUNNER_TEMP/apt-key.gpg" packaging/apt/archive-key.asc
cd input-image
grep -Fx 'e184ff1af2f385f392f188d4ed466dd85497a4a2' SOURCE.txt
grep -Fx 'Профиль: full' SOURCE.txt
grep -E '  rootfs\.img\.zst\.[0-9]{2}$' SHA256SUMS | sha256sum --strict -c -
cat rootfs.img.zst.* | zstd -qd --sparse -o disposable.img
test "$(stat -c %s disposable.img)" = 8589934592
sed -n 's/^\([a-f0-9]\{64\}  \)rootfs\.img$/\1disposable.img/p' SHA256SUMS.raw | sha256sum --strict -c -
generation=49975607627
release="https://github.com/stanislavdev987/debian-spacewar/releases/download/apt-$generation"
for f in SHA256SUMS SHA256SUMS.asc; do
    curl --fail --silent --show-error --retry 3 --max-time 120 --proto '=https' --proto-redir '=https' -L "$release/$f" -o "new-$f"
done
gpgv --keyring "$RUNNER_TEMP/apt-key.gpg" new-SHA256SUMS.asc new-SHA256SUMS
grep '  [^ /]*_arm64\.deb$' new-SHA256SUMS > new-packages
test "$(wc -l <new-packages)" -eq 13
mkdir root
sudo unshare --pid --fork --mount --propagation private bash -euo pipefail -s -- "$generation" <<'INSIDE'
m=$PWD/root
mount -o loop,nosuid,nodev disposable.img "$m"
trap 'umount -R "$m"' EXIT
cmp "$m/etc/apt/keyrings/spacewar.asc" ../packaging/apt/archive-key.asc
mount -t proc -o ro,nosuid,noexec,nodev proc "$m/proc"
for f in null urandom random zero; do
    test -e "$m/dev/$f" || touch "$m/dev/$f"
    mount --bind "/dev/$f" "$m/dev/$f"
done
if [[ -L $m/etc/resolv.conf ]]; then unlink "$m/etc/resolv.conf"; fi
install -m644 /etc/resolv.conf "$m/etc/resolv.conf"
install -m644 new-packages "$m/tmp/expected-debs"
# No /sys or host disks, no SSH, no host signing identity.
chroot "$m" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C DEBIAN_FRONTEND=noninteractive /bin/bash -euo pipefail -s -- "$1" <<'APT'
test "$(dpkg --print-architecture)" = arm64
old=7.2.9-spacewar4
new=7.2.9-spacewar49972059687
test "$(cat /usr/lib/spacewar-initramfs/candidate)" = "$old"
test ! -d /var/lib/spacewar-boot
mkdir /home/upgrade-test
printf 'preserve this file\n' > /home/upgrade-test/check
sha256sum /home/upgrade-test/check /etc/apt/keyrings/spacewar.asc /etc/apt/sources.list.d/spacewar.sources > /tmp/before
common=(-o Dir::Etc::sourcelist=/etc/apt/sources.list.d/spacewar.sources -o Dir::Etc::sourceparts=- -o Acquire::Retries=3 -o APT::Update::Error-Mode=any -o Dpkg::Use-Pty=0)
# Stock image #9 only recognizes a compressed local index. Keep the authenticated
# index compressed during the migration; do NOT turn off any guard or signature.
opts=("${common[@]}" -o Acquire::GzipIndexes=true -o Acquire::IndexTargets::deb::Packages::KeepCompressed=true)
apt-get "${opts[@]}" update
/usr/lib/spacewar/apt-guard check
test "$(awk '{print $1}' /var/lib/spacewar/apt/last)" = "$1"
ls -1 /var/lib/apt/lists/*spacewar*_Packages.*
apt-get "${opts[@]}" --no-remove -s full-upgrade > /tmp/plan
grep -Fx '9 upgraded, 4 newly installed, 0 to remove and 0 not upgraded.' /tmp/plan || { cat /tmp/plan; exit 1; }
apt-get "${opts[@]}" --no-remove -y --download-only full-upgrade
(cd /var/cache/apt/archives; sha256sum --strict -c /tmp/expected-debs)
apt-get "${opts[@]}" --no-remove --no-download -y full-upgrade
test "$(cat /usr/lib/spacewar-initramfs/candidate)" = "$new"
dpkg-query -L spacewar-system | grep -Fx /usr/lib/spacewar/apt-guard
dpkg --audit > /tmp/dpkg-audit
test ! -s /tmp/dpkg-audit
sha256sum --check /tmp/before
apt-get "${common[@]}" check
/usr/sbin/spacewar-boot verify
python3 -IB - "$old" "$new" <<'CHECK'
from pathlib import Path
import runpy,sys
tools=runpy.run_path('/usr/sbin/spacewar-boot')
for abi in sys.argv[1:]:
    bundle=tools['Bundle'](Path('/'),abi)
    bundle.verify(tools['authenticated'](abi))
    print('VERIFIED_ABI',bundle.ident)
CHECK
apt-get "${common[@]}" -s autoremove > /tmp/cleanup
if grep -E '^Remv (spacewar-|linux-(dtb|image)-spacewar)' /tmp/cleanup; then exit 1; fi
test ! -d /var/lib/spacewar-boot
# Exercise the upgraded client again with its default plain index.
mv /var/lib/apt/lists /var/lib/apt/qa-lists
install -d -m755 /var/lib/apt/lists
apt-get "${common[@]}" update
ls -1 /var/lib/apt/lists/*spacewar*_Packages
/usr/lib/spacewar/apt-guard check
apt-get "${common[@]}" -s full-upgrade > /tmp/again
grep -Fx '0 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.' /tmp/again
echo "SPACEWAR_SIGNED_9_TO_10_OK $old $new"
APT
cmp "$m/usr/lib/spacewar/apt-guard" ../packaging/apt/apt-guard
INSIDE

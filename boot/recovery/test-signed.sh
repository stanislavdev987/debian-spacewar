#!/bin/bash
# SPDX-License-Identifier: MIT
# Disposable Trixie ARM64 runner. Download the candidate without installing it.
set -euo pipefail
apt-get update
apt-get install -y --no-install-recommends ca-certificates python3 gcc libc6-dev sqv e2fsck-static
cp -a /src/boot /src/extras /src/packaging /tmp/
cd /tmp
seed=/src/artifacts/r3-template.bin
sha=$(sha256sum "$seed" | cut -d' ' -f1)
# Only the test copy uses a synthetic UUID.
sed -i "s/^R3_SHA=.*/R3_SHA=\"$sha\"/" extras/slot-confirm/spacewar-confirm-boot
python3 -B extras/slot-confirm/test-ab.py "$seed"
python3 -B extras/slot-confirm/test-kit.py "$seed"
url=https://stanislavdev987.github.io/debian-spacewar/apt
echo "deb [arch=arm64 signed-by=/tmp/packaging/apt/archive-key.asc] $url trixie-spacewar main" >/etc/apt/sources.list.d/spacewar.list
apt-get -o APT::Update::Error-Mode=any -o Acquire::GzipIndexes=false update
abi=$(apt-cache depends spacewar-initramfs | sed -n 's/^ *Depends: spacewar-initramfs-\([0-9].*\)$/\1/p')
[[ $abi =~ ^[0-9]+\.[0-9]+\.[0-9]+-spacewar[0-9]+$ ]]
apt-get download {linux-image-spacewar,linux-dtb-spacewar,spacewar-initramfs,spacewar-boot}-"$abi"
for pkg in *_arm64.deb; do dpkg-deb -x "$pkg" tree; done
cp /var/lib/apt/lists/*_trixie-spacewar_InRelease InRelease
cp /var/lib/apt/lists/*_trixie-spacewar_main_binary-arm64_Packages Packages
cc -Os -static -s -Wall -Werror -DAUTO_FSCK boot/recovery/menu.c -o boot/recovery/menu
install -Dm755 /usr/sbin/e2fsck.static tree/usr/sbin/e2fsck.static
python3 -B packaging/boot/test-r3.py . tree "$seed"

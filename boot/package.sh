#!/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail
export LC_ALL=C SOURCE_DATE_EPOCH=1797033600
src=$(dirname "$(realpath "$0")")
k=$(realpath "${1:?KERNEL_OUT BOOT_OUT DEBS}")
b=$(realpath "$2")
dest=$(realpath -m "$3")
v=$(cat "$k/kernel.release")
[[ "$v" =~ ^[0-9]+\.[0-9]+\.[0-9]+-spacewar[0-9]+$ ]]
version=${v/-spacewar/+spacewar}-1
(cd "$b"; sha256sum --quiet -c SHA256SUMS.boot)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
pkg=spacewar-initramfs
install -d "$scratch/DEBIAN" "$dest" "$scratch/usr/lib/$pkg" "$scratch/usr/share/doc/$pkg"
install -Dm0644 "$b/initrd-internal.gz" "$scratch/boot/initrd.img-$v"
install -m0755 "$src/bootimg.py" "$src/build.sh" "$src/init" "$scratch/usr/lib/$pkg/"
cat "$src/LICENSE" "$src/busybox-copyright" > "$scratch/usr/share/doc/$pkg/copyright"
cat > "$scratch/DEBIAN/control" <<CONTROL
Package: $pkg
Version: $version
Section: kernel
Priority: optional
Architecture: arm64
Maintainer: Spacewar Debian builders <root@localhost>
Depends: linux-image-spacewar (= $version), busybox-static, python3
Description: Spacewar initramfs for $v and local boot image builder
 No partition is flashed automatically.
CONTROL
dpkg-deb --root-owner-group -Zxz -z4 --build "$scratch" "$dest/${pkg}_${version}_arm64.deb"

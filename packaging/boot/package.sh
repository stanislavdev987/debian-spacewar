#!/bin/bash
# SPDX-License-Identifier: MIT
# Versioned payloads stay installed. Only the small selectors follow the latest ABI.
set -euo pipefail
export LC_ALL=C SOURCE_DATE_EPOCH=1797033600
src=$(dirname "$(realpath "$0")")
repo=$(realpath "$src/../..")
k=$(realpath "$1")
b=$(realpath "$2")
dest=$(realpath "$3")
v=$(cat "$k/kernel.release")
[[ $v =~ ^[0-9]+\.[0-9]+\.[0-9]+-spacewar[1-9][0-9]*$ ]]
version=$(printf '%s' "$v" | sed 's/-spacewar/+spacewar/')-2
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
begin() {
    pkg=$1
    tree="$scratch/$pkg"
    doc="$tree/usr/share/doc/$pkg"
    mkdir -p "$tree/DEBIAN" "$doc"
    install -m644 "$repo/LICENSE" "$doc/copyright"
}
finish() {
    cat >> "$tree/DEBIAN/control" <<CONTROL
Package: $pkg
Version: $version
Architecture: arm64
Maintainer: Spacewar Debian builders <root@localhost>
Section: kernel
Priority: optional
Depends: $1
Description: $2
 Does not write partitions or restart the device.
CONTROL
    dpkg-deb --root-owner-group -Zxz -z4 --build "$tree" "$dest/$pkg"_"$version"_arm64.deb
}
begin "spacewar-boot-$v"
data="$tree/usr/lib/spacewar/boot/$v"
mkdir -p "$data"
install -m644 "$b/boot.img" "$data/"
install -m644 "$repo/hw/firmware-tree.lock" "$repo/hw/firmware-debian.lock" "$data/"
# Construct the manifest from the actual three DEBs. It covers every module and
# depmod index, not just the image filename. Verify using the installed validator.
for name in linux-image-spacewar linux-dtb-spacewar spacewar-initramfs; do
    dpkg-deb -x "$dest/$name-$v"_"$version"_arm64.deb "$scratch/root"
done
install -Dm644 "$data/boot.img" "$scratch/root/usr/lib/spacewar/boot/$v/boot.img"
install -m644 "$data/"*.lock "$scratch/root/usr/lib/spacewar/boot/$v/"
python3 -IB "$src/build-manifest.py" "$scratch/root" "$v" "$data/manifest.json"
{
    echo "X-Spacewar-Boot-SHA256: $(sha256sum "$data/boot.img" | cut -d' ' -f1)"
    echo "X-Spacewar-Manifest-SHA256: $(sha256sum "$data/manifest.json" | cut -d' ' -f1)"
} > "$tree/DEBIAN/control"
cat "$repo/kernel/LICENSE" "$repo/boot/LICENSE" "$repo/boot/busybox-copyright" > "$doc/copyright"
finish "spacewar-initramfs-$v (= $version)" "Internal Spacewar boot image and checksums for $v"
for name in linux-image-spacewar linux-dtb-spacewar spacewar-initramfs; do
    begin "$name"
    dep="$name-$v (= $version)"
    case $name in
        linux-image-spacewar) dep+=", linux-dtb-spacewar (= $version)" ;;
        spacewar-initramfs) dep+=", linux-image-spacewar (= $version), spacewar-boot-manager (= $version)" ;;
    esac
    finish "$dep" "Follow Spacewar $name updates"
done
begin spacewar-boot-manager
install -Dm755 "$src/spacewar-boot" "$tree/usr/sbin/spacewar-boot"
install -Dm644 "$src/retention.conf" "$tree/etc/apt/apt.conf.d/90spacewar-retain-kernels"
echo /etc/apt/apt.conf.d/90spacewar-retain-kernels > "$tree/DEBIAN/conffiles"
install -Dm644 "$src/README.md" "$doc/README.md"
install -d "$tree/usr/lib/spacewar-initramfs"
install -d "$tree/usr/lib/spacewar/bootkit"
install -m755 "$repo/boot/"{bootimg.py,build.sh,init} "$tree/usr/lib/spacewar/bootkit/"
kit="$tree/usr/lib/spacewar/bootkit"
install -Dm644 "$repo/boot/recovery/recovery.sh" "$kit/recovery/recovery.sh"
cc -Os -static -s -Wall -Werror -DAUTO_FSCK "$repo/boot/recovery/menu.c" -o "$kit/recovery/menu"
install -m644 "$repo/boot/recovery/menu.c" "$doc/"
install -m755 "$src/r3.py" "$src/ab.py" "$kit/"
# APT reads Post-Invoke hooks before unpacking this DEB. The postinst queues the
# same service so this first upgrade cannot miss enrollment; the hook covers
# every later transaction.
install -Dm755 "$src/spacewar-boot-manager.postinst" "$tree/DEBIAN/postinst"
# After every APT transaction the service waits for the APT locks, enrols an
# already confirmed R3 installation once, and later only re-arms the timer.
# The package-owned 91 hook intentionally is not a conffile: a locally edited
# legacy 90 hook cannot disable automatic enrollment. The service is idempotent
# and never invokes fastboot/adb or writes partitions itself.
install -Dm644 "$src/90spacewar-stage-boot" "$tree/etc/apt/apt.conf.d/90spacewar-stage-boot"
echo /etc/apt/apt.conf.d/90spacewar-stage-boot >> "$tree/DEBIAN/conffiles"
install -Dm644 "$src/91spacewar-auto-enable-ab" "$tree/etc/apt/apt.conf.d/91spacewar-auto-enable-ab"
install -Dm644 "$src/spacewar-auto-enable-ab.service" "$tree/usr/lib/systemd/system/spacewar-auto-enable-ab.service"
install -Dm644 "$src/spacewar-r3-stage.service" "$tree/usr/lib/systemd/system/spacewar-r3-stage.service"
install -Dm644 "$src/spacewar-r3-stage.timer" "$tree/usr/lib/systemd/system/spacewar-r3-stage.timer"
mkdir -p "$tree/usr/lib/systemd/system/timers.target.wants"
ln -s ../spacewar-r3-stage.timer "$tree/usr/lib/systemd/system/timers.target.wants/spacewar-r3-stage.timer"
python3 -IB - "$src/spacewar-boot" "$tree/usr/lib/spacewar/bootkit/repair-10.json" <<'PY'
from pathlib import Path
import runpy,sys
Path(sys.argv[2]).write_bytes(runpy.run_path(sys.argv[1])['repair_descriptor']())
PY
chmod 0644 "$tree/usr/lib/spacewar/bootkit/repair-10.json"
{
    echo "X-Spacewar-Repair10-SHA256: $(sha256sum "$tree/usr/lib/spacewar/bootkit/repair-10.json" | cut -d' ' -f1)"
    echo "X-Spacewar-Boot-Manager-SHA256: $(sha256sum "$tree/usr/sbin/spacewar-boot" | cut -d' ' -f1)"
} > "$tree/DEBIAN/control"
printf '%s\n' "$v" > "$tree/usr/lib/spacewar-initramfs/candidate"
echo 'Suggests: e2fsck-static' >> "$tree/DEBIAN/control"
# Only the full profile builds the matching bootctrl package.
dep="spacewar-boot-$v (= $version), python3, sqv, apt, systemd, util-linux, udev"
ctrl=$(python3 -IB "$repo/extras/ci/public.py" --version spacewar-bootctrl)
if [[ -f "$dest/spacewar-bootctrl_${ctrl}_arm64.deb" ]]; then
    dep+=", spacewar-bootctrl (= $ctrl)"
fi
finish "$dep" "Native Spacewar kernel selection and recovery tools"

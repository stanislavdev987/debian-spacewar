#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Only an isolated ARM64 GitHub QA runner. Base image is hash-verified and read-only.
set -euo pipefail
export LC_ALL=C
[[ $(uname -m) == aarch64 && $EUID -ne 0 && $# == 2 && ( $2 == repair || $2 == baseline ) ]]
here=$(cd -- "$(dirname "$0")" && pwd)
src=$(realpath -e -- "$1")
umask 077
w=$(mktemp -d)
trap 'rm -rf -- "$w"' EXIT
cd "$w"
read -r rawhash file <"$src/SHA256SUMS.raw"
[[ $rawhash =~ ^[a-f0-9]{64}$ && $file == rootfs.img ]]
shopt -s nullglob
parts=("$src"/rootfs.img.zst.??)
(("${#parts[@]}">0))
cat -- "${parts[@]}" | zstd -dc | dd of=rootfs.img bs=4M conv=sparse status=none
verify_raw(){ echo "$rawhash  rootfs.img" | sha256sum --strict -c -; }
[[ $(stat -c '%s' rootfs.img) == 8589934592 ]]
verify_raw
chmod 0444 rootfs.img
qemu-img create -q -f qcow2 -F raw -b "$w/rootfs.img" cow.qcow2
for info in \
  '73805585385c78e048e63fdfba66da36bab724c2cdebd96a3055a8a4f1ae287a l/linux-signed-arm64/linux-image-6.12.117+deb13-arm64_6.12.117-1_arm64.deb kernel.deb' \
  'c833be48abfa16bc19c4966ec93e289ff1ce5d2f1476cad3a57bd105378cd15c b/busybox/busybox-static_1.37.0-6+b9_arm64.deb busy.deb'; do
  read -r h rel name <<<"$info"
  for mirror in https://deb.debian.org/debian https://snapshot.debian.org/archive/debian/20261215T000000Z; do
    if curl --proto '=https' --proto-redir '=https' --retry 2 --max-time 90 -fsSLo "$name" "$mirror/pool/main/$rel"; then break; fi
  done
  echo "$h  $name" | sha256sum --strict -c -
  dpkg-deb -x "$name" kernel
done
v=6.12.117+deb13-arm64
test -f "kernel/boot/vmlinuz-$v"
ln -s usr/lib kernel/lib
depmod -b "$w/kernel" "$v"
mkdir -p rd/{bin,dev,new,sys,proc,modules}
cp kernel/usr/bin/busybox rd/bin/
ln -s busybox rd/bin/sh
printf '%s\n' "$2" >rd/variant
cp -a "$here/repair-10" rd/
(cd rd/repair-10 && sha256sum --strict -c - <<'HASHES'
217445ece2ed3f43e04bd07553be258a3631a2d3b96dc1e42c4d5863e95af1bb  gnome-native.conf
1c08db6ed3af873f227589fa2f28f0308452713b861baed88f2fbcd47f6a65c9  native-defaults
3bd8b45e725c918daf1108bf9f05b22224e5f6293ebb5032e2b8fb44eef29150  runtime-stage.sh
757e236abcb6415c80f040627737529a389d323ff233430d4f90520e4e66001a  spacewar-swap
8fb58fd906666f00dc12a97e2edf2853cd2c51e017c79752e6d2243b923e0f9b  start-native-gnome
d8e16a8c5555d344c7aa94c1b0e442c1a442046a8bf34bcea70b7d38072c9ce4  storage.conf
HASHES
)
cp "$here/init" rd/init
cp "$here/watch.sh" rd/watch
cp "$here/spacewar-gdm-qa.service" rd/watch.service
chmod 0755 rd/init rd/watch
: >rd/mods
# Debian generic DRM, unlike Debian cloud, includes virtio-gpu.
for mod in virtio_mmio virtio_blk virtio_rng virtio_gpu virtio_input evdev ext4 autofs4 zram; do
  modprobe --show-depends -d "$w/kernel" -S "$v" "$mod" >deps
  while read -r op path rest; do
    [[ $op == builtin ]] && continue
    [[ $op == insmod && $path == "$w/kernel/"*.ko.xz && -z $rest ]]
    name=$(basename "$path" .xz)
    [[ ! -e rd/modules/$name ]] || continue
    xz -dc "$path" >"rd/modules/$name"
    echo "/modules/$name" >>rd/mods
  done <deps
done
test -s rd/modules/virtio-gpu.ko && test -s rd/modules/evdev.ko
# Nine digits use the same virtual keyboard row in the layout of the test greeter.
python3 -IB -c 'import secrets; print(secrets.randbelow(9 * 10**9) + 10**9)' >pw
openssl passwd -6 -stdin <pw >rd/secret
(cd rd && find . -print0 | cpio --null -o --format=newc --owner=0:0 --quiet | gzip -1) >initrd.gz
rc=0
python3 -IB "$here/drive.py" "kernel/boot/vmlinuz-$v" "$2" || rc=$?
verify_raw
if ((rc)); then
  echo 'Collecting bounded virtual-guest journal (no public artifacts).'
  qemu-img convert -q -f qcow2 -O raw -S 4096 cow.qcow2 failed.raw
  install -d -m700 vjournal
  debugfs -R 'rdump /var/log/journal vjournal' failed.raw
  for d in vjournal/journal/*; do
    [[ -d "$d" ]] || continue
    journalctl -D "$d" -b -0 -o cat --no-pager -u gdm.service -u systemd-logind.service -u spacewar-gdm-qa.service -u spacewar-enrol.service -u user@105.service -u user-runtime-dir@105.service -u user@1000.service -n 75 || :
    journalctl -D "$d" -b -0 -o cat --no-pager _COMM=gnome-shell -n 45 || :
  done
fi
exit "$rc"

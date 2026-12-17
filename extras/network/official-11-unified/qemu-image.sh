#!/bin/bash
# SPDX-License-Identifier: MIT
# Dedicated network/SSH APT candidate fixture. Debian ARM64 userspace only. The guest has no NIC, no hardware passthrough and a disposable COW disk.
set -euo pipefail
export LC_ALL=C
repo=$(cd -- "$(dirname "$0")/../../.." && pwd -P)
[[ $# == 5 && $EUID != 0 ]] || { echo 'bash extras/ci/qemu-userspace.sh OUT КЭШ_DEB' >&2; exit 64; }
out=$(realpath -e -- "$1"); deb=$(realpath -e -- "$2")
candidate=$(realpath -e -- "$3"); ntest=$(realpath -e -- "$4"); runtime=$(realpath -e -- "$5")
[[ -d "$candidate" && -f "$ntest" && $(find "$candidate/debs" -maxdepth 1 -name '*.deb' | wc -l) == 13 ]]
raw="$out/rootfs.img"
[[ -f $raw && ! -L $raw && $raw != *,* && $(stat -c '%s' "$raw") = 8589934592 ]]
[[ -f $out/SHA256SUMS.raw && ! -L $out/SHA256SUMS.raw ]]
read -r digest file <"$out/SHA256SUMS.raw"
[[ $digest =~ ^[0-9a-f]{64}$ && $file == rootfs.img ]]
verify() { (cd "$out"; printf '%s  rootfs.img\n' "$digest" | sha256sum --strict -c -); }
verify
umask 077
d=$(mktemp -d)
trap 'rm -rf -- "$d"' EXIT
cd "$d"
# Signed Debian Trixie Packages.xz, SHA-256 5b9a010e6730e4019e90fcb81c92ad59f061955890d691b7d111637d3f8d3dab.
v=6.12.117+deb13-cloud-arm64
file=linux-image-${v}_6.12.117-1_arm64.deb
sha=cc33e288505c3271539beab498aeb4f25e27b8f7c0c49ddb6c506b6d3c50c22f
if [[ -f "$deb/$file" ]]; then
    cp -- "$deb/$file" kernel.deb
else
    for mirror in https://deb.debian.org/debian https://snapshot.debian.org/archive/debian/20261215T000000Z; do
        if curl -fsSL --retry 2 --max-time 180 --proto '=https' --proto-redir '=https' \
            "$mirror/pool/main/l/linux-signed-arm64/$file" -o kernel.deb; then break; fi
    done
fi
printf '%s  kernel.deb\n' "$sha" | sha256sum --strict -c -
cp "$deb/busybox-static_1.37.0-6+b9_arm64.deb" busy.deb
printf '%s  busy.deb\n' c833be48abfa16bc19c4966ec93e289ff1ce5d2f1476cad3a57bd105378cd15c | sha256sum --strict -c -
dpkg-deb -x kernel.deb cloud
dpkg-deb -x busy.deb cloud
mkdir -p rd/{bin,dev,new,sys,proc,tmp}
cp -a "$runtime/." rd/
cp cloud/usr/bin/busybox rd/bin/
ln -s busybox rd/bin/sh
ln -s usr/lib cloud/lib
depmod -b "$d/cloud" "$v"
: >rd/modules
for mod in virtio_mmio virtio_blk virtio-rng autofs4 zram wireguard tun; do
    modprobe --show-depends -d "$d/cloud" -S "$v" "$mod" >deps
    while read -r op path rest; do
        [[ $op == builtin ]] && continue
        [[ $op == insmod && $path == "$d/cloud/"*.ko.xz && -z $rest ]]
        name=$(basename "$path" .xz)
        [[ ! -e rd/$name ]] || continue
        xz -dc "$path" >"rd/$name"
        echo "/$name" >>rd/modules
    done <deps
done
# The Debian userspace can invoke modprobe after switch_root. Keep its
# matching cloud modules in the temporary overlay, not in the public image.
cp -a "cloud/usr/lib/modules/$v" rd/cloud-modules
cp "$repo/extras/build-server/tests/test-integration.sh" rd/server-test
cp -a "$candidate" rd/rc-fixture
cp "$ntest" rd/network-test
cat >rd/init <<'INIT'
#!/bin/sh
set -eu
export PATH=/bin
trap 'rc=$?; echo "SPACEWAR11_UNIFIED_EARLY_STOP=$rc"; /bin/busybox poweroff -f; while :; do /bin/busybox sleep 60; done' EXIT
/bin/busybox --install -s /bin
mount -t devtmpfs devtmpfs /dev
mount -t proc proc /proc
mount -t sysfs sysfs /sys
grep -aq linux,dummy-virt /proc/device-tree/compatible
while read -r mod; do insmod "$mod"; done </modules
for i in 1 2 3 4 5; do [ -b /dev/vda ] && break; sleep 1; done
# Only QEMU virt reaches this code. fsck is forced read-only and exits before
# the first writable attachment on any bad structure. No raw boot device.
test ! -b /dev/vdb
test -x /lib/ld-linux-aarch64.so.1 && test -x /usr/bin/e2fsck
/usr/bin/e2fsck -fn /dev/vda
mount -t ext4 -o ro,noload,nodev,nosuid,noexec /dev/vda /new
/usr/bin/python3.13 -IB /sw11/early-qa.py
umount /new
mount -t ext4 -o rw,noatime /dev/vda /new
[ "$(cat /new/etc/spacewar-release)" = SPACEDEB13 ]
# These writes are to QEMU's temporary overlay. Never install a test on the phone.
mkdir -p /new/usr/lib/modules
cp -a /cloud-modules "/new/usr/lib/modules/$(uname -r)"
# No virtual sockets or public daemons in this isolated test.
mkdir -p /new/etc/systemd/system-generators
ln -sf /dev/null /new/etc/systemd/system-generators/systemd-ssh-generator
cd /new/etc/systemd/system
ln -sf /dev/null serial-getty@ttyAMA0.service
ln -sf /dev/null spacewar-swap.service
ln -sf /dev/null NetworkManager-wait-online.service
cp /vm.target spacewar-ci.target
cp /vm.service spacewar-ci.service
cp /server-test /new/root/ci-test
cp /network-test /new/root/network-test
cp -a /rc-fixture /new/root/rc-fixture
cp -a /tmp/official11-stage /new/root/rc-fixture/reconstructed
mkdir /new/root/sw11-unified
cp /sw11/journal-file-only.py /sw11/journal-qa.py /new/root/sw11-unified/
cp /entry /new/root/ci-entry
cd /
umount /proc
umount /sys
umount /dev
exec switch_root /new /sbin/init
INIT
cat >rd/vm.target <<'UNIT'
[Unit]
Description=Isolated userspace check
Requires=multi-user.target
After=multi-user.target
Wants=spacewar-ci.service
AllowIsolate=yes
UNIT
cat >rd/vm.service <<'UNIT'
[Unit]
After=multi-user.target systemd-logind.service NetworkManager.service
IgnoreOnIsolate=yes
[Service]
Type=simple
ExecStart=/bin/bash /root/ci-entry
StandardOutput=tty
StandardError=tty
TTYPath=/dev/ttyAMA0
UNIT
cat >rd/entry <<'ENTRY'
#!/bin/bash
set -eu
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
trap 'rc=$?; echo SPACEWAR_VM_EXIT=$rc; systemctl --no-block poweroff' EXIT
[[ $(uname -m) == aarch64 && $(dpkg --print-architecture) == arm64 ]]
[[ $(cat /etc/spacewar-release) == SPACEDEB13 ]]
test "$(cat /proc/1/comm)" = systemd
printf '\nSPACEWAR_SYSTEMD_ARM64_OK\n'
[[ $(cat /sys/block/zram0/disksize) == 12884901888 ]]
grep -Fq '[lz4]' /sys/block/zram0/comp_algorithm
swapon --noheadings --raw --show=NAME,PRIO | grep -Fx '/dev/zram0 100'
echo SPACEWAR_ZRAM_OK
ip link add swtest0 type wireguard
wg show swtest0 >/dev/null
ip link del swtest0
ip tuntap add dev swtun0 mode tun
ip tuntap del dev swtun0 mode tun
echo SPACEWAR_TUN_WG_OK
touch /run/spacewar-disposable-vm
SPACEWAR_DISPOSABLE_VM=YES bash /root/ci-test
/usr/bin/python3 -IB /root/sw11-unified/journal-qa.py
ENTRY
chmod 644 rd/vm.target rd/vm.service
chmod 755 rd/init
(cd rd && find . -print0 | cpio --null -o --format=newc --owner=0:0 --quiet | gzip -1) >vm.gz
timeout --kill-after=20s 960s qemu-system-aarch64 \
    -nodefaults -nic none -display none -monitor none -serial stdio -no-reboot \
    -machine virt,gic-version=3 -accel tcg -cpu cortex-a72 -m 3584 -smp 4 \
    -kernel "cloud/boot/vmlinuz-$v" -initrd vm.gz \
    -drive "file=$raw,if=none,id=guest,format=raw,snapshot=on" -device virtio-blk-device,drive=guest \
    -append 'console=ttyAMA0 rdinit=/init root=/dev/vda rw panic=4 systemd.unit=spacewar-ci.target systemd.show_status=no' \
    2>&1 | tee serial
tr -d '\r' <serial >log
verify
for s in SPACEWAR11_UNIFIED_NOBLOCK_WRITES_ON_REJECT_OK SPACEWAR11_UNIFIED_ACTUAL_RO_ROOT_13_CARRIER_HASHES_OK SPACEWAR11_UNIFIED_DURABLE_QEMU_FILE_JOURNAL_AND_EXACT_ROLLBACK_OK SPACEWAR_SYSTEMD_ARM64_OK SPACEWAR_ZRAM_OK SPACEWAR_TUN_WG_OK SPACEWAR_SSH_PERSIST_OK SPACEWAR_BUILD_SERVER_VM_OK SPACEWAR11_APT_ACCEPTS_OFFICIAL_SIGNATURE_AND_13_BODIES SPACEWAR11_APT_13_REAL_PACKAGES_INSTALLED SPACEWAR11_HOME_SETTINGS_FIRMWARE_KEYS_OLD_BOOT_PRESERVED SPACEWAR11_BOTH_OFFICIAL_ABIS_AND_BOOT_HASHES_OK SPACEWAR_VM_EXIT=0; do
    grep -Fxq "$s" log || { echo "Не прошёл этап: $s" >&2; exit 1; }
done
grep -Fq 'reboot: Power down' log
if grep -Eq 'Kernel panic|Unable to mount root fs|Oops:' log; then exit 1; fi
echo 'SPACEWAR_USERSPACE_VM_OK (Debian cloud ARM64; не загрузка A063)'

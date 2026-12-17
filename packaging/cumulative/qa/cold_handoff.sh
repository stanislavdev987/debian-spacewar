#!/bin/bash
# Cold/userspace proof only: generic cloud kernel + created ext4 with two staged roots.
set -euo pipefail
export LC_ALL=C
[[ $(uname -m) == aarch64 && $EUID != 0 && ${GITHUB_ACTIONS:-} == true &&
   ${GITHUB_REPOSITORY:-} == stanislavdev987/debian-spacewar &&
   ${GITHUB_REF:-} == refs/heads/qa/cumulative-virt-12 &&
   ! -v GH_TOKEN && ! -v GITHUB_TOKEN && ! -v APT_SIGNING_SUBKEY_B64 ]]
d=$(mktemp -d /tmp/sw-generation-cold.XXXXXXXX)
trap 'rm -rf "$d"' EXIT
cd "$d"
v=6.12.117+deb13-cloud-arm64
name=linux-image-${v}_6.12.117-1_arm64.deb
busy=busybox-static_1.37.0-6+b9_arm64.deb
fetch() {
    local rel=$1 out=$2
    curl --proto '=https' --proto-redir '=https' -fLsS --max-time 90 --retry 2 "https://deb.debian.org/debian/$rel" -o "$out" ||
        curl --proto '=https' --proto-redir '=https' -fLsS --max-time 90 --retry 2 "https://snapshot.debian.org/archive/debian/20261215T000000Z/$rel" -o "$out"
}
fetch "pool/main/l/linux-signed-arm64/$name" kernel.deb
fetch "pool/main/b/busybox/$busy" busy.deb
sha256sum --strict -c <<'S'
cc33e288505c3271539beab498aeb4f25e27b8f7c0c49ddb6c506b6d3c50c22f  kernel.deb
c833be48abfa16bc19c4966ec93e289ff1ce5d2f1476cad3a57bd105378cd15c  busy.deb
S
dpkg-deb -x kernel.deb cloud;dpkg-deb -x busy.deb cloud
mkdir -p rd/{bin,new,outer,dev,proc,sys,mod} vol/{home,root,srv,usr}
cp cloud/usr/bin/busybox rd/bin/
ln -s busybox rd/bin/sh
ln -s usr/lib cloud/lib
depmod -b "$d/cloud" "$v"
: >rd/modules
for name in virtio_mmio virtio_blk; do
    modprobe --show-depends -d "$d/cloud" -S "$v" "$name" >dependencies
    while read -r op path rest; do
        [[ $op == builtin ]] && continue
        [[ $op == insmod && $path == "$d/cloud/"*.ko.xz && -z $rest ]]
        n=$(basename "$path" .xz)
        [[ ! -e "rd/mod/$n" ]] || continue
        xz -dc "$path" >"rd/mod/$n"
        echo "/mod/$n" >>rd/modules
    done <dependencies
done
a=g-2222222222222222222222222222222222222222222222222222222222222222
b=g-3333333333333333333333333333333333333333333333333333333333333333
echo old-unchanged >vol/usr/old-direct-system
echo shared-home-witness >vol/home/from-outer
echo shared-root-witness >vol/root/from-outer
echo shared-srv-witness >vol/srv/from-outer
for gen in "$a" "$b"; do
    root="vol/.__spacewar_deploy/roots/$gen"
    mkdir -p "$root"/{bin,home,root,srv,sys,proc,dev,etc,usr}
    cp rd/bin/busybox "$root/bin/"
    ln -s busybox "$root/bin/sh"
    printf '%s\n' "$gen" >"$root/etc/cold-qa-generation"
    cat >"$root/pid1" <<'PID'
#!/bin/sh
set -eu
export PATH=/bin
/bin/busybox --install -s /bin
gen=$(/bin/busybox cat /etc/cold-qa-generation)
[ "$$" = 1 ]
[ "$gen" = "$1" ]
awk -v root="/.__spacewar_deploy/roots/$gen" '$4==root && $5=="/" {ok=1}END{exit !ok}' /proc/self/mountinfo
[ "$(cat /home/from-outer)" = shared-home-witness ]
[ "$(cat /root/from-outer)" = shared-root-witness ]
[ "$(cat /srv/from-outer)" = shared-srv-witness ]
test ! -e /usr/old-direct-system
printf 'SPACEWAR_COLD_NESTED_PID1_AND_REAL_FSROOT_OK %s\n' "$gen"
poweroff -f
while :; do sleep 2; done
PID
    chmod 0755 "$root/pid1"
done
cat >rd/init <<'INIT'
#!/bin/sh
set -eu
export PATH=/bin
/bin/busybox --install -s /bin
fail() { printf 'SPACEWAR_COLD_INIT_REFUSED\n'; poweroff -f; while :; do sleep 2; done; }
trap fail EXIT
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev
tr '\000' '\n' </proc/device-tree/compatible | grep -Fxq linux,dummy-virt
while read -r part; do insmod "$part"; done </modules
[ -b /dev/vda ] && [ ! -b /dev/vdb ]
mount -t ext4 -o ro,noload /dev/vda /outer
gen=; count=0
for arg in $(cat /proc/cmdline); do
    case $arg in qa.generation=*) gen=${arg#*=};count=$((count+1));; esac
done
[ "$count" -eq 1 ]
case "$gen" in
 g-2222222222222222222222222222222222222222222222222222222222222222|g-3333333333333333333333333333333333333333333333333333333333333333) ;;
 *) fail;;
esac
root="/outer/.__spacewar_deploy/roots/$gen"
test "$(cat "$root/etc/cold-qa-generation")" = "$gen"
mount --bind "$root" /new
for dir in home root srv; do mount --bind "/outer/$dir" "/new/$dir"; done
for dir in sys proc dev; do mount -o move "/$dir" "/new/$dir"; done
exec switch_root /new /pid1 "$gen"
INIT
chmod 0755 rd/init
(cd rd;find . -print0|cpio --null -o --format=newc --owner=0:0 --quiet|gzip -1) >virt.cpio.gz
truncate -s 64M cold-qa-only.raw
mke2fs -q -t ext4 -b 4096 -L CUMUL-QA-ONLY -d vol cold-qa-only.raw
before=$(sha256sum cold-qa-only.raw)
for gen in "$a" "$b"; do
    timeout --kill-after=20s 180s qemu-system-aarch64 -nodefaults -nic none -display none       -monitor none -serial stdio -no-reboot -machine virt,gic-version=3 -accel tcg -cpu cortex-a72 -m 512       -kernel "cloud/boot/vmlinuz-$v" -initrd virt.cpio.gz       -drive 'file=cold-qa-only.raw,if=none,id=guest,format=raw,snapshot=on' -device virtio-blk-device,drive=guest       -append "console=ttyAMA0 rdinit=/init panic=4 qa.generation=$gen" 2>&1 | tee log
    tr -d '\r' <log >receipt
    grep -Fx "SPACEWAR_COLD_NESTED_PID1_AND_REAL_FSROOT_OK $gen" receipt
    grep -Fq 'reboot: Power down' receipt
    ! grep -Eq 'Kernel panic|Oops:' receipt
    [[ $(sha256sum cold-qa-only.raw) == "$before" ]]
done
echo SPACEWAR_COLD_CANDIDATE_AND_FALLBACK_SWITCH_ROOT_GENERIC_ARM64_OK

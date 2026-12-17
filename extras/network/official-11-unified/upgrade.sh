#!/bin/bash
# This test cannot run on Spacewar: enforce anonymous networkless QEMU COW.
set -euo pipefail
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
[[ $EUID == 0 && $(uname -m) == aarch64 && -f /run/spacewar-disposable-vm ]]
[[ $(systemd-detect-virt) == qemu || $(systemd-detect-virt) == kvm ]]
grep -aq linux,dummy-virt /proc/device-tree/compatible
[[ ! -e /dev/disk/by-partlabel/boot_b && ! -e /dev/vdb ]]
[[ -z $(ip -o -4 addr show scope global) ]] # previous local server fixture must be closed
fixture=/root/rc-fixture
old=7.2.9-spacewar49972059687
new=7.2.9-spacewar50016600421
pin=E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A
g=/usr/lib/spacewar/apt-guard
origin=/etc/apt/sources.list.d/spacewar.sources
oldsource=/etc/apt/keyrings/spacewar.asc
known=/var/lib/apt/lists/stanislavdev987.github.io_debian-spacewar_apt_dists_trixie-spacewar_
[[ $(cat /usr/lib/spacewar-initramfs/candidate) == "$old" ]]
[[ ! -e /var/lib/spacewar-boot && -z $(dpkg --audit) ]]
printf 'file survives\n' >/home/swsmoke/exact-11-user-test
install -d -m0700 /home/swsmoke/.config
printf '[fixture]\nretain=true\n' >/home/swsmoke/.config/exact-11-user-test
chown swsmoke:swsmoke /home/swsmoke/{exact-11-user-test,.config/exact-11-user-test}
install -d -m0755 /usr/lib/firmware/updates/ath11k/WCN6750/hw1.0 /etc/spacewar/local
fw=/usr/lib/firmware/updates/ath11k/WCN6750/hw1.0/board-2.bin
test ! -e "$fw"
printf 'fixture firmware not an actual OEM image\n' >"$fw"
printf 'preserve administrator-owned config\n' >/etc/spacewar/local/exact-11-test
paths=(/home/swsmoke/exact-11-user-test /home/swsmoke/.config/exact-11-user-test
 "$origin" "$oldsource" "$fw" /etc/spacewar/local/exact-11-test
 /etc/spacewar/ssh/authorized_keys /etc/spacewar/ssh/host_ed25519
 /etc/spacewar/ssh/host_ed25519.pub /etc/spacewar/ssh/sshd_config
 "/usr/lib/spacewar/boot/$old/boot.img" "/usr/lib/spacewar/boot/$old/manifest.json")
before=$(sha256sum "${paths[@]}")
attrs=$(stat -c '%u:%g:%a %n' "${paths[@]}")
guardcfg=/etc/apt/apt.conf.d/94spacewar
apt-config dump | grep 'DPkg::Pre-Install-Pkgs:: "/usr/lib/spacewar/apt-guard install";'
pre_guard=$(sha256sum "$guardcfg")
repo=/run/spacewar11-verified-repo
install -d -m0755 "$repo"
cp -r -- "$fixture/repo/." "$repo"
# Real APT consumes staged ARM64 reconstructions, not just the unchanged mirror.
test -d "$fixture/reconstructed" && test "$(find "$fixture/reconstructed" -maxdepth 1 -type f | wc -l)" = 13
(
    cd "$fixture/reconstructed"
    sha256sum --strict -c "$fixture/current-debs.sha256"
    while read -r dg name; do
        [[ $dg =~ ^[0-9a-f]{64}$ && $name =~ ^[a-zA-Z0-9._+~-]+_arm64.deb$ ]]
        cmp -s -- "$name" "$repo/pool/main/$name"
        install -m0644 -- "$name" "$repo/pool/main/$name"
    done < "$fixture/current-debs.sha256"
)
echo SPACEWAR11_UNIFIED_APT_POOL_REPLACED_FROM_EMBEDDED_DELTA
chmod -R u=rwX,go=rX "$repo"
dist=$repo/dists/trixie-spacewar
r=/run/offline-11-verified-release
[[ $(sqv --keyring "$oldsource" --output "$r" --cleartext "$dist/InRelease") == "$pin" ]]
# sqv's installed version may omit the one terminal LF when streaming
# verified text. Allow only that exact serialization, not normalized content.
check_cleartext() {
  cmp -s "$r" "$dist/Release" || cmp -s <(cat "$r"; printf '\n') "$dist/Release"
}
check_cleartext
grep -Fx 'X-Spacewar-Generation: 50020025288' "$r"
# Feed the unchanged canonical guard the SAME production-signed snapshot APT
# will read locally. Do not replace the real pinned certificate or its hooks.
# Separate APT list directory prevents this test-only file: mirror from
# modifying production HTTPS sources or their list placement.
for ext in '' .lz4 .gz .xz .zst; do
    [[ ! -e "${known}main_binary-arm64_Packages$ext" ]]
done
install -m0644 "$dist/InRelease" "${known}InRelease"
install -m0644 "$dist/main/binary-arm64/Packages" "${known}main_binary-arm64_Packages"
optsdir=/run/spacewar11-apt
install -d -m0755 "$optsdir" "$optsdir/lists" "$optsdir/empty"
cat >"$optsdir/test.sources" <<SOURCES
Types: deb
URIs: file:$repo
Suites: trixie-spacewar
Components: main
Architectures: arm64
Signed-By: $oldsource $pin
Check-Date: yes
Check-Valid-Until: yes
Valid-Until-Max: 1814400
By-Hash: force
SOURCES
opts=(-o "Dir::Etc::sourcelist=$optsdir/test.sources" -o "Dir::Etc::sourceparts=$optsdir/empty"
 -o "Dir::State::lists=$optsdir/lists" -o Acquire::Retries=0 -o APT::Update::Error-Mode=any
 -o APT::Install-Recommends=false)
apt-get "${opts[@]}" update
"$g" check
grep -E '^50020025288 [a-f0-9]{64}$' /var/lib/spacewar/apt/last
apt-cache "${opts[@]}" policy spacewar-boot-manager | grep -F 'Candidate: 7.2.9+spacewar50016600421-2'
apt-get "${opts[@]}" -s full-upgrade > /run/spacewar11.plan
grep -Fx '9 upgraded, 4 newly installed, 0 to remove and 0 not upgraded.' /run/spacewar11.plan
[[ $(grep -c '^Inst ' /run/spacewar11.plan) == 13 ]]
if grep -q '^Remv ' /run/spacewar11.plan; then exit 1; fi
check_cleartext
mapfile -t selection < <(awk '{split($2,s,"_");print s[1] "=" s[2]}' "$fixture/current-debs.sha256")
[[ ${#selection[@]} == 13 ]]
install -d -m0755 -o _apt /run/spacewar11-download
(
 cd /run/spacewar11-download
 apt-get "${opts[@]}" download "${selection[@]}"
 sha256sum --strict -c "$fixture/current-debs.sha256"
 printf '%s\n' "$PWD"/*.deb | "$g" install
)
echo SPACEWAR11_APT_ACCEPTS_OFFICIAL_SIGNATURE_AND_13_BODIES
DEBIAN_FRONTEND=noninteractive apt-get "${opts[@]}" -y -o Dpkg::Options::=--force-confold full-upgrade
[[ -z $(dpkg --audit) && $(cat /usr/lib/spacewar-initramfs/candidate) == "$new" ]]
while read -r dg name; do
    [[ $dg =~ ^[0-9a-f]{64}$ ]]
    IFS=_ read -r pkg version arch <<< "$name"
    [[ $arch == arm64.deb && $(dpkg-query -W -f='${db:Status-Status} ${Version}' "$pkg") == "installed $version" ]]
done < "$fixture/current-debs.sha256"
echo SPACEWAR11_APT_13_REAL_PACKAGES_INSTALLED
[[ $(sha256sum "${paths[@]}") == "$before" && $(stat -c '%u:%g:%a %n' "${paths[@]}") == "$attrs" ]]
[[ $(sha256sum "$guardcfg") == "$pre_guard" && ! -e /var/lib/spacewar-boot ]]
[[ ! -e /dev/disk/by-partlabel/boot_b && ! -e /dev/vdb ]]
for unit in spacewar-sshd.service ssh.service ssh.socket; do
  if systemctl is-active --quiet "$unit" || systemctl is-enabled --quiet "$unit"; then exit 1; fi
done
test ! -e /etc/spacewar/ssh/network.uuid
"$g" check
echo SPACEWAR11_HOME_SETTINGS_FIRMWARE_KEYS_OLD_BOOT_PRESERVED
/usr/sbin/spacewar-boot verify | grep -Fx "SPACEWAR_BOOT_PAYLOAD_OK $new 1ad0c609ed4548949c4a4725c1dab786bed94beaabd8db90012a041e8a4a4765"
env SW_OLD="$old" SW_NEW="$new" python3 -IB - <<'PY'
import os,runpy
from pathlib import Path
m=runpy.run_path('/usr/sbin/spacewar-boot')
for name,boot,manifest in [('SW_OLD','6296dcf65266da4c92c515d1e76cf4890355554b7febca6427a286cf8558225a','e3c03a0891c9a98281876d05944ad2763720889b99686014d0a2cf73d53aa228'),
  ('SW_NEW','1ad0c609ed4548949c4a4725c1dab786bed94beaabd8db90012a041e8a4a4765','9ce5e8fccd1fe25523f83af149fa64ac38889da6c721fb83077533dc2ea3461f')]:
    abi=os.environ[name]
    exact=dict(abi=abi,boot=boot,manifest=manifest)
    assert m['authenticated'](abi)==exact
    assert m['Bundle'](Path('/'),abi).verify(exact).ident==exact
print('SPACEWAR11_BOTH_OFFICIAL_ABIS_AND_BOOT_HASHES_OK')
PY

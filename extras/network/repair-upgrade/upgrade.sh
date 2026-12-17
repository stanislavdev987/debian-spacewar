#!/bin/bash
# Snapshot-only QA. Never run this on a live Nothing Phone.
set -euo pipefail
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
[[ $EUID == 0 && $(uname -m) == aarch64 && -f /run/spacewar-disposable-vm ]]
[[ $(systemd-detect-virt) == qemu || $(systemd-detect-virt) == kvm ]]
[[ ! -e /dev/disk/by-partlabel/boot_b ]]
fixture=/root/rc-fixture
U=spacewar-sshd.service
prefix=stanislavdev987.github.io_debian-spacewar_apt_dists_trixie-spacewar_
lists=/var/lib/apt/lists
guard=/usr/lib/spacewar/apt-guard
old_abi=7.2.9-spacewar49972059687
new_abi=$(cat "$fixture/new-abi")
[[ $new_abi =~ ^7[.]2[.]9-spacewar[1-9][0-9]{10,}$ && $new_abi != "$old_abi" ]]
new_generation=${new_abi##*spacewar}
test_index=$fixture/proofs/test
archive_pin=$(cat "$test_index/fingerprint")
[[ $archive_pin =~ ^[0-9A-F]{40}$ && $archive_pin != E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A ]]
test -b /dev/vdb
grep -aq linux,dummy-virt /proc/device-tree/compatible
[[ $(cat /usr/lib/spacewar-initramfs/candidate) == "$old_abi" ]]
[[ $(dpkg-query -W -f='${Version}' spacewar-workstation) == 0.1.1-1+ci49972059687 ]]
[[ ! -e /var/lib/spacewar-boot ]]
old_deb=$fixture/old/spacewar-workstation_0.1.1-1+ci49972059687_arm64.deb
new_deb=$fixture/debs/spacewar-workstation_0.1.1-1+ci${new_generation}_arm64.deb
shopt -s nullglob
rc=( "$fixture/debs/"*.deb )
[[ ${#rc[@]} == 13 ]]
[[ -z $(dpkg --audit) ]]
# We model a previously enrolled, non-default installation. No owner's files or
# passwords are read. The preceding baseline fixture generated its own SSH keys.
printf 'preserve lmg app\n' > /home/swsmoke/session-sentinel
install -d -m 0700 /home/swsmoke/.config
printf '[Offline QA]\nkeep=1\n' > /home/swsmoke/.config/rc-settings
chown -R swsmoke:swsmoke /home/swsmoke/.config /home/swsmoke/session-sentinel
# Exercise a real explicit settings value while package defaults change.
# This separate user profile is test-only; no live owner's dconf is accessed.
qa_user_settings() {
    runuser -u swsmoke -- env HOME=/home/swsmoke XDG_CONFIG_HOME=/home/swsmoke/.config \
        GSETTINGS_BACKEND=keyfile XDG_CURRENT_DESKTOP=GNOME /usr/bin/gsettings "$@"
}
qa_user_settings set org.gnome.desktop.a11y always-show-universal-access-status false
test -f /home/swsmoke/.config/glib-2.0/settings/keyfile
paths=( /home/swsmoke/session-sentinel /home/swsmoke/.config/rc-settings
        /etc/spacewar/ssh/authorized_keys /etc/spacewar/ssh/host_ed25519
        /etc/spacewar/ssh/host_ed25519.pub /etc/spacewar/ssh/sshd_config
        /etc/apt/keyrings/spacewar.asc /etc/apt/sources.list.d/spacewar.sources
        /home/swsmoke/.config/glib-2.0/settings/keyfile /usr/share/gdm/dconf/99-spacewar
        "/usr/lib/spacewar/boot/$old_abi/manifest.json"
        "/usr/lib/spacewar/boot/$old_abi/boot.img" )
# A clean duplicate #10 user app package can have local conffiles. Preserve one
# unrelated administrator-owned settings file along with home/SSH.
install -d -m 0700 /etc/spacewar/local
printf 'do-not-overwrite\n' > /etc/spacewar/local/rc-admin-settings
paths+=( /etc/spacewar/local/rc-admin-settings )
# Only synthetic bytes here, at the real owner firmware destination. The guest
# has virtio storage only; neither a real radio nor manufacturer data is used.
board=/usr/lib/firmware/updates/ath11k/WCN6750/hw1.0/board-2.bin
[[ ! -e "$board" ]]
install -d -m 0755 "$(dirname -- "$board")"
printf 'synthetic owner firmware preservation fixture, not deployable\n' >"$board"
paths+=( "$board" )
cp -- "$fixture/proofs/InRelease" "$lists/${prefix}InRelease"
cp -- "$fixture/proofs/Packages" "$lists/${prefix}main_binary-arm64_Packages"
"$guard" record
"$guard" check
printf '%s\n' "$old_deb" | "$guard" install
paths+=( /var/lib/spacewar/apt/last )
before=$(sha256sum "${paths[@]}")
before_meta=$(stat -c '%u:%g:%a %n' "${paths[@]}")
# Solver takes explicit local inputs, entirely offline; non-simulation transaction
# below deliberately calls dpkg only in this disposable verification VM.
mkdir -m 0700 "$fixture/empty-sourceparts"
: >"$fixture/empty.list"
apt-get -s --no-download -o Dir::Etc::sourcelist="$fixture/empty.list" -o Dir::Etc::sourceparts="$fixture/empty-sourceparts" \
  install "${rc[@]}" | tee /tmp/spacewar-rc-apt-simulation.log
grep -Fxq '9 upgraded, 4 newly installed, 0 to remove and 0 not upgraded.' /tmp/spacewar-rc-apt-simulation.log
not_signed() {
    local receipt
    if receipt=$(printf '%s\n' "$new_deb" | "$guard" install 2>&1); then
        echo 'Unexpected unsigned RC accepted by the real guard' >&2; exit 1
    fi
    grep -Fq 'unlisted Spacewar package' <<<"$receipt"
}
not_signed
# The guest is a disposable copy: temporarily mount a signed non-production
# archive over just the verification inputs. Preserve the actual public source,
# key and high-water file before/after. No signer secret enters the guest.
mkdir -m 0700 "$fixture/test-apt-state"
declare -a qa_mounted=()
bind_qa() {
    mount --bind "$1" "$2"
    qa_mounted+=("$2")
}
unmount_qa() {
    local i
    for ((i=${#qa_mounted[@]}-1;i>=0;i--)); do
        umount -- "${qa_mounted[i]}"
    done
    qa_mounted=()
}
trap unmount_qa EXIT
verified_release=$fixture/verified-test-release
signer=$(sqv --keyring "$test_index/archive.asc" --output "$verified_release" --cleartext "$test_index/InRelease")
[[ $signer == "$archive_pin" ]]
bind_qa "$test_index/archive.asc" /etc/apt/keyrings/spacewar.asc
bind_qa "$test_index/InRelease" "$lists/${prefix}InRelease"
bind_qa "$test_index/Packages" "$lists/${prefix}main_binary-arm64_Packages"
bind_qa "$fixture/test-apt-state" /var/lib/spacewar/apt
"$guard" record
"$guard" check
printf '%s\n' "${rc[@]}" | "$guard" install
echo SPACEWAR_QA_TEST_INDEX_ONLY_OK
# Genuine APT solver and the normal installed pre-install guard, not dpkg -i.
# _apt can read only these public package bytes; proof files stay root-only.
# Empty sources and no NIC prohibit network access while allowing local copies.
apt_deb_dir=/run/spacewar-combined-qa-debs
install -d -m 0755 "$apt_deb_dir"
declare -a apt_debs=()
for deb in "${rc[@]}"; do
    staged="$apt_deb_dir/${deb##*/}"
    install -m 0644 "$deb" "$staged"
    cmp "$deb" "$staged"
    apt_debs+=("$staged")
done
DEBIAN_FRONTEND=noninteractive apt-get -y \
    -o Dpkg::Options::=--force-confold \
    -o Dir::Etc::sourcelist="$fixture/empty.list" -o Dir::Etc::sourceparts="$fixture/empty-sourceparts" \
    install "${apt_debs[@]}"
# This uses the freshly installed authentic-to-test boot manager and actual
# disposable virtio block. All intentional hardware fixture overrides are listed
# in the Python test report.
/usr/bin/python3 -IB /root/adopt-vm.py "$fixture"
unmount_qa
trap - EXIT

[[ -z $(dpkg --audit) ]]
[[ $(cat /usr/lib/spacewar-initramfs/candidate) == "$new_abi" ]]
for p in "${rc[@]}"; do
    pkg=$(dpkg-deb -f "$p" Package)
    ver=$(dpkg-deb -f "$p" Version)
    [[ $(dpkg-query -W -f='${db:Status-Status} ${Version}' "$pkg") == "installed $ver" ]]
done
for stem in linux-image-spacewar linux-dtb-spacewar spacewar-initramfs spacewar-boot; do
    [[ $(dpkg-query -W -f='${db:Status-Status}' "$stem-$old_abi") == installed ]]
    [[ $(dpkg-query -W -f='${db:Status-Status}' "$stem-$new_abi") == installed ]]
done
echo SPACEWAR_RC_ALL13_UPGRADE_OK
[[ $(sha256sum "${paths[@]}") == "$before" ]]
[[ $(stat -c '%u:%g:%a %n' "${paths[@]}") == "$before_meta" ]]
[[ -f /var/lib/spacewar-boot/state.json && ! -e /dev/disk/by-partlabel/boot_b ]]
[[ ! -e /etc/spacewar/ssh/network.uuid ]]
for unit in "$U" ssh.service ssh.socket; do
    if systemctl is-active --quiet "$unit" || systemctl is-enabled --quiet "$unit"; then
        echo 'SSH exposure changed by package upgrade' >&2; exit 1
    fi
done
echo SPACEWAR_RC_PRESERVE_OK
fresh_setting() {
    env GSETTINGS_BACKEND=memory XDG_CURRENT_DESKTOP=GNOME /usr/bin/gsettings get "$@"
}
[[ $(fresh_setting org.gnome.desktop.a11y always-show-universal-access-status) == true ]]
[[ $(fresh_setting org.gnome.desktop.a11y.applications screen-keyboard-enabled) == true ]]
[[ $(fresh_setting org.gnome.desktop.input-sources sources) == "[('xkb', 'us'), ('xkb', 'ru')]" ]]
[[ $(fresh_setting org.gnome.shell enabled-extensions) == '@as []' ]]
[[ $(qa_user_settings get org.gnome.desktop.a11y always-show-universal-access-status) == false ]]
echo SPACEWAR_REAL_UPDATED_DESKTOP_SCHEMA_OK
"$guard" check
printf '%s\n' "$old_deb" | "$guard" install
not_signed
echo SPACEWAR_RC_UNSIGNED_REJECTED
/usr/sbin/spacewar-boot verify | grep -F "SPACEWAR_BOOT_PAYLOAD_OK $new_abi "
python3 -IB - "$old_abi" "$new_abi" <<'PY'
from hashlib import sha256
import runpy,sys
from pathlib import Path
m=runpy.run_path('/usr/sbin/spacewar-boot')
root=Path('/')
old,new=sys.argv[1:]
old_bundle=m['Bundle'](root,old).verify()
new_bundle=m['Bundle'](root,new).verify()
assert old_bundle.ident=={
 'abi':old,
 'boot':'6296dcf65266da4c92c515d1e76cf4890355554b7febca6427a286cf8558225a',
 'manifest':'e3c03a0891c9a98281876d05944ad2763720889b99686014d0a2cf73d53aa228'}
assert old_bundle.ident['boot']!=new_bundle.ident['boot']
assert new_bundle.ident['abi']==new
assert old_bundle.blob!=new_bundle.blob
assert m['authenticated'](old)['manifest']==old_bundle.ident['manifest']
try:
    m['authenticated'](new)
except (ValueError, RuntimeError) as e:
    print('Spacewar accepts only installed boot payload APT-authenticated by current production index:', str(e))
else:
    raise RuntimeError('Unexpected production boot authentication of unsigned QA ABI')
print('old='+old_bundle.ident['boot']+' candidate='+new_bundle.ident['boot'])
print('SPACEWAR_RC_BOTH_BOOT_BUNDLES_OK')
PY
apt-get clean

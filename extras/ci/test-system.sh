#!/bin/bash
# SPDX-License-Identifier: MIT
# Read-only account/ABI checks in the disposable ARM64 build root.
set -euo pipefail
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
[[ "$(pwd -P)" == /run/image && "$EUID" == 0 ]]
[[ "$(stat --file-system --format=%T /run)" == tmpfs && -f /run/image/finalize ]]
[[ "$(cat /etc/spacewar-release)" == SPACEDEB13 ]]
[[ "$(dpkg --print-architecture)" == arm64 && "$(uname -m)" == aarch64 ]]
. /etc/os-release
[[ "$ID" == debian && "$VERSION_CODENAME" == trixie ]]
[[ "$(readlink -f /sbin/init)" == /usr/lib/systemd/systemd ]]

# Resolve hotplug events against the installed phone kernel, never the CI host.
abis=(/usr/lib/modules/*-spacewar*)
[[ ${#abis[@]} == 1 && -s ${abis[0]}/modules.alias.bin ]]
abi=${abis[0]##*/}
driver() {
    local names
    names=$(modprobe -S "$abi" --resolve-alias "$1")
    grep -Fxq "$2" <<<"$names" || { echo "Missing $2 for $1" >&2; exit 1; }
    modprobe -S "$abi" --show-depends "$2" >/dev/null
}
driver spi:fts_ts fts_tp
driver 'of:NbluetoothT(null)Cqcom,wcn6750-bt' hci_uart
driver 'of:Ntypec-muxT(null)Cfcs,fsa4480' fsa4480
driver 'of:NcodecT(null)Cnxp,tfa9873Cnxp,tfa9872' snd_soc_tfa9872
driver 'of:NhapticsT(null)Cqcom,spmi-haptics' qcom_spmi_haptics
driver 'of:Nled-controllerT(null)Cawinic,aw21018' leds_aw21018
driver 'usb:v1234p5678d0100dc00dsc00dp00ic01isc01ip00in00' snd_usb_audio
driver 'hid:b0003g0004v00001234p00005678' hid_multitouch
driver fs-exfat exfat
driver fs-ntfs3 ntfs3
if dpkg-query -W spacewar-workstation >/dev/null 2>&1; then
    test "$(dpkg-query -W -f='${Recommends}' spacewar-workstation)" = spacewar-camera
    spacewar-cam --version | grep -F '0.8.0+spacewar'
    spacewar-camera --help >/dev/null
    test -e /usr/lib/systemd/system/multi-user.target.wants/spacewar-camera.service
    test ! -e /var/lib/spacewar-camera/tuning.json
    echo SPACEWAR_CAMERA_ROOTFS_OK
    driver 'usb:v10C4pEA60d0100dc00dsc00dp00icFFisc00ip00in00' cp210x
    driver 'usb:v1A86p7523d0100dc00dsc00dp00icFFisc01ip02in00' ch341
    driver 'usb:v0403p6001d0100dc00dsc00dp00icFFiscFFipFFin00' ftdi_sio
    driver 'usb:v067Bp2303d0300dc00dsc00dp00icFFisc00ip00in00' pl2303
    driver 'usb:v1234p5678d0100dc00dsc00dp00ic02isc02ip01in00' cdc_acm
    driver 'usb:v1234p5678d0100dcE0dsc01dp01icE0isc01ip01in00' btusb
    driver 'usb:v1234p5678d0100dc00dsc00dp00ic0Eisc01ip00in00' uvcvideo
    for mod in nls_utf8 nls_cp866 nls_cp1251; do
        modprobe -S "$abi" --show-depends "$mod" >/dev/null
    done
fi
echo "SPACEWAR_INSTALLED_DRIVERS_OK $abi"

# This is the same static binary packed byte-for-byte in the initramfs.
# Exercise only safe applets. Never call mount, poweroff or switch_root here.
bb=/usr/bin/busybox
applets=$("$bb" --list)
for a in sh mount umount insmod grep uname tr readlink cat sleep ls dd hexdump poweroff switch_root; do
    grep -Fxq "$a" <<<"$applets"
done
"$bb" sh -c 'PATH=/nonexistent; [ -x /usr/lib/systemd/systemd ] && [ -r /etc/spacewar-release ]'
printf 'nothing,spacewar\0qcom,sm7325\0' | "$bb" tr '\000' '\n' | "$bb" grep -Fxq 'nothing,spacewar'
label=$(printf 'SPACEDEB13\0\0\0\0\0\0' | "$bb" hexdump -ve '1/1 "%02x"')
[[ "$label" == 53504143454445423133000000000000 ]]
echo SPACEWAR_INIT_APPLETS_ARM64_OK

for package in sudo libc6 systemd-sysv apt; do
    [[ "$(dpkg-query -W -f='${db:Status-Status} ${Architecture}' "$package")" == 'installed arm64' ]]
done
python3 -B - <<'PY'
import os
import stat
import struct
from pathlib import Path
for tool in ['/usr/bin/sudo','/usr/lib/systemd/systemd','/usr/bin/apt']:
    p=Path(tool)
    with p.open('rb') as f:
        h=f.read(20)
    assert h[:6]==b'\x7fELF\x02\x01' and struct.unpack_from('<H',h,18)[0]==183, tool
p=Path('/usr/bin/sudo')
s=p.lstat()
assert stat.S_ISREG(s.st_mode) and s.st_uid==s.st_gid==0 and stat.S_IMODE(s.st_mode)==0o4755
s=Path('/etc/sudoers').lstat()
assert stat.S_ISREG(s.st_mode) and s.st_uid==s.st_gid==0 and stat.S_IMODE(s.st_mode)==0o440
assert not os.path.lexists('/root/spacewar-login.hash')
PY

[[ "$(id -u spacewar)" -ge 1000 && "$(id -u spacewar)" -lt 60000 ]]
[[ " $(id -nG spacewar) " == *' sudo '* ]]
# Look only for locked values; do not print any password material.
for user in root spacewar; do
    shadow=$(getent shadow "$user")
    case "${shadow#*:}" in '!'*|'*'*) ;; *) exit 1 ;; esac
    unset shadow
done
visudo -c >/dev/null
# Root inspects the actual policy for this user; this does not authenticate
# or run a command as that user. The public account must have no passwordless admin.
sudo -l -U spacewar | grep -Eq '^[[:space:]]*\(ALL : ALL\) ALL$'
if runuser -u spacewar -- sudo -n -u root -- /usr/bin/true >/dev/null 2>&1; then
    echo 'Небезопасный sudo без пароля в публичном rootfs' >&2
    exit 1
fi
for f in regulatory.db regulatory.db.p7s; do
    [[ -s "/lib/firmware/$f" && "/lib/firmware/$f" -ef "/lib/firmware/$f-upstream" ]]
done
# Static/manual: no [Install] or first-boot preset can start the provider.
grep -Fxq 'disable spacewar-profiles.service' /usr/lib/systemd/system-preset/85-spacewar-opt-in.preset
test "$(systemctl --root=/ is-enabled spacewar-profiles.service)" = static
test ! -L /etc/systemd/system/multi-user.target.wants/spacewar-profiles.service
echo 'SPACEWAR_BASE_SYSTEM_OK (Debian ARM64, systemd, apt, sudo, locked public accounts, matched upstream regdb)'

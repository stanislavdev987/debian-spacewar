#!/bin/bash
# Physically inert native ARM64 QEMU test of COW installed GNOME and explicit user acceptance.
set -euo pipefail
export LC_ALL=C
[[ $(uname -m) == aarch64 && $EUID -ne 0 && $# == 2 && ${CI:-} == true &&
   ${GITHUB_REPOSITORY:-} == stanislavdev987/debian-spacewar &&
   ${GITHUB_REF:-} == refs/heads/qa/abl-commit-native-12 &&
   ! -v GH_TOKEN && ! -v GITHUB_TOKEN && ! -v APT_SIGNING_SUBKEY_B64 ]]
ours=$(cd -- "$(dirname "$0")" && pwd)
c=$(realpath -e "$ours/../..")
stock=$(realpath -e "$c/../../extras/ci/gdm-qa")
raw=$(realpath -e "$1")
gen=$2
[[ $raw =~ ^/tmp/sw-cumulative-arm64\.[a-zA-Z0-9]+/working\.raw$ && $gen =~ ^g-[0-9a-f]{64}$ &&
   -f $raw && ! -L $raw && $(stat -c '%s:%h' "$raw") == 8589934592:1 ]]
umask 077
w=$(mktemp -d)
trap 'rm -rf -- "$w"' EXIT
cd "$w"
before=$(sha256sum <"$raw")
qemu-img create -q -f qcow2 -F raw -b "$raw" cow.qcow2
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
mkdir -p rd/{bin,dev,new,outer,qa,run,sys,proc,modules}
cp kernel/usr/bin/busybox rd/bin/
ln -s busybox rd/bin/sh
cp "$ours/init" rd/init
cp "$stock/spacewar-gdm-qa.service" rd/watch.service
cp "$c"/{generation.py,runtime_layout.py,mount_generation.py,accept_guard.py,accept_ui.py} rd/qa/
cp "$ours/server.py" rd/qa/
printf '%s\n' "$gen" >rd/generation
cp rd/generation rd/qa/
chmod 0755 rd/init
: >rd/mods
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
python3 -IB -c 'import secrets; print(secrets.randbelow(9 * 10**9) + 10**9)' >pw
openssl passwd -6 -stdin <pw >rd/secret
# Keep the real stock driver's PAM and rendering checks; add one real press
# on the activated visible candidate window and QEMU-only layout witness.
python3 -IB - "$stock" "$c" <<'PY'
from pathlib import Path
import sys
stock=Path(sys.argv[1]);sys.path.insert(0,sys.argv[2])
import accept_runtime as a
p=Path('rd/qa');(p/'spacewar-generation.socket').write_bytes(a.SOCKET)
(p/'spacewar-generation@.service').write_bytes(a.SERVICE.replace(b'/accept_guard.py',b'/server.py'))
watch=(stock/'watch.sh').read_text()
watch=watch.replace('        sleep 22','''        # No mock of PAM/logind/Wayland or UI transport. Only the physical
        # storage identity behind the already isolated virtual COW is a fixture.
        for n in {1..70}; do
            pgrep -u "$uid_me" -f '^/usr/bin/python3 -I /run/spacewar-generation/accept_ui.py$' >/dev/null && break
            sleep 1
        done
        pgrep -u "$uid_me" -f '^/usr/bin/python3 -I /run/spacewar-generation/accept_ui.py$' >/dev/null
        for n in {1..20}; do
            reply=$(as_uid "$uid_me" gdbus call --session --dest org.debian.Spacewar.KeepGeneration \
                --object-path /org/debian/Spacewar/KeepGeneration --method org.gtk.Actions.Describe keep) || reply=''
            if [[ $reply == *true* ]]; then break; fi
            sleep 1
        done
        printf 'SPACEWAR_QA_KEEP_DESCRIBE %s\n' "$reply"
        [[ $reply == *true* ]]
        echo SPACEWAR_QA_VISIBLE_ACCEPT_ACTION_STARTED
        # The foreground can be an unrelated first-login application under
        # VirtIO. Invoke the exact same GTK keep action via the real user
        # session bus; never directly call the root fixture endpoint.
        sleep 8
        printf 'SPACEWAR_QA_SOCKET %s\n' "$(stat -c '%F %a' /run/spacewar-generation/accept.sock || true)"
        loginctl show-session "$user_id" -p Active -p Class -p State -p Type -p Desktop -p Remote -p Seat -p User |
            sed 's/^/SPACEWAR_QA_LOGIND /'
        answer=$(as_uid "$uid_me" gdbus call --session --timeout=25 --dest org.debian.Spacewar.KeepGeneration \
            --object-path /org/debian/Spacewar/KeepGeneration --method org.gtk.Actions.Activate keep '[]' '{}' 2>&1) ||
            printf 'SPACEWAR_QA_KEEP_DBUS_ERROR %s\n' "$answer"
        printf 'SPACEWAR_QA_KEEP_SENT %s\n' "$answer"
        for n in {1..45}; do
            [[ -f /run/spacewar-generation/private/confirmed ]] && break
            sleep 1
        done
        if [[ $(cat /run/spacewar-generation/private/confirmed) != yes ]]; then
            systemctl status spacewar-generation.socket --no-pager -l | sed 's/^/SPACEWAR_QA_SOCKET_STATUS /' || :
            systemctl list-units 'spacewar-generation*' --all --no-pager | sed 's/^/SPACEWAR_QA_UNITS /' || :
            journalctl -b --no-pager -o cat -u 'spacewar-generation*.service' -u spacewar-generation.socket -n 40 |
                sed 's/^/SPACEWAR_QA_SERVICE /' || :
            exit 1
        fi
        echo SPACEWAR_QA_REAL_GUI_ACTION_DURABLE_GENERATION_OK
        sleep 3''')
Path('rd/watch').write_text(watch);Path('rd/watch').chmod(0o755)
drive=(stock/'drive.py').read_text()
drive=drive.replace('    assert proc.wait(timeout=85) == 0','''            wait("visible generation chooser",lambda:"SPACEWAR_QA_VISIBLE_ACCEPT_ACTION_STARTED" in serial(),80)
            time.sleep(3)
            chooser=image("generation-chooser.ppm")
            assert chooser[1] != greeter[1] and chooser[0] >= 3
            wait("real GNOME application activation",lambda:"SPACEWAR_QA_REAL_GUI_ACTION_DURABLE_GENERATION_OK" in serial(),70)
    assert proc.wait(timeout=85) == 0''')
drive=drive.replace('print(serial()[-18000:].replace(pw, "[redacted]"), file=sys.stderr)',
    'print("\\n".join(l for l in serial().splitlines() if "SPACEWAR_" in l or "Traceback" in l or "server.py" in l)[-9000:].replace(pw, "[redacted]"), file=sys.stderr)')
Path('drive.py').write_text(drive)
PY
(cd rd && find . -print0 | cpio --null -o --format=newc --owner=0:0 --quiet | gzip -1) >initrd.gz
python3 -IB drive.py "kernel/boot/vmlinuz-$v"
[[ $(sha256sum <"$raw") == "$before" ]]
printf 'SPACEWAR_COW_GNOME_PAM_REAL_RENDER_AND_GENERATION_CHOICE_OK %s\n' "$gen"

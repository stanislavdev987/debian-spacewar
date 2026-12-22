#!/bin/bash
# SPDX-License-Identifier: MIT
# Disposable Debian 13 container only: the extension inside a headless GNOME Shell 48.
set -euo pipefail
[[ ${SPACEWAR_DISPOSABLE:-} == 1 && $EUID == 0 && ! -e /etc/spacewar-release ]] ||
    { echo 'Только одноразовый контейнер Debian 13' >&2; exit 64; }
src=$(realpath "$(dirname "$0")/../..")
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8
apt-get -qq update
apt-get -qq install -y --no-install-recommends gnome-shell gnome-settings-daemon-common \
    gir1.2-gudev-1.0 python3-dbusmock python3-gi dbus libgl1-mesa-dri libegl1 adwaita-icon-theme >/dev/null
gnome-shell --version
useradd -m tester
uuid=spacewar-touch@spacewar.local
ext=/home/tester/.local/share/gnome-shell/extensions/$uuid
mkdir -p "$ext"
cp "$src/extras/touch/$uuid/"*.{js,json,css} "$ext/"
# Not a phone here: relax only the device check and the connector name.
sed -i 's/^function isSpacewarKernel() {$/&\n    return true;/' "$ext/extension.js"
sed -i "s/connector.startsWith('DSI-')/connector.startsWith('Meta-')/" "$ext/logic.js"
grep -q '    return true;' "$ext/extension.js" && grep -q "'Meta-'" "$ext/logic.js"
cp "$src/desktop/99_spacewar.gschema.override" /usr/share/glib-2.0/schemas/
glib-compile-schemas --strict /usr/share/glib-2.0/schemas
cp "$src/extras/touch/test-shell.js" /home/tester/
chown -R tester: /home/tester
install -d -o tester -m700 /run/user/test
mkdir -p /run/systemd/seats # "systemd is present" for the lock screen

cat > /tmp/session.sh <<'SESSION'
set -euo pipefail
export XDG_RUNTIME_DIR=/run/user/test XDG_CURRENT_DESKTOP=GNOME XDG_SESSION_TYPE=wayland GSETTINGS_BACKEND=keyfile LIBGL_ALWAYS_SOFTWARE=1
# A private "system" bus with mock logind and GDM, so that GNOME can really lock.
eval "$(dbus-daemon --session --fork --print-address=1 | sed 's/^/export DBUS_SYSTEM_BUS_ADDRESS="/;s/$/"/')"
python3 -m dbusmock --system --template logind >/tmp/logind.log 2>&1 &
python3 -m dbusmock --system org.gnome.DisplayManager /org/gnome/DisplayManager/Manager org.gnome.DisplayManager.Manager >/tmp/gdm.log 2>&1 &
sleep 2
gdbus call --address "$DBUS_SYSTEM_BUS_ADDRESS" --dest org.gnome.DisplayManager --object-path /org/gnome/DisplayManager/Manager \
    --method org.freedesktop.DBus.Mock.AddProperty org.gnome.DisplayManager.Manager Version '<"48.0">' >/dev/null
gdbus call --address "$DBUS_SYSTEM_BUS_ADDRESS" --dest org.freedesktop.login1 --object-path /org/freedesktop/login1 \
    --method org.freedesktop.DBus.Mock.AddSession c1 seat0 "$UID" tester true >/dev/null
export XDG_SESSION_ID=c1
gsettings set org.gnome.shell welcome-dialog-last-shown-version 99
gsettings set org.gnome.desktop.interface enable-animations false
timeout 240 gnome-shell --wayland --no-x11 --headless --unsafe-mode --virtual-monitor 1080x2400@120 --automation-script /home/tester/test-shell.js
SESSION
session() { runuser -u tester -- env HOME=/home/tester "$@" dbus-run-session -- bash /tmp/session.sh; }

session SPACEWAR_DUMP=/tmp/monitor > /tmp/dump.log 2>&1 || { tail -40 /tmp/dump.log; exit 1; }
mapfile -t id < /tmp/monitor
printf 'Virtual monitor: %s\n' "${id[*]}"
python3 - "$src/desktop/monitors.xml" /etc/xdg/monitors.xml "${id[@]}" <<'PY'
import sys
import xml.etree.ElementTree as ET
source, target, *identity, rate = sys.argv[1:]
tree = ET.parse(source)
for tag, value in zip(('connector', 'vendor', 'product', 'serial'), identity):
    tree.find('.//monitorspec/' + tag).text = value
tree.find('.//mode/rate').text = f'{float(rate):.3f}'
tree.write(target)
PY
rc=0
session SPACEWAR_TEST=1 > /tmp/shell.log 2>&1 || rc=$?
grep -E '^(OK|FAIL|SPACEWAR)' /tmp/shell.log || :
if ! grep -qx SPACEWAR_SHELL_FIT_OK /tmp/shell.log; then tail -120 /tmp/shell.log; echo "gnome-shell: $rc"; exit 1; fi
if grep -E "JS ERROR.*$uuid|Spacewar Touch:" /tmp/shell.log; then exit 1; fi

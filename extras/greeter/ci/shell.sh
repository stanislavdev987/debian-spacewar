#!/bin/bash
# SPDX-License-Identifier: MIT
# No credentials, real accounts, physical monitors or system bus in this test.
set -euo pipefail
[[ $EUID == 0 && $SPACEWAR_DISPOSABLE == 1 && -e /.dockerenv && ! -e /etc/spacewar-release ]]
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8
rm -f /etc/dpkg/dpkg.cfg.d/docker
apt-get -qq update
apt-get -qq install --no-install-recommends -y gnome-shell gnome-settings-daemon-common \
    gjs dconf-cli dbus python3-dbusmock python3-gi libgl1-mesa-dri libegl1 adwaita-icon-theme \
    fonts-inter-variable fonts-cantarell fonts-noto-color-emoji locales gir1.2-polkit-1.0 >/dev/null
echo 'ru_RU.UTF-8 UTF-8' >>/etc/locale.gen
locale-gen >/dev/null
gnome-shell --version | grep 'GNOME Shell 48\.'
cd /src
dpkg-deb --extract /payload/spacewar-workstation_*.deb /tmp/ws
cp -r /tmp/ws/usr/share/{gnome-shell,backgrounds} /usr/share/
install -m644 desktop/99_spacewar.gschema.override extras/99_spacewar-workstation.gschema.override /usr/share/glib-2.0/schemas/
glib-compile-schemas --strict /usr/share/glib-2.0/schemas
cp desktop/99-spacewar /tmp/ws/usr/share/gdm/dconf/
printf "[org/gnome/login-screen]\nlogo='/usr/share/images/vendor-logos/logo-text-version-64.png'\n" > /tmp/ws/usr/share/gdm/dconf/90-debian-settings
dconf compile /tmp/greeter-db /tmp/ws/usr/share/gdm/dconf
printf 'user-db:user\nfile-db:/tmp/greeter-db\n' >/tmp/gdm-profile
uuid=spacewar-greeter@spacewar.local
ext=/usr/share/gnome-shell/extensions/$uuid
# Only substitute the connector prefix of the headless Mutter backend.
sed -i "s/connector.startsWith('DSI-')/connector.startsWith('Meta-')/" "$ext/logic.js"
grep -q "'Meta-'" "$ext/logic.js"
test ! -e /usr/lib/spacewar/greeter-add-user
useradd -m tester
install -d -o tester -m700 /run/user/test
mkdir -p /run/systemd/seats
install -m644 extras/greeter/ci/shell.js /home/tester/
mkdir -p /usr/share/wayland-sessions
rm -f /usr/share/wayland-sessions/*.desktop
session_file() {
    printf '[Desktop Entry]\nName=%s\nType=Application\nX-GDM-CanRunHeadless=true\nExec=/bin/true\n' "$2" >"/usr/share/wayland-sessions/$1.desktop"
}
session_file gnome GNOME
session_file plasma 'KDE Plasma'
cat >/tmp/session.sh <<'SESSION'
set -euo pipefail
export XDG_RUNTIME_DIR=/run/user/test XDG_CURRENT_DESKTOP=GNOME XDG_SESSION_TYPE=wayland LIBGL_ALWAYS_SOFTWARE=1
export GDM_GREETER_TEST=1 GDM_SUPPORTED_SESSION_TYPES=wayland DCONF_PROFILE=/tmp/gdm-profile
export DBUS_SYSTEM_BUS_ADDRESS=$(dbus-daemon --session --fork --print-address=1)
python3 -m dbusmock --system --template logind >/tmp/logind.log 2>&1 &
python3 -m dbusmock --system org.gnome.DisplayManager /org/gnome/DisplayManager/Manager org.gnome.DisplayManager.Manager >/tmp/gdm.log 2>&1 &
python3 -m dbusmock --system --template upower --parameters '{"DaemonVersion": "1.0", "OnBattery": true}' >/tmp/upower.log 2>&1 &
for name in org.freedesktop.login1 org.gnome.DisplayManager org.freedesktop.UPower; do
    gdbus wait --address "$DBUS_SYSTEM_BUS_ADDRESS" --timeout 30 "$name"
done
gdbus call --system --dest org.gnome.DisplayManager --object-path /org/gnome/DisplayManager/Manager \
    --method org.freedesktop.DBus.Mock.AddProperty org.gnome.DisplayManager.Manager Version '<"48.0">' >/dev/null
gdbus call --system --dest org.freedesktop.login1 --object-path /org/freedesktop/login1 \
    --method org.freedesktop.DBus.Mock.AddSession c1 seat0 "$UID" tester true >/dev/null
# python-dbusmock in trixie concatenates a UInt32 with the logind user path.
gdbus call --system --dest org.freedesktop.login1 --object-path /org/freedesktop/login1 \
    --method org.freedesktop.DBus.Mock.AddMethod org.freedesktop.login1.Manager GetUser u o \
    'ret = "/org/freedesktop/login1/user/_" + str(args[0])' >/dev/null
export XDG_SESSION_ID=c1
# GDM_GREETER_TEST delays startup-prepared by 200 ms. Shell's 500 ms
# animation keeps startup-complete (where LoginDialog loads users) after it.
gsettings set org.gnome.desktop.interface enable-animations true
gsettings set org.gnome.shell welcome-dialog-last-shown-version 99
gsettings get org.gnome.shell enabled-extensions | grep -F spacewar-greeter
gsettings get org.gnome.shell allow-extension-installation | grep -x false
timeout 160 gnome-shell --mode=gdm --wayland --no-x11 --headless --force-animations --unsafe-mode \
    --virtual-monitor 1080x2400@120 --automation-script /home/tester/shell.js
SESSION
check() {
    local rc=0
    runuser -u tester -- env HOME=/home/tester LC_ALL=ru_RU.UTF-8 CASE="$1" dbus-run-session -- bash /tmp/session.sh >"/tmp/$1.log" 2>&1 || rc=$?
    grep -E '^(OK|FAIL|SPACEWAR_)' "/tmp/$1.log" || :
    if ! grep -Fxq SPACEWAR_GREETER_OK "/tmp/$1.log" ||
       grep -E -A4 'Spacewar GDM|JS ERROR.*spacewar-greeter|Extension spacewar-greeter|[Ee]rror.*stylesheet.css' "/tmp/$1.log"; then
        tail -90 "/tmp/$1.log"
        echo "Shell status $rc"
        return 1
    fi
}
fail=0
check multi || fail=1
rm /usr/share/wayland-sessions/plasma.desktop
check single || fail=1
exit "$fail"

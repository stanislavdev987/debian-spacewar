#!/bin/bash
# SPDX-License-Identifier: MIT
# Disposable Debian 13 container only: the extension inside a headless GNOME Shell 48.
set -euo pipefail
[[ ${SPACEWAR_DISPOSABLE:-} == 1 && $EUID == 0 && ! -e /etc/spacewar-release ]] ||
    { echo 'Только одноразовый контейнер Debian 13' >&2; exit 64; }
src=$(realpath "$(dirname "$0")/../..")
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8
# SPACEWAR_EXT_SRC: another checkout to test, for example the current main.
from=${SPACEWAR_EXT_SRC:-$src}
if ! command -v gnome-shell >/dev/null; then
    apt-get -qq update
    apt-get -qq install -y --no-install-recommends gnome-shell gnome-settings-daemon-common \
        gir1.2-gudev-1.0 python3-dbusmock python3-gi dbus libgl1-mesa-dri libegl1 adwaita-icon-theme fonts-cantarell fonts-noto-color-emoji >/dev/null
    # dbusmock cannot update a property that is a struct, such as the signal of a modem.
    sed -i 's/value\.conjugate()/value/' /usr/lib/python3/dist-packages/dbusmock/mockobject.py
fi
# The menu case needs a sound server with two outputs and the Russian language.
if [[ " ${SPACEWAR_ONLY:-look} " == *" "@(look|menu|dates|dock|genie|motion)" "* ]] && ! command -v pulseaudio >/dev/null; then
    apt-get -qq update
    # The slim image drops translations.
    rm -f /etc/dpkg/dpkg.cfg.d/docker
    apt-get -qq install -y --no-install-recommends pulseaudio pulseaudio-utils locales >/dev/null
    apt-get -qq install -y --reinstall --no-install-recommends gnome-shell-common >/dev/null
fi
# The erase case types into real clients of GTK 3, GTK 4 and WebKitGTK.
if [[ " ${SPACEWAR_ONLY:-erase} " == *@( erase | dock | genie )* ]]; then
    apt-get -qq update
    apt-get -qq install -y --no-install-recommends gir1.2-gtk-3.0 gir1.2-gtk-4.0 gir1.2-webkit2-4.1 >/dev/null
fi
locale -a | grep -qix 'ru_RU.utf8' || ! command -v locale-gen >/dev/null || {
    echo 'ru_RU.UTF-8 UTF-8' >> /etc/locale.gen; locale-gen >/dev/null; }
gnome-shell --version
id tester >/dev/null 2>&1 || useradd -m tester
uuid=spacewar-touch@spacewar.local
ext=/usr/share/gnome-shell/extensions/$uuid
home=/home/tester/.local/share/gnome-shell/extensions
rm -rf /tmp/stage "$ext" "$home"
mkdir -p /tmp/stage "$home"
bash "$from/extras/touch/install.sh" /tmp/stage >/dev/null
cp -r /tmp/stage/. /
bash "$src/extras/backgrounds/install.sh" / # the wallpapers of the workstation package
# Not a phone here: relax only the device check and the connector name.
sed -i 's/^function isSpacewarKernel() {$/&\n    return true;/' "$ext/extension.js"
sed -i "s/connector.startsWith('DSI-')/connector.startsWith('Meta-')/" "$ext/logic.js"
grep -q '    return true;' "$ext/extension.js" && grep -q "'Meta-'" "$ext/logic.js"
# The font of the image.
apt-get -qq install -y --no-install-recommends fonts-inter-variable >/dev/null
cp "$src/desktop/99_spacewar.gschema.override" "$src/extras/99_spacewar-workstation.gschema.override" /usr/share/glib-2.0/schemas/
glib-compile-schemas --strict /usr/share/glib-2.0/schemas
# The theme is only a default: a clean profile gets it, a chosen wallpaper stays.
profile=$(runuser -u tester -- mktemp -d)
setting() { runuser -u tester -- env XDG_CONFIG_HOME="$profile" GSETTINGS_BACKEND=keyfile gsettings "$@"; }
rassvet=/usr/share/backgrounds/spacewar/rassvet.jpg
for want in "background picture-uri 'file://$rassvet'" "background picture-uri-dark 'file://$rassvet'" \
    "background picture-options 'zoom'" "background primary-color '#0a0510'" \
    "interface accent-color 'pink'" "interface color-scheme 'prefer-dark'"; do
    read -r schema key value <<<"$want"
    got=$(setting get "org.gnome.desktop.$schema" "$key")
    [[ $got == "$value" ]] || { echo "FAIL default $schema $key: $got"; exit 1; }
done
setting set org.gnome.desktop.background picture-uri file:///home/tester/own.jpg
glib-compile-schemas --strict /usr/share/glib-2.0/schemas
[[ $(setting get org.gnome.desktop.background picture-uri) == "'file:///home/tester/own.jpg'" ]] ||
    { echo 'FAIL the chosen wallpaper is lost'; exit 1; }
test -f "$rassvet"
rm -rf "${profile:?}"
cp "$src/extras/touch/test-shell.js" "$src/extras/touch/test-menu-mocks.py" "$src/extras/touch/erase-client.py" \
    "$src/extras/touch/dock-client.py" /home/tester/
# The applications of the dock, and empty stand-ins for the extensions it gives way to.
apps=/home/tester/.local/share/applications
rm -rf "$apps" && mkdir -p "$apps"
while read -r id icon title; do
    printf '[Desktop Entry]\nType=Application\nName=%s\nIcon=%s\nExec=python3 /home/tester/dock-client.py org.spacewar.%s "%s"\n' \
        "$title" "$icon" "$id" "$title" > "$apps/org.spacewar.$id.desktop"
done <<'APPS'
Files spacewar-test-files Файлы
Terminal spacewar-test-terminal Терминал
Camera spacewar-test-camera Камера
Browser spacewar-test-browser Браузер
Music spacewar-test-music Музыка
Extra1 spacewar-test-other Калькулятор
Extra2 spacewar-test-other Заметки
Extra3 spacewar-test-other Календарь
Extra4 spacewar-test-other Видео
APPS
# Tiles like those of the sketch: the applications of the test have no icons of their own.
icons=/home/tester/.local/share/icons/hicolor/scalable/apps
rm -rf /home/tester/.local/share/icons && mkdir -p "$icons"
while read -r name fill ink glyph; do
    printf '<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128"><rect width="128" height="128" rx="36" fill="%s"/><path transform="translate(32 32) scale(2.667)" d="%s" fill="none" stroke="%s" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>\n' \
        "$fill" "$glyph" "$ink" > "$icons/spacewar-test-$name.svg"
done <<'ICONS'
files #ff8cc4 #2a0f2b M3 6h6l2 2h10v11H3z
terminal #4a2149 #ffffff M4 5h16v14H4zM8 10l3 2-3 2M13 15h3
camera #4a2149 #ffffff M3 8h4l2-3h6l2 3h4v11H3zM12 10a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7
browser #4a2149 #ffffff M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18
music #4a2149 #ffffff M9 18V5l11-2v13M9 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0M20 16a3 3 0 1 1-6 0 3 3 0 0 1 6 0
other #7b3a71 #ffffff M8 8h11v11H8zM5 15V5h10
ICONS
for other in dash-to-dock@micxgx.gmail.com compiz-alike-magic-lamp-effect@hermes83.github.com; do
    mkdir -p "$home/$other"
    printf '{"uuid": "%s", "name": "%s", "description": "test", "shell-version": ["48"]}\n' "$other" "$other" > "$home/$other/metadata.json"
    echo 'export default class { enable() {} disable() {} }' > "$home/$other/extension.js"
done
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
# Battery 74% and a registered LTE modem, as in the approved sketch.
python3 -m dbusmock --system --template upower --parameters '{"DaemonVersion": "1.0", "OnBattery": true}' >/tmp/upower.log 2>&1 &
python3 -m dbusmock --system --is-object-manager org.freedesktop.ModemManager1 /org/freedesktop/ModemManager1 org.freedesktop.ModemManager1 >/tmp/modem.log 2>&1 &
for name in org.freedesktop.login1 org.gnome.DisplayManager org.freedesktop.UPower org.freedesktop.ModemManager1; do
    gdbus wait --address "$DBUS_SYSTEM_BUS_ADDRESS" --timeout 60 "$name"
done
gdbus call --address "$DBUS_SYSTEM_BUS_ADDRESS" --dest org.gnome.DisplayManager --object-path /org/gnome/DisplayManager/Manager \
    --method org.freedesktop.DBus.Mock.AddProperty org.gnome.DisplayManager.Manager Version '<"48.0">' >/dev/null
gdbus call --address "$DBUS_SYSTEM_BUS_ADDRESS" --dest org.freedesktop.login1 --object-path /org/freedesktop/login1 \
    --method org.freedesktop.DBus.Mock.AddSession c1 seat0 "$UID" tester true >/dev/null
gdbus call --address "$DBUS_SYSTEM_BUS_ADDRESS" --dest org.freedesktop.UPower --object-path /org/freedesktop/UPower \
    --method org.freedesktop.DBus.Mock.SetupDisplayDevice 2 2 74.0 50.0 100.0 5.0 3600 0 true battery-good-symbolic 1 >/dev/null
gdbus call --address "$DBUS_SYSTEM_BUS_ADDRESS" --dest org.freedesktop.ModemManager1 --object-path /org/freedesktop/ModemManager1 \
    --method org.freedesktop.DBus.Mock.AddObject /org/freedesktop/ModemManager1/Modem/0 org.freedesktop.ModemManager1.Modem \
    "{'Plugin': <'qcom-soc'>, 'State': <int32 11>, 'AccessTechnologies': <uint32 16384>, 'SignalQuality': <(uint32 80, true)>}" "[]" >/dev/null
export XDG_SESSION_ID=c1
# The toggles and sliders of the quick settings menu.
if [[ ${SPACEWAR_CASE:-} == @(menu|motion) ]]; then
    python3 -m dbusmock --system --template networkmanager >/tmp/nm.log 2>&1 &
    python3 -m dbusmock --system --template bluez5 >/tmp/bluez.log 2>&1 &
    python3 -m dbusmock --system --template upower_power_profiles_daemon >/tmp/power.log 2>&1 &
    python3 -m dbusmock --session --template gsd_rfkill >/tmp/rfkill.log 2>&1 &
    python3 -m dbusmock --session org.gnome.SettingsDaemon.Power /org/gnome/SettingsDaemon/Power \
        org.gnome.SettingsDaemon.Power.Screen >/tmp/brightness.log 2>&1 &
    for name in org.freedesktop.NetworkManager org.bluez; do
        gdbus wait --address "$DBUS_SYSTEM_BUS_ADDRESS" --timeout 60 "$name"
    done
    gdbus wait --session --timeout 60 org.gnome.SettingsDaemon.Power
    gdbus call --session --dest org.gnome.SettingsDaemon.Power --object-path /org/gnome/SettingsDaemon/Power \
        --method org.freedesktop.DBus.Mock.AddProperty org.gnome.SettingsDaemon.Power.Screen Brightness '<int32 65>' >/dev/null
    python3 /home/tester/test-menu-mocks.py
    printf '%s\n' 'load-module module-null-sink sink_name=speaker sink_properties=device.description=Динамик' \
        'load-module module-null-sink sink_name=usb sink_properties=device.description=USB-наушники' \
        'load-module module-native-protocol-unix' 'set-default-sink speaker' 'set-sink-volume speaker 26214' >/tmp/pa.pa
    pulseaudio -n -F /tmp/pa.pa --exit-idle-time=-1 >/tmp/pulse.log 2>&1 &
    for i in {1..50}; do pactl info >/dev/null 2>&1 && break; sleep 0.2; done
    pactl info >/dev/null
fi
gsettings set org.gnome.shell welcome-dialog-last-shown-version 99
gsettings set org.gnome.desktop.interface enable-animations "${ANIMATIONS:-false}"
timeout $((240 * ${SPACEWAR_PATIENCE:-1})) gnome-shell --wayland --no-x11 --headless --unsafe-mode --force-animations --virtual-monitor 1080x2400@120 --automation-script /home/tester/test-shell.js
SESSION
session() { runuser -u tester -- env HOME=/home/tester "$@" dbus-run-session -- bash /tmp/session.sh; }

[[ -s /tmp/monitor ]] || session SPACEWAR_DUMP=/tmp/monitor > /tmp/dump.log 2>&1 || { tail -40 /tmp/dump.log; exit 1; }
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
check() {
    local name=$1 rc=0
    shift
    session "$@" > /tmp/shell.log 2>&1 || rc=$?
    echo "== $name"
    grep -E '^(OK|FAIL|  [a-z0-9])' /tmp/shell.log || :
    if ! grep -qx SPACEWAR_SHELL_FIT_OK /tmp/shell.log; then
        sed -n '/^FAIL/,/^[^ ]*@/p' /tmp/shell.log
        tail -60 /tmp/shell.log
        echo "gnome-shell: $rc"
        return 1
    fi
    # The keyboard case makes faults on purpose, their warnings are expected.
    ! grep -E -A6 "JS ERROR.*$uuid|Spacewar Touch:" /tmp/shell.log | grep -v SPACEWAR_INJECTED |
        grep -E -A6 "JS ERROR.*$uuid|Spacewar Touch:"
}
run() {
    case $1 in
        layout) check layout ;;
        transitions | keyboard | seam | drag | lock | erase) check "$1" SPACEWAR_CASE="$1" ANIMATIONS=true ;;
        # In Russian, as on the phone.
        dock | genie | motion) check "$1" SPACEWAR_CASE="$1" ANIMATIONS=true LANG=ru_RU.UTF-8 LC_ALL=ru_RU.UTF-8 ;;
        look)
            # The seam has no CI job of its own, it runs with the look.
            local rc=0
            check look SPACEWAR_CASE=look ANIMATIONS=true || rc=1
            run seam || rc=1
            run menu || rc=1
            run dates || rc=1
            return "$rc" ;;
        dates)
            local rc=0
            check 'dates ru' SPACEWAR_CASE=dates ANIMATIONS=true LANG=ru_RU.UTF-8 LC_ALL=ru_RU.UTF-8 || rc=1
            check 'dates en' SPACEWAR_CASE=dates ANIMATIONS=true SPACEWAR_SHOTS= || rc=1
            return "$rc" ;;
        menu)
            # In Russian, as on the phone, and in English.
            local rc=0
            check 'menu ru' SPACEWAR_CASE=menu ANIMATIONS=true LANG=ru_RU.UTF-8 LC_ALL=ru_RU.UTF-8 || rc=1
            check 'menu en' SPACEWAR_CASE=menu ANIMATIONS=true SPACEWAR_SHOTS= || rc=1
            return "$rc" ;;
        old-copy)
            # The case from A063: version 5 in the home directory hides the packaged one.
            local rc=0
            cp -r "$ext" "$home/"
            sed -i 's/"version": [0-9]*/"version": 5/' "$home/$uuid/metadata.json"
            chown -R tester: /home/tester
            check 'old copy' SPACEWAR_CASE=oldCopy || rc=1
            rm -r "${home:?}/$uuid"
            runuser -u tester -- env HOME=/home/tester spacewar-touch-copy || rc=1
            return "$rc" ;;
        *) echo "unknown case $1" >&2; return 64 ;;
    esac
}
# Run every case, so that one run shows all problems. CI gives each case its own job.
failed=0
for name in ${SPACEWAR_ONLY:-layout transitions look keyboard old-copy drag lock erase dock genie motion}; do
    run "$name" || failed=1
done
((failed == 0))
echo SPACEWAR_SHELL_TESTS_OK

#!/bin/bash
# SPDX-License-Identifier: MIT
# Офлайн-тест из временного каталога внутри ARM64 chroot после /run/image/finalize.
set -euo pipefail
trap 'rc=$?; printf "DESKTOP_FAIL строка %d: %s (%d)\n" "$LINENO" "$BASH_COMMAND" "$rc" >&2' ERR
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
unset DISPLAY WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS DBUS_SYSTEM_BUS_ADDRESS     GSETTINGS_SCHEMA_DIR GTK_PATH VK_DRIVER_FILES VK_ICD_FILENAMES     MESA_LOADER_DRIVER_OVERRIDE LIBGL_ALWAYS_SOFTWARE LD_PRELOAD LD_LIBRARY_PATH GI_TYPELIB_PATH
export XDG_CURRENT_DESKTOP=GNOME GSETTINGS_BACKEND=memory PYTHONDONTWRITEBYTECODE=1
base=0
[[ "${1:-}" != --base ]] || { base=1; shift; }
(($# == 0))
[[ $(cat /etc/spacewar-release) == SPACEDEB13 ]]
[[ $(dpkg --print-architecture) == arm64 && $(uname -m) == aarch64 ]]
. /etc/os-release
[[ $ID == debian && $VERSION_CODENAME == trixie ]]
# Не создавать кэш/профиль или PID на постоянном разделе.
[[ $(stat --file-system --format=%T /run) == tmpfs ]]
scratch=$(mktemp -d /run/sw-desktop-test.XXXXXXXX)
trap 'rm -rf -- "$scratch"' EXIT
export HOME=$scratch/home XDG_RUNTIME_DIR=$scratch/runtime XDG_CACHE_HOME=$scratch/cache
export XDG_CONFIG_HOME=$scratch/config XDG_DATA_HOME=$scratch/data TMPDIR=$scratch/tmp
umask 077
mkdir -p "$HOME" "$XDG_RUNTIME_DIR" "$XDG_CACHE_HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$TMPDIR"

assert_package() {
    local package=$1 status arch
    read -r status arch <<< "$(dpkg-query -W -f='${db:Status-Status} ${Architecture}\n' "$package")"
    [[ $status == installed && ( $arch == all || $arch == arm64 ) ]]
}

# Полная базовая графическая цепочка, приложения, способы установки и пробы из desktop/packages.txt.
for p in gdm3 gnome-session gnome-shell mutter mutter-common-bin gnome-settings-daemon     gnome-control-center gnome-console gnome-keyring libpam-gnome-keyring     gnome-software gnome-software-plugin-deb gnome-software-plugin-flatpak     gnome-text-editor gnome-system-monitor gnome-backgrounds nautilus gvfs-backends     udisks2 xdg-desktop-portal-gnome xdg-desktop-portal-gtk xdg-user-dirs xdg-utils     dbus-user-session libpam-systemd dconf-cli dconf-gsettings-backend polkitd pkexec     packagekit flatpak fonts-cantarell fonts-dejavu-core fonts-noto-color-emoji     adwaita-icon-theme xwayland xkb-data iio-sensor-proxy libinput-tools libegl-mesa0     libgl1-mesa-dri libglx-mesa0 libgles2 libgbm1 libvulkan1 mesa-vulkan-drivers     mesa-utils vulkan-tools libdrm-tests wayland-utils v4l-utils gstreamer1.0-tools     gstreamer1.0-plugins-good python3-gi gir1.2-glib-2.0 brightnessctl     ibus ibus-gtk3 ibus-gtk4 at-spi2-core x11-xkb-utils; do
    assert_package "$p"
done
test -z "$(dpkg --print-foreign-architectures)"
# No silent package fallback to x86. Packages with config-only states are not loadable binaries.
dpkg-query -W -f='${db:Status-Status}\t${Architecture}\t${binary:Package}\n' |
    awk -F '\t' '$1=="installed"&&$2!="arm64"&&$2!="all" {print "wrong architecture: "$0; bad=1} END{exit bad+0}'
echo 'DESKTOP_PACKAGES_ARM64_OK'

# Check the actual AArch64 instructions ABI, not simply filenames or package names.
python3 - <<'PY'
from pathlib import Path
import struct
lib = Path('/usr/lib/aarch64-linux-gnu')
assets = [
    Path('/usr/bin/gnome-shell'), Path('/usr/sbin/gdm3'), Path('/usr/bin/mutter'),
    Path('/usr/bin/Xwayland'), Path('/usr/bin/nautilus'), Path('/usr/bin/kgx'),
    Path('/usr/bin/gjs'), Path('/usr/bin/flatpak'), lib/'dri/msm_dri.so',
    lib/'dri/zink_dri.so', lib/'libEGL_mesa.so.0', lib/'libvulkan_freedreno.so',
    lib/'libgbm.so.1', lib/'libgtk-4.so.1', lib/'libgtk-3.so.0'
]
for p in assets:
    with p.open('rb') as f:
        header = f.read(20)
    assert header[:6] == b'\x7fELF\x02\x01', (p, header[:6])
    assert struct.unpack_from('<H', header, 18)[0] == 183, (p, header)
print(f'DESKTOP_ELF_AARCH64_OK {len(assets)}')
PY
gnome-shell --version | grep -Eq '^GNOME Shell 48([. ]|$)'
# readlink -f permits a missing last component. Check nonempty units and
# matching inodes so a dangling display-manager alias cannot pass CI.
test -s /usr/lib/systemd/system/gdm3.service
test /etc/systemd/system/display-manager.service -ef /usr/lib/systemd/system/gdm3.service
test /etc/systemd/system/default.target -ef /usr/lib/systemd/system/graphical.target
test /etc/systemd/system/multi-user.target.wants/spacewar-enrol.service -ef /usr/lib/systemd/system/spacewar-enrol.service
test -x /usr/libexec/spacewar-enrol
test -x /usr/sbin/chpasswd
test -x /usr/share/gdm/generate-config
test -x /usr/libexec/gdm-wayland-session
test -s /usr/share/wayland-sessions/gnome.desktop
test -x /usr/bin/gnome-session
test -x /usr/libexec/gnome-session-binary
test -s /usr/lib/systemd/user/org.gnome.Shell@wayland.service
test -x /usr/bin/gdctl
test -s /usr/share/vulkan/icd.d/freedreno_icd.json
test -s /usr/share/glib-2.0/schemas/gschemas.compiled
test -s /usr/share/gdm/dconf/99-spacewar
python3 -c 'import xml.dom.minidom as x; x.parse("/etc/xdg/monitors.xml")'
grep -qx 'screen-keyboard-enabled=true' /usr/share/gdm/dconf/99-spacewar
# Greeter dconf compilation writes only to scratch. It does not start GDM.
dconf compile "$scratch/greeter.db" /usr/share/gdm/dconf
test -s "$scratch/greeter.db"
locale -a | grep -Eq '^en_US[.]utf8$'
locale -a | grep -Eq '^ru_RU[.]utf8$'
echo 'DESKTOP_GDM_WAYLAND_STATIC_OK'

# Hidden differs from NoDisplay: only Hidden disables an XDG autostart entry.
# Also exercise the actual legacy command, since user overrides can shadow the
# system entry. It must not reach Mutter or write display state at login.
/usr/bin/python3 -IB - <<'PY_DISPLAY_AUTOSTART'
from gi.repository import GLib
autostart = GLib.KeyFile.new()
autostart.load_from_file('/etc/xdg/autostart/spacewar-display-init.desktop', GLib.KeyFileFlags.NONE)
assert autostart.get_boolean('Desktop Entry', 'Hidden')
PY_DISPLAY_AUTOSTART
DBUS_SESSION_BUS_ADDRESS="unix:path=$scratch/no-display-bus" \
    XDG_SESSION_TYPE=wayland /usr/bin/spacewar-panel --first-login
[[ -z $(find "$XDG_CONFIG_HOME" -mindepth 1 -print -quit) ]]
echo 'DESKTOP_FIRST_LOGIN_DISPLAY_INERT_OK'

# A fresh image's built-in policy, not the host or builder's saved users.
test "$(gsettings get org.gnome.desktop.a11y.applications screen-keyboard-enabled)" = true
if ((!base)); then
    assert_package fonts-inter-variable
    test "$(gsettings get org.gnome.desktop.interface font-name)" = "'Inter Variable 11'"
    for lang in en ru; do test "$(fc-match -f '%{family[0]}' "Inter Variable:lang=$lang")" = 'Inter Variable'; done
fi
test "$(gsettings get org.gnome.desktop.input-sources sources)" = "[('xkb', 'us'), ('xkb', 'ru')]"
# The stock accessibility switch remains reachable if the OSK was hidden.
# Memory backend tests defaults, interaction and reset in one disposable process.
/usr/bin/python3 -IB - <<'PY_A11Y'
from gi.repository import Gio
menu, osk = Gio.Settings.new('org.gnome.desktop.a11y'), Gio.Settings.new('org.gnome.desktop.a11y.applications')
indicator, keyboard = 'always-show-universal-access-status', 'screen-keyboard-enabled'
assert menu.get_boolean(indicator) and osk.get_boolean(keyboard)
assert osk.set_boolean(keyboard, False) and not osk.get_boolean(keyboard)
assert menu.get_boolean(indicator)
assert menu.set_boolean(indicator, False) and not menu.get_boolean(indicator)
menu.reset(indicator)
osk.reset(keyboard)
assert menu.get_boolean(indicator) and osk.get_boolean(keyboard)
PY_A11Y
echo 'DESKTOP_ACCESSIBILITY_POLICY_OK'
/usr/bin/python3 -IB /run/image/test-native-osk.py
test "$(gsettings get org.gnome.settings-daemon.peripherals.touchscreen orientation-lock)" = true
test "$(gsettings get org.gnome.settings-daemon.plugins.power sleep-inactive-battery-type)" = "'nothing'"
test "$(gsettings get org.gnome.desktop.session idle-delay)" = 'uint32 120'
test "$(gsettings get org.gnome.desktop.screensaver lock-enabled)" = true
test "$(gsettings get org.gnome.desktop.screensaver lock-delay)" = 'uint32 0'
test "$(gsettings get org.gnome.settings-daemon.plugins.power idle-dim)" = true
test "$(gsettings get org.gnome.settings-daemon.plugins.power idle-brightness)" = 20
test "$(gsettings get org.gnome.settings-daemon.plugins.power ambient-enabled)" = false
test "$(gsettings get org.gnome.settings-daemon.plugins.power power-button-action)" = "'nothing'"
test "$(gsettings get org.gnome.settings-daemon.plugins.media-keys power-static)" = "['']"
test "$(gsettings get org.gnome.settings-daemon.plugins.media-keys screensaver)" = "['<Super>l', 'XF86PowerOff']"
test "$(gsettings get org.gnome.desktop.wm.preferences button-layout)" = "':minimize,maximize,close'"
test "$(gsettings range org.gnome.desktop.interface text-scaling-factor | head -1)" = 'type d' ||
    gsettings range org.gnome.desktop.interface text-scaling-factor | grep -q '^range d '
gsettings get org.gnome.mutter experimental-features | grep -q "'scale-monitor-framebuffer'"
echo 'DESKTOP_GSETTINGS_OK'

# Validate the actual Mutter draw/apply path's GLib variant signature without opening a display.
# Matches desktop/test-panel.py's pure functions while using installed executable.
python3 -B - <<'PY'
import runpy
from gi.repository import GLib
sw = runpy.run_path('/usr/bin/spacewar-panel')
m = ('DSI-1', 'V', 'M', 'S')
mode = lambda hz: (f'1080x2400@{hz}', 1080, 2400, float(hz), 2., [1.,1.5,2.],
                   {'is-current': GLib.Variant('b', hz == 60)})
sample = GLib.Variant('(ua((ssss)a(siiddada{sv})a{sv})a(iiduba(ssss)a{sv})a{sv})',
                     (9, [(m, [mode(60),mode(90),mode(120)], {})],
                      [(0,0,2.,0,True,[m],{})], {})).unpack()
n, layout, changed = sw['select'](sample, first=True)
assert changed
payload = GLib.Variant(sw['SIG'], (n, 0, layout, {})).unpack()
assert payload[2][0] == (0,0,1.5,0,True,[('DSI-1','1080x2400@60',{})])
# Multi-output and invented refresh rates must be rejected.
bad = (sample[0], sample[1]*2, sample[2], sample[3])
for v, k in [(bad,{'first': True}), (sample, {'hz':144})]:
    try: sw['select'](v, **k)
    except ValueError: pass
    else: raise AssertionError('unsafe display change accepted')
print('DESKTOP_MUTTER_VARIANT_OK')
PY

if (( !base )); then
    assert_package gir1.2-gudev-1.0
    assert_package spacewar-workstation
    ctrl=$(dpkg-query -W -f='${Version}' spacewar-bootctrl)
    dpkg-query -W -f='${Depends}\n' spacewar-boot-manager | grep -Fq "spacewar-bootctrl (= $ctrl)"
    guest=spacewar-greeter@spacewar.local
    ui=/usr/share/gnome-shell/extensions/$guest
    test -x /usr/lib/spacewar/greeter-add-user
    for part in extension.js accounts.js geometry.js logic.js keys.js stylesheet.css metadata.json; do
        test -s "$ui/$part"
    done
    grep -Fxq "enabled-extensions=['$guest']" /usr/share/gdm/dconf/99-spacewar-greeter
    grep -Fxq "allow-extension-installation=false" /usr/share/gdm/dconf/99-spacewar-greeter
    [[ $(gsettings get org.gnome.shell enabled-extensions) != *"$guest"* ]]
    UUID=spacewar-touch@spacewar.local
    active=$(gsettings get org.gnome.shell enabled-extensions)
    [[ "$active" != *"'$UUID'"* ]]
    p=/usr/share/gnome-shell/extensions/$UUID
    test -s "$p/stylesheet.css"
    test -s "$p/status.js"
    test -x /usr/bin/spacewar-touch-run
    # The packaged version is loaded only without an older copy in the home directory.
    /usr/bin/spacewar-touch-copy
    test -f /etc/xdg/autostart/spacewar-touch-copy.desktop
    for icon in spacewar-{keyboard,lock,recent,muted,wifi-{1..3},battery-{{0..100..10},charging}}-symbolic; do
        test -s "$p/icons/$icon.svg"
        test ! -e "/usr/share/icons/hicolor/scalable/symbolic/$icon.svg"
    done
    test -s /usr/share/doc/spacewar-touch/touch-check.html
    python3 - "$p" <<'PY'
from pathlib import Path
import json,sys
p = Path(sys.argv[1])
m = json.loads((p/'metadata.json').read_text())
assert m['uuid'] == p.name
assert m['shell-version'] == ['48'] and m['session-modes'] == ['user', 'unlock-dialog']
s = (p/'extension.js').read_text()
assert "from './logic.js'" in s
assert '/dev/uinput' not in s and '/dev/input/event' not in s
assert 'https://' not in s and 'http://' not in s
for name in ['gestureActivate', 'get_source_device', 'begin_grab_op', 'visibility-changed']:
    assert name in s
print('DESKTOP_EXTENSION_METADATA_OK')
PY
    # Native GJS/GIR: load installed code and the real ARM64 typelib methods.
    # No in-process GNOME Shell session and no privileged key injection here.
    cat >"$scratch/test.mjs" <<'JS'
import Clutter from 'gi://Clutter?version=16';
import GUdev from 'gi://GUdev?version=1.0';
import Meta from 'gi://Meta?version=16';
import St from 'gi://St?version=16';
import {PAD, MODS, MOD_KEYS, chord, physicalKeyboard, shortcutCharacters}
    from 'file:///usr/share/gnome-shell/extensions/spacewar-touch@spacewar.local/logic.js';
function must(v, msg) { if (!v) throw new Error(msg); }
for (const [, k] of Object.values(PAD).flat().filter(([, name]) => /^[A-Z]/.test(name))) {
    must(Number.isInteger(Clutter['KEY_' + k]), 'missing keyval: ' + k);
}
for (const name of MODS)
    must(Number.isInteger(Clutter['KEY_' + MOD_KEYS[name]]), 'missing modifier: ' + name);
must(typeof GUdev.Client.prototype.query_by_device_file === 'function', 'GUdev query');
must(typeof GUdev.Device.prototype.get_sysfs_path === 'function', 'GUdev path');
must(typeof Clutter.InputDevice.prototype.get_device_node === 'function', 'Clutter node');
must(typeof Clutter.Seat.prototype.list_devices === 'function', 'Clutter seat');
must(typeof Clutter.Event.prototype.get_source_device === 'function', 'Clutter event');
must(typeof Meta.Window.prototype.begin_grab_op === 'function', 'Mutter grab');
must(Number.isInteger(Meta.GrabOp.RESIZING_SE), 'Mutter resize');
must(typeof St.Button.prototype.connect === 'function', 'St button');
let events = [];
chord(['Ctrl', 'Shift'], 'Tab', (k,p) => events.push(k + (p ? '+' : '-')));
must(events.join(' ') === 'Ctrl+ Shift+ Tab+ Tab- Shift- Ctrl-', 'chord sequence');
must(shortcutCharacters('сМ', new Set(['Control'])).join('') === 'cv', 'RU shortcuts');
must(!physicalKeyboard(null), 'no device is not keyboard');
print('DESKTOP_GJS_ARM64_LOGIC_GIR_OK');
JS
    gilib='/usr/lib/gnome-shell:/usr/lib/aarch64-linux-gnu/mutter-16'
    GI_TYPELIB_PATH="$gilib" LD_LIBRARY_PATH="$gilib" gjs -m "$scratch/test.mjs"
fi
echo 'DESKTOP_OFFLINE_OK (пакеты, ARM64 ELF, GDM/Wayland, настройки; оборудование не проверялось)'

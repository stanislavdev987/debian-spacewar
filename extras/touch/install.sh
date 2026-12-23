#!/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail
uuid=spacewar-touch@spacewar.local
root=/
default=0
while (($#)); do
    case "$1" in
        --default) default=1 ;;
        --help) echo 'Установка: bash extras/touch/install.sh [--default] [КАТАЛОГ_ROOTFS]'; exit 0 ;;
        -*) echo "Неизвестный параметр: $1" >&2; exit 64 ;;
        *) root=$(realpath -e -- "$1") ;;
    esac
    shift
done
cd "$(dirname "$0")"
if [[ "$root" == / ]]; then
    (( EUID == 0 )) || { echo 'Для установки на систему нужно sudo.' >&2; exit 64; }
    . /etc/os-release
    [[ "$ID" == debian && "$VERSION_CODENAME" == trixie ]] || { echo 'Нужен Debian 13.' >&2; exit 64; }
    [[ "$(dpkg --print-architecture)" == arm64 ]] || { echo 'Нужен Debian ARM64.' >&2; exit 64; }
    gnome-shell --version 2>/dev/null | grep -Eq '^GNOME Shell 48([. ]|$)' || { echo 'Нужен GNOME Shell 48.' >&2; exit 64; }
    test "$(dpkg-query -W -f='${db:Status-Abbrev}' gir1.2-gudev-1.0)" = 'ii ' ||
      { echo 'Установите apt install gir1.2-gudev-1.0.' >&2; exit 64; }
    ((default == 0)) ||
      { echo '--default предназначен только для нового образа, не для действующего рабочего стола.' >&2; exit 64; }
fi
dest="$root/usr/share/gnome-shell/extensions/$uuid"
for f in metadata.json extension.js logic.js stylesheet.css; do
    install -Dm644 "$uuid/$f" "$dest/$f"
done
# Lucide keyboard/lock glyphs are vendored with their ISC/MIT notices. The
# extension loads them by path: hicolor has no scalable/symbolic directory.
for f in spacewar-keyboard-symbolic.svg spacewar-lock-keyhole-symbolic.svg; do
    install -Dm644 "$uuid/icons/$f" "$dest/icons/$f"
done
install -Dm755 spacewar-touch-run "$root/usr/bin/spacewar-touch-run"
# Runs outside the extension: an old user copy would be loaded instead of it.
install -Dm755 spacewar-touch-copy "$root/usr/bin/spacewar-touch-copy"
install -Dm644 spacewar-touch-copy.desktop "$root/etc/xdg/autostart/spacewar-touch-copy.desktop"
install -Dm644 touch-check.html "$root/usr/share/doc/spacewar-touch/touch-check.html"
# Keep the installed operator documentation in sync with the extension package.
install -Dm644 README.md "$root/usr/share/doc/spacewar-touch/README.md"
install -Dm644 "$uuid/icons/Lucide-ISC.txt" \
    "$root/usr/share/doc/spacewar-touch/Licenses/Lucide-ISC.txt"
install -Dm644 "$uuid/icons/README.md" \
    "$root/usr/share/doc/spacewar-touch/Licenses/Lucide-README.md"
if ((default)); then
    schemas="$root/usr/share/glib-2.0/schemas"
    install -Dm644 99_spacewar-touch.gschema.override "$schemas/99_spacewar-touch.gschema.override"
    if [[ -f "$schemas/org.gnome.shell.gschema.xml" ]]; then
        glib-compile-schemas "$schemas"
    fi
fi
printf 'Установлено %s. В сеансе GNOME 48: gnome-extensions enable %s\n' "$uuid" "$uuid"

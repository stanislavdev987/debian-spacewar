#!/bin/bash
# Установка в каталог образа, не в систему сборщика. Не требует chroot.
set -euo pipefail
root=$(realpath -e -- "${1:?нужен каталог ARM64 rootfs}")
cd "$(dirname "$0")"
[[ -d "$root" && "$root" != / ]] || exit 64
for name in spacewar-panel spacewar-backlight spacewar-graphics; do
    install -Dm755 "$name" "$root/usr/bin/$name"
done
install -Dm755 optional-apps.sh "$root/usr/bin/spacewar-apps"
install -Dm644 spacewar-panel.desktop "$root/usr/share/applications/spacewar-panel.desktop"
install -Dm644 spacewar-hardware-info.desktop "$root/usr/share/applications/spacewar-hardware-info.desktop"
install -Dm644 machine-info "$root/etc/machine-info"
install -Dm644 spacewar-display-init.desktop "$root/etc/xdg/autostart/spacewar-display-init.desktop"
install -Dm644 99-spacewar "$root/usr/share/gdm/dconf/99-spacewar"
install -Dm644 monitors.xml "$root/etc/xdg/monitors.xml"
schemas="$root/usr/share/glib-2.0/schemas"
install -Dm644 99_spacewar.gschema.override "$schemas/99_spacewar.gschema.override"
# В чистом пакетном дереве скомпилирует триггер libglib2.0.
if [[ -f "$schemas/org.gnome.shell.gschema.xml" ]]; then
    glib-compile-schemas "$schemas"
fi
# GDM в Debian не имеет [Install]. В пакетном дереве его postinst создаёт alias.
if [[ -f "$root/usr/lib/systemd/system/gdm3.service" ]]; then
    install -d "$root/etc/systemd/system"
    default="$root/etc/X11/default-display-manager"
    if [[ -s "$default" && "$(cat "$default")" != /usr/sbin/gdm3 ]]; then
        echo 'Обнаружен другой менеджер входа. Прерывание.' >&2
        exit 1
    fi
    install -d "$root/etc/X11"
    printf '/usr/sbin/gdm3\n' >"$default"
    ln -sfn /usr/lib/systemd/system/gdm3.service "$root/etc/systemd/system/display-manager.service"
fi

#!/bin/sh
# SPDX-License-Identifier: MIT
# Prepare volatile GNOME configuration after the ordinary UFS root is mounted.
# Nothing modifies /etc, /usr, home, slot metadata, or package files.
stage_desktop_runtime() {
    repair_root=$1
    repair_inputs=$2
    b=/bin/busybox
    stage=/sw-gnome10-run
    [ -x "$b" ] && [ -d "$repair_root/run" ] && [ ! -L "$repair_root/run" ] || return 1
    # In an ordinary #10 installation this profile is absent. If present, only
    # accept the generic user/profile format and preserve its search order.
    prior="$repair_root/etc/dconf/profile/user"
    if [ -e "$prior" ] || [ -L "$prior" ]; then
        [ -f "$prior" ] && [ ! -L "$prior" ] || return 1
        [ "$("$b" stat -c %s "$prior")" -le 4096 ] || return 1
        "$b" awk '
            /^[[:space:]]*($|#)/ {next}
            /^user-db:user$/ { if (++users!=1 || systemdb) exit 1; next }
            /^system-db:[a-zA-Z0-9_.-]+$/ { if (users!=1) exit 1; systemdb=1; next }
            {exit 1}
            END {if (users!=1) exit 1}
        ' "$prior" || return 1
    fi
    "$b" mkdir "$stage" || return 1
    mount -t tmpfs -o mode=0755,nosuid,nodev tmpfs "$stage" || return 1
    "$b" mkdir -m 0755 "$stage/spacewar-gnome10" || return 1
    "$b" mkdir -p "$stage/systemd/user/org.gnome.Shell@wayland.service.d" || return 1
    "$b" mkdir -p "$stage/systemd/system/spacewar-swap.service.d" || return 1
    "$b" cp "$repair_inputs/storage.conf" "$stage/systemd/system/spacewar-swap.service.d/90-protect-grow.conf" || return 1
    for prog in start-native-gnome spacewar-swap; do
        "$b" cp "$repair_inputs/$prog" "$stage/spacewar-gnome10/$prog" || return 1
        "$b" chmod 0755 "$stage/spacewar-gnome10/$prog" || return 1
    done
    "$b" cp "$repair_inputs/native-defaults" "$stage/spacewar-gnome10/native-defaults" || return 1
    "$b" cp "$repair_inputs/gnome-native.conf" \
        "$stage/systemd/user/org.gnome.Shell@wayland.service.d/90-spacewar-native.conf" || return 1
    {
        if [ -f "$prior" ]; then
            "$b" cat "$prior" || return 1
            printf '\n'
        else
            printf 'user-db:user\n'
        fi
        printf 'file-db:/run/spacewar-gnome10/native-defaults\n'
    } >"$stage/spacewar-gnome10/profile" || return 1
    "$b" chmod 0644 "$stage/spacewar-gnome10/profile" "$stage/spacewar-gnome10/native-defaults" || return 1
    # Verified exact systemd-xdg-autostart-generator escaping for the #10 .desktop
    # filename. Only our early scale mutation is masked, no native GNOME service.
    "$b" ln -s /dev/null "$stage/systemd/user/app-spacewar\x2ddisplay\x2dinit@autostart.service" || return 1
    # Commit after all paths are in place. Read-only source root never modified.
    mount -o move "$stage" "$repair_root/run" || return 1
}

#!/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail
root=$(realpath -e -- "${1:?ARM64 staging directory}")
[[ -d $root && $root != / ]] || exit 64
cd "$(dirname "$0")"
touch=../touch/spacewar-touch@spacewar.local
greeter="$root/usr/share/gnome-shell/extensions/spacewar-greeter@spacewar.local"
# One source for the screen geometry, keyboard, icons and lock-screen colours.
install -d "$greeter"
install -m644 -t "$greeter" metadata.json extension.js accounts.js geometry.js "$touch"/{logic,keys}.js
cat "$touch/stylesheet.css" stylesheet.css >"$greeter/stylesheet.css"
chmod 0644 "$greeter/stylesheet.css"
install -Dm755 add-user "$root/usr/lib/spacewar/greeter-add-user"
install -Dm644 99-spacewar-greeter "$root/usr/share/gdm/dconf/99-spacewar-greeter"

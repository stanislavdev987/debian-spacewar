#!/bin/bash
# SPDX-License-Identifier: MIT
# Spacewar wallpapers, drawn for this project, and their entry in Settings.
set -euo pipefail
root=${1:?Нужен корень rootfs}
cd "$(dirname "$0")"
install -Dm644 -t "$root/usr/share/backgrounds/spacewar" rassvet.jpg zatmenie.jpg kolco.jpg
install -Dm644 -t "$root/usr/share/gnome-background-properties" spacewar.xml

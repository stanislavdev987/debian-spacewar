#!/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail
export LC_ALL=C SOURCE_DATE_EPOCH=1797033600
dest=$(realpath -m "${1:?Нужен новый каталог пакетов}")
mkdir -p "$dest"
cd "$(dirname "$0")"
version=$(python3 -IB ci/public.py --version spacewar-workstation)
root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT
bash touch/install.sh "$root"
bash greeter/install.sh "$root"
bash backgrounds/install.sh "$root"
bash build-server/install.sh --stage "$root"
bash network/install.sh --stage "$root"
install -Dm755 spacewar-accept "$root/usr/bin/spacewar-accept"
install -Dm644 -t "$root/usr/share/glib-2.0/schemas" 99_spacewar-workstation.gschema.override
mkdir -p "$root/DEBIAN"
cat >"$root/DEBIAN/control" <<CONTROL
Package: spacewar-workstation
Version: $version
Architecture: arm64
Section: admin
Priority: optional
Maintainer: Spacewar Debian builders <root@localhost>
Depends: spacewar-desktop, spacewar-system, openssh-server, openssh-client, sudo, util-linux, iproute2, python3, systemd, accountsservice, python3-gi, gir1.2-accountsservice-1.0, gir1.2-polkit-1.0, gnome-shell (>= 48~), gnome-shell (<< 49~), $(paste -sd, packages.txt)
Recommends: spacewar-camera
Description: Desktop touch controls, build server and network tools for Spacewar
 SSH and restricted routing are configured only by explicit local action.
CONTROL
if [[ -d $root/etc ]];then (cd "$root";find etc -type f -printf '/%p\n'|sort) >"$root/DEBIAN/conffiles";fi
doc="$root/usr/share/doc/spacewar-workstation"
install -Dm644 ../LICENSE "$doc/copyright"
for s in build-server touch network greeter;do install -Dm644 "$s/README.md" "$doc/$s.md";done
install -Dm644 README.md "$doc/README.md"
install -Dm644 ACCEPTANCE.md "$doc/ACCEPTANCE.md"
test -z "$(find "$root" -name '*.pem' -o -name '*.key' -o -name '*.nmconnection' -o -name '*id_ed25519*')"
dpkg-deb --root-owner-group -Zxz -z6 -b "$root" "$dest/spacewar-workstation_${version}_arm64.deb"

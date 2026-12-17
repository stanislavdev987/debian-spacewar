#!/bin/bash
# SPDX-License-Identifier: MIT
# Rootfs assembly or explicit, local enrollment on Spacewar. No network trust.
set -euo pipefail
src=$(dirname "$(realpath "$0")")
tmp=$(mktemp -d); trap 'rm -rf -- "$tmp"' EXIT
if [[ ${1:-} == --enrol ]]; then
    [[ $# == 3 && $EUID == 0 && $(dpkg --print-architecture) == arm64 ]]
    [[ $(cat /etc/spacewar-release) == SPACEDEB13 ]]
    tr '\0' '\n' </proc/device-tree/compatible | grep -Fxq nothing,spacewar
    [[ "$src" == /usr/lib/spacewar && -x "$src/apt-guard" && -f "$2" ]]
    root=
    install -m644 "$2" "$tmp/public.asc"
    key=$tmp/public.asc
    fp=$3
else
    root=$(realpath -e "${1:?ROOTFS}")
    [[ "$root" != / && -d "$root/etc/apt" ]]
    install -Dm755 "$src/client.sh" "$root/usr/lib/spacewar/enrol-apt"
    install -Dm755 "$src/apt-guard" "$root/usr/lib/spacewar/apt-guard"
    key=$src/archive-key.asc
    pin=$src/archive-key.fingerprint
    if [[ ! -e $key && ! -e $pin ]]; then
        echo 'SPACEWAR_APT_NOT_ENROLLED: нет утверждённого открытого ключа; остаются штатные источники Debian'
        exit 0
    fi
    [[ -f $key && -f $pin && ! -L $key && ! -L $pin ]]
    fp=$(cat "$pin")
fi
[[ $fp =~ ^[0-9A-F]{40}$ ]]
[[ $(head -n1 "$key") == '-----BEGIN PGP PUBLIC KEY BLOCK-----' ]]
[[ $(grep -c '^-----BEGIN ' "$key") == 1 && $(grep -c '^-----END PGP PUBLIC KEY BLOCK-----$' "$key") == 1 ]]
gpg --no-options --no-autostart --homedir "$tmp" --batch --with-colons --show-keys "$key" > "$tmp/keys"
[[ $(awk -F: '$1=="pub"{n++;primary=1;next} $1=="fpr" && primary {print $10; primary=0} END{if(n!=1) print "invalid"}' "$tmp/keys") == "$fp" ]]
if [[ -e "$root/etc/apt/sources.list.d/spacewar.sources" ]]; then
    grep -Fxq "Signed-By: /etc/apt/keyrings/spacewar.asc $fp" "$root/etc/apt/sources.list.d/spacewar.sources"
fi
install -Dm644 "$key" "$root/etc/apt/keyrings/spacewar.asc"
install -d "$root/etc/apt/"{sources.list.d,preferences.d,apt.conf.d}
cat > "$root/etc/apt/sources.list.d/spacewar.sources" <<SOURCES
Types: deb
URIs: https://stanislavdev987.github.io/debian-spacewar/apt
Suites: trixie-spacewar
Components: main
Architectures: arm64
Signed-By: /etc/apt/keyrings/spacewar.asc $fp
Check-Date: yes
Check-Valid-Until: yes
Valid-Until-Max: 1814400
By-Hash: force
SOURCES
cat > "$root/etc/apt/preferences.d/spacewar" <<'PINS'
Package: spacewar-* linux-image-spacewar linux-image-spacewar-* linux-dtb-spacewar linux-dtb-spacewar-*
Pin: origin "stanislavdev987.github.io"
Pin-Priority: 500

Package: *
Pin: origin "stanislavdev987.github.io"
Pin-Priority: -1
PINS
cat > "$root/etc/apt/apt.conf.d/94spacewar" <<'HOOKS'
APT::Update::Post-Invoke-Success { "/usr/lib/spacewar/apt-guard record"; };
DPkg::Pre-Install-Pkgs { "/usr/lib/spacewar/apt-guard install"; };
HOOKS
echo "SPACEWAR_APT_KEY: $fp"

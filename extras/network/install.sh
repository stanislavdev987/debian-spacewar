#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
cd "$(dirname "$(realpath "$0")")"
if [[ ${1:-} == --stage && $# == 2 ]]; then
    root=$(realpath -e -- "$2")
    [[ -d "$root" && "$root" != / ]] || exit 2
elif [[ $# == 0 ]]; then
    [[ $EUID -eq 0 && $(uname -m) == aarch64 && -e /sys/firmware/devicetree/base/compatible ]] || exit 2
    tr '\0' '\n' </sys/firmware/devicetree/base/compatible | grep -Fxq 'nothing,spacewar' || exit 2
    root=''
    mapfile -t packages < packages.txt
    apt-get update
    apt-get install --no-install-recommends "${packages[@]}"
else
    echo "Используйте без аргументов на A063 либо --stage КАТАЛОГ" >&2
    exit 2
fi
install -Dm0755 spacewar-network "$root/usr/bin/spacewar-network"
for unit in spacewar-vpn-{guard,reconnect}.service; do
    install -Dm0644 "$unit" "$root/usr/lib/systemd/system/$unit"
done
install -Dm0644 README.md "$root/usr/share/doc/spacewar-network/README.md"
if [[ -z "$root" ]]; then systemctl daemon-reload; fi

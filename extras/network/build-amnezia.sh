#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Опциональная сборка утилит для разрешённых подключений; без запуска VPN.
set -euo pipefail
out=$(realpath -m "${1:?Нужен новый каталог результата}")
[[ $EUID -ne 0 && ! -e "$out" ]] || { echo 'Собирать без sudo, в новый каталог' >&2; exit 1; }
goexe=${GOEXE:-go}
[[ $goexe != */* ]] || goexe=$(realpath -e "$goexe")
export GOTOOLCHAIN=local GOOS=linux GOARCH=arm64 CGO_ENABLED=0
"$goexe" version |grep -Eq 'go1\.(2[5-9]|[3-9][0-9])\.' || { echo 'Нужен Go 1.25 или новее' >&2; exit 1; }
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
fetch() {
    git clone --quiet --depth=1 --branch "$2" "https://github.com/amnezia-vpn/$1" "$1"
    test "$(git -C "$1" rev-parse HEAD)" = "$3"
}
fetch amneziawg-go v3.1.20261116 08fe3d33bbb116be09a6183d02609311b8b0c9e8
fetch amneziawg-tools v3.1.20260812 ee0f0a9aa34ff0a0da4b3433b9512781cfe02843
(cd amneziawg-go; "$goexe" build -mod=readonly -trimpath -buildvcs=false -o ../amneziawg-go.bin .; "$goexe" mod verify)
if [[ $(uname -m) != aarch64 ]]; then export CC=${CC:-aarch64-linux-gnu-gcc}; fi
make -C amneziawg-tools/src -j2 wg
for f in amneziawg-go.bin amneziawg-tools/src/wg; do
    LC_ALL=C readelf -h "$f"|grep -q 'Machine:.*AArch64'
done
mkdir -p "$out"
install -m0755 amneziawg-go.bin "$out/amneziawg-go"
install -m0755 amneziawg-tools/src/wg "$out/awg"
install -m0755 amneziawg-tools/src/wg-quick/linux.bash "$out/awg-quick"
(cd "$out"; sha256sum awg awg-quick amneziawg-go > SHA256SUMS)

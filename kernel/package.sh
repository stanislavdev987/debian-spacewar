#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
export LC_ALL=C SOURCE_DATE_EPOCH=1797033600
p=$(dirname "$(realpath "$0")")
source "$p/source.lock"
src=$(realpath "${1:?bash kernel/package.sh OUT OUT_DEBS}")
dest=$(realpath -m "${2:?bash kernel/package.sh OUT OUT_DEBS}")
mkdir -p "$dest"
(cd "$src"; sha256sum --quiet -c MANIFEST.sha256)
bash "$p/check-config" "$src/kernel.config"
v=$(cat "$src/kernel.release")
[[ "$v" =~ ^[0-9]+\.[0-9]+\.[0-9]+-spacewar[0-9]+$ ]]
version=${v/-spacewar/+spacewar}-2
temp=$(mktemp -d)
trap 'rm -rf -- "$temp"' EXIT
for kind in dtb image; do
    pkg=linux-$kind-spacewar-$v
    root="$temp/$pkg"
    doc="$root/usr/share/doc/$pkg"
    mkdir -p "$doc" "$root/DEBIAN"
    if [[ $kind = dtb ]]; then
        install -D -m 0644 "$src/spacewar.dtb" "$root/boot/dtbs/$v/qcom/sm7325-nothing-spacewar.dtb"
        install -m 0644 "$src/spacewar.dts" "$doc/sm7325-nothing-spacewar.dts"
        dep=""
    else
        install -D -m 0644 "$src/Image.gz" "$root/boot/vmlinuz-$v"
        install -m 0644 "$src/kernel.config" "$root/boot/config-$v"
        mkdir -p "$root/usr/lib/modules"
        cp -a "$src/modules/lib/modules/$v" "$root/usr/lib/modules/"
        dep="Depends: kmod, linux-dtb-spacewar-$v (= $version)"
    fi
    {
        echo "Package: $pkg"
        echo "Version: $version"
        echo 'Section: kernel'
        echo 'Priority: optional'
        echo 'Architecture: arm64'
        echo 'Maintainer: Spacewar Debian builders <root@localhost>'
        if [[ -n $dep ]]; then echo "$dep"; fi
        echo "Description: Spacewar $kind for $v (no automatic flashing)"
        echo ' Only for Nothing Phone (1) A063. A separate boot image is required.'
    } > "$root/DEBIAN/control"
    {
        echo "Source: $KERNEL_URL $KERNEL_ID"
        echo "Patches: $PATCH_URL $PATCH_ID"
        echo "Copyright: Linux contributors; see individual files for copyright and dual licences."
        echo "Distribution: GPL version 2; device-tree source includes BSD-3-Clause contributions."
        echo "The original copyright of each author is retained. Read the corresponding source for details."
        cat "$p/LICENSE"
    } > "$doc/copyright"
    [[ -z $(find "$root" -name '*.pem' -o -type l) ]]
    dpkg-deb --root-owner-group -Zxz -z4 --build "$root" "$dest/${pkg}_${version}_arm64.deb"
done

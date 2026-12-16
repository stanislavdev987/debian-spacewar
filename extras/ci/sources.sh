#!/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail
export LC_ALL=C
here=$(dirname "$(realpath "$0")")
mkdir -p "${1:?boot/sources.sh DEST}"
cd "$1"
cp "$here/busybox-sources.sha256" .
while read -r sha name;do
    pkg=${name%%_*}
    if [[ ! -f $name ]] || ! echo "$sha  $name" | sha256sum --status -c -;then
        for mirror in https://deb.debian.org/debian https://snapshot.debian.org/archive/debian/20261124T000000Z https://snapshot.debian.org/archive/debian/20261001T000000Z;do
            if curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 "$mirror/pool/main/${pkg:0:1}/$pkg/$name" -o "$name.part" && echo "$sha  $name.part" | sha256sum --status -c -;then
                mv "$name.part" "$name";break
            fi
        done
    fi
done <busybox-sources.sha256
sha256sum -c busybox-sources.sha256

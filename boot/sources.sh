#!/bin/bash
# SPDX-License-Identifier: MIT
# Из подписанного Debian 13.8 main/source/Sources.xz:
# b449439c113900c8607c1005f7a1ec0704d0f3b7376ba312b2150c79e4e4e06c
# Только для busybox-static 1:1.37.0-6+b9 arm64 (Built-Using glibc 2.41-12+deb13u4).
set -euo pipefail
export LC_ALL=C
here=$(dirname "$(realpath "$0")")
mkdir -p "${1:?boot/sources.sh DEST}"
cd "$1"
cp "$here/busybox-sources.sha256" .
while read -r sha name;do
    pkg=${name%%_*}
    if [[ ! -f $name ]] || ! echo "$sha  $name" | sha256sum --status -c -;then
        curl --retry 3 --fail --show-error --location --silent "https://deb.debian.org/debian/pool/main/${pkg:0:1}/$pkg/$name" -o "$name.part"
        echo "$sha  $name.part" | sha256sum -c -
        mv "$name.part" "$name"
    fi
done <busybox-sources.sha256
sha256sum -c busybox-sources.sha256

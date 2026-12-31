#!/bin/bash
# SPDX-License-Identifier: MIT
# GitHub Actions, arm64 Debian 13 container only.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $(dpkg --print-architecture) == arm64 ]]
here=$(dirname "$(realpath "$0")")
cd /tmp
bash "$here/prepare.sh" camera-src
cd camera-src
prefix=/usr/lib/spacewar-camera
meson setup build libcamera --prefix="$prefix" --libdir=lib --sysconfdir=/etc \
    --buildtype=release --wrap-mode=nodownload -Dauto_features=disabled \
    -Dpipelines=simple -Dipas=softisp -Dsoftisp-gpu=enabled -Dudev=enabled \
    -Dcam=enabled -Dcam-jpeg=enabled -Dtest=true
ninja -C build -j4
meson test -C build --no-rebuild --print-errorlogs af histogram interpolator fixedpoint pwl quantized
# The test configuration implicitly includes VIMC. Ship only Simple and SoftISP.
meson configure build -Dtest=false
ninja -C build -j4
meson install -C build --no-rebuild --strip
export PKG_CONFIG_PATH="$prefix/lib/pkgconfig"
export LD_LIBRARY_PATH="$prefix/lib"
meson setup pw-build pipewire --wrap-mode=nodownload --buildtype=release \
    -Dauto_features=disabled -Dspa-plugins=enabled -Dlibcamera=enabled -Dcpp_std=c++20 \
    -Dsession-managers=[] -Ddbus=disabled -Dflatpak=disabled -Dsystemd-user-service=disabled \
    -Dtests=disabled -Dexamples=disabled -Dpipewire-jack=disabled -Dpipewire-v4l2=disabled
plugin=spa/plugins/libcamera/libspa-libcamera.so
ninja -C pw-build -j4 "$plugin"
ldd -r "pw-build/$plugin" | tee linked.txt
grep -F "libcamera.so.0.8 => $prefix/lib/" linked.txt
if grep -E 'not found|undefined symbol|libcamera[^ ]*\.so\.0\.4' linked.txt; then exit 1; fi
"$prefix/bin/cam" -l

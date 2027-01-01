#!/bin/bash
# SPDX-License-Identifier: MIT
# Fetch only public sources. Never use device tuning as a build input.
set -euo pipefail
here=$(dirname "$(realpath "$0")")
mkdir "${1:?new source directory}"
cd "$1"
lib=5efdc682e5b54f7b9f793b1fbf99884d522fd9f9
marathon=946acc040846e3d288d741048db2b2514dd6bd32
curl -fsSL --retry 4 "https://codeload.github.com/libcamera-org/libcamera/tar.gz/$lib" -o libcamera.tar.gz
curl -fsSL --retry 4 https://deb.debian.org/debian/pool/main/p/pipewire/pipewire_1.4.2.orig.tar.bz2 -o pipewire.tar.bz2
sha256sum -c <<'END'
94636f6bda8295e2119b5af0ec5cb69e134d2821990e1491ba595af58e2560dc  libcamera.tar.gz
aa9098001e1bc2f7742140727e19bcd57812b686840923afda2be6c227b88bf0  pipewire.tar.bz2
END
mkdir marathon libcamera pipewire
tar -C libcamera --strip-components=1 -xf libcamera.tar.gz
tar -C pipewire --strip-components=1 -xf pipewire.tar.bz2
(
    cd marathon
    awk '{print $2}' "$here/marathon.sha256" | xargs -P4 -I% curl -fsSL --retry 4 \
      "https://raw.githubusercontent.com/patrickjquinn/Marathon-Shell/$marathon/packaging/packages/libcamera/%" -o '%'
    sha256sum --quiet -c "$here/marathon.sha256"
)
for p in marathon/*.patch "$here/sensors.patch" "$here/config.patch" "$here/focus.patch" "$here/gpu.patch" "$here/cpu.patch" "$here/lowlight.patch" "$here/stability.patch" "$here/exposure.patch" "$here/startup.patch" "$here/routing.patch" "$here/queued.patch" "$here/timing.patch"; do
    patch --batch --forward --fuzz=0 -p1 -d libcamera < "$p"
done
install -m644 "$here/spacewar_raw10.frag" libcamera/src/libcamera/shaders/
patch --batch --forward --fuzz=0 -p1 -d pipewire < "$here/pipewire.patch"
echo '0.8.0+spacewar.5efdc682' > libcamera/.tarball-version

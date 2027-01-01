#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Run in the disposable build container after camera/build.sh.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $(dpkg --print-architecture) == arm64 ]]
here=$(dirname "$(realpath "$0")")
cd /tmp/camera-src
prefix=/usr/lib/spacewar-camera
root=$PWD/package
dst=$root$prefix
lib=$dst/lib
doc=$root/usr/share/doc/spacewar-camera
mkdir -p "$root"/{DEBIAN,usr/bin} "$lib" "$doc"
cp -a "$prefix"/{bin,libexec,share} "$dst/"
cp -a "$prefix/lib"/{libcamera*.so.0.8*,libcamera} "$lib/"
spa=$dst/spa-0.2/libcamera/libspa-libcamera.so
install -Dm755 pw-build/spa/plugins/libcamera/libspa-libcamera.so "$spa"
strip --strip-unneeded "$spa"
ipa=$lib/libcamera/ipa/ipa_softisp.so
# Make the SPA, cam and IPA worker self-contained, without changing ld.so.conf.
for file in "$spa" "$ipa" "$dst/bin/cam" "$dst/libexec/libcamera/softisp_ipa_proxy" "$lib/libcamera.so.0.8.0"; do
    patchelf --set-rpath "$prefix/lib" "$file"
done
# IPA is signed over its final bytes. The one-off private key stays in /tmp.
key=build/src/ipa-priv-key.pem
libcamera/src/ipa/ipa-sign.sh "$key" "$ipa" "$ipa.sign"
openssl pkey -in "$key" -pubout -out pub.pem
openssl dgst -sha256 -verify pub.pem -signature "$ipa.sign" "$ipa"
install -m755 "$here/spacewar-camera" "$root/usr/bin/"
install -m755 "$here/system/postrm" "$root/DEBIAN/postrm"
ln -s ../lib/spacewar-camera/bin/cam "$root/usr/bin/spacewar-cam"
for name in wireplumber pipewire; do
    install -Dm644 "$here/system/60-spacewar-camera.conf" \
      "$root/usr/lib/systemd/user/$name.service.d/60-spacewar-camera.conf"
done
install -Dm644 "$here/system/61-spacewar-cameras.conf" "$root/usr/share/wireplumber/wireplumber.conf.d/61-spacewar-cameras.conf"
system=$root/usr/lib/systemd/system
install -Dm644 "$here/system/spacewar-camera.service" "$system/spacewar-camera.service"
mkdir -p "$system/multi-user.target.wants"
ln -s ../spacewar-camera.service "$system/multi-user.target.wants/"
cp -a libcamera/LICENSES "$doc/"
cp pipewire/COPYING "$doc/pipewire-COPYING"
cp pipewire/LICENSE "$doc/pipewire-LICENSE"
cp "$here"/{README.md,marathon.sha256} "$doc/"
cat > "$doc/copyright" <<'END'
libcamera, libipa and cam: see LICENSES (LGPL-2.1-or-later, GPL-2.0-or-later).
Sources and copyright notices accompany the binary in the source archive.
Autofocus and SoftISP patches from Marathon Shell by Milan Zamazal,
Han-Lin Chen and Patrick Quinn, under the respective upstream file licences.
SPA plugin: PipeWire 1.4.2 (MIT, see pipewire-COPYING and pipewire-LICENSE).
Spacewar calibration and packaging: GPL-2.0-only, see spacewar-LICENSE. Other scripts as marked.
END
cp /project-LICENSE "$doc/spacewar-LICENSE"
version=${SPACEWAR_CAMERA_VERSION:?}
[[ $version == "0.8.0+spacewar.${GITHUB_RUN_ID:?}" ]]
cat > "$root/DEBIAN/control" <<END
Package: spacewar-camera
Version: $version
Architecture: arm64
Maintainer: Spacewar Debian builders <root@localhost>
Depends: libc6 (>= 2.38), libstdc++6 (>= 14), libgcc-s1, libegl1, libgles2, libssl3t64, libudev1, libyaml-0-2, libjpeg62-turbo, libevent-2.1-7t64, libevent-pthreads-2.1-7t64, python3, pipewire, wireplumber, libspa-0.2-modules (>= 1.4), libspa-0.2-modules (<< 1.5)
Recommends: gnome-snapshot, libegl-mesa0, libgl1-mesa-dri
Description: Isolated Spacewar camera stack for Nothing Phone (1)
 Private libcamera Simple pipeline, SoftISP, PipeWire SPA plugin and local
 A063 calibration reader. No vendor files or per-device data are included.
END
test ! -e "$lib/libcamera/ipa/ipa_vimc.so"
if find "$root" \( -name '*.pem' -o -name '*.bin' -o -name '*.key' \) | grep .; then exit 1; fi
# Include exactly the fetched, patched trees, build recipe and patch authorship.
mkdir sources
cp -a /src sources/camera
cp /project-LICENSE sources/LICENSE
mv libcamera pipewire marathon sources/
tar -czf "/out/spacewar-camera_${version}.orig.tar.gz" sources
source_sha=$(sha256sum "/out/spacewar-camera_${version}.orig.tar.gz")
printf 'X-Spacewar-Camera-Source-SHA256: %s\n' "${source_sha%% *}" >> "$root/DEBIAN/control"
dpkg-deb --root-owner-group -b "$root" "/out/spacewar-camera_${version}_arm64.deb"
(cd /out; sha256sum *.deb *.tar.gz > SHA256SUMS)

#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Run in a second clean Debian container without build paths or LD_LIBRARY_PATH.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $(dpkg --print-architecture) == arm64 ]]
cd /out
sha256sum --quiet -c SHA256SUMS
apt-get update
apt-get install -y --no-install-recommends libspa-0.2-libcamera libcamera-ipa libcamera-tools pipewire-bin
stock=/usr/lib/aarch64-linux-gnu/spa-0.2/libcamera/libspa-libcamera.so
sha256sum "$stock" /usr/bin/cam >/tmp/original
dpkg-deb -R ./*.deb /tmp/older
sed -i 's/^Version:.*/Version: 0.8.0+spacewar.0/' /tmp/older/DEBIAN/control
dpkg-deb --root-owner-group -b /tmp/older /tmp/older.deb
apt-get install -y --no-install-recommends /tmp/older.deb
spacewar-cam --version
apt-get install -y --no-install-recommends ./*.deb
test "$(dpkg-query -W -f='${Version}' spacewar-camera)" = "$(dpkg-deb -f ./*.deb Version)"
sha256sum --quiet -c /tmp/original
spacewar-cam --version | grep -F '0.8.0+spacewar'
spacewar-cam -l
spacewar-camera --help
spacewar-camera status
cam -l
prefix=/usr/lib/spacewar-camera
for f in "$prefix"/{bin/cam,libexec/libcamera/softisp_ipa_proxy,lib/libcamera/ipa/ipa_softisp.so,spa-0.2/libcamera/libspa-libcamera.so}; do
    ldd -r "$f" > /tmp/links
    cat /tmp/links
    grep -F "libcamera.so.0.8 => $prefix/lib/" /tmp/links
    if grep -E 'not found|undefined symbol|libcamera[^ ]*\.so\.0\.4' /tmp/links; then exit 1; fi
done
conf=/usr/lib/systemd/user/wireplumber.service.d/60-spacewar-camera.conf
test -e /usr/lib/systemd/system/multi-user.target.wants/spacewar-camera.service
test -e "$conf"
test -e /usr/share/wireplumber/wireplumber.conf.d/61-spacewar-cameras.conf
test ! -e /var/lib/spacewar-camera/tuning.json
grep -aFq "/etc/libcamera/ipa:/run/spacewar-camera/ipa:$prefix/share/libcamera/ipa" "$prefix/lib/libcamera.so.0.8"
python3 -B /src/test-pipewire.py spacewar
mkdir -p /var/lib/spacewar-camera /run/spacewar-camera/ipa/softisp
echo '{}' >/var/lib/spacewar-camera/tuning.json
touch /run/spacewar-camera/ipa/softisp/{imx471,imx766,s5kjn1,local}.yaml
apt-get remove -y spacewar-camera
test -e /var/lib/spacewar-camera/tuning.json
test ! -e /run/spacewar-camera/ipa/softisp/imx766.yaml
apt-get purge -y spacewar-camera
test ! -e /var/lib/spacewar-camera/tuning.json
test -e /run/spacewar-camera/ipa/softisp/local.yaml
test ! -e "$conf"
test ! -e "$prefix"
test ! -e /usr/bin/spacewar-camera
sha256sum --quiet -c /tmp/original
cam -l
python3 -B /src/test-pipewire.py stock
echo SPACEWAR_CAMERA_ROLLBACK_OK

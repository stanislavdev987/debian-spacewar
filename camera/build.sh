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
python3 -B -c 'import runpy,sys; runpy.run_path(sys.argv[1])["fixture"]("/tmp/fixture")' "$here/test-calibration.py"
install -m644 "$here/test-isp.cpp" libcamera/test/ipa/libipa/spacewar.cpp
install -m644 "$here/test-cpu.cpp" libcamera/test/ipa/libipa/spacewar-cpu.cpp
install -m644 "$here/test-gpu.cpp" libcamera/test/ipa/libipa/spacewar-gpu.cpp
cat >> libcamera/test/ipa/libipa/meson.build <<'END'

cpu_test = executable('spacewar-cpu', 'spacewar-cpu.cpp',
                      dependencies : libcamera_private,
                      include_directories : test_includes_internal)
test('spacewar-cpu', cpu_test, suite : 'ipa')

gpu_test = executable('spacewar-gpu', 'spacewar-gpu.cpp',
                      dependencies : [libcamera_private, libegl, libglesv2],
                      include_directories : test_includes_internal)
test('spacewar-gpu', gpu_test, suite : 'ipa', env : ['LIBGL_ALWAYS_SOFTWARE=1'])
END
sed -i "/^libipa_test = \[/a\    {'name': 'spacewar', 'sources': ['spacewar.cpp']}," libcamera/test/ipa/libipa/meson.build
meson setup build libcamera --prefix="$prefix" --libdir=lib --sysconfdir=/etc \
    --buildtype=release --wrap-mode=nodownload -Dauto_features=disabled \
    -Dpipelines=simple -Dipas=softisp -Dsoftisp-gpu=enabled -Dudev=enabled \
    -Dcam=enabled -Dcam-jpeg=enabled -Dtest=true
ninja -C build -j4
meson test -C build --no-rebuild --print-errorlogs spacewar spacewar-cpu spacewar-gpu af histogram interpolator fixedpoint pwl quantized
grep -F 'max step EV=' build/meson-logs/testlog.txt || :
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
# Compile the same control enumeration used by the SPA into a device-free test.
sed -n '/^static struct {$/,/^struct val {$/ { /^struct val {$/!p; }' \
    pipewire/spa/plugins/libcamera/libcamera-utils.cpp >camera-controls.inc
sed -n '/^#define BUFFER_FLAG_OUTSTANDING/,/^};$/p' \
    pipewire/spa/plugins/libcamera/libcamera-source.cpp >camera-buffer.inc
sed -n '/^static int spa_libcamera_clear_buffers(/,/^}$/p' \
    pipewire/spa/plugins/libcamera/libcamera-utils.cpp >camera-clear.inc
g++ -std=gnu++20 -I. -Ipipewire/spa/include "$here/test-pipewire-controls.cpp" \
    $(pkg-config --cflags --libs libcamera) -o test-pipewire-controls
./test-pipewire-controls
ldd -r "pw-build/$plugin" | tee linked.txt
grep -F "libcamera.so.0.8 => $prefix/lib/" linked.txt
if grep -E 'not found|undefined symbol|libcamera[^ ]*\.so\.0\.4' linked.txt; then exit 1; fi
"$prefix/bin/cam" -l

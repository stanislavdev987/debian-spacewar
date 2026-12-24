#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
export LC_ALL=C
p=$(dirname "$(realpath "$0")")
source "$p/source.lock"
out=$(realpath -m "${1:?bash kernel/build.sh OUT}")
mkdir -p "$out"
[[ -z $(ls -A "$out") ]] || { echo "Требуется пустой каталог вывода" >&2; exit 1; }
work=$(mktemp -d "${TMPDIR:-/tmp}/spacewar-linux.XXXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
export ARCH=arm64 KBUILD_BUILD_TIMESTAMP='2026-12-12 00:00:00 UTC' KBUILD_BUILD_VERSION=1 KBUILD_BUILD_USER=debian KBUILD_BUILD_HOST=spacewar LOCALVERSION=""
if [[ $(uname -m) != aarch64 ]]; then export CROSS_COMPILE=${CROSS_COMPILE:-aarch64-linux-gnu-}; fi
unset LDFLAGS CFLAGS CXXFLAGS CPPFLAGS
if [[ ${USE_CCACHE:-0} == 1 ]]; then
    command -v ccache > /dev/null
    export CCACHE_BASEDIR="$work"
    export CCACHE_NOHASHDIR=true
fi
git -C "$work" init -q
git -C "$work" remote add origin "$KERNEL_URL"
git -C "$work" fetch --no-tags --depth=1 origin "refs/tags/$KERNEL_TAG"
test "$(git -C "$work" rev-parse 'FETCH_HEAD^{}')" = "$KERNEL_ID"
cd "$work"
git checkout -q --detach FETCH_HEAD
bash "$p/apply"
python3 -B "$p/../desktop/test-drivers.py" "$work"
python3 -B "$p/../tests/test-usb-host-lines.py" "$work"
python3 -B "$p/../tests/test-gpu-gmu-irq.py" "$work"
bash "$p/configure"
bash "$p/check-config"
python3 -B "$p/../tests/check-power-parity.py" "$work"
flags=(-j"${JOBS:-$(nproc)}" ARCH=arm64)
if [[ ${USE_CCACHE:-0} == 1 ]]; then flags+=("CC=ccache ${CROSS_COMPILE:-}gcc"); fi
make "${flags[@]}" qcom/sm7325-nothing-spacewar.dtb
make "${flags[@]}" Image.gz modules
bash "$p/assemble" "$out"
# По желанию положить полное соответствующее дерево к бинарному релизу.
if [[ ${SOURCE_TAR:-0} == 1 ]]; then
    git archive --prefix=linux/ --format=tar HEAD -- . ":(exclude)drivers/input/touchscreen/focaltech_touch/include/firmware/FT3680_WXN_M146_V27_D01_20220706_app.i" | gzip -n -1 > "$out/linux-$KERNEL_ID.tar.gz"
    (cd "$out"; sha256sum "linux-$KERNEL_ID.tar.gz" >> MANIFEST.sha256)
fi
python3 "$p/verify.py" "$out"

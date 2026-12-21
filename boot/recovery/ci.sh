#!/bin/bash
# SPDX-License-Identifier: MIT
# Build from the frozen #10 release with a disposable UUID. Never upload a user's image.
set -euo pipefail
src=$(realpath "$(dirname "$0")")
out=$(realpath "$1")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
abi=7.2.9-spacewar49972059687
gh release download apt-49975607627 -R "$GITHUB_REPOSITORY" -p "spacewar-boot-$abi*" -p "linux-image-spacewar-$abi*"
curl -fsSL --retry 3 https://deb.debian.org/debian/pool/main/e/e2fsprogs/e2fsck-static_1.47.2-3+b12_arm64.deb -o checker.deb
sha256sum --strict -c - <<SUMS
7a86743f7ef6ee27d58dd61a3a8f02aa8c20cf90a9ff12766fdf94cc75f8920d  linux-image-spacewar-${abi}_${abi/-/+}-2_arm64.deb
9aec369bb2dbaede57c3d1e4132823750e5d3d497edf2624009bd7f56b935b81  spacewar-boot-${abi}_${abi/-/+}-2_arm64.deb
a3c7aaac77ecd6f8521bdff1c4b9ac27cde3179801c38adf3c7ae317d09a6ef8  checker.deb
SUMS
for pkg in *.deb; do dpkg-deb -x "$pkg" .; done
boot="usr/lib/spacewar/boot/$abi/boot.img"
python3 -B - "$src" "$boot" <<'PY'
import struct,sys
from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[1]).parent))
from test_boot import entries
image=Path(sys.argv[2]).read_bytes()
k,r=struct.unpack_from('<I4xI',image,8)
off=4096+((k+4095)&~4095)
Path('busybox').write_bytes(entries(image[off:off+r])['bin/busybox'])
PY
cc -Os -static -s -Wall -Werror -DAUTO_FSCK "$src/menu.c" -o menu
SPACEWAR_ROOT_UUID_HEX=00000000000000000000000000000000 python3 -B "$src/build.py" --auto "$boot" \
    "usr/lib/modules/$abi/kernel/drivers" busybox usr/sbin/e2fsck.static menu
python3 -B "$src/test.py" np1-r3.img
# Exercise the actual static checker on a disposable file, including metadata_csum.
truncate -s 32M scratch.ext4
mkfs.ext4 -q -F -b 4096 -O metadata_csum -L SPACEDEB13 scratch.ext4
debugfs -w -R 'set_bg 0 block_bitmap_csum_lo 0' scratch.ext4
debugfs -w -R 'set_bg 0 block_bitmap_csum_hi 0' scratch.ext4
check() {
    local rc=0
    LC_ALL=C usr/sbin/e2fsck.static "$1" -E nodiscard scratch.ext4 >check.log 2>&1 || rc=$?
    cat check.log
    test "$rc" = "$2"
}
check -fn 4
grep -Fq 'block bitmap does not match checksum' check.log
check -fp 1
check -fn 0
mv np1-r3.img "$out/r3-template.bin"

#!/usr/bin/env bash
# Verification on a disposable public runner. Not an installer; no device I/O.
set -euo pipefail
umask 077
export LC_ALL=C
[[ $(id -u) -ne 0 && $(uname -m) == aarch64 ]]
repo=$PWD
echo "NATIVE_ARM64_UNPRIVILEGED uid=$(id -u) host=$(uname -m)"
[[ $HOME == /data/data/* && $PREFIX == /data/data/* ]]
w=$(mktemp -d "$HOME/restore10-qa.XXXXXX")
printf 'QA only, no firmware or private artifacts uploaded.\n'
cd "$w"
export SPACEWAR_BUILD_ID=49972059687
mkdir -m 700 owner debs
mv "$ARTIFACT_INPUT" release
(
    cd release
    sha256sum --strict --quiet -c SHA256SUMS
    sha256sum --strict --quiet -c SHA256SUMS.boot
    echo '6296dcf65266da4c92c515d1e76cf4890355554b7febca6427a286cf8558225a  boot.img' | sha256sum --strict -c -
    grep -Fx 'Профиль: full' SOURCE.txt
    grep -Fx '36afe6ac251c63561066d7a2ae1b38fe3d273a94' SOURCE.txt
    grep -E '^[0-9a-f]{64}  rootfs\.img\.zst\.[0-9]{2}$' SHA256SUMS > ../parts.sha256
)
tar --no-same-owner -xzf release/port.tar.gz debian-spacewar/kernel/source.lock debian-spacewar/extras/network/network.config debian-spacewar/extras/ci/public.py debian-spacewar/extras/personal/prepare.py debian-spacewar/extras/slot-confirm/validate-integration.py debian-spacewar/packaging/apt/archive-key.asc debian-spacewar/packaging/apt/apt-guard debian-spacewar/hw/prepare-private.py debian-spacewar/hw/local-firmware.py debian-spacewar/hw/firmware-tree.lock debian-spacewar/hw/firmware-debian.lock
src=$w/debian-spacewar
test "$(git hash-object "$src/hw/prepare-private.py")" = e94be0445ffd0e851287a19435a6b5e594544d19
cp -- "$repo/hw/prepare-private.py" "$src/hw/prepare-private.py"
echo "FIXED_CORE_BLOB $(git hash-object "$src/hw/prepare-private.py")"
debugfs -V
e2fsck -V
python3 -IB "$src/extras/personal/prepare.py" probe --work "$w"
fetch() { curl --proto '=https' --proto-redir '=https' -fL --retry 2 -sS -o "$2" "$1"; }
rev=cc01a8900344afb8a8e254f7bb607d1b4affeb3c
fetch "https://codeload.github.com/mainlining/firmware-nothing-spacewar/tar.gz/$rev" fw.tar.gz
echo '3cc55c66647ffce3fcd532029f1b684b23cb90f2d243f88941576496c1a1a003  fw.tar.gz' | sha256sum --strict -c -
tar --no-same-owner --strip-components=1 -C owner -xzf fw.tar.gz
for name in firmware-atheros firmware-qcom-soc; do
    f="$(printf '%s_20250410-2_all.deb' "$name")"
    fetch "https://deb.debian.org/debian/pool/non-free-firmware/f/firmware-nonfree/$f" "debs/$f"
done
sha256sum --strict -c - <<'HASH'
8387a45e9307052858185620ab30efebbf9660b072d6c8309673bf112e291f35  debs/firmware-atheros_20250410-2_all.deb
793d3b514e6d79644a2fa8ce97abc82570b8db3d17c2f723708841c9affb151f  debs/firmware-qcom-soc_20250410-2_all.deb
HASH
python3 -IB "$repo/extras/personal/verify-honor-10-image.py"
e2fsck -fn private/rootfs.img
python3 -IB "$src/extras/slot-confirm/validate-integration.py" release/spacewar-bootctrl_0.2.2-3+ci49972059687_arm64.deb --image private/rootfs.img
sha256sum --strict --quiet -c <(sed 's|  |  release/|' release/SHA256SUMS)
printf 'SPACEWAR_10_PERSONAL_NATIVE_ARM64_OK no_root no_mount no_device Linux_ARM64_glibc e2fsprogs_1.47.4\n'

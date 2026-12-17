#!/bin/bash
set -euo pipefail
umask 077
export LC_ALL=C
q="$PWD/packaging/cumulative"
[[ ${GITHUB_REPOSITORY:-} == stanislavdev987/debian-spacewar &&
    ${GITHUB_REF:-} == refs/heads/qa/cumulative-native-12 &&
    $(uname -m) == aarch64 && $EUID != 0 &&
    ! -v GH_TOKEN && ! -v GITHUB_TOKEN && ! -v APT_SIGNING_SUBKEY_B64 ]]
case "$1" in 9|11) ;; *) exit 64;; esac
[[ "${SW_QA_SQV_DIR:-}" =~ ^/tmp/sw-cumulative-sqv\.[a-zA-Z0-9]+$ && -x "$SW_QA_SQV_DIR/bin/sqv" ]] || { echo "Pinned public verifier directory cannot be traversed by QA runner" >&2; exit 1; }
export PATH="$SW_QA_SQV_DIR/bin:$PATH"
sudo apt-get -qq update
sudo apt-get -yq --no-install-recommends install build-essential e2fsprogs util-linux zstd sqv
d=$(mktemp -d /tmp/sw-cumulative-arm64.XXXXXXXX)
trap 'sudo umount "$d/old" 2>/dev/null || :; sudo rm -rf -- "$d"' EXIT
mkdir "$d"/{old,signed}
base=https://github.com/stanislavdev987/debian-spacewar/releases/download/apt-50097000800
for file in apt-state.tar apt-state.tar.asc archive-key.asc SHA256SUMS SHA256SUMS.asc; do
  curl --proto '=https' --proto-redir '=https' -fLsS --retry 2 --max-time 120 --max-filesize 69724160     "$base/$file" -o "$d/signed/$file"
done
python3 -IB "$q/test-official-plan.py" "$d/signed"
python3 -IB "$q/test_generation.py"
unshare -Ur -m env SPACEWAR_DISPOSABLE_NAMESPACE=yes python3 -IB "$q/test_mount_generation.py"
cc -O2 -Wall -Wextra -Wconversion -Werror -o "$d/jail-build" "$q/dpkg_jail.c"
sudo install -o root -g root -m 0755 "$d/jail-build" "$d/jail"
(
 cd input-image
 grep -E '^[0-9a-f]{64}  rootfs\.img\.zst\.[0-9]{2}$' SHA256SUMS | sha256sum --strict -c -
 shopt -s nullglob;parts=(rootfs.img.zst.[0-9][0-9])
 [[ ${#parts[@]} -gt 0 ]]
 cat -- "${parts[@]}" | zstd -qdc | dd of="$d/working.raw" iflag=fullblock bs=4M count=2049 conv=sparse status=none
 [[ $(stat -c %s "$d/working.raw") == 8589934592 ]]
 read -r sha n < SHA256SUMS.raw
 printf '%s  %s\n' "$sha" "$d/working.raw" | sha256sum --strict -c -
)
# Only a disposable ordinary RAW; no format/resize on user storage or original artifacts.
[[ -f "$d/working.raw" && ! -L "$d/working.raw" && $(stat -c %h "$d/working.raw") == 1 ]]
truncate -s 20G "$d/working.raw"
e2fsck -fy "$d/working.raw"
resize2fs "$d/working.raw"
sudo unshare --mount --propagation private bash -euo pipefail -s -- "$d" "$q" "$1" "$SW_QA_SQV_DIR" <<'ROOT'
d=$1;q=$2;old=$3;rt=$4
[[ $(uname -m) == aarch64 && $EUID == 0 && $d =~ ^/tmp/sw-cumulative-arm64\.[a-zA-Z0-9]+$ && -f "$d/working.raw" ]]
# Install no packages into the runner OS. The pinned interpreter/loader is
# used only through this test namespace, preserving hardcoded verifier paths.
[[ $rt =~ ^/tmp/sw-cumulative-sqv\.[a-zA-Z0-9]+$ && $(stat -c %u "$rt/bin/sqv") == 0 ]]
mount --bind "$rt/bin/sqv" /usr/bin/sqv
[[ $(/usr/bin/sqv --version) == *1.3.0* ]]
mount -o loop,nodev,nosuid "$d/working.raw" "$d/old"
trap 'umount "$d/old"' EXIT
python3 -IB "$q/qa/native.py" "$d" "$old"
ROOT

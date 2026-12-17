#!/bin/bash
set -euo pipefail
export LC_ALL=C
r=$(realpath -e "$(dirname "$0")")
q=$(realpath -e "$1")
[[ $(uname -m) == aarch64 && $EUID -ne 0 &&
 ${GITHUB_REF:-} == refs/heads/qa/official-11-unified &&
 ! -v GH_TOKEN && ! -v GITHUB_TOKEN && ! -v APT_SIGNING_SUBKEY_B64 ]]
dest=$(realpath -m "$2")
[[ ! -e $dest && ! -L $dest ]]
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
mkdir tool-root work-normalized
# Each item is an already SHA-locked, public Debian binary package.
while read -r sha path; do
    f=${path##*/}
    [[ $sha =~ ^[0-9a-f]{64}$ && $path == pool/main/* && $f =~ ^[0-9A-Za-z._+~:-]+_arm64.deb$ ]]
    curl --proto '=https' --proto-redir '=https' -fLsS --max-time 120 --max-filesize 33554432 --retry 2         "https://deb.debian.org/debian/$path" -o pkg.deb
    printf '%s  pkg.deb\n' "$sha" | sha256sum --strict -c -
    dpkg-deb -x pkg.deb tool-root
done < <(cat "$r"/tool-pins{,-extra}.txt)
cp "$q"/repo/pool/main/*50016600421*_arm64.deb work-normalized/
cp -a "$r/code" .
printf '%s  %s/objects/public-sealed-capsule.tar.gz\n' 02d087097ad2892d95ee4039086ca14728e6f25a15e060851ad2f88ec09bad49 "$r" | sha256sum --strict -c -
tar -xzf "$r/objects/public-sealed-capsule.tar.gz"
printf '%s  capsule/capsule.json\n' 669672090f67a012bae8bd9093bdde4cf48dd5482355775d656d6e78f08ffeba | sha256sum --strict -c -
python3 -IB code/measure-carrier.py
cp code/journal-file-only.py candidate-runtime-v5/sw11/
cp "$r"/early-qa.py candidate-runtime-v5/sw11/
cp "$r"/journal-qa.py candidate-runtime-v5/sw11/
mv candidate-runtime-v5 "$dest"

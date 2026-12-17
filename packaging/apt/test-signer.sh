#!/bin/bash
# SPDX-License-Identifier: MIT
# Run only as a normal user with no credentials; everything, including GnuPG, is temporary.
set -euo pipefail
set +x
[[ $EUID -ne 0 && -z ${APT_SIGNING_SUBKEY_B64:-} ]]
src=$(realpath "$(dirname "$0")/../..")
t=$(mktemp -d)
export GNUPGHOME="$t/gnupg"
mkdir -m700 "$GNUPGHOME"
trap 'gpgconf --kill gpg-agent || true; rm -rf -- "$t"' EXIT
cd "$src"
mkdir -p "$t"/{packaging,extras/ci,extras/network,kernel,last}
cp -r packaging/apt "$t/packaging/"
cp extras/ci/public.py "$t/extras/ci/"
cp extras/network/network.config "$t/extras/network/"
cp kernel/source.lock "$t/kernel/"
cd "$t"
# Neither persist nor upload the test key. Never call a production API.
gpg --batch --pinentry-mode loopback --passphrase '' --quick-generate-key \
    'Ephemeral Spacewar test <apt@example.invalid>' rsa2048 cert 31d
fp=$(gpg --batch --with-colons --list-keys | awk -F: '$1=="fpr" && !n++ {print $10}')
gpg --batch --pinentry-mode loopback --passphrase '' --quick-add-key "$fp" rsa2048 sign 30d
gpg --batch --armor --export "$fp" > packaging/apt/archive-key.asc
printf '%s\n' "$fp" > packaging/apt/archive-key.fingerprint
export APT_PRIMARY_FINGERPRINT="$fp"
python3 -B - <<'PY'
from pathlib import Path
import os, sys, time, subprocess
sys.path.insert(0, 'packaging/apt')
from publish import current_files, make_state
from archive import build
key = os.environ['APT_PRIMARY_FINGERPRINT']
src = Path("dummy"); src.mkdir()
for name in current_files():
    pkg, ver, _ = name.split('_')
    tree = src / pkg / 'DEBIAN'
    tree.mkdir(parents=True)
    (tree / 'control').write_text(f'Package: {pkg}\nVersion: {ver}\nArchitecture: arm64\n'
        'Maintainer: CI <apt@example.invalid>\nDescription: Empty signer test fixture\n')
    subprocess.run(['dpkg-deb', '--build', tree.parent, src/name], check=True)
ts = int(time.time())-60
build(src, Path('before'), key, 1, epoch=ts)
make_state(Path('before'), Path('last'), key, ts)
PY
APT_SIGNING_SUBKEY_B64=$(gpg --batch --pinentry-mode loopback --passphrase '' --export-secret-subkeys "$fp" | base64 -w0)
export APT_SIGNING_SUBKEY_B64
bash packaging/apt/sign.sh refresh --previous 1 --generation 2
unset APT_SIGNING_SUBKEY_B64
grep -Fxq 'X-Spacewar-Generation: 2' site/apt/dists/trixie-spacewar/Release
echo 'SPACEWAR_SUBKEY_REFRESH_OK'

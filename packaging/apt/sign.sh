#!/bin/bash
# SPDX-License-Identifier: MIT
# A dedicated environment holds just one expiring signing subkey.
set -euo pipefail
set +x
umask 077
: "${APT_SIGNING_SUBKEY_B64:?missing APT signing subkey}"
: "${APT_PRIMARY_FINGERPRINT:?missing approved fingerprint}"
[[ "$APT_PRIMARY_FINGERPRINT" == "$(cat packaging/apt/archive-key.fingerprint)" ]]
export GNUPGHOME
GNUPGHOME=$(mktemp -d)
trap 'gpgconf --kill gpg-agent || true; rm -rf -- "$GNUPGHOME"' EXIT
signer=$APT_SIGNING_SUBKEY_B64
unset APT_SIGNING_SUBKEY_B64
gpg --batch --no-options --import packaging/apt/archive-key.asc >/dev/null 2>&1
printf '%s' "$signer" | base64 --decode | gpg --no-options --batch --pinentry-mode error --import >/dev/null 2>&1
unset signer
umask 022
python3 -B packaging/apt/publish.py "$@"
# A private import must not silently add a subkey absent from the client certificate.
gpgconf --kill gpg-agent
rm -rf -- "$GNUPGHOME"
GNUPGHOME=$(mktemp -d)
gpg --no-options --batch --dearmor -o "$GNUPGHOME/client.gpg" packaging/apt/archive-key.asc
gpgv --keyring "$GNUPGHOME/client.gpg" site/apt/dists/trixie-spacewar/InRelease
gpgv --keyring "$GNUPGHOME/client.gpg" assets/apt-state.tar.asc assets/apt-state.tar
gpgv --keyring "$GNUPGHOME/client.gpg" assets/SHA256SUMS.asc assets/SHA256SUMS

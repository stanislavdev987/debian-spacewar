#!/bin/bash
# SPDX-License-Identifier: MIT
# Full-profile native ARM64 build host, not the target system.
set -euo pipefail
export LC_ALL=C
[[ $# -eq 1 && -d "$1" && ! -L "$1" ]]
d=$(cd -- "$(dirname -- "$0")" && pwd)
out=$(realpath -- "$1")
version=$(python3 -IB "$d/../ci/public.py" --version spacewar-bootctrl)
name=spacewar-bootctrl_${version}_arm64.deb
[[ ! -e "$out/$name" && ! -L "$out/$name" ]]
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/first" "$work/repro"
bash "$d/build-deb.sh" "$work/first"
python3 -B "$d/validate-integration.py" "$work/first/$name"
if [[ "${CI:-}" == true ]]; then
    # Different build directories; same pinned inputs/toolchain.
    bash "$d/build-deb.sh" "$work/repro"
    cmp -- "$work/first/$name" "$work/repro/$name"
    python3 -B "$d/test-integration.py" "$work/first/$name"
fi
# No clobber even if a package appeared during the build.
(umask 022;set -o noclobber;cat "$work/first/$name" > "$out/$name")
cmp -- "$work/first/$name" "$out/$name"
sha256sum -- "$out/$name"

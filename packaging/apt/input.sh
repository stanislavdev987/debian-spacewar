#!/bin/bash
# SPDX-License-Identifier: MIT
# Transfer only DEBs and corresponding source code, never the system image.
set -euo pipefail
src=$(realpath -e "${1:?RELEASE_DIR}")
out=$(realpath -m "${2:?ARTIFACT_DIR}")
mkdir "$out"
cp "$src"/{*.deb,SHA256SUMS,port.tar.gz,linux-*.tar.gz,spacewar-camera_*.orig.tar.gz,busybox*,glibc*} "$out/"
python3 -B - "$out" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, 'packaging/apt')
from publish import current_files, validate_input
names = current_files()
validate_input(Path(sys.argv[1]), names)
print("SPACEWAR_APT_INPUT_OK", len(names))
PY

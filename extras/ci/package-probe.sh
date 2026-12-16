#!/bin/bash
# SPDX-License-Identifier: MIT
# Create a distinct diagnostic-only artifact from THIS completed build.
set -euo pipefail
export LC_ALL=C
boot=$(realpath -e -- "${1:?}"); kernel=$(realpath -e -- "${2:?}")
qemu=$(realpath -e -- "${3:?}"); out=$(realpath -m -- "${4:?}")
here=$(cd -- "$(dirname -- "$0")/../.." && pwd -P)
[[ -f "$qemu" && ! -e "$out" && ! -L "$out" ]]
python3 -B - "$here" "$boot" "$kernel" "$qemu" <<'PY'
import hashlib
import json
from pathlib import Path
import runpy
import sys
repo,boot,kernel,qemu=map(Path,sys.argv[1:])
fn=runpy.run_path(str(repo/'extras/probe/qemu-probe.py'))
raw,rd,version=fn['boot_parts'](kernel,boot)
report=json.loads(qemu.read_text())
checks=(report.get('kernel_release')==version,
        report.get('kernel_normalized_sha256')==hashlib.sha256(raw).hexdigest(),
        report.get('initrd_sha256')==hashlib.sha256(rd).hexdigest(),
        report.get('wrong_dtb_refused') is True,
        report.get('test_compatible_dtb_ram_probe') is True,
        report.get('spacewar_hardware_run') is False)
if not all(checks):
    raise SystemExit('Результат QEMU не относится к этому образу')
PY
mkdir -- "$out"
install -m644 -- "$boot/probe.img" "$out/probe.img"
install -m644 -- "$qemu" "$out/QEMU-RESULT.json"
(
    cd -- "$out"
    sha256sum -- probe.img > SHA256SUMS.boot
    (
        cd -- "$here"
        git rev-parse --verify HEAD
        printf 'Kernel: '
        cat -- "$kernel/kernel.release"
        printf 'Only RAM diagnostics; no rootfs, no physical A063 result.\n'
    ) > SOURCE.txt
    sha256sum -- QEMU-RESULT.json SHA256SUMS.boot SOURCE.txt probe.img > SHA256SUMS
    sha256sum -c --strict --quiet SHA256SUMS
)

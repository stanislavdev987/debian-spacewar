#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
p=$(dirname "$(realpath "$0")")
o=$(realpath "${1:?bash kernel/test.sh OUT}")
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
(cd "$p/ports"; sha256sum --quiet -c SHA256SUMS)
for script in apply configure build.sh assemble check-config package.sh test.sh; do bash -n "$p/$script"; done
python3 "$p/verify.py" "$o"
python3 "$p/check-signatures.py" "$o"
for opt in SCSI_UFS_QCOM TOUCHSCREEN_FTS ZRAM_BACKEND_LZ4 ARM_QCOM_CPUFREQ_HW RMNET USB_DWC3_QCOM USER_NS DRM_PANEL_VISIONOX_RM692E5; do
    sed "/^CONFIG_$opt=/d" "$o/kernel.config" > "$tmp/missing"
    if bash "$p/check-config" "$tmp/missing" 2>/dev/null; then echo "Пропущено: $opt"; exit 1; fi
done
python3 - "$p" "$o" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from verify import check_dt
dt=(Path(sys.argv[2])/'spacewar.dtb').read_bytes()
for test in (dt[:100],dt.replace(b'nothing,spacewar',b'nothing,xxxxxxxx'),dt.replace(b'ipa_fws.mbn',b'no_file.mbn'),dt.replace(b'nxp,tfa9873',b'nxp,tfa9874')):
    try: check_dt(test)
    except ValueError: continue
    raise SystemExit('Принят несовместимый DTB')
print('Проверено отклонение 8 неполных конфигураций и 4 некорректных DTB')
PY

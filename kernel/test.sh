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
python3 -B "$p/../tests/test-ufs-supplies.py" "$o/spacewar.dtb"
python3 -B "$p/../tests/test-bob-supply.py" "$o/spacewar.dtb"
for opt in SCSI_UFS_QCOM TOUCHSCREEN_FTS ZRAM_BACKEND_LZ4 ARM_QCOM_CPUFREQ_HW RMNET USB_DWC3_QCOM USER_NS DRM_PANEL_VISIONOX_RM692E5; do
    sed "/^CONFIG_$opt=/d" "$o/kernel.config" > "$tmp/missing"
    if bash "$p/check-config" "$tmp/missing" 2>/dev/null; then echo "Пропущено: $opt"; exit 1; fi
done
python3 - "$p" "$o" <<'PY'
import copy
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from verify import CAMERAS, check_adsp_remote_heap, check_cameras, check_dt, parse_fdt
dt=(Path(sys.argv[2])/'spacewar.dtb').read_bytes()
for test in (dt[:100],dt.replace(b'nothing,spacewar',b'nothing,xxxxxxxx'),dt.replace(b'ipa_fws.mbn',b'no_file.mbn'),dt.replace(b'nxp,tfa9873',b'nxp,tfa9874')):
    try: check_dt(test)
    except ValueError: continue
    raise SystemExit('Принят несовместимый DTB')
dt_nodes = parse_fdt(dt)
check_adsp_remote_heap(dt_nodes)
heap = '/reserved-memory/adsp-rpc-remote-heap'
fastrpc = '/soc@0/remoteproc@3700000/glink-edge/fastrpc'
for node, prop, value in ((heap, 'no-map', None), (heap, 'reusable', b''),
                          (heap, 'no-map', b'yes'), (heap, 'size', b'bad'),
                          (heap, 'alignment', b'bad'), (heap, 'alloc-ranges', b'bad'),
                          (fastrpc, 'memory-region', b'bad'), (fastrpc, 'status', b'disabled')):
    mutated = copy.deepcopy(dt_nodes)
    if value is None:
        del mutated[node][prop]
    else:
        mutated[node][prop] = value
    try: check_adsp_remote_heap(mutated)
    except ValueError: continue
    raise SystemExit('Принята несовместимая карта ADSP: '+prop)
for bus, addr, port, _, lens in CAMERAS.values():
    cam = f'/soc@0/{bus}/camera@{addr:x}'
    changes = [(cam, 'status', b'disabled\0'), (cam+'/port/endpoint', 'link-frequencies', bytes(8)),
               (f'/soc@0/isp@acb3000/ports/port@{port}/endpoint', 'remote-endpoint', b'bad!')]
    if lens:
        changes.append((cam, 'lens-focus', b'bad!'))
    for node, prop, value in changes:
        mutated = copy.deepcopy(dt_nodes)
        mutated[node][prop] = value
        try: check_cameras(mutated)
        except ValueError: continue
        raise SystemExit('Принят неверный узел камеры: '+node+' '+prop)
print('Проверено отклонение 8 неполных конфигураций, 4 некорректных DTB 8 изменений карты ADSP и 11 изменений камер')
PY

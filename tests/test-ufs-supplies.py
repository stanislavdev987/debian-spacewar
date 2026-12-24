#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Семь напряжений питания в итоговом DTB: UFS, USB2 PHY и их входы.

Значения NothingOSS, L7B рассчитан на UFS 3.x.

Запуск: python3 tests/test-ufs-supplies.py spacewar.dtb
Телефон не нужен. Реальные напряжения на шинах не проверяет.
"""
import runpy
import struct
import sys
from pathlib import Path

V = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'kernel/verify.py'))
need = V['require']


def cells(value):
    return struct.unpack('>%dI' % (len(value) // 4), value)


nodes = V['parse_fdt'](Path(sys.argv[1]).read_bytes())


def regulator(name):
    found = [p for p, v in nodes.items() if v.get('regulator-name') == name.encode() + b'\0']
    need(len(found) == 1, name + ': узлов ' + str(len(found)))
    return found[0]


rails = {}
for label, name, low, high in (('S1B', 'vreg_s1b_1p856', 1872000, 2040000),
                               ('S7B', 'vreg_s7b_0p952', 972000, 1120000),
                               ('S8B', 'vreg_s8b_1p256', 1272000, 1500000),
                               ('L2B', 'vreg_l2b_3p072', 3072000, 3544000),
                               ('L6B', 'vreg_l6b_1p2', 1200000, 1260000),
                               ('L7B', 'vreg_l7b_2p96', 2504000, 3544000),
                               ('L10C', 'vreg_l10c_0p88', 880000, 1050000)):
    rails[label] = regulator(name)
    node = nodes[rails[label]]
    got = cells(node['regulator-min-microvolt']) + cells(node['regulator-max-microvolt'])
    need(got == (low, high), '%s: %d..%d мкВ, ожидалось %d..%d' % (label, *got, low, high))

# Значения имеют смысл, только пока шины подключены так же.
for node, prop, rail in (('/soc@0/ufshc@1d84000', 'vcc-supply', 'L7B'),
                         ('/soc@0/phy@1d87000', 'vdda-pll-supply', 'L6B'),
                         (rails['L6B'].rpartition('/')[0], 'vdd-l6-l9-l10-supply', 'S8B')):
    need(nodes[node].get(prop) == nodes[rails[rail]].get('phandle'), node + ': ' + prop + ' не ' + rail)

print('UFS_SUPPLIES_OK: S1B 1872000, S7B 972000, S8B 1272000, L2B 3072000, '
      'L6B 1200000, L7B 2504000, L10C 880000')

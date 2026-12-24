#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Минимум BOB в итоговом DTB и его запас для L2B (USB2 PHY).

Запуск: python3 tests/test-bob-supply.py spacewar.dtb
Телефон не нужен. Реальное напряжение на шине не проверяет.
"""
import runpy
import struct
import sys
from pathlib import Path

V = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'kernel/verify.py'))
need = V['require']

# Таблица pmic5_bob в drivers/regulator/qcom-rpmh-regulator.c.
BASE, STEP = 3000000, 32000


def cells(value):
    return struct.unpack('>%dI' % (len(value) // 4), value)


nodes = V['parse_fdt'](Path(sys.argv[1]).read_bytes())


def regulator(name):
    found = [p for p, v in nodes.items() if v.get('regulator-name') == name.encode() + b'\0']
    need(len(found) == 1, name + ': узлов ' + str(len(found)))
    return found[0]


def limits(path):
    node = nodes[path]
    return cells(node['regulator-min-microvolt']) + cells(node['regulator-max-microvolt'])


bob = regulator('vreg_bob')
l2b = regulator('vreg_l2b_3p072')
low, high = limits(bob)
need((low, high) == (3296000, 3960000),
     'BOB: %d..%d мкВ, ожидалось 3296000..3960000' % (low, high))

# Linux просит первую ступень таблицы не ниже минимума.
asked = BASE + -(-(low - BASE) // STEP) * STEP
need(asked >= limits(l2b)[0], 'BOB %d мкВ ниже минимума L2B %d' % (asked, limits(l2b)[0]))
need(nodes[l2b.rpartition('/')[0]].get('vdd-l2-l7-supply') == nodes[bob].get('phandle'),
     'L2B питается не от BOB')

print('BOB_SUPPLY_OK: минимум %d, Linux просит %d, L2B %d' % (low, asked, limits(l2b)[0]))

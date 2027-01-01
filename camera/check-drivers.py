#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Check patched sensor geometry, gain units and lens actuator error paths."""
from pathlib import Path
import re
import sys

drivers = Path(sys.argv[1]) / 'drivers/media/i2c'
jn = (drivers / 's5kjn1.c').read_text()
dw = (drivers / 'dw9719.c').read_text()
ctrl = {k: int(v) for k, v in re.findall(r'#define S5KJN1_AGAIN_(\w+)\s+(\d+)', jn)}
assert ctrl == {'MIN': 32, 'MAX': 2048, 'STEP': 1, 'DEFAULT': 192}, ctrl
assert re.search(r'S5KJN1_REG_AGAIN,\s+ctrl->val, NULL\)', jn)
assert 'val <= current_focus;' in dw
step = int(re.search(r'#define DW9719_CTRL_STEPS\s+(\d+)', dw)[1])
maximum = int(re.search(r'#define DW9719_MAX_FOCUS_POS\s+(\d+)', dw)[1])
for goal in range(maximum + 1):
    assert range(goal % step, goal + 1, step)[-1] == goal
print('S5KJN1 32..2048, DW9800W endpoint OK')

imx = (drivers / 'imx471.c').read_text()
ak = (drivers / 'ak7375.c').read_text()
resume = ak.split('int __maybe_unused ak7375_vcm_resume(', 1)[1].split('\n}', 1)[0]
failure = resume.split('cdef->mode_active, 1);', 1)[1].split('for (val =', 1)[0]
assert re.search(r'if \(ret\) \{[^}]*regulator_bulk_disable\([^;]+;\s*return ret;', failure)
assert 'active = true' not in failure

for source, model in [(jn, 's5kjn1'), (imx, 'imx471')]:
    assert re.search(r'\.get_selection\s*=\s*' + model + r'_get_selection,', source), model
    handler = source.split('static int ' + model + '_get_selection(', 1)[1].split('\n}', 1)[0]
    assert 'if (sel->pad)' in handler and 'sel->which' not in handler
    for target in ['NATIVE_SIZE', 'CROP_DEFAULT', 'CROP_BOUNDS', 'CROP']:
        assert 'case V4L2_SEL_TGT_' + target + ':' in handler
    assert 'default:\n\t\treturn -EINVAL;' in handler

for axis, end in [('X', 8191), ('Y', 6175)]:
    bounds = re.findall(r'S5KJN1_REG_' + axis + r'_ADDR_END,\s+(0x[0-9a-f]+)', jn)
    assert [int(value, 16) for value in bounds] == [end, end]
assert '{ 0, 0, 8192, 6176 }' in jn and '{ 16, 16, 8160, 6144 }' in jn
for reg in ['0350', '0352']:
    offsets = re.findall(r'CCI_REG16\(0x' + reg + r'\), (0x[0-9a-f]+)', jn)
    assert [int(value, 16) for value in offsets] == [8, 16]

registers = dict((int(k, 16), int(v, 16)) for k, v in
                 re.findall(r'\{(0x[0-9a-fA-F]+), (0x[0-9a-fA-F]+)\}', imx))


def pair(address):
    return registers[address] * 256 + registers[address + 1]


assert registers[0x0901] == 0x22
for axis, offset, expected in [('width', 0, 4608), ('height', 2, 3456)]:
    start, end = pair(0x0344 + offset), pair(0x0348 + offset)
    trim = pair(0x0408 + offset)
    assert end - start + 1 - 4 * trim == expected
    assert pair(0x034c + offset) * 2 == expected
    assert f'.{axis} = 2 * supported_mode.{axis}' in imx
print('AK7375 error unwind and fixed sensor selection geometry OK')

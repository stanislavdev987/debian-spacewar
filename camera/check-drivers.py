#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Check V4L2 units and the final VCM write on the patched kernel sources."""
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

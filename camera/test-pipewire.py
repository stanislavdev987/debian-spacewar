#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Load the installed manager through Debian's real PipeWire SPA loader."""
import ctypes as c
import json
import os
from pathlib import Path
import re
import subprocess
import sys

custom = sys.argv[1] == 'spacewar'
prefix = '/usr/lib/spacewar-camera'
if custom:
    conf = Path('/usr/lib/systemd/user/wireplumber.service.d/60-spacewar-camera.conf')
    assert conf.read_bytes() == Path(str(conf).replace('wireplumber', 'pipewire')).read_bytes()
    os.environ['SPA_PLUGIN_DIR'] = re.search(r'Environment="SPA_PLUGIN_DIR=([^"]+)"', conf.read_text())[1]
    rules = '/usr/share/wireplumber/wireplumber.conf.d/61-spacewar-cameras.conf'
    entries = json.loads(subprocess.check_output(['spa-json-dump', rules]))['monitor.libcamera.rules']
    for addr, expected in [('10', 'Главная'), ('2d', 'Широкая'), ('1a', 'Фронтальная'), ('100', None)]:
        names = [entry['actions']['update-props']['node.description'] for entry in entries
                 if re.fullmatch(entry['matches'][0]['node.name'].removeprefix('~'),
                                 'libcamera_input._soc_cci_i2c_camera_' + addr)]
        assert names == ([expected] if expected else []), names
else:
    assert 'SPA_PLUGIN_DIR' not in os.environ

pw = c.CDLL('libpipewire-0.3.so.0', use_errno=True)
ptr, string = c.c_void_p, c.c_char_p


def api(name, result, *args):
    func = getattr(pw, name)
    func.restype = result
    func.argtypes = args
    return func


api('pw_init', None, ptr, ptr)(None, None)
loop = api('pw_loop_new', ptr, ptr)(None)
assert loop
context = api('pw_context_new', ptr, ptr, ptr, c.c_size_t)(loop, None, 0)
assert context
add = api('pw_context_add_spa_lib', c.c_int, ptr, string, string)
assert add(context, b'api.libcamera.*', b'libcamera/libspa-libcamera') == 0
load = api('pw_context_load_spa_handle', ptr, ptr, string, ptr)
handle = load(context, b'api.libcamera.enum.manager', None)
assert handle, os.strerror(c.get_errno())
paths = {line.split()[-1] for line in Path('/proc/self/maps').read_text().splitlines()
         if 'libcamera.so.' in line or 'libspa-libcamera.so' in line}
print('PipeWire', sys.argv[1], sorted(paths))
base = prefix if custom else '/usr/lib/aarch64-linux-gnu'
assert base + '/spa-0.2/libcamera/libspa-libcamera.so' in paths
assert len(paths) == 2 and any(('libcamera.so.0.8' if custom else 'libcamera.so.0.4') in p for p in paths)
assert api('pw_unload_spa_handle', c.c_int, ptr)(handle) == 0
api('pw_context_destroy', None, ptr)(context)
api('pw_loop_destroy', None, ptr)(loop)
api('pw_deinit', None)()

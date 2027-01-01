#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Manual A063 test. Send frames to a discard sink without opening a preview."""

import json
import os
import re
import resource
import subprocess
import time

FRAMES = 12
CAM = os.environ.get('SPACEWAR_CAM', 'spacewar-cam')
ADDRESSES = {'10', '2d', '1a'}


def run(*args):
    return subprocess.check_output(args, text=True, timeout=12)


def services():
    state = run('systemctl', '--user', 'show', 'pipewire', 'wireplumber',
                '-p', 'ActiveState', '-p', 'InvocationID', '-p', 'NRestarts')
    if state.count('ActiveState=active\n') != 2 or state.count('InvocationID=') != 2:
        raise SystemExit('PipeWire or WirePlumber inactive')
    if run('busctl', '--user', 'get-property', 'org.freedesktop.portal.Desktop',
           '/org/freedesktop/portal/desktop', 'org.freedesktop.portal.Camera',
           'IsCameraPresent').strip() != 'b true':
        raise SystemExit('Camera portal unavailable')
    return state


def idle_sources():
    until = time.monotonic() + 10
    while True:
        if subprocess.run(['pgrep', '-x', 'snapshot'], stdout=subprocess.DEVNULL).returncode != 1:
            raise SystemExit('Close GNOME Snapshot before this test')
        sources = {}
        for obj in json.loads(run('pw-dump')):
            info = obj.get('info', {})
            props = info.get('props', {})
            if obj['type'] != 'PipeWire:Interface:Node' or props.get('media.class') != 'Video/Source':
                continue
            if info.get('state') == 'running':
                raise SystemExit('Camera in use')
            name = props.get('node.name', '')
            if name.startswith('libcamera_input.') and info.get('state') == 'suspended':
                address = name.rsplit('camera_', 1)[-1]
                if address in sources:
                    raise SystemExit('Duplicate camera address')
                sources[address] = name
        if ADDRESSES <= sources.keys():
            power = run('spacewar-camera', 'status')
            if 'ak7377 suspended' in power and 'dw9800w suspended' in power:
                return sources
        if time.monotonic() > until:
            raise SystemExit('Three idle camera nodes and two suspended lenses required')
        time.sleep(0.35)


def main():
    if os.getuid() == 0:
        raise SystemExit('Run under the desktop user')
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.environ['LC_ALL'] = 'C.UTF-8'
    baseline = services()
    idle_sources()
    cameras = re.findall(r'\((/[^()\n]+/camera@([0-9a-f]+))\)', run(CAM, '-l'))
    direct = {addr: camera for camera, addr in cameras}
    if not ADDRESSES <= direct.keys() or len(direct) != len(cameras):
        raise SystemExit('Unexpected camera IDs')
    # The second attempt on the same PipeWire node after another CameraManager
    # changed the CAMSS sink used to return EBUSY with stale cached link flags.
    for api, addr in [('pw', '2d'), ('cam', '1a'), ('pw', '2d'), ('pw', '1a'),
                      ('cam', '10'), ('pw', '1a'), ('pw', '10'), ('pw', '2d')]:
        nodes = idle_sources()
        if api == 'pw':
            output = run('gst-launch-1.0', '-v', 'pipewiresrc', 'target-object=' + nodes[addr],
                         f'num-buffers={FRAMES}', '!', 'video/x-raw,width=1920,height=1080',
                         '!', 'fakesink', 'silent=false', 'sync=false')
            count = output.count('last-message = chain ')
        else:
            output = run(CAM, '-c', direct[addr], '-s', 'role=viewfinder,width=1920,height=1080',
                         f'--capture={FRAMES}')
            count = output.count(' fps)')
        if count != FRAMES:
            raise SystemExit(f'{api} camera@{addr}: received {count} of {FRAMES} frames')
        print(f'{api} camera@{addr} {count} frames OK', flush=True)
    idle_sources()
    if services() != baseline:
        raise SystemExit('Service changed during capture')
    print('Portal available, services stable, both motors suspended')


if __name__ == '__main__':
    main()

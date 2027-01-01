#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""First install and second upgrade through real APT in the disposable ARM64 job."""
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time

if (os.environ.get('GITHUB_ACTIONS') != 'true' or not Path('/.dockerenv').exists() or
        os.geteuid() == 0 or os.environ.get('APT_SIGNING_SUBKEY_B64')):
    sys.exit('Only run unprivileged in the disposable CI container')
tools = Path('/project/packaging/apt')
sys.path.insert(0, str(tools))
from archive import build, DIST, POOL, require

helpers = runpy.run_path(str(tools / 'test.py'))
cmd = helpers['cmd']


def prepare(work, deb):
    # The test workstation has no installed files or unrelated desktop dependencies.
    # Its camera relationship must be exactly the one shipped in the full profile.
    recommends, = re.findall(r'^Recommends: (.+)$', Path('/project/extras/package.sh').read_text(), re.M)
    require(recommends == 'spacewar-camera', 'missing camera recommendation')
    home = work / 'gnupg'
    home.mkdir(mode=0o700)
    os.environ['GNUPGHOME'] = str(home)
    key, cert = helpers['keypair'](1, home)
    (work / 'test.asc').write_text(cert)
    now = int(time.time()) - 10
    previous = None
    for i, camera in enumerate((None, Path('/tmp/older.deb'), deb), 1):
        src = work / f'batch{i}'
        src.mkdir()
        control = src / 'workstation/DEBIAN'
        control.mkdir(parents=True)
        version = f'0.1.1-1+ci{i}'
        (control / 'control').write_text(
            f'Package: spacewar-workstation\nVersion: {version}\nArchitecture: arm64\n'
            'Description: Test camera transition\nMaintainer: Test <apt@example.invalid>\n' +
            (f'Recommends: {recommends}\n' if camera else ''))
        cmd('dpkg-deb', '--root-owner-group', '-b', control.parent,
            src / f'spacewar-workstation_{version}_arm64.deb')
        if camera:
            v = cmd('dpkg-deb', '-f', camera, 'Version').strip()
            shutil.copyfile(camera, src / f'spacewar-camera_{v}_arm64.deb')
        dest = work / f'repo{i}'
        build(src, dest, key, i, previous, epoch=now + i)
        # Cached file: metadata must also have a distinct modification time when
        # several test generations are produced in the same second.
        os.utime(dest / DIST / 'InRelease', (now + i, now + i))
        previous = dest
    require((previous / POOL / deb.name).read_bytes() == deb.read_bytes(), 'wrong camera bytes')


with tempfile.TemporaryDirectory() as tmp:
    try:
        # Only the three public test repositories and their ephemeral certificate
        # are handed to APT. The secret key is destroyed before any package install.
        root = Path(tmp)
        deb, = Path('/out').glob('*.deb')
        prepare(root, deb)
        dest = Path(sys.argv[1])
        for item in ('repo1', 'repo2', 'repo3'):
            shutil.copytree(root / item, dest / item)
        shutil.copyfile(root / 'test.asc', dest / 'test.asc')
    finally:
        subprocess.run(['gpgconf', '--kill', 'gpg-agent'], check=False)

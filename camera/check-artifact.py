#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check the exact binary and sources handed from the camera job to the image."""
import hashlib
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile

REPO = Path(__file__).resolve().parents[1]
RULES = runpy.run_path(str(REPO / 'extras/ci/public.py'))
check = RULES['check']


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(folder):
    deb, = [name for name, (pkg, _) in RULES['expected']('full').items()
            if pkg == 'spacewar-camera']
    source = deb.removesuffix('_arm64.deb') + '.orig.tar.gz'
    RULES['expect_regular'](folder, {deb, source, 'SHA256SUMS'})
    sums = {name: digest(folder / name) for name in (deb, source)}
    manifest = ''.join(f'{sha}  {name}\n' for name, sha in sums.items())
    check((folder / 'SHA256SUMS').read_text() == manifest, 'Wrong camera manifest')
    for field, value in (('Package', 'spacewar-camera'), ('Version', deb.split('_')[1]),
                         ('Architecture', 'arm64'), ('X-Spacewar-Camera-Source-SHA256', sums[source])):
        actual = subprocess.check_output(['dpkg-deb', '-f', folder / deb, field], text=True)
        check(actual.strip() == value, 'Wrong camera field ' + field)
    # Reject any local calibration or key material before installing the package.
    private = ('.bin', '.elf', '.key', '.pem', 'tuning.json', 'imx766.yaml',
               's5kjn1.yaml', 'imx471.yaml', 'spacewar-camera-calibration-selected.tar.gz')
    names = subprocess.check_output(['dpkg-deb', '-c', folder / deb], text=True).splitlines()
    check(not any(row.endswith(private) or 'camera_extract/' in row for row in names),
          'Private camera payload')
    with tarfile.open(folder / source, 'r:gz') as archive:
        members = archive.getnames()
        check(len(members) == len(set(members)) and
              all(name.split('/')[0] == 'sources' and '..' not in Path(name).parts and
                  'camera_extract/' not in name and not name.endswith(private) for name in members),
              'Private or unexpected source path')
        for row in (REPO / 'camera/marathon.sha256').read_text().splitlines():
            sha, patch = row.split()
            with archive.extractfile('sources/marathon/' + patch) as stream:
                check(hashlib.file_digest(stream, 'sha256').hexdigest() == sha, 'Wrong patch ' + patch)
        files = subprocess.check_output(['git', 'ls-files', 'camera'], cwd=REPO, text=True)
        for name in files.splitlines():
            with archive.extractfile('sources/' + name) as stream:
                check(stream.read() == (REPO / name).read_bytes(), 'Different source ' + name)
    print('SPACEWAR_CAMERA_INPUT_OK', deb, source)


if __name__ == '__main__':
    verify(Path(sys.argv[1]))

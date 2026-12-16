#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Проверки отказа сборщика. Только одноразовые файлы, без сетевых обращений."""
from pathlib import Path
import tempfile,subprocess,sys,os
from public import expected,expect_regular
REPO=Path(__file__).resolve().parents[2]
def reject(folder,names):
    try:expect_regular(folder,names)
    except SystemExit:return
    raise AssertionError('Недопустимый файл прошёл проверку')
with tempfile.TemporaryDirectory() as d:
    p=Path(d)
    f=p/'rootfs.img'
    pub=p/'SHA256SUMS.raw'
    with f.open('wb') as h:h.truncate(8589934592)
    for spec in (['e2fsck'],['python3']):
        with tempfile.TemporaryDirectory() as b:
            # Принудительный отказ на первой либо второй проверке.
            for exe in ('e2fsck','python3','tune2fs'):
                script=Path(b)/exe
                script.write_text('#!/bin/sh\nexit '+('1' if exe==spec[0] else '0')+'\n')
                script.chmod(0o755)
            outcome=subprocess.run(['bash','extras/ci/finish-image',d],cwd=REPO,env={**os.environ,'PATH':b+':'+os.environ['PATH']})
            assert outcome.returncode!=0 and not pub.exists()
    f.unlink()
    pack=expected('full')
    assert set(pack)!=set(expected('base')) and len(pack)==7
    for name in pack:(p/name).touch()
    expect_regular(p,pack)
    key=p/'spacewar-firmware-local.deb';key.touch();reject(p,pack);key.unlink()
    first=next(p.iterdir());first.unlink();first.symlink_to(p/'missing');reject(p,pack);first.unlink();reject(p,pack)
print('GUARDS_OK: ошибки e2fsck/verify-root не дали SHA; отказ при лишнем пакете, ссылке и отсутствующем файле')

#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Проверки отказа сборщика. Только одноразовые файлы, без сетевых обращений."""
from pathlib import Path
import tempfile,subprocess,sys,os
from public import expected,expect_regular,private_firmware_paths,reject_private_paths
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
    assert set(pack)!=set(expected('base'))
    assert pack['spacewar-bootctrl_0.2.2-3_arm64.deb']==('spacewar-bootctrl','0.2.2-3')
    assert not any(n.startswith('spacewar-bootctrl_') for n in expected('base'))
    for profile in ('base','full'):
        items=expected(profile)
        names={p for p,v in items.values()}
        assert len(names)==len(items) and ('spacewar-workstation' in names)==(profile=='full')
        kernels=('linux-image-spacewar','linux-dtb-spacewar','spacewar-initramfs')
        assert {*kernels,'spacewar-boot-manager','spacewar-hardware','spacewar-desktop','spacewar-system'}<=names
        abi,=[name.removeprefix('spacewar-boot-') for name in names if name.startswith('spacewar-boot-') and name!='spacewar-boot-manager']
        assert all(p+'-'+abi in names for p in kernels)
    for name in pack:(p/name).touch()
    expect_regular(p,pack)
    key=p/'spacewar-firmware-local.deb';key.touch();reject(p,pack);key.unlink()
    first=next(p.iterdir());first.unlink();first.symlink_to(p/'missing');reject(p,pack);first.unlink();reject(p,pack)
paths=set(private_firmware_paths(REPO))
assert '/usr/share/doc/spacewar-firmware-local/SHA256SUMS' in paths
assert '/usr/share/doc/spacewar-firmware-local/firmware-qcom-soc.copyright' in paths
assert '/usr/share/doc/spacewar-firmware-local/firmware-atheros.copyright' in paths
owner_rows=(REPO/'hw/firmware-tree.lock').read_text().splitlines()
deb_rows=(REPO/'hw/firmware-debian.lock').read_text().splitlines()
owner_inputs=[row.split(' ',2)[2] for row in owner_rows]
deb_inputs=[row.split(' ',2)[2] for row in deb_rows]
assert any(item.startswith('lib/firmware/postmarketos/') for item in owner_inputs)
assert any(item.startswith('usr/lib/firmware/') for item in deb_inputs)
for item in owner_inputs:
    if item.startswith('lib/firmware/postmarketos/'):
        assert '/usr/lib/firmware/updates/'+item.split('postmarketos/',1)[1] in paths
for item in deb_inputs:
    if item.startswith('usr/lib/firmware/'):
        assert '/usr/lib/firmware/updates/'+item.split('firmware/',1)[1] in paths
with tempfile.TemporaryDirectory() as d:
    d=Path(d)
    image=d/'fixture.img'
    tree=d/'tree'
    tree.mkdir()
    cmd=['mkfs.ext4','-q','-F','-d',str(tree),str(image),'16M']
    subprocess.run(cmd,check=True,capture_output=True)
    reject_private_paths(image,sorted(paths))
    path='/usr/share/doc/spacewar-firmware-local/SHA256SUMS'
    item=tree/path.lstrip('/')
    item.parent.mkdir(parents=True)
    item.write_bytes(b'Not a real firmware manifest; regression fixture\n')
    subprocess.run(cmd,check=True,capture_output=True)
    try:reject_private_paths(image,sorted(paths))
    except SystemExit as error:assert 'личная конфигурация' in str(error)
    else:raise AssertionError('Публичный образ пропустил локальный манифест firmware')
print('GUARDS_OK: проверены варианты размещения локальных прошивок и реальный ext4; отказы не дали SHA')

#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Собирает локальную тестовую ФС ext4 (не для загрузки); Android не подключается."""
from pathlib import Path
import tempfile, subprocess, shutil, os
from types import SimpleNamespace
import phone

def check():
    if not __debug__:
        raise RuntimeError('Отключены assert')
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)
        root=path/'root'
        img=path/'rootfs.img'
        props={
            'etc/spacewar-release':b'SPACEDEB13\n',
            'usr/lib/systemd/systemd':b'test',
            'usr/lib/modules/test/modules.dep':b'test',
            'usr/share/doc/spacewar-firmware-local/SHA256SUMS':b'test',
            'usr/lib/firmware/qcom/sm7325/nothing/spacewar/adsp.mbn':18913104,
            'usr/lib/firmware/qcom/sm7325/nothing/spacewar/focaltech_ts_novatek.bin':119284,
            'root/spacewar-login.hash':b'invalid-for-login'
        }
        for name,value in props.items():
            f=root/name
            f.parent.mkdir(exist_ok=True,parents=True)
            with f.open('wb') as out:
                if isinstance(value,bytes):
                    out.write(value)
                else:
                    out.truncate(value)
        (root/'root/spacewar-login.hash').chmod(0o600)
        (path/'boot.img').write_bytes(b'test spacewar.kver=test rw ')
        subprocess.run(['mke2fs','-q','-t','ext4','-b','4096','-L','SPACEDEB13','-d',str(root),str(img),'32M'],check=True)
        def change(cmd):
            subprocess.run(['debugfs','-w','-R',cmd,str(img)],check=True)
        change('set_inode_field /root/spacewar-login.hash uid 0')
        a=SimpleNamespace(images=path,root_sha=phone.digest(img))
        assert phone.checked_root(a,32<<20)==str(img)
        for err,cap,hashcode in [('место',1,a.root_sha),('сумма',32<<20,'a'*64)]:
            try:phone.checked_root(SimpleNamespace(images=path,root_sha=hashcode),cap)
            except ValueError:continue
            raise AssertionError('Пропущена проверка: '+err)
        change('set_inode_field /root/spacewar-login.hash mode 0100644')
        try:phone.audit_system(img,a)
        except ValueError as exc:
            assert 'права' in str(exc)
        else:raise AssertionError('Пропущена проверка прав хеша')
        change('rm /usr/lib/firmware/qcom/sm7325/nothing/spacewar/adsp.mbn')
        try:phone.audit_system(img,a)
        except ValueError as exc:
            assert 'adsp.mbn' in str(exc)
        else:raise AssertionError('Пропущена проверка ADSP')
        print('EXT4: valid, oversize, wrong digest, exposed login hash, missing ADSP: OK')

if __name__=='__main__':check()

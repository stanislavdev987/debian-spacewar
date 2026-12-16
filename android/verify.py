#!/usr/bin/env python3
"""Проверка артефактов Release без запуска приложения на чужой архитектуре."""
import hashlib
import sys
import zipfile
from pathlib import Path


def verify(out, probe=False):
    with (out/'mapping/release/mapping.txt').open() as fh:
        mapping = fh.read(256)
    if '# compiler: R8' not in mapping:
        raise ValueError('отсутствует отчёт R8')
    files = list((out/'apk/release').glob('*.apk'))
    if len(files) != 1:
        raise ValueError('ожидался ровно один APK')
    with zipfile.ZipFile(files[0]) as z:
        if z.testzip() is not None or not z.read('classes.dex').startswith(b'dex\n'):
            raise ValueError('ошибка ZIP/DEX')
        libs = [n for n in z.namelist() if n.startswith('lib/') and n.endswith('.so')]
        if not libs:
            raise ValueError('нет JNI')
        for n in libs:
            with z.open(n) as f:
                h = f.read(20)
            if (not n.startswith('lib/arm64-v8a/') or h[:6] != b'\x7fELF\x02\x01'
                    or int.from_bytes(h[18:20], 'little') != 183):
                raise ValueError(f'не ARM64: {n}')
        if probe:
            lib = z.read('lib/arm64-v8a/libspacewarprobe.so')
            if b'Java_com_spacewar_test_MainActivity_probe' not in lib:
                raise ValueError('отсутствует функция JNI')
        print('Release, R8, DEX, JNI ARM64:', len(libs), 'библиотек')
    with files[0].open('rb') as f:
        print(hashlib.file_digest(f, 'sha256').hexdigest(), files[0])


if __name__ == '__main__':
    verify(Path(sys.argv[1]), '--probe' in sys.argv)

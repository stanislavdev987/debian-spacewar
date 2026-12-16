#!/usr/bin/env python3
"""Готовит только новую копию известного профиля LMG AM под Linux ARM64."""
import os
import re
import shutil
import sys
from pathlib import Path


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f'неподдерживаемая версия скрипта: ожидалось одно вхождение {old}')
    return text.replace(old, new)


def heap(text, requested):
    if not requested.isdecimal() or int(requested) < 4096:
        raise ValueError('Xmx не может быть меньше 4096 МБ')
    # Не уменьшать и больший размер, заданный владельцем проекта.
    pat = r'(?m)^org\.gradle\.jvmargs=([^\r\n]*)$'
    args = re.findall(pat, text)
    if len(args) != 1 or args[0].count('-Xmx') != 1 or args[0].endswith(chr(92)):
        raise ValueError('неизвестный формат org.gradle.jvmargs')
    vals = re.findall(r'(?<!\S)-Xmx(\d+)([mMgG])(?!\S)', args[0])
    if len(vals) != 1:
        raise ValueError('Xmx должен быть указан в M/G')
    val, unit = vals[0]
    mb = max(int(requested), int(val) * (1024 if unit.lower() == 'g' else 1))
    return replace(text, '-Xmx' + val + unit, f'-Xmx{mb}m')


def prepare(src, dest, cmake, ndk, xmx):
    src, dest = src.resolve(strict=True), dest.resolve()
    if src == dest or src in dest.parents or dest.exists() or dest in src.parents:
        raise ValueError('требуется новый каталог вне исходного дерева')
    if not re.fullmatch(r'3\.\d+\.\d+', cmake) or ndk != '31.0.16996043':
        raise ValueError('требуются системный CMake 3.x и заданный NDK')
    if 'gradle-9.1.0-bin.zip' not in (src/'gradle/wrapper/gradle-wrapper.properties').read_text():
        raise ValueError('ожидался Gradle 9.1.0')
    files = {'gradle.properties': heap((src/'gradle.properties').read_text(), xmx)}
    for mod in ('app', 'glasmio-core', 'glasmio-ui', 'glasmio-glass', 'glasmio-icons'):
        name = f'{mod}/build.gradle.kts'
        config = (src/name).read_text()
        if 'compileSdk = 36' not in config:
            raise ValueError(f'{mod}: требуется API 36')
        if 'buildToolsVersion' not in config:
            config = replace(config, 'compileSdk = 36', 'compileSdk = 36\n    buildToolsVersion = "36.1.0"')
        if 'buildToolsVersion = "36.1.0"' not in config:
            raise ValueError(f'{mod}: требуется BT 36.1.0')
        if mod in ('app', 'glasmio-glass'):
            config = replace(config, 'ndkVersion = "26.3.11579264"', f'ndkVersion = "{ndk}"')
            config = replace(config, 'version = "3.22.1"', f'version = "{cmake}"')
        if mod == 'app':
            if 'isMinifyEnabled = true' not in config:
                raise ValueError('не найден включённый R8')
            config = replace(config, 'signingConfig = signingConfigs.getByName("release")', 'signingConfig = null')
        files[name] = config
    # Не разыменовывать ссылки и не переносить состояние IDE, SDK или ключи.
    deny = shutil.ignore_patterns('.git', '.gradle', '.kotlin', '.idea', '.cxx',
                                  '.externalNativeBuild', 'build', 'local.properties',
                                  'keystore.properties', 'signing.properties', '*.jks',
                                  '*.keystore', '*.p12', '*.pfx', '*.pem', '*.key',
                                  '*.apk', '*.aab', '.env', '.env.*')
    def exclude(path, names):
        return set(deny(path, names)) | {n for n in names if (Path(path)/n).is_symlink()}
    shutil.copytree(src, dest, ignore=exclude, symlinks=True)
    for name, config in files.items():
        path = dest/name
        if not path.is_file() or path.is_symlink() or dest not in path.resolve().parents:
            raise ValueError(f'некорректный путь: {name}')
        path.write_text(config)
    print(f'Профиль Release (без подписи), R8 обязателен: {dest}')


if __name__ == '__main__':
    if len(sys.argv) != 5:
        raise SystemExit('prepare-lmg.py ИСХОДНИКИ НОВЫЙ_КАТАЛОГ CMAKE NDK')
    prepare(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4],
            os.environ.get('SPACEWAR_HEAP_MB', '4096'))

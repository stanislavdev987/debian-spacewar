#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Two isolated aarch64 virt boot tests using the real probe.img kernel and initrd."""
import argparse
import gzip
import hashlib
import json
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

PAGE = 4096
MAX_IMAGE = 96 << 20
MAX_RAW = 256 << 20
POS = "RAM PROBE / no filesystem mounted from storage"
OK = "SPACEWAR: End of probe"
BAD = "SPACEWAR: wrong-dtb"


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_small(path, limit=MAX_IMAGE):
    check(path.is_file() and 0 < path.stat().st_size <= limit, "Размер/тип " + path.name)
    return path.read_bytes()


def gunzip(data):
    from io import BytesIO
    with gzip.GzipFile(fileobj=BytesIO(data)) as f:
        out = f.read(MAX_RAW + 1)
    check(len(out) <= MAX_RAW, "Слишком большой Image")
    return out


def boot_parts(k, out):
    """Check that the two binaries from the parsed Android container are the expected inputs."""
    image = read_small(out / 'probe.img')
    rd = read_small(out / 'initrd-probe.gz')
    sums = {}
    for row in read_small(out / 'SHA256SUMS.boot', 16384).decode('ascii').splitlines():
        digest, name = row.split()
        check(name not in sums and re.fullmatch('[a-f0-9]{64}', digest), 'SHA256SUMS.boot')
        sums[name] = digest
    for name, blob in [('probe.img', image), ('initrd-probe.gz', rd)]:
        check(sums.get(name) == sha(blob), 'Несовпадение SHA256: ' + name)
    check(len(image) >= PAGE and image[:8] == b'ANDROID!', 'Не Android boot')
    kern, _, size, _, second, _, _, page, hdr = struct.unpack_from('<9I', image, 8)
    dsize = struct.unpack_from('<I', image, 1648)[0]
    dtb = read_small(k / 'spacewar.dtb', 1 << 20)
    check((hdr, page, second, dsize) == (2, PAGE, 0, len(dtb)), 'Заголовок boot v2')
    end = PAGE + kern
    rstart = (end + PAGE - 1) & -PAGE
    rdend = rstart + size
    dstart = (rdend + PAGE - 1) & -PAGE
    check(kern > dsize and rdend < len(image) and dstart + dsize <= len(image),
          'Границы секций boot v2')
    check(image[end-dsize:end] == dtb == image[dstart:dstart+dsize], 'Обе копии DTB')
    check(image[rstart:rdend] == rd, 'Не совпал initramfs из boot v2')
    check(b'spacewar.mode=probe' in image[:PAGE], 'Неверный профиль boot')
    raw = gunzip(image[PAGE:end-dsize])
    orig = gunzip(read_small(k / 'Image.gz'))
    check(len(raw) >= 64 and raw[56:60] == b'ARM\x64' and
          struct.unpack_from('<Q', raw, 16)[0] == len(raw) and
          raw.startswith(orig) and not any(raw[len(orig):]), 'Несовпадение Image + нулевое заполнение')
    version = read_small(k / 'kernel.release', 256).decode('ascii').strip()
    check(re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+-spacewar[0-9]+', version), 'kernel.release')
    return raw, rd, version


def result(log, matched, version):
    """Require ordered success/denial and an actual QEMU guest shutdown message."""
    log = log.replace('\r', '')
    down = re.search(r'(?m)^\[[^\]\n]+\]\s+reboot: Power down\s*$', log)
    check(down and not re.search(r'Kernel panic|Unable to mount root fs|\bOops:', log),
          'Гость не завершился штатно')
    good_banner = 'Spacewar Debian 13 / ' + version + ' / probe'
    if matched:
        needles = [good_banner, POS, 'DRM:', 'USB roles:', 'Power:', OK]
        pos = -1
        for needle in needles:
            pos = log.find(needle, pos+1)
            check(0 <= pos < down.start(), 'Не пройдено: ' + needle)
        check(BAD not in log and 'Checking /dev/' not in log and 'root-not-found' not in log and 'Check /mod/' not in log,
              'Неверная ветка RAM probe')
    else:
        check(0 <= log.find(BAD) < down.start(), 'Ожидался отказ по DTB')
        check(not any(s in log for s in (POS, OK, good_banner, 'Checking /dev/')), 'Ошибочный DTB допущен')


def fdt_get(path):
    return subprocess.check_output(['fdtget', '-t', 's', str(path), '/', 'compatible'],
                                   text=True, timeout=15).split()


def launch(cmd, log, timeout):
    with open(log, 'xb') as f:
        subprocess.run(cmd, check=True, stdout=f, stderr=subprocess.STDOUT, timeout=timeout)


def run(args):
    for tool in ('qemu-system-aarch64', 'fdtget', 'fdtput'):
        check(shutil.which(tool), 'Не установлен ' + tool)
    raw, rd, version = boot_parts(args.kernel_out, args.boot_out)
    args.logdir.mkdir(mode=0o700, parents=True, exist_ok=False)
    base = ['qemu-system-aarch64', '-accel', 'tcg', '-cpu', 'cortex-a72',
            '-m', '768', '-smp', '2', '-nodefaults', '-display', 'none',
            '-serial', 'stdio', '-monitor', 'none', '-nic', 'none', '-no-reboot']
    if args.bios_dir:
        base += ['-L', str(args.bios_dir.resolve(strict=True))]
    with tempfile.TemporaryDirectory(prefix='spacewar-probe-') as name:
        d = Path(name)
        img, initrd = d / 'Image', d / 'initrd.gz'
        img.write_bytes(raw)
        initrd.write_bytes(rd)
        wrong, match = d / 'wrong.dtb', d / 'synthetic-compatible.dtb'
        launch(base + ['-machine', f'virt,gic-version=3,dumpdtb={wrong}'],
               args.logdir / 'qemu-dumpdtb.log', 20)
        orig_compat = fdt_get(wrong)
        check(orig_compat == ['linux,dummy-virt'], 'Ожидался только linux,dummy-virt')
        # Pack QEMU's sparse 1 MiB dump and keep its compatibility unchanged.
        subprocess.run(['fdtput', '-t', 's', str(wrong), '/', 'compatible', *orig_compat],
                       check=True, timeout=15)
        shutil.copyfile(wrong, match)
        subprocess.run(['fdtput', '-t', 's', str(match), '/', 'compatible', *orig_compat,
                        'nothing,spacewar'], check=True, timeout=15)
        check(fdt_get(match) == orig_compat + ['nothing,spacewar'], 'Подготовка тестовой DT')
        for label, dtb, matched in [('wrong-dtb', wrong, False), ('test-compatible-dtb', match, True)]:
            logfile = args.logdir / (label + '.log')
            launch(base + ['-machine', 'virt,gic-version=3', '-dtb', str(dtb), '-kernel',
                           str(img), '-initrd', str(initrd), '-append',
                           'console=ttyAMA0 earlycon=pl011,mmio32,0x09000000 nokaslr rdinit=/init loglevel=8 panic=5'],
                   logfile, 125)
            result(logfile.read_text(encoding='ascii', errors='replace'), matched, version)
            print(label + ': PASS')
    (args.logdir / 'result.json').write_text(json.dumps({
        'platform': 'QEMU aarch64 virt, TCG, no network, no disk',
        'kernel_release': version,
        'kernel_normalized_sha256': sha(raw),
        'initrd_sha256': sha(rd),
        'wrong_dtb_refused': True, 'test_compatible_dtb_ram_probe': True,
        'spacewar_hardware_run': False,
    }, indent=2) + '\n')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('kernel_out', 'boot_out', 'logdir'):
        p.add_argument(name, type=Path)
    p.add_argument('--bios-dir', type=Path)
    args = p.parse_args()
    try:
        run(args)
    except (OSError, EOFError, ValueError, struct.error, subprocess.SubprocessError) as e:
        p.exit(2, f'QEMU probe FAIL: {e}\n')

#!/usr/bin/python3
"""Private, read-only audit of existing signed stock boot/install paths.

Input is a directory of public release files scoped by numeric build. This
never opens target media, boots Android, modifies ext4 or produces an image.
"""
import gzip
import hashlib
import io
import re
import os
import subprocess
import sys
import tarfile
from pathlib import Path

C = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(C))
import baseline
import carrier
import rollback_asset


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def old_cpio(data):
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as gulp:
        cpio = gulp.read(16 << 20)
    require(len(cpio) < 16 << 20, 'Legacy CPIO too large')
    rows = {}
    i = 0
    while i + 110 < len(cpio):
        require(cpio[i:i+6] == b'070701', 'Noncanonical historical CPIO')
        size = int(cpio[i+54:i+62],16)
        n = int(cpio[i+94:i+102],16)
        part = cpio[i+110:i+110+n]
        require(len(part) == n and n > 1 and part.endswith(b'\x00') and b'\x00' not in part[:-1], 'Bad CPIO name')
        start = (i+110+n+3)&~3
        end = start+size
        name = part[:-1].decode('ascii').removeprefix('./')
        if name == 'TRAILER!!!':
            require(not any(cpio[end:]), 'Unrecognized CPIO trailer data')
            return rows
        require(end <= len(cpio) and name not in rows, 'Duplicate historical CPIO entry')
        rows[name] = cpio[start:end]
        i = (end+3)&~3
    raise ValueError('Missing historical CPIO trailer')


def kernel_config(d,p,manifest):
    version = p['abi'].replace('-spacewar', '+spacewar',1)+'-2'
    n = f'linux-image-spacewar-{p["abi"]}_{version}_arm64.deb'
    matches = re.findall(r'(?m)^([a-f0-9]{64})  '+re.escape(n)+r'$',manifest.decode('ascii'))
    with (d/n).open('rb') as f:
        require(len(matches)==1 and hashlib.file_digest(f,'sha256').hexdigest()==matches[0],'Wrong signed kernel package')
    name='./boot/config-'+p['abi']
    # Extraction of a single signed text file, never execute/install package code.
    raw=subprocess.check_output(['/usr/bin/dpkg-deb','--fsys-tarfile',d/n], timeout=30)
    with tarfile.open(fileobj=io.BytesIO(raw)) as t:
        f=t.extractfile(name)
        require(f is not None, 'Missing signed kernel configuration')
        cfg=f.read(1 << 20).decode('ascii').splitlines()
    return {x for x in cfg if re.search(r'CONFIG_(KEXEC|BOOT_CONFIG)',x)}


def run(root):
    pin = (C.parent/'apt/archive-key.asc').read_bytes()
    for p in baseline.catalog():
        if p['number'] not in {9,10,11}:
            continue
        d=root/str(p['number'])
        manifest=(d/'SHA256SUMS').read_bytes()
        with (d/rollback_asset.package_name(p)).open('rb') as f:
            image = rollback_asset.get_assets(p, f.fileno(), manifest,(d/'SHA256SUMS.asc').read_bytes(),pin)
        parsed = carrier.parse_boot(image)
        rows = old_cpio(parsed.ramdisk)
        body = rows['init']; lines = body.splitlines()
        require(rows['mode'].strip()==b'internal' and b'exec switch_root /root /sbin/init' in lines and
                b'[ -d "/root/usr/lib/modules/$(uname -r)" ] || stop modules-version' in lines,
                'Unexpected initial switch_root or installed ABI condition')
        require(re.search(rb'(?mi)^\s*(exec\s+)?[^#\n]*(?:kexec|grub|extlinux|boot\.scr|EFI chain|deploy/roots)',body) is None and
                all(not re.search(r'(?i)kexec|efi|grub|extlinux|boot\.scr|deploy/roots',n) for n in rows),
                'Possible historical kernel/deployment tooling found, audit required')
        cfg=kernel_config(d,p,manifest)
        print(f"SPACEWAR_HISTORICAL_STOCK_CHAIN_EXACT {p['number']} {p['abi']} {p['boot_sha256']} "
              f"init_sha={hashlib.sha256(body).hexdigest()} entries={len(rows)} "
              + ' '.join(sorted(i.replace(' is not set','').replace('# ','-') for i in cfg)))


if __name__ == '__main__':
    if len(sys.argv)!=2:
        raise SystemExit(64)
    run(Path(sys.argv[1]))

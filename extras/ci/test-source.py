#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Воспроизводимость непубличного тестового tar и запрет повреждённого источника."""
import hashlib,runpy,subprocess,tarfile,tempfile
from pathlib import Path
src=runpy.run_path(str(Path(__file__).with_name('source-pack.py')))
with tempfile.TemporaryDirectory() as name:
    base=Path(name); data={}
    for i,origin in enumerate(('source-pack.py','source-index.py')):
        rel='pool/main/e/example/'+origin; f=base/rel;f.parent.mkdir(parents=True,exist_ok=True)
        f.write_bytes(Path(__file__).with_name(origin).read_bytes())
        data[rel]=hashlib.sha256(f.read_bytes()).hexdigest(),f.stat().st_size
    for folder in ('a','b'):
        dest=base/folder;dest.mkdir()
        src['pack'](base,dest,data)
        subprocess.run(['sha256sum','-c','--quiet','SHA256SUMS.debian'],cwd=dest,check=True)
        with tarfile.open(dest/'debian-main-sources.tar.00') as arch:
            assert arch.getnames()==sorted(data)
            for path in data:assert arch.extractfile(path).read()==(base/path).read_bytes()
    assert (base/'a/SHA256SUMS.debian').read_bytes()==(base/'b/SHA256SUMS.debian').read_bytes()
    f.write_bytes(b'wrong')
    assert not src['valid'](f,*data[rel])
print('SOURCES_OK: содержимое tar, повторная упаковка, отрицательная проверка')

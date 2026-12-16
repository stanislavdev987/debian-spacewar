#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Убедиться, что микрокод не попал в готовый модуль."""
import sys, hashlib, subprocess, gzip
from pathlib import Path
p = Path(sys.argv[1])
files = list((p / 'modules').rglob('fts_tp.ko'))
if len(files) != 1:
    sys.exit('Ожидался один драйвер fts_tp.ko')
module = files[0]
fw = 'qcom/sm7325/nothing/spacewar/focaltech_ts_novatek.bin'
if subprocess.check_output(['modinfo','-F','firmware',str(module)],text=True).strip() != fw:
    sys.exit('Путь до микрокода тачскрина изменился')
raw=module.read_bytes()
if bytes.fromhex('04205403dd3fab89edc9e361e3b9cd8abbdac574e2b9e7cafc9cab310c514726') not in raw:
    sys.exit('Контрольный хеш внешней микропрограммы отсутствует')
if len(sys.argv)>2:
    source=Path(sys.argv[2])
    if source.is_file():
        blob=bytes(int(x.strip(),16) for x in source.read_text().split(',') if x.strip())
        if hashlib.sha256(blob).hexdigest()!='04205403dd3fab89edc9e361e3b9cd8abbdac574e2b9e7cafc9cab310c514726':
            sys.exit('Изменился исходный файл микропрограммы')
        if blob in raw or blob in gzip.decompress((p/'Image.gz').read_bytes()):
            sys.exit('Микрокод найден в бинарном файле')
print('fts_tp: загрузка отдельным файлом',fw)

#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Сопоставить закреплённые deb с индексами Debian 13.8 main; сеть не требуется."""
from pathlib import Path
from collections import defaultdict
import lzma,hashlib,sys,re
P='5b9a010e6730e4019e90fcb81c92ad59f061955890d691b7d111637d3f8d3dab'
S='b449439c113900c8607c1005f7a1ec0704d0f3b7376ba312b2150c79e4e4e06c'
repo=Path(__file__).resolve().parents[2]

def chunks(file,digest):
    blob=Path(file).read_bytes()
    if hashlib.sha256(blob).hexdigest()!=digest:raise ValueError('Неверный индекс')
    for section in lzma.decompress(blob).decode('utf-8').split('\n\n'):
        if section:yield section

def fields(s):
    data={}
    for line in s.splitlines():
        if line.startswith((' ','\t')):
            data[key]+='\n'+line.strip()
        elif ':' in line:
            key,val=line.split(':',1)
            data[key]=val.strip()
    return data

def index(binary,source):
    locked={s.split()[1]:s.split()[0] for t in (repo/'base/packages.sha256', repo/'extras/packages.sha256') for s in t.read_text().splitlines()}
    if len(locked)!=880:raise ValueError('Нужны все зафиксированные пакеты')
    sources=defaultdict(set)
    for s in chunks(binary,P):
        m=re.search(r'^Filename: (\S+)$',s,re.M)
        if not m or m[1] not in locked:continue
        d=fields(s)
        if d['SHA256']!=locked.pop(m[1]):raise ValueError('Проверка SHA-256 deb')
        n=d['Package'];v=d['Version']
        if 'Source' in d:
            src=re.fullmatch(r'([A-Za-z0-9.+-]+)(?: \(([^()]+)\))?',d['Source'])
            name,sv=src.groups()
        else:name,sv=n,None
        sources[name,sv or v].add(n)
        for key in ('Built-Using','Static-Built-Using'):
            if d.get(key):
                for ref in d[key].split(','):
                    m=re.fullmatch(r'([A-Za-z0-9.+-]+) \(= ([^() ]+)\)',ref.strip())
                    if m is None:raise ValueError('Исходные зависимости: '+ref)
                    sources[m.groups()].add(n+':'+key)
    if locked:raise ValueError('Нет бинарных пакетов в официальном индексе')
    rows=[];missing=set(sources)
    for s in chunks(source,S):
        name=s.splitlines()[0][9:]
        version=re.search(r'^Version: (\S+)$',s,re.M)
        if not version or (name,version[1]) not in missing:continue
        d=fields(s)
        k=(d['Package'],d['Version']);missing.remove(k)
        for row in d['Checksums-Sha256'].splitlines():
            if not row:continue
            sha,size,f=row.split()
            rows.append((*k,sha,size,d['Directory']+'/'+f,','.join(sorted(sources[k]))))
    if missing:
        for k in sorted(missing):print(k,sorted(sources[k]),file=sys.stderr)
        raise ValueError('Не все исходные пакеты найдены')
    return 'source\tversion\tsha256\tbytes\tpath\tdeb\n'+''.join('\t'.join(s)+'\n' for s in sorted(rows))
if __name__=='__main__':
    if len(sys.argv)!=3:sys.exit('source-index.py Packages.xz Sources.xz > Debian-Sources.tsv')
    sys.stdout.write(index(*sys.argv[1:]))

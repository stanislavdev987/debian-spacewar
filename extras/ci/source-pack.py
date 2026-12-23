#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Собирает проверяемые исходники Debian main только по явной команде. Ничего не устанавливает."""
import argparse,csv,hashlib,subprocess,re,sys,tarfile,tempfile,shutil,os,urllib.parse,concurrent.futures
from pathlib import Path
INDEX=Path(__file__).with_name('Debian-Sources.tsv')
DIGEST='31725f97d4bedbeb3a74c3ca1c1a81e806bcc111f98391653c83db32d0d309fc'
REPO=INDEX.resolve().parents[2]
def check(ok,msg):
    if not ok:raise ValueError(msg)

def load():
    check(hashlib.sha256(INDEX.read_bytes()).hexdigest()==DIGEST,'Повреждён индекс исходников')
    with INDEX.open() as f: rows=list(csv.DictReader(f,delimiter='\t'))
    binaries={s.split()[1].rsplit('/',1)[1].split('_')[0] for t in (REPO/'base/packages.sha256', REPO/'extras/packages.sha256') for s in t.read_text().splitlines()}
    check(len(binaries)==880 and binaries=={b for row in rows for b in row['deb'].split(',') if ':' not in b},'Несовпадение пакетов Debian')
    unique={}
    for row in rows:
        rel=row['path'];v=(row['sha256'],int(row['bytes']))
        check(re.fullmatch(r'pool/main/[.A-Za-z0-9+~/_-]+',rel) and '..' not in rel.split('/') and '//' not in rel, 'Некорректный адрес источника')
        check(re.fullmatch(r'[0-9a-f]{64}',v[0]) and v[1]>0,'Некорректный размер или SHA')
        check(unique.setdefault(rel,v)==v,'Конфликт имён источников')
    count=len(set((r['source'],r['version']) for r in rows))
    check(len(unique)==1904 and count==601,'Нарушена полнота индекса')
    print('Debian main: 880 deb →',count,'исходных версий,',len(unique),'разных файлов,',sum(x[1] for x in unique.values()),'байт',flush=True)
    return unique

def valid(src,sha,size):
    if not src.is_file() or src.stat().st_size!=size or src.is_symlink():return False
    h=hashlib.sha256()
    with src.open('rb') as f:
        for chunk in iter(lambda:f.read(1<<20),b''):h.update(chunk)
    return h.hexdigest()==sha

def one(work,row):
    rel,(sha,size)=row
    f=work/rel;f.parent.mkdir(parents=True,exist_ok=True)
    for mirror in ('https://deb.debian.org/debian/','https://snapshot.debian.org/archive/debian/20261215T000000Z/','https://snapshot.debian.org/archive/debian/20261124T000000Z/'):
        url=mirror+urllib.parse.quote(rel,safe='/+~')
        ret=subprocess.run(['curl','--proto','=https','--proto-redir','=https','--max-filesize',str(size),'--max-time','600','--retry','3','-fsSL','-o',str(f),url])
        if ret.returncode==0 and valid(f,sha,size):return
    raise RuntimeError('Не получен проверенный исходник: '+rel)

def pack(base,dest,unique):
    # Ровно по 390 МиБ, за исключением последней части. Там нет собственных ключей владельца.
    with subprocess.Popen(['split','-b','390M','--numeric-suffixes=0','-',str(dest/'debian-main-sources.tar.')],stdin=subprocess.PIPE) as proc:
        with proc.stdin,tarfile.open(fileobj=proc.stdin,mode='w|',format=tarfile.GNU_FORMAT) as tar:
            for rel,(sha,size) in sorted(unique.items()):
                f=base/rel
                check(valid(f,sha,size),'Неверная сумма перед добавлением: '+rel)
                info=tarfile.TarInfo(rel);info.size=size;info.mode=0o644
                with f.open('rb') as handle:tar.addfile(info,handle)
        check(proc.wait()==0,'Ошибка разбиения tar')
    shutil.copyfile(INDEX,dest/INDEX.name)
    files=sorted(dest.iterdir())
    with (dest/'SHA256SUMS.debian').open('x') as out:
        for f in files:
            with f.open('rb') as handle:
                h=hashlib.sha256()
                for chunk in iter(lambda:handle.read(1<<20),b''):h.update(chunk)
                out.write(h.hexdigest()+'  '+f.name+'\n')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check',action='store_true',help='Проверить индекс без сети')
    mode.add_argument('--download',type=Path,help='Скачать и разделить исходники в новом каталоге (нужно около 5 ГиБ)')
    args=parser.parse_args()
    table=load()
    if args.check:return
    dest=args.download.absolute()
    check(not dest.exists() and not dest.is_symlink(),'Нужен новый каталог')
    check(shutil.disk_usage(dest.parent).free>=5*1024**3,'Нужно 5 ГиБ свободного места')
    dest.mkdir()
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda row:one(Path(tmp),row),table.items()))
        pack(Path(tmp),dest,table)
    print('Комплект исходных пакетов проверен. Не публикуйте без проверки условий лицензирования.')

if __name__=='__main__':main()

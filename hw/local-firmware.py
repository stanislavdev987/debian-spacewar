#!/usr/bin/env python3
"""Закрытый локальный пакет Spacewar. Не использовать в публичном CI."""
import argparse
from hashlib import sha1, sha256
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile

HERE=Path(__file__).resolve().parent
REV="cc01a8900344afb8a8e254f7bb607d1b4affeb3c"
DEBIAN={
    "firmware-qcom-soc":"793d3b514e6d79644a2fa8ce97abc82570b8db3d17c2f723708841c9affb151f",
    "firmware-atheros":"8387a45e9307052858185620ab30efebbf9660b072d6c8309673bf112e291f35"
}

def check(ok, msg):
    if not ok:
        raise ValueError(msg)

def output(root,relpath,content):
    path=root/relpath
    check(path.resolve().is_relative_to(root.resolve()) and not path.is_symlink(), "Неверный путь: "+relpath)
    path.parent.mkdir(exist_ok=True,parents=True)
    with path.open('xb') as f:
        f.write(content)
    path.chmod(0o644)

def from_owner(source, dest):
    for line in (HERE/'firmware-tree.lock').read_text().splitlines():
        gid, size, name = line.split(' ',2)
        check(name.startswith(('lib/firmware/qcom/sm7325/nothing/spacewar/',
                              'lib/firmware/postmarketos/ath11k/WCN6750/hw1.0/',
                              'usr/share/qcom/sm7325/Nothing/spacewar/')),name)
        p=source/name
        check(not p.is_symlink() and p.resolve().is_relative_to(source.resolve()) and
              p.is_file() and p.stat().st_size==int(size), "Нет штатного файла или другая версия: "+name)
        buf=p.read_bytes()
        check(sha1(f'blob {size}\0'.encode()+buf).hexdigest()==gid,"Файл не совпадает с опорным деревом: "+name)
        if name.startswith('lib/'):
            name='usr/'+name.replace('firmware/postmarketos/','firmware/updates/')
        output(dest,name,buf)

def from_debs(source,dest):
    # Не выполнять управляющие сценарии Debian. Разбирается только data.tar.
    for pkg, hashed in DEBIAN.items():
        src=source/f'{pkg}_20250410-2_all.deb'
        check(src.is_file() and not src.is_symlink(), "Не найден "+str(src))
        h=sha256()
        with src.open('rb') as deb:
            while chunk:=deb.read(1024*1024): h.update(chunk)
        check(h.hexdigest()==hashed,"Неверная контрольная сумма "+src.name)
        files={}
        for line in (HERE/'firmware-debian.lock').read_text().splitlines():
            p,digest,path=line.split(' ',2)
            if p==pkg: files[path]=digest
        with subprocess.Popen(['dpkg-deb','--fsys-tarfile',str(src)],stdout=subprocess.PIPE) as proc:
            try:
                with tarfile.open(fileobj=proc.stdout,mode='r|') as ar:
                    for m in ar:
                        rel=m.name.removeprefix('./')
                        if rel not in files: continue
                        check(m.isreg() and m.size<8*1024*1024,"Неожиданный файл в "+pkg)
                        data=ar.extractfile(m).read()
                        check(sha256(data).hexdigest()==files.pop(rel),"Повреждён "+rel)
                        if rel.startswith('usr/lib/firmware/'):
                            rel=rel.replace('firmware/','firmware/updates/',1)
                        else:
                            rel='usr/share/doc/spacewar-firmware-local/'+pkg+'.copyright'
                        output(dest,rel,data)
                while proc.stdout.read(1024*1024): pass
            finally:
                proc.stdout.close()
            check(proc.wait()==0 and not files,"Не удалось проверить "+pkg)

def stage(source,debs,root,deb=None):
    check(not os.environ.get('CI') and not os.environ.get('GITHUB_ACTIONS'), "Отключено в CI")
    check(root.is_dir() and root.resolve()!=Path('/'),"ROOT должен быть локальным каталогом образа, не /")
    with tempfile.TemporaryDirectory() as tmp:
        package=Path(tmp)/'payload'
        package.mkdir()
        from_owner(source,package)
        from_debs(debs,package)
        checks=''.join(f'{sha256(f.read_bytes()).hexdigest()}  {f.relative_to(package)}\n'
                       for f in sorted(package.rglob('*')) if f.is_file())
        output(package,'usr/share/doc/spacewar-firmware-local/SHA256SUMS',checks.encode())
        control=f"""Package: spacewar-firmware-local
Version: 3+{REV[:12]}+20250410-2
Architecture: arm64
Maintainer: Spacewar local build <root@localhost>
Section: non-free-firmware/kernel
Priority: optional
Description: Spacewar firmware, local use only. Do not distribute.
"""
        if deb:
            check(not deb.exists() and not deb.is_symlink(),"Выходной .deb уже существует")
            output(package,'DEBIAN/control',control.encode())
            for d in [package, *(x for x in package.rglob('*') if x.is_dir())]: d.chmod(0o755)
            subprocess.run(['dpkg-deb','--root-owner-group','-Zzstd','--build',package,deb],check=True)
            deb.chmod(0o600)
        # Не следовать по симлинкам наружу и не перезаписывать живую установку.
        entries = [p for p in (package/'usr').rglob('*') if p.is_file()]
        for p in entries:
            target=root/p.relative_to(package)
            check(not target.exists() and not target.is_symlink() and target.resolve().is_relative_to(root.resolve()),"Конфликт: "+str(target))
        for p in entries:
            output(root,str(p.relative_to(package)),p.read_bytes())
        print(f'Проверено и добавлено {len(entries)} файлов. Не публикуйте образ или пакет.')

if __name__=='__main__':
    os.umask(0o022)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('owner_tree',type=Path)
    parser.add_argument('root',type=Path)
    parser.add_argument('--debs',type=Path,required=True)
    parser.add_argument('--deb',type=Path)
    args=parser.parse_args()
    try:
        stage(args.owner_tree,args.debs,args.root,args.deb)
    except (ValueError,OSError,subprocess.CalledProcessError) as e:
        parser.error(str(e))

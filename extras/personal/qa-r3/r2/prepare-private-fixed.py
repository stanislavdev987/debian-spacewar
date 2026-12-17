#!/usr/bin/env python3
"""Без root: частная копия проверенного образа ext4. Никогда не прошивает телефон."""
from hashlib import sha256
from pathlib import Path
from getpass import getpass
import argparse, os, re, runpy, shutil, struct, subprocess, sys, tempfile, warnings

FW=runpy.run_path(Path(__file__).with_name('local-firmware.py'))
check=FW['check']
ENV={**os.environ,'LC_ALL':'C'}
MAX=4*1024*1024

def digest(file):
    h=sha256()
    with file.open('rb') as f:
        while b:=f.read(MAX): h.update(b)
    return h.hexdigest()

def verified_copy(source, target, expected):
    check(re.fullmatch('[a-f0-9]{64}',expected),'Нужен SHA-256 исходного несжатого образа.')
    check(source.is_file() and not source.is_symlink(),'Нужен обычный несмонтированный файл, не устройство.')
    with source.open('rb') as inp:
        inp.seek(1024)
        sb=inp.read(1024)
        check(sb[56:58]==b'\x53\xef' and sb[120:136]==b'SPACEDEB13'.ljust(16,b'\0'),
              'Нужен RAW ext4 с меткой SPACEDEB13.')
        check(struct.unpack_from('<I',sb,24)[0]==2 and
              struct.unpack_from('<I',sb,4)[0]*4096==os.fstat(inp.fileno()).st_size,
              'Неполный образ или не тот размер блока.')
        h=sha256(); inp.seek(0)
        with target.open('xb') as out:
            os.fchmod(out.fileno(),0o600)
            while b:=inp.read(MAX):
                h.update(b)
                if b.count(0)==len(b): out.seek(len(b),1)
                else: out.write(b)
            out.truncate()
        check(h.hexdigest()==expected,'Не совпала сумма исходной ФС. Изменения не применены.')
    inspect(target)

def inspect(image):
    subprocess.run(['e2fsck','-f','-n',str(image.resolve())],env=ENV,check=True)
    tag='/etc/spacewar-release'
    paths=stat_paths(image.parent,image,('/etc',tag))
    check(paths['/etc'] and paths['/etc'][1]=='directory' and
          paths[tag] and paths[tag][1]=='regular','Идентификатор Debian Spacewar не обычный файл.')
    check(batch(image.parent,image,['cat '+tag]).splitlines()==['debugfs: cat '+tag,'SPACEDEB13'],
          'Нет идентификатора Debian Spacewar в /etc/spacewar-release.')

def password():
    with warnings.catch_warnings():
        warnings.simplefilter('error',Warning)
        first=getpass('Новый пароль spacewar (не от других сервисов): ')
        check(10<=len(first.encode())<=128 and first.strip() and
              not any(c in first for c in '\n\r\0'),'Введите от 10 до 128 байт.')
        check(first==getpass('Повторите пароль: '),'Пароли различаются.')
    p=subprocess.run(['openssl','passwd','-6','-stdin'],input=(first+'\n').encode(),
                     stdout=subprocess.PIPE,check=True).stdout.strip()
    check(re.fullmatch(rb'\$6\$[a-zA-Z0-9./]{1,16}\$[a-zA-Z0-9./]{86}',p),
          'openssl вернул неожиданный формат. Нужен SHA-512 crypt.')
    return p+b'\n'

def _debugfs(work,image,commands,write=False):
    p=subprocess.run(['debugfs']+(['-w'] if write else [])+['-f','-',str(image.resolve())],
                     input='\n'.join(commands)+'\n',text=True,cwd=work,capture_output=True,env=ENV,check=True)
    errors=[s.strip() for s in p.stderr.splitlines() if s.strip() and
            not re.fullmatch(r'debugfs [0-9][A-Za-z0-9.+_-]* \([^()]+\)',s.strip())]
    return p.stdout,errors

def batch(work,image,commands,write=False):
    stdout,errors=_debugfs(work,image,commands,write)
    check(not errors,'debugfs: '+'; '.join(errors[:3]))
    return stdout

def stat_paths(work,image,names):
    """Read types by absolute path, never interpreting a write diagnostic as success."""
    names=list(names)
    check(len(set(names))==len(names) and all(re.fullmatch(r'/[a-zA-Z0-9._+/-]+',n) for n in names),
          'Недопустимые или повторные пути ext4')
    stdout,errors=_debugfs(work,image,['stat '+n for n in names])
    missing=set()
    for err in errors:
        m=re.fullmatch(r'(/[a-zA-Z0-9._+/-]+): File not found by ext2_lookup',err)
        # A wrong-type parent may make descendants fail stat. That diagnostic
        # is not ENOENT and must not permit any write.
        check(m and m[1] in names and m[1] not in missing,'debugfs: '+err)
        missing.add(m[1])
    headers=list(re.finditer(r'^debugfs: stat (/[a-zA-Z0-9._+/-]+)[ \t]*$',stdout,re.M))
    prefix=stdout[:headers[0].start()] if headers else stdout
    check([m[1] for m in headers]==names and not prefix.strip(),
          'Неполный или неизвестный вывод debugfs stat')
    result={}
    for i,h in enumerate(headers):
        body=stdout[h.end():headers[i+1].start() if len(headers)>i+1 else len(stdout)].strip()
        name=h[1]
        if name in missing:
            check(not body,'Противоречивый вывод debugfs: '+name)
            result[name]=None
            continue
        meta=re.match(r'Inode:\s+(\d+)\s+Type:\s+(\w+)\s+Mode:\s+([0-7]{4})\b',body)
        owner=re.search(r'^User:\s+(\d+)\s+Group:\s+(\d+)\b',body,re.M)
        links=re.search(r'^Links:\s+(\d+)\b',body,re.M)
        check(meta and owner and links,'Не распознаны атрибуты debugfs: '+name)
        result[name]=(*meta.groups(),*owner.groups(),links[1])
    return result

def inject(work,image,grow,hash_bytes):
    # Только наш закрытый временный каталог, не произвольное дерево пользователя.
    files=work/'payload'
    FW['output'](files,'root/spacewar-login.hash',hash_bytes)
    (files/'root/spacewar-login.hash').chmod(0o600)
    if grow: FW['output'](files,'etc/spacewar-grow-userdata',b'')
    paths={}
    for p in sorted(files.rglob('*')):
        rel=p.relative_to(files).as_posix()
        check(not p.is_symlink() and re.fullmatch('[a-zA-Z0-9._+/-]+',rel),'Недопустимый путь')
        check(p.is_dir() or (p.is_file() and p.stat().st_nlink==1),'Требуется каталог или обычный файл без ссылок.')
        paths['/'+rel]=p
    before=stat_paths(work,image,paths)
    writes=[]; dumps=[]; expected=[]
    dirs={}
    for name,p in paths.items():
        old=before[name]
        if p.is_dir():
            check(old is None or old[1]=='directory','Путь ext4 не каталог: '+name)
            if old is None:
                writes.append('mkdir '+name)
                for k,v in [('uid',0),('gid',0),('mode','040755')]:
                    writes.append(f'set_inode_field {name} {k} {v}')
            dirs[name]=old
            continue
        check(old is None,'Файл в ext4 уже существует; перезапись запрещена: '+name)
        rel=name[1:]
        perm='0600' if rel=='root/spacewar-login.hash' else '0644'
        writes.append(f'write payload/{rel} {name}')
        for k,v in [('uid',0),('gid',0),('mode','010'+perm)]:
            writes.append(f'set_inode_field {name} {k} {v}')
        dst='check'+str(len(expected))
        dumps.append(f'dump {name} {dst}')
        expected.append((name,perm,work/dst,p))
    batch(work,image,writes,True)
    after=stat_paths(work,image,paths)
    for name,old in dirs.items():
        new=after[name]
        check(new and (new[:5]==old[:5] if old else new[1:5]==('directory','0755','0','0')),
              'Ошибка проверки каталога ext4: '+name)
    batch(work,image,dumps)
    for name,perm,saved,original in expected:
        row=after[name]
        check(row and row[1:]==('regular',perm,'0','0','1'),'Ошибка прав или владельца: '+name)
        check(saved.is_file() and not saved.is_symlink() and digest(saved)==digest(original),
              'Ошибка проверки '+original.name)
    inspect(image)

def prepare(args):
    check(not os.environ.get('CI') and not os.environ.get('GITHUB_ACTIONS'),'Только локальная сборка.')
    for tool in ('e2fsck','debugfs','openssl','dpkg-deb'):
        check(shutil.which(tool), 'Не найден '+tool)
    out=args.out.resolve()
    check(not args.out.is_symlink() and not out.exists(),'--out должен указывать НОВЫЙ приватный каталог.')
    out.mkdir(mode=0o700)
    try:
        check(not out.stat().st_mode & 0o077,'Каталог доступен другим. Используйте личный каталог Linux/Termux.')
        with tempfile.TemporaryDirectory(dir=out) as d:
            work=Path(d); image=work/'private.img'
            verified_copy(args.image,image,args.sha256)
            target=work/'payload'; target.mkdir()
            package=work/'spacewar-firmware-local.deb' if args.deb else None
            FW['stage'](args.owner_tree,args.debs,target,package)
            inject(work,image,args.grow,password())
            checks=digest(image)+'  rootfs.img\n'
            if package: checks+=digest(package)+'  '+package.name+'\n'
            (out/'SHA256SUMS.private').write_text(checks)
            if package: package.rename(out/package.name)
            image.rename(out/'rootfs.img')
            print(checks,'Это закрытый образ с хешем пароля и firmware. Не пересылайте его.')
    except BaseException:
        if not any(out.iterdir()): out.rmdir()
        raise

if __name__=='__main__':
    os.umask(0o077)
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('image',type=Path)
    ap.add_argument('sha256')
    ap.add_argument('owner_tree',type=Path)
    ap.add_argument('--out',required=True,type=Path)
    ap.add_argument('--debs',required=True,type=Path)
    ap.add_argument('--deb',action='store_true',help='Создать также пакет для локальной регистрации firmware в dpkg.')
    ap.add_argument('--grow',action='store_true',help='Запросить увеличение ФС только для внутреннего userdata.')
    try: prepare(ap.parse_args())
    except (OSError,ValueError,subprocess.CalledProcessError,Warning) as e:
        ap.error(str(e))

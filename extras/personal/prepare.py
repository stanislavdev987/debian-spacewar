#!/usr/bin/env python3
"""Подготовить персональный образ в Termux/Linux без root, mount, ADB и fastboot."""
import argparse
import os
from pathlib import Path
import platform
import re
import runpy
import shlex
import shutil
import stat
import struct
import subprocess as sp
import sys
import tarfile
import tempfile
from hashlib import sha256

HERE=Path(__file__).resolve().parent
HW=HERE.parents[1]/'hw'
HEX=r'[0-9a-f]{64}'
MiB=1<<20
GiB=1<<30
CHUNK=4*MiB

def check(ok,why):
    if not ok:
        raise ValueError(why)

def regular(path):
    check(not path.is_symlink() and path.is_file(),f'Нужен обычный файл, не устройство и не симлинк: {path}')
    return path

def digest(path):
    h=sha256()
    with regular(path).open('rb') as f:
        for b in iter(lambda: f.read(CHUNK), b''): h.update(b)
    return h.hexdigest()

def validate_dir(path,termux):
    path=path.absolute()
    check(path.is_dir() and not path.is_symlink(),f'Требуется существующий каталог без симлинка: {path}')
    path=path.resolve()
    home=Path.home().resolve()
    check(not termux or (path.is_relative_to(home) and str(home).startswith(('/data/data/','/data/user/'))),
          'На Android каталог работы должен быть внутри закрытого $HOME Termux, не в ~/storage или /sdcard.')
    check(path != Path('/'),'Укажите рабочий каталог, не /')
    return path

def host(path,commands):
    check(sys.version_info>=(3,10) and sys.maxsize>2**32,'Нужен 64-битный Python 3.10+')
    env=dict(os.environ)
    termux=(sys.platform=='android' or callable(getattr(sys,'getandroidapilevel',None))
            or bool(env.get('TERMUX_VERSION')) or env.get('PREFIX','').startswith(('/data/data/', '/data/user/')))
    path=validate_dir(path,termux)
    check(not termux or platform.machine() in ('aarch64','arm64'),'Honor: ожидается 64-битный aarch64 Termux')
    if termux:
        prefix=Path(env.get('PREFIX','/nonexistent')).resolve()
        b=prefix/'bin'
        check(str(prefix).startswith(('/data/data/','/data/user/')) and b.is_dir(),
              'Запустите прямо в обычной сессии Termux, нужен нативный $PREFIX/bin (не PRoot).')
        check(all((b/x).is_file() and (b/x).resolve().is_relative_to(prefix) for x in commands),
              'Не все инструменты из $PREFIX. Установите: pkg install python e2fsprogs openssl-tool dpkg curl zstd coreutils')
        env['PATH']=str(b)+os.pathsep+env.get('PATH','')
    else:
        check(sys.platform.startswith('linux'),'Нужен Linux или нативный Termux на Android.')
        env['PATH']=env.get('PATH','')+os.pathsep+'/usr/sbin:/sbin'
    missing=[x for x in commands if shutil.which(x,path=env.get('PATH')) is None]
    check(not missing,'Отсутствуют инструменты: '+', '.join(missing))
    env.update(TMPDIR=str(path),LC_ALL='C')
    return path,env,termux

def load_upstream(env):
    # Основной hw/ остаётся неизменным. Все подпроцессы и staging берут проверенное окружение.
    os.environ.update(env)
    tempfile.tempdir=None
    return runpy.run_path(str(HW/'prepare-private.py'))

def read_hashes(path):
    rows={}
    check(regular(path).stat().st_size<=MiB,'Слишком большой манифест')
    for line in path.read_text(encoding='ascii').splitlines():
        m=re.fullmatch(r'('+HEX+r') [ *]([A-Za-z0-9_.+-]+)',line)
        check(m is not None,f'Неверный формат манифеста: {path}')
        h,name=m.groups()
        check(name not in ('.','..') and name not in rows,'Недопустимый или повторный путь')
        rows[name]=h
    check(rows,'Пустой манифест')
    return rows

def part_inputs(files,manifest):
    rows=read_hashes(manifest)
    names=sorted(x for x in rows if re.fullmatch(r'rootfs\.img\.zst\.\d{2}',x))
    single='rootfs.img.zst'
    if single in rows:
        check(not names,'В манифесте одновременно целый архив и части')
        names=[single]
    else:
        check(0<len(names)<=99 and names==[f'rootfs.img.zst.{i:02d}' for i in range(len(names))],
              'Ожидаются последовательные части rootfs.img.zst.00, .01, … без пропусков.')
    paths=[]
    for name in names:
        p=regular(files/name)
        check(digest(p)==rows[name],'Не совпала сумма части '+name)
        paths.append(p)
    return paths

def extent(sb):
    check(len(sb)>=136 and sb[56:58]==b'\x53\xef' and sb[120:136]==b'SPACEDEB13'.ljust(16,b'\0'),
          'Ожидался ext4 SPACEDEB13')
    lo,=struct.unpack_from('<I',sb,4); log,=struct.unpack_from('<I',sb,24)
    hi,=struct.unpack_from('<I',sb,0x150)
    n=(lo | (hi<<32))*4096
    check(log==2 and 8*MiB<=n<=64*GiB,'Некорректный для этого профиля размер ext4 или блока')
    return n

def sparse(source,target,want):
    first=source.read(2048)
    check(len(first)==2048,'Короткий заголовок')
    wanted=extent(first[1024:])
    h=sha256(first); count=len(first)
    with target.open('xb') as f:
        os.fchmod(f.fileno(),0o600)
        f.write(first)
        while b:=source.read(CHUNK):
            count+=len(b)
            check(count<=wanted,'Данные после конца ext4')
            if b.count(0)==len(b): f.seek(len(b),os.SEEK_CUR)
            else: f.write(b)
            h.update(b)
        check(count==wanted,'Неполный ext4')
        check(h.hexdigest()==want,'Не совпала сумма RAW из манифеста')
        f.truncate(count)

def unpack(paths,target,want,env):
    # Катенация без промежуточного RAW, без shell и без промежуточного сжатого архива.
    ps=sp.Popen(['cat','--',*(str(p.resolve()) for p in paths)],stdout=sp.PIPE,env=env)
    try:
        try:
            zs=sp.Popen(['zstd','-q','-d','-c'],stdin=ps.stdout,stdout=sp.PIPE,env=env)
        finally:
            ps.stdout.close()
        try:
            with zs.stdout as src: sparse(src,target,want)
        except BaseException:
            zs.terminate()
            raise
        finally:
            zcode=zs.wait()
        check(zcode==0,'Поток zstd завершился с ошибкой')
    finally:
        if ps.poll() is None: ps.wait()
    check(ps.returncode==0,'Не удалось дочитать части Zstd')

def normal_mode_at(path,expected):
    return stat.S_IMODE(path.stat().st_mode)==expected and path.stat().st_uid==os.getuid()

def probe(a):
    work,env,tx=host(a.work,('mkfs.ext4','e2fsck','debugfs','openssl','dpkg-deb','zstd','cat'))
    core=load_upstream(env)
    with tempfile.TemporaryDirectory(prefix='spacewar-probe-',dir=work) as d:
        d=Path(d)
        check(normal_mode_at(d,0o700),'Файловая система не сохраняет личный каталог 0700')
        check(shutil.disk_usage(d).free>=32*MiB,'Для локального теста нужно не менее 32 МиБ')
        ref=d/'tree'
        for p in ('etc','root','usr/lib','usr/share/doc'): (ref/p).mkdir(parents=True)
        (ref/'root').chmod(0o700)
        firmware=ref/'usr/lib/firmware'
        firmware.mkdir(mode=0o750)
        (firmware/'installed.marker').write_bytes(b'preserve-existing-directory\n')
        (firmware/'installed.marker').chmod(0o644)

        (ref/'etc/spacewar-release').write_text('SPACEDEB13\n')
        orig=d/'ext.img'
        img=d/'copy.img'
        sp.run(['mkfs.ext4','-q','-L','SPACEDEB13','-b','4096','-d',str(ref),str(orig),'16M'],env=env,check=True)
        core['verified_copy'](orig,img,digest(orig))
        check(normal_mode_at(img,0o600),'Копия не получила 0600')
        trial=sp.run(['openssl','passwd','-6','-stdin'],input=os.urandom(24).hex().encode()+b'\n',
                     stdout=sp.PIPE,env=env,check=True).stdout
        check(re.fullmatch(rb'\$6\$[A-Za-z0-9./]{1,16}\$[A-Za-z0-9./]{86}\n',trial),'Нет SHA-512 crypt (-6)')
        payload=d/'payload/usr/lib/firmware/updates/test-fixture'
        payload.mkdir(parents=True)
        (payload/'test.bin').write_bytes(b'FIRMWARE-PROBE\x00\x5a\n')
        kept=core['stat_paths'](d,img,['/usr/lib/firmware'])['/usr/lib/firmware']
        core['inject'](d,img,False,trial)
        check(core['stat_paths'](d,img,['/usr/lib/firmware'])['/usr/lib/firmware'][:5]==kept[:5],
              'Локальная проверка выявила изменение каталога firmware')
        check(core['batch'](d,img,['cat /usr/lib/firmware/installed.marker']).splitlines()[-1]
              =='preserve-existing-directory','Изменились исходные данные в каталоге firmware')

        check(digest(orig)!=digest(img),'debugfs не записал файл только в копию')
        pkgroot=d/'p'
        (pkgroot/'DEBIAN').mkdir(parents=True)
        pkgroot.chmod(0o755)
        (pkgroot/'DEBIAN').chmod(0o755)
        (pkgroot/'DEBIAN/control').write_text('Package: spacewar-probe\nVersion: 0.1\nArchitecture: arm64\n'
                                            'Maintainer: Spacewar <root@localhost>\nDescription: Local test\n')
        dp=d/'test.deb'
        sp.run(['dpkg-deb','--root-owner-group','-Zzstd','--build',str(pkgroot),str(dp)],env=env,check=True)
        sp.run(['dpkg-deb','--fsys-tarfile',str(dp)],stdout=sp.DEVNULL,env=env,check=True)
        z=d/'test.zst'
        with z.open('xb') as zf:
            sp.run(['zstd','-q','-c',str(orig)],stdout=zf,env=env,check=True)
        out=d/'z.img'
        unpack([z],out,digest(orig),env)
        check(digest(out)==digest(orig),'Сжатый образ отличается')
    print(('Termux aarch64' if tx else f'Linux {platform.machine()}')+
          ': OK: Python, приватные режимы, e2fsprogs, SHA-512 crypt, dpkg-deb/Zstd; только временные файлы.')

def fetch_firmware(dest,fw):
    check(not os.environ.get('CI') and not os.environ.get('GITHUB_ACTIONS'),'Firmware только для личной копии.')
    def download(url,target):
        sp.run(['curl','-q','-fsSL','--proto','=https','--proto-redir','=https',
                '--max-filesize',str(256*MiB),'--max-time','900','--retry','2',
                '-o',str(target),url],check=True)
    rev=fw['REV']
    archive=dest/'a063.tar.gz'
    download('https://codeload.github.com/mainlining/firmware-nothing-spacewar/tar.gz/'+rev,archive)
    expected={}
    for line in (HW/'firmware-tree.lock').read_text().splitlines():
        _,size,name=line.split(' ',2)
        expected[f'firmware-nothing-spacewar-{rev}/{name}']=(name,int(size))
    with tarfile.open(archive,'r|gz') as source:
        for member in source:
            if member.isdir():
                continue
            check(member.name in expected,'Неизвестная или повторная запись в архиве A063')
            name,size=expected.pop(member.name)
            check(member.isreg() and member.size==size,'Неверный тип или размер '+name)
            fw['output'](dest,name,source.extractfile(member).read())
    check(not expected,'Неполный архив A063')
    archive.unlink()
    for pkg in fw['DEBIAN']:
        name=pkg+'_20250410-2_all.deb'
        download('https://deb.debian.org/debian/pool/non-free-firmware/f/firmware-nonfree/'+name,dest/name)


def make(a):
    out=a.out.absolute()
    check(not out.is_symlink() and not out.exists(),'--out должен быть новым каталогом')
    commands=('e2fsck','debugfs','openssl','dpkg-deb')+ (('zstd','cat') if a.parts else ())
    parent,env,tx=host(out.parent,commands+(('curl',) if a.fetch_firmware else ()))
    check(not os.environ.get('CI') and not os.environ.get('GITHUB_ACTIONS'),'Только локальная подготовка на устройстве владельца.')
    core=load_upstream(env)
    out=parent/out.name
    hashes=read_hashes(a.raw_manifest)
    check(set(hashes)=={'rootfs.img'},'Манифест RAW должен содержать одну строку для rootfs.img')
    want=hashes['rootfs.img']
    files=part_inputs(a.parts,a.parts_manifest) if a.parts else []
    # Две копии firmware (staging и проверка reread), плюс место для записи ext4. На мало
    # заполненном RAW нулевые блоки записываются разреженно; точный объём заранее не известен.
    free=shutil.disk_usage(parent).free
    check(free>=768*MiB,'Недостаточно места в личном каталоге для файлов firmware и проверки.')
    print('Свободное место: %.1f ГиБ. Держите запас под RAW (см. README).'% (free/GiB),flush=True)
    out.mkdir(mode=0o700)
    try:
        check(normal_mode_at(out,0o700),'Каталог не изолирован (нужен 0700)')
        with tempfile.TemporaryDirectory(prefix='stage-',dir=out) as d:
            d=Path(d); tmp=d/'rootfs.img'
            if files:
                unpack(files,tmp,want,env)
                core['inspect'](tmp)
            else:
                core['verified_copy'](a.raw,tmp,want)
            print('Проверен исходный образ; сверяем файлы производителя.',flush=True)
            data=d/'payload'
            data.mkdir()
            pkg=d/'spacewar-firmware-local.deb' if a.deb else None
            if a.fetch_firmware:
                with tempfile.TemporaryDirectory(dir=d) as cache:
                    cache=Path(cache)
                    fetch_firmware(cache,core['FW'])
                    core['FW']['stage'](cache,cache,data,pkg)
            else:
                core['FW']['stage'](a.owner,a.debs,data,pkg)
            core['inject'](d,tmp,a.grow,core['password']())
            checks=digest(tmp)+'  rootfs.img\n'
            if pkg: checks+=digest(pkg)+'  '+pkg.name+'\n'
            (d/'SHA256SUMS.private').write_text(checks,encoding='ascii')
            tmp.rename(out/'rootfs.img')
            if pkg: pkg.rename(out/pkg.name)
            (d/'SHA256SUMS.private').rename(out/'SHA256SUMS.private')
    except BaseException:
        if not any(out.iterdir()): out.rmdir()
        raise
    print(checks+'Готов закрытый образ. Не публикуйте его.')
    print('Проверка: (cd '+shlex.quote(str(out))+' && sha256sum -c SHA256SUMS.private)')

def main():
    os.umask(0o077)
    ap=argparse.ArgumentParser(description=__doc__)
    sub=ap.add_subparsers(dest='command',required=True)
    p=sub.add_parser('probe',help='Проверить нативные инструменты на временной ФС')
    p.add_argument('--work',type=Path,required=True,help='Существующий личный рабочий каталог')
    m=sub.add_parser('make',help='Подготовить персональную копию')
    s=m.add_mutually_exclusive_group(required=True)
    s.add_argument('--raw',type=Path,help='Обычный несжатый rootfs.img')
    s.add_argument('--parts',type=Path,help='Каталог с частями Zstd (или одним rootfs.img.zst)')
    m.add_argument('--parts-manifest',type=Path,help='SHA256SUMS.parts или общий SHA256SUMS выпуска')
    m.add_argument('--raw-manifest',type=Path,required=True,help='Доверенный SHA256SUMS.raw')
    m.add_argument('--fetch-firmware',action='store_true',help='Загрузить разрешённые для личного использования файлы A063 и Debian')
    m.add_argument('--owner',type=Path,help='Разрешённое локальное дерево файлов A063')
    m.add_argument('--debs',type=Path,help='Два официальных Debian firmware .deb')
    m.add_argument('--out',type=Path,required=True,help='Новый личный каталог, внутри $HOME в Termux')
    m.add_argument('--grow',action='store_true',help='Маркер resize2fs внутреннего userdata, не для USB')
    m.add_argument('--deb',action='store_true',help='Доп. локальный пакет dpkg с тем же firmware')
    a=ap.parse_args()
    if a.command=='make' and bool(a.parts)!=bool(a.parts_manifest):
        ap.error('--parts и --parts-manifest нужны вместе')
    if a.command=='make' and (bool(a.owner)!=bool(a.debs) or a.fetch_firmware==bool(a.owner)):
        ap.error('Укажите --fetch-firmware либо оба параметра --owner и --debs')
    try:
        (probe if a.command=='probe' else make)(a)
    except (OSError,ValueError,tarfile.TarError,EOFError,sp.CalledProcessError,Warning) as e:
        ap.error(str(e))

if __name__=='__main__':
    main()


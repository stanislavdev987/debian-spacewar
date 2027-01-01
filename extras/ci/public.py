#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Проверка артефактов без распаковки образа на диск и без публикации секретов."""
import os,subprocess,re,sys,hashlib,gzip,runpy
from pathlib import Path
REPO=Path(__file__).resolve().parents[2]
def check(ok,desc):
    if not ok:raise SystemExit(desc)
def expect_regular(folder,names):
    check(folder.is_dir() and not folder.is_symlink(),'Нужен обычный каталог')
    check({f.name for f in folder.iterdir()}==set(names),'Неполный комплект или посторонние файлы выпуска')
    check(all(f.is_file() and not f.is_symlink() and f.stat().st_nlink==1 for f in folder.iterdir()),'Недопустимый тип файла')
def build_id():
    value=os.environ.get('SPACEWAR_BUILD_ID','')
    if value:
        check(re.fullmatch(r'[1-9][0-9]{1,17}',value),'Некорректный ID сборки')
    return value

def network_config():
    text=(REPO/'extras/network/network.config').read_text()
    build=build_id()
    if build:
        text,n=re.subn(r'^CONFIG_LOCALVERSION="-spacewar[1-9][0-9]*"$',
                       'CONFIG_LOCALVERSION="-spacewar'+build+'"',text,flags=re.M)
        check(n==1,'Требуется одна метка ABI')
    return text

def expected(profile):
    check(profile in ('base','full'),'Неизвестный профиль')
    config=network_config() if profile=='full' else (REPO/'kernel/configure').read_text()
    suffix,=re.findall(r'"(-spacewar[1-9][0-9]*)"',config)
    tag,=re.findall(r'^KERNEL_TAG=v([0-9]+\.[0-9]+\.[0-9]+)-sc7280$',(REPO/'kernel/source.lock').read_text(),re.M)
    release=tag+suffix
    version=release.replace('-spacewar','+spacewar')+'-2'
    packages={p:'0.1.0-1' for p in ('spacewar-hardware','spacewar-system','spacewar-desktop')}
    kernels=('linux-dtb-spacewar','linux-image-spacewar','spacewar-initramfs')
    packages.update({p:version for p in (*kernels,'spacewar-boot-manager')})
    packages.update({p+'-'+release:version for p in (*kernels,'spacewar-boot')})
    if profile=='full':
        packages['spacewar-workstation']='0.1.1-1'
        packages['spacewar-bootctrl']='0.2.2-4'
        packages['spacewar-camera']='0.8.0+spacewar.'+(build_id() or '0')
        if build_id():
            for name in ('spacewar-system','spacewar-hardware','spacewar-desktop',
                         'spacewar-workstation','spacewar-bootctrl'):
                packages[name]+='+ci'+build_id()
    return {f'{p}_{v}_arm64.deb':(p,v) for p,v in packages.items()}
def private_firmware_paths(repo=REPO):
    # Include the lock-file paths AND the locations used after local packaging.
    blocked={'/usr/share/doc/spacewar-firmware-local/'+name for name in
             ('SHA256SUMS','firmware-qcom-soc.copyright','firmware-atheros.copyright')}
    for lock in ('hw/firmware-tree.lock','hw/firmware-debian.lock'):
        for row in (repo/lock).read_text().splitlines():
            item=row.split(' ',2)[2]
            blocked.add(('/usr/' if item.startswith('lib/') else '/')+item)
            if item.startswith('usr/lib/firmware/'):
                blocked.add('/'+item.replace('firmware/','firmware/updates/',1))
            elif item.startswith('lib/firmware/postmarketos/'):
                blocked.add('/usr/'+item.replace('firmware/postmarketos/','firmware/updates/',1))
    return sorted(blocked)


def reject_private_paths(image,blocked):
    check(not any(('"' in p or '\n' in p or '\\' in p) for p in blocked),'Путь проверки')
    batch=''.join('stat "'+p+'"\n' for p in blocked)
    proc=subprocess.run(['debugfs','-f','-',str(image)],input=batch.encode(),capture_output=True,check=True,env={**os.environ,'LC_ALL':'C'})
    check(b'Inode:' not in proc.stdout and proc.stderr.count(b'File not found by ext2_lookup')==len(blocked),'Найдена личная конфигурация / firmware либо не удалось проверить все пути')


def inspect_image(image):
    check(image.is_file() and not image.is_symlink() and image.stat().st_size==8589934592,'Не тот RAW')
    run=lambda *a,**kw:subprocess.run(a,check=True,stdout=subprocess.PIPE,**kw).stdout
    subprocess.run(['e2fsck','-fn',str(image)],check=True)
    subprocess.run([sys.executable,str(REPO/'ci/verify-root.py'),str(image)],check=True)
    blocked=['/root/spacewar-login.hash','/etc/spacewar/ssh','/etc/spacewar-network/vpn-uuid','/etc/spacewar-network/guard.nft','/etc/spacewar-grow-userdata','/etc/ssl/private/ssl-cert-snakeoil.key','/etc/apt/auth.conf','/var/lib/systemd/random-seed']
    blocked.extend(private_firmware_paths())
    for alg in ('ed25519','ecdsa','rsa','dsa'):
        blocked.append('/etc/ssh/ssh_host_'+alg+'_key')
    blocked.append('/etc/ssh/ssh_host_key')
    reject_private_paths(image,blocked)
    for folder in ('/root/.ssh','/home/spacewar/.ssh','/etc/NetworkManager/system-connections','/etc/wireguard'):
        listing=run('debugfs','-R','ls -p '+folder,str(image),stderr=subprocess.DEVNULL).decode()
        check(not re.search(r'^/\d+/\d+/\d+/\d+/(?!\.{1,2}/)',listing,re.M),'Непустой каталог соединений')
    print('Проверено закрытых путей:',len(blocked))
def main():
    src,dest=map(Path,sys.argv[1:3]);profile=sys.argv[3]
    debs=expected(profile)
    imgs={'boot.img','usb.img','probe.img','initrd-usb.gz','initrd-internal.gz','initrd-probe.gz'}
    expect_regular(src,set(debs)|imgs|{'spacewar-packages.tsv','SHA256SUMS.boot','SHA256SUMS.raw','rootfs.img'})
    sources={'busybox-sources.sha256','linux-0ccea71930dbc8e32344a41be96944db4215c3c3.tar.gz'}
    sources.update(s.split()[1] for s in (REPO/'boot/busybox-sources.sha256').read_text().splitlines())
    if profile=='full':
        camera,=[name for name,(pkg,_) in debs.items() if pkg=='spacewar-camera']
        sources.add(camera.removesuffix('_arm64.deb')+'.orig.tar.gz')
    expect_regular(dest,sources)
    check((dest/'busybox-sources.sha256').read_bytes()==(REPO/'boot/busybox-sources.sha256').read_bytes(),'Подмена списка исходников загрузки')
    subprocess.run(['sha256sum','-c','--quiet','busybox-sources.sha256'],cwd=dest,check=True)
    for digest,files in [('SHA256SUMS.raw',{'rootfs.img'}),('SHA256SUMS.boot',imgs)]:
        rows=(src/digest).read_text().splitlines()
        check(len(rows)==len(files) and all(re.fullmatch(r'[0-9a-f]{64}  [A-Za-z0-9_.-]+',s) for s in rows) and {s.split()[1] for s in rows}==files,'Неверный манифест '+digest)
    for name in imgs:
        if name.endswith('.gz'):
            check(b'lib/firmware/' not in gzip.decompress((src/name).read_bytes()),'Закрытый initramfs')
    for name,(p,v) in debs.items():
        f=str(src/name)
        spec=subprocess.check_output(['dpkg-deb','--show','--showformat=${Package} ${Version} ${Architecture}',f]).decode()
        check(spec==f'{p} {v} arm64','Неверные поля пакета')
        listing=subprocess.check_output(['dpkg-deb','-c',f]).decode()
        check(not re.search(r'(?:/firmware/|\.mbn$|\.nmconnection$|\.key$|\.pem$|ssh_host_|spacewar-login\.hash|/\.ssh/)',listing,re.M),'Закрытые файлы в пакете')
    inspect_image(src/'rootfs.img')
    if profile=='full':
        verification=runpy.run_path(str(REPO/'extras/slot-confirm/validate-integration.py'))
        files=verification['check_package'](src/verification['DEB'])
        verification['verify_root_image'](src/'rootfs.img',files)
    print('Проверен публичный комплект',profile,len(debs),'локальных пакетов')
if __name__=='__main__':
    if sys.argv[1:]==['--network-config']:
        sys.stdout.write(network_config())
    elif len(sys.argv)==3 and sys.argv[1]=='--version':
        print(dict(expected('full').values())[sys.argv[2]])
    else:
        main()

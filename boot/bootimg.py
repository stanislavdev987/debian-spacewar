#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Сборка initramfs newc и Android boot v2 без root. Только создание файлов."""
import argparse, gzip, hashlib, io, os, re, shutil, stat, struct, subprocess, tempfile
from pathlib import Path

PROFILES = {'probe': 'probe.img', 'usb': 'usb.img', 'internal': 'boot.img'}
PAGE = 4096
MAX_SIZE = 96 << 20
HERE = Path(__file__).resolve().parent
CMDLINE = 'console=tty1 loglevel=6 fbcon=font:TER16x32 panic=0'
def require(ok, message):
    if not ok:
        raise ValueError(message)

def arm64_static(exe):
    require(exe[:6] == b'\x7fELF\x02\x01' and struct.unpack_from('<H', exe, 18)[0] == 183,
            'Нужен busybox-static ARM64 из целевого Debian')
    offset, = struct.unpack_from('<Q', exe, 32)
    step, count = struct.unpack_from('<HH', exe, 54)
    require(0 < count <= 200 and step >= 56, 'ELF program headers')
    require(all(struct.unpack_from('<I', exe, offset+i*step)[0] != 3 for i in range(count)),
            'В BusyBox есть PT_INTERP; требуется статический вариант')

def check_dtb(blob):
    m, n, tree, strings, _, v = struct.unpack_from('>6I', blob)
    require((m,n)==(0xd00dfeed,len(blob)) and v>=17, 'Плохой заголовок FDT')
    require(struct.unpack_from('>I',blob,tree)[0] == 1 and blob[tree+4]==0,'Нет корня FDT')
    p = tree+8
    while p < len(blob):
        op, = struct.unpack_from('>I',blob,p)
        if op == 4:
            p += 4
            continue
        if op != 3:
            break
        size, key = struct.unpack_from('>II',blob,p+4)
        if blob[strings+key:].split(b'\0',1)[0] == b'compatible':
            compat = blob[p+12:p+12+size].split(b'\0')
            require(b'nothing,spacewar' in compat and b'qcom,sm7325' in compat,
                    'Нет совместимости со Spacewar')
            return
        p += 12 + ((size+3) & ~3)
    raise ValueError('Нет совместимости FDT')

def compress(data):
    buf = io.BytesIO()
    with gzip.GzipFile(filename='',mode='wb',fileobj=buf,mtime=0,compresslevel=6) as out:
        out.write(data)
    return buf.getvalue()

def kernel_dtb(image, dtb):
    raw = gzip.decompress(image)
    require(raw[56:60]==b'ARM\x64','Это не Linux arm64 Image')
    size, = struct.unpack_from('<Q',raw,16)
    require(len(raw)<=size<=256<<20, 'Некорректный image_size ARM64')
    return compress(raw.ljust(size,b'\0')) + dtb

def modules(kernel, usb_adsp=False):
    versions=list((kernel/'modules/lib/modules').glob('*/modules.dep'))
    require(len(versions)==1, 'Нужен ровно один modules.dep после depmod')
    tree=versions[0].parent
    require((kernel/'kernel.release').read_text().strip()==tree.name,'Версии ядра и модулей не совпадают')
    graph={}
    for line in versions[0].read_text().splitlines():
        key, deps = line.split(':',1)
        require(key.endswith('.ko') and re.fullmatch(r'[A-Za-z0-9_+./-]+',key)
                and '..' not in key and not key.startswith('/'), 'Нужны несжатые модули: '+key)
        graph[key] = deps.split()
    names = {Path(p).stem.replace('-','_'):p for p in graph}
    result = {}
    def visit(p):
        if p in result:
            return
        for dep in graph[p]:
            visit(dep)
        result[p] = (tree/p).read_bytes()
    for name in ('fsa4480','msm','panel_visionox_rm692e5','spi_geni_qcom',
                 'sd_mod','ufs_qcom','phy_qcom_qmp_ufs','ext4','phy_qcom_usb_snps_femto_v2',
                 'dwc3_qcom','xhci_plat_hcd','usb_storage','uas','ucsi_glink','pmic_glink'):
        if name in names:
            visit(names[name])
    if usb_adsp:
        for name in ('qcom_pd_mapper','qcom_q6v5_pas'):
            if name in names:
                visit(names[name])
    return tree.name, result

def initrd(mode, box, mods, adsp=None, *, recovery=None, auto_fsck=False, root_uuid=None):
    buf=bytearray()
    counter=0
    def add(name,mode,contents=b'',dev=(0,0)):
        nonlocal counter
        counter+=1
        path=name.encode()+b'\0'
        buf.extend(b'070701')
        fields = counter,mode,0,0,1,0,len(contents),0,1,*dev,len(path),0
        buf.extend(''.join(f'{i:08x}' for i in fields).encode())
        buf.extend(path)
        buf.extend(b'\0'*(-len(buf)%4))
        buf.extend(contents)
        buf.extend(b'\0'*(-len(buf)%4))
    for directory in 'bin sys proc dev root mod'.split():
        add(directory,stat.S_IFDIR|0o755)
    add('dev/console',stat.S_IFCHR|0o600,dev=(5,1))
    add('dev/null',stat.S_IFCHR|0o666,dev=(1,3))
    add('bin/busybox',stat.S_IFREG|0o755,box)
    for name in 'sh mount umount insmod grep uname tr readlink cat sleep ls dd hexdump poweroff switch_root'.split():
        add('bin/'+name,stat.S_IFLNK|0o777,b'busybox')
    init=(HERE/'init').read_bytes()
    require(not auto_fsck or recovery is not None,'Automatic fsck needs recovery tools')
    if recovery is not None:
        anchor=b'done </modules\n'
        require(mode=='internal' and init.count(anchor)==1, 'Unsupported recovery layout')
        menu,fsck=recovery
        for path,data in [('bin/menu',menu),('bin/e2fsck',fsck)]:
            arm64_static(data)
            add(path,stat.S_IFREG|0o755,data)
        require(isinstance(root_uuid,bytes) and re.fullmatch(b'[a-f0-9]{32}',root_uuid),'missing root UUID')
        recovery_sh=(HERE/'recovery/recovery.sh').read_bytes().replace(b'@ROOT_UUID@',root_uuid)
        recovery_sh=(b'auto_fsck=1\n' if auto_fsck else b'auto_fsck=0\n')+recovery_sh
        if auto_fsck:
            require(b'SPACEWAR R3' in menu and init.count(b'echo "Checking $node"')==1,'Missing R3 warning or root guard')
            init=init.replace(b'No automatic repair.',b'Check recovery output.')
            init=init.replace(b'echo "Checking $node"',b'[ "$node" = "$checked_node" ] || stop root-changed')
        init=init.replace(anchor,anchor+recovery_sh+b'\n')
    add('init',stat.S_IFREG|0o755,init)
    add('mode',stat.S_IFREG|0o444,mode.encode()+b'\n')
    names=[]
    for i, data in enumerate(mods.values()):
        path=f'mod/{i}.ko'
        add(path,stat.S_IFREG|0o644,data)
        names.append('/'+path+'\n')
    add('modules',stat.S_IFREG|0o444,''.join(names).encode())
    if adsp is not None:
        p = Path('lib/firmware/qcom/sm7325/nothing/spacewar/adsp.mbn')
        for d in reversed(p.parents[:-1]):
            add(str(d),stat.S_IFDIR|0o755)
        add(str(p),stat.S_IFREG|0o600,adsp)
    add('TRAILER!!!',0)
    buf.extend(b'\0'*(-len(buf)%512))
    return compress(buf)

def boot_image(kernel, ramdisk, dtb, cmd):
    require(len(cmd)<512,'Слишком длинная cmdline')
    head=struct.pack('<8s10I16s512s',b'ANDROID!',len(kernel),0x8000,len(ramdisk),0x1000000,
                     0,0,0x100,PAGE,2,0,b'',cmd.encode())
    digest=hashlib.sha1()
    for part in (kernel,ramdisk,b'',b'',dtb):
        digest.update(part)
        digest.update(struct.pack('<I',len(part)))
    head+=struct.pack('<32s1024sIQIIQ',digest.digest(),b'',0,0,1660,len(dtb),0x1f00000)
    require(len(head)==1660,'Разметка заголовка v2')
    image=b''.join(data+b'\0'*(-len(data)%PAGE) for data in (head,kernel,ramdisk,dtb))
    require(len(image)<=MAX_SIZE,'Размер boot превышает 96 МиБ')
    return image

def reference(kernel,ramdisk,dtb,cmd,image):
    with tempfile.TemporaryDirectory() as work:
        for name,data in zip(['kernel','ramdisk','dtb'],[kernel,ramdisk,dtb]):
            (Path(work)/name).write_bytes(data)
        subprocess.run(['mkbootimg','--header_version','2','--base','0','--pagesize','4096',
                        '--kernel_offset','0x8000','--ramdisk_offset','0x1000000',
                        '--second_offset','0','--tags_offset','0x100','--dtb_offset','0x1f00000',
                        '--kernel','kernel','--ramdisk','ramdisk','--dtb','dtb','--cmdline',cmd,
                        '--output','boot'],check=True,cwd=work)
        require((Path(work)/'boot').read_bytes()==image,'Несовпадение с mkbootimg')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kernel',type=Path)
    parser.add_argument('root',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--usb-adsp',type=Path,help='Личная копия adsp.mbn: только для закрытой сборки USB')
    args=parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    box = args.root/'usr/bin/busybox'
    if not box.is_file(): box=args.root/'bin/busybox'
    box = box.read_bytes()
    arm64_static(box)
    dtb=(args.kernel/'spacewar.dtb').read_bytes()
    check_dtb(dtb)
    image=kernel_dtb((args.kernel/'Image.gz').read_bytes(),dtb)
    version, mods = modules(args.kernel, bool(args.usb_adsp))
    check=bool(shutil.which('mkbootimg'))
    print('KERNEL',version, 'REFERENCE',check, 'MODULES', *mods,sep='\n')
    names=[]
    require(re.fullmatch(r'[0-9A-Za-z._+-]+',version),'Неверная версия ядра')
    if args.usb_adsp:
        require('CI' not in os.environ, 'Нельзя включать ADSP в CI')
        require(not any(args.out.iterdir()), 'Для личного USB-образа нужен новый пустой каталог')
        require(args.usb_adsp.stat().st_size==18913104 and hashlib.sha1(b'blob 18913104\0'+args.usb_adsp.read_bytes()).hexdigest()=='61672ffd066b9116131f5aefb0de87f53b5afab6','Ожидается ADSP из проверенного владельцем набора Spacewar')
    for mode,name in PROFILES.items():
        if args.usb_adsp and mode!='usb': continue
        cmd=CMDLINE+' spacewar.mode='+mode+' spacewar.kver='+version
        if mode!='probe': cmd+=' root=LABEL=SPACEDEB13 rw rootfstype=ext4'
        rd=initrd(mode,box,mods,args.usb_adsp.read_bytes() if args.usb_adsp else None)
        require(len(rd)<0xf00000,'Слишком большой initramfs для смещения DTB')
        blob=boot_image(image,rd,dtb,cmd)
        if check:
            reference(image,rd,dtb,cmd,blob)
        if args.usb_adsp: name='private-usb.img'
        outputs=[(name,blob)]
        if not args.usb_adsp:
            outputs.append(('initrd-'+mode+'.gz',rd))
        for file,data in outputs:
            with tempfile.NamedTemporaryFile(dir=args.out,delete=False) as tmp:
                tmp.write(data)
            os.replace(tmp.name,args.out/file)
            if not args.usb_adsp:
                (args.out/file).chmod(0o644)
            names.append(f'{hashlib.sha256(data).hexdigest()}  {file}\n')
            print(file,len(data))
    (args.out/'SHA256SUMS.boot').write_text(''.join(names))

if __name__=='__main__':
    main()

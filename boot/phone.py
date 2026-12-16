#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Spacewar / A063: барьеры перед любым изменением загрузочных разделов.

Управляет единственным физически подключённым телефоном. Команды без
--apply только читают устройство. Никаких оболочек на хосте или автоскачиваний.
"""
from pathlib import Path
import argparse, hashlib, json, os, re, struct, subprocess, sys
from bootimg import PROFILES, MAX_SIZE

MiB=1<<20
SIZES={'boot':96*MiB, 'dtbo':24*MiB, 'vendor_boot':96*MiB}
MAGIC={'boot':b'ANDROID!', 'vendor_boot':b'VNDRBOOT', 'dtbo':bytes.fromhex('d7b7ab1e')}
ACTS=('inspect','backup','check','probe','stage-probe','usb','install','restore')
NOCHANGE='Остановлено до первой команды записи. Для исполнения нужны --apply и ввод подтверждения в терминале.'
def guard(ok,why):
    if not ok:
        raise ValueError(why)
def digest_bytes(x):
    return hashlib.sha256(x).hexdigest()
def digest(file):
    h=hashlib.sha256()
    with file.open('rb') as f:
        for chunk in iter(lambda:f.read(4*MiB),b''):
            h.update(chunk)
    return h.hexdigest()
def parts():
    return [(f'{kind}_{s}',kind,size) for kind,size in SIZES.items() for s in 'ab']
def other(slot):
    return {'a':'b','b':'a'}[slot]
def ask(a,prompt):
    if not a.apply:
        print(NOCHANGE)
        return False
    guard(sys.stdin.isatty(),'Для записи обязателен терминал')
    guard(input('Для продолжения введите точно: '+prompt+'\n> ')==prompt, 'Отмена')
    return True

def execute(*args, optional=False,timeout=60):
    r=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=timeout)
    s=r.stdout.decode(errors='replace').replace('\r','').strip()
    if r.returncode or re.search(r'(?im)^(?:FAILED|fastboot: error:)',s):
        if optional and re.search(r'(?i)unknown variable|variable not found|not supported|variable not available|not implemented|GetVar Variable Not found',s):
            return None
        raise RuntimeError(f'{args[0]}: {s[-400:]}')
    return s
def one(serial,tool):
    guard(re.fullmatch(r'[A-Za-z0-9._-]{4,80}',serial),'Нужен серийный номер, не IP')
    found=[]
    for line in execute(tool,'devices').splitlines():
        bits=line.strip().split()
        if len(bits)>=2 and bits[0]!='*' and bits[:2]!=['List','of']:
            found.append(bits[:2])
    guard(len(found)==1 and found[0][0]==serial and found[0][1] in ({'device','recovery'} if tool=='adb' else {'fastboot'}),
          'Оставьте ровно одно подключённое устройство с заданным серийным номером и корректными правами USB.')

def property_map(a):
    one(a.serial,'adb')
    def prop(name):
        return execute('adb','-s',a.serial,'shell','getprop',name).strip()
    p={name:prop(name) for name in ('ro.product.device','ro.product.vendor.device','ro.product.odm.device','ro.product.model','ro.boot.slot_suffix','ro.boot.flash.locked','ro.boot.serialno')}
    for k,v in p.items():
        if k!='ro.boot.serialno': print(k,v)
    guard(any(p[k].lower()=='spacewar' for k in ('ro.product.device','ro.product.vendor.device','ro.product.odm.device')),'Spacewar не подтверждён')
    guard(p['ro.boot.serialno']==a.serial and p['ro.boot.flash.locked']=='0','Нужен этот A063 с разблокированным загрузчиком')
    guard(p['ro.boot.slot_suffix'] in ('_a','_b'),'Неизвестный активный слот')
    return p['ro.boot.slot_suffix'][-1]

def backup(a,slot):
    guard(a.backup_dir and not a.backup_dir.exists(),'Укажите --backup-dir с новым именем на приватной ФС')
    if not ask(a,'BACKUP '+a.serial):return
    os.umask(0o077)
    a.backup_dir.mkdir(mode=0o700)
    guard(a.backup_dir.stat().st_mode & 0o077 == 0,'Нужна приватная ФС с поддержкой прав Unix')
    def read(cmd):
        # Только константы ниже; разрешённый root в recovery или собственный su.
        access=('su','-c',cmd) if a.su else ('sh','-c',cmd)
        return subprocess.run(['adb','-s',a.serial,'exec-out',*access],
                              check=True,stdout=subprocess.PIPE,timeout=240).stdout
    guard(read('id -u').strip()==b'0','Нужен разрешённый root-доступ через recovery или --su')
    m={'device':'spacewar','id':digest_bytes(a.serial.encode()),'android':slot,'sha256':{}}
    for name,kind,size in parts():
        dev='/dev/block/by-name/'+name
        guard(int(read('blockdev --getsize64 '+dev))==size,'Размер не совпал: '+name)
        with (a.backup_dir/(name+'.img')).open('xb') as f:
            data=read('cat '+dev)
            guard(len(data)==size,'Передача оборвалась: '+name)
            verify=digest_bytes(data)
            guard(verify == read('sha256sum '+dev).split()[0].decode(),'Не совпала сумма '+name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        m['sha256'][name]=verify
        print(name,'OK')
    (a.backup_dir/'backup.json').write_text(json.dumps(m,indent=2)+'\n')
    print('Сохранены только boot/dtbo/vendor_boot A/B. Нужны также отдельные резервные копии данных и калибровок.')

def manifest(a,verify=True):
    guard(a.backup_dir and a.backup_dir.is_dir(),'Нужна локальная копия разделов --backup-dir')
    m=json.loads((a.backup_dir/'backup.json').read_text())
    guard(m['device']=='spacewar' and m['id']==digest_bytes(a.serial.encode()) and m['android'] in ('a','b'),
          'Архив не относится к этому Spacewar')
    if verify:
        for name,kind,size in parts():
            p=a.backup_dir/(name+'.img')
            guard(not p.is_symlink() and p.is_file() and p.stat().st_size==size and digest(p)==m['sha256'][name],
                  'Повреждена резервная копия '+name)
            with p.open('rb') as f:
                guard(f.read(8).startswith(MAGIC[kind]),'Не найден заголовок Android: '+name+'; проверьте набор восстановления')
    return m['android']

def getvar(a,key,optional=False):
    s=execute('fastboot','-s',a.serial,'getvar',key,optional=optional)
    if s is None:return None
    val=re.findall(r'(?im)^(?:\(bootloader\)\s*)?'+re.escape(key)+r'\s*:\s*([^\s]+)',s)
    guard(len(val)==1,'Неоднозначный ответ fastboot: '+key)
    return val[0].lower()

def env(a):
    one(a.serial,'fastboot')
    userspace=getvar(a,'is-userspace',True)
    guard(userspace=='no' or userspace is None and a.bootloader_seen,'Нужен fastboot самого загрузчика, НЕ fastbootd')
    product=getvar(a,'product',True)
    guard(product in ('spacewar','a063') or product is None and a.bootloader_seen,'Продукт не Spacewar или не определён')
    unlocked=getvar(a,'unlocked',True)
    guard(unlocked in ('yes','true','1') or unlocked is None and a.bootloader_seen, 'Загрузчик заблокирован / статус не подтверждён')
    slot=getvar(a,'current-slot')
    guard(slot in ('a','b'),'Не удалось проверить активный слот')
    print(f'bootloader: product={product}, unlocked={unlocked}, current-slot={slot}')
    return slot

def check_sizes(a):
    for name,_,size in parts():
        guard(int(getvar(a,'partition-size:'+name),0)==size, 'Разметка отличается: '+name)
    return int(getvar(a,'partition-size:userdata'),0)

def checked_image(a,mode):
    guard(a.images,'Укажите распакованные файлы --images')
    name=PROFILES[mode]
    if mode=='usb' and (a.images/'private-usb.img').is_file():
        guard(not (a.images/'usb.img').exists(), 'Укажите каталог ровно с одним USB профилем')
        name='private-usb.img'
    img=a.images/name
    guard(not img.is_symlink() and img.is_file() and 0<img.stat().st_size<=MAX_SIZE,'Размер '+name)
    data=img.read_bytes()
    with (a.images/'SHA256SUMS.boot').open() as f:
        sums=[l.split()[0] for l in f if l.rstrip().endswith('  '+name)]
    guard(sums==[digest_bytes(data)],'Несовпадение SHA256: '+name)
    guard(data[:8]==b'ANDROID!' and struct.unpack_from('<II',data,36)==(4096,2)
          and ('spacewar.mode='+mode).encode() in data[64:576].rstrip(b'\0').split(),
          'Не тот boot-профиль: '+mode)
    return str(img.resolve())

def audit_system(root,a):
    # debugfs открывает только обычный локальный файл образа, только для чтения.
    def info(op,path):
        r=subprocess.run(['debugfs','-R',op+' '+path,str(root.resolve())],
                         env=dict(os.environ,LC_ALL='C'),timeout=30,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True)
        return r.stdout.decode(errors='replace')
    guard('SPACEDEB13' in info('cat','/etc/spacewar-release').splitlines(),'Отсутствует маркер проекта')
    with (a.images/'boot.img').open('rb') as f:
        ver=re.search(rb' spacewar.kver=([A-Za-z0-9_+.-]+) ',f.read(576))
    guard(ver,'Не указана версия ядра в boot.img')
    base='/usr/lib/firmware/qcom/sm7325/nothing/spacewar/'
    for path,size in (
         ('/usr/lib/systemd/systemd',None),
         ('/usr/lib/modules/'+ver[1].decode()+'/modules.dep',None),
         ('/usr/share/doc/spacewar-firmware-local/SHA256SUMS',None),
         (base+'focaltech_ts_novatek.bin',119284),(base+'adsp.mbn',18913104),
         ('/root/spacewar-login.hash',None)):
        data=info('stat',path)
        count=re.search(r'\bSize:\s*(\d+)',data)
        guard('Type: regular' in data and count and int(count[1])>0 and (not size or int(count[1])==size),
              'Не подготовлена персональная ФС: '+path)
        if path.startswith('/root/'):
            guard(re.search(r'Mode:\s+0[46]00\b',data) and re.search(r'User:\s+0\b',data),
                  'Небезопасные права файла первого входа')

def stage_receipt(a,alt):
    return {'backup':digest(a.backup_dir/'backup.json'),'spare':alt,
            'probe':digest(Path(checked_image(a,'probe')))}

def checked_root(a,capacity):
    guard(a.root_sha and re.fullmatch('[a-f0-9]{64}',a.root_sha),'Требуется полная ожидаемая SHA-256 RAW rootfs.img')
    root=a.images/'rootfs.img'
    guard(root.is_file() and not root.is_symlink() and 0<root.stat().st_size<=capacity,'rootfs не помещается в userdata')
    with root.open('rb') as f:
        f.seek(1024)
        sb=f.read(1024)
    guard(sb[56:58]==b'\x53\xef' and sb[120:136]==b'SPACEDEB13'.ljust(16,b'\0'),'Не RAW ext4 SPACEDEB13')
    guard(struct.unpack_from('<I',sb,24)[0]==2 and struct.unpack_from('<I',sb,4)[0]*4096==root.stat().st_size,'Размер ФС отличается или блок не 4096')
    guard(digest(root)==a.root_sha,'Не совпала сумма rootfs.img')
    subprocess.run(['e2fsck','-f','-n',str(root.resolve())],check=True)
    audit_system(root,a)
    return str(root.resolve())

def main(a):
    if a.action in ('inspect','backup'):
        slot=property_map(a)
        if a.action=='backup':backup(a,slot)
        return
    original=manifest(a,a.action not in ('check','probe'))
    alt=other(original)
    current=env(a)
    def run(*cmd):
        print('fastboot',*cmd,flush=True)
        print(execute('fastboot','-s',a.serial,*cmd,timeout=3600),flush=True)
    if a.action=='check':
        print('userdata:',check_sizes(a),'bytes; Android:',original)
        return
    if a.action in ('probe','usb'):
        img=checked_image(a,a.action)
        if a.action=='usb':
            print('USB-профиль загружает только доверенную внешнюю ФС; на ней возможны изменения.')
        if ask(a,'RAM '+a.action+' '+a.serial):
            run('boot',img)
        return
    guard(a.action in ('stage-probe','install','restore'),'Недопустимый режим')
    capacity=check_sizes(a)
    print(f'Исходный Android: {original}. Загрузочные разделы для изменения: boot_{alt}, vendor_boot_{alt}, dtbo_{alt}.')
    stage=a.backup_dir/'stage.json'
    if a.action=='restore':
        print('Загрузка исходного слота, возврат трёх резервных образов второго слота. Данные не восстанавливаются.')
        if not ask(a,'RESTORE '+a.serial+' '+alt):return
        run('set_active',original)
        guard(getvar(a,'current-slot')==original,'Не удалось выбрать исходный слот')
        for part in ('vendor_boot','dtbo','boot'):
            name=f'{part}_{alt}'
            run('flash',name,str((a.backup_dir/(name+'.img')).resolve()))
        if stage.exists():stage.unlink()
        print('Проверьте слот. После перезаписи userdata требуется штатное восстановление данных через recovery.')
        return
    if a.action=='stage-probe':
        guard(current==original,'Для подготовки требуется исходный слот Android')
        probe=checked_image(a,'probe')
        guard(not stage.exists(),'Маркер подготовки уже существует: проверьте состояние слотов')
        print('Только если из RAM не загружается: перезапись boot, очистка dtbo и vendor_boot запасного слота. Не при незавершённом OTA!')
        if not ask(a,'REPLACE SPARE '+a.serial+' '+alt):return
        run('flash','boot_'+alt,probe)
        for part in ('dtbo','vendor_boot'):
            run('erase',part+'_'+alt)
    else:
        guard(current==alt,'Для установки нужен проверенный запасной слот с запущенным ранее probe')
        guard(stage.is_file() and json.loads(stage.read_text())==stage_receipt(a,alt),'Нет отчёта подготовки именно этого запасного слота')
        boot=checked_image(a,'internal')
        root=checked_root(a,capacity)
        print('ВНИМАНИЕ: уничтожение ВСЕХ пользовательских данных Android обоих слотов. Будет стёрт userdata.')
        if not ask(a,'PROBE OK BACKUP OK ERASE USERDATA '+a.serial+' '+alt):return
        guard(env(a)==alt and check_sizes(a)==capacity,'Устройство или разметка изменились')
        run('erase','userdata')
        run('-S','128M','flash','userdata',root)
        run('flash','boot_'+alt,boot)
    run('set_active',alt)
    guard(getvar(a,'current-slot')==alt,'Не выбрана целевая буква')
    if a.action=='stage-probe':
        with stage.open('x') as out:
            json.dump(stage_receipt(a,alt),out)
    else:
        stage.rename(a.backup_dir/'installed.json')
    print('Проверьте результат вручную. Автоперезагрузка отключена.')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=ACTS)
    p.add_argument('--serial',required=True)
    p.add_argument('--backup-dir',type=Path)
    p.add_argument('--images',type=Path)
    p.add_argument('--root-sha',help='SHA256 несжатого RAW rootfs.img из проверенного выпуска')
    p.add_argument('--bootloader-seen',action='store_true',help='Проверены загрузчик и unlock на экране, для GetVar Not Found')
    p.add_argument('--su',action='store_true',help='Только с собственным разрешённым su в Android')
    p.add_argument('--apply',action='store_true',help='Разрешить интерактивное подтверждение; иначе только чтение')
    try:
        a=p.parse_args()
        if a.apply:
            p.error('Устаревший инструмент: --apply отключён. См. extras/probe/README.md.')
        main(a)
    except (OSError,ValueError,KeyError,IndexError,TypeError,subprocess.SubprocessError,RuntimeError,EOFError) as e:
        sys.exit(f'СТОП: {e}. Не перезагружать при неполной записи, проверить исходный слот и архив.')

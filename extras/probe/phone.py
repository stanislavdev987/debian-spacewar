#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Spacewar / A063: барьеры перед любым изменением загрузочных разделов.

Управляет единственным физически подключённым телефоном. Команды без
--apply только читают устройство. Никаких оболочек на хосте или автоскачиваний.
"""
from pathlib import Path
import argparse, hashlib, json, os, re, struct, subprocess, sys
from host import (Tools, HostError, add_options, adb_word, classify, fastboot_value,
                  serial_rows, lines, SERIAL, USB_TIMEOUT)
# Формат frozen boot/bootimg.py; не импортируем его, чтобы работал и малый ZIP.
PROFILES={'probe':'probe.img','usb':'usb.img','internal':'boot.img'}
MAX_SIZE=96<<20

MiB=1<<20
SIZES={'boot':96*MiB, 'dtbo':24*MiB, 'vendor_boot':96*MiB}
MAGIC={'boot':b'ANDROID!', 'vendor_boot':b'VNDRBOOT', 'dtbo':bytes.fromhex('d7b7ab1e')}
ACTS=('inspect','backup','check','probe','stage-probe','usb','install','restore','return-b')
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

def one(a,tool):
    guard(re.fullmatch(SERIAL,a.serial),'Нужен локальный серийный номер, не IP')
    adb=tool=='adb'
    found=serial_rows(a.tools.call(tool,'devices'),adb=adb)
    guard(len(found)==1 and found[0][0]==a.serial and found[0][1] in ({'device','recovery'} if adb else {'fastboot'}),
          'Оставьте ровно одно подключённое USB-устройство с корректными правами.')
    if adb:
        r=a.tools.call('adb','-d','get-serialno')
        guard(adb_word(r,SERIAL)==a.serial,'Нет проверенного USB-транспорта ADB')

def property_map(a):
    one(a,'adb')
    def prop(name):
        r=a.tools.call('adb','-s',a.serial,'shell','getprop',name)
        if r.code:
            raise HostError('Не удалось прочитать системное свойство ('+classify(r)+')')
        return adb_word(r)
    p={name:prop(name) for name in ('ro.product.device','ro.product.vendor.device','ro.product.odm.device','ro.product.model','ro.boot.slot_suffix','ro.boot.flash.locked','ro.boot.serialno')}
    guard(any(p[k].lower()=='spacewar' for k in ('ro.product.device','ro.product.vendor.device','ro.product.odm.device')),'Spacewar не подтверждён')
    guard(p['ro.boot.serialno']==a.serial and p['ro.boot.flash.locked']=='0','Нужен этот A063 с разблокированным загрузчиком')
    guard(p['ro.boot.slot_suffix'] in ('_a','_b'),'Неизвестный активный слот')
    print('USB A063, проверенный текущий слот:',p['ro.boot.slot_suffix'][-1])
    return p['ro.boot.slot_suffix'][-1]

def backup(a,slot):
    guard(a.backup_dir and not a.backup_dir.exists(),'Укажите --backup-dir с новым именем на приватной ФС')
    if not ask(a,'BACKUP '+a.serial):return
    os.umask(0o077)
    def read(cmd, *, limit=4096):
        # Только константы ниже; разрешённый root в recovery или собственный su.
        access=('su','-c',cmd) if a.su else ('sh','-c',cmd)
        result=a.tools.call('adb','-s',a.serial,'exec-out',*access,limit=limit)
        guard(not result.code,'ADB не подтвердил чтение с целевого A063 ('+classify(result)+')')
        return result.stdout
    guard(read('id -u').strip()==b'0','Нужен разрешённый root на целевом A063 через recovery или собственный --su. На Honor root не нужен.')
    a.backup_dir.mkdir(mode=0o700)
    guard(a.backup_dir.stat().st_mode & 0o077 == 0,'Нужна приватная ФС с поддержкой прав Unix')
    # Не смешивать полуполученные данные с полной копией. Без backup.json восстановление запрещено.
    m={'device':'spacewar','id':digest_bytes(a.serial.encode()),'android':slot,'sha256':{}}
    for name,kind,size in parts():
        dev='/dev/block/by-name/'+name
        guard(int(read('blockdev --getsize64 '+dev))==size,'Размер не совпал: '+name)
        with (a.backup_dir/(name+'.img')).open('xb') as f:
            data=read('cat '+dev,limit=size)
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

def manifest(a):
    guard(a.backup_dir and a.backup_dir.is_dir() and not a.backup_dir.is_symlink(),
          'Нужна локальная копия разделов --backup-dir')
    manifest_path=a.backup_dir/'backup.json'
    guard(not manifest_path.is_symlink() and manifest_path.is_file() and manifest_path.stat().st_size<=16384,
          'Отсутствует или повреждён backup.json')
    m=json.loads(manifest_path.read_text())
    guard(isinstance(m,dict) and m.get('device')=='spacewar' and
          m.get('id')==digest_bytes(a.serial.encode()) and m.get('android') in ('a','b'),
          'Архив не относится к этому Spacewar')
    hashes=m.get('sha256')
    guard(isinstance(hashes,dict) and set(hashes)=={name for name,_,_ in parts()},
          'В backup.json должны быть суммы всех шести разделов')
    for name,kind,size in parts():
        p=a.backup_dir/(name+'.img')
        guard(not p.is_symlink() and p.is_file() and p.stat().st_size==size,
              'Повреждена резервная копия '+name)
        with p.open('rb') as f:
            guard(f.read(8).startswith(MAGIC[kind]),'Не найден заголовок Android: '+name+'; проверьте набор восстановления')
        guard(digest(p)==hashes[name],'Не совпала сумма резервной копии '+name)
    return m['android']

def getvar(a,key,optional=False):
    return fastboot_value(a.tools.call('fastboot','-s',a.serial,'getvar',key),key,optional=optional)

def env(a):
    one(a,'fastboot')
    # Bootloader visual fallback is for inspection only, never for a change.
    fallback = a.bootloader_seen and (not a.apply or a.action=='check')
    userspace=getvar(a,'is-userspace',fallback)
    guard(userspace=='no' or userspace is None and fallback,'Нужен подтверждённый fastboot загрузчика, НЕ fastbootd')
    product=getvar(a,'product',fallback)
    guard(product in ('spacewar','a063') or product is None and fallback,'Продукт не Spacewar или не определён')
    unlocked=getvar(a,'unlocked',fallback)
    guard(unlocked in ('yes','true','1') or unlocked is None and fallback,'Загрузчик заблокирован / статус не подтверждён')
    slot=getvar(a,'current-slot')
    guard(slot in ('a','b'),'Не удалось проверить активный слот')
    print(f'bootloader: product={product}, unlocked={unlocked}, current-slot={slot}')
    return slot

def check_boot_sizes(a):
    for name,_,size in parts():
        guard(int(getvar(a,'partition-size:'+name),0)==size, 'Разметка отличается: '+name)


def check_sizes(a):
    check_boot_sizes(a)
    return int(getvar(a,'partition-size:userdata'),0)

def require_stock_slot(a, original):
    # Fail closed on missing, ambiguous or nonstandard answers.
    guard(getvar(a,'slot-count')=='2','Не подтверждены два слота загрузчика')
    guard(getvar(a,'snapshot-update-status')=='none',
          'Не подтверждено завершение OTA: остановитесь и проверьте Nothing OS')
    guard(getvar(a,'slot-successful:'+original)=='yes' and getvar(a,'slot-unbootable:'+original)=='no',
          'Загрузчик не подтвердил работоспособность исходного слота')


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
    subprocess.run(['e2fsck','-f','-n',str(root.resolve())],check=True,timeout=600)
    audit_system(root,a)
    return str(root.resolve())

def return_b(a,run):
    from preflight import fastboot_report
    guard(re.fullmatch(SERIAL,a.serial),'Нужен серийный номер USB')
    def scan():
        return fastboot_report(a.tools,recovery=True,expected_serial=a.serial)
    before,status=scan()
    print(status)
    if status=='b-already-active':return
    guard(status in ('a-trial-pending','a-retries-exhausted') and before['a_retries']<=7,
          'Нет подтверждённой пробы A с успешным резервным B')
    # ponytail: ABL cannot attest B contents. Verify the saved baseline inside Debian.
    print('Выбор B может снять отметку успеха. Нужен сохранённый --baseline-b.')
    if not a.apply:return
    guard(re.fullmatch('[0-9a-f]{64}',a.baseline_b or ''),'Укажите сохранённый --baseline-b SHA256')
    if not ask(a,'RETURN B '+a.serial):return
    guard(scan()==(before,status),'Состояние изменилось до переключения')
    run('set_active','b')
    after,result=scan()
    guard(result in ('b-already-active','b-active-not-confirmed') and
          after['boot_slots']['a']['successful']=='no','Не подтверждён возврат на B')
    if result=='b-active-not-confirmed':
        guard(re.fullmatch('[1-7]',getvar(a,'slot-retry-count:b')),'Нет подтверждённых попыток B')
    print(result,'— без перезагрузки. После запуска Debian проверьте --returned-b.')

def main(a):
    if a.action in ('inspect','backup'):
        slot=property_map(a)
        if a.action=='backup':backup(a,slot)
        return
    def run(*cmd, bulk=False):
        guard(a.apply,'Без --apply операции с телефоном запрещены')
        # Re-enumerate USB before every individual change; all commands still
        # address the original serial, never the default or the "next" device.
        one(a,'fastboot')
        shown=tuple(s for s in cmd if not s.startswith('/'))
        print('fastboot',*shown,flush=True)
        limit=a.bulk_timeout if bulk else USB_TIMEOUT
        r=a.tools.call('fastboot','-s',a.serial,*cmd,timeout=limit)
        # Не пробовать предыдущий инструмент, не повторять и не запускать
        # следующий этап после ошибки, таймаута или ручного прерывания.
        raw=lines(r)
        confirmed=any(re.search(r'(?i)\bOKAY\s*(?:\[\s*[0-9.]+s\s*\])?$',s) for s in raw)
        if r.code or not confirmed or any(re.search(r'(?i)\bFAILED\b|^fastboot: error:',s) for s in raw):
            raise HostError('Нет явного OKAY от Fastboot. Не повторяйте операцию автоматически.')
        print('Fastboot: завершено',flush=True)
    if a.action=='return-b':
        return return_b(a,run)
    original=manifest(a)
    alt=other(original)
    current=env(a)
    if a.action=='check':
        print('userdata:',check_sizes(a),'bytes; Android:',original)
        return
    if a.apply:
        require_stock_slot(a,original)
    if a.action in ('probe','usb'):
        if a.action=='probe':
            guard(current==original,'Активный слот не совпадает с исходным слотом в резервной копии')
            check_boot_sizes(a)
        img=checked_image(a,a.action)
        if a.action=='usb':
            print('USB-профиль загружает только доверенную внешнюю ФС; на ней возможны изменения.')
        if ask(a,'RAM '+a.action):
            if a.action=='probe':
                guard(manifest(a)==original,'Исходный слот в резервной копии изменился')
                check_boot_sizes(a)
            guard(env(a)==current,'Подключённое устройство или текущий слот изменились')
            require_stock_slot(a,original)
            run('boot',img)
        return
    guard(a.action in ('stage-probe','install','restore'),'Недопустимый режим')
    capacity=check_sizes(a)
    print(f'Исходный Android: {original}. Загрузочные разделы для изменения: boot_{alt}, vendor_boot_{alt}, dtbo_{alt}.')
    stage=a.backup_dir/'stage.json'
    if a.action=='restore':
        print('Загрузка исходного слота, возврат трёх резервных образов второго слота. Данные не восстанавливаются.')
        if not ask(a,'RESTORE '+a.serial+' '+alt):return
        guard(env(a)==current and check_sizes(a)==capacity,'Устройство или разметка изменились')
        require_stock_slot(a,original)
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
        guard(env(a)==original and check_sizes(a)==capacity,'Устройство или разметка изменились')
        require_stock_slot(a,original)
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
        require_stock_slot(a,original)
        run('erase','userdata')
        run('-S','128M','flash','userdata',root,bulk=True)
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
    p.add_argument('--baseline-b',metavar='SHA256',help='Для return-b: отпечаток до пробы A')
    p.add_argument('--backup-dir',type=Path)
    p.add_argument('--images',type=Path)
    p.add_argument('--root-sha',help='SHA256 несжатого RAW rootfs.img из проверенного выпуска')
    p.add_argument('--bootloader-seen',action='store_true',help='Только осмотр: загрузчик и unlock проверены на экране, для GetVar Not Found')
    p.add_argument('--su',action='store_true',help='Только с собственным разрешённым su в Android')
    p.add_argument('--apply',action='store_true',help='Разрешить интерактивное подтверждение; иначе только чтение')
    p.add_argument('--bulk-timeout',type=int,default=3600,metavar='SEC',
                   help='Только передача userdata; по умолчанию 3600 с, допустимо 600–14400')
    add_options(p)
    try:
        args=p.parse_args()
        guard(600<=args.bulk_timeout<=14400,'Окно userdata: 600–14400 секунд')
        args.tools=Tools(args)
        main(args)
    except KeyboardInterrupt:
        sys.exit('Остановлено вручную. Не переподключайте и не перезагружайте A063, пока не проверите, на каком этапе остановилась запись.')
    except (HostError,ValueError,EOFError) as e:
        sys.exit(f'СТОП: {e}. Не перезагружать при неполной записи, проверить исходный слот и архив.')
    except (OSError,KeyError,IndexError,TypeError,subprocess.SubprocessError):
        sys.exit('СТОП: ошибка локального файла, формата или служебной программы. Не перезагружать при неполной записи.')

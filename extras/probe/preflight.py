#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Диагностика Linux/Termux: только чтение на A063; выбор USB-разрешения отдельно."""
import argparse
import json
import os
import re
import stat
import sys
from pathlib import Path
from host import (Tools, HostError, add_options, adb_word, classify, fastboot_value,
                  lines, serial_rows, USB_PATH)

ADB_PROPS = (
    'ro.product.device', 'ro.product.vendor.device', 'ro.product.model',
    'ro.boot.slot_suffix', 'ro.boot.flash.locked', 'ro.boot.vbmeta.device_state',
    'ro.boot.dynamic_partitions', 'ro.build.version.release', 'ro.build.version.sdk',
    'ro.build.id', 'ro.bootmode',
)
FB_KEYS = ('is-userspace', 'product', 'unlocked', 'current-slot', 'slot-count',
           'has-slot:boot', 'has-slot:vendor_boot', 'has-slot:dtbo',
           'has-slot:vbmeta', 'has-slot:userdata',
           'snapshot-update-status', 'slot-successful:a', 'slot-unbootable:a',
           'slot-successful:b', 'slot-unbootable:b')
FB_SIZES = ('boot_a', 'boot_b', 'vendor_boot_a', 'vendor_boot_b',
            'dtbo_a', 'dtbo_b', 'vbmeta_a', 'vbmeta_b', 'userdata', 'super')


def enum(v, values):
    return v if v in values else 'unknown'


def match_model(v):
    return enum(v, ('spacewar', 'a063'))


def safe_build(v):
    return v if re.fullmatch(r'[A-Za-z]{2,6}[0-9][A-Za-z0-9]{1,6}\.[0-9]{6}\.[0-9]{3}(?:\.[a-z][0-9]{1,2})?', v) else 'unknown'


def adb_report(tools):
    state = tools.call('adb','-d','get-state')
    if adb_word(state, r'(?:device|unauthorized|offline)') != 'device':
        raise HostError('Нужно ровно одно разрешённое ADB USB‑устройство: ' + classify(state))
    vals = {k:adb_word(tools.call('adb','-d','shell','getprop',k)) for k in ADB_PROPS}
    d = {k: match_model(vals[k].lower()) for k in ADB_PROPS[:3]}
    d['slot_hint'] = {'_a': 'a', '_b': 'b'}.get(vals['ro.boot.slot_suffix'], 'unknown')
    d['bootloader_locked_hint'] = {'0': 'no', '1': 'yes'}.get(vals['ro.boot.flash.locked'], 'unknown')
    d['vbmeta_state_hint'] = enum(vals['ro.boot.vbmeta.device_state'], ('locked', 'unlocked'))
    d['dynamic_partitions_hint'] = enum(vals['ro.boot.dynamic_partitions'], ('true', 'false'))
    d['android_release'] = vals['ro.build.version.release'] if re.fullmatch(r'[0-9]{1,2}(?:\.[0-9]{1,2}){0,2}', vals['ro.build.version.release']) else 'unknown'
    d['android_sdk'] = vals['ro.build.version.sdk'] if re.fullmatch(r'[0-9]{2}', vals['ro.build.version.sdk']) else 'unknown'
    d['android_build_id_if_standard'] = safe_build(vals['ro.build.id'])
    d['android_bootmode_hint'] = enum(vals['ro.bootmode'], ('normal', 'recovery', 'fastboot'))
    return d, 'continue-read-only' if 'spacewar' in (d['ro.product.vendor.device'], d['ro.product.device']) else 'identity-unconfirmed'


def fastboot_report(tools, *, recovery=False, expected_serial=None):
    devices = serial_rows(tools.call('fastboot','devices'),adb=False)
    if len(devices)!=1:
        raise HostError('Нужно ровно одно подключение Fastboot по USB')
    serial = devices[0][0]
    if expected_serial is not None and serial != expected_serial:
        raise HostError('Подключён другой телефон')

    unsupported = set()

    def get(key):
        reply = tools.call('fastboot','-s',serial,'getvar',key)
        try:
            value = fastboot_value(reply,key,optional=True)
            # Spacewar ABL: only a clean missing-variable reply permits size evidence.
            if recovery and value is None and key in ('has-slot:dtbo','has-slot:vendor_boot'):
                rows = [r for r in lines(reply) if not r.startswith('Finished.')]
                if len(rows)==1 and re.fullmatch(r"getvar:" + re.escape(key) +
                        r"\s+FAILED \(remote: 'GetVar Variable Not found'\)", rows[0], re.I):
                    unsupported.add(key)
            return value or ''
        except HostError:
            if classify(reply) in ('не предоставлен доступ к USB','устройство не найдено'):
                raise
            return ''
    vals = {k: get(k) for k in FB_KEYS}
    if recovery:
        vals['slot-retry-count:a'] = get('slot-retry-count:a')
    data = {
        'is_userspace': enum(vals['is-userspace'], ('yes', 'no')),
        'product': match_model(vals['product']),
        'unlocked_hint': {'1':'yes','true':'yes','0':'no','false':'no'}.get(vals['unlocked'],enum(vals['unlocked'], ('yes', 'no'))),
        'current_slot': enum(vals['current-slot'], ('a', 'b')),
        'slot_count': enum(vals['slot-count'], ('2',)),
        'has_slot': {key.split(':')[1]: enum(vals[key], ('yes', 'no')) for key in FB_KEYS if key.startswith('has-slot:')},
        'partition_sizes_bytes': {},
        # OEM bootloaders may not implement these getvars. Unknown is not a pass.
        'snapshot_update_status': enum(vals['snapshot-update-status'], ('none','merging','snapshotted')),
        'boot_slots': {s: {k:enum(vals[f'slot-{k}:{s}'],('yes','no'))
                           for k in ('successful','unbootable')} for s in ('a','b')},
    }
    for part in FB_SIZES:
        n = get('partition-size:' + part)
        v = int(n,16) if re.fullmatch(r'0x[0-9a-f]{1,11}',n) else 0
        data['partition_sizes_bytes'][part] = v if 512 <= v <= 1 << 40 and v % 512 == 0 else 'unknown'
    verdict = 'continue-read-only' if (data['product'] in ('spacewar','a063') and data['is_userspace']=='no'
                                      and data['slot_count']=='2' and data['current_slot'] in ('a','b')
                                      and data['unlocked_hint']=='yes') else 'identity-or-bootloader-unconfirmed'
    if not recovery:
        return data, verdict
    if serial_rows(tools.call('fastboot','devices'),adb=False) != devices:
        raise HostError('Изменилось подключение Fastboot')
    for key in ('current-slot','slot-successful:b','slot-unbootable:b','snapshot-update-status',
                'slot-successful:a','slot-unbootable:a','slot-retry-count:a'):
        if get(key) != vals[key]:
            raise HostError('Состояние загрузчика изменилось: ' + key)
    retries = vals['slot-retry-count:a']
    data['a_retries'] = int(retries) if re.fullmatch(r'[0-9]{1,2}', retries) else 'unknown'
    # ponytail: ABL flags only. Image integrity needs a separate trusted backup.
    sizes = {'boot':96, 'vendor_boot':96, 'dtbo':24}
    if (verdict != 'continue-read-only' or data['snapshot_update_status'] != 'none'
            or data['boot_slots']['b']['unbootable'] != 'no'
            or any(data['has_slot'][part] != 'yes' and 'has-slot:'+part not in unsupported
                   for part in sizes)
            or any(data['partition_sizes_bytes'][part+'_'+slot] != (mib << 20)
                   for part,mib in sizes.items() for slot in 'ab')):
        return data, 'b-fallback-unconfirmed'
    if data['boot_slots']['b']['successful'] != 'yes':
        if (data['current_slot']=='b' and data['boot_slots']['b']['successful']=='no'
                and data['boot_slots']['a']['successful']=='no'):
            return data, 'b-active-not-confirmed'
        return data, 'b-fallback-unconfirmed'
    if data['current_slot'] == 'b':
        return data, 'b-already-active'
    if data['boot_slots']['a'] != {'successful':'no','unbootable':'no'} or data['a_retries'] == 'unknown':
        return data, 'a-trial-unconfirmed'
    return data, 'a-retries-exhausted' if not data['a_retries'] else 'a-trial-pending'


def usb_report(tools, requested):
    paths = tools.usb_paths()
    if requested:
        # CLI opt-in: the Android permission dialog is on the host Honor, not a change to A063.
        if not re.fullmatch(USB_PATH,requested):
            raise HostError('Нужен путь /dev/bus/usb/NNN/NNN из локального списка')
        tools.request_usb(requested,paths)
    result = {'attached_usb_devices':len(paths),
              'host_usb_permission':'granted' if requested else 'not-requested'}
    return result, 'usb-inventory'


def write_report(dest, data):
    text = json.dumps(data, ensure_ascii=False, indent=2) + '\n'
    if dest is not None:
        fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            if stat.S_IMODE(os.fstat(f.fileno()).st_mode) != 0o600:
                dest.unlink()
                raise OSError('Unsafe log permission')
            f.write(text)
    return text


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('transport', choices=('adb','fastboot','usb','recovery-b'))
    p.add_argument('--log', type=Path, help='Новый локальный JSON; не кладите в /sdcard')
    p.add_argument('--request-usb-permission', metavar='USB_PATH',
                   help='Только с usb: запросить штатное USB-разрешение Android на хосте')
    add_options(p)
    args = p.parse_args()
    if args.request_usb_permission and args.transport!='usb':
        p.error('--request-usb-permission доступен только с usb')
    tools = Tools(args,scan=True)
    try:
        if args.transport=='usb':
            data,outcome = usb_report(tools,args.request_usb_permission)
        elif args.transport=='recovery-b':
            data,outcome = fastboot_report(tools,recovery=True)
        else:
            data,outcome = (adb_report if args.transport=='adb' else fastboot_report)(tools)
        print(write_report(args.log, {'host':tools.mode,'transport':args.transport,
                                     'status':outcome,'read_only_on_a063':True,'facts':data}),end='')
    except HostError as e:
        p.exit(2,str(e)+'\n')
    except OSError:
        p.exit(2,'Ошибка USB-инструмента или создания приватного файла JSON (0600)\n')
    return 0 if outcome in ('continue-read-only','usb-inventory','b-already-active') else 2


if __name__ == '__main__':
    sys.exit(main())

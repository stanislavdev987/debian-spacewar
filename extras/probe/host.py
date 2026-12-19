#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Разрешение инструментов хоста и транспорт USB. Сырой вывод не публикуется."""
from dataclasses import dataclass
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

USB_TIMEOUT = 60
SCAN_BUDGET = 180
OUTPUT_LIMIT = 1 << 20
USB_PATH = r'/dev/bus/usb/[0-9]{3}/[0-9]{3}'
SERIAL = r'[A-Za-z0-9][A-Za-z0-9._-]{1,127}'
TOOLS = ('adb', 'fastboot', 'termux-usb')


class HostError(RuntimeError):
    pass


def platform_mode(env=None, executable=None):
    env = os.environ if env is None else env
    executable = sys.executable if executable is None else executable
    # UID on the host is irrelevant: Android grants the USB handle to Termux:API.
    for prefix in (env.get('PREFIX',''), executable):
        if re.match(r'^/data/(?:data|user/[0-9]+)/com\.termux(?:/|$)', prefix):
            return 'termux'
    return 'termux' if env.get('TERMUX_VERSION') or env.get('TERMUX_APP_PID') else 'linux'


def add_options(p):
    p.add_argument('--host', choices=('auto','linux','termux'), default='auto',
                   help='По умолчанию распознаётся окружение Termux')
    p.add_argument('--adb-bin', help='Имя или путь доверенного ADB-исполняемого файла')
    p.add_argument('--fastboot-bin', help='Имя или путь доверенного Fastboot-исполняемого файла')
    p.add_argument('--termux-usb-bin', help='Имя или путь доверенного termux-usb')


@dataclass(frozen=True)
class Reply:
    code: int
    stdout: bytes
    stderr: bytes

    def channels(self):
        return tuple(v.decode('ascii', errors='replace').replace('\r','') for v in (self.stdout,self.stderr))


def lines(reply):
    return [line.strip() for channel in reply.channels() for line in channel.splitlines() if line.strip()]


def matches(reply, pattern):
    return [m for line in lines(reply) if (m := re.fullmatch(pattern, line))]


def adb_word(reply, pattern=r'[a-zA-Z0-9_.-]{1,128}'):
    rows = matches(reply, pattern)
    return rows[0][0] if reply.code == 0 and len(rows) == 1 else ''


def fastboot_value(reply, key, *, optional=False):
    if reply.code or any(re.match(r'(?i)^(?:(?:getvar:\S+\s+)?FAILED\b|fastboot: error:)',s) for s in lines(reply)):
        if optional and any(re.search(r'(?i)unknown variable|variable not found|not supported|variable not available|not implemented',s)
                            for s in lines(reply)):
            return None
        raise HostError('Fastboot не подтвердил ' + key + ' (' + classify(reply) + ')')
    rows = matches(reply,r'(?:\(bootloader\)\s*)?' + re.escape(key) + r':\s*([^\s]+)')
    if len(rows) != 1:
        raise HostError('Нет однозначного ответа Fastboot: ' + key)
    return rows[0][1].lower()


def classify(reply):
    raw = '\n'.join(reply.channels()).lower()
    if 'unauthorized' in raw:
        return 'не подтверждена отладка USB на A063'
    if 'permission' in raw or 'access denied' in raw or 'denied' in raw:
        return 'не предоставлен доступ к USB'
    if 'no devices' in raw or 'not found' in raw or 'waiting for' in raw:
        return 'устройство не найдено'
    return 'команда не подтверждена'


def serial_rows(reply, *, adb):
    if reply.code:
        raise HostError('Не удалось получить список USB: ' + classify(reply))
    rows = []
    for line in lines(reply):
        if (m := re.fullmatch(r'([^\s]+)\s+(fastboot|device|recovery|offline|unauthorized|sideload|no permissions(?:[\s;].*)?)',line)):
            serial, state = m.groups()
            if adb and state == 'fastboot' or not adb and state != 'fastboot':
                continue
            if not re.fullmatch(SERIAL, serial):
                raise HostError('Отключите TCP/IP и другие подключения; нужен один USB A063')
            rows.append((serial,state))
    return rows


class Tools:
    def __init__(self, args, *, scan=False):
        self.mode = platform_mode() if args.host == 'auto' else args.host
        self.overrides = {'adb': args.adb_bin,'fastboot':args.fastboot_bin,'termux-usb':args.termux_usb_bin}
        self.deadline = time.monotonic() + SCAN_BUDGET if scan else None
        self._selected = {}

    def executable(self, kind):
        if kind not in TOOLS:
            raise HostError('Неизвестный тип USB-инструмента')
        if kind in self._selected:
            return self._selected[kind]
        override = self.overrides[kind]
        name = override or (f'termux-{kind}' if self.mode == 'termux' and kind in ('adb','fastboot') else kind)
        path = shutil.which(name)
        if path is None:
            hint = '; установите rootless обёртку, см. README' if self.mode == 'termux' and kind != 'termux-usb' else ''
            raise HostError('Не найден ' + (kind if override else name) + hint)
        if not Path(path).is_file():
            raise HostError('Ожидался файл исполняемого USB-инструмента')
        self._selected[kind] = str(Path(path).absolute())
        return self._selected[kind]

    def call(self, kind, *argv, timeout=USB_TIMEOUT, limit=OUTPUT_LIMIT):
        if self.deadline is not None:
            timeout = min(timeout, self.deadline - time.monotonic())
        if timeout <= 0:
            raise HostError('Закончился общий лимит предзагрузочной проверки')
        env = dict(os.environ, LC_ALL='C')
        for k in ('ADB_SERVER_SOCKET','ANDROID_ADB_SERVER_ADDRESS','ANDROID_ADB_SERVER_PORT','ADB_SERVER_PORT','ANDROID_SERIAL'):
            env.pop(k, None)
        exe = self.executable(kind)
        with subprocess.Popen([exe,*argv], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, start_new_session=True, env=env) as proc:
            try:
                out, err = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired as e:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                # Do not log any inherited output, argv or serial on timeout.
                proc.wait()
                raise HostError('Таймаут команды USB: ' + kind) from e
            except KeyboardInterrupt:
                # The subprocess group is isolated from the terminal; relay
                # only this explicit interruption, never reconnect/retry.
                try:
                    os.killpg(proc.pid, signal.SIGINT)
                    proc.wait(timeout=5)
                except ProcessLookupError:
                    pass
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid,signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                raise
        if len(out)>limit or len(err)>OUTPUT_LIMIT:
            raise HostError('Слишком длинный ответ USB-инструмента')
        return Reply(proc.returncode,out,err)

    def usb_paths(self):
        if self.mode != 'termux':
            raise HostError('termux-usb предназначен для хоста Termux')
        r = self.call('termux-usb','-l')
        if not r.code:
            for channel in r.channels():
                try:
                    data = json.loads(channel)
                except ValueError:
                    continue
                if isinstance(data,list) and all(isinstance(s,str) and re.fullmatch(USB_PATH,s) for s in data):
                    return sorted(set(data))
        raise HostError('Нет читаемого списка Termux:API; проверьте приложения и USB‑OTG')

    def request_usb(self, path, connected=None):
        paths = self.usb_paths() if connected is None else connected
        if not re.fullmatch(USB_PATH,path) or paths != [path]:
            raise HostError('Разрешение запрашивается только для одного выбранного USB‑устройства')
        r = self.call('termux-usb','-r',path)
        ok = [s for s in lines(r) if s in ('Permission granted.', 'yes')]
        if r.code or len(ok)!=1:
            raise HostError('Разрешение Termux:API не подтверждено')

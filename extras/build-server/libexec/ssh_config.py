#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""OpenSSH profile for one explicitly approved Spacewar login."""
from __future__ import annotations

import base64
import ipaddress
import json
import os
import pwd
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

SSHD = '/usr/sbin/sshd'
IP = '/usr/sbin/ip'
NMCLI = '/usr/bin/nmcli'
UUID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', re.ASCII)
IFACE = re.compile(r'[A-Za-z0-9_.-]{1,15}', re.ASCII)
ROOT = Path('/etc/spacewar/ssh')
ACCOUNT = re.compile(r'[a-z_][a-z0-9_-]{0,30}', re.ASCII)


def address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    addr = ipaddress.ip_address(value)
    if (addr.is_unspecified or addr.is_multicast or addr.is_link_local
            or getattr(addr, 'scope_id', None)
            or getattr(addr, 'ipv4_mapped', None)):
        raise ValueError('Укажите конкретный LAN/VPN/loopback IP без scope; wildcard запрещён')
    return addr


def portnum(value: str) -> int:
    if re.fullmatch(r'[0-9]{1,5}', value) and 1024 <= int(value) <= 65535:
        return int(value)
    raise ValueError('Укажите порт 1024–65535')


def login(user: str) -> pwd.struct_passwd:
    if not ACCOUNT.fullmatch(user) or user == 'root':
        raise ValueError('Требуется имя существующего обычного пользователя')
    row = pwd.getpwnam(user)
    if row.pw_uid < 1000 or row.pw_uid == 65534 or not row.pw_dir.startswith('/'):
        raise ValueError('Системные учетные записи запрещены')
    shells = Path('/etc/shells').read_text(encoding='ascii').splitlines()
    if row.pw_shell not in shells or row.pw_shell.endswith(('/false', '/nologin')):
        raise ValueError('Пользователь не имеет разрешённого интерактивного shell')
    if not Path(row.pw_dir).is_dir():
        raise ValueError('Домашний каталог пользователя недоступен')
    return row


def public_key(path: Path) -> str:
    # Не открывать лишние файлы/устройства в качестве root: только файл,
    # не ссылку, FIFO, UNIX-сокет или устройство. Берём один публичный ключ.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError('Требуется обычный файл публичного ключа')
        raw = f.read(4097)
    if len(raw) > 4096 or raw.strip().count(b'\n'):
        raise ValueError('Требуется один публичный ключ OpenSSH')
    parts = raw.split(maxsplit=2)
    if len(parts) < 2 or parts[0] != b'ssh-ed25519':
        raise ValueError('Поддерживается открытый Ed25519-ключ (ssh-keygen -t ed25519)')
    packed = base64.b64decode(parts[1], validate=True)
    if (len(packed) != 51 or packed[:4] != b'\x00\x00\x00\x0b'
            or packed[4:15] != b'ssh-ed25519' or packed[15:19] != b'\x00\x00\x00\x20'):
        raise ValueError('Некорректная структура открытого Ed25519-ключа')
    return b' '.join(parts[:2]).decode('ascii') + '\n'


def config(user: str, host: str, port: str, path: Path = ROOT) -> str:
    if not ACCOUNT.fullmatch(user) or user == 'root':
        raise ValueError('Недопустимый логин')
    host, port = address(host), portnum(port)
    family = 'inet' if host.version == 4 else 'inet6'
    return (
        'AddressFamily ' + family + '\n'
        f'Port {port}\nListenAddress {host}\n'
        f'HostKey {path}/host_ed25519\n'
        f'AuthorizedKeysFile {path}/authorized_keys\n'
        f'AllowUsers {user}\n'
        'PidFile none\nStrictModes yes\nUsePAM yes\nPermitRootLogin no\n'
        'PasswordAuthentication no\nKbdInteractiveAuthentication no\n'
        'PubkeyAuthentication yes\nAuthenticationMethods publickey\nPermitEmptyPasswords no\n'
        'GSSAPIAuthentication no\nHostbasedAuthentication no\nPermitUserEnvironment no\n'
        'DisableForwarding yes\nPermitTunnel no\nPermitTTY yes\n'
        'PermitUserRC no\nLoginGraceTime 30\nMaxAuthTries 4\n'
        'ClientAliveInterval 60\nClientAliveCountMax 3\nLogLevel VERBOSE\n'
        'Subsystem sftp internal-sftp\n'
    )


def assigned(host: str, iface: str | None = None) -> bool:
    cmd = [IP, '-j', 'address', 'show']
    if iface is not None:
        if not IFACE.fullmatch(iface):
            raise ValueError('Недопустимый сетевой интерфейс')
        cmd.extend(('dev', iface))
    data = json.loads(subprocess.check_output(cmd, text=True))
    return any(a.get('local') == host and
               not a.get('tentative') and not a.get('dadfailed') and
               not {'tentative', 'dadfailed'}.intersection(a.get('flags', []))
               for dev in data if iface is None or dev.get('ifname') == iface
               for a in dev.get('addr_info', []))


def read_scope(path: Path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'rb') as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or stat.S_IMODE(st.st_mode) != 0o600:
            raise ValueError('Некорректный файл сетевого ограничения SSH')
        data = f.read(38).decode('ascii')
    if not data.endswith('\n') or not UUID.fullmatch(data[:-1]):
        raise ValueError('Некорректный UUID сетевого ограничения SSH')
    return data[:-1]


def active_interface(uuid: str) -> str:
    if not UUID.fullmatch(uuid):
        raise ValueError('Нужен UUID подключения NetworkManager')
    out = subprocess.check_output([NMCLI, '-t', '-e', 'no', '-f', 'UUID,DEVICE',
                                   'connection', 'show', '--active'],
                                  text=True, timeout=5)
    matches = [row[37:] for row in out.splitlines() if row.startswith(uuid + ':')]
    if len(matches) != 1 or not IFACE.fullmatch(matches[0]):
        raise ValueError('Выбранный профиль NetworkManager не активен на одном интерфейсе')
    return matches[0]


def network_gate(fields: dict[str, list[str]], uuid: str, event_iface: str | None = None) -> None:
    listen, = fields['listenaddress']
    host = listen.rsplit(':', 1)[0].strip('[]')
    iface = active_interface(uuid)
    if event_iface is not None and iface != event_iface:
        raise ValueError('Событие не относится к активному интерфейсу этого профиля')
    if not assigned(host, iface):
        raise ValueError('Согласованный SSH-адрес не назначен выбранному профилю')

def effective(path: Path) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    cmd = [SSHD, '-T', '-f', str(path),
           '-C', 'user=root,addr=127.0.0.1,host=localhost']
    text = subprocess.check_output(cmd, text=True)
    for line in text.splitlines():
        key, value = line.split(' ', 1)
        result.setdefault(key, []).append(value)
    return result


def validate(path: Path, require_live_ip: bool = True) -> dict[str, list[str]]:
    # Политика применяется и проверяется самим OpenSSH, а не только grep файла.
    fields = effective(path)
    fixed = {
        'strictmodes': 'yes', 'permitrootlogin': 'no', 'passwordauthentication': 'no',
        'kbdinteractiveauthentication': 'no', 'pubkeyauthentication': 'yes',
        'authenticationmethods': 'publickey', 'disableforwarding': 'yes',
        'gssapiauthentication': 'no', 'hostbasedauthentication': 'no',
        'permitemptypasswords': 'no', 'subsystem': 'sftp internal-sftp',
        'authorizedkeysfile': str(path.parent / 'authorized_keys'),
        'hostkey': str(path.parent / 'host_ed25519'),
    }
    for k, expected in fixed.items():
        if fields.get(k) != [expected]:
            raise ValueError(f'небезопасная настройка sshd: {k}')
    # В конфигурации не должно быть Match/Include/нескольких ListenAddress
    # или более широкого AllowUsers. Сравнение со сгенерированным профилем.
    user, = fields.get('allowusers', ())
    addrport, = fields.get('listenaddress', ())
    host, port = addrport.rsplit(':', 1)
    host = host.strip('[]')
    if path.read_text(encoding='ascii') != config(user, host, port, path.parent):
        raise ValueError('Конфигурация отличается от штатного профиля')
    if require_live_ip:
        login(user)
        scope = read_scope(path.parent / 'network.uuid')
        if scope is not None:
            network_gate(fields, scope)
        elif not assigned(host):
            raise ValueError(f'Адрес {host} не назначен. Подключите LAN/VPN либо задайте действующий IP.')
    return fields


def atomic(path: Path, content: str, mode: int) -> None:
    fd, filename = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name)
    try:
        with os.fdopen(fd, 'w', encoding='ascii') as f:
            os.fchmod(f.fileno(), mode)
            f.write(content)
        os.replace(filename, path)
    finally:
        if os.path.exists(filename):
            os.unlink(filename)


def setup(user: str, pubkey: str, host: str, port: str) -> None:
    login(user)
    host = str(address(host))
    portnum(port)
    if not assigned(host):
        raise ValueError(f'Нет интерфейса с адресом {host}')
    key = public_key(Path(pubkey))
    ROOT.mkdir(mode=0o755, parents=True, exist_ok=True)
    if ROOT.is_symlink() or ROOT.stat().st_uid != 0 or ROOT.stat().st_mode & 0o022:
        raise ValueError('Каталог SSH-профиля небезопасен')
    hostkey = ROOT/'host_ed25519'
    if not hostkey.exists():
        subprocess.run(['/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-N', '',
                        '-f', str(hostkey)], check=True)
    if not hostkey.is_file() or hostkey.is_symlink() or hostkey.stat().st_uid != 0 or hostkey.stat().st_mode & 0o077:
        raise ValueError('Некорректные права ключа сервера')
    atomic(ROOT/'authorized_keys', key, 0o644)
    atomic(ROOT/'sshd_config', config(user, host, port), 0o644)
    validate(ROOT/'sshd_config')
    subprocess.run(['/usr/bin/ssh-keygen', '-lf', str(hostkey)+'.pub'], check=True)
    print(f'Профиль {user}@{host}:{port} записан. Служба ещё не запущена.')


if __name__ == '__main__':
    try:
        action, *rest = sys.argv[1:]
        if action == 'setup' and len(rest) in (3, 4):
            setup(*rest, *(['2222'] if len(rest) == 3 else []))
        elif action == 'check' and len(rest) == 1:
            validate(Path(rest[0]))
        elif action == 'set-network' and len(rest) == 2:
            file, uuid = rest
            path = Path(file)
            fields = validate(path, False)
            login(fields['allowusers'][0])
            network_gate(fields, uuid)
            atomic(path.parent / 'network.uuid', uuid + '\n', 0o600)
        elif action == 'clear-network' and len(rest) == 1:
            (Path(rest[0]).parent / 'network.uuid').unlink(missing_ok=True)
        elif action == 'check-network' and len(rest) == 3:
            file, uuid, iface = rest
            path = Path(file)
            if read_scope(path.parent / 'network.uuid') != uuid:
                raise ValueError('Сетевой профиль SSH не согласован')
            fields = validate(path, False)
            login(fields['allowusers'][0])
            network_gate(fields, uuid, iface)
        else:
            raise ValueError('Неверные параметры SSH-профиля')
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as err:
        print(f'Spacewar SSH: {err}', file=sys.stderr)
        sys.exit(1)

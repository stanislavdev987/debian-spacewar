#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
here=$(cd -- "$(dirname -- "$0")" && pwd)
install_files() {
    local prefix=$1
    install -D -m 0644 "$here/units/spacewar-sshd.service" "$prefix/usr/lib/systemd/system/spacewar-sshd.service"
    install -D -m 0755 "$here/libexec/ssh_config.py" "$prefix/usr/libexec/spacewar/ssh_config.py"
    install -D -m 0755 "$here/bin/spacewar-ssh" "$prefix/usr/sbin/spacewar-ssh"
    install -D -m 0755 "$here/dispatcher/85-spacewar-sshd" "$prefix/usr/lib/NetworkManager/dispatcher.d/85-spacewar-sshd"
    install -D -m 0755 "$here/bin/spacewar-build" "$prefix/usr/sbin/spacewar-build"
    install -D -m 0755 "$here/bin/spacewar-server-check" "$prefix/usr/bin/spacewar-server-check"
}
if [[ ${1:-} == --stage ]]; then
    [[ $# == 2 && -d $2 ]] || { echo 'Требуется существующий каталог упаковки' >&2; exit 64; }
    root=$(realpath -- "$2")
    [[ "$root" != / ]] || exit 64
    install_files "$root"
    exit
fi
[[ $EUID -eq 0 ]] || { echo "Запустите sudo bash $0 [--vpn]." >&2; exit 64; }
[[ $# -le 1 && ( $# -eq 0 || $1 == --vpn ) ]] || exit 64
[[ -f /etc/spacewar-release && "$(cat /etc/spacewar-release)" == SPACEDEB13 &&
   "$(dpkg --print-architecture)" == arm64 &&
   "$(cat /proc/1/comm)" == systemd ]] || { echo 'Нужен запущенный SpaceDebian ARM64.' >&2; exit 69; }
test -x /usr/sbin/sshd
test -x /usr/bin/spacewar-mode
mapfile -t packages <"$here/packages.txt"
if [[ $# == 1 ]]; then
    mapfile -t vpn <"$here/packages-vpn.txt"
    packages+=("${vpn[@]}")
fi
apt-get update
apt-get install --no-install-recommends -- "${packages[@]}"
install_files ''
systemctl daemon-reload
printf 'Дополнение установлено. SSH не открыт автоматически. Настройка: sudo spacewar-ssh setup USER КЛЮЧ.pub IP [PORT].\n'

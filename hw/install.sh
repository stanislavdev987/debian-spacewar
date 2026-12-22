#!/bin/bash
set -euo pipefail
here=$(dirname "$(realpath "$0")")
: "${1:?Укажите существующий корень образа}"
root=$(realpath -e -- "$1")
cd "$here"
[[ -d $root && $root != / ]] || exit 2
cp -a --no-preserve=ownership files/. "$root/"
install -Dm755 spacewar-hardware "$root/usr/bin/spacewar-hardware"
use() {
    local service="$1" target="$2"
    install -d "$root/etc/systemd/system/$target.wants"
    ln -sfn "/usr/lib/systemd/system/$service.service" "$root/etc/systemd/system/$target.wants/$service.service"
}
use spacewar-uim ModemManager.service
use spacewar-sim-hotswap multi-user.target
use rmtfs multi-user.target
use tqftpserv multi-user.target
use ModemManager multi-user.target
use bluetooth bluetooth.target
# Keep ADSP audio available until SSC startup is safe on Spacewar.
ln -sfn /dev/null "$root/etc/systemd/system/hexagonrpcd.service"
ln -sfn /dev/null "$root/etc/systemd/system/qrtr-ns.service"
u="$root/usr/share/alsa/ucm2/conf.d/sm8250"
install -d "$u"
ln -sfn ../../Nothing/spacewar/NP1.conf "$u/NP1.conf"
use spacewar-late-dsp multi-user.target
install -d "$root/etc/systemd/system/timers.target.wants"
ln -sfn /usr/lib/systemd/system/spacewar-audio-reprobe.timer "$root/etc/systemd/system/timers.target.wants/spacewar-audio-reprobe.timer"

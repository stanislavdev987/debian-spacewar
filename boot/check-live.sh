#!/bin/bash
# SPDX-License-Identifier: MIT
# Чтение состояния, без изменения конфигурации и без отправки данных.
set -eu
tr '\0' '\n' </proc/device-tree/compatible | grep -Fxq 'nothing,spacewar' || {
  echo 'Запустите локально на целевом Spacewar'; exit 2; }
uname -r
printf 'Root: ';findmnt -rn -o SOURCE,FSTYPE,OPTIONS /
printf 'Session: %s\n' "${XDG_SESSION_TYPE:-tty}"
printf 'Размер страницы: ';getconf PAGESIZE
lsblk -o NAME,TYPE,SIZE,FSTYPE,TRAN
swapon --show=NAME,SIZE,PRIO
free -h
systemctl --failed --no-pager || :
for item in /sys/class/drm/*/status /sys/class/drm/*/modes /sys/class/thermal/thermal_zone*/{type,temp} /sys/class/power_supply/*/{status,capacity} /sys/class/remoteproc/*/{name,state};do
  if [[ -r "$item" ]];then echo "=== $item";cat "$item" || :;fi
done
# Только наличие адаптеров, не MAC, SSID или номер SIM.
if command -v nmcli >/dev/null;then nmcli -f TYPE,STATE device status || :;fi
if command -v wpctl >/dev/null;then wpctl status 2>/dev/null | grep -E '^Audio|Sinks:|Sources:' || :;fi
if [[ -n ${DISPLAY:-} ]] && command -v glxinfo >/dev/null;then
 glxinfo -B | grep -E 'OpenGL renderer|accelerated|Vendor' || :
fi

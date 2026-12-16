#!/system/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Разовый снимок на стоке A063; запускать через termux-adb shell -T sh -s.
# Не требует root, не собирает серийные номера, не меняет режимы и не опрашивает в фоне.
set -u
fail() { printf '%s\n' "$1" >&2; exit 2; }
[ "$(getprop ro.product.device)" = Spacewar ] &&
[ "$(getprop ro.product.model)" = A063 ] &&
[ "$(getprop ro.build.display.id)" = V3.2-260618-1045 ] ||
  fail 'Ожидается Spacewar A063 V3.2-260618-1045.'
# Выводим только десятичные целые числа (null, если доступа нет).
num() {
  case "$1" in
    0) printf 0; return;;
    -*) n=${1#-};;
    *) n=$1;;
  esac
  case "$n" in ''|0*|*[!0-9]*) printf null;; *) printf '%s' "$1";; esac
}
file_num() {
  x=''
  if { IFS= read -r x < "$1"; } 2>/dev/null; then num "$x"; else printf null; fi
}
bool() { case "$1" in true) printf 1;; false) printf 0;; *) printf null;; esac; }
report=$(dumpsys battery 2>/dev/null) || fail 'dumpsys battery недоступен.'
case "$report" in *'UPDATES STOPPED'*|*'updates stopped'*) fail 'Остановлены аппаратные обновления АКБ.';; esac
ac=null; usb=null; wireless=null; dock=null; status=null; health=null; present=null
scale=null; level=null; temp=null; volt=null; count=null
# Не отправлять сырой dumpsys: вендор вправе дополнять его произвольными полями.
while read -r entry; do
  v=${entry#*: }
  case "$entry" in
    'AC powered: '*) ac=$(bool "$v");;
    'USB powered: '*) usb=$(bool "$v");;
    'Wireless powered: '*) wireless=$(bool "$v");;
    'Dock powered: '*) dock=$(bool "$v");;
    'status: '*) status=$(num "$v");;
    'health: '*) health=$(num "$v");;
    'present: '*) present=$(bool "$v");;
    'scale: '*) scale=$(num "$v");;
    'level: '*) level=$(num "$v");;
    'temperature: '*) temp=$(num "$v");;
    'voltage: '*) volt=$(num "$v");;
    'Charge counter: '*) count=$(num "$v");;
  esac
done <<DATA
$report
DATA
[ "$present" = 1 ] && [ "$scale" = 100 ] &&
[ "$level" != null ] && [ "$level" -ge 0 ] && [ "$level" -le 100 ] ||
  fail 'Нет достоверного уровня АКБ.'
if ! { read -r up rest < /proc/uptime; } 2>/dev/null; then fail 'Нет времени с загрузки.'; fi
sec=$(num "${up%%.*}"); [ "$sec" != null ] || fail 'Нет времени с загрузки.'
boot=$(num "$(settings get global boot_count 2>/dev/null)")
printf '{"schema":"spacewar-stock-v1","uptime_s":%s,"boot_count":%s,' "$sec" "$boot"
printf '"ac":%s,"usb":%s,"wireless":%s,"dock":%s,' "$ac" "$usb" "$wireless" "$dock"
printf '"level":%s,"status":%s,"health":%s,"temp_dC":%s,' "$level" "$status" "$health" "$temp"
printf '"voltage_mV":%s,"charge_counter_uAh":%s,' "$volt" "$count"
printf '"brightness_setting":%s,"automatic_brightness":%s,' \
  "$(num "$(settings get system screen_brightness 2>/dev/null)")" \
  "$(num "$(settings get system screen_brightness_mode 2>/dev/null)")"
printf '"current_uA":%s,"thermal_mC":{' "$(file_num /sys/class/power_supply/battery/current_now)"
sep=''
for z in /sys/class/thermal/thermal_zone*; do
  if ! { IFS= read -r name < "$z/type"; } 2>/dev/null; then continue; fi
  case "$name" in
    quiet-therm-usr|chg-skin-therm-usr|conn-therm-usr|batt-therm-usr|charger-therm-usr|usb-therm2-usr|gpuss-[01]-usr|cpu-[01]-[0-7]-usr|msm-skin-therm-usr|ddr-usr|mdmss-[0-3]-usr)
      printf '%s"%s":%s' "$sep" "$name" "$(file_num "$z/temp")"; sep=,;;
  esac
done
printf '},"cpufreq_kHz":{'
for n in 0 4 7; do
  p=/sys/devices/system/cpu/cpufreq/policy$n
  governor=unknown
  if { IFS= read -r g < "$p/scaling_governor"; } 2>/dev/null; then
    case "$g" in schedutil|conservative|powersave|performance|ondemand|walt|interactive) governor=$g;; esac
  fi
  printf '"policy%s":{"cur":%s,"min":%s,"max":%s,"governor":"%s"}' "$n" \
    "$(file_num "$p/scaling_cur_freq")" "$(file_num "$p/scaling_min_freq")" \
    "$(file_num "$p/scaling_max_freq")" "$governor"
  if [ "$n" != 7 ]; then printf ','; fi
done
printf '},"gpu_Hz":%s}\n' "$(file_num /sys/class/kgsl/kgsl-3d0/devfreq/cur_freq)"

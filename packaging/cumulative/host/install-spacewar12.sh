#!/data/data/com.termux/files/usr/bin/bash
# Source candidate. Production trust is empty intentionally. No CLI/env overrides.
set -Eeuo pipefail
umask 077
export LC_ALL=C LANG=C
unset ANDROID_SERIAL FASTBOOT_SERIAL BASH_ENV ENV GNUPGHOME CDPATH
readonly APPROVED_KIT_PRIMARY=''
readonly APPROVED_CERT_SHA256=''
readonly TERMUX_ROOT='/data/data/com.termux/files'
readonly SHELL_WAIT=60
readonly GADGET_WAIT=480
readonly USB_TRANSFER_WAIT=180
readonly RESULT_WAIT=2400
readonly CAP=67108864
readonly STAGE_CAP=100663296
readonly NORMAL_CAP=20971520
readonly RELEASE_PRIMARY='E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A'
readonly ABI='7.2.9-spacewar50091843569'
readonly AUTHORITY='3ff773cc4c9e3b68c8e8326b114298ac7fd16ff603c0ec5dd187d95b05d4da49'
readonly OFFICIAL_BOOT='98aa709dc474d98c125c7a9a6633a2b09213cb311aee6d423f28484fa0faa009'
readonly OFFICIAL_SUMS='2188d064d41ba50618820f84046a079e3848faf6a767e8d36cb5f10b1ded1889'
readonly GSERIAL='SWCUM12-USB'
readonly GPRODUCT='spacewar-cumulative-receiver'
readonly MANIFEST='wrapper-manifest.json'
readonly SIGNATURE='wrapper-manifest.sig'
readonly KEY='wrapper-key.asc'
phase='До загрузки'
work=''
locked=0
die() { printf '%s: %s\n' "$phase" "$*" >&2; exit 1; }
[[ $APPROVED_KIT_PRIMARY =~ ^[A-F0-9]{40}$ && $APPROVED_CERT_SHA256 =~ ^[a-f0-9]{64}$ &&
   $APPROVED_KIT_PRIMARY != "$RELEASE_PRIMARY" ]] ||
   die 'Публичный ключ выпуска этого установщика не утверждён. USB-команд не было.'
(( EUID != 0 )) || die 'Сценарий предназначен только для Termux без root.'
(( $# == 1 )) || die 'Нужен один путь к распакованному подписанному комплекту.'
readonly root="$TERMUX_ROOT/usr/bin"
readonly base="$TERMUX_ROOT/home"
export PATH="$root"
export HOME="$base"
export TMPDIR="$TERMUX_ROOT/usr/tmp"
# Pin exact installed Termux executable basenames, not shell aliases/PATH picks.
for n in termux-fastboot termux-usb jq gpg gpgv mktemp mkdir rmdir rm realpath stat dd sha256sum chmod cmp timeout awk sleep; do
    [[ -f "$root/$n" && -x "$root/$n" ]] || die "В Termux не найден $n."
    actual=$("$root/realpath" -e -- "$root/$n") || die "Не удалось установить путь $n."
    [[ $actual == "$root/"* && ! -L $actual ]] || die "Исполняемый файл $n не из проверенного префикса."
done
[[ -d "$base" && ! -L "$base" && -O "$base" ]] || die 'Нужен собственный приватный каталог Termux.'
source_dir=$("$root/realpath" -e -- "$1") || die 'Каталог комплекта не найден.'
[[ -d $source_dir && $source_dir != / ]] || die 'Неверный каталог комплекта.'
readonly source_dir
readonly lock="$base/.spacewar-12-install.running"
clean() {
    local rc=$?
    trap - EXIT HUP INT TERM
    if [[ -n $work && $work == "$base/.spacewar12."* && -d $work && ! -L $work ]]; then
        "$root/rm" -rf -- "$work" || true
    fi
    if (( locked )); then "$root/rmdir" -- "$lock" || true; fi
    exit "$rc"
}
trap clean EXIT
trap 'die "Остановлено. Не повторяйте передачу, пока не выяснено состояние устройства."' HUP INT TERM
"$root/mkdir" -- "$lock" || die 'Другой запуск уже держит блокировку.'
locked=1
work=$("$root/mktemp" -d -- "$base/.spacewar12.XXXXXXXX") || die 'Нет места для приватной копии.'
[[ -d $work && ! -L $work && -O $work && $("$root/stat" -c %a -- "$work") == 700 ]] ||
    die 'Небезопасная приватная копия.'
readonly work
"$root/mkdir" -- "$work/gnupg" || die 'Нельзя изолировать проверку подписи.'
readonly GNUPGHOME="$work/gnupg"
export GNUPGHOME

# Child process bounded even if a Termux:API permission dialog or read hangs.
limited() { local t=$1; shift; "$root/timeout" -k 5s "${t}s" "$@" </dev/null; }
safe_copy() {
    local name=$1 bound=$2 min=$3 f="$source_dir/$1" z
    [[ -f $f && ! -L $f && -r $f ]] || die "Нет обычного файла $name."
    # Do not follow source links; do not block on a substituted special file;
    # read at most cap+1 bytes so an oversized shared-storage file cannot fill HOME.
    limited "$SHELL_WAIT" "$root/dd" if="$f" of="$work/$name" bs=65536 count="$((bound+1))" \
        iflag=nofollow,nonblock,fullblock,count_bytes oflag=nofollow conv=excl status=none ||
        die "Не удалось получить приватную копию $name."
    z=$("$root/stat" -c %s -- "$work/$name") || die "Не удалось измерить $name."
    [[ $z =~ ^[0-9]{1,10}$ ]] && (( z >= min && z <= bound )) || die "Неверный размер $name."
    [[ -f $work/$name && ! -L $work/$name && -O $work/$name ]] || die "Копия $name изменилась."
    "$root/chmod" 0400 -- "$work/$name"
}
digest() {
    local out
    out=$("$root/sha256sum" < "$1") || return 1
    [[ $out =~ ^([a-f0-9]{64})[[:space:]]+-$ ]] || return 1
    printf '%s\n' "${BASH_REMATCH[1]}"
}
safe_copy "$MANIFEST" 32768 8
safe_copy "$SIGNATURE" 32768 8
safe_copy "$KEY" 65536 20
[[ $(digest "$work/$KEY") == "$APPROVED_CERT_SHA256" ]] || die 'Не совпадает закреплённый открытый сертификат.'
limited "$SHELL_WAIT" "$root/gpg" --no-options --batch --no-tty --homedir "$GNUPGHOME" \
    --dearmor --output "$work/approved-kit.gpg" -- "$work/$KEY" >"$work/gpg-import.out" 2>"$work/gpg-import.err" ||
    die 'Публичный ключ выпуска не читается.'
limited "$SHELL_WAIT" "$root/gpgv" --homedir "$GNUPGHOME" --keyring "$work/approved-kit.gpg" \
    --status-fd 1 -- "$work/$SIGNATURE" "$work/$MANIFEST" >"$work/gpg-status" 2>"$work/gpg-errors" ||
    die 'Подпись манифеста не прошла проверку.'
"$root/awk" -v pin="$APPROVED_KIT_PRIMARY" '
    $1=="[GNUPG:]" && $2=="VALIDSIG" {
        ++n
        if ((NF==12 && $12==pin) || (NF==11 && $3==pin)) {
            if ($10 ~ /^(8|9|10|11)$/ && $11=="00") ++good
        }
    }
    $1=="[GNUPG:]" && $2 ~ /^(BADSIG|ERRSIG|REVKEYSIG|EXPKEYSIG|EXPSIG|KEYREVOKED|KEYEXPIRED|SIGEXPIRED|FAILURE|NODATA)$/ { bad=1 }
    END { if (n!=1 || good!=1 || bad) exit 1 }
' "$work/gpg-status" || die 'Нет ровно одной действительной подписи SHA-2 от утверждённого издателя.'
"$root/jq" -cS . "$work/$MANIFEST" >"$work/manifest.canonical" 2>/dev/null ||
    die 'Манифест не JSON.'
"$root/cmp" -s -- "$work/$MANIFEST" "$work/manifest.canonical" ||
    die 'Неканонический JSON или повторяющиеся поля манифеста.'
"$root/jq" -e --arg key "$APPROVED_KIT_PRIMARY" --arg apt "$RELEASE_PRIMARY" --arg release "$AUTHORITY" \
    --arg version "$ABI" --arg official "$OFFICIAL_BOOT" --arg sums "$OFFICIAL_SUMS" \
    --argjson stage "$STAGE_CAP" --argjson normal "$NORMAL_CAP" --argjson cap "$CAP" '
  def img($name;$limit;$n): type=="object" and keys==["name","sha256","size"] and
    .name==$name and (.sha256|type=="string" and length==64 and test("^[0-9a-f]{64}$")) and
    (.size|type=="number" and floor==. and . >= $n and . <= $limit);
  type=="object" and
  keys==["abi","artifacts","authority","format","kit_signer","model",
         "official_boot_sha256","official_manifest_sha256","purpose","release_key","slot"] and
  .format=="spacewar-cumulative-wrapper-v1" and .purpose=="production" and .model=="nothing,spacewar" and
  .slot=="b" and .release_key==$apt and .kit_signer==$key and .authority==$release and .abi==$version and
  .official_boot_sha256==$official and .official_manifest_sha256==$sums and
  (.artifacts|type=="object" and keys==["normal","stage","transfer"] and
   (.stage|img("temporary-v2.img";$stage;16384) and .size%4096==0) and
   (.normal|img("normal-b-v2.img";$normal;16384) and .size%4096==0) and
   (.transfer|img("transfer-12.bin";$cap;34830552) and .size%512==17))' "$work/$MANIFEST" >/dev/null ||
    die 'Комплект не привязан к выпуску #12, Spacewar и слоту B.'
artifact() {
    local role=$1 name=$2 bound=$3 hash bytes
    hash=$("$root/jq" -er --arg r "$role" '.artifacts[$r].sha256' "$work/$MANIFEST") ||
        die "Нет подписанного SHA-256: $name."
    bytes=$("$root/jq" -er --arg r "$role" '.artifacts[$r].size' "$work/$MANIFEST") ||
        die "Нет подписанного размера: $name."
    [[ $bytes =~ ^[0-9]{1,9}$ ]] && (( bytes <= bound )) || die "Превышен размер: $name."
    safe_copy "$name" "$bytes" "$bytes"
    [[ $(digest "$work/$name") == "$hash" ]] || die "Несовпадение SHA-256: $name."
}
artifact stage temporary-v2.img "$STAGE_CAP"
artifact normal normal-b-v2.img "$NORMAL_CAP"
artifact transfer transfer-12.bin "$CAP"
normal=$("$root/jq" -er '.artifacts.normal.sha256' "$work/$MANIFEST")
temporary=$("$root/jq" -er '.artifacts.stage.size' "$work/$MANIFEST")
readonly normal temporary

# Only the explicit necessary command set below; no flashing or reboot commands.
usb_inventory() {
    limited "$SHELL_WAIT" "$root/termux-usb" -l >"$work/usb.out" 2>"$work/usb.err" || return 11
    "$root/jq" -er '
        if type!="array" then error("nonarray")
        elif length==0 then ""
        elif length==1 and (.[0]|type=="string" and length==20 and test("^/dev/bus/usb/[0-9]{3}/[0-9]{3}$")) then .[0]
        else error("ambiguous")
        end' "$work/usb.out" 2>/dev/null || return 12
}
list_fastboot() {
    limited "$SHELL_WAIT" "$root/termux-fastboot" devices >"$work/list.out" 2>"$work/list.err" || return 11
    [[ ! -s $work/list.err ]] || return 12
    "$root/awk" '
        NF>0 { if (NF!=2 || $2!="fastboot" || $1 !~ /^[A-Za-z0-9_.-]+$/ || length($1)>64 || $1 ~ /^-/) bad=1;
               ++n; serial=$1 }
        END { if (bad || n>1) exit 1; if (n==1) print serial }
    ' "$work/list.out" || return 12
}
getvar() {
    local selected=$1 k=$2 rc=0
    limited "$SHELL_WAIT" "$root/termux-fastboot" -s "$selected" getvar "$k" >"$work/var.log" 2>&1 || rc=$?
    if (( rc != 0 )); then
        # Distinguish ABL's documented unknown variable from other I/O failures.
        if (( rc == 1 )) && "$root/awk" '
            /FAILED \(remote: / && /(GetVar Variable Not found|unknown variable|Unknown variable|Variable not found)/ { ++n }
            END { exit(n!=1) }' "$work/var.log"; then return 22; fi
        return 11
    fi
    "$root/awk" -v p="$k:" '
        { sub(/\r$/, ""); sub(/^\(bootloader\)[[:space:]]*/, "") }
        /^[[:space:]]*FAILED/ { bad=1 }
        index($0,p)==1 {
            a=substr($0,length(p)+1); sub(/^[ \t]+/,"",a); sub(/[ \t]+$/,"",a);
            if (a=="" || a !~ /^[A-Za-z0-9_.-]+$/ || length(a)>64) bad=1;
            ++n; ans=a
        }
        END { if (bad || n!=1) exit 1; print ans }
    ' "$work/var.log" || return 12
}
require_var() {
    local k=$1 expected=$2 v
    v=$(getvar "$serial" "$k") || die "Не удалось проверить $k безопасно."
    [[ $v == "$expected" ]] || die "Загрузчик не подтвердил $k=$expected."
}
parse_positive() {
    local v=$1
    if [[ $v =~ ^0[xX]([a-fA-F0-9]{1,12})$ ]]; then
        printf '%d\n' "$((16#${BASH_REMATCH[1]}))"
    elif [[ $v =~ ^(0|[1-9][0-9]{0,12})$ ]]; then
        printf '%d\n' "$((10#$v))"
    else
        return 1
    fi
}
ensure_identity() {
    local wanted_bus=$1 wanted_serial=$2 x y
    x=$(usb_inventory) || return 1
    [[ $x == "$wanted_bus" ]] || return 1
    y=$(list_fastboot) || return 1
    [[ $y == "$wanted_serial" ]] || return 1
    [[ $(usb_inventory) == "$wanted_bus" ]]
}
old_usb=$(usb_inventory) || die 'USB-инвентарь не верифицирован или подключено несколько устройств.'
[[ -n $old_usb ]] || die 'Устройство не обнаружено. Нужен прямой кабель к одному Spacewar.'
serial=$(list_fastboot) || die 'Список Fastboot неоднозначен или не читается.'
[[ -n $serial && $serial != "$GSERIAL" ]] || die 'Нужен исходный загрузчик, не уже работающий приёмник.'
readonly old_usb serial
# On this device ABL exposes the exact product name Spacewar, not the retail
# model string A063. Data partition size may be unavailable in the ABL; the
# independently authenticated temporary receiver then requires it before writes.
require_var product Spacewar
require_var is-userspace no
require_var unlocked yes
require_var current-slot b
require_var snapshot-update-status none
n=$(getvar "$serial" partition-size:boot_b) || die 'Не удалось проверить размер boot_b.'
n=$(parse_positive "$n") || die 'Непонятный размер boot_b.'
(( n==100663296 )) || die 'Нужен ровно прежний boot_b 96 МиБ.'
u_rc=0
u=$(getvar "$serial" partition-size:userdata) || u_rc=$?
case $u_rc in
    0) u=$(parse_positive "$u") || die 'Непонятный размер userdata.'
       (( u==0x388d5d3000 )) || die 'Геометрия userdata не совпадает.' ;;
    22) : ;; # Only explicit unknown variable on classic ABL, not timeout or wrong size.
    *) die 'Не удалось безопасно проверить ответ о геометрии userdata.' ;;
esac
n=$(getvar "$serial" max-download-size) || die 'Не удалось подтвердить предел временной загрузки.'
n=$(parse_positive "$n") || die 'Непонятный предел временной загрузки.'
(( n>=temporary && n<=0xffffffff )) || die 'Загрузчик не принимает подписанный временный образ по размеру.'
ensure_identity "$old_usb" "$serial" || die 'USB до загрузки изменился.'
phase='Временная загрузка'
limited "$SHELL_WAIT" "$root/termux-fastboot" -s "$serial" boot "$work/temporary-v2.img" >"$work/boot.log" 2>&1 ||
    die 'Команда не подтверждена. Повторная загрузка не выполнялась.'
phase='Обнаружение нового временного приёмника'
start=$SECONDS
new_usb=''
while (( SECONDS - start < GADGET_WAIT )); do
    if ! candidate=$(usb_inventory); then die 'Новый USB-инвентарь неоднозначен или не читается.'; fi
    if [[ -z $candidate || $candidate == "$old_usb" ]]; then "$root/sleep" 2; continue; fi
    [[ ${candidate%/*} == "${old_usb%/*}" ]] || die 'Появился USB-узел на другой шине.'
    if ! who=$(list_fastboot); then die 'Новый Fastboot неоднозначен или не читается.'; fi
    if [[ -z $who ]]; then "$root/sleep" 2; continue; fi
    [[ $who == "$GSERIAL" ]] || die 'Новый USB-узел не является ожидаемым приёмником.'
    [[ $(getvar "$GSERIAL" product) == "$GPRODUCT" &&
       $(getvar "$GSERIAL" is-userspace) == yes &&
       $(getvar "$GSERIAL" version) == 0.4 ]] || die 'Временный приёмник не совпадает с контрактом.'
    ensure_identity "$candidate" "$GSERIAL" || die 'USB-личность приёмника изменилась.'
    new_usb=$candidate; break
done
[[ -n $new_usb ]] || die 'Подписанный временный приёмник не появился. Передача не начиналась.'
readonly new_usb
phase='Однократная передача подписанного обновления'
ensure_identity "$new_usb" "$GSERIAL" || die 'Приёмник исчез или заменён.'
if ! limited "$USB_TRANSFER_WAIT" "$root/termux-fastboot" -s "$GSERIAL" stage "$work/transfer-12.bin" >"$work/transfer.log" 2>&1; then
    die 'Передача не подтверждена. Состояние неизвестно, повторной отправки не было.'
fi
# Classic stage only acknowledges transfer; a separate trusted receipt is needed.
printf '%s\n' 'Комплект передан. Это ещё не результат записи на устройстве.'
phase='Ожидание результата'
start=$SECONDS
while (( SECONDS - start < RESULT_WAIT )); do
    ensure_identity "$new_usb" "$GSERIAL" || die 'Приёмник исчез до получения результата. Не повторяйте передачу.'
    if h1=$(getvar "$GSERIAL" spacewar-image-1) && h2=$(getvar "$GSERIAL" spacewar-image-2); then
        [[ $h1 =~ ^[0-9a-f]{32}$ && $h2 =~ ^[0-9a-f]{32}$ && $h1$h2 == "$normal" ]] ||
            die 'Хэш целевого постоянного образа не соответствует подписанному комплекту.'
    else
        "$root/sleep" 5; continue
    fi
    # Read both halves before this request: terminal reply may unbind USB.
    s=$(getvar "$GSERIAL" spacewar-state) || die 'Результат не получен. Повторной отправки не было.'
    case $s in
        verifying) "$root/sleep" 5 ;;
        verified-not-accepted) printf '%s\n' 'Устройство сообщило: образ B записан и проверен. Загрузка Debian не проверялась; устройство не перезагружалось.'; exit 0 ;;
        already-current-no-write) printf '%s\n' 'Устройство сообщило: нужный выпуск уже установлен. Записи не было.'; exit 0 ;;
        refused) die 'Устройство отказалось завершить обновление. Повторной передачи не было.' ;;
        *) die 'Неизвестный результат. Повторной передачи не было.' ;;
    esac
done
die 'Проверенный результат не получен за время ожидания. Нельзя считать обновление завершённым.'

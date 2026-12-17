#!/data/data/com.termux/files/usr/bin/bash
# Source candidate. Production trust is empty intentionally. No CLI/env overrides.
set -Eeuo pipefail
umask 077
export LC_ALL=C LANG=C
unset ANDROID_SERIAL FASTBOOT_SERIAL BASH_ENV ENV GNUPGHOME CDPATH
readonly APPROVED_KIT_PRIMARY=''
readonly APPROVED_CERT_SHA256=''
readonly APPROVED_ABL_PERSISTENCE_SHA256=''
readonly TERMUX_ROOT='/data/data/com.termux/files'
readonly SHELL_WAIT=60
readonly GADGET_WAIT=480
readonly USB_TRANSFER_WAIT=180
readonly RESULT_WAIT=2400
readonly ABL_WAIT=600
readonly MAX_AGE=600
readonly B_BYTES=100663296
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
die() { printf '%s: %s\n' "$phase" "$*" >&2; exit 1; }
[[ $APPROVED_KIT_PRIMARY =~ ^[A-F0-9]{40}$ && $APPROVED_CERT_SHA256 =~ ^[a-f0-9]{64}$ &&
   $APPROVED_KIT_PRIMARY != "$RELEASE_PRIMARY" ]] ||
   die 'Публичный ключ выпуска этого установщика не утверждён. USB-команд не было.'
# Independent of signer/key pinning. This build cannot establish indefinite
# ABL B liveness, so a publisher approving only cryptography cannot arm it.
[[ $APPROVED_ABL_PERSISTENCE_SHA256 =~ ^[a-f0-9]{64}$ &&
   $APPROVED_ABL_PERSISTENCE_SHA256 != 0000000000000000000000000000000000000000000000000000000000000000 ]] ||
   die 'Постоянная загрузка B после записи не подтверждена. USB-команд не было.'
(( EUID != 0 )) || die 'Сценарий предназначен только для Termux без root.'
(( $# == 2 )) || die 'Нужны install, resume, status или rollback и каталог подписанного комплекта.'
readonly action=$1
[[ $action == install || $action == resume || $action == status || $action == rollback ]] || die 'Неизвестный режим.'
readonly root="$TERMUX_ROOT/usr/bin"
readonly base="$TERMUX_ROOT/home"
export PATH="$root"
export HOME="$base"
export TMPDIR="$TERMUX_ROOT/usr/tmp"
# Pin exact installed Termux executable basenames, not shell aliases/PATH picks.
for n in termux-fastboot termux-usb jq gpg gpgv mktemp mkdir rmdir rm flock realpath stat dd sha256sum chmod cmp cat timeout awk sleep openssl od base64 tr sync mv truncate date; do
    [[ -f "$root/$n" && -x "$root/$n" ]] || die "В Termux не найден $n."
    actual=$("$root/realpath" -e -- "$root/$n") || die "Не удалось установить путь $n."
    [[ $actual == "$root/"* && ! -L $actual ]] || die "Исполняемый файл $n не из проверенного префикса."
done
[[ -d "$base" && ! -L "$base" && -O "$base" ]] || die 'Нужен собственный приватный каталог Termux.'
source_dir=$("$root/realpath" -e -- "$2") || die 'Каталог комплекта не найден.'
[[ -d $source_dir && $source_dir != / ]] || die 'Неверный каталог комплекта.'
readonly source_dir
readonly lock="$base/.spacewar-12-abl.running"
readonly ledger="$base/.spacewar-12-abl-v1"
clean() {
    local rc=$?
    trap - EXIT HUP INT TERM
    if [[ -n $work && $work == "$base/.spacewar12."* && -d $work && ! -L $work ]]; then
        "$root/rm" -rf -- "$work" || true
    fi
    exit "$rc"
}
trap clean EXIT
trap 'die "Остановлено. Не повторяйте передачу, пока не выяснено состояние устройства."' HUP INT TERM
# Kernel descriptor lock automatically releases after crashes and SIGKILL.
# Only Termux-private owner files are permitted; retain the inode permanently.
if [[ -e $lock || -L $lock ]]; then
    [[ -f $lock && ! -L $lock && -O $lock && $("$root/stat" -c '%a:%h' -- "$lock") == 600:1 ]] ||
        die 'Непроверенный файл приватной блокировки.'
fi
exec 8>>"$lock"
"$root/flock" -xn 8 || die 'Другой запуск уже держит блокировку.'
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

# Only this script’s final, journaled ABL transaction may flash the literal boot_b.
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
    limited "$SHELL_WAIT" "$root/termux-fastboot" devices -l >"$work/list.out" 2>"$work/list.err" || return 11
    [[ ! -s $work/list.err ]] || return 12
    # The pinned fork exposes /sys USB topology as usb:BUS-PORT[.PORT...].
    # A missing/unusable port is not a stable port; never promote the changing
    # /dev/bus device address to proof of persistent physical topology.
    "$root/awk" -v portfile="$work/stable-port" '
        NF>0 { if (NF<2 || NF>3 || $2!="fastboot" || $1 !~ /^[A-Za-z0-9_.-]+$/ || length($1)>64 || $1 ~ /^-/) bad=1;
               if (NF==3 && ($3 !~ /^usb:[A-Za-z0-9/.:-]*$/ || length($3)>64)) bad=1;
               ++n; serial=$1; port=($3 ~ /^usb:[0-9]+-[0-9]+(\.[0-9]+)*$/ ? $3 : "") }
        END { if (bad || n>1) exit 1; if (n==1) print serial; print port > portfile }
    ' "$work/list.out" || return 12
}
getvar() {
    local selected=$1 k=$2 rc=0
    limited "$SHELL_WAIT" "$root/termux-fastboot" -s "$selected" getvar "$k" >"$work/var.log" 2>&1 || rc=$?
    # Google Fastboot 37.0.3 can print an ordinary remote getvar FAIL
    # and still exit 0. Recognize only the selected requested variable, a
    # known exact "not found" reason and a single unambiguous error. Timeout
    # or any other nonzero status is never the optional-variable fallback.
    if (( rc == 0 || rc == 1 )) && "$root/awk" -v expected="getvar:$k" '
        { sub(/\r$/, ""); sub(/^\(bootloader\)[[:space:]]*/, "") }
        index($0,substr(expected,8) ":")==1 { bad=1 }
        /FAILED \(remote: / {
            if (index($0,expected)==1 &&
                substr($0,length(expected)+1) ~ /^[[:space:]]+FAILED \(remote: / &&
                /\(remote: [^)]*(GetVar Variable Not found|unknown variable|Unknown variable|Variable not found)[^)]*\)$/) ++n
            else bad=1
        }
        END { exit(n!=1 || bad) }' "$work/var.log"; then return 22; fi
    if (( rc != 0 )); then return 11; fi
    "$root/awk" -v p="$k:" '
        { sub(/\r$/, ""); sub(/^\(bootloader\)[[:space:]]*/, "") }
        /FAILED \(remote: |^[[:space:]]*FAILED/ { bad=1 }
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
    [[ -z ${old_port:-} || $(<"$work/stable-port") == "$old_port" ]] || return 1
    [[ $(usb_inventory) == "$wanted_bus" ]]
}
h256() { [[ $1 =~ ^[a-f0-9]{64}$ ]]; }
h128() { [[ $1 =~ ^[a-f0-9]{32}$ ]]; }
serial_ok() { [[ $1 =~ ^[A-Za-z0-9_.-]{1,64}$ && $1 != -* && $1 != "$GSERIAL" ]]; }
path_ok() { [[ $1 =~ ^/dev/bus/usb/[0-9]{3}/[0-9]{3}$ ]]; }
put_hex() {
    local seq=$1 i
    [[ $seq =~ ^[0-9a-f]+$ ]] && (( ${#seq} % 2 == 0 )) || return 1
    for ((i=0;i<${#seq};i+=2)); do printf '%b' "\\x${seq:i:2}"; done
}
hexfile() { "$root/od" -An -v -tx1 -- "$1" | "$root/tr" -d '[:space:]'; }
secure_leaf() {
    local f=$1 lim=$2 z
    [[ -f $f && ! -L $f && -O $f && "$("$root/stat" -c '%a:%h' -- "$f")" == 600:1 ]] || return 1
    z=$("$root/stat" -c %s -- "$f")
    [[ $z =~ ^[0-9]{1,6}$ ]] && (( z > 0 && z <= lim ))
}
durable() {
    local f=$1 name=$2 target="$ledger/$2" tmp
    tmp=$("$root/mktemp" -- "$ledger/.new-XXXXXXXX")
    "$root/dd" if="$f" of="$tmp" bs=65536 iflag=nofollow oflag=nofollow status=none ||
        die 'Не удалось сохранить журнал.'
    "$root/chmod" 0600 -- "$tmp"
    "$root/sync" -- "$tmp" && "$root/mv" -fT -- "$tmp" "$target" && "$root/sync" -- "$ledger" ||
        die "Не удалось надёжно записать $name."
}
canon() {
    "$root/jq" -cS . "$1" >"$work/json-check" 2>/dev/null && "$root/cmp" -s -- "$1" "$work/json-check"
}
now() {
    local t
    t=$("$root/date" +%s) || return 1
    [[ $t =~ ^[0-9]{10}$ ]] || return 1
    printf '%s\n' "$t"
}
readonly transfer_hash=$("$root/jq" -er '.artifacts.transfer.sha256' "$work/$MANIFEST")
readonly normal_bytes=$("$root/jq" -er '.artifacts.normal.size' "$work/$MANIFEST")
readonly manifest_hash=$(digest "$work/$MANIFEST")
# The exact descriptor and normal carrier are independently located inside
# the *already signed* transport, not taken from an unverified USB claim.
headhex=$("$root/od" -An -v -tx1 -N28 -- "$work/transfer-12.bin" | "$root/tr" -d '[:space:]')
[[ $headhex =~ ^535743554d313201[0-9a-f]{40}$ ]] || die 'Неверный формат подписанной передачи.'
capsize=$((16#${headhex:16:8}))
inside_normal=$((16#${headhex:24:8}))
inside_desc=$((16#${headhex:32:8}))
inside_sig=$((16#${headhex:40:8}))
inside_pad=$((16#${headhex:48:8}))
total=$("$root/stat" -c %s -- "$work/transfer-12.bin")
(( capsize==34830552 && inside_normal==normal_bytes && inside_desc>=1 && inside_desc<=8192 &&
   inside_sig>=8 && inside_sig<=32768 && inside_pad<512 &&
   total==28+capsize+inside_normal+inside_desc+inside_sig+inside_pad )) ||
   die 'Подписанная передача не содержит точный комплект.'
"$root/dd" if="$work/transfer-12.bin" of="$work/wire.normal" bs=65536 \
    skip="$((28+capsize))" count="$inside_normal" iflag=skip_bytes,count_bytes,fullblock,nofollow conv=excl status=none ||
    die 'Не удалось сверить постоянный образ в комплекте.'
[[ $(digest "$work/wire.normal") == "$normal" ]] || die 'Разные постоянные образы в подписанных файлах.'
"$root/rm" -- "$work/wire.normal"
"$root/dd" if="$work/transfer-12.bin" of="$work/descriptor" bs=65536 \
    skip="$((28+capsize+inside_normal))" count="$inside_desc" iflag=skip_bytes,count_bytes,fullblock,nofollow conv=excl status=none ||
    die 'Не удалось прочитать подписанный дескриптор.'
readonly descriptor_sha=$(digest "$work/descriptor")
h256 "$descriptor_sha" && h256 "$transfer_hash" && h256 "$manifest_hash" || die 'Не удалось закрепить комплект.'

# Exact full raw bytes, not a sparse update or a prefix-only rollback.
pad_image() {
    local origin=$1 out=$2 len=$3
    [[ "$("$root/stat" -c %s -- "$origin")" == "$len" ]] || die 'Неверный размер исходного образа.'
    "$root/dd" if="$origin" of="$out" bs=65536 iflag=nofollow oflag=nofollow conv=excl status=none &&
    "$root/truncate" -s "$B_BYTES" -- "$out" &&
    "$root/chmod" 0400 -- "$out" || die 'Не удалось построить полный сырой образ B.'
    [[ "$("$root/stat" -c %s -- "$out")" == "$B_BYTES" ]] || die 'Полный размер B не подтверждён.'
}
pad_image "$work/normal-b-v2.img" "$work/normal.full" "$normal_bytes"
readonly normal_medium=$(digest "$work/normal.full")
h256 "$normal_medium" || die 'Невозможно сверить полный постоянный образ.'

journal_state() {
    local st=$1 prev=$2 t=$3
    "$root/jq" -nSc --arg st "$st" --arg mh "$manifest_hash" --arg serial "$serial" --arg initial "$old_usb" \
      --arg port "${old_port:-}" --arg attempted "${attempt_usb:-}" --arg node "${new_usb:-}" --arg nonce "${nonce:-}" --arg epoch "${epoch:-}" --arg key "${session_key:-}" \
      --arg receipt "$prev" --argjson time "$t" \
      '{format:"spacewar-honor-wal-v1",phase:$st,manifest_sha256:$mh,serial:$serial,old_usb:$initial,
        gadget_usb:$node,old_port:$port,attempt_usb:$attempted,nonce:$nonce,epoch:$epoch,session_key:$key,receipt_sha256:$receipt,created:$time}' >"$work/new-state"
    durable "$work/new-state" state.json
}
assert_abl() {
    # Release past USB identifiers first, then revalidate same exact ABL.
    local where=$1 length=$2 v u rc k
    ensure_identity "$where" "$serial" || die 'Личность USB-загрузчика изменилась.'
    require_var product Spacewar
    require_var serialno "$serial"
    require_var is-userspace no
    require_var unlocked yes
    require_var current-slot b
    require_var snapshot-update-status none
    v=$(getvar "$serial" partition-size:boot_b) && v=$(parse_positive "$v") &&
        (( v==B_BYTES )) || die 'Загрузчик не подтвердил точные 96 МиБ boot_b.'
    rc=0; u=$(getvar "$serial" partition-size:userdata) || rc=$?
    case $rc in
        0) u=$(parse_positive "$u") && (( u==0x388d5d3000 )) || die 'Неверный размер userdata.' ;;
        22) : ;; # Checked beforehand by the authenticated on-device stage.
        *) die 'Не удалось прочитать безопасный ответ о userdata.' ;;
    esac
    v=$(getvar "$serial" max-download-size) && v=$(parse_positive "$v") &&
        (( v>=length && v<=0xffffffff )) || die 'Недостаточный предел загрузки для точного файла.'
    if (( length == B_BYTES )); then
        # The pinned Termux Fastboot fork goes directly to the given
        # literal name when has-slot is explicitly unsupported; similarly
        # is-logical only considers a positive yes. This does not substitute
        # for required capacity/serial/size/mode, or for the signed PID1's
        # own GPT lookup of physical boot_b. Never accept transport failure.
        for k in has-slot:boot_b is-logical:boot_b; do
            rc=0; v=$(getvar "$serial" "$k") || rc=$?
            case $rc in
                0) [[ $v == no ]] || die 'Загрузчик вернул неверный тип точного boot_b.' ;;
                22) : ;;
                *) die 'Непроверенный ответ о физическом boot_b.' ;;
            esac
        done
    fi
    ensure_identity "$where" "$serial" || die 'USB-личность изменилась после проверки загрузчика.'
}
assert_b_liveness() {
    # A filesystem generation preference is not an Android slot flag.
    # Never ask either host or Linux to set this bit. Limit the update
    # to a B that ABL already considers bootable and successful. A missing
    # var or remaining retry count is not evidence that B can keep booting.
    local where=$1
    ensure_identity "$where" "$serial" || die 'Личность загрузчика перед проверкой B изменилась.'
    require_var current-slot b
    require_var slot-unbootable:b no
    require_var slot-successful:b yes
    ensure_identity "$where" "$serial" || die 'Личность загрузчика после проверки B изменилась.'
}
load_receipt() {
    local file=$1 sig raw_serial old_number old_hex old_auth
    canon "$file" || die 'Квитанция не является каноническим JSON.'
    "$root/jq" -e 'type=="object" and keys==["payload","signature"] and
      (.payload|type=="object") and (.signature|type=="string" and length==128 and test("^[0-9a-f]{128}$"))' "$file" >/dev/null ||
        die 'Неверный формат подписи квитанции.'
    sig=$("$root/jq" -r .signature "$file")
    "$root/jq" -cS .payload "$file" >"$work/ready.payload"
    { printf '%s\n' 'Debian-Spacewar ABL local transaction ready v1'; "$root/cat" "$work/ready.payload"; } >"$work/ready.signed"

    put_hex "302a300506032b6570032100$session_key" >"$work/staged.ed25519.der" ||
        die 'Неверный ключ сеанса.'
    put_hex "$sig" >"$work/ready.signature" || die 'Неверный код подписи квитанции.'
    limited "$SHELL_WAIT" "$root/openssl" pkeyutl -verify -pubin -keyform DER \
        -inkey "$work/staged.ed25519.der" -rawin -in "$work/ready.signed" -sigfile "$work/ready.signature" \
        >"$work/ed25519.out" 2>&1 || die 'Нет подписи зафиксированного сеанса над квитанцией.'
    printf '%s' "$serial" >"$work/serial.raw"
    raw_serial=$(digest "$work/serial.raw")
    "$root/jq" -e --arg nonce "$nonce" --arg epoch "$epoch" --arg session "$session_key" --arg ser "$raw_serial" \
        --arg auth "$AUTHORITY" --arg abi "$ABI" --arg descriptor "$descriptor_sha" --arg normal "$normal" \
        --arg medium "$normal_medium" --argjson normbytes "$normal_bytes" '
      def hex: type=="string" and length==64 and test("^[0-9a-f]{64}$");
      def uuid: type=="string" and length==36 and test("^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$") and .!="00000000-0000-0000-0000-000000000000";
      keys==["abi","authority","boot_b_partuuid","bootloader_serial_sha256","candidate","descriptor_sha256","disk_receipt_sha256","epoch",
             "ext4_uuid","fallback","format","nonce","normal_bytes","normal_medium_sha256","normal_sha256",
             "old_boot_bytes","old_boot_sha256","old_medium_sha256","session_key","source_authority","source_number","stage","userdata_partuuid"] and
      .format=="spacewar-abl-ready-v1" and .stage=="ready-for-abl-b" and .nonce==$nonce and .epoch==$epoch and .session_key==$session and
      .bootloader_serial_sha256==$ser and .authority==$auth and .abi==$abi and
      .descriptor_sha256==$descriptor and .normal_sha256==$normal and .normal_medium_sha256==$medium and .normal_bytes==$normbytes and
      (.boot_b_partuuid|uuid) and (.userdata_partuuid|uuid) and .boot_b_partuuid!=.userdata_partuuid and
      (.ext4_uuid|uuid) and (.candidate|hex) and (.fallback|hex) and .candidate!=.fallback and
      (.disk_receipt_sha256|hex) and (.old_medium_sha256|hex) and (.old_boot_sha256|hex) and (.source_authority|hex) and .old_boot_bytes==13758464 and
      (.source_number==9 or .source_number==10 or .source_number==11)' "$work/ready.payload" >/dev/null ||
        die 'Квитанция не совпадает с этой сессией, загрузчиком, диском или подписанным выпуском.'
    old_number=$("$root/jq" -r .source_number "$work/ready.payload")
    case $old_number in
        9) old_hex=62107bd42a4b5ba44424d869db31dc48801478b28a21c0b31b0cf8e8d021df15
           old_auth=9270974ec5366946c4836cc5b8f66760c8ea6b71c1ce8fca58a67bf7aeac4dfc ;;
        10) old_hex=6296dcf65266da4c92c515d1e76cf4890355554b7febca6427a286cf8558225a
            old_auth=6f796c17218f8d513e83ee18f3b6625eceebe8aac86924fed98a7a80f85853d6 ;;
        11) old_hex=1ad0c609ed4548949c4a4725c1dab786bed94beaabd8db90012a041e8a4a4765
            old_auth=f450c2483e922b1167c67e62d002b0517ccb9c96a42c9c5229446e06c25adfd1 ;;
    esac
    [[ $("$root/jq" -r '.old_boot_sha256' "$work/ready.payload") == "$old_hex" &&
       $("$root/jq" -r '.source_authority' "$work/ready.payload") == "$old_auth" ]] ||
        die 'Исходный образ не соответствует подписанной истории.'
    safe_copy "rollback-$old_number.img" 13758464 13758464
    [[ $(digest "$work/rollback-$old_number.img") == "$old_hex" ]] ||
        die 'Не совпадает точная копия исходного B.'
    pad_image "$work/rollback-$old_number.img" "$work/rollback.full" 13758464
    old_medium=$(digest "$work/rollback.full")
    [[ $("$root/jq" -r .old_medium_sha256 "$work/ready.payload") == "$old_medium" ]] ||
        die 'Не совпадает полный 96-МиБ исходный B. Восстановление не разрешено.'
}
load_journal() {
    local p="$ledger/state.json"
    secure_leaf "$p" 4096 && canon "$p" ||
        die 'Отсутствует надёжный локальный журнал. Получить разрешение на запись не удалось.'
    "$root/jq" -e --arg m "$manifest_hash" 'keys==["attempt_usb","created","epoch","format","gadget_usb","manifest_sha256","nonce","old_port","old_usb","phase","receipt_sha256","serial","session_key"] and
      .format=="spacewar-honor-wal-v1" and .manifest_sha256==$m and
      (.created|type=="number" and floor==. and .>=1000000000 and .<=9999999999) and
      (.phase=="stage-started" or .phase=="staged" or .phase=="flash-attempted" or .phase=="abl-acknowledged" or
       .phase=="rollback-attempted" or .phase=="rollback-acknowledged")' "$p" >/dev/null || die 'Чужой или повреждённый локальный журнал.'
    jphase=$("$root/jq" -r .phase "$p")
    created=$("$root/jq" -r .created "$p")
    receipt_hash=$("$root/jq" -r .receipt_sha256 "$p")
    serial=$("$root/jq" -r .serial "$p")
    old_usb=$("$root/jq" -r .old_usb "$p")
    old_port=$("$root/jq" -r .old_port "$p")
    [[ -z $old_port || $old_port =~ ^usb:[0-9]+-[0-9]+(\.[0-9]+)*$ ]] || die 'Неверный исходный физический USB-путь.'
    new_usb=$("$root/jq" -r .gadget_usb "$p")
    nonce=$("$root/jq" -r .nonce "$p")
    epoch=$("$root/jq" -r .epoch "$p")
    session_key=$("$root/jq" -r .session_key "$p")
    attempt_usb=$("$root/jq" -r .attempt_usb "$p")
    if [[ $jphase == *attempted || $jphase == abl-acknowledged || $jphase == rollback-acknowledged ]]; then
        path_ok "$attempt_usb" && [[ ${attempt_usb%/*} == "${old_usb%/*}" && $attempt_usb != "$new_usb" ]] ||
            die 'Повреждён USB-адрес зафиксированной попытки.'
    fi
    serial_ok "$serial" && path_ok "$old_usb" || die 'Повреждена личность локального загрузчика.'
    if [[ $jphase != stage-started ]]; then
        path_ok "$new_usb" && [[ ${new_usb%/*} == "${old_usb%/*}" && $new_usb != "$old_usb" ]] &&
        h128 "$nonce" && h128 "$epoch" && h256 "$session_key" && h256 "$receipt_hash" ||
            die 'Повреждена привязка сеанса к USB и квитанции.'
    fi
}
begin_journal() {
    [[ ! -e $ledger && ! -L $ledger ]] ||
        die 'Журнал уже есть. Начинать повторную установку вслепую нельзя.'
    "$root/mkdir" -- "$ledger" && "$root/sync" -- "$base" || die 'Нет надёжного места для журнала.'
    now_t=$(now) || die 'Недоступно корректное время.'
    journal_state stage-started '' "$now_t"
}
load_abl_return() {
    local t=$SECONDS seen serial_now
    phase='Возврат в прежний ABL'
    while (( SECONDS - t < ABL_WAIT )); do
        seen=$(usb_inventory) || die 'USB-устройства неоднозначны. Записи не было.'
        if [[ -z $seen || $seen == "$new_usb" ]]; then "$root/sleep" 2; continue; fi
        [[ ${seen%/*} == "${old_usb%/*}" && $seen != "$old_usb" ]] ||
            die 'Подключение не соответствует исходному кабелю и новому USB-узлу.'
        serial_now=$(list_fastboot) || die 'Неоднозначный список возвращённых устройств.'
        if [[ -z $serial_now ]]; then "$root/sleep" 2; continue; fi
        [[ $serial_now == "$serial" ]] || die 'Не вернулся ровно тот же загрузчик.'
        returned=$seen
        if [[ $action == rollback && $jphase == flash-attempted && $returned == "$attempt_usb" ]]; then
            die 'Неизвестный результат требует нового подключения того же ABL для явного возврата.'
        fi
        assert_abl "$returned" "$B_BYTES"
        return
    done
    die 'Проверенный ABL не появился. Записи не было, квитанция сохранена.'
}
flash_once() {
    local kind=$1 image=$2 before=$3 after=$4 expected=$5 actual actual_t
    actual_t=$(now) || die 'Не удалось проверить время квитанции.'
    if [[ $kind == update ]]; then
        (( actual_t>=created && actual_t-created<=MAX_AGE )) ||
            die 'Сеанс подготовки устарел. Автоматически повторять запись нельзя.'
    fi
    actual=$(digest "$image")
    [[ $actual == "$expected" && $("$root/stat" -c %s -- "$image") == "$B_BYTES" ]] ||
        die 'Файл полной записи изменился.'
    # Recheck just before recording an attempt. A separate recovery is
    # allowed to restore the known previous bytes even if a failed update
    # left B unconfirmed; its operator still must pass every identity gate.
    if [[ $kind == update ]]; then assert_b_liveness "$returned"; fi
    # Last action before a command that might write: mark attempted durably.
    # A kill, timeout, lost cable, nonzero status, incomplete ACK or reboot
    # after this line must never cause another attempt automatically.
    ensure_identity "$returned" "$serial" || die 'Устройство изменилось перед записью.'
    attempt_usb=$returned
    journal_state "$before" "$receipt_hash" "$created"
    ensure_identity "$returned" "$serial" || die 'USB изменился после фиксации попытки. Повтор запрещён.'
    if ! limited "$USB_TRANSFER_WAIT" "$root/termux-fastboot" -s "$serial" -S 0 flash boot_b "$image" >"$work/flash.log" 2>&1; then
        die 'Результат попытки неизвестен. Скрипт не будет повторять запись или перезагружать телефон.'
    fi
    "$root/awk" '
      /^Writing .boot_b.[[:space:]]+OKAY([[:space:]]|$)/ {++written}
      /^FAILED|^fastboot: error:/ {bad=1}
      END {if(written!=1 || bad) exit 1}' "$work/flash.log" ||
        die 'Не получено полное подтверждение записи именно boot_b. Повтор запрещён.'
    journal_state "$after" "$receipt_hash" "$created"
    if [[ $kind == update ]]; then
        phase='Запись подтверждена ABL; проверка флагов B без записи'
        assert_b_liveness "$returned"
        printf '%s\n' 'ABL подтвердил запись boot_b и прежние флаги B. Фактическое содержимое и запуск Debian пока не подтверждены; перезагрузки не было.'
    else
        printf '%s\n' 'ABL подтвердил возврат полного исходного boot_b. Фактическая загрузка ещё не проверена; перезагрузки не было.'
    fi
}

if [[ $action == install ]]; then
    old_usb=$(usb_inventory) || die 'Неоднозначный USB-инвентарь.'
    serial=$(list_fastboot) || die 'Неоднозначный Fastboot.'
    path_ok "$old_usb" && serial_ok "$serial" || die 'Нужен один Spacewar в загрузчике.'
    old_port=$(<"$work/stable-port")
    # Refuse insufficient write capacity before staging any files to userdata.
    needed=$(( temporary > B_BYTES ? temporary : B_BYTES ))
    assert_abl "$old_usb" "$needed"
    assert_b_liveness "$old_usb"
    begin_journal
    phase='Однократная временная загрузка'
    limited "$SHELL_WAIT" "$root/termux-fastboot" -s "$serial" boot "$work/temporary-v2.img" >"$work/boot.log" 2>&1 ||
        die 'Временная загрузка не подтверждена; повтор не выполнялся.'
    start=$SECONDS
    new_usb=''
    while (( SECONDS - start < GADGET_WAIT )); do
        node=$(usb_inventory) || die 'USB приёмника неоднозначен.'
        if [[ -z $node || $node == "$old_usb" ]]; then "$root/sleep" 2; continue; fi
        [[ ${node%/*} == "${old_usb%/*}" ]] || die 'Приёмник появился на другой шине.'
        who=$(list_fastboot) || die 'Fastboot приёмника неоднозначен.'
        if [[ -z $who ]]; then "$root/sleep" 2; continue; fi
        [[ $who == "$GSERIAL" ]] || die 'Новый USB-узел не является ожидаемым приёмником.'
        [[ $(getvar "$GSERIAL" product) == "$GPRODUCT" && $(getvar "$GSERIAL" is-userspace) == yes &&
           $(getvar "$GSERIAL" version) == 0.4 ]] || die 'Временный приёмник не совпадает с подписанным протоколом.'
        ensure_identity "$node" "$GSERIAL" || die 'Изменилась личность приёмника.'
        new_usb=$node; break
    done
    path_ok "$new_usb" || die 'Подписанный приёмник не появился.'
    phase='Привязка сеанса и передача'
    s1=$(getvar "$GSERIAL" spacewar-session-key-1) && s2=$(getvar "$GSERIAL" spacewar-session-key-2) &&
    epoch=$(getvar "$GSERIAL" spacewar-epoch) && h128 "$s1" && h128 "$s2" && h128 "$epoch" ||
        die 'Не получен однозначный ключ нового сеанса.'
    session_key=$s1$s2
    nonce=$("$root/od" -An -v -tx1 -N16 -- /dev/urandom | "$root/tr" -d '[:space:]')
    h128 "$nonce" && [[ $(getvar "$GSERIAL" "spacewar-challenge:$nonce") == "$nonce" ]] ||
        die 'Приёмник не подтвердил новый вызов.'
    ensure_identity "$new_usb" "$GSERIAL" || die 'Сеанс USB сменился.'
    limited "$USB_TRANSFER_WAIT" "$root/termux-fastboot" -s "$GSERIAL" stage "$work/transfer-12.bin" >"$work/transfer.log" 2>&1 ||
        die 'Передача не подтверждена. Никакого повторения.'
    phase='Проверка долговечной квитанции устройства'
    start=$SECONDS; count=''
    while (( SECONDS - start < RESULT_WAIT )); do
        ensure_identity "$new_usb" "$GSERIAL" || die 'Приёмник исчез без квитанции.'
        state=$(getvar "$GSERIAL" spacewar-state) || die 'Приёмник не подтверждает состояние. Записи не было.'
        case "$state" in
            already-current-no-write) printf '%s\n' 'Точный выпуск уже установлен. Записи boot_b не было.'; exit 0 ;;
            refused) die 'Подготовка отклонена, записи boot_b не было.' ;;
            verifying) "$root/sleep" 3; continue ;;
            ready-for-abl-b) ;;
            *) die 'Неизвестный ответ приёмника. Записи не было.' ;;
        esac
        if count=$(getvar "$GSERIAL" spacewar-receipt-count); then
            [[ $count =~ ^[0-9]{2}$ ]] && (( 10#$count > 0 && 10#$count <= 64 )) ||
                die 'Неканоническая длина квитанции.'
            break
        fi
        "$root/sleep" 3
    done
    [[ $count =~ ^[0-9]{2}$ ]] || die 'Подготовка на диске не подтверждена.'
    chunks=''; total_chunks=$((10#$count))
    for ((i=1;i<=total_chunks;i++)); do
        printf -v number '%02d' "$i"
        chunk=$(getvar "$GSERIAL" "spacewar-receipt-$number") || die 'Квитанция получена не полностью.'
        [[ $chunk =~ ^[A-Za-z0-9_-]{1,48}$ ]] && (( i==total_chunks || ${#chunk}==48 )) ||
            die 'Неканоническая часть квитанции.'
        chunks+=$chunk
    done
    ensure_identity "$new_usb" "$GSERIAL" || die 'Квитанция пришла не с прежнего USB.'
    (( ${#chunks}%4 != 1 )) || die 'Неканоническое кодирование квитанции.'
    padded=$chunks; while (( ${#padded}%4 != 0 )); do padded+='='; done
    printf '%s' "$padded" | "$root/tr" '_-' '/+' | "$root/base64" -d >"$work/receipt.json" ||
        die 'Неканоническое кодирование квитанции.'
    [[ $("$root/base64" -w0 -- "$work/receipt.json" | "$root/tr" '/+' '_-' | "$root/tr" -d '=') == "$chunks" ]] ||
        die 'Неканоническое кодирование или второй объект квитанции.'
    load_receipt "$work/receipt.json"
    receipt_hash=$(digest "$work/receipt.json")
    h256 "$receipt_hash" || die 'Не удалось закрепить квитанцию.'
    [[ $(getvar "$GSERIAL" spacewar-state) == ready-for-abl-b ]] ||
        die 'Нет итогового решения подписанного приёмника. Записи не было.'
    created=$(now) || die 'Недоступно корректное время.'
    durable "$work/receipt.json" receipt.json
    journal_state staged "$receipt_hash" "$created"
    # Close only the ready transport; this receipt ACK cannot program, reboot,
    # or imply that boot_b was written. It is not the device transaction.
    [[ $(getvar "$GSERIAL" "spacewar-receipt-ack:$nonce") == received ]] ||
        die 'Квитанция сохранена. Приёмник не подтвердил её получение; записи не было.'
    printf '%s\n' 'Два состояния Debian подготовлены; boot_b ещё не записан. Ожидается возврат того же телефона в ABL.'
else
    [[ -d $ledger && ! -L $ledger && -O $ledger && "$("$root/stat" -c %a -- "$ledger")" == 700 ]] ||
        die 'Отсутствует приватный журнал этой установки.'
    load_journal
    if [[ $action == status ]]; then printf '%s\n' "$jphase"; exit 0; fi
    case "$action:$jphase" in
        resume:staged|rollback:abl-acknowledged|rollback:flash-attempted) : ;;
        *) die "Запись не разрешена при состоянии $jphase. Повторять неизвестный результат нельзя." ;;
    esac
    receipt="$ledger/receipt.json"
    secure_leaf "$receipt" 2048 && [[ $(digest "$receipt") == "$receipt_hash" ]] ||
        die 'Сохранённая квитанция отсутствует или изменилась.'
    load_receipt "$receipt"
fi

load_abl_return
if [[ $action == rollback ]]; then
    flash_once rollback "$work/rollback.full" rollback-attempted rollback-acknowledged "$old_medium"
else
    flash_once update "$work/normal.full" flash-attempted abl-acknowledged "$normal_medium"
fi

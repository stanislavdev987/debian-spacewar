#!/bin/bash
# Test-only fixture. Never use a real Termux prefix or a true USB/Fastboot tool.
set -Eeuo pipefail
umask 077
export LC_ALL=C
(( EUID!=0 && $#==2 )) || exit 90
signer=$(realpath -e "$1"); verifier=$(realpath -e "$2")
[[ -f $signer && -x $signer && -f $verifier && -x $verifier ]] || exit 91
code=$(realpath -e ./install-spacewar12.sh)
d=$(mktemp -d /tmp/spacewar-honor-host-tests.XXXXXXXX)
trap 'rm -rf -- "$d"' EXIT
mkdir -p "$d/signer" "$d/fixture/app/usr/bin" "$d/fixture/app/usr/tmp" "$d/fixture/app/home" "$d/kit"
prefix=$d/fixture/app
tool=$prefix/usr/bin
casefile=$prefix/case
trace=$prefix/trace
progress=$prefix/progress
status=$prefix/status
hfile=$prefix/hash

# $signer is a known local throwaway signer runtime, never a production key.
"$signer" --no-options --homedir "$d/signer" --batch --gen-key <<'KEY' >/dev/null 2>"$d/keylog"
%no-protection
Key-Type: RSA
Key-Length: 2048
Key-Usage: sign
Subkey-Type: RSA
Subkey-Length: 2048
Subkey-Usage: sign
Name-Real: Offline Honor Fixture
Name-Email: fixture@example.invalid
Expire-Date: 1d
%commit
KEY
mapfile -t fingerprints < <("$signer" --no-options --homedir "$d/signer" --with-colons --fingerprint --fingerprint | awk -F: '$1=="fpr"{print $10}')
pin=${fingerprints[0]}; sub=${fingerprints[1]}
[[ $pin =~ ^[A-F0-9]{40}$ && $sub =~ ^[A-F0-9]{40}$ && $sub != "$pin" ]]
"$signer" --no-options --homedir "$d/signer" --batch --armor --export "$pin" >"$d/kit/wrapper-key.asc"
cert=$(sha256sum <"$d/kit/wrapper-key.asc"); cert=${cert%% *}
for n in jq gpg mktemp mkdir rmdir rm realpath stat dd sha256sum chmod cmp timeout awk; do
    actual=$(command -v "$n")
    [[ $actual == /* ]]
    printf '#!/bin/bash\nexec %q "$@"\n' "$actual" >"$tool/$n"
done
printf '#!/bin/bash\nexec %q "$@"\n' "$verifier" >"$tool/gpgv"
printf '#!/bin/bash\nexec /bin/sleep 0.04\n' >"$tool/sleep"
for n in termux-usb termux-fastboot; do
    printf '#!/bin/bash\nset -Eeuo pipefail\ncasefile=%q\ntrace=%q\nprogress=%q\nstatus=%q\nhfile=%q\n' \
        "$casefile" "$trace" "$progress" "$status" "$hfile" >"$tool/$n"
done
cat >>"$tool/termux-usb" <<'END_TOOL'
[[ $* == '-l' ]] || exit 66
printf '%s\n' usb >>"$trace"
mode=$(<"$casefile")
step=$(<"$progress")
case "$mode:$step" in
    two-usb:init) printf '%s\n' '["/dev/bus/usb/001/002","/dev/bus/usb/001/004"]';;
    replacement-bus:booted) printf '%s\n' '["/dev/bus/usb/007/003"]';;
    lost-after-stage:staged) printf '%s\n' '[]';;
    no-fresh-node:booted|*:init) printf '%s\n' '["/dev/bus/usb/001/002"]';;
    *) printf '%s\n' '["/dev/bus/usb/001/003"]';;
esac
END_TOOL
cat >>"$tool/termux-fastboot" <<'END_TOOL'
stage_now=$(<"$progress")
mode=$(<"$casefile")
h=$(<"$hfile")
printf '%s\n' "$*" >>"$trace"
serial=qa-ABL
[[ $stage_now == init || $mode == no-fresh-node ]] || serial=SWCUM12-USB
[[ $mode != stale-serial || $stage_now == init ]] || serial=qa-ABL
if [[ "$*" == devices ]]; then
    printf '%s\tfastboot\n' "$serial"
    [[ $mode != two-fastboot || $stage_now != init ]] || printf '%s\tfastboot\n' 'other-fixture'
    exit 0
fi
[[ $# == 4 && $1 == -s && $2 == "$serial" ]] || exit 87
case $3 in
  boot)
    [[ $stage_now == init && $4 == */.spacewar12.*/temporary-v2.img ]] || exit 86
    [[ $mode != boot-error ]] || exit 2
    printf '%s\n' booted >"$progress"
    printf '%s\n' 'Sending boot OKAY' 'Booting OKAY'
    ;;
  stage)
    [[ $stage_now == booted && $4 == */.spacewar12.*/transfer-12.bin ]] || exit 85
    [[ $mode != transfer-error ]] || exit 3
    printf '%s\n' staged >"$progress"
    printf '%s\n' 'Sending staged data OKAY'
    ;;
  getvar)
    case "$4:$stage_now" in
      product:init) v=Spacewar; [[ $mode != wrong-product ]] || v=Other;;
      is-userspace:init) v=no; [[ $mode != fastbootd ]] || v=yes;;
      unlocked:init) v=yes; [[ $mode != locked ]] || v=no;;
      current-slot:init) v=b
        [[ $mode != wrong-slot ]] || v=a
        [[ $mode != ambiguous-var ]] || printf '%s\n' 'current-slot: a' >&2 ;;
      snapshot-update-status:init) v=none; [[ $mode != snapshots ]] || v=merging;;
      partition-size:boot_b:init) v=0x06000000; [[ $mode != wrong-b-size ]] || v=0x05000000;;
      partition-size:userdata:init) v=0x388D5D3000
         [[ $mode != wrong-data-size ]] || v=0x123
         [[ $mode != failed-data ]] || exit 15
         if [[ $mode == missing-data ]]; then
             printf '%s\n' "getvar:partition-size:userdata FAILED (remote: 'GetVar Variable Not found')" >&2
             exit 1
         fi ;;
      max-download-size:init) v=0x10000000; [[ $mode != too-small ]] || v=0x10;;
      product:booted) v=spacewar-cumulative-receiver; [[ $mode != fake-receiver ]] || v=android-fastbootd;;
      is-userspace:booted) v=yes;;
      version:booted) v=0.4;;
      spacewar-image-1:staged) [[ $mode != missing-hash ]] || exit 15
         v=${h:0:32}; [[ $mode != wrong-hash ]] || v=00000000000000000000000000000000;;
      spacewar-image-2:staged) v=${h:32:32}; [[ $mode != wrong-hash-half2 ]] || v=00000000000000000000000000000000;;
      spacewar-state:staged)
         v=verified-not-accepted
         case $mode in
             already) v=already-current-no-write;;
             device-refused) v=refused;;
             malformed-state) v=untrusted-finish;;
             valid) if [[ ! -s $status ]]; then v=verifying; printf '%s\n' 1 >"$status"; fi;;
         esac;;
      *) exit 13;;
    esac
    printf '%s: %s\n%s\n' "$4" "$v" 'Finished. Total time: 0.012s' >&2
    ;;
  *) exit 84;;
esac
END_TOOL
chmod 0700 "$tool"/*
head -c 20480 /dev/zero >"$d/kit/temporary-v2.img"
head -c 16384 /dev/zero >"$d/kit/normal-b-v2.img"
printf 'n' | dd of="$d/kit/normal-b-v2.img" bs=1 conv=notrunc status=none
truncate -s 34830865 "$d/kit/transfer-12.bin" # >= capsule minimum, 17 mod 512
assert=$(stat -c %s "$d/kit/transfer-12.bin")
((assert%512==17))
hash() { local t; t=$(sha256sum <"$1"); printf '%s' "${t%% *}"; }
printf '%s\n' "$(hash "$d/kit/normal-b-v2.img")" >"$hfile"
build_manifest() {
    jq -ncS --arg signer "$pin" --arg purpose "$1" --arg sh "$(hash "$d/kit/temporary-v2.img")" \
      --arg nh "$(hash "$d/kit/normal-b-v2.img")" --arg th "$(hash "$d/kit/transfer-12.bin")" \
      --argjson len "$assert" '
      {format:"spacewar-cumulative-wrapper-v1",purpose:$purpose,model:"nothing,spacewar",slot:"b",
       release_key:"E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A",kit_signer:$signer,
       abi:"7.2.9-spacewar50091843569",authority:"3ff773cc4c9e3b68c8e8326b114298ac7fd16ff603c0ec5dd187d95b05d4da49",
       official_boot_sha256:"98aa709dc474d98c125c7a9a6633a2b09213cb311aee6d423f28484fa0faa009",
       official_manifest_sha256:"2188d064d41ba50618820f84046a079e3848faf6a767e8d36cb5f10b1ded1889",
       artifacts:{stage:{name:"temporary-v2.img",sha256:$sh,size:20480},
                  normal:{name:"normal-b-v2.img",sha256:$nh,size:16384},
                  transfer:{name:"transfer-12.bin",sha256:$th,size:$len}}}' >"$d/kit/wrapper-manifest.json"
}
sign() {
    "$signer" --no-options --homedir "$d/signer" --batch --yes --digest-algo SHA256 --local-user "${1:-$pin}!" \
        --output "$d/kit/wrapper-manifest.sig" --detach-sign "$d/kit/wrapper-manifest.json"
}
build_manifest production
sign
cp "$d/kit/wrapper-manifest.json" "$d/manifest-original"
# Dedicated temporary code copy: no fixture-specific variables or PIN flags in source.
sed -e "s|^readonly TERMUX_ROOT=.*|readonly TERMUX_ROOT='$prefix'|" \
    -e "s|^readonly APPROVED_KIT_PRIMARY=.*|readonly APPROVED_KIT_PRIMARY='$pin'|" \
    -e "s|^readonly APPROVED_CERT_SHA256=.*|readonly APPROVED_CERT_SHA256='$cert'|" \
    -e 's/^readonly GADGET_WAIT=.*/readonly GADGET_WAIT=2/' \
    -e 's/^readonly RESULT_WAIT=.*/readonly RESULT_WAIT=3/' "$code" >"$d/fixture.sh"
passes=0
count_op() { awk -v op="$1" '$1=="-s"&&$3==op{++n} END{print n+0}' "$trace"; }
one() {
    local mode=$1 good=$2 boot=$3 stage=$4 prog="${5:-$d/fixture.sh}" rc=0
    : >"$trace"; : >"$status"; printf '%s\n' init >"$progress"; printf '%s\n' "$mode" >"$casefile"
    timeout -k 3s 15s /bin/bash "$prog" "$d/kit" >"$d/stdout" 2>"$d/stderr" || rc=$?
    if (( (rc==0)!=good || rc>=124 )) || [[ $(count_op boot) != "$boot" || $(count_op stage) != "$stage" ]]; then
        printf 'FAIL %s rc=%d boot=%s stage=%s\n' "$mode" "$rc" "$(count_op boot)" "$(count_op stage)" >&2
        cat "$d/stdout" "$d/stderr" "$trace" >&2
        exit 1
    fi
    if (( ! good )) && grep -q 'образ B записан и проверен' "$d/stdout"; then exit 93; fi
    if [[ $mode == valid ]]; then
        mapfile -t report < <(awk '$3=="getvar" && $4 ~ /^spacewar-/{print $4}' "$trace")
        [[ ${report[*]} == 'spacewar-image-1 spacewar-image-2 spacewar-state spacewar-image-1 spacewar-image-2 spacewar-state' ]]
    fi
    if [[ $mode == wrong-hash || $mode == wrong-hash-half2 || $mode == missing-hash ]]; then
        ! grep -q 'getvar spacewar-state' "$trace"
        grep -q 'getvar spacewar-image-1' "$trace"
    fi
    if [[ $mode == no-pin || $mode == lab || $mode == bad-signature || $mode == wrong-cert || $mode == symlink-image || $mode == duplicate-json ]]; then
        [[ ! -s "$trace" ]]
    fi
    case $mode in
        wrong-product) grep -q 'getvar product' "$trace";;
        wrong-slot|ambiguous-var) grep -q 'getvar current-slot' "$trace";;
        locked) grep -q 'getvar unlocked' "$trace";;
        fastbootd) grep -q 'getvar is-userspace' "$trace";;
        snapshots) grep -q 'getvar snapshot-update-status' "$trace";;
        wrong-b-size) grep -q 'getvar partition-size:boot_b' "$trace";;
        wrong-data-size|failed-data) grep -q 'getvar partition-size:userdata' "$trace";;
        too-small) grep -q 'getvar max-download-size' "$trace";;
        two-usb) grep -qx usb "$trace";;
        two-fastboot) grep -qx devices "$trace";;
    esac
    ((++passes))
    printf 'PASS %s boot=%s stage=%s\n' "$mode" "$boot" "$stage"
}
one no-pin 0 0 0 "$code"
for n in wrong-product wrong-slot locked fastbootd snapshots wrong-b-size wrong-data-size failed-data too-small ambiguous-var two-usb two-fastboot; do one "$n" 0 0 0; done
for n in boot-error no-fresh-node replacement-bus stale-serial fake-receiver; do one "$n" 0 1 0; done
for n in transfer-error lost-after-stage wrong-hash wrong-hash-half2 missing-hash device-refused malformed-state; do one "$n" 0 1 1; done
for n in valid already missing-data; do one "$n" 1 1 1; done
printf 'x' >>"$d/kit/wrapper-manifest.json"
one bad-signature 0 0 0
cp "$d/manifest-original" "$d/kit/wrapper-manifest.json"
build_manifest lab; sign
one lab 0 0 0
cp "$d/manifest-original" "$d/kit/wrapper-manifest.json"; sign
mv "$d/kit/wrapper-key.asc" "$d/key-real"
printf '%30s\n' "not the approved certificate" >"$d/kit/wrapper-key.asc"
one wrong-cert 0 0 0
mv "$d/key-real" "$d/kit/wrapper-key.asc"
mv "$d/kit/temporary-v2.img" "$d/kit/temp.img"
ln -s temp.img "$d/kit/temporary-v2.img"
one symlink-image 0 0 0
rm "$d/kit/temporary-v2.img"
mv "$d/kit/temp.img" "$d/kit/temporary-v2.img"
sed 's/^{/{"slot":"a",/' "$d/manifest-original" >"$d/kit/wrapper-manifest.json"; sign
one duplicate-json 0 0 0
cp "$d/manifest-original" "$d/kit/wrapper-manifest.json"; sign "$sub"
one signing-subkey 1 1 1
printf 'SPACEWAR_HONOR_SHELL_MOCK_TRANSPORT_TESTS_OK count=%s\n' "$passes"

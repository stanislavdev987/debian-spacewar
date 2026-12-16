#!/bin/bash
# SPDX-License-Identifier: MIT
# Офлайн-тест: распаковать .deb в отдельное дерево, без его postinst и без смены настроек хоста.
set -euo pipefail
export LC_ALL=C
here=$(dirname "$(realpath "$0")")
deb=$(realpath -e -- "${1:?Нужен wireless-regdb из base/packages.sha256}")
key=$(realpath -e -- "${2:?Нужен net/wireless/certs/wens.hex из зафиксированного ядра}")
source=$(realpath -e -- "${3:-$here/../extras/prepare.py}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
read -r hash path < <(grep ' /\?pool/main/w/wireless-regdb/wireless-regdb_.*_all.deb$' "$here/../base/packages.sha256")
[[ "$path" == */"${deb##*/}" ]]
printf '%s  %s\n' "$hash" "$deb" 6485f5ddecbecbf73113dc669fe23da07f1a5ab60fb1ad932b0062f9d7fe8753 "$key" | sha256sum -c -
dpkg-deb -x "$deb" tree
mkdir -p tree/{var/lib/dpkg/alternatives,var/log,etc/alternatives}
ln -s usr/lib tree/lib
ua(){ update-alternatives --root "$PWD/tree" "$@"; }
for pair in 'debian 100' 'upstream 50'; do
    set -- $pair
    ua --install /lib/firmware/regulatory.db regulatory.db /lib/firmware/regulatory.db-"$1" "$2" \
      --slave /lib/firmware/regulatory.db.p7s regulatory.db.p7s /lib/firmware/regulatory.db.p7s-"$1"
done
python3 - "$key" <<'PY'
import sys,pathlib,re
data=pathlib.Path(sys.argv[1]).read_text()
pathlib.Path('wens.der').write_bytes(bytes(int(x,16) for x in re.findall('0x([0-9a-f]{2})',data)))
PY
openssl x509 -inform DER -in wens.der -out wens.pem
verify(){
    local f
    for f in regulatory.db regulatory.db.p7s; do
        [[ $(readlink tree/lib/firmware/"$f") == /etc/alternatives/"$f" ]] || return 1
        [[ $(readlink tree/etc/alternatives/"$f") == /lib/firmware/"$f"-"$1" ]] || return 1
        [[ -s tree/lib/firmware/"$f"-"$1" ]] || return 1
    done
    # Явно заданный сертификат из ядра, а не произвольный сертификат из .p7s.
    openssl cms -verify -nointern -noverify -binary -inform DER -certfile wens.pem -out /dev/null \
      -in "tree/lib/firmware/regulatory.db.p7s-$1" -content "tree/lib/firmware/regulatory.db-$1"
}
if verify debian 2>negative; then echo 'Неожиданно прошла отрицательная проверка' >&2; exit 1; fi
grep -F 'signer certificate not found' negative
grep -Fxq 'update-alternatives --set regulatory.db /lib/firmware/regulatory.db-upstream' "$source"
ua --set regulatory.db /lib/firmware/regulatory.db-upstream
verify upstream
echo 'PASS: совпали обе ссылки и подпись upstream для ключа wens из ядра.'

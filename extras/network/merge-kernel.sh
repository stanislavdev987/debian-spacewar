#!/bin/bash
# SPDX-License-Identifier: MIT
# После базового kernel/configure, внутри исходного дерева.
set -euo pipefail
p=$(dirname "$(realpath "$0")")
test -f .config && test -f scripts/kconfig/merge_config.sh || exit 2
grep -qx 'CONFIG_LOCALVERSION="-spacewar1"' .config || exit 2
fragment=$(mktemp)
trap 'rm -f -- "$fragment"' EXIT
python3 -IB "$p/../ci/public.py" --network-config > "$fragment"
bash scripts/kconfig/merge_config.sh -m .config "$fragment"
make ARCH=arm64 olddefconfig
grep '^CONFIG_' "$fragment" | while read -r line; do
    grep -Fqx "$line" .config || { echo "Не установлен параметр $line" >&2; exit 1; }
done
bash "$p/../../kernel/check-config"

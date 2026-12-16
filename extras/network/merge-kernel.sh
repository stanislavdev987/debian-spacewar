#!/bin/bash
# SPDX-License-Identifier: MIT
# После базового kernel/configure, внутри исходного дерева.
set -euo pipefail
p=$(dirname "$(realpath "$0")")
test -f .config && test -f scripts/kconfig/merge_config.sh || exit 2
grep -qx 'CONFIG_LOCALVERSION="-spacewar1"' .config || exit 2
bash scripts/kconfig/merge_config.sh -m .config "$p/network.config"
make ARCH=arm64 olddefconfig
grep '^CONFIG_' "$p/network.config" | while read -r line; do
    grep -Fqx "$line" .config || { echo "Не установлен параметр $line" >&2; exit 1; }
done
bash "$p/../../kernel/check-config"

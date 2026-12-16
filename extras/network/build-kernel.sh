#!/bin/bash
# SPDX-License-Identifier: MIT
# Тонкая оболочка над неизменённым рецептом v0.1.0.
set -euo pipefail
p=$(dirname "$(realpath "$0")")
staging=$(mktemp -d)
trap 'rm -rf -- "$staging"' EXIT
cp -r "$p/../../kernel" "$staging/kernel"
printf '\nbash %q\n' "$p/merge-kernel.sh" >> "$staging/kernel/configure"
bash "$staging/kernel/build.sh" "${1:?Укажите новый каталог результата}"
bash "$staging/kernel/test.sh" "$1"

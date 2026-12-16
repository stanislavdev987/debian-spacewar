#!/usr/bin/env bash
# Показывает действующие тексты, не записывает согласие.
set -euo pipefail
f=$(mktemp)
trap 'rm -f -- "$f"' EXIT
curl --proto '=https' --proto-redir '=https' -fsSL https://dl.google.com/android/repository/repository2-3.xml -o "$f" ||
curl --proto '=https' --proto-redir '=https' -fsSL https://redirector.gvt1.com/edgedl/android/repository/repository2-3.xml -o "$f"
python3 - "$f" <<'PY'
import sys
import xml.etree.ElementTree as ET
root = ET.parse(sys.argv[1]).getroot()
for license in ('android-sdk-license', 'android-sdk-preview-license'):
    e = root.find('./license[@id="' + license + '"]')
    if e is None or not e.text:
        raise SystemExit('Отсутствует текст лицензии: ' + license)
    print(license, e.text, sep='\n')
PY

#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Replay the QEMU watcher with an initially unavailable Shell bus."""
from pathlib import Path
import subprocess
import tempfile

source = Path(__file__).with_name('watch.sh').read_text()
section = source[source.index('        uuid=spacewar-touch@'):source.index('        # Allow the QMP host')]
mock = r'''
uid_me=1000
sleep() { SECONDS=$((SECONDS + $1)); }
as_uid() {
    [[ $1 == 1000 && $2 == env && $5 == gnome-extensions ]] || exit 91
    shift 5
    echo "$1" >>calls
    if [[ ! -e ready || $1 == info && $mode == missing ]]; then
        : >ready
        echo "Failed to connect to GNOME Shell" >&2
        return 1
    fi
    case "$1" in
      enable) [[ $mode != bad_enable ]] || return 1; echo active >state;;
      disable) echo inactive >state;;
      list) [[ "$2" == "--$(cat state)" ]] && echo "$uuid";;
      info) echo "State: $(tr 'a-z' 'A-Z' <state)";;
      *) exit 92;;
    esac
}
echo inactive >state
'''
for mode in ('slow', 'missing', 'bad_enable'):
    with tempfile.TemporaryDirectory() as work:
        result = subprocess.run(['bash', '-eu', '-c', f'mode={mode}\n{mock}\n{section}'],
                                timeout=12, cwd=work, text=True, capture_output=True)
        passed = result.returncode == 0 and 'SPACEWAR_QA_TOUCH_ENABLE_DISABLE_OK' in result.stdout
        assert passed == (mode == 'slow'), (mode, result.returncode, result.stderr[-250:])
        if passed:
            calls = (Path(work) / 'calls').read_text().splitlines()
            assert calls.count('enable') == calls.count('disable') == 1
print('GDM extension readiness, unavailable bus and failed enable OK')

#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Adapt a temporary copy of the isolated QEMU check. No physical devices."""
import ast
import os
from pathlib import Path
import shutil
import sys

here = Path(__file__).resolve().parent
tmp = Path(sys.argv[1]).resolve()
assert os.environ['GITHUB_ACTIONS'] == 'true' and tmp.is_relative_to(Path(os.environ['RUNNER_TEMP']).resolve())
qa = tmp / 'qa'
shutil.copytree(here.parents[1] / 'ci/gdm-qa', qa)
overlay = qa / 'overlay'
uuid = 'spacewar-greeter@spacewar.local'
for path in ('usr/share/gnome-shell/extensions/' + uuid, 'usr/share/gdm/dconf/99-spacewar-greeter',
             'usr/lib/spacewar/greeter-add-user'):
    source = tmp / 'pkg' / path
    target = overlay / path
    target.parent.mkdir(parents=True, exist_ok=True)
    (shutil.copytree if source.is_dir() else shutil.copy)(source, target)


def edit(file, old, new):
    data = file.read_text()
    assert data.count(old) == 1, (file, old)
    file.write_text(data.replace(old, new))


ext = overlay / 'usr/share/gnome-shell/extensions' / uuid
# The ARM64 VirtIO guest has a single 1280x800 virtual connector. Headless
# Shell tests the A063 resolutions separately. Keep every authentication path.
edit(ext / 'logic.js', "connector.startsWith('DSI-')", "connector.startsWith('Virtual-')")
edit(ext / 'logic.js', 'mode?.[1] !== 1080 || mode[2] !== 2400', '!mode')
edit(ext / 'extension.js', 'this._first = false;\n                    this._destroyId',
     'this._first = false;\n                    exerciseGreeter(this._ui);\n                    this._destroyId')
with (ext / 'extension.js').open('a') as f:
    f.write('\n' + (here / 'guest.js').read_text())
edit(qa / 'start.sh', 'cp "$here/init" rd/init', 'cp -a "$here/overlay" rd/\ncp "$here/init" rd/init')
edit(qa / 'init', 'umask 022', 'umask 022\ncp -a /overlay/usr/. /new/usr/')
edit(qa / 'watch.sh', 'echo "SPACEWAR_QA_GDM_WAYLAND_GREETER seat0"', r'''
echo "SPACEWAR_QA_GDM_WAYLAND_GREETER seat0"
wait_marker() {
    local mark=$1 now
    for now in {1..100}; do
        if journalctl -b --no-pager -o cat "_UID=$uid_gdm" "_COMM=gnome-shell" |
                grep -F "$mark" >/dev/null; then
            echo "$mark"
            return 0
        fi
        sleep 1
    done
    echo "Missing marker" >&2
    return 1
}
wait_marker SPACEWAR_GUEST_AUTOMATIC_SELECTION
wait_marker SPACEWAR_GUEST_CANCEL_PROMPT
wait_marker SPACEWAR_GUEST_RESULT_12
if getent passwd swcancel >/dev/null; then exit 1; fi
echo SPACEWAR_GUEST_CANCELLED_OK
wait_marker SPACEWAR_GUEST_POLKIT_PROMPT
wait_marker SPACEWAR_GUEST_RESULT_0
passwd -S swguest | grep -Eq '^swguest P '
[[ $(id -u swguest) -ge 1000 && " $(id -nG swguest) " != *' sudo '* ]]
wait_marker SPACEWAR_GUEST_PROMPT_RESTORED
''')
drive = qa / 'drive.py'
data = drive.read_text()
start = data.index('            time.sleep(7)')
end = data.index('            prompt = image("password-prompt.ppm")', start)
drive.write_text(data[:start] + '''
            wait("automatic selection", lambda: "SPACEWAR_GUEST_AUTOMATIC_SELECTION" in serial(), 155)
            wait("cancel prompt", lambda: "SPACEWAR_GUEST_CANCEL_PROMPT" in serial(), 135)
            time.sleep(2)
            key("esc")
            wait("administrator cancellation", lambda: "SPACEWAR_GUEST_CANCELLED_OK" in serial(), 135)
            print("SPACEWAR_GUEST_CANCELLED_OK", flush=True)
            wait("admin authorization", lambda: "SPACEWAR_GUEST_POLKIT_PROMPT" in serial(), 135)
            print("SPACEWAR_GUEST_POLKIT_PROMPT", flush=True)
            time.sleep(3)
            greeter = image("admin-prompt.ppm")
            for ch in pw:
                key(ch)
            key("ret")
            wait("standard account", lambda: "SPACEWAR_GUEST_RESULT_0" in serial(), 135)
            wait("original prompt", lambda: "SPACEWAR_GUEST_PROMPT_RESTORED" in serial(), 135)
            print("SPACEWAR_GUEST_CREATE_USER_OK", flush=True)
            time.sleep(3)
''' + data[end:])
ast.parse(drive.read_text())
print('Ready to check the packaged login in a private QEMU overlay')

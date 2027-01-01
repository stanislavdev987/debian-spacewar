#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import time

pw = Path("pw").read_text().strip()
assert pw.isascii() and pw.isdecimal() and len(pw) == 10
proc = subprocess.Popen([
    "qemu-system-aarch64", "-nodefaults", "-nic", "none", "-display", "none",
    "-monitor", "none", "-serial", "file:serial", "-no-reboot",
    "-vnc", "unix:vnc.sock",
    "-qmp", "unix:qmp,server=on,wait=off",
    "-machine", "virt,gic-version=3", "-accel", "tcg,thread=multi",
    "-cpu", "cortex-a72", "-m", "4096", "-smp", "4",
    "-kernel", sys.argv[1], "-initrd", "initrd.gz",
    "-drive", "file=cow.qcow2,if=none,id=guest,format=qcow2",
    "-device", "virtio-blk-device,drive=guest",
    "-device", "virtio-rng-device", "-device", "virtio-gpu-pci",
    "-device", "virtio-keyboard-pci", "-device", "virtio-tablet-pci",
    "-append", "console=tty1 console=ttyAMA0 rdinit=/init panic=4 systemd.show_status=no spacewar.qemu-gdm-qa=1",
])
def serial():
    p = Path("serial")
    return p.read_text(errors="replace") if p.exists() else ""
def wait(label, predicate, seconds):
    deadline = time.monotonic() + seconds
    while not predicate():
        if proc.poll() is not None or time.monotonic() > deadline:
            raise RuntimeError(label)
        time.sleep(1)
def connect():
    try:
        peer.connect("qmp")
    except OSError:
        return False
    return True
def call(name, args=None):
    request = {"execute": name, "id": "response"}
    if args is not None:
        request["arguments"] = args
    qmp.write(json.dumps(request).encode()+b"\n")
    while True:
        line = qmp.readline()
        if not line:
            raise RuntimeError("QMP disconnected")
        response = json.loads(line)
        if response.get("id") == "response":
            if "error" in response:
                raise RuntimeError(name)
            return response["return"]
def key(*keys):
    call("send-key", {"keys":[{"type":"qcode","data":code} for code in keys],"hold-time":220})
    time.sleep(1.1)
def image(name):
    call("screendump", {"filename":name})
    contents = Path(name).read_bytes()
    assert contents.startswith(b"P6") and len(contents) > 150_000, "No guest display surface"
    pixels = contents.split(b"\n", 3)[3]
    sample = pixels[:len(pixels) - len(pixels) % 3:3]
    step = max(1, len(sample)//65536)
    summary = (len(set(sample[::step])), hashlib.sha256(contents).digest())
    print(f"SPACEWAR_QA_FRAME {name} distinct_red_levels={summary[0]}", flush=True)
    return summary
try:
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(20)
        wait("QMP listener", connect, 30)
        with peer.makefile("rwb", buffering=0) as qmp:
            assert "QMP" in json.loads(qmp.readline())
            call("qmp_capabilities")
            wait("GDM Wayland greeter",lambda: "SPACEWAR_QA_GDM_WAYLAND_GREETER" in serial(),240)
            assert "SPACEWAR_QA_GDM_PROFILE_STOCK" in serial()
            assert "SPACEWAR_QA_ENROLLED_HASH_EXACT" in serial()
            print("SPACEWAR_QA_GDM_WAYLAND_GREETER AND STOCK_PROFILE AND EXACT_ENROLLMENT", flush=True)
            time.sleep(7)
            greeter = image("greeter.ppm")
            # GNOME AuthPrompt selects the sole account via Enter when initial focus
            # is not on the password field. A failed marker is reported, never faked.
            key("ret")
            time.sleep(14)
            prompt = image("password-prompt.ppm")
            assert prompt[1] != greeter[1] and prompt[0] >= 3, "The greeter did not visibly enter its password prompt"
            key("ctrl", "a")
            key("backspace")
            for ch in pw:
                key(ch)
            filled = image("password-filled.ppm")
            assert filled[1] != prompt[1], "No visible response to the queued password"
            key("ret")
            wait("authenticated GNOME Wayland",lambda: "SPACEWAR_QA_GNOME_WAYLAND_CLIENT_OK" in serial(),260)
            assert "SPACEWAR_QA_GDM_PAM_LOGIN_OK" in serial()
            assert "SPACEWAR_QA_BASELINE_STAGE_OK" in serial()
            assert "SPACEWAR_QA_GNOME_NATIVE_DEFAULTS_OK" in serial()
            assert "SPACEWAR_QA_PACKAGEKIT_GNOME_SOFTWARE_OK" in serial()
            # The login marker is emitted before extension probing. Wait for the
            # independent touch-extension result with a bounded timeout.
            wait("GNOME Shell extension service",
                 lambda: "SPACEWAR_QA_SHELL_EXTENSIONS_READY" in serial(), 95)
            wait("Spacewar Touch extension enable/disable",
                 lambda: "SPACEWAR_QA_TOUCH_ENABLE_DISABLE_OK" in serial(), 70)
            print("SPACEWAR_QA_GNOME_PAM_AND_WAYLAND_OK", flush=True)
            for retry in range(8):
                rendered = image("session.ppm")
                if rendered[1] != greeter[1] and rendered[0] >= 3:
                    break
                time.sleep(2)
            else:
                raise RuntimeError("User framebuffer not visibly painted")
            print("SPACEWAR_QA_GNOME_AUTH_SESSION_AND_DISPLAY_OK", flush=True)
    assert proc.wait(timeout=85) == 0
except BaseException:
    # Only disposable output, omit the temporary password even if its raw bytes
    # appeared in a broken greeter. Never upload the guest disk or screenshots.
    print(serial()[-18000:].replace(pw, "[redacted]"), file=sys.stderr)
    raise
finally:
    if proc.poll() is None:
        proc.kill()
        proc.wait()

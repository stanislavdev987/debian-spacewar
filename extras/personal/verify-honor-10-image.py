#!/usr/bin/env python3
"""Read/write only private regular test images, never device nodes."""
import errno
import hashlib
import os
from pathlib import Path
import pty
import re
import runpy
import secrets
import struct
import subprocess as sp
import sys
import termios
import time

HERE = Path.cwd()
assert HERE.is_relative_to(Path.home()) and os.getuid() != 0 and not any(
    x in os.environ for x in ("GH_TOKEN", "GITHUB_TOKEN", "CI", "GITHUB_ACTIONS"))
assert os.uname().machine == "aarch64" and "1.47.4" in sp.run(
    ["debugfs", "-V"], check=True, capture_output=True, text=True).stderr
src = HERE / "debian-spacewar"
p = src / "extras/personal/prepare.py"
api = runpy.run_path(str(p))
paths = api["part_inputs"](HERE / "release", HERE / "parts.sha256")
want = api["read_hashes"](HERE / "release/SHA256SUMS.raw")["rootfs.img"]
home, env, is_termux = api["host"](HERE, ("debugfs", "e2fsck", "openssl", "zstd"))
assert home == HERE and is_termux, "Termux native-path branch not exercised"
core = api["load_upstream"](env)
ABI = "7.2.9-spacewar49972059687"
dirs = ["/usr/lib", "/usr/lib/firmware", "/usr/lib/firmware/updates", "/root"]
pristine = HERE / "pristine.img"
# Original RAW digest is verified by the normal unpack entry; compare metadata,
# not the renderer text or timestamps that can legitimately change.
api["unpack"](paths, pristine, want, env)
assert pristine.stat().st_size == 8 * 2**30 and not pristine.is_symlink()
before = core["stat_paths"](HERE, pristine, dirs)
assert before["/usr/lib/firmware"][1] == "directory"
assert core["stat_paths"](HERE, pristine, ("/root/spacewar-login.hash",))[
    "/root/spacewar-login.hash"] is None
pristine.unlink()
print(f"VERIFIED_UNTOUCHED_RAW {want} (8 GiB); existing firmware dir found", flush=True)

args = [sys.executable, "-IB", str(p), "make", "--parts", "release",
        "--parts-manifest", "parts.sha256", "--raw-manifest", "release/SHA256SUMS.raw",
        "--owner", "owner", "--debs", "debs", "--grow", "--out", "private"]
secret = secrets.token_hex(32).encode()
pid, tty = pty.fork()
if pid == 0:
    os.execve(args[0], args, env)
ack = 0
prompts = ("Новый пароль spacewar".encode(), "Повторите пароль".encode())
buf = b""
try:
    while True:
        try:
            data = os.read(tty, 4096)
        except OSError as e:
            if e.errno == errno.EIO:
                break
            raise
        if not data:
            break
        buf += data
        if ack < len(prompts) and prompts[ack] in buf:
            end = time.monotonic() + 2
            while termios.tcgetattr(tty)[3] & termios.ECHO and time.monotonic() < end:
                time.sleep(.01)
            assert not termios.tcgetattr(tty)[3] & termios.ECHO
            os.write(tty, secret + b"\n")
            ack += 1
        assert len(buf) <= 1_000_000
finally:
    os.close(tty)
    _, status = os.waitpid(pid, 0)
assert secret not in buf, "interactive program echoed test input"
if status:
    sys.stderr.buffer.write(buf.replace(secret, b"[redacted]"))
assert os.waitstatus_to_exitcode(status) == 0 and ack == 2
m = re.search(r"Проверено и добавлено (\d+) файлов", buf.decode())
assert m and int(m[1]) >= 100
print(f"TERMUX_PATH_BRANCH_MAKE_OK firmware_and_notices={m[1]} PTY_no_echo=2", flush=True)
root = HERE / "private/rootfs.img"
manifest = root.parent / "SHA256SUMS.private"
assert api["digest"](root) == api["read_hashes"](manifest)["rootfs.img"] != want
assert root.stat().st_mode & 0o777 == 0o600 and root.parent.stat().st_mode & 0o777 == 0o700 and root.stat().st_size == 8 * 2**30
after = core["stat_paths"](HERE, root, dirs)
for d in dirs:
    if before[d]:
        assert before[d][:5] == after[d][:5], d
    else:
        assert after[d][1:5] == ("directory", "0755", "0", "0"), d
def fs(op, path):
    return sp.run(["debugfs", "-R", op + " " + path, str(root)], check=True,
                  capture_output=True).stdout
boot = Path("release/boot.img").read_bytes()
assert boot[:8] == b"ANDROID!" and struct.unpack_from("<II", boot, 36) == (4096, 2)
assert b"spacewar.mode=internal" in boot[64:576] and ABI.encode() in boot[64:576]
assert fs("cat", f"/usr/lib/spacewar/boot/{ABI}/boot.img") == boot
assert fs("cat", "/etc/apt/keyrings/spacewar.asc") == (src / "packaging/apt/archive-key.asc").read_bytes()
assert fs("cat", "/usr/lib/spacewar/apt-guard") == (src / "packaging/apt/apt-guard").read_bytes()
assert b"By-Hash: force" in fs("cat", "/etc/apt/sources.list.d/spacewar.sources")
paths = (
    "/root/spacewar-login.hash", "/etc/spacewar-grow-userdata",
    "/usr/lib/firmware/qcom/sm7325/nothing/spacewar/focaltech_ts_novatek.bin",
    "/usr/lib/firmware/qcom/sm7325/nothing/spacewar/adsp.mbn",
    "/usr/share/doc/spacewar-firmware-local/SHA256SUMS", "/usr/lib/systemd/systemd",
    f"/usr/lib/modules/{ABI}/modules.dep")
rows = core["stat_paths"](HERE, root, paths)
assert all(row and row[1] == "regular" and row[3:5] == ("0", "0") for row in rows.values())
assert rows[paths[0]][2] == "0600" and fs("cat", paths[1]) == b""
assert len(fs("cat", paths[2])) == 119284 and len(fs("cat", paths[3])) == 18913104
assert len(fs("cat", paths[4]).splitlines()) == int(m[1]) - 1
# An existing destination is rejected before unpack/mutate. The original compressed
# inputs are also hashed again by the runner's shell after these checks.
same = sp.run(args, check=False, capture_output=True, env=env, timeout=15)
assert same.returncode == 2 and "--out должен быть новым".encode() in same.stderr
assert api["digest"](root) == api["read_hashes"](manifest)["rootfs.img"]
print("SPACEWAR_10_REPLAY_REFUSED existing_output unchanged; firmware dirs preserved; boot=original; APT=original; owners modes label growth valid")

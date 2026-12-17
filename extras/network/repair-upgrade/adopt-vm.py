#!/usr/bin/python3 -I
# SPDX-License-Identifier: MIT
"""QA only: exercise installed manager and a separate seeded virtio block."""
from contextlib import contextmanager
from hashlib import sha256
import fcntl
import os
from pathlib import Path
import re
import runpy
import stat
import struct
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

LIMIT = 96 << 20
OLD = "7.2.9-spacewar49972059687"
OLD_BOOT = "6296dcf65266da4c92c515d1e76cf4890355554b7febca6427a286cf8558225a"
FIXED = "bf1043479253d3b499517ff4c7dd7c9eafdec2f6bebb25107c4a4751891e8dc9"
PROD = "E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A"
SYS_BLOCK = Path("/sys/class/block")
SEED_SERIAL = "SPACEWARQA10B"
STATE = Path("/var/lib/spacewar-boot")

def require(value, text):
    if not value:
        raise RuntimeError(text)

def output(*args):
    return subprocess.check_output(args, text=True).strip()

def is_disposable():
    props = Path("/proc/device-tree/compatible").read_bytes().split(b"\0")
    require(os.geteuid() == 0 and os.uname().machine == "aarch64"
            and b"linux,dummy-virt" in props and b"nothing,spacewar" not in props
            and Path("/run/spacewar-disposable-vm").is_file()
            and output("/usr/bin/systemd-detect-virt") in ("qemu", "kvm")
            and not any(Path("/dev/disk/by-partlabel").glob("boot_*")),
            "This fixture cannot run on a real device")

def fixture_pair():
    matches = [p.parent for p in SYS_BLOCK.glob("vd*/serial")
               if p.read_text(encoding="ascii").rstrip("\n") == SEED_SERIAL]
    require(len(matches) == 1, "Expected exactly one labeled seed virtio disk")
    sysdev, = matches
    target = Path("/dev") / sysdev.name
    st = target.lstat()
    require(stat.S_ISBLK(st.st_mode) and st.st_rdev != Path("/").stat().st_dev
            and target.resolve() == target
            and (sysdev/"size").read_text(encoding="ascii").strip() == str(LIMIT // 512)
            and (sysdev/"dev").read_text(encoding="ascii").strip()
                == f"{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}",
            "Refusing any device other than the labeled separate 96 MiB virtio disk")
    return str(target), st.st_rdev

@contextmanager
def seed_handle(writing=False):
    name, devt = fixture_pair()
    with os.fdopen(os.open(name, os.O_NOFOLLOW | os.O_CLOEXEC | os.O_EXCL |
                           (os.O_RDWR if writing else os.O_RDONLY)), "r+b" if writing else "rb") as f:
        require(os.fstat(f.fileno()).st_rdev == devt, "Fixture disk identity changed")
        size, = struct.unpack("=Q", fcntl.ioctl(f.fileno(), 0x80081272, bytes(8)))
        require(size == LIMIT, "Fixture must be exactly 96 MiB")
        yield f

def content():
    with seed_handle() as f:
        return f.read()

def seed_repair(blob):
    with seed_handle(True) as f:
        require(not any(f.read()), "Expected fresh zeroed fixture only")
        f.seek(0)
        require(f.write(blob) == len(blob), "Short seed write")
        f.flush()
        os.fsync(f.fileno())
    require(content() == blob.ljust(LIMIT, b"\0"), "Exact repair seed readback")

def tail(test):
    with seed_handle(True) as f:
        f.seek(LIMIT - 4096)
        require(f.write(bytes(4032) + test + bytes(64-len(test))) == 4096, "Short fixture tail write")
        f.flush()
        os.fsync(f.fileno())

def main():
    is_disposable()
    require(len(sys.argv) == 2 and Path(sys.argv[1]).resolve() == Path("/root/rc-fixture"),
            "Expected packaged temporary QA inputs")
    fixture = Path("/root/rc-fixture")
    abi = (fixture/"new-abi").read_text().strip()
    primary = (fixture/"proofs/test/fingerprint").read_text().strip()
    require(re.fullmatch(r"7[.]2[.]9-spacewar[1-9][0-9]{10,}", abi) and abi != OLD,
            "Fresh combined build ABI required")
    require(re.fullmatch(r"[0-9A-F]{40}", primary) and primary != PROD,
            "Only the generated test signer is allowed")

    bundled = Path(f"/usr/lib/spacewar/boot/{OLD}/boot.img").read_bytes()
    require(sha256(bundled).hexdigest() == OLD_BOOT, "Not the signed historical #10 boot image")
    tools = fixture/"repair-source"
    api = runpy.run_path(str(tools/"pack.py"))
    dt_api = runpy.run_path(str(tools/"spacewar-dtb-production.py"))
    _, _, _, old_dtb = api["split_boot"](bundled)
    dtb = dt_api["patch_dtb"](old_dtb)
    repair, receipt = api["build"](bundled, dtb, runtime=tools)
    require(len(repair) == 13766656 and sha256(repair).hexdigest() == FIXED
            and receipt["boot_repair"] == FIXED and receipt["boot_original"] == OLD_BOOT,
            "The guest did not reproduce the exact delivered repair")
    expected = repair.ljust(LIMIT, b"\0")
    seed_repair(repair)

    manager = Path("/usr/sbin/spacewar-boot")
    v = runpy.run_path(str(manager))["adopt_repair"].__globals__
    require(v["ARCHIVE_PRIMARY"] == PROD and v["REPAIR"]["boot"] == FIXED,
            "Installed manager changed its production pin/repair SHA")
    try:
        v["repair_authority"]()
    except ValueError as e:
        require("Другая цифровая подпись APT" in str(e),
                "Expected test-key-specific refusal before fixture injection: "+str(e))
    else:
        raise RuntimeError("Unmodified production trust policy admitted throwaway key")
    require(not STATE.exists(), "Production test-key refusal changed the journal")

    live = SimpleNamespace(release=OLD, machine="aarch64")
    power_uses = []
    def fixture_power():
        power_uses.append(fixture_pair())
    def confirm(prompt):
        m = re.fullmatch(r"Введите ((?:adopt-repair|activate|rollback|accept) B .+): ", prompt)
        require(m, "Unexpected confirmation text")
        return m[1]

    # Only missing physical A063 identities and the intentionally separate
    # test trust anchor are injected. Actual manager's block(), partition span,
    # checksums, APT verification, cache/state/fsync and rollback code run.
    with patch.dict(v, ARCHIVE_PRIMARY=primary, live=fixture_pair,
                    boot_device=fixture_pair, power=fixture_power), \
         patch.object(os, "uname", return_value=live), patch("builtins.input", confirm):
        require(v["repair_authority"]() == v["repair_id"](), "Test-signed exact manager/descriptor rejected")
        tail(b"AVBf")
        dirty = content()
        require(dirty != expected, "The dirty tail fixture was not seeded")
        try:
            v["adopt_repair"]()
        except ValueError as e:
            require("Неизвестные байты после образа" in str(e), "Wrong dirty-tail rejection: "+str(e))
        else:
            raise RuntimeError("The manager incorrectly adopted a dirty AVB tail")
        require(not STATE.exists() and content() == dirty,
                "Dirty tail rejection changed state or bytes")
        # Only this QA fixture writes at the tail to restore the known seed.
        tail(b"")
        require(content() == expected, "QA-controlled clean repair fixture altered")
        with patch.dict(v, write_medium=lambda *_: (_ for _ in ()).throw(
                RuntimeError("adoption called a write function"))):
            v["adopt_repair"]()
            w = v["read_state"](STATE)
            require(w == {"good": v["repair_id"](), "previous": None, "pending": None}
                    and content() == expected and not power_uses, "Adoption must be read-only on boot_b")
            require((STATE/v["REPAIR_CACHE"]).read_bytes() == repair, "Missing exact repair rollback cache")
            v["adopt_repair"]()
        print("SPACEWAR_QA_REAL_BLOCK_READONLY_ADOPT_OK", flush=True)
        candidate = v["authenticated"](abi)
        require(candidate["abi"] == abi and candidate["boot"] != FIXED,
                "Signed test candidate does not name the new actual ABI/boot")
        v["execute"]("activate")
        active = v["read_state"](STATE)
        require(active["good"] == v["repair_id"]() and active["pending"] == candidate,
                "Activation did not retain exact repair as known good")
        new_blob = Path(f"/usr/lib/spacewar/boot/{abi}/boot.img").read_bytes()
        require(sha256(new_blob).hexdigest() == candidate["boot"]
                and content() == new_blob.ljust(LIMIT,b"\0"), "Actual installed next boot did not round-trip")
        # No physical/virtual new board kernel is being booted here. Changing
        # this fixture witness models the next rt ABI seen after an operator boot.
        live.release = abi
        v["execute"]("accept")
        accepted = v["read_state"](STATE)
        require(accepted["good"] == candidate and accepted["previous"] == v["repair_id"]()
                and accepted["pending"] is None, "Known-good repaired rollback lost")
        v["execute"]("rollback")
        require(content() == expected and v["read_state"](STATE)["pending"] == v["repair_id"](),
                "Rollback did not restore the exact repair bytes")
        live.release = OLD
        v["execute"]("accept")
        require(v["read_state"](STATE)["good"] == v["repair_id"]() and len(power_uses) == 4
                and content() == expected, "Rollback acceptance or protected-write gate failed")
        print("SPACEWAR_QA_REAL_BLOCK_ROLLBACK_OK", flush=True)
    print("QA: seeded virtio only; simulated slot/power/ABI, test signer; no A063 attestation", flush=True)

if __name__ == "__main__":
    main()

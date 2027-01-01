#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline publisher. All external downloads happen before the signing step."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import time

from archive import build, digest, sign, verify, require, DIST, POOL

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def current_files():
    spec = importlib.util.spec_from_file_location("release_rules", REPO / "extras/ci/public.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    expected = set(module.expected("full"))
    require("spacewar-boot-manager" in {p.split("_")[0] for p in expected},
            "refuse pre-updater or non-full profile")
    return expected


def validate_input(src, expected):
    kernel, = re.findall(r"^KERNEL_ID=([0-9a-f]{40})$", (REPO / "kernel/source.lock").read_text(), re.M)
    checksums = (REPO / "boot/busybox-sources.sha256").read_text()
    require((src / "busybox-sources.sha256").read_text() == checksums, "untrusted source manifest")
    extras = {"busybox-sources.sha256", "port.tar.gz", f"linux-{kernel}.tar.gz"}
    camera, = [name for name in expected if name.startswith("spacewar-camera_")]
    source = camera.removesuffix("_arm64.deb") + ".orig.tar.gz"
    extras.add(source)
    for row in checksums.splitlines():
        sha, name = row.split()
        require(digest(src / name) == sha, "wrong busybox/glibc source")
        extras.add(name)
    required = expected | extras
    require({x.name for x in src.iterdir()} == required | {"SHA256SUMS"},
            "not an exact Spacewar full-profile APT input")
    listed = {}
    for row in (src / "SHA256SUMS").read_text().splitlines():
        sha, name = row.split()
        require(name not in listed, "duplicate hash")
        listed[name] = sha
    for name in required:
        path = src / name
        require(path.is_file() and not path.is_symlink() and listed[name] == digest(path),
                "wrong hash: " + name)
    bound = subprocess.check_output(["dpkg-deb", "-f", src / camera,
                                     "X-Spacewar-Camera-Source-SHA256"], text=True).strip()
    require(bound == listed[source], "camera source mismatch")
    return extras


def load_state(last, prev, key, expected_generation, *, executable="gpg"):
    tar = last / "apt-state.tar"
    verify(key, last / "apt-state.tar.asc", tar, executable=executable)
    prev.mkdir()
    with tarfile.open(tar, "r:") as a:
        seen = set()
        for item in a:
            path = Path(item.name)
            require(item.isfile() and path.parts and not path.is_absolute() and
                    ".." not in path.parts and path not in seen, "unsafe archive entry")
            seen.add(path)
            dest = prev / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            with a.extractfile(item) as data, dest.open("xb") as out:
                shutil.copyfileobj(data, out)
    info = json.loads((prev / "history.json").read_text())
    require(info["generation"] == expected_generation, "wrong previous generation")
    verify(key, prev / DIST / "InRelease", executable=executable)
    verify(key, prev / DIST / "Release.gpg", prev / DIST / "Release", executable=executable)
    return info


def make_state(site, assets, key, ts, *, executable="gpg"):
    target = assets / "apt-state.tar"
    with tarfile.open(target, "x:") as out:
        for path in sorted(site.rglob("*")):
            if not path.is_file():
                continue
            require(not path.is_symlink(), "unexpected symlink")
            info = tarfile.TarInfo(str(path.relative_to(site)))
            info.size = path.stat().st_size
            info.mtime = ts
            with path.open("rb") as stream:
                out.addfile(info, stream)
    sign(key, target, assets / "apt-state.tar.asc", executable=executable)
    verify(key, assets / "apt-state.tar.asc", target, executable=executable)
    sums = assets / "SHA256SUMS"
    sums.write_text("".join(f"{digest(p)}  {p.name}\n" for p in sorted(assets.iterdir())))
    sign(key, sums, assets / "SHA256SUMS.asc", executable=executable)
    verify(key, assets / "SHA256SUMS.asc", sums, executable=executable)


def publish(args):
    key = (HERE / "archive-key.fingerprint").read_text().strip()
    require(re.fullmatch(r"[0-9A-F]{40}", key) and os.environ["APT_PRIMARY_FINGERPRINT"] == key,
            "unapproved key")
    check = subprocess.check_output(["gpg", "--no-options", "--batch", "--with-colons",
                                     "--list-secret-keys"], stderr=subprocess.PIPE).decode()
    private = [row.split(":") for row in check.splitlines() if row.startswith(("sec:", "ssb:"))]
    require(len(private) == 2 and private[0][0] == "sec" and private[0][14] == "#"
            and private[1][6].isdigit() and int(private[1][6]) > time.time() + 21 * 86400
            and private[1][0] == "ssb" and private[1][14] == "+" and "s" in private[1][11]
            and next(x.split(":")[9] for x in check.splitlines() if x.startswith("fpr:")) == key,
            "expected one signing subkey, never the primary private key")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        old = None
        if args.previous:
            old = base / "previous"
            state = load_state(args.last, old, key, args.previous)
        ts = int(time.time())
        args.assets.mkdir()
        expected = current_files()
        if args.operation == "refresh":
            require(old is not None, "no signed history to renew")
            src = base / "renew"
            src.mkdir()
            for name in state["kept"][0]:
                shutil.copyfile(old / POOL / name, src / name)
            # A failed newer build must not prevent renewal of the last authenticated set.
            # build() still checks the exact historical hashes and package policy.
            expected = set(state["kept"][0])
        else:
            src = args.input
            sources = validate_input(src, expected)
            for name in sorted(expected | sources):
                shutil.copyfile(src / name, args.assets / name)
        build(src, args.site, key, args.generation, old, epoch=ts)
        shutil.copyfile(HERE / "archive-key.asc", args.assets / "archive-key.asc")
        make_state(args.site, args.assets, key, ts)
        # Verify the exact signed snapshot that the next build will consume.
        load_state(args.assets, base / "verified", key, args.generation)
        for item in (args.assets / "SHA256SUMS").read_text().splitlines():
            sha, name = item.split()
            require(digest(args.assets / name) == sha, "bad emitted release")
        print(f"SPACEWAR_APT_SIGNED generation={args.generation}, packages={len(expected)}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("operation", choices=("publish", "refresh"))
    cli.add_argument("--previous", required=True, type=int)
    cli.add_argument("--generation", required=True, type=int)
    cli.add_argument("--input", type=Path, default=Path("input-debs"))
    cli.add_argument("--last", type=Path, default=Path("last"))
    cli.add_argument("--site", type=Path, default=Path("site/apt"))
    cli.add_argument("--assets", type=Path, default=Path("assets"))
    publish(cli.parse_args())

#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build a NEW immutable Spacewar APT tree; no remote access or device writes."""
import email.utils as mail
import hashlib
import io
import json
import lzma
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import time

SUITE = "trixie-spacewar"
DIST = Path("dists") / SUITE
INDEX = Path("main/binary-arm64")
POOL = Path("pool/main")
TTL = 21 * 86400
PKG = r"(?:spacewar-(?:system|hardware|desktop|workstation|camera|boot-manager|bootctrl|initramfs)|linux-(?:image|dtb)-spacewar|(?:spacewar-(?:boot|initramfs)|linux-(?:image|dtb)-spacewar)-[0-9]+(?:\.[0-9]+){2}-spacewar[0-9]+)"
VERSION = r"[0-9][0-9a-zA-Z.~+-]*"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    with path.open("rb") as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def newer(a, b):
    p = subprocess.run(["dpkg", "--compare-versions", a, "gt", b])
    require(p.returncode in (0, 1), "invalid package version")
    return p.returncode == 0


def repair_control(path, fields, pkg):
    keys = {
        "x-spacewar-repair10-sha256": ("usr/lib/spacewar/bootkit/repair-10.json", 0o644, 4096),
        "x-spacewar-boot-manager-sha256": ("usr/sbin/spacewar-boot", 0o755, 1 << 20),
    }
    if not set(keys) & fields.keys():
        return  # historical boot-manager DEBs unchanged
    require(pkg == "spacewar-boot-manager" and
            all(re.fullmatch("[0-9a-f]{64}", fields.get(f, "")) for f in keys) and
            0 < path.stat().st_size <= 2 << 20, "invalid Spacewar boot repair authority")
    by_path = {t[0]: (field, t[1], t[2]) for field,t in keys.items()}
    with subprocess.Popen(["dpkg-deb", "--fsys-tarfile", path], stdout=subprocess.PIPE) as p:
        raw = p.stdout.read((8 << 20) + 1)
        if len(raw) > 8 << 20:
            p.kill()
        require(p.wait() == 0 and len(raw) <= 8 << 20, "repair DEB payload budget")
    seen = set()
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as t:
        for member in t:
            name = member.name.removeprefix("./")
            if name not in by_path:
                continue
            field, mode, limit = by_path[name]
            require(name not in seen and member.isreg() and member.uid == member.gid == 0
                    and member.mode == mode and 0 < member.size <= limit,
                    "ambiguous repair authority file: "+name)
            with t.extractfile(member) as f:
                require(hashlib.sha256(f.read()).hexdigest() == fields[field],
                        "repair DEB payload differs from signed field: "+field)
            seen.add(name)
    require(seen == set(by_path), "missing repair authority file")


def inspect(path):
    require(path.is_file() and not path.is_symlink(), "not a regular DEB")
    raw = subprocess.check_output(["dpkg-deb", "-f", path]).decode().rstrip()
    fields = {}
    for line in raw.splitlines():
        if line.startswith((" ", "\t")):
            continue
        name, colon, field = line.partition(":")
        name = name.lower()
        require(colon and name not in fields and name not in
                ("size", "filename", "md5sum", "sha1", "sha256", "sha512"),
                "unexpected control field: " + name)
        fields[name] = field.strip()
    pkg, ver = fields["package"], fields["version"]
    require(re.fullmatch(PKG, pkg) and re.fullmatch(VERSION, ver), "package outside namespace")
    require(fields["architecture"] == "arm64" and path.name == f"{pkg}_{ver}_arm64.deb",
            "architecture or filename mismatch")
    repair_control(path, fields, pkg)
    # A Release must not carry local owner/firmware files, even if renamed as a DEB.
    files = subprocess.check_output(["dpkg-deb", "-c", path]).decode()
    require(not re.search(r"/firmware/|\.mbn$|\.nmconnection$|\.key$|\.pem$|ssh_host_|spacewar-login\.hash|/\.ssh/", files, re.M),
            "private content in package")
    return pkg, ver, raw


def sign(key, payload, output, *, clear=False, executable="gpg"):
    require(re.fullmatch("[0-9A-F]{40}", key), "expected a full OpenPGP fingerprint")
    subprocess.run([executable, "--no-options", "--batch", "--no-tty", "--local-user", key,
                    "--digest-algo", "SHA256", "--armor", "--output", output,
                    "--clearsign" if clear else "--detach-sign", payload], check=True)


def verify(key, sig, data=None, *, executable="gpg"):
    args = [executable, "--no-options", "--batch", "--no-tty", "--status-fd=1", "--verify", sig]
    if data is not None:
        args.append(data)
    status = subprocess.check_output(args, stderr=subprocess.PIPE).decode().splitlines()
    valid = [line.split() for line in status if line.startswith("[GNUPG:] VALIDSIG ")]
    require(len(valid) == 1 and key in (valid[0][2], valid[0][-1]) and
            not any(re.match(r"\[GNUPG:\] (BADSIG|REVKEYSIG|EXPSIG|EXPKEYSIG|ERRSIG)", x) for x in status),
            "signature from an unpinned or invalid key")


def metadata(dist, generation, epoch):
    hashes = []
    for name in ("Packages", "Packages.xz"):
        path = dist / INDEX / name
        sha = digest(path)
        hashes.append(f" {sha} {path.stat().st_size} {INDEX / name}")
        dest = path.parent / "by-hash/SHA256" / sha
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
    (dist / "Release").write_text(
        "Origin: Debian-Spacewar\nLabel: Debian-Spacewar\n"
        f"Suite: {SUITE}\nCodename: {SUITE}\n"
        f"Date: {mail.formatdate(epoch, usegmt=True)}\n"
        f"Valid-Until: {mail.formatdate(epoch + TTL, usegmt=True)}\n"
        "Architectures: arm64\nComponents: main\nAcquire-By-Hash: yes\n"
        f"X-Spacewar-Generation: {generation}\nSHA256:\n" + "\n".join(hashes) + "\n")


def build(src, dest, key, generation, previous=None, *, epoch=None, executable="gpg"):
    """Previous is an authenticated release snapshot, not an untrusted folder."""
    epoch = int(time.time()) if epoch is None else epoch
    require(not dest.exists() and generation > 0, "need a fresh directory and generation")
    old = {"generation": 0, "history": {}, "latest": {}, "kept": [], "time": 0}
    if previous:
        old = json.loads((previous / "history.json").read_text())
    require(generation > old["generation"] and epoch > old["time"], "stale generation/time")
    history = old["history"]
    current = {}
    latest = {}
    for path in sorted(src.glob("*.deb")):
        name, version, _ = inspect(path)
        require(name not in latest, "two current DEBs for " + name)
        sha = digest(path)
        require(history.get(path.name, sha) == sha, "same version with changed contents: " + name)
        prior = old["latest"].get(name)
        require(not prior or prior == version or newer(version, prior), "version regression: " + name)
        latest[name] = version
        current[path.name] = path
        history[path.name] = sha
    require(current, "empty package input")
    # A removed ABI package can remain installed. Never lose the matching rollback
    # generation on a metadata refresh, nor drop metadata about historical hashes.
    for name in old["latest"]:
        if not re.search(r"-[0-9]+\.[0-9]+\.[0-9]+-spacewar[0-9]+$", name):
            require(name in latest, "missing package: " + name)
    kept = [sorted(current)] + [x for x in old["kept"] if x != sorted(current)][:1]
    dist = dest / DIST
    (dist / INDEX).mkdir(parents=True)
    (dest / POOL).mkdir(parents=True)
    lines = []
    for filename in sorted({p for batch in kept for p in batch}):
        require(Path(filename).name == filename, "invalid path")
        path = current.get(filename)
        if path is None:
            path = previous / POOL / filename
        _, _, control = inspect(path)
        destfile = dest / POOL / filename
        shutil.copyfile(path, destfile)
        require(history[filename] == digest(destfile), "wrong DEB hash")
        lines.append(f"{control}\nFilename: {POOL / filename}\nSize: {destfile.stat().st_size}\n"
                     f"SHA256: {history[filename]}\n\n")
    packages = "".join(lines).encode()
    (dist / INDEX / "Packages").write_bytes(packages)
    (dist / INDEX / "Packages.xz").write_bytes(lzma.compress(packages))
    metadata(dist, generation, epoch)
    if previous:
        # An APT client may still see the previous Release through a CDN.
        for index in ("Packages", "Packages.xz"):
            prior = previous / DIST / INDEX / index
            shutil.copyfile(prior, dist / INDEX / "by-hash/SHA256" / digest(prior))
    state = dict(history=history, generation=generation, time=epoch, latest=latest, kept=kept)
    (dest / "history.json").write_text(json.dumps(state, sort_keys=True, indent=2) + "\n")
    require(sum(x.stat().st_size for x in dest.rglob("*") if x.is_file()) <= 850 * 1024**2,
            "Pages budget exceeded")
    sign(key, dist / "Release", dist / "InRelease", clear=True, executable=executable)
    sign(key, dist / "Release", dist / "Release.gpg", executable=executable)
    verify(key, dist / "InRelease", executable=executable)
    verify(key, dist / "Release.gpg", dist / "Release", executable=executable)
    return state

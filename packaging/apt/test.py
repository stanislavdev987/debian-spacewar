#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Unprivileged APT integration. All dpkg and APT state lives under TemporaryDirectory."""
import hashlib
import os
from pathlib import Path
import shutil
import runpy
import subprocess
import sys
import tempfile
import time

from publish import make_state, load_state
from archive import build, DIST, INDEX, POOL, TTL, digest, verify, require

DIR = Path(__file__).resolve().parent
GPG = os.environ.get("SPACEWAR_TEST_GPG", "gpg")
PKG = "spacewar-system"
os.environ["LC_ALL"] = "C"
os.environ["SOURCE_DATE_EPOCH"] = "1797033600"


def cmd(*args, data=None, bad=False):
    out = subprocess.run(args, input=data, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if bool(out.returncode) != bad:
        raise RuntimeError(f"{args[:3]}: {out.returncode}: {out.stdout[-2500:]}")
    return out.stdout


def keypair(i, home):
    uid = f"isolated-{i}@example.invalid"
    cmd(GPG, "--batch", "--no-options", "--cert-digest-algo", "SHA256", "--gen-key",
        data=("Key-Type: RSA\nKey-Length: 2048\nKey-Usage: sign\nName-Real: Spacewar CI\n"
              f"Name-Email: {uid}\nExpire-Date: 1d\n" +
              ("" if GPG.endswith("gpg1") else "%no-protection\n") + "%commit\n"))
    fp = next(x.split(":")[9] for x in cmd(GPG, "--batch", "--with-colons", "--fingerprint",
                                          uid).splitlines() if x.startswith("fpr:"))
    cert = cmd(GPG, "--batch", "--armor", "--export", fp)
    require("BEGIN PGP PUBLIC KEY BLOCK" in cert, "missing public test certificate")
    return fp, cert


def deb(where, version, contents, pkg=PKG):
    where.mkdir()
    tree = where / "tree"
    name = f"{pkg}_{version}_arm64.deb"
    (tree / "DEBIAN").mkdir(parents=True)
    (tree / "DEBIAN/control").write_text(
        f"Package: {pkg}\nVersion: {version}\nArchitecture: arm64\n"
        "Maintainer: Test <test@example.invalid>\nDescription: Offline apt sandbox only\n"
        f"X-Spacewar-Manifest-SHA256: {hashlib.sha256(b'manifest').hexdigest()}\n"
        f"X-Spacewar-Boot-SHA256: {hashlib.sha256(contents.encode()).hexdigest()}\n")
    (tree / "usr/share/spacewar").mkdir(parents=True)
    (tree / "usr/share/spacewar/version").write_text(contents)
    cmd("dpkg-deb", "--build", tree, where / name)
    return name


def test(t):
    home = t / "gpg"
    home.mkdir(mode=0o700)
    os.environ["GNUPGHOME"] = str(home)
    key, cert = keypair(1, home)
    other, badcert = keypair(2, home)
    print("OK isolated test-only OpenPGP keys", flush=True)
    root = t / "client"
    for path in ("etc/apt", "var/lib/dpkg/updates", "var/lib/apt/lists/partial",
                 "var/cache/apt/archives/partial", "var/log/apt"):
        (root / path).mkdir(parents=True, exist_ok=True)
    status = root / "var/lib/dpkg/status"
    status.touch()
    src = root / "etc/apt/sources.list.d/spacewar.sources"
    staged = t / "stage"
    shutil.copytree(DIR, staged)
    for path in staged.glob("archive-key.*"):
        path.unlink()
    setup = ("bash", staged / "client.sh", root)
    cmd(*setup)
    require(not src.exists(), "unapproved source installed")
    (staged / "archive-key.asc").write_text(badcert)
    pin = staged / "archive-key.fingerprint"
    pin.write_text(key + "\n")
    cmd(*setup, bad=True)
    (staged / "archive-key.asc").write_text(cert)
    cmd(*setup)
    print("OK no enrollment without approved key; fingerprint mismatch rejected", flush=True)
    repo = t / "repository"
    url = "https://stanislavdev987.github.io/debian-spacewar/apt"
    keypath = root / "etc/apt/keyrings/spacewar.asc"
    src.write_text(src.read_text().replace(url, repo.as_uri()).replace(
        "/etc/apt/keyrings/spacewar.asc", str(keypath)))
    # Isolate APT even from system-level hooks (DPkg::Post-Invoke, acquisition etc.).
    conf = t / "apt.conf"
    conf.write_text(f'''Dir "{root}";
Dir::Etc "{root}/etc/apt";
Dir::Etc::parts "-";
Dir::Etc::main "-";
Dir::State "{root}/var/lib/apt";
Dir::State::status "{status}";
Dir::Cache "{root}/var/cache/apt";
Dir::Log "{root}/var/log/apt";
Dir::Bin::dpkg "/usr/bin/dpkg";
Dir::Bin::Methods "/usr/lib/apt/methods";
APT::Architecture "arm64";
APT::Architectures {{ "arm64"; }};
Acquire::Languages "none";
Acquire::Retries "0";
APT::Update::Error-Mode "any";
Dpkg::Use-Pty "0";
DPkg::Options {{ "--root={root}"; "--admindir={root}/var/lib/dpkg"; "--log={root}/var/log/dpkg.log"; "--force-not-root"; "--force-architecture"; }};
''')
    os.environ["APT_CONFIG"] = str(conf)
    print("APT:", cmd("/usr/bin/apt-get", "--version").splitlines()[0], flush=True)
    settings = cmd("/usr/bin/apt-config", "dump")
    require(str(status) in settings and f"--root={root}" in settings and "Post-Invoke" not in settings,
            "host APT configuration contamination")
    apt = lambda *a, **kw: cmd("/usr/bin/apt-get", "-y", *a, **kw)
    versions = ["1.0-1", "1.0-2", "1.0-10"]
    files = [deb(t / str(i), v, v) for i, v in enumerate(versions)]
    bootabi = "7.2.9-spacewar3"
    for i in (0, 1, 2):
        sub = t / f"boot{i}"
        name = deb(sub, "7.2.9+spacewar3-2", "boot", "spacewar-boot-" + bootabi)
        shutil.copyfile(sub / name, t / str(i) / name)
    now = int(time.time()) - 20
    def make(i, gen, prev=None, when=None):
        out = t / ("pub" + str(gen))
        build(t / str(i), out, key, gen, prev, epoch=when or now+gen, executable=GPG)
        return out
    def publish(out):
        if repo.exists():
            shutil.rmtree(repo)
        shutil.copytree(out, repo)
    def negative(call, reason):
        try:
            call()
        except (ValueError, subprocess.CalledProcessError) as exc:
            require(reason in str(exc), f"unexpected error {exc}")
            return
        raise AssertionError("negative check missed: " + reason)
    one = make(0, 1)
    two = make(1, 2, one)
    three = make(2, 3, two)
    require(sorted(x.name for x in (three / POOL).glob(f"{PKG}_*.deb")) == sorted(files[1:]), "retention")
    require("X-Spacewar-Boot-SHA256: " in (two / DIST / INDEX / "Packages").read_text(), "custom fields")
    assets = t / "assets"
    assets.mkdir()
    make_state(three, assets, key, now, executable=GPG)
    load_state(assets, t / "readback", key, 3, executable=GPG)
    negative(lambda: load_state(assets, t / "stale", key, 6, executable=GPG), "generation")
    state = assets / "apt-state.tar"
    with state.open("ab") as f:
        f.write(b"unexpected extra bytes")
    negative(lambda: load_state(assets, t / "bad", key, 3, executable=GPG), "non-zero")
    print("OK signed repository snapshot restored; stale and modified snapshots rejected")
    copy = t / "repeat"
    build(t / "1", copy, key, 2, one, epoch=now+2, executable=GPG)
    for name in ("history.json", DIST / "Release", DIST / INDEX / "Packages.xz"):
        require(digest(copy / name) == digest(two / name), "non-reproducible " + str(name))
    print("OK SHA256, by-hash, two generations, deterministic Release + Packages.xz", flush=True)
    negative(lambda: verify(other, one / DIST / "InRelease", executable=GPG), "unpinned")
    negative(lambda: make(1, 4, three), "version regression")
    negative(lambda: build(t / "1", t / "replay", key, 2, two, executable=GPG), "stale generation")
    deb(t / "4", versions[1], "mutated")
    negative(lambda: make(4, 5, two), "same version")
    print("OK signer, version regression, same-version collision and serial replay rejected", flush=True)
    publish(one)
    keypath.write_text(badcert)
    apt("update", bad=True)
    keypath.write_text(cert)
    rel = repo / DIST / "InRelease"
    rel.write_text(rel.read_text().replace("Label: Debian-Spacewar", "Label: altered"))
    apt("update", bad=True)
    publish(make(1, 6, when=now-TTL-10))
    err = apt("update", bad=True)
    require("expired" in err.lower(), err)
    print("OK apt rejected wrong signing key, modified InRelease, expired release", flush=True)
    publish(one)
    apt("update")
    release, = (root / "var/lib/apt/lists").glob("*_InRelease")
    prefix = release.name[:-len("InRelease")]
    guard = root / "usr/lib/spacewar/apt-guard"
    if Path("/usr/bin/sqv").exists():
        guard.write_text(guard.read_text().replace('ROOT = Path("/")', f"ROOT = Path({str(root)!r})")
                         .replace('PREFIX = "stanislavdev987.github.io_debian-spacewar_apt_dists_trixie-spacewar_"',
                                  "PREFIX = " + repr(prefix)))
        with conf.open("a") as f:
            f.write((root / "etc/apt/apt.conf.d/94spacewar").read_text()
                    .replace("/usr/lib/spacewar/apt-guard", str(guard)))
        cmd(guard, "record")
        cmd(guard, "check")
        cmd(guard, "install", data=str(repo / POOL / files[0]) + "\n")
        # The file: fixture can have a dot-free prefix, unlike real GitHub Pages.
        # Check the production prefix against the exact same signed metadata.
        native = runpy.run_path(str(DIR / "apt-guard"))
        prefix_gh, update = native["PREFIX"], native["update"]
        client = t / "pages-client"
        lists = client / "var/lib/apt/lists"
        lists.mkdir(parents=True)
        key_gh = client / "etc/apt/keyrings/spacewar.asc"
        key_gh.parent.mkdir(parents=True)
        shutil.copyfile(keypath, key_gh)
        shutil.copyfile(release, lists / (prefix_gh + "InRelease"))
        update(client, prefix_gh, "record")
        def install():
            update(client, prefix_gh, "install", [repo / POOL / files[0]])
        raw = lists / (prefix_gh + "main_binary-arm64_Packages")
        xz = raw.with_name(raw.name + ".xz")
        bad_index = "missing, ambiguous or invalid Spacewar index"
        negative(install, bad_index)
        shutil.copyfile(repo / DIST / INDEX / "Packages", raw)
        install()
        shutil.copyfile(repo / DIST / INDEX / "Packages.xz", xz)
        negative(install, bad_index)
        raw.unlink()
        install()
        xz.unlink()
        raw.symlink_to(repo / DIST / INDEX / "Packages")
        negative(install, bad_index)
        raw.unlink()
        shutil.copyfile(repo / DIST / INDEX / "Packages.xz", raw.with_name(raw.name + ".extra.xz"))
        negative(install, bad_index)
        raw.write_bytes(b"changed index")
        negative(install, "untrusted Packages")
        print("SPACEWAR_PAGES_INDEX_OK: real hostname, raw/xz; refused missing, duplicate, link, extra and altered lists", flush=True)
    else:
        raise RuntimeError("apt-guard test requires Debian trixie sqv")
    loader = DIR.parent / "boot/spacewar-boot"
    if loader.exists():
        api = runpy.run_path(str(loader))
        aptlists = t / "test-lists"
        aptlists.mkdir()
        for item in release.parent.glob(prefix + "*"):
            shutil.copyfile(item, aptlists / item.name.replace(prefix, api["INDEX"]))
        observed = api["authenticated"](bootabi, lists=aptlists, key=keypath)
        require(observed == {"abi":bootabi, "manifest":hashlib.sha256(b"manifest").hexdigest(),
                             "boot":hashlib.sha256(b"boot").hexdigest()}, "boot index mismatch")
        print("OK boot updater read authenticated ABI, manifest and boot hashes from APT lists")
    payload = repo / POOL / files[0]
    original = payload.read_bytes()
    payload.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    cmd(guard, "install", bad=True, data=str(payload) + "\n")
    err = apt("install", PKG, bad=True)
    require("hash sum mismatch" in err.lower(), err)
    require(status.read_text() == "", "tampered package was installed")
    payload.write_bytes(original)
    apt("install", PKG)
    actual = root / "usr/share/spacewar/version"
    require(actual.read_text() == versions[0], "install not observed")
    print("OK apt refused modified DEB; installed arm64 1.0-1 in private dpkg root", flush=True)
    note = root / "home/local/note"
    note.parent.mkdir(parents=True)
    note.write_text("keep")
    for i, out in enumerate((two, three), 1):
        publish(out)
        apt("update")
        apt("full-upgrade")
        require(actual.read_text() == versions[i] and note.read_text() == "keep", "upgrade failed")
        cmd(guard, "check")
    print("OK apt full-upgrade 1.0-1 -> 1.0-2 -> 1.0-10; user data preserved", flush=True)
    # A signed, unexpired former release must fail after a newer one is remembered.
    release.write_bytes((one / DIST / "InRelease").read_bytes())
    require("rollback" in cmd(guard, "record", bad=True), "rollback guard")
    cmd(guard, "install", bad=True, data=str(one / POOL / files[0]) + "\n")
    cmd(guard, "install", data="/tmp/ordinary-debian-package.deb\n")
    print("OK valid old signed metadata rejected; unrelated Debian packages not blocked", flush=True)
    print("SPACEWAR_SIGNED_APT_OK", flush=True)


if __name__ == "__main__":
    if not os.getuid():
        sys.exit("Run as an unprivileged user; never test dpkg as root")
    with tempfile.TemporaryDirectory(prefix="spacewar-apt-") as tmp:
        try:
            test(Path(tmp))
        finally:
            if not GPG.endswith("gpg1"):
                subprocess.run(["gpgconf", "--kill", "gpg-agent"], check=False)

from pathlib import Path
import errno
import hashlib
import os
import pty
import re
import secrets
import subprocess as sp
import sys
import termios
import time

here = Path(sys.argv[1])
w = Path.home() / "spacewar-10"
denied = Path(os.environ["SW_QA_DENIED"])
net = Path(os.environ["SW_QA_NETWORK"])
assert all(k not in os.environ for k in ("GH_TOKEN","GITHUB_TOKEN","GITHUB_ACTIONS","CI"))
assert os.getuid() and os.uname().machine == "aarch64"
assert not (w / "PREPARED-10-R3").exists()
assert re.search(r"debugfs 1\.47\.4", sp.run(["debugfs", "-V"], check=True, capture_output=True, text=True).stderr)
def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()
p0 = [w / p for p in ("ci.zip", "fw.tar.gz", "release/boot.img", "release/SHA256SUMS", "release/SHA256SUMS.raw")]
debs = sorted((w / "debs").glob("*.deb"))
assert len(debs) == 2
cache = {p: sha(p) for p in p0 + debs}
def run(v, tag, prompts_n, block_symlink):
    trace = w / (tag + ".strace")
    called = "linkat,mount,umount2"
    deny = ("-e","inject=linkat:error=EPERM")
    if block_symlink:
        called += ",symlinkat"
        deny += ("-e", "inject=symlinkat:error=EPERM")
    args = ("/usr/bin/strace","-fq","-o",str(trace),"-e","trace="+called,*deny,
            "/usr/bin/bash",str(here / v / "prepare-10.sh"),str(w / "nonexistent-download.zip"))
    password = secrets.token_hex(18).encode()
    prompts = ("Новый пароль spacewar".encode(),"Повторите пароль".encode())
    ack = 0
    pid, tty = pty.fork()
    if pid == 0:
        os.execv(args[0], args)
    buf=b""
    try:
        while True:
            try:
                data=os.read(tty,8192)
            except OSError as e:
                if e.errno==errno.EIO: break
                raise
            if not data: break
            buf+=data
            if ack < prompts_n and prompts[ack] in buf:
                deadline=time.monotonic()+2
                while termios.tcgetattr(tty)[3]&termios.ECHO and time.monotonic()<deadline:
                    time.sleep(.01)
                assert not termios.tcgetattr(tty)[3]&termios.ECHO
                os.write(tty, password+b"\n")
                ack+=1
            assert len(buf)<=1_000_000
    finally:
        os.close(tty)
        _,status=os.waitpid(pid,0)
    assert password not in buf
    rv=os.waitstatus_to_exitcode(status)
    log=buf.decode(errors="replace").replace("\r","")
    assert ack==prompts_n, log[-7000:]
    lines=trace.read_text().splitlines()
    syscalls=[s for s in lines if re.search(r"\b(linkat|symlinkat|mount|umount2)\(",s)]
    assert not any(re.search(r"\b(mount|umount2)\(",s) for s in syscalls), "\n".join(syscalls[:20])
    assert all("EPERM" in s and "INJECTED" in s for s in syscalls), "\n".join(syscalls[:20])
    print(f"{tag}: rc={rv} no_echo={ack} blocked_library_link_calls={len(syscalls)}",flush=True)
    return rv,log
rv,old=run("r2","R2_FULL",0,False)
if not (rv and "Permission denied (QA guard)" in old and "на строке 135" in old):
    raise AssertionError(old[-7000:])
assert denied.read_text().splitlines()==["ln"]
assert not (w / "PREPARED-10-R2").exists()
assert not (w / "private-r2" / "rootfs.img").exists()
assert len(net.read_text().splitlines())==2
print("R2_ORIGINAL_CACHED_FAILURE_CONFIRMED_AT_LINE_135",flush=True)
denied.write_text("")
net.write_text("")
rv,r3=run("r3","R3_FULL",2,True)
assert rv==0 and r3.splitlines().count("SPACEWAR_10_LOCAL_OK")==1, r3[-10000:]
assert r3.count("Проверенная локальная копия кэша:")==2
assert "Использован уже проверенный файл образа" in r3
assert "Переиспользованы проверенные распакованные файлы" in r3
assert "Снимок firmware 1045 на Honor уже есть" in r3
assert "Проверено и добавлено 887 файлов" in r3
assert re.search(r"SPACEWAR_10_PAGES_OK \d+ [0-9a-f]+ \d+",r3)
assert re.search(r"SPACEWAR_BOOTCTRL_OK \(0\.2\.2-3\+ci49972059687 arm64",r3)
assert denied.read_bytes()==b"" and len(net.read_text().splitlines())==2
assert len(list(w.glob("run-r3.*")))==1
out=w/"private-r3"
image=out/"rootfs.img"
marker=w/"PREPARED-10-R3"
assert not image.is_symlink() and image.stat().st_nlink==1 and image.stat().st_size==8589934592
assert image.stat().st_uid==out.stat().st_uid==marker.stat().st_uid==os.getuid()
assert image.stat().st_mode&0o777==0o600 and out.stat().st_mode&0o777==0o700
assert marker.stat().st_mode&0o777==0o600 and not marker.is_symlink()
assert (w/"r3-archive-key.asc").read_bytes().startswith(b"-----BEGIN PGP PUBLIC KEY BLOCK-----")
private_sha=sha(image)
assert (out/"SHA256SUMS.private").read_text()==private_sha+"  rootfs.img\n"
stage,=w.glob("run-r3.*")
for origin in debs:
    copied=stage/"debs"/origin.name
    assert sha(copied)==cache[origin] and copied.stat().st_nlink==1 and copied.stat().st_ino!=origin.stat().st_ino
assert not (w/".prepare-10-r3.lock").exists()
rv,restore=run("r3","R3_ALREADY_PREPARED",0,True)
assert rv==0 and restore.splitlines().count("SPACEWAR_10_LOCAL_OK")==1, restore[-4000:]
assert len(net.read_text().splitlines())==2 and len(list(w.glob("run-r3.*")))==1
assert sha(image)==private_sha and cache=={p:sha(p) for p in cache}
print("SPACEWAR_10_R3_WHOLE_WRAPPER_OK official_zip_reused=1 firmware_reused=1 debs_reused=2 verified_files=887 pages_signed=1 uid_nonroot=1 mounts=0 device_cli=0")
print("SPACEWAR_10_R3_RERUN_OK no_download no_prompt no_rewrite signed_boot_unchanged")

#!/usr/bin/env python3
"""Validate the exact optional Spacewar bootctrl package and its regular ext4 image."""
import argparse
import hashlib
import io
from pathlib import Path
import re
import stat
import struct
import subprocess
import tarfile

NAME="spacewar-bootctrl"
import runpy
VERSION=dict(runpy.run_path(str(Path(__file__).resolve().parents[1]/"ci/public.py"))["expected"]("full").values())[NAME]
ARCH="arm64"
DEB=f"{NAME}_{VERSION}_{ARCH}.deb"
LIB="usr/lib/spacewar-bootctrl/"
DOC="usr/share/doc/spacewar-bootctrl/"
BIN="usr/sbin/spacewar-confirm-boot"
PATCH="qbootctl-no-false-success.patch"
PATCH_SHA="15986cc6925f2f5a9d179384631fe2e9d89520fd564538c918ec43dfa2ad67ce"
EXPECT={LIB+"qbootctl":0o755,LIB+"qbootctl.sha256":0o644,LIB+"qbootctl.patch.sha256":0o644,
        BIN:0o755,DOC+"README-RU.md":0o644,DOC+"copyright":0o644,DOC+PATCH:0o644,
        DOC+"qbootctl-source.tar":0o644}
NEVER=tuple(f"var/lib/dpkg/info/{NAME}.{x}" for x in
            ("preinst","postinst","prerm","postrm","triggers","config"))+tuple(
            f"{d}/{base}.{suffix}"
            for d in ("etc/systemd/system","usr/lib/systemd/system",
                      "etc/systemd/system/multi-user.target.wants",
                      "etc/systemd/system/graphical.target.wants")
            for base in ("spacewar-bootctrl","spacewar-confirm-boot","qbootctl")
            for suffix in ("service","timer","socket","path"))
LIMIT=2*1024*1024

class Invalid(ValueError):
    pass

def require(ok,detail):
    if not ok: raise Invalid(detail)

def sha(b):return hashlib.sha256(b).hexdigest()

def parents(paths):
    return {str(p) for f in paths for p in Path(f).parents}

def listing(deb,flag,allowed_files):
    # Intentionally stream the archives, never extract from an unverified input.
    m={"--ctrl-tarfile":256*1024,"--fsys-tarfile":LIMIT}
    with subprocess.Popen(["dpkg-deb",flag,str(deb)],stdout=subprocess.PIPE) as proc:
        raw=proc.stdout.read(m[flag]+1)
        if len(raw)>m[flag]:
            proc.kill()
            raise Invalid("oversized Debian package archive")
        require(proc.wait(timeout=10)==0,f"cannot read Debian package {flag}")
    dirs=parents(allowed_files)
    seen=set(); files={}
    with tarfile.open(fileobj=io.BytesIO(raw),mode="r:") as t:
        for a in t:
            n=a.name.removeprefix("./").rstrip("/") or "."
            require(n not in seen and (n in dirs or n in allowed_files),
                    f"unapproved package member: {n}")
            require(a.uid==a.gid==0,f"non-root owner in package: {n}")
            seen.add(n)
            if a.isdir():
                require(n in dirs and a.mode==0o755,f"unapproved directory: {n}")
            else:
                require(n in allowed_files and a.isfile() and
                        a.mode==allowed_files[n] and 0<a.size<=LIMIT,
                        f"not a plain expected package file: {n}")
                with t.extractfile(a) as h:files[n]=h.read()
    require(set(files)==set(allowed_files),"missing expected files from package")
    return files

def check_package(path):
    path=Path(path)
    st=path.lstat()
    require(path.name==DEB and stat.S_ISREG(st.st_mode) and st.st_nlink==1 and
            0<st.st_size<=LIMIT,"not the expected plain bootctrl .deb")
    control=listing(path,"--ctrl-tarfile",{"control":0o644})["control"].decode("utf-8")
    # One control archive member: no preinst/postinst/triggers/conffiles debt.
    fields={}
    for line in control.splitlines():
        if line.startswith(" "):
            require(bool(fields) and next(reversed(fields))=="Description",
                    "unexpected control continuation")
            continue
        key,value=line.split(": ",1)
        require(key not in fields,"duplicate control field")
        fields[key]=value
    require(set(fields)=={"Package","Architecture","Version","Maintainer","Depends","Description"}
            and (fields["Package"],fields["Architecture"],fields["Version"])==(NAME,ARCH,VERSION),
            "unexpected package metadata")
    require(set(fields["Depends"].split(", "))==
            {"libc6","python3","systemd","util-linux","fdisk"},
            "unexpected dependencies")
    files=listing(path,"--fsys-tarfile",EXPECT)
    elf=files[LIB+"qbootctl"]
    require(len(elf)>=64 and elf[:6]==b"\x7fELF\x02\x01"
            and struct.unpack_from("<H",elf,18)[0]==183,"qbootctl is not ARM64")
    require(files[LIB+"qbootctl.sha256"]==(sha(elf)+"\n").encode("ascii"),
            "qbootctl does not match its package hash")
    require(files[LIB+"qbootctl.patch.sha256"]==(PATCH_SHA+"\n").encode("ascii")
            and sha(files[DOC+PATCH])==PATCH_SHA,"qbootctl durability patch identity mismatch")
    require(files[BIN].startswith(b"#!/usr/bin/python3 -I\n"),"non-isolated launcher")
    return files

def verify_root_image(image,files,run=None):
    image=Path(image); st=image.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_size>1040,
            "not a regular rootfs image")
    if run is None:
        def run(op,path):
            return subprocess.run(["debugfs","-R",op+" /"+path.lstrip("/"),str(image.resolve())],
                                  capture_output=True,check=True,timeout=20).stdout
    for name,data in files.items():
        st_out=run("stat",name).decode("ascii",errors="replace")
        require("Type: regular" in st_out and
                re.search(r"\bMode:\s+0*"+format(EXPECT[name],"o")+r"\b",st_out) and
                re.search(r"\bUser:\s+0\s+Group:\s+0\b",st_out)
                and run("cat",name)==data,
                f"rootfs package file differs: {name}")
    require(all(b"Inode:" not in run("stat",n) for n in NEVER),
            "automatic or maintainer activation found in rootfs")
    manifest=run("cat","etc/spacewar-packages.tsv").decode("utf-8")
    matches=re.findall(r"^spacewar-bootctrl(?::arm64)?\t([^\r\n]+)",manifest,re.M)
    require(matches==[VERSION],"expected exact bootctrl package version in rootfs manifest")
    return True

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("package",type=Path)
    p.add_argument("--image",type=Path)
    a=p.parse_args()
    files=check_package(a.package)
    if a.image: verify_root_image(a.image,files)
    print(f"SPACEWAR_BOOTCTRL_OK ({VERSION} arm64, exact payload; no package/service activation)")

if __name__=="__main__":
    try:main()
    except (Invalid,OSError,UnicodeError,ValueError,subprocess.SubprocessError,tarfile.TarError) as e:
        raise SystemExit(str(e))

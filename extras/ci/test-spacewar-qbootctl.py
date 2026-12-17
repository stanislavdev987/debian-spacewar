#!/usr/bin/env python3
"""Execute pinned upstream qbootctl against only in-memory-generated regular-file GPT fixtures."""
import hashlib
import io
import os
from pathlib import Path
import struct
import subprocess
import tarfile
import tempfile
import uuid
import zlib

SLOT_ACTIVE=1<<50
SUCCESS=1<<54
UNBOOTABLE=1<<55
BASICS={"sda":("boot_a","boot_b","userdata","persist"),
        "sde":("abl_a","abl_b","modem_a","modem_b","modemst1","modemst2"),
        "sdf":("tz_a","tz_b","xbl_a","xbl_b","fsg")}
LISTED={"boot_b","abl_b","modem_b","tz_b"}
N=1024
COUNT=32
ENT=128

def hashblob(b):
    return hashlib.sha1(f"blob {len(b)}\0".encode()+b).hexdigest()

def guid(name):
    return uuid.uuid5(uuid.NAMESPACE_DNS,name).bytes_le

def disk(lun,names,sec,attrs):
    arr=bytearray(COUNT*ENT)
    blocks=(len(arr)+sec-1)//sec
    d=bytearray(N*sec)
    d[446:462]=struct.pack("<B3sB3sII",0,b"\0"*3,0xee,b"\0"*3,1,N-1)
    d[510:512]=b"\x55\xaa"
    start=1+blocks+1
    end=N-2-blocks
    for i,n in enumerate(names):
        label=n.encode("utf-16-le").ljust(72,b"\0")
        a=start+i*8
        rec=struct.pack("<16s16sQQQ72s",guid("type"),guid(lun+"/"+n),a,a+7,attrs.get(n,0),label)
        arr[i*ENT:(i+1)*ENT]=rec
        d[a*sec:a*sec+32]=hashlib.sha256(n.encode()).digest()
    for current,backup,entries in ((1,N-1,2),(N-1,1,N-1-blocks)):
        table=struct.pack("<8sIIIIQQQQ16sQIII",b"EFI PART",0x00010000,92,0,0,
                          current,backup,start,end,guid(lun),entries,COUNT,ENT,zlib.crc32(arr))
        hdr=bytearray(table.ljust(sec,b"\0"))
        struct.pack_into("<I",hdr,16,zlib.crc32(hdr[:92]))
        d[current*sec:(current+1)*sec]=hdr
        d[entries*sec:entries*sec+len(arr)]=arr
    return bytes(d)

def make_layout(f,sec,attrs):
    (f/"labels").mkdir()
    for lun,names in BASICS.items():
        (f/lun).write_bytes(disk(lun,names,sec,attrs))
        for i,n in enumerate(names,1):
            placeholder=f/f"{lun}{i}"
            placeholder.touch()
            (f/"labels"/n).symlink_to(placeholder)
    (f/"cmdline").write_text("console=none androidboot.slot_suffix=_b ro \n")

def invoke(bin,f,sec,*args,deny=""):
    return subprocess.run([str(bin),*args],capture_output=True,text=True,timeout=10,
                          env={"FIXTURE_ROOT":str(f),"FIXTURE_SECTOR":str(sec),"FIXTURE_DENY":deny,
                               "PATH":"/usr/bin:/bin","LC_ALL":"C"})

def verified_same(f,sec,attrs,luns=None):
    if luns is None:luns=set(BASICS)
    for lun in luns:
        assert (f/lun).read_bytes()==disk(lun,BASICS[lun],sec,attrs),f"unexpected byte diff on {lun}"

def changed(attrs,names,mask=SUCCESS):
    return {**attrs,**{n:attrs.get(n,0)|mask for n in names}}

def compile_upstream(src,fixture_lib,f,t):
    names=["qbootctl.c","bootctrl_impl.c","gpt-utils.c","ufs-bsg.c","crc32.c"]
    os.mkdir(t)
    for p in src.iterdir():
        if p.suffix not in (".c",".h"):continue
        txt=p.read_text()
        # Instrumented test copy only: never produces a device binary.
        txt=txt.replace('"/dev/disk/by-partlabel"',f'"{f}/labels"')
        (t/p.name).write_text(txt)
    cmd=["cc","-O1","-g","-std=gnu11","-Wall","-Wextra","-Wno-unused-parameter",
         "-Wl,--wrap=open","-Wl,--wrap=ioctl","-Wl,--wrap=geteuid",
         "-o",str(t/"qbootctl-fixture"),*(str(t/k) for k in names),str(fixture_lib)]
    subprocess.run(cmd,check=True,capture_output=True,text=True)
    return t/"qbootctl-fixture"

def test(src,stub,tmp,name,sec,attrs,checks):
    f=tmp/f"d-{name}";f.mkdir()
    make_layout(f,sec,attrs)
    bin=compile_upstream(src,stub,f,tmp/f"build-{name}")
    checks(bin,f,sec,attrs)

def success(b,f,s,a):
    status=invoke(b,f,s,"-a")
    assert status.returncode==0 and "_b" in status.stdout,status
    verified_same(f,s,a)
    r=invoke(b,f,s,"-m","b")
    assert r.returncode==0 and "_b" in r.stdout,r
    # Image uses CRC-complete GPT independently generated from expected
    # attributes. Whole-file equality detects changes outside GPT as well.
    expected=changed(a,LISTED)
    verified_same(f,s,expected)
    r=invoke(b,f,s,"-m","b")
    assert r.returncode==0,r
    verified_same(f,s,expected)
    print(f"PASS {s}B sectors exact CRC+attr/payload diff: {sorted(LISTED)}; A, persist, modemst, xbl, userdata unchanged; second call idempotent")

def unbootable(b,f,s,a):
    r=invoke(b,f,s,"-m","b")
    assert r.returncode==0,r
    expected=changed(a,LISTED)
    expected={n:(v^UNBOOTABLE if n in LISTED else v) for n,v in expected.items()}
    verified_same(f,s,expected)
    print("PASS reproduced upstream behavior: an unbootable B gets its bootability changed before success")

def partial(b,f,s,a):
    r=invoke(b,f,s,"-m","b",deny="sdf")
    assert r.returncode!=0,r
    verified_same(f,s,a,{"sda","sdf"})
    verified_same(f,s,changed(a,{"abl_b"}),{"sde"})
    print("PASS injected sdf write failure: qbootctl reported failure, but previous sde GPT metadata had already changed")

def main(work,src,stub):
    default={"boot_a":SUCCESS,"boot_b":SLOT_ACTIVE,"abl_a":SUCCESS,"modem_a":SUCCESS,"tz_a":SUCCESS}
    test(src,stub,work,"512",512,default,success)
    test(src,stub,work,"4096",4096,default,success)
    un={**default,**{k:default.get(k,0)|UNBOOTABLE for k in LISTED}}
    test(src,stub,work,"unbootable",512,un,unbootable)
    test(src,stub,work,"partial",512,default,partial)

BLOBS = {
    "qbootctl.c": "a369fbc0d3fd31a56e0c530dc40da2ee6c58f0b8",
    "bootctrl_impl.c": "5586f72ca3af8ef7f548e631c3de8a3814dbffcd",
    "bootctrl.h": "fcbd807fc47d3ca50c94ef9e6a32fd75e59f44a9",
    "gpt-utils.c": "fe678a3c07aec865d452247d206fa0e456ad019e",
    "gpt-utils.h": "b496d70ee491838374979f238ba2258def9136d1",
    "ufs-bsg.c": "22c8da80c80494712f71006d1b29f773892f198f",
    "ufs-bsg.h": "fdbe31e0b9f6a8c2b450d383a9d3d4b4cc6ee8c4",
    "crc32.c": "e48c8b236836041dc294bbeac19c4be07530650d",
    "crc32.h": "9c6855f2eefeaad542721887d0772b31a586e14f",
    "utils.h": "3d7e9207b453813f5a4a1c07bec0978f7b315270"
}
HOOK = "/* Test-only linker adapters. Refuse all real /dev opens and all non-fixture writes. */\n#define _GNU_SOURCE\n#include <errno.h>\n#include <fcntl.h>\n#include <linux/fs.h>\n#include <stdarg.h>\n#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#include <sys/stat.h>\n#include <sys/types.h>\n#include <unistd.h>\nint __real_open(const char *,int,...);\nuid_t __wrap_geteuid(void) { return 0; }\nint __wrap_open(const char *p,int mode,...) {\n    const char *root=getenv(\"FIXTURE_ROOT\"), *deny=getenv(\"FIXTURE_DENY\");\n    char path[2048];\n    if (!root || root[0]!='/' || mode & (O_CREAT|O_TRUNC)) {errno=EPERM;return -1;}\n    if (!strcmp(p,\"/proc/cmdline\") && (mode&O_ACCMODE)==O_RDONLY) {\n        if (snprintf(path,sizeof(path),\"%s/cmdline\",root)>=(int)sizeof(path)) {errno=EINVAL;return -1;}\n        return __real_open(path,O_RDONLY|O_NOFOLLOW);\n    }\n    const char * const names[]={\"sda\",\"sde\",\"sdf\"};\n    for (size_t i=0;i<sizeof(names)/sizeof(names[0]);i++) {\n        if (snprintf(path,sizeof(path),\"%s/%s\",root,names[i])>=(int)sizeof(path))break;\n        if (!strcmp(path,p)) {\n            if ((mode&O_ACCMODE)!=O_RDONLY && deny && !strcmp(deny,names[i])) {errno=EIO;return -1;}\n            return __real_open(path,mode|O_NOFOLLOW);\n        }\n    }\n    errno=EPERM;return -1;\n}\nint __wrap_ioctl(int fd,unsigned long req,...) {\n    va_list ap;void *p;struct stat st;\n    if (fstat(fd,&st)!=0 || !S_ISREG(st.st_mode)) {errno=EPERM;return -1;}\n    va_start(ap,req);p=va_arg(ap,void*);va_end(ap);\n    if (!p) {errno=EINVAL;return -1;}\n    if (req==BLKSSZGET) {\n        const char *s = getenv(\"FIXTURE_SECTOR\");\n        if (!s || (strcmp(s,\"512\") && strcmp(s,\"4096\"))) {errno=EINVAL;return -1;}\n        *(unsigned*)p=(unsigned)atoi(s);return 0;\n    }\n    if (req==BLKGETSIZE64) {*((unsigned long long*)p)=(unsigned long long)st.st_size;return 0;}\n    errno=ENOTTY;return -1;\n}\n"

UPSTREAM_REV = "39a6e6daaf029fb0a083777679a15ea2c18f72de"
UPSTREAM_URL = f"https://codeload.github.com/linux-msm/qbootctl/tar.gz/{UPSTREAM_REV}"

def upstream_bytes(upstream):
    if upstream is not None:
        return {name: (upstream / name).read_bytes() for name in BLOBS}
    raw = subprocess.run(
        ["curl", "--fail", "--silent", "--show-error", "--location",
         "--retry", "1", "--max-time", "25", "--max-filesize", "500000",
         "--proto", "=https", UPSTREAM_URL],
        capture_output=True, check=True, timeout=60).stdout
    wanted = {f"qbootctl-{UPSTREAM_REV}/{name}":name for name in BLOBS}
    data = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
        for member in archive:
            if member.name not in wanted:
                continue
            name = wanted[member.name]
            if name in data or not member.isfile() or not (0 < member.size <= 70000):
                raise ValueError(f"{name}: unexpected upstream archive member")
            with archive.extractfile(member) as f:
                data[name] = f.read()
    return data

def prepare_sources(dest, upstream):
    dest.mkdir()
    data = upstream_bytes(upstream)
    if data.keys() != BLOBS.keys():
        raise ValueError("incomplete upstream checkout")
    for name, wanted in BLOBS.items():
        b = data[name]
        if hashblob(b) != wanted:
            raise ValueError(f"{name}: pinned upstream Git blob hash mismatch")
        (dest / name).write_bytes(b)
    print(f"Verified {len(BLOBS)} pinned upstream blobs at {UPSTREAM_REV}", flush=True)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream-dir", type=Path, help="Local checkout of pinned upstream, no network")
    args=parser.parse_args()
    if not __debug__:
        parser.error("run without -O: assertions enforce byte-for-byte evidence")
    with tempfile.TemporaryDirectory(prefix="spacewar-slot-fixture-") as work:
        w=Path(work)
        source=w/"upstream"
        prepare_sources(source,args.upstream_dir)
        fixture=w/"fixture-hooks.c";fixture.write_text(HOOK)
        testroot=w/"tests";testroot.mkdir()
        main(testroot,source,fixture)
        print("No device binary was produced; all temporary inputs and outputs were discarded.")

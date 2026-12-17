#!/usr/bin/env python3
"""Exercise an actual ARM64 .deb on disposable ext4 fixtures, without executing it."""
import subprocess
import runpy
import sys
import tempfile
from pathlib import Path
V=runpy.run_path(str(Path(__file__).with_name('validate-integration.py')))
DEB,Invalid,VERSION,check_package,verify_root_image=(V[x] for x in ('DEB','Invalid','VERSION','check_package','verify_root_image'))

def run(*args):
    return subprocess.run(args,check=True,capture_output=True,timeout=45)

def fail(f,reason):
    try: f()
    except Invalid as e:
        assert reason in str(e),e
    else: raise AssertionError("invalid input passed: "+reason)

def rootify(image,paths):
    # This writes only to the regular image just created in this temp directory.
    for path in paths:
        for field,n in (("uid",0),("gid",0)):
            run("debugfs","-w","-R",f"set_inode_field /{path} {field} {n}",str(image))

def test(package):
    data=check_package(package)
    with tempfile.TemporaryDirectory(prefix="spacewar-bootctrl-image-test-") as tmp:
        w=Path(tmp)
        tree=w/"root";tree.mkdir()
        run("dpkg-deb","-x",str(package),str(tree))
        etc=tree/"etc";etc.mkdir()
        (etc/"spacewar-packages.tsv").write_text("spacewar-bootctrl\t"+VERSION+"\n")
        image=w/"fixture.img"
        run("mkfs.ext4","-q","-F","-L","SPACEDEB13","-d",str(tree),str(image),"16M")
        rootify(image,data)
        before=image.stat().st_mtime_ns
        verify_root_image(image,data)
        assert image.stat().st_mtime_ns==before
        print("PASS actual ARM64 .deb exact payload in ext4, root-owned, no activation; reader did not write")
        run("debugfs","-w","-R","set_inode_field /usr/sbin/spacewar-confirm-boot uid 1000",str(image))
        fail(lambda:verify_root_image(image,data),"rootfs package file differs")
        rootify(image,data)
        run("debugfs","-w","-R","mkdir /var",str(image))
        run("debugfs","-w","-R","mkdir /var/lib",str(image))
        run("debugfs","-w","-R","mkdir /var/lib/dpkg",str(image))
        run("debugfs","-w","-R","mkdir /var/lib/dpkg/info",str(image))
        fake=w/"postinst"
        fake.write_text("#!/bin/sh\nexit 99\n")
        run("debugfs","-w","-R",f"write {fake} /var/lib/dpkg/info/spacewar-bootctrl.postinst",str(image))
        fail(lambda:verify_root_image(image,data),"automatic or maintainer activation")
        print("PASS rootfs rejects changed ownership and an injected maintainer script")
        control=tree/"DEBIAN"
        run("dpkg-deb","-e",str(package),str(control))
        (control/"postinst").write_bytes(fake.read_bytes())
        (control/"postinst").chmod(0o755)
        bad=w/DEB
        run("dpkg-deb","--root-owner-group","--build",str(tree),str(bad))
        fail(lambda:check_package(bad),"unapproved package member: postinst")
        (control/"postinst").unlink()
        (tree/"etc/spacewar-packages.tsv").unlink()
        (tree/"etc").rmdir()
        (tree/"usr/lib/spacewar-bootctrl/qbootctl.sha256").write_text("0"*64+"\n")
        run("dpkg-deb","--root-owner-group","--build",str(tree),str(bad))
        fail(lambda:check_package(bad),"qbootctl does not match its package hash")
        bad.unlink();bad.symlink_to(package)
        fail(lambda:check_package(bad),"not the expected plain")
        print("PASS .deb rejects maintainer script, changed binary digest and symlink input")

        collision=w/"exists";collision.mkdir()
        orig=b"sentinel collision\n";(collision/DEB).write_bytes(orig)
        hook=Path(__file__).with_name("package-overlay.sh")
        assert subprocess.run(["bash",str(hook),str(collision)]).returncode!=0
        assert (collision/DEB).read_bytes()==orig
        print("PASS full overlay refuses to clobber existing output")

if __name__=="__main__":
    if len(sys.argv)!=2: raise SystemExit("usage: test-integration.py VERIFIED_ARM64_PACKAGE")
    test(Path(sys.argv[1]).resolve(strict=True))

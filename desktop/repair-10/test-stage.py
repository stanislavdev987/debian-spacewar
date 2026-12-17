#!/usr/bin/python3 -IB
# SPDX-License-Identifier: MIT
"""Exercise all-or-nothing staging with a disposable mount move simulator."""
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest

SRC = Path(__file__).resolve().parent

class Stage(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="spacewar-init-stage-")
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.mount = self.dir / "mnt-tmpfs"
        self.root = self.dir / "root"
        self.bins = self.dir / "bin"
        self.inputs = self.dir / "payload"
        self.log = self.dir / "calls"
        for d in (self.root / "run", self.root / "etc/dconf/profile", self.bins, self.inputs):
            d.mkdir(parents=True)
        for file in ("gnome-native.conf", "native-defaults", "spacewar-swap", "start-native-gnome", "storage.conf"):
            shutil.copyfile(SRC / file, self.inputs / file)
        self.profile = self.root / "etc/dconf/profile/user"
        busybox = self.bins / "busybox"
        busybox.write_text('#!/bin/sh\nname=$1; shift; exec "/usr/bin/$name" "$@"\n')
        busybox.chmod(0o755)
        mount = self.bins / "mount"
        mount.write_text('''#!/bin/sh
printf '%s\\n' "$*" >>"$QA_LOG"
case "$1:$2" in
-t:tmpfs) [ "${QA_FAIL_MOUNT:-}" != 1 ];;
-o:move)
    [ "${QA_FAIL_MOVE:-}" != 1 ] || exit 31
    [ "$3" = "$QA_STAGE" ] && [ "$4" = "$QA_FINAL" ] || exit 33
    /usr/bin/rmdir "$4" && /usr/bin/mv -- "$3" "$4";;
*) exit 32;;
esac
''')
        mount.chmod(0o755)
        self.env = dict(PATH=f"{self.bins}:/usr/bin:/bin", LC_ALL="C",
                        QA_LOG=str(self.log), QA_STAGE=str(self.mount), QA_FINAL=str(self.root / "run"))
        # Changes in this fixture are limited to the two absolute initramfs
        # path constants; the function and shipped bytes are untouched.
        template = (SRC / "runtime-stage.sh").read_text()
        self.assertEqual(template.count("b=/bin/busybox\n"), 1)
        self.assertEqual(template.count("stage=/sw-gnome10-run\n"), 1)
        self.script = self.dir / "stage.sh"
        self.script.write_text(template.replace("b=/bin/busybox\n", f"b='{busybox}'\n")
                               .replace("stage=/sw-gnome10-run\n", f"stage='{self.mount}'\n"))

    def stage(self, **faults):
        return subprocess.run(["/bin/sh", "-ec", '. "$1"; stage_desktop_runtime "$2" "$3"', "stage",
                               str(self.script), str(self.root), str(self.inputs)],
                              env={**self.env, **faults}, capture_output=True)

    def test_success_complete_volatile_scope(self):
        self.assertEqual(self.stage().returncode, 0)
        base = self.root / "run"
        vol = base / "spacewar-gnome10"
        self.assertEqual((vol / "profile").read_bytes(),
                         b"user-db:user\nfile-db:/run/spacewar-gnome10/native-defaults\n")
        self.assertFalse(self.profile.exists())
        for name in ("start-native-gnome", "spacewar-swap"):
            self.assertEqual(stat.S_IMODE((vol/name).stat().st_mode), 0o755)
            self.assertEqual((vol/name).read_bytes(), (SRC/name).read_bytes())
        mask = base / r"systemd/user/app-spacewar\x2ddisplay\x2dinit@autostart.service"
        self.assertEqual(os.readlink(mask), "/dev/null")
        self.assertEqual(len(self.log.read_text().splitlines()), 2)

    def test_keeps_existing_system_policy(self):
        original = b"user-db:user\nsystem-db:company\nsystem-db:site\n"
        self.profile.write_bytes(original)
        self.assertEqual(self.stage().returncode, 0)
        self.assertEqual(self.profile.read_bytes(), original)
        self.assertEqual((self.root/"run/spacewar-gnome10/profile").read_bytes(),
                         original + b"\nfile-db:/run/spacewar-gnome10/native-defaults\n")

    def test_rejects_symlink_unsupported_or_oversized_configuration(self):
        target = self.dir / "external"
        target.write_text("user-db:user\n")
        self.profile.symlink_to(target)
        self.assertNotEqual(self.stage().returncode, 0)
        self.profile.unlink()
        for bad in ("service-db:keyfile/user\n", "system-db:managed\nuser-db:user\n", "#"*4097):
            self.profile.write_text(bad)
            self.assertNotEqual(self.stage().returncode, 0)
        self.assertFalse(self.log.exists())
        self.assertEqual(list((self.root/"run").iterdir()), [])

    def test_incomplete_copy_is_not_exposed(self):
        (self.inputs/"spacewar-swap").unlink()
        self.assertNotEqual(self.stage().returncode, 0)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        self.assertEqual(list((self.root/"run").iterdir()), [])

    def test_mount_fail_and_atomic_move_fail(self):
        for switch in ("QA_FAIL_MOUNT", "QA_FAIL_MOVE"):
            self.assertNotEqual(self.stage(**{switch:"1"}).returncode, 0)
            self.assertEqual(list((self.root/"run").iterdir()), [])
            shutil.rmtree(self.mount)

if __name__ == "__main__":
    unittest.main()

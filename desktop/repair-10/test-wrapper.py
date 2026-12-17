#!/usr/bin/python3 -IB
# SPDX-License-Identifier: MIT
"""Run a copied wrapper with harmless stand-ins for the two external commands."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

D=Path(__file__).resolve().parent


class Launch(unittest.TestCase):
    def case(self,account,initial):
        src=(D/"start-native-gnome").read_text()
        with tempfile.TemporaryDirectory(prefix="spacewar-wayland-qa-") as work:
            p=Path(work)
            a=p/"id"; b=p/"gnome-shell"
            a.write_text("#!/bin/sh\nprintf '%s\\n' \"$SWTEST_ACCOUNT\"\n")
            b.write_text("#!/usr/bin/python3\nimport os,json,sys\nprint(json.dumps([os.environ.get('DCONF_PROFILE'),sys.argv[1:]]))\n")
            for f in (a,b): f.chmod(0o755)
            copy=p/"start"
            copy.write_text(src.replace("/usr/bin/id",str(a)).replace("/usr/bin/gnome-shell",str(b)))
            ev={"PATH":"/usr/bin:/bin","LC_ALL":"C","SWTEST_ACCOUNT":account}
            if initial is not None:
                ev["DCONF_PROFILE"]=initial
            return json.loads(subprocess.check_output(["/bin/sh",str(copy),"--testarg","preserved"],env=ev))
    def test_gdm_profile_not_overwritten(self):
        self.assertEqual(self.case("Debian-gdm","gdm"),["gdm",["--testarg","preserved"]])
    def test_only_spacewar_gets_repaired_native_configuration(self):
        self.assertEqual(self.case("spacewar","prev"),["/run/spacewar-gnome10/profile",["--testarg","preserved"]])
    def test_other_users_unset_or_existing(self):
        self.assertEqual(self.case("not-spacewar",None),[None,["--testarg","preserved"]])
        self.assertEqual(self.case("another","custom"),["custom",["--testarg","preserved"]])


if __name__=="__main__":
    unittest.main()

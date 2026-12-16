#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Офлайн-проверка формата со стоковым shell-скриптом, без подключения телефона."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = (Path(__file__).resolve().parents[1] / "extras/probe/stock-power.sh").read_text()
DUMP = """Current Battery Service state:
  AC powered: false
  USB powered: true
  Wireless powered: false
  Dock powered: false
  Charge counter: 3812100
  status: 2
  health: 2
  present: true
  level: 83
  scale: 100
  voltage: 4082
  temperature: 305
  technology: PRIVATE
  name: PRIVATE
"""


class StockPower(unittest.TestCase):
    def probe(self, dump=DUMP, build="V3.2-260618-1045", full=True, fail=False):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            files = {"proc/uptime": "4207.89 9134.80", "dump": dump}
            if full:
                files.update({"sys/class/thermal/thermal_zone0/type": "cpu-0-2-usr",
                              "sys/class/thermal/thermal_zone0/temp": "39000",
                              "sys/class/thermal/thermal_zone1/type": "PRIVATE",
                              "sys/class/thermal/thermal_zone1/temp": "123456",
                              "sys/devices/system/cpu/cpufreq/policy0/scaling_governor": "schedutil",
                              "sys/devices/system/cpu/cpufreq/policy4/scaling_governor": "PRIVATE",
                              "sys/devices/system/cpu/cpufreq/policy7/scaling_cur_freq": "806400",
                              "sys/class/power_supply/battery/current_now": "-723000"})
            for name, val in files.items():
                p = d / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(val+"\n")
            mock = """
getprop() {
    case "$1" in
      ro.product.model) echo A063;;
      ro.product.device) echo Spacewar;;
      ro.build.display.id) echo "$BUILD";;
      *) exit 83;;
    esac
}
dumpsys() { [ "$*" = "battery" ] && cat dump; }
settings() { [ "$1" = "get" ] || exit 83; echo 12; }
"""
            s = mock + SCRIPT.replace("/sys/", "./sys/").replace("/proc/","./proc/")
            res = subprocess.run(["sh", "-s"], cwd=d, input=s, text=True,
                                 env={"BUILD": build, "PATH": "/bin:/usr/bin"},
                                 capture_output=True, timeout=5)
            self.assertNotIn("PRIVATE", res.stderr+res.stdout)
            self.assertEqual(res.returncode, 2 if fail else 0, res.stderr)
            if fail:
                self.assertEqual(res.stdout, "")
                return
            return json.loads(res.stdout)

    def test_numeric_fields(self):
        j = self.probe()
        self.assertEqual((j["uptime_s"], j["level"], j["ac"], j["usb"], j["current_uA"],
                          j["temp_dC"], j["voltage_mV"], j["charge_counter_uAh"]),
                         (4207, 83, 0, 1, -723000, 305, 4082, 3812100))
        self.assertEqual(j["cpufreq_kHz"]["policy0"]["governor"], "schedutil")
        self.assertEqual(j["cpufreq_kHz"]["policy7"]["cur"], 806400)
        self.assertEqual(j["thermal_mC"], {"cpu-0-2-usr":39000})

    def test_missing_sysfs(self):
        j = self.probe(full=False)
        self.assertIsNone(j["current_uA"])
        self.assertEqual(j["thermal_mC"], {})
        self.assertIsNone(j["gpu_Hz"])

    def test_unknown_build(self):
        self.probe(build="other", fail=True)

    def test_no_fake_measurements(self):
        for field in ("level: 1000", "level: -2", "level: 1.5", "level:  7", "level: PRIVATE", ""):
            with self.subTest(field=field):
                self.probe(DUMP.replace("level: 83",field), fail=True)
        for flag in ("(UPDATES STOPPED)", "(updates stopped)"):
            self.probe(flag+"\n"+DUMP, fail=True)

    def test_malformed_optional(self):
        j = self.probe(DUMP.replace("3812100", "PRIVATE").replace("305", "-").replace("USB powered: true", "USB powered: unknown"))
        self.assertIsNone(j["charge_counter_uAh"])
        self.assertIsNone(j["temp_dC"])
        self.assertIsNone(j["usb"])


if __name__ == "__main__":
    unittest.main()

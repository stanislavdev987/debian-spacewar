#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Офлайн. Никаких прав root, обращения к USB или блочным устройствам."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
POWER = REPO / "memory/usr/share/spacewar/power.py"
SWAP = REPO / "memory/usr/libexec/spacewar-swap"
SNAP = runpy.run_path(str(POWER))
SNAP["snapshot"].__globals__["gdm"] = lambda: "active"


class Sandbox(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.p = Path(td.name)
        self.sys, self.proc = self.p / "sys", self.p / "proc"
        self.put("sys/firmware/devicetree/base/compatible", "nothing,spacewar\0qcom,sm7325\0")
        self.put("sys/bus/platform/devices/1d84000.ufshc/clkscale_enable", "0")

    def put(self, rel, val):
        f = self.p / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(str(val))
        return f


class Power(Sandbox):
    def setUp(self):
        super().setUp()
        self.put("proc/sys/kernel/random/boot_id", "private-boot-id")
        self.put("proc/meminfo", "MemAvailable: 6000000 kB\n")
        self.put("proc/vmstat", "oom_kill 0\npswpout 2\n")
        self.put("proc/swaps", "Filename Type Size Used Priority\n/dev/zram0 partition 12582908 200 100\n"
                 "/.spacewar.swap file 16777212 0 10\n/secret ignored 1 1 1\n")
        self.put("sys/block/zram0/comp_algorithm", "zstd [lz4]")
        self.put("sys/block/zram0/mm_stat", "1234 422 8192")
        self.put("sys/block/zram0/disksize", 12288 << 20)
        self.b = "sys/class/power_supply/qcom-battmgr-bat/"
        for key, val in dict(status="Discharging", present=1, capacity=74, health="Good",
                             charge_counter=3390000, temp=355, current_now=-87000,
                             voltage_now=4192000,
                             serial_number="secret").items():
            self.put(self.b+key, val)
        self.put("sys/class/power_supply/qcom-battmgr-usb/online", 0)
        self.put("sys/class/power_supply/qcom-battmgr-wls/online", 0)
        self.put("sys/class/typec/port0/power_role", "[sink] source")
        self.put("sys/bus/i2c/drivers/fsa4480/1-0042/uevent", "secret")
        self.put("sys/class/net/wlan0/statistics/rx_bytes", 15)
        self.put("sys/class/net/wlan0/carrier", 1)
        self.put("sys/class/net/wlan0/address", "secret")
        self.put("sys/class/thermal/thermal_zone0/type", "cpu0-thermal")
        self.put("sys/class/thermal/thermal_zone0/temp", 58000)
        self.put("sys/class/thermal/thermal_zone0/trip_point_0_temp", 90000)
        self.put("sys/class/thermal/thermal_zone0/trip_point_0_type", "passive")
        self.put("sys/devices/system/cpu/cpufreq/policy0/scaling_governor", "schedutil")
        self.put("sys/devices/system/cpu/cpufreq/policy0/scaling_cur_freq", 600000)
        self.put("sys/power/suspend_stats/success", "0")

    def snap(self, second=0):
        s = SNAP["snapshot"](self.sys, self.proc)
        s["boottime_s"] = second
        return s

    def test_devices_pm_and_meter(self):
        self.put("sys/class/wakeup/wakeup9/name", "wlan-private-name-secret")
        self.put("sys/class/devfreq/3d00000.gpu/cur_freq", 180000000)
        def advance(x):
            self.put("sys/devices/system/cpu/cpu0/cpuidle/state1/time", x)
            self.put("sys/devices/system/cpu/cpufreq/policy0/stats/time_in_state", f"600000 {x}\n")
            self.put("sys/class/wakeup/wakeup9/event_count", x)
            self.put("sys/bus/platform/devices/1d84000.ufshc/power/runtime_suspended_time", x)
        advance(20)
        a = self.snap()
        self.assertNotIn("secret", json.dumps(a))
        self.assertEqual(a["gpu_hz"]["cur_freq"], 180000000)
        advance(57)
        b = self.snap(7200)
        d = SNAP["diff"](a,b,600)
        self.assertEqual(d["meter_avg_mW"], 300)
        self.assertEqual(d["cpuidle"]["cpu0_state1"]["time"], 37)
        self.assertEqual(d["policy_ticks_10ms"]["policy0_600000"], 37)
        self.assertEqual(d["wakeups"]["wakeup9_wlan"]["event_count"], 37)
        self.assertEqual(d["runtime_ms"]["ufs"]["runtime_suspended_time"], 37)
        for val in (0,-1,float("inf"),float("nan")):
            with self.assertRaises(ValueError):
                SNAP["diff"](a,b,val)
        self.assertIsNone(SNAP["diff"](a,b)["meter_avg_mW"])

    def test_idle_2h(self):
        a = self.snap()
        self.assertNotIn("secret", json.dumps(a))
        self.assertNotIn("private-boot-id", json.dumps(a))
        self.assertFalse(a["warnings"])
        self.assertEqual(a["memory"]["zram_used_bytes"], 8192)
        self.assertEqual(a["memory"]["swaps"]["/dev/zram0"]["priority"], 100)
        self.assertEqual(a["memory"]["swaps"]["/.spacewar.swap"]["priority"], 10)
        self.put(self.b+"capacity", 69)
        self.put("sys/class/net/wlan0/statistics/rx_bytes", 150)
        b = self.snap(7200)
        d = SNAP["diff"](a,b)
        self.assertEqual(d["change_pp_per_hour"], -2.5)
        self.assertEqual(d["network_bytes"]["wifi"]["rx"], 135)
        self.assertEqual(d["suspend"], {"success": 0, "fail": None})
        self.assertFalse(d["warnings"])
        files = [self.put("before", json.dumps(a)), self.put("after", json.dumps(b))]
        cli = sp.check_output(["/usr/bin/python3", "-I", "-B", POWER, "--compare", *files])
        self.assertEqual(d, json.loads(cli))

    def test_pressure_counters(self):
        def set_total(what, n):
            self.put("proc/pressure/"+what, f"some avg10=0.01 avg60=0.00 avg300=0.00 total={n}\n")
        set_total("cpu", 100)
        set_total("memory", 59864)
        a = self.snap()
        set_total("cpu", 200)
        set_total("memory", 0)
        set_total("io", 12901)
        self.assertEqual(SNAP["diff"](a,self.snap(7200))["psi_us"],
                         dict(cpu_some=100, memory_some=None, io_some=None))

    def test_charge_short_no_extrapolation(self):
        self.put("sys/class/power_supply/qcom-battmgr-usb/online", 1)
        self.put(self.b+"status", "Charging")
        self.put(self.b+"current_now", 1100000)
        a = self.snap()
        self.put(self.b+"capacity", 76)
        self.put(self.b+"current_now", 800000)
        d = SNAP["diff"](a,self.snap(180))
        self.assertIsNone(d["change_pp_per_hour"])
        self.assertEqual(d["change_pp"], 2)
        self.assertEqual(d["current_endpoints_uA"], [1100000, 800000])

    def test_usb_is_not_charge(self):
        self.put("sys/class/power_supply/qcom-battmgr-usb/usb_type", "[C] PD PD_PPS")
        self.assertIsNone(self.snap()["usb"]["usb_type"])
        self.put("sys/class/power_supply/qcom-battmgr-usb/online", 1)
        before = self.snap()
        self.assertEqual(before["usb"]["usb_type"],"C")
        self.put("sys/class/power_supply/qcom-battmgr-usb/usb_type", "C PD [PD_PPS]")
        after = self.snap(60)
        self.assertEqual(after["usb"]["usb_type"],"PD_PPS")
        self.assertIn("Изменился тип подключения USB", SNAP["diff"](before,after)["warnings"])
        self.assertTrue(any("USB" in s for s in self.snap()["warnings"]))

    def test_raw_battery_preflight_and_cli_exit(self):
        def run(*argv):
            with contextlib.redirect_stdout(io.StringIO()) as stdout:
                with patch.dict(SNAP["main"].__globals__, snapshot=self.snap):
                    with patch("sys.argv", [str(POWER), *argv]):
                        code = SNAP["main"]()
            return code, json.loads(stdout.getvalue())

        for temp, voltage in ((100, 3500000), (400, 4500000), (280, 4192000)):
            self.put(self.b+"temp", temp)
            self.put(self.b+"voltage_now", voltage)
            code, out = run("--check-build")
            self.assertEqual(code, 0)
            self.assertEqual(out["battery"]["temp"], temp)
            self.assertEqual(out["battery"]["voltage_now"], voltage)
            self.assertEqual(run("--check-performance")[0], 0)

        for key, good, invalid in (
            ("temp", 280, (None, "bad", -10, 0, 99, 401, 500)),
            ("voltage_now", 4192000, (None, "bad", -1, 0, 4192, 3499999, 4500001)),
            ("status", "Discharging", (None, "Unknown")),
        ):
            for bad in invalid:
                with self.subTest(key=key, bad=bad):
                    p = self.p/(self.b+key)
                    if bad is None:
                        p.unlink(missing_ok=True)
                    else:
                        p = self.put(self.b+key, bad)
                    raw = None if bad == "bad" else bad
                    code, snap = run()
                    self.assertEqual(code, 0)  # diagnostics remain available
                    self.assertEqual(snap["battery"][key], raw)
                    self.assertEqual(snap["battery"]["current_now"], -87000)
                    self.assertTrue(snap["warnings"])
                    self.assertEqual(run("--check-build")[0], 2)
                    self.assertEqual(run("--check-performance")[0], 2)
                    self.put(self.b+key, good)

    def test_partial_power_sensor_and_missing_mux(self):
        self.put(self.b+"capacity", "bad")
        (self.sys/"class/typec/port0").rename(self.sys/"class/typec/another")
        self.put("sys/class/thermal/thermal_zone0/temp", 90000)
        s = self.snap()
        self.assertGreaterEqual(len(s["warnings"]), 3)
        self.assertTrue(any("passive" in issue for issue in s["warnings"]))
        self.assertIsNone(SNAP["diff"](s,self.snap(7200))["change_pp"])

    def test_missing_cooling_signals_and_swap(self):
        self.put("sys/class/thermal/thermal_zone0/temp", "-")
        self.put("proc/swaps", "Filename Type Size Used Priority\n")
        self.put("sys/bus/platform/devices/1d84000.ufshc/clkscale_enable", "1")
        self.assertGreaterEqual(len(self.snap()["warnings"]), 4)

    def test_reject_cross_boot_and_reversed(self):
        a, b = self.snap(), self.snap(1)
        with self.assertRaises(ValueError):
            SNAP["diff"](b,a)
        b["session"] = "another"
        with self.assertRaises(ValueError):
            SNAP["diff"](a,b)

    def test_connection_change(self):
        a = self.snap()
        self.put("sys/class/net/wlan0/carrier", 0)
        self.put("sys/class/power_supply/qcom-battmgr-usb/online", 1)
        self.put(self.b+"status", "Charging")
        d = SNAP["diff"](a, self.snap(7200))
        self.assertNotIn("wifi", d["network_bytes"])
        self.assertTrue(any("интерфейсов" in w for w in d["warnings"]))
        self.assertTrue(any("питания" in w for w in d["warnings"]))

    def test_refuse_other_board(self):
        self.put("sys/firmware/devicetree/base/compatible", "notnothing,spacewar\0")
        with self.assertRaises(ValueError):
            self.snap()


class Memory(Sandbox):
    """Фикстура заменяет только пути и измерительные команды в копии скрипта."""
    def setUp(self):
        super().setUp()
        self.put("etc/spacewar-memory", "DISK_MIB=16\nPRIORITY=10\n")
        self.put("dev/sda1", "")
        self.dev = self.put("sys/devices/platform/1d84000.ufshc/block/sda/sda1/partition", 1).parent
        (self.dev/"uevent").write_text("PARTNAME=userdata\n")
        (self.sys/"dev/block").mkdir(parents=True)
        (self.sys/"dev/block/8:1").symlink_to(self.dev)
        self.file = self.p/".spacewar.swap"
        self.mark = self.p/"etc/spacewar-grow-userdata"
        self.events = self.p/"trace"
        self.events.touch()
        self.put("run/.fixture", "")
        self.put("sys/fs/ext4/sda1/errors_count", 0)
        self.put("sys/devices/platform/1d84000.ufshc/block/sda/sda1/ro", 0)
        (self.dev/"holders").mkdir()
        self.blocks = self.put("current-blocks", 2097152)
        for k, v in [('type','Battery'), ('present','1'), ('health','Good'),
                     ('capacity','70'), ('temp','251'), ('voltage_now','4100000'), ('status','Charging')]:
            self.put("sys/class/power_supply/qcom-battmgr-bat/"+k, v)
        self.put("sys/class/power_supply/qcom-battmgr-usb/online", 1)
        code = SWAP.read_text()
        # Не запускать настоящий swapon, resize2fs, blkid или делать что-либо вне песочницы.
        for anchor in ('"/dev/', "/sys/", "/etc/", "/.spacewar", "/run/"):
            code = code.replace(anchor, '"'+str(self.p)+anchor[1:] if anchor.startswith('"') else str(self.p)+anchor)
        code = code.replace('[[ -b $root', '[[ -f $root')
        code = code.replace('== 0:644:', f'== {os.geteuid()}:644:')
        code = code.replace('== "0:600:', f'== "{os.geteuid()}:600:')
        self.execfile = self.put("test.sh", r'''
findmnt() { echo "${MOUNT:-8:1 ext4 / rw,noatime}"; }
blockdev() { echo "${PART_BYTES:-242889863168}"; }
sync() { :; }
dumpe2fs() {
    printf 'Filesystem state: %s\nBlock size: 4096\nBlock count: %s\nFilesystem features: extent metadata_csum\n'         "${EXT4_STATE:-clean}" "$(cat "$BLOCKS")"
}
lsblk() { echo '8:1'; }
blkid() { echo 'SPACEDEB13'; }
df() { echo "${FREE:-10737418240}"; }
resize2fs() {
    echo grow >> "$TRACE"
    [[ "$FAIL" != grow ]] || return 1
    [[ "$2" == 59299283 ]] || return 2
    printf '%s\n' "${POST_BLOCKS:-59299283}" >"$BLOCKS"
}
fallocate() { echo allocate >> "$TRACE"; truncate -s "$2" "$3"; }
mkswap() { echo format >> "$TRACE"; [[ "$FAIL" != format ]]; }
swapon() {
    if [[ "$1" == --noheadings ]]; then echo "$ACTIVE"; return 0; fi
    echo "enable $2" >> "$TRACE"
}
''' + code)
        self.assertNotIn('[[ -b $root', code)

    def run_isolated(self, ok=True, expected_returncode=None, **args):
        conf = {"PATH":"/usr/bin:/bin", "TRACE":str(self.events), "FAIL":"", "ACTIVE":"",
                "BLOCKS":str(self.blocks)}
        proc = sp.run(["bash", self.execfile], cwd=self.p, env={**conf, **args},
                      capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode == 0, ok, proc.stderr)
        if expected_returncode is not None:
            self.assertEqual(proc.returncode, expected_returncode, proc.stderr)
        return self.events.read_text().splitlines()

    def test_growth_disabled_swap(self):
        self.put("etc/spacewar-memory", "DISK_MIB=0\nPRIORITY=10\n")
        self.mark.touch(mode=0o644)
        self.mark.chmod(0o644)
        self.assertEqual(self.run_isolated(), ["grow"])
        self.assertFalse(self.mark.exists())
        self.assertFalse(self.file.exists())

    def test_already_active(self):
        self.assertEqual(self.run_isolated(), ["allocate", "format", "enable 10"])
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.events.write_text("")
        self.assertEqual(self.run_isolated(ACTIVE=f"{self.file} 10"), [])
        self.assertEqual(self.run_isolated(False,ACTIVE=f"{self.file} 5"), [])

    def test_growth_error(self):
        self.mark.touch(mode=0o644)
        self.mark.chmod(0o644)
        self.assertEqual(self.run_isolated(False,FAIL="grow"), ["grow"])
        self.assertTrue(self.mark.exists())
        self.assertTrue((self.p/"etc/spacewar-growth-in-progress").exists())
        self.events.write_text("")
        self.assertEqual(self.run_isolated(False), [])

    def test_growth_swap_and_repeat(self):
        self.mark.touch(mode=0o644)
        self.mark.chmod(0o644)
        userfile = self.put("home/spacewar/example", "data")
        self.assertEqual(self.run_isolated(), ["grow", "allocate", "format", "enable 10"])
        self.assertFalse(self.mark.exists())
        self.assertFalse((self.p/"etc/spacewar-growth-in-progress").exists())
        self.assertEqual(userfile.read_text(), "data")
        self.events.write_text("")
        self.assertEqual(self.run_isolated(ACTIVE=f"{self.file} 10"), [])

    def test_missing_or_damaged_power(self):
        self.mark.touch(mode=0o644)
        self.mark.chmod(0o644)
        for key, value in [('capacity','0'),('capacity','101'),('temp','39999'),
                           ('present','0'),('health','Unknown'),('voltage_now','-1'),('status','Discharging')]:
            path = self.sys/"class/power_supply/qcom-battmgr-bat"/key
            orig = path.read_text()
            path.write_text(value)
            with self.subTest(key=key):
                self.assertEqual(self.run_isolated(False, expected_returncode=75), [])
            path.write_text(orig)
        self.put("sys/class/power_supply/qcom-battmgr-usb/online", 0)
        self.assertEqual(self.run_isolated(False, expected_returncode=75), [])
        self.assertTrue(self.mark.exists())
        self.assertFalse((self.p/"etc/spacewar-growth-in-progress").exists())

    def test_new_swap_waits_for_power_but_existing_one_does_not(self):
        self.assertEqual(self.run_isolated(), ["allocate", "format", "enable 10"])
        self.events.write_text("")
        self.put("sys/class/power_supply/qcom-battmgr-bat/capacity", 0)
        self.assertEqual(self.run_isolated(ACTIVE=f"{self.file} 10"), [])

    def test_never_retry_partial_growth(self):
        self.mark.touch(mode=0o644)
        self.mark.chmod(0o644)
        self.assertEqual(self.run_isolated(False, POST_BLOCKS='4000000'), ["grow"])
        self.events.write_text("")
        self.assertEqual(self.run_isolated(False), [])
        self.assertTrue(self.mark.exists())

    def test_wrong_size_or_ext4_state(self):
        self.mark.touch(mode=0o644)
        self.mark.chmod(0o644)
        self.assertEqual(self.run_isolated(False, PART_BYTES='242889859072'), [])
        self.assertEqual(self.run_isolated(False, EXT4_STATE="clean with errors"), [])
        self.assertEqual(self.run_isolated(False, MOUNT="8:1 ext4 /bind rw,noatime"), [])
        self.put("sys/fs/ext4/sda1/errors_count", 1)
        self.assertEqual(self.run_isolated(False), [])
        self.assertTrue(self.mark.exists())

    def test_full_size_with_old_marker(self):
        self.mark.touch(mode=0o644)
        self.mark.chmod(0o644)
        self.blocks.write_text("59299283\n")
        self.assertEqual(self.run_isolated(), ["allocate", "format", "enable 10"])
        self.assertFalse(self.mark.exists())

    def test_concurrent_lock(self):
        import fcntl
        with (self.p/"run/spacewar-swap.lock").open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            self.assertEqual(self.run_isolated(False), [])

    def test_wrong_ufs_volume(self):
        (self.dev/"uevent").write_text("PARTNAME=boot_a")
        self.mark.touch()
        self.assertEqual(self.run_isolated(False), [])

    def test_no_free_space(self):
        self.assertEqual(self.run_isolated(False,FREE=str(4100 << 20)), [])

    def test_failure_after_alloc(self):
        self.assertEqual(self.run_isolated(False,FAIL="format"), ["allocate","format"])
        self.assertFalse(self.file.exists())
        self.assertFalse(list(self.p.glob(".spacewar-swap.*")))

    def test_ufs_rule_race(self):
        scale = self.put("sys/bus/platform/devices/1d84000.ufshc/clkscale_enable", "1")
        self.run_isolated()
        self.assertEqual(scale.read_text().strip(), "0")

    def test_usb_named_userdata_must_not_grow(self):
        usb = self.p/"sys/devices/usb1/sda1"
        usb.parent.mkdir()
        self.dev.rename(usb)
        link = self.sys/"dev/block/8:1"
        link.unlink()
        link.symlink_to(usb)
        self.mark.touch()
        self.assertEqual(self.run_isolated(False), [])
        self.mark.unlink()
        self.assertEqual(self.run_isolated(), ["allocate","format","enable 10"])

    def test_bad_links_and_mode(self):
        self.file.symlink_to(self.p/"missing")
        self.assertEqual(self.run_isolated(False), [])
        self.file.unlink()
        self.mark.symlink_to(self.p/"missing")
        self.assertEqual(self.run_isolated(False), [])
        self.mark.unlink()
        self.file.touch(mode=0o644)
        self.assertEqual(self.run_isolated(False), [])

    def test_invalid_priorities(self):
        self.put("etc/spacewar-memory", "DISK_MIB=16\nPRIORITY=-5\n")
        self.assertEqual(self.run_isolated(False), [])


class Driver(unittest.TestCase):
    def test_id_read_policy(self):
        # Извлекаем именно C-функцию из патча, не её модель на Python.
        patch = (REPO/"kernel/ports/0063-spacewar-fsa4480-id-retry.patch").read_text()
        added = "\n".join(s[1:] for s in patch.splitlines() if s.startswith("+"))
        start = added.index("static int fsa4480_read_id(")
        helper = added[start:added.index("\n}", start)+2]
        stub = r"""
#include <errno.h>
#include <assert.h>
#include <string.h>
#define EPROBE_DEFER 517
#define FSA4480_DEVICE_ID 0
struct i2c_client { int addr; };
struct fsa4480 { struct i2c_client *client; void *regmap; };
static int match, count, delays, result, faults;
static int of_machine_is_compatible(const char *s) {
    assert(!strcmp(s,"nothing,spacewar"));
    return match;
}
static void msleep(int value) { assert(value == 50); delays++; }
static int regmap_read(void *reg, int id, unsigned int *val) {
    assert(!reg && !id);
    if (++count <= faults) return result;
    *val = 42; return 0;
}
"""
        main = r"""
int main(void) {
    int errors[] = {-EIO,-EREMOTEIO,-ENXIO,-ETIMEDOUT,-EAGAIN};
    struct i2c_client client = { .addr = 0x42 };
    struct fsa4480 dev = { .client = &client };
    unsigned int id;
    match = 1;
    for (int e = 0; e < 5; e++) {
        result = errors[e];
        for (faults = 0; faults <= 20; faults++) {
            id = count = delays = 0;
            int rc = fsa4480_read_id(&dev,&id);
            if (faults < 20) {
                assert(!rc && count == faults + 1 && delays == faults && id == 42);
            } else {
                assert(rc == -EPROBE_DEFER && count == 20 && delays == 19 && !id);
            }
        }
    }
    result = -EINVAL; faults = 1;
    count = delays = 0; assert(fsa4480_read_id(&dev,&id) == -EINVAL && count == 1 && !delays);
    match = 0;
    count = delays = 0; assert(fsa4480_read_id(&dev,&id) == -ENODEV && count == 1 && !delays);
    match = 1; client.addr = 0x43;
    count = delays = 0; assert(fsa4480_read_id(&dev,&id) == -ENODEV && count == 1 && !delays);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)/"test"
            sp.run(["cc", "-Wall", "-Wextra", "-Werror", "-std=c11",
                    "-x", "c", "-", "-o", out], input=stub+helper+main, text=True, check=True)
            sp.run([out], check=True)


if __name__ == "__main__":
    unittest.main()

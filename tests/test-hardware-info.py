#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline contract tests for the read-only Spacewar hardware inventory."""
from pathlib import Path
import os, runpy, tempfile

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "hw" / "spacewar-hardware"

def put(base, name, value):
    item = base / name.lstrip("/")
    item.parent.mkdir(parents=True, exist_ok=True)
    item.write_text(value)

def main():
    compile(SCRIPT.read_text(), str(SCRIPT), "exec")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        put(base, "/sys/firmware/devicetree/base/model", "Nothing Phone (1)\0")
        put(base, "/sys/firmware/devicetree/base/compatible", "qcom,sm7325\0nothing,spacewar\0")
        put(base, "/sys/devices/soc0/soc_id", "475")
        put(base, "/sys/devices/soc0/revision", "1.0")
        put(base, "/proc/meminfo", "MemTotal:       8192000 kB\nMemAvailable:   4096000 kB\n")
        put(base, "/proc/swaps", "Filename\tType\tSize\tUsed\tPriority\n")
        put(base, "/proc/stat", "cpu0 100 0 100 800 0 0 0 0\n")
        for cpu_id in (0, 3, 4, 7):
            put(base, f"/sys/devices/system/cpu/cpu{cpu_id}/online", "1")
            put(base, f"/sys/devices/system/cpu/cpu{cpu_id}/cpufreq/scaling_cur_freq", "1800000")
            put(base, f"/sys/devices/system/cpu/cpu{cpu_id}/cpufreq/scaling_min_freq", "300000")
            put(base, f"/sys/devices/system/cpu/cpu{cpu_id}/cpufreq/scaling_max_freq", "2400000")
        put(base, "/sys/class/net/wlan0/wireless", "")
        put(base, "/sys/class/net/wlan0/device/of_node/compatible", "qcom,wcn6750-wifi\0")
        put(base, "/sys/class/power_supply/BAT0/voltage_now", "4080000")
        put(base, "/sys/class/power_supply/BAT0/current_now", "-1000000")
        put(base, "/sys/class/power_supply/BAT0/power_now", "-4080000")
        put(base, "/etc/os-release", "ID=debian\nVERSION_ID=13\n")
        put(base, "/sys/class/power_supply/BAT0/type", "Battery")
        put(base, "/sys/class/power_supply/BAT0/capacity", "80")
        old = os.environ.get("SPACEWAR_SYSROOT")
        os.environ["SPACEWAR_SYSROOT"] = str(base)
        try:
            mod = runpy.run_path(str(SCRIPT))
            data = mod["inventory"]()
            assert data["identity"]["device"] == "A063"
            assert data["identity"]["soc"]["soc_id"] == "475"
            assert data["memory"]["physical_bytes"] == 8192000 * 1024
            assert data["battery"][0]["capacity"] == "80"
            assert data["battery"][0]["power_now_calculated_uw"] == -4080000
            assert data["battery"][0]["power_now_consistent"] is True
            assert data["cpu"]["cpus"][0]["core_type"] == "Cortex-A55"
            assert data["cpu"]["cpus"][2]["core_type"] == "Cortex-A78"
            assert data["cpu"]["topology"]["layout"] == "4+3+1"
            assert data["wifi"][0]["model"] == "Qualcomm FastConnect 6900 / WCN6750"
            assert data["nvmem"] == []
            safe = mod["redact"]({"imei": "123", "nested": {"mac": "aa"}})
            assert safe == {"imei": None, "nested": {"mac": None}}
        finally:
            if old is None: os.environ.pop("SPACEWAR_SYSROOT", None)
            else: os.environ["SPACEWAR_SYSROOT"] = old
    print("spacewar hardware inventory contract: OK")

if __name__ == "__main__":
    main()

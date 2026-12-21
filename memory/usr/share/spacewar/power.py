#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Одиночный снимок / сравнение двух снимков A063. Нет опроса в фоне."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path


def read(path):
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return None


def number(path):
    s = read(path)
    return int(s) if s and re.fullmatch(r"-?\d{1,20}", s) else None


def values(base, *names):
    return {name: number(base / name) for name in names}


def gdm():
    try:
        p = subprocess.run(["/usr/bin/systemctl", "show", "-P", "ActiveState",
                            "display-manager.service"], timeout=4, capture_output=True,
                           text=True, stdin=subprocess.DEVNULL)
        return p.stdout.strip() if not p.returncode else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def power_supply(sysfs):
    root = sysfs / "class/power_supply"
    bat = root / "qcom-battmgr-bat"
    fields = values(bat, "present", "capacity", "temp", "voltage_now",
                    "current_now", "charge_counter")
    fields.update(status=read(bat/"status"), health=read(bat/"health"))
    usb = root / "qcom-battmgr-usb"
    wired = values(usb, "online", "voltage_now", "current_now", "voltage_max", "current_max")
    # Brackets indicate the selected type. Others only advertise capability.
    selected = re.findall(r"\[([A-Za-z0-9_]+)\]", read(usb/"usb_type") or "")
    wired["usb_type"] = selected[0] if wired["online"] == 1 and len(selected) == 1 else None
    wireless = values(root/"qcom-battmgr-wls", "online", "voltage_now", "current_now")
    port = sysfs / "class/typec/port0"
    wired.update(port0=port.is_dir(), power_role=read(port/"power_role"),
                 operation=read(port/"power_operation_mode"))
    mux = sysfs / "bus/i2c/drivers/fsa4480"
    wired["mux_bound"] = any(mux.glob("*-0042"))
    return fields, wired, wireless


def thermal(sysfs):
    samples = {}
    warnings = []
    for z in sorted((sysfs/"class/thermal").glob("thermal_zone*")):
        name = read(z/"type")
        if not name or not re.fullmatch(r"[a-zA-Z0-9._-]{1,60}", name):
            continue
        temp = number(z/"temp")
        samples[name] = temp
        if temp is None:
            continue
        for path in z.glob("trip_point_*_temp"):
            trip = number(path)
            kind = read(path.with_name(path.name[:-4]+"type"))
            if kind in {"passive", "hot", "critical"} and trip and trip > 0 and temp >= trip:
                warnings.append(f"{name}: {kind}, {temp} >= {trip} м°C")
    return samples, sorted(warnings)


def counters(net):
    # Это активность интерфейсов, не тип подключения или сумма уникальных байтов.
    result = {}
    for d in net.iterdir() if net.is_dir() else ():
        if (d/"wireless").is_dir() or d.name.startswith(("wl", "wlan")):
            key = "wifi"
        elif d.name.startswith(("rmnet", "wwan", "wwp")):
            key = "cellular"
        else:
            continue
        group = result.setdefault(key, {"interfaces": 0, "carrier": 0, "rx": 0, "tx": 0})
        group["interfaces"] += 1
        if number(d/"carrier") == 1:
            group["carrier"] += 1
        for field in ("rx", "tx"):
            n = number(d/"statistics"/(field+"_bytes"))
            if n is None or group[field] is None:
                group[field] = None
            else:
                group[field] += n
    return result


def memory(sysfs, proc):
    info = {}
    for line in (read(proc/"meminfo") or "").splitlines():
        bits = line.split()
        if len(bits) == 3 and bits[0] in ("MemAvailable:", "SwapFree:", "SwapTotal:"):
            info[bits[0][:-1]] = int(bits[1])
    for line in (read(proc/"vmstat") or "").splitlines():
        k, _, n = line.partition(" ")
        if k in {"oom_kill", "pswpin", "pswpout"}:
            info[k] = int(n)
    swaps = {}
    for line in (read(proc/"swaps") or "").splitlines()[1:]:
        data = line.split()
        if len(data) == 5 and data[0] in {"/dev/zram0", "/.spacewar.swap"}:
            swaps[data[0]] = dict(zip(("size_KiB", "used_KiB", "priority"), map(int, data[2:])))
    zram = sysfs/"block/zram0"
    info["swaps"] = swaps
    info["zram_size_bytes"] = number(zram/"disksize")
    algo = read(zram/"comp_algorithm")
    info["lz4"] = "[lz4]" in algo if algo else None
    stat = (read(zram/"mm_stat") or "").split()
    if len(stat) >= 3:
        info["zram_used_bytes"] = int(stat[2])
    return info


def pressure(proc):
    total = {}
    for kind in ("cpu", "io", "memory"):
        for line in (read(proc/"pressure"/kind) or "").splitlines():
            match = re.fullmatch(r"(some|full) .* total=(\d+)", line)
            if match:
                total[f"{kind}_{match[1]}"] = int(match[2])
    return total



def device_stats(sysfs):
    # Никаких имён пользовательских устройств, сетей, приложений или IRQ.
    results, idle, freq, wake = {}, {}, {}, {}
    for label, unit in {
        "ufs": "1d84000.ufshc", "ipa": "1e40000.ipa", "gpu": "3d00000.gpu",
        "wifi": "17a10040.wifi", "display": "ae00000.display-subsystem", "dsi": "ae94000.dsi",
        "usb1": "a600000.usb", "usb2": "8c00000.usb", "modem": "4080000.remoteproc",
        "audio": "3700000.remoteproc", "wpss": "8a00000.remoteproc"
    }.items():
        power = sysfs/"bus/platform/devices"/unit/"power"
        if power.is_dir():
            results[label] = dict(values(power, "runtime_active_time", "runtime_suspended_time"),
                                  status=read(power/"runtime_status"), control=read(power/"control"))
    cpu = sysfs/"devices/system/cpu"
    for state in cpu.glob("cpu[0-9]*/cpuidle/state[0-9]*"):
        k = state.parent.parent.name + "_" + state.name
        idle[k] = values(state, "usage", "time")
    for p in (cpu/"cpufreq").glob("policy[0-9]*"):
        for line in (read(p/"stats/time_in_state") or "").splitlines():
            if re.fullmatch(r"\d+ +\d+", line):
                k, t = line.split()
                freq[p.name+"_"+k] = int(t)
    for src in (sysfs/"class/wakeup").glob("wakeup[0-9]*"):
        # Группировка по номеру ядра в пределах загрузки. Название наружу не отдаём.
        name = (read(src/"name") or "").lower()
        kind = next((k for k in ("wlan", "ath11k", "wifi", "bluetooth", "rtc", "usb",
                                  "modem", "ipa", "ufs", "batt", "pmic", "adsp", "gpu",
                                  "powerkey", "touch") if k in name), "other")
        wake[src.name+"_"+kind] = values(src, "event_count", "wakeup_count", "active_count",
                                         "total_time_ms")
    gpu = {}
    for d in (sysfs/"class/devfreq").glob("3d00000.*"):
        gpu = dict(values(d, "cur_freq", "min_freq", "max_freq"), governor=read(d/"governor"))
        break
    return dict(runtime_pm=results, cpuidle=idle, cpu_time=freq, wakeups=wake, gpu_hz=gpu)


def instrument(energy_mwh, sec):
    if energy_mwh is None:
        return None
    if not 0 < energy_mwh < float("inf") or not 0 < sec < float("inf"):
        raise ValueError("Нужна положительная энергия измерителя за весь интервал")
    average = energy_mwh * 3600 / sec
    if not average < float("inf"):
        raise ValueError("Ошибка диапазона измерения")
    return round(average, 2)


def snapshot(sysfs=Path("/sys"), proc=Path("/proc")):
    compatible = read(sysfs/"firmware/devicetree/base/compatible") or ""
    if "nothing,spacewar" not in compatible.split("\0"):
        raise ValueError("Нужен работающий Debian на Nothing Phone (1)")
    boot = read(proc/"sys/kernel/random/boot_id")
    if not boot:
        raise ValueError("Нельзя различить сеансы загрузки")
    bat, wired, wls = power_supply(sysfs)
    zones, issues = thermal(sysfs)
    if bat["present"] != 1 or bat["capacity"] is None or not 0 <= bat["capacity"] <= 100:
        issues.append("Нет достоверного уровня заряда")
    if bat["health"] != "Good":
        issues.append("Нет подтверждения исправности АКБ")
    # Local preflight window for heavy workloads, not a PMIC limit. Same
    # temperature/voltage bounds as the project's guarded ext4 growth.
    if bat["temp"] is None or not 100 <= bat["temp"] <= 400:
        issues.append("Для нагрузки нужна проверенная температура АКБ 10–40 °C")
    if bat["voltage_now"] is None or not 3500000 <= bat["voltage_now"] <= 4500000:
        issues.append("Для нагрузки нужно проверенное напряжение АКБ 3,5–4,5 В")
    if bat["status"] not in {"Charging", "Discharging", "Full", "Not charging"}:
        issues.append("Неизвестный режим аккумулятора")
    if not any(k.startswith("cpu") and t is not None for k, t in zones.items()):
        issues.append("Нет температуры CPU")
    if not wired["mux_bound"] or not wired["port0"]:
        issues.append("Проверьте FSA4480, UCSI, ADSP и USB-C")
    if wired["online"] == 1 and bat["status"] not in {"Charging", "Full"}:
        issues.append("Питание USB есть, но заряд АКБ не подтверждён")
    base = sysfs/"bus/platform/devices"
    scale = number(base/"1d84000.ufshc/clkscale_enable")
    if scale != 0:
        issues.append("Защита UFS от переключения частоты не подтверждена")
    policies = {}
    for path in sorted((sysfs/"devices/system/cpu/cpufreq").glob("policy*")):
        policies[path.name] = values(path, "scaling_cur_freq", "scaling_max_freq")
        policies[path.name].update(governor=read(path/"scaling_governor"),
                                   driver=read(path/"scaling_driver"))
    if not policies:
        issues.append("Нет политик CPUFreq")
    # /proc/uptime и CLOCK_BOOTTIME, в отличие от CLOCK_MONOTONIC, включают сон.
    mem = memory(sysfs, proc)
    if mem["lz4"] is not True or "/dev/zram0" not in mem["swaps"]:
        issues.append("Не подтверждён swap на LZ4 ZRAM")
    if "/.spacewar.swap" not in mem["swaps"]:
        issues.append("Нет резервного дискового swap")
    return dict(**device_stats(sysfs), schema=1, session=hashlib.sha256(boot.encode()).hexdigest()[:16],
                boottime_s=time.clock_gettime(time.CLOCK_BOOTTIME), gdm=gdm(),
                battery=bat, usb=wired, wireless=wls, thermal_mC=zones,
                cpufreq_kHz=policies, memory=mem, psi_us=pressure(proc),
                ufs_scale=scale, ipa_control=read(base/"1e40000.ipa/power/control"),
                network=counters(sysfs/"class/net"), warnings=issues,
                suspend=values(sysfs/"power/suspend_stats", "success", "fail"),
                panel=[values(d, "actual_brightness", "max_brightness", "bl_power")
                       for d in sorted((sysfs/"class/backlight").glob("*"))])


def diff(a, b, meter_mwh=None):
    if (a["schema"] != 1 or b["schema"] != 1 or not a["session"]
            or a["session"] != b["session"]):
        raise ValueError("Сравнивайте только снимки одной загрузки")
    sec = b["boottime_s"] - a["boottime_s"]
    if not 0 < sec < float("inf"):
        raise ValueError("Неверный порядок снимков")
    def delta(d1, d2, k, monotonic=False):
        x, y = d1.get(k), d2.get(k)
        if isinstance(x, int) and isinstance(y, int) and (not monotonic or y >= x):
            return y - x
        return None
    ca, cb = a["battery"], b["battery"]
    d = delta(ca, cb, "capacity")
    if d is not None and not (0 <= ca["capacity"] <= 100 and 0 <= cb["capacity"] <= 100
                              and ca["present"] == cb["present"] == 1):
        d = None
    warns = sorted(set(a["warnings"] + b["warnings"]))
    n = {}
    for typ in ("wifi", "cellular"):
        first, last = a["network"].get(typ, {}), b["network"].get(typ, {})
        if any(first.get(k) != last.get(k) for k in ("interfaces", "carrier")):
            warns.append("Изменился состав сетевых интерфейсов: " + typ)
            continue
        if first and last:
            n[typ] = {k: delta(first, last, k, True) for k in ("rx", "tx")}
    if a["gdm"] != b["gdm"]:
        warns.append("Изменился режим рабочего стола")
    if any(a[k]["online"] != b[k]["online"] for k in ("usb", "wireless")) or ca["status"] != cb["status"]:
        warns.append("Изменился режим питания")
    if a["usb"].get("usb_type") != b["usb"].get("usb_type"):
        warns.append("Изменился тип подключения USB")
    if ca["status"] not in {"Charging", "Discharging", "Full", "Not charging"}:
        warns.append("Неизвестный режим аккумулятора")
    if sec < 3600 or d is None or abs(d) < 2:
        warns.append("Малый интервал, нет данных или уровень изменился менее чем на два пункта")
    rate = round(d * 3600 / sec, 2) if sec >= 3600 and d is not None and abs(d) >= 2 else None
    def changes(group, keys):
        return {key: delta(a[group], b[group], key, True) for key in keys}
    def io(group, names):
        previous, current = a.get(group, {}), b.get(group, {})
        return {name: {metric: delta(previous.get(name, {}), current.get(name, {}), metric, True)
                       for metric in names} for name in sorted(set(previous) | set(current))}
    ticks = {k: delta(a.get("cpu_time", {}), b.get("cpu_time", {}), k, True)
             for k in sorted(set(a.get("cpu_time", {})) | set(b.get("cpu_time", {})))}
    return dict(seconds=round(sec, 3), meter_avg_mW=instrument(meter_mwh, sec),
                runtime_ms=io("runtime_pm", ("runtime_active_time", "runtime_suspended_time")),
                cpuidle=io("cpuidle", ("usage", "time")),
                wakeups=io("wakeups", ("event_count", "wakeup_count", "active_count", "total_time_ms")),
                policy_ticks_10ms=ticks, change_pp=d, change_pp_per_hour=rate, network_bytes=n,
                charge_counter_delta_uAh=delta(ca, cb, "charge_counter"),
                current_endpoints_uA=[ca["current_now"], cb["current_now"]],
                temperatures_dC=[ca["temp"], cb["temp"]],
                suspend=changes("suspend", ["success", "fail"]),
                memory=changes("memory", ["oom_kill", "pswpin", "pswpout"]),
                psi_us={k: delta(a.get("psi_us", {}), b.get("psi_us", {}), k, True)
                        for k in sorted(set(a.get("psi_us", {})) | set(b.get("psi_us", {})))},
                warnings=warns)


def discharging(result):
    return (result["battery"]["status"] == "Discharging"
            and result["usb"]["online"] == result["wireless"]["online"] == 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("ДО", "ПОСЛЕ"))
    parser.add_argument("--check-build", action="store_true", help="Не начинать нагрузку при предупреждениях")
    parser.add_argument("--meter-mwh", type=float, help="Дельта внешнего измерителя, мВт·ч")
    parser.add_argument("--check-performance", action="store_true", help="Дополнительно исключить зарядку")
    args = parser.parse_args()
    if args.meter_mwh is not None and not args.compare:
        parser.error("--meter-mwh применим только с --compare")
    if sum((bool(args.compare), args.check_build, args.check_performance)) > 1:
        parser.error("Укажите один режим")
    try:
        if args.compare:
            out = diff(*(json.loads(path.read_text()) for path in args.compare), meter_mwh=args.meter_mwh)
        else:
            out = snapshot()
            if args.check_performance and not discharging(out):
                out["warnings"].append("Не подтверждён разряд без внешнего питания")
        print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
        if (args.check_build or args.check_performance) and out["warnings"]:
            return 2
    except (ValueError, KeyError, TypeError, OSError, AttributeError) as err:
        parser.error(str(err))
    return 0


if __name__ == "__main__":
    sys.exit(main())

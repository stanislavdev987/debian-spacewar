#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Сверка параметров DT и обязательных опций ARM64-ядра до первой загрузки.
Вход: подготовленные исходники Linux после patches и olddefconfig.
Опционально: дерево NothingOSS f585316171c11214fcdfac74cd4b9fbd37003808.
Не измеряет время сна или потребление.
"""
import argparse
from pathlib import Path
import re

CPU = [(0, 1024, 100)]*4 + [(1, 1946, 520)]*3 + [(2, 1985, 552)]
# Для каждой строки: latency входа, выхода, min-residency (мкс).
TIMINGS = [
    (549, 901, 1774), (702, 915, 4001), (523, 1244, 2207), (526, 1854, 5555),
    (2752, 3048, 6118), (3263, 4562, 8467), (3638, 6562, 9826),
]
C_STATES = ["little_cpu_sleep_0", "little_cpu_sleep_1", "big_cpu_sleep_0", "big_cpu_sleep_1",
            "cluster_sleep_apss_off", "cluster_sleep_cx_ret", "cluster_sleep_llcc_off"]
VENDOR = ["SLVR_OFF", "SLVR_RAIL_OFF", "GOLD_OFF", "GOLD_RAIL_OFF", "CLUSTER_OFF", "CX_RET", "LLCC_OFF"]
REQUIRED = """ENERGY_MODEL CPU_IDLE ARM_PSCI_CPUIDLE ARM_PSCI_CPUIDLE_DOMAIN
ARM_QCOM_CPUFREQ_HW CPU_FREQ_DEFAULT_GOV_SCHEDUTIL DEVFREQ_GOV_SIMPLE_ONDEMAND
THERMAL CPU_FREQ_THERMAL DEVFREQ_THERMAL QCOM_TSENS QCOM_SPMI_ADC_TM5
QCOM_SPMI_TEMP_ALARM QCOM_ICC_BWMON QCOM_LLCC QCOM_RPMH QCOM_RPMHPD
QCOM_AOSS_QMP QCOM_PMIC_GLINK BATTERY_QCOM_BATTMGR UCSI_PMIC_GLINK
REGULATOR_QCOM_RPMH INTERCONNECT_QCOM_SC7280 SCSI_UFS_QCOM QCOM_SMEM
RPMSG_QCOM_GLINK_SMEM QCOM_QMI_HELPERS""".split()


def need(cond, message):
    if not cond:
        raise ValueError(message)


def props(dt, label, keys):
    node = re.search(r"^\s*"+re.escape(label)+r":\s*[^{]+\{([^{}]*)", dt, re.M)
    need(node, "нет DT-узла "+label)
    vals = []
    for key in keys:
        match = re.search(r"\b"+re.escape(key)+r"\s*=\s*<\s*(?:&cpufreq_hw\s+)?(\d+)(?:\s+4)?\s*>;", node[1])
        need(match, "нет числа в "+label+":"+key)
        vals.append(int(match[1]))
    return tuple(vals)


def verify(dt, pm, stock=False):
    for i, row in enumerate(CPU):
        label = ("CPU" if stock else "cpu")+str(i)
        need(props(dt, label, ["qcom,freq-domain","capacity-dmips-mhz","dynamic-power-coefficient"]) == row, label+" не соответствует Nothing")
    for label, row in zip(VENDOR if stock else C_STATES, TIMINGS):
        need(props(pm, label, ["entry-latency-us","exit-latency-us","min-residency-us"]) == row, label+" не соответствует Nothing")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("linux", type=Path)
    parser.add_argument("--nothing-dt", type=Path)
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()
    try:
        if args.nothing_dt:
            q = args.nothing_dt/"qcom"
            verify((q/"yupik.dtsi").read_text(), (q/"yupik-pm.dtsi").read_text(), True)
            print("NOTHING_DT_OK: 8 CPU, 7 timings")
        d = args.linux/"arch/arm64/boot/dts/qcom"
        dt = (d/"kodiak.dtsi").read_text()
        verify(dt, dt)
        c = (args.config or args.linux/".config").read_text().splitlines()
        for name in REQUIRED:
            need("CONFIG_"+name+"=y" in c, "нет CONFIG_"+name+"=y")
        for name in ("TYPEC_MUX_FSA4480","QCOM_Q6V5_PAS"):
            need(any(f"CONFIG_{name}={value}" in c for value in ("m","y")), "нет CONFIG_"+name)
        print(f"SPACEWAR_DT_POWER_OK: 8 CPU, 7 timings, {len(REQUIRED)+2} config flags")
    except (OSError,ValueError) as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()

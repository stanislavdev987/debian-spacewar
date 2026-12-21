# Spacewar hardware source baseline

The implementation is based on the official Nothing source tree, not on
commercial phone specification pages.

## NothingOSS

- [official SM7325 kernel](https://github.com/NothingOSS/android_kernel_msm-5.4_nothing_sm7325/tree/sm7325/s)
- [official SM7325 device tree](https://github.com/NothingOSS/android_kernel_devicetree_nothing_sm7325/tree/sm7325/s)
- [Yupik base DTSI](https://github.com/NothingOSS/android_kernel_devicetree_nothing_sm7325/blob/sm7325/s/qcom/yupik.dtsi)
- [USB-C and DWC3 DTSI](https://github.com/NothingOSS/android_kernel_devicetree_nothing_sm7325/blob/sm7325/s/qcom/yupik-usb.dtsi)
- [audio and FSA4480 DTSI](https://github.com/NothingOSS/android_kernel_devicetree_nothing_sm7325/blob/sm7325/s/qcom/yupik-audio.dtsi)
- [QUPv3 DTSI](https://github.com/NothingOSS/android_kernel_devicetree_nothing_sm7325/blob/sm7325/s/qcom/yupik-qupv3.dtsi)

The Yupik DT declares eight Kryo CPUs in a 4+3+1 map, three cpufreq
domains, the UFS host alias, LPDDR type constants, the Adreno/GPU and display
buses, WCN6750 radio resources, IPA/modem resources, DWC3/PHY,
PMIC/thermal nodes and the audio SLIMbus. The live tool reads the corresponding
Linux interfaces instead of copying values into a database.

## Linux and Mesa references

- [Linux mainline](https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/)
- [linux-msm](https://github.com/linux-msm)
- [Mesa Freedreno/Turnip](https://gitlab.freedesktop.org/mesa/mesa)
- [Spacewar postmarketOS DT work](https://github.com/woodyst/spacewar-pmos)

## Trust boundary

spacewar-hardware reads only sysfs, procfs, Device Tree and read-only service
queries. It never writes NVMEM, persist, EFS, GPT, modem partitions, calibration
data, or bootloader state. It deliberately reports LPDDR speed, process node,
UFS health descriptors, modem bands or panel firmware as unavailable when the
running kernel does not expose them. No value is inferred from the user's
8/256 GB variant, so other A063 memory/storage variants remain valid.

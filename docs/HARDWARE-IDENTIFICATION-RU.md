# Полная аппаратная идентификация Spacewar

Пакет spacewar-hardware добавляет /usr/bin/spacewar-hardware. Это не
записанная карточка телефона: данные читаются при каждом запуске из sysfs,
procfs, Device Tree, DRM/KMS, cpufreq/devfreq, UFS/SCSI, power_supply,
hwmon/thermal, nl80211/iw, BlueZ и ModemManager.

## Команды

    spacewar-hardware                 # JSON, безопасный режим
    spacewar-hardware --pretty        # человекочитаемый отчёт
    spacewar-hardware --watch         # обновление динамических данных
    spacewar-hardware --gui           # GTK4/libadwaita, обновление каждые 2 секунды
    spacewar-hardware --private       # локально показать IMEI/ICCID/IMSI/MAC/серийные номера

По умолчанию чувствительные значения заменяются на null. Ключ --private
не отправляет данные в сеть и не записывает их в журналы; не используйте его
в скриптах диагностики или публичных отчётах.

## Что показывается

- идентичность Nothing Phone (1) A063/Spacewar и фактический Device Tree;
- Snapdragon 778G+, восемь Kryo 670, топология 4+3+1, текущая/минимальная/
  максимальная частота, governor, cache и загрузка ядер;
- Adreno 642L плюс фактический renderer Mesa/Freedreno/Turnip, DRM-драйвер,
  частота и загрузка, если их экспортирует KGSL/devfreq;
- RAM из /proc/meminfo, DT-узлы памяти, ZRAM и swap;
- UFS/SCSI-дескрипторы, модель, vendor, ревизия, серийный номер, ёмкость,
  разделы и Lifetime/Pre-EOL только если ядро их экспортирует;
- ModemManager/QMI JSON для модема и SIM, Wi-Fi/nl80211, BlueZ, батарея,
  зарядка/USB-PD/PPS, DRM-панель, яркость, FocalTech touch, USB Type-C/OTG,
  ALSA/DSP-карты, thermal/hwmon;
- перечисление NVMEM-устройств без чтения их содержимого.

--gui — отдельный libadwaita-раздел «Аппаратная информация», доступный из
меню приложений и GNOME Software. Стандартные приложения (System Monitor,
Mission Center, Resources, CPU-X, Fastfetch, btop, inxi, lsblk, lm-sensors,
UPower и ModemManager) продолжают получать данные из собственных штатных
интерфейсов. Пакет не подменяет глобальные значения и не создаёт фиктивные
hwmon/sysfs-файлы.

## Ограничения

Некоторые параметры физически не выдаются mainline-ядром: например, реальный
тип LPDDR, частота DDR, процессорный техпроцесс, UFS health descriptors,
полосы модема или версия touch firmware. Для них отображается null, пока
соответствующий драйвер не экспортирует документированный интерфейс. Это
предпочтительнее выдуманных характеристик.

Официальная база исследования зафиксирована в
hw/NothingOSS-SOURCES.md. Реальное наличие динамических устройств проверяется
на конкретном A063 после загрузки Debian.

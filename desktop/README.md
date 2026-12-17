# Stage 4. Debian 13 ARM64, GNOME Desktop и Adreno

Это обычный сеанс **GNOME 48 на Wayland**. Рабочий стол и GDM из Debian, а не Phosh, Android или прошивка с подменённым DPI. Программы X11 запускаются через XWayland. Штатные Nautilus, Console, GNOME Software (PackageKit/DEB и Flatpak), Settings, текстовый редактор, системный монитор и средства диагностики входят в список `packages.txt`. Конкретную версию сборки показывают `cat /etc/debian_version` и `dpkg-query -W gnome-shell mutter mesa-vulkan-drivers`.

## Установка в образ и обновление

Сборщик устанавливает пакеты из `desktop/packages.txt` и вызывает `bash desktop/install.sh ПУТЬ_К_ROOTFS`. Это команда **на машине сборки**; каталог / не принимается. Не отождествлять список пакетов с развёрнутой системой: нужны успешная конфигурация dpkg, триггеры GLib, графический target и пользователь. Для пакетного дерева без остальных пакетов скрипт устанавливает только свои файлы: схемы соберёт триггер libglib2.0, display-manager.service установит postinst gdm3, если выбран GDM. Проверки:
```bash
systemctl get-default
systemctl status display-manager.service --no-pager
readlink -f /etc/systemd/system/display-manager.service
test -e /usr/share/wayland-sessions/gnome.desktop
dpkg --audit
```

Не включены автологин, пароль по умолчанию или обход блокировки экрана. На экране входа us/ru и штатная экранная клавиатура включены через каталог Debian `/usr/share/gdm/dconf/`, который `/usr/share/gdm/generate-config` компилирует перед запуском greeter. Если приложение X11 не передаёт фокус клавиатуре, вызовите клавиатуру жестом вверх от нижней границы, попробуйте нативный Wayland-клиент или физическую клавиатуру. Удобно иметь USB-клавиатуру для первой диагностики; работа OSK в GDM проверяется на телефоне. Смена раскладки: Super+Пробел, либо меню GNOME. Язык приложений: Параметры → Регион и язык, повторный вход. Пролистывание рабочих мест — штатные жесты GNOME; в частности, на сенсорной панели ноутбучного типа переключение тремя пальцами влево/вправо не равнозначно мультитачу любого приложения. Пинч и прокрутку на сенсорном экране проверьте отдельно в GTK и браузере.

`99_spacewar.gschema.override` меняет именно **первичные значения**, не блокирует настройки: экранная клавиатура, шрифт 110%, кнопки окон, динамические рабочие места, процент заряда, фиксация ориентации. Автосон по неактивности временно выключен: это не исправление suspend/resume. Гашение дисплея и блокировка не отключаются. До испытаний следить за зарядом и температурой. После проверки можно снова включить автоматический сон в Параметрах → Электропитание. Не подменять GNOME-пакеты их форками: обычные обновления APT сохраняют пользовательский профиль.

## Панель 1080 × 2400

* [DTS телефона](https://github.com/sc7280-mainline/linux/blob/0ccea71930dbc8e32344a41be96944db4215c3c3/arch/arm64/boot/dts/qcom/sm7325-nothing-spacewar.dts) объявляет `nothing,rm692e5-spacewar`, затем `visionox,rm692e5`. Загрузить нужно драйвер **Visionox**, не Raydium со сходным названием.
* [Реализация в выбранном ядре](https://github.com/sc7280-mainline/linux/blob/0ccea71930dbc8e32344a41be96944db4215c3c3/drivers/gpu/drm/panel/panel-visionox-rm692e5.c#L238-L292) перечисляет 120, 90 и 60 Гц и экспортирует список через DRM. В [отчёте woodyst](https://github.com/woodyst/spacewar-pmos/blob/9664b0634f0cffa07f0f85ca7e91d5fe3941ef6d/docs/pending.es.md#L46) указано только 60 Гц. Это разные уровни доказательств: объявление режима ещё не подтверждает ни физическую развёртку, ни равномерный вывод кадров. Не меняем DSI-команды, частоты или пороги охлаждения вслепую.
* `spacewar-panel` использует [API Mutter 48](https://github.com/GNOME/mutter/blob/48.7/data/dbus-interfaces/org.gnome.Mutter.DisplayConfig.xml): читает GetCurrentState, берёт **точные ID и шкалы** из текущей конфигурации, выполняет проверку метода 0, затем вызывает метод 2 с подтверждением штатной оболочкой. Нельзя включить отсутствующий режим, внешний или второй монитор. Не требуется XRandR, root или фиктивный EDID.
* При входе DSI не переконфигурируется. Масштаб, поворот и частоту можно поменять вручную в Параметрах GNOME или командой spacewar-panel из работающего сеанса. Старая команда --first-login не меняет режим.
* Для сенсорного управления есть значок **Повернуть экран**; повторное нажатие возвращает портретную ориентацию. Команды для обычного пользователя в терминале GNOME:
```bash
spacewar-panel
gdctl show --modes
spacewar-panel --hz 120 --scale 1.5 --verify
spacewar-panel --hz 120 --scale 1.5
spacewar-panel --rotate 270
spacewar-panel --rotate normal --hz 60
brightnessctl -c backlight info
```
  Для яркости в первую очередь используйте быстрые настройки GNOME. Если в sysfs нет устройства подсветки, проверьте драйвер панели; не выдавайте всем права на sysfs. Для ручного поворота не нужен акселерометр. Если `monitor-sensor` показывает правильные изменения положения и Mutter их поддерживает, можно попробовать `gsettings set org.gnome.settings-daemon.peripherals.touchscreen orientation-lock false`; возврат — `true`. Наличие iio-sensor-proxy само по себе **не** означает доступ через Qualcomm SSC. Базовый путь — ручной.
* Проверка: 60 → 120 → 60, в каждом режиме заново читать `gdctl show --modes` и `modetest -M msm -c`. Подтвердить на панели по движению тестовой полосы высокоскоростной камерой или аппаратным анализом; интервалы кадров 8,33 мс относятся к 120 Гц, 16,67 мс к 60 Гц. Протестировать повороты в обе стороны, попадание в углы, две точки касания, клавиатуру и возврат после гашения экрана. FPS в браузере не равен измерению частоты панели.

## Графика и видео

`kodiak.dtsi` задаёт GPU `qcom,adreno-635.0` для этой платформы; маркетинговое имя Adreno 642L не обязано появиться в GL_RENDERER. [Каталог MSM](https://github.com/sc7280-mainline/linux/blob/0ccea71930dbc8e32344a41be96944db4215c3c3/drivers/gpu/drm/msm/adreno/a6xx_catalog.c#L1066-L1091): ID 0x06030500, a660_sqe.fw и a660_gmu.bin. DTS дополнительно указывает `qcom/sm7325/nothing/spacewar/a660_zap.mbn`. Без легально подготовленной firmware сначала решите этот вопрос, не прописывайте software GL в окружение. [Таблица Mesa 25.0.7](https://sources.debian.org/data/main/m/mesa/25.0.7-2%2Bdeb13u1/src/freedreno/common/freedreno_devices.py) распознаёт несколько вариантов данного чипа, включая Adreno 7c+ Gen 3 и FD643.

Для работы штатно используются **MSM DRM/KMS + GBM/EGL + Freedreno**, для Vulkan — **Turnip**, Zink оставлен для отдельных GL-программ по запросу, а не для замены нативного драйвера GNOME. [Mesa](https://docs.mesa3d.org/drivers/freedreno.html), [DRI Debian ARM64](https://packages.debian.org/trixie/arm64/libgl1-mesa-dri/filelist), [Vulkan Debian ARM64](https://packages.debian.org/trixie/arm64/mesa-vulkan-drivers/filelist). Не удалять программные ICD: диагностика изолирует Turnip только в дочернем процессе, а не подменяет системный выбор.

```bash
spacewar-graphics
journalctl -b -k | grep -Ei 'adreno|gmu|zap|msm|dpu|rm692|iris|smmu|iommu|fault'
journalctl --user -b | grep -Ei 'gnome-shell|mutter|renderer|llvmpipe'
```
Скрипт показывает активную частоту Mutter, опрашивает EGL Wayland и GLX/XWayland, проверяет Turnip и отдельно Zink. Наличие Lavapipe среди доступных ICD не означает программный рендерер сеанса. Если сам выбранный EGL/GLX возвращает llvmpipe, softpipe, swrast, либо драйвер не установлен, тест ускорения не пройден. Показания клиентских API желательно сверить с журналом композитора; тест входит в процедуру приёмки, а не подменяет её.

Видео — отдельный блок IRIS, не Freedreno. DTS `&venus` требует `qcom/sm7325/nothing/spacewar/vpu20_1v.mbn`; `qcom,sc7280-venus` сопоставляется с `CONFIG_VIDEO_QCOM_IRIS`. [Данные VPU2](https://github.com/sc7280-mainline/linux/blob/0ccea71930dbc8e32344a41be96944db4215c3c3/drivers/media/platform/qcom/iris/iris_platform_vpu2.c#L31-L94) перечисляют H.264, HEVC и VP9. Нельзя считать это поддержкой любого профиля, браузера или 4К60.
```bash
v4l2-ctl --list-devices
gst-inspect-1.0 video4linux2
# После установки ffmpeg и с собственным подходящим H.264-файлом:
ffmpeg -v verbose -c:v h264_v4l2m2m -i clip.mp4 -an -frames:v 120 -f null -
```
Проверяйте имя `qcom-iris-decoder`, форматы выходной очереди V4L2 и декодирование всех 120 кадров без fallback. Это не включает доступ к камерам и не доказывает аппаратный кодек в Chromium.

## Приложения

```bash
spacewar-apps desktop       # APT: браузеры, офис, VLC, GIMP, FFmpeg, Qt/Wayland, libfuse2t64
spacewar-apps development   # APT: toolchains, Git, Python, npm, JDK 21, Linux, rootless Podman
spacewar-apps docker        # опционально: системный демон Docker + CLI и Buildx
spacewar-apps telegram      # отдельное подключение пользовательского Flathub
spacewar-apps vscode        # отдельный пакет Microsoft .deb ARM64
```
[Совместимость ARM64, Cider, Electron, Docker и тесты](../docs/SYSTEM-RU.md). Запускайте команды **по выбору** в сеансе пользователя, не через sudo: сценарий сам запросит sudo для APT. Для отдельных пакетов используйте `sudo apt install имя`, `sudo apt install ./файл_arm64.deb` либо GNOME Software. Перед установкой проверьте свободное место во внутреннем разделе и подпись источника. Группа docker даёт практически root; скрипт не включает в неё пользователя. Для контейнеров нужно соответствующее ядро и для непривилегированного Podman диапазоны /etc/subuid и /etc/subgid. Для AppImage используйте доверенные AArch64-сборки с подходящим ABI (например, тип 2 с FUSE), проверяйте `file` и `/dev/fuse`; x86-64 ELF не станет нативным.

В проверенном основном индексе Trixie ARM64 нет telegram-desktop; [верифицированный Telegram на Flathub](https://flathub.org/apps/org.telegram.desktop) публикует ветку app/org.telegram.desktop/aarch64/stable. Для [VS Code](https://code.visualstudio.com/docs/setup/linux) берём информацию о стабильной сборке с сервиса обновлений Microsoft, сверяем HTTPS-источник, SHA-256 по манифесту, Package и Architecture до APT. Хеш из того же источника не заменяет доверие к поставщику. Эти две внешние поставки не входят в базовый образ и зависят от сетевого доступа и лицензий.

## Что проверено на сборщике

* Подписи InRelease командой sqv (ключи Debian), SHA‑256 индекса trixie 13.8 main/binary-arm64/Packages.xz: `5b9a010e6730e4019e90fcb81c92ad59f061955890d691b7d111637d3f8d3dab`. В индексе найдены все записи из `packages.txt` (61 пакет), а также все дополнительные пакеты APT. Это аудит источника, не номер будущего образа.
* Во временном каталоге проверены по хешам и распакованы ARM64/All-пакеты: в т.ч. gdm3 48.0-2, gnome-session 48.0-1+deb13u1, mutter-common и mutter-common-bin 48.7-0+deb13u1, gnome-shell-common 48.7-0+deb13u2, libgl1-mesa-dri и mesa-vulkan-drivers 25.0.7-2+deb13u1. В них есть `msm_dri.so`, `zink_dri.so`, `libvulkan_freedreno.so`, `freedreno_icd.json`, gdctl и Wayland-сессия.
* В каталоге с этими схемами запущен install.sh, затем `glib-compile-schemas --strict`. Системные значения прочитаны через GSettings в memory backend: OSK true, us/ru, сон nothing, текст 1,1, дробный масштаб Mutter доступен в профиле GNOME. Обе .desktop записи прошли desktop-file-validate. `/usr/bin/python3 desktop/test-panel.py` (python3-gi) проверяет выбор реальных режимов, отказ от неподдержанных конфигураций и ABI GVariant и реакцию на профили; 18 тестов.
* Эти проверки **не** являются испытанием GDM, Wayland, дисплея, датчиков, GPU или видеокодека на A063.

## Повторный аудит дисплея и энергосбережения Spacewar

* GNOME по умолчанию снижает яркость до 20% при простое (не повышает, если уже ниже), блокирует экран через 120 с без дополнительной задержки и не переводит телефон в автоматический сон. Пользовательские настройки в dconf имеют приоритет. По [исходникам gsd-power 48.1](https://github.com/GNOME/gnome-settings-daemon/blob/48.1/plugins/power/gsd-power-manager.c#L2251-L2269) при активной блокировке после затемнения запрашивается BLANK, а [backlight_disable](https://github.com/GNOME/gnome-settings-daemon/blob/48.1/plugins/power/gsd-power-manager.c#L1306-L1312) передаёт Mutter именно OFF, не просто чёрный кадр. Пробуждение дисплея при касании экрана блокировки нормально. Не отключаем SSH, модем и сборки. Не ставим второй демон управления питанием дисплея.
* Это не доказывает аппаратное снятие питания панели. Для чтения из терминала GNOME Wayland запустить команды ниже, после второй вручную заблокировать экран и не касаться его 12 с. Не отключать системную блокировку для проверки. При обычном свете ожидаются PowerSaveMode=0, bl_power=0, совпадение запрошенной и прочитанной яркости. В блокировке ожидаются 3, 4 и 0 соответственно. Последний ноль означает состояние драйвера: пока панель выключена, он не опрашивает её по DSI. Не путать это с измерением потребления; для проверки питания нужны трассировка DRM/регуляторов и замер на реальном аппарате.

```bash
spacewar-backlight
sleep 10; spacewar-backlight --expect-off
```

* Яркость регулируется ползунком GNOME. На освещённом экране сравнить показания до и после изменения (например 40%, 20%, 60%, затем вернуть исходное). Проценты GNOME не равны простому делению на 4095: [gsd-backlight](https://github.com/GNOME/gnome-settings-daemon/blob/48.1/plugins/power/gsd-backlight.c#L247-L258) ограничивает нижнюю границу. Не писать 0 напрямую в sysfs. Автояркость выключена до проверки реальных показаний ALS в iio-sensor-proxy на данной плате. Наличие пакета не подтверждает датчик.
* Режимы панели соответствуют [описанию Nothing](https://github.com/NothingOSS/android_kernel_devicetree_nothing_sm7325/blob/f585316171c11214fcdfac74cd4b9fbd37003808/msm-extra/display-devicetree/display/dsi-panel-rm692e5-visionox-fhd-plus-120hz-cmd.dtsi) и таблице Linux: 60, 90, 120 Гц. Доступны только через режимы текущего Mutter. Первичная настройка сохраняет частоту. VRR и чересстрочные режимы отбрасываются, не добавляем неподтверждённые частоты, разгон, имитацию датчика или программное управление DSI из рабочего стола.
* Патч 0062 синхронизирует операции яркости с питанием и reset, сохраняет все флаги DSI при любой ошибке, не читает выключенный экран, отклоняет неполные ответы и уровни вне 0…4095. Патч 0064 убирает выделение памяти на каждый пакет в подробной диагностике FTS, ограничивает инициализацию обычного 62-байтового отчёта 64 байтами вместо 4096, сохраняет расширенные пакеты, доводит отказ назначения GPIO, IRQ или слотов мультитача до вызывающего кода и освобождает ресурсы. Прошивка FTS по-прежнему нужна отдельно. Панель, сенсор, Adreno и выход из блокировки требуют проверки на устройстве.
* Диагностика spacewar-graphics теперь сообщает об ошибке, если нет подключённого DSI, ответа яркости, встроенного FTS или проверка EGL/GLX/Vulkan/Zink не завершилась успешно. Для клавиатуры поиск USB/BT через GUdev выполняется при изменении состава устройств вместо каждого нажатия; штатные и дополнительные модификаторы объединяются без повторного нажатия.
* Локальная проверка: ARM64 Kbuild Linux 7.2.9, GCC 14.2.0, DTC 1.7.2, собраны DTB и отдельные объекты панели, пяти единиц FTS с компоновкой fts_tp.o и FSA4480, не вся система. Обработчики яркости и чтения пакета FTS извлекаются из уже пропатченного дерева, исполняются на машине сборки с имитацией DSI/SPI. Проверены 4096 уровней с обоими состояниями LPM, отрицательные коды, короткое чтение, выход за диапазон, гашение, 65536 значений длины пакета, границы буфера и восстановление. Это не нагрузочный тест параллельной работы IRQ и дисплея.

```bash
# Из корня репозитория. Первая команда требует собранных патчей в указанном дереве.
python3 -B desktop/test-drivers.py /путь/к/пропатченному/linux
/usr/bin/python3 -B desktop/test-backlight.py
/usr/bin/python3 -B desktop/test-panel.py
node extras/touch/test.mjs
```

### Необязательная реакция на системный профиль

Из терминала GNOME Wayland обычным пользователем можно запустить **spacewar-panel --follow-power**. Это подписка на ActiveProfile службы org.freedesktop.UPower.PowerProfiles в системной шине, без опроса по таймеру или автозапуска. Если служба не работает, команда завершается без изменений. При переходе в power-saver с 90 или 120 Гц предлагаются 60 Гц, если они есть на этой панели. При возврате в balanced/performance предлагается исходный режим только при сохранении параметров экрана; ручное изменение, отказ, потеря сервиса или недоступный экран отменяют возврат. Как и для ручного выбора, перед применением выполняется проверка Mutter и требуется штатное подтверждение GNOME. Ctrl+C завершает наблюдение, не откатывая вручную принятый режим. Это не VRR. Эффект на реальной батарее не измерен.

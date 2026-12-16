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
* Чистый профиль: один раз предлагаются 120 Гц (если опубликованы, иначе остаётся текущая частота) и ближайший к 1,5 масштаб из поддержанных. 150% даёт логические 720 × 1600; узкие окна можно повернуть. При уже имеющемся monitors.xml изменений нет. Если данные Mutter не соответствуют телефону, автоматическая попытка ничего не переключит. При чёрном экране после переключения не подтверждайте смену; дождитесь тайм-аута GNOME. Для повторной настройки лучше открыть Параметры → Дисплеи. Файл-флаг: `~/.config/spacewar/display-v1` при стандартном XDG_CONFIG_HOME.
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
spacewar-apps development   # APT: toolchains, Git, Python, npm, Podman, Docker
spacewar-apps telegram      # отдельное подключение пользовательского Flathub
spacewar-apps vscode        # отдельный пакет Microsoft .deb ARM64
```
Запускайте команды **по выбору** в сеансе пользователя, не через sudo: сценарий сам запросит sudo для APT. Для отдельных пакетов используйте `sudo apt install имя`, `sudo apt install ./файл_arm64.deb` либо GNOME Software. Перед установкой проверьте свободное место во внутреннем разделе и подпись источника. Группа docker даёт практически root; скрипт не включает в неё пользователя. Для контейнеров нужно соответствующее ядро и для непривилегированного Podman диапазоны /etc/subuid и /etc/subgid. Для AppImage используйте доверенные AArch64-сборки с подходящим ABI (например, тип 2 с FUSE), проверяйте `file` и `/dev/fuse`; x86-64 ELF не станет нативным.

В проверенном основном индексе Trixie ARM64 нет telegram-desktop; [верифицированный Telegram на Flathub](https://flathub.org/apps/org.telegram.desktop) публикует ветку app/org.telegram.desktop/aarch64/stable. Для [VS Code](https://code.visualstudio.com/docs/setup/linux) берём информацию о стабильной сборке с сервиса обновлений Microsoft, сверяем HTTPS-источник, SHA-256 по манифесту, Package и Architecture до APT. Хеш из того же источника не заменяет доверие к поставщику. Эти две внешние поставки не входят в базовый образ и зависят от сетевого доступа и лицензий.

## Что проверено на сборщике

* Подписи InRelease командой sqv (ключи Debian), SHA‑256 индекса trixie 13.8 main/binary-arm64/Packages.xz: `5b9a010e6730e4019e90fcb81c92ad59f061955890d691b7d111637d3f8d3dab`. В индексе найдены все записи из `packages.txt` (61 пакет), а также все дополнительные пакеты APT. Это аудит источника, не номер будущего образа.
* Во временном каталоге проверены по хешам и распакованы ARM64/All-пакеты: в т.ч. gdm3 48.0-2, gnome-session 48.0-1+deb13u1, mutter-common и mutter-common-bin 48.7-0+deb13u1, gnome-shell-common 48.7-0+deb13u2, libgl1-mesa-dri и mesa-vulkan-drivers 25.0.7-2+deb13u1. В них есть `msm_dri.so`, `zink_dri.so`, `libvulkan_freedreno.so`, `freedreno_icd.json`, gdctl и Wayland-сессия.
* В каталоге с этими схемами запущен install.sh, затем `glib-compile-schemas --strict`. Системные значения прочитаны через GSettings в memory backend: OSK true, us/ru, сон nothing, текст 1,1, дробный масштаб Mutter доступен в профиле GNOME. Обе .desktop записи прошли desktop-file-validate. `/usr/bin/python3 desktop/test-panel.py` (python3-gi) проверяет выбор реальных режимов, отказ от неподдержанных конфигураций и ABI GVariant; 8 тестов.
* Эти проверки **не** являются испытанием GDM, Wayland, дисплея, датчиков, GPU или видеокодека на A063.

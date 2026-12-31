# Камеры Nothing Phone (1) в Debian 13

Экспериментальная сборка ARM64 для A063. Устанавливается отдельно от пакетов Debian. В GitHub Actions откройте успешный запуск **Spacewar camera** для ветки `feat/camera-stack`. Скачайте и распакуйте артефакт `spacewar-camera-arm64`. Сборка не публикуется в APT автоматически.

## Установка на A063

В каталоге артефакта проверьте суммы, установите пакет, затем импортируйте свой архив. При импорте исходные файлы остаются на месте. После установки перезагрузите Debian, чтобы пользовательские службы загрузили новый плагин.

```sh
sha256sum -c SHA256SUMS
sudo apt install ./spacewar-camera_*_arm64.deb
sudo spacewar-camera import ./spacewar-camera-calibration-selected.tar.gz
```

По умолчанию конвертер выбирает Qtech. Для подтверждённой фронтальной Truly добавьте `--front truly`. Файлы камер Android не устанавливаются. Для автономной проверки есть `spacewar-camera export АРХИВ НОВЫЙ_КАТАЛОГ`. Эта команда не читает EEPROM. Совместима только с указанной версией архива. Проверяется хеш всего архива, читаются шесть файлов в памяти, содержимое архива не распаковывается на диск.

## Проверка

```sh
spacewar-cam --version
spacewar-cam -l
wpctl status
journalctl -b -u spacewar-camera.service --no-pager
journalctl --user -b -u wireplumber -u pipewire --no-pager | grep -Ei 'libcamera|tuning file|focus|lens|softisp'
```

Проверьте в GNOME «Камера» три ракурса, цвет теней и угол широкой камеры. На обеих задних камерах переведите объектив с дальнего объекта на текст в 15 см и обратно. Проверьте неподвижную сцену 20 секунд, затем десять переключений. После закрытия приложения проверьте переход приводов в сон. Вызов `cam` без префикса, если установлен, относится к штатной библиотеке Debian.

### Данные

Служба читает только нужные блоки EEPROM на той же шине, что и датчик. Профили хранятся в `/run/spacewar-camera/ipa/softisp`, импортированные коэффициенты в `/var/lib/spacewar-camera/tuning.json`. Для установки вручную приоритет выше у `/etc/libcamera/ipa/softisp/<модель>.yaml`. Такой файл целиком замещает профиль службы, включая автофокус. Удалите собственное переопределение, если хотите использовать результат калибровки.

### Откат

```sh
sudo spacewar-camera reset
sudo apt purge spacewar-camera
```

Перезагрузите Debian. Штатные программы, библиотеки и SPA-плагин остаются на месте, если были установлены ранее.

## Исходники

* [libcamera, 5efdc682](https://github.com/libcamera-org/libcamera/tree/5efdc682e5b54f7b9f793b1fbf99884d522fd9f9) с конвейером Simple и SoftISP, без Android HAL.
* [Marathon Shell, 946acc04](https://github.com/patrickjquinn/Marathon-Shell/tree/946acc040846e3d288d741048db2b2514dd6bd32/packaging/packages/libcamera) — 42 патча Han-Lin Chen, Milan Zamazal и Patrick Quinn. Исходные заголовки и Signed-off-by сохранены в архиве исходников. Список и SHA-256 в `marathon.sha256`. Чужие YAML и поддержка MediaTek не импортируются.
* [PipeWire 1.4.2](https://deb.debian.org/debian/pool/main/p/pipewire/pipewire_1.4.2-1.dsc) — пересобирается только модуль SPA libcamera. Ветвь рассчитана на PipeWire 1.4 из trixie.

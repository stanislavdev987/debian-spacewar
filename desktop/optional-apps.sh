#!/bin/bash
# Дополнения к штатному Debian. Сторонние источники — только явным отдельным вызовом.
set -euo pipefail
[[ "$(dpkg --print-architecture)" == arm64 ]] || { echo 'Нужен Debian arm64.' >&2; exit 64; }
. /etc/os-release
[[ "$ID" == debian && "$VERSION_CODENAME" == trixie ]] || { echo 'Нужен Debian 13.' >&2; exit 64; }
if (( EUID == 0 )); then echo 'Запустите от обычного пользователя; sudo запрашивается для APT.' >&2; exit 64; fi
if [[ ${1:-} == cider ]]; then
    [[ $# == 3 && $3 =~ ^[[:xdigit:]]{64}$ && -f $2 && ! -L $2 ]] || {
        echo 'Укажите обычный файл Cider .deb и его проверенный SHA-256.' >&2; exit 64; }
elif (( $# != 1 )); then
    echo 'Укажите один профиль: desktop, plasma, xfce, plasma-mobile, phone, development, docker, telegram, vscode или cider ФАЙЛ.deb SHA256.' >&2; exit 64
fi
case "$1" in
    phone)
        sudo apt-get update
        sudo apt-get --no-remove --no-install-recommends install gnome-calls chatty callaudiod 81voltd python3-alsaaudio python3-gi
        sudo systemctl enable --now spacewar-voice.service
        ;;
    desktop)
        sudo apt-get update
        sudo apt-get --no-remove install chromium chromium-sandbox firefox-esr firefox-esr-l10n-ru libreoffice libreoffice-l10n-ru \
            vlc gimp qt6-wayland qtwayland5 libfuse2t64 ffmpeg
        ;;
    plasma)
        sudo apt-get update
        sudo apt-get --no-remove --no-install-recommends install plasma-desktop kwin-wayland qt6-wayland \
            kscreen maliit-keyboard plasma-nm plasma-pa bluedevil dolphin konsole
        ;;
    xfce)
        sudo apt-get update
        sudo apt-get --no-remove --no-install-recommends install xfce4 xfce4-terminal xserver-xorg-core \
            xserver-xorg-input-libinput x11-xserver-utils onboard network-manager-gnome
        ;;
    plasma-mobile)
        # ponytail: Debian supplies the GDM session. No SDDM or global flashlight udev tweaks.
        sudo apt-get update
        sudo apt-get --no-remove --no-install-recommends install plasma-mobile kwin-wayland \
            qt6-wayland qtwayland5 maliit-keyboard kscreen kde-config-screenlocker bluedevil qmlkonsole
        ;;
    development)
        sudo apt-get update
        sudo apt-get --no-remove install git python3 python3-venv python3-pip nodejs npm rustc cargo \
            build-essential clang cmake ninja-build openjdk-21-jdk-headless \
            bc bison flex libssl-dev libelf-dev dwarves ccache kmod cpio zstd device-tree-compiler \
            podman uidmap passt slirp4netns fuse-overlayfs dbus-user-session
        if ! awk -F: -v u="$(id -un)" -v i="$(id -u)" '
            ($1==u || $1==i) && $3>=65536 {ok[FILENAME]=1}
            END {exit !(ok[ARGV[1]] && ok[ARGV[2]])}
        ' /etc/subuid /etc/subgid; then
            echo 'Для rootless Podman проверьте диапазоны subuid и subgid пользователя (по 65536 ID).' >&2
        fi
        ;;
    docker)
        echo 'Системный Docker может запустить root-демон и изменить правила сети. Группа docker не назначается.' >&2
        sudo apt-get update
        sudo apt-get --no-remove install docker.io docker-cli docker-buildx
        ;;
    cider)
        # Только локальная копия владельца. SHA сверяем до чтения метаданных или sudo.
        folder=$(mktemp -d)
        trap 'rm -f -- "$folder/cider.deb"; rmdir -- "$folder"' EXIT
        cp -- "$2" "$folder/cider.deb"
        cd "$folder"
        printf '%s  cider.deb\n' "${3,,}" | sha256sum --strict -c -
        [[ $(dpkg-deb -f cider.deb Package) == cider && $(dpkg-deb -f cider.deb Architecture) == arm64 ]] || {
            echo 'Нужен пакет cider для Linux arm64.' >&2; exit 65; }
        chmod 644 cider.deb
        chmod 755 "$folder"
        sudo apt-get update
        sudo apt-get --no-remove --no-install-recommends install ./cider.deb
        ;;
    telegram)
        name=flathub
        url=$(flatpak remotes --user --columns=name,url | awk '$1=="flathub" {print $2}')
        case "$url" in
            '') flatpak remote-add --user "$name" https://flathub.org/repo/flathub.flatpakrepo ;;
            https://dl.flathub.org/repo|https://dl.flathub.org/repo/|https://flathub.org/repo|https://flathub.org/repo/) ;;
            *) echo 'Проверьте адрес существующего пользовательского Flathub.' >&2; exit 1 ;;
        esac
        ref=app/org.telegram.desktop/aarch64/stable
        flatpak remote-info --user "$name" "$ref"
        flatpak install --user "$name" "$ref"
        ;;
    vscode)
        folder=$(mktemp -d)
        trap 'rm -f -- "$folder/code.deb" "$folder/info.json"; rmdir -- "$folder"' EXIT
        chmod 755 "$folder"
        cd "$folder"
        curl -fsSL --proto '=https' --proto-redir '=https' \
          'https://update.code.visualstudio.com/api/update/linux-deb-arm64/stable/latest' -o info.json
        url=$(/usr/bin/python3 - <<'PY'
import json,re
data=json.load(open('info.json'))
url=data['url']
if not re.fullmatch(r'https://vscode\.download\.prss\.microsoft\.com/dbazure/download/stable/[0-9a-f]{40}/code_[0-9.]+-[0-9]+_arm64\.deb',url):
    raise SystemExit('Изменился адрес Microsoft, проверьте его вручную.')
if not re.fullmatch(r'[0-9a-f]{64}',data['sha256hash']):
    raise SystemExit('Нет корректной контрольной суммы.')
print(url)
PY
)
        curl -fSL --proto '=https' --proto-redir '=https' "$url" -o code.deb
        /usr/bin/python3 -c "import json;print(json.load(open('info.json'))['sha256hash']+'  code.deb')" | sha256sum -c -
        [[ "$(dpkg-deb -f code.deb Package)" == code && "$(dpkg-deb -f code.deb Architecture)" == arm64 ]]
        echo 'Установщик Microsoft может отдельно предложить добавить репозиторий.'
        sudo apt-get install ./code.deb
        ;;
    *) echo 'Использование: spacewar-apps desktop | plasma | xfce | plasma-mobile | phone | development | docker | telegram | vscode | cider ФАЙЛ.deb SHA256' >&2; exit 64 ;;
esac

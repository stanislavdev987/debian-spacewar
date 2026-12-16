#!/bin/bash
# Дополнения к штатному Debian. Сторонние источники — только явным отдельным вызовом.
set -euo pipefail
[[ "$(dpkg --print-architecture)" == arm64 ]] || { echo 'Нужен Debian arm64.' >&2; exit 64; }
. /etc/os-release
[[ "$ID" == debian && "$VERSION_CODENAME" == trixie ]] || { echo 'Нужен Debian 13.' >&2; exit 64; }
if (( EUID == 0 )); then echo 'Запустите от обычного пользователя; sudo запрашивается для APT.' >&2; exit 64; fi
case "${1:-}" in
    desktop)
        sudo apt-get update
        sudo apt-get install chromium firefox-esr firefox-esr-l10n-ru libreoffice libreoffice-l10n-ru \
            vlc gimp qt6-wayland qtwayland5 libfuse2t64 ffmpeg
        ;;
    development)
        sudo apt-get update
        sudo apt-get install git python3 python3-venv python3-pip nodejs npm rustc cargo \
            build-essential clang cmake ninja-build docker.io podman uidmap slirp4netns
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
    *) echo 'Использование: spacewar-apps desktop | development | telegram | vscode' >&2; exit 64 ;;
esac

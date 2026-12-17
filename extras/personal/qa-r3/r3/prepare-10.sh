#!/usr/bin/env bash
# Локальная повторная подготовка №10, никогда не управляет устройством.
set -euo pipefail
umask 077
export LC_ALL=C
die() { printf 'СТОП: %s\n' "$*" >&2; exit 1; }
kit=$(cd -- "$(dirname -- "$0")" && pwd -P)
[[ "$(uname -m)" == aarch64 && -n ${PREFIX:-} && -d "$PREFIX/bin" ]] || die 'Нужен нативный ARM64 Termux'
[[ "$HOME" == /data/data/* || "$HOME" == /data/user/* ]] || die 'Нужен закрытый каталог Termux'
[[ "$(realpath "$HOME")" == /data/* && -t 0 ]] || die 'Нужна интерактивная сессия Termux'
export PATH="$PREFIX/bin:$PATH"
for tool in python3 dpkg-deb openssl sha256sum sha512sum mkfs.ext4 debugfs e2fsck cat tar gzip zstd curl grep unzip cmp gpg; do
    [[ -x "$PREFIX/bin/$tool" ]] || die "Нет $tool в Termux"
done
w=$HOME/spacewar-10
mkdir -p -- "$w"
owner_only() {
    [[ ! -L "$1" && -d "$1" && "$(stat -c '%u:%a' -- "$1")" == "$EUID:700" ]]
}
owner_only "$w" || die 'Каталог $HOME/spacewar-10 должен быть обычным приватным каталогом 0700'
lock="$w/.prepare-10-r3.lock"
mkdir -- "$lock" || die 'Подготовка уже запущена или раньше была прервана. Не удаляй блокировку, пока процесс работает'
trap 'rmdir -- "$lock" || :' EXIT
trap 'printf "Локальная подготовка остановилась на строке %d. Nothing не затронут.\n" "$LINENO" >&2' ERR
trap 'exit 130' INT
trap 'exit 143' TERM
cd -- "$w"
marker=PREPARED-10-R3
boot_sha=6296dcf65266da4c92c515d1e76cf4890355554b7febca6427a286cf8558225a
zip_sha=ebfa6a816371ccd25c5ea8c31680ccd92701d6ae29b22c779359e465bdd0328e
if [[ -e "$marker" || -L "$marker" ]]; then
    [[ -f "$marker" && ! -L "$marker" && -O "$marker" ]] || die 'Неправильный маркер готовности'
    owner_only "$w/private-r3" || die 'Неправильный закрытый каталог результата'
    (cd "$w/private-r3"; sha256sum --strict -c SHA256SUMS.private)
    printf '%s  %s\n' "$boot_sha" "$w/release/boot.img" | sha256sum --strict -c -
    printf 'SPACEWAR_10_LOCAL_OK\n%s\n%s\n' "$w/release/boot.img" "$w/private-r3/rootfs.img"
    exit
fi

zip=${1:-"$HOME/storage/downloads/spacewar-10.zip"}
sha_ok() {
    [[ -f "$2" && ! -L "$2" ]] &&
        printf '%s  %s\n' "$1" "$2" | sha256sum --strict --status -c -
}
if [[ -f "$w/ci.zip" && ! -L "$w/ci.zip" ]] && [[ "$(stat -c %s -- "$w/ci.zip")" == 1034859279 ]] &&
   sha_ok "$zip_sha" "$w/ci.zip"; then
    zip="$w/ci.zip"
    echo 'Использован уже проверенный файл образа №10 из кэша.'
else
    [[ -f "$zip" && ! -L "$zip" && $(stat -c %s -- "$zip") == 1034859279 ]] || die 'Нужен уже скачанный файл spacewar-10.zip'
    zip=$(realpath -- "$zip")
    printf '%s  %s\n' "$zip_sha" "$zip" | sha256sum --strict -c -
fi

run=$(mktemp -d "$w/run-r3.XXXXXXXX")
mkdir "$run/tmp"
export TMPDIR="$run/tmp"
export SPACEWAR_BUILD_ID=49972059687
test -d "$w/debs" || mkdir -- "$w/debs"
owner_only "$w/debs" || die 'Неправильный кэш .deb'
unzip -p "$zip" SHA256SUMS > "$run/ci-sums"
# Публичный кэш разрешён только при совпадении доверенного манифеста ZIP и всех файлов.
release_ok() {
    local d=$1 row f
    owner_only "$d" || return 1
    [[ -f "$d/SHA256SUMS" && ! -L "$d/SHA256SUMS" ]] || return 1
    cmp -s "$run/ci-sums" "$d/SHA256SUMS" || return 1
    while read -r row f; do
        [[ "$row" =~ ^[0-9a-f]{64}$ && "$f" =~ ^[A-Za-z0-9_.+-]+$ && -f "$d/$f" && ! -L "$d/$f" ]] || return 1
    done < "$run/ci-sums"
    (cd -- "$d"; sha256sum --strict --quiet -c SHA256SUMS) || return 1
}
if release_ok "$w/release"; then
    echo 'Переиспользованы проверенные распакованные файлы исходного архива.'
else
    # Старая версия остаётся локально, не перезаписываем и не удаляем файлы.
    if [[ -e "$w/release" || -L "$w/release" ]]; then
        owner_only "$w/release" || die 'Неправильный притворный каталог release'
        echo 'Старый неполный release сохранён отдельно.'
        mv -T -- "$w/release" "$run/previous-release"
    fi
    mkdir "$run/new-release"
    unzip -q "$zip" -d "$run/new-release"
    release_ok "$run/new-release" || die 'Новый каталог release не совпал с манифестом'
    mv -T -- "$run/new-release" "$w/release"
fi
python3 -IB -c 'import sys,shutil,pathlib; sys.exit(0 if sys.maxsize>2**32 and sys.version_info>=(3,10) and shutil.disk_usage(pathlib.Path.cwd()).free>=9*2**30 else "Нужно не менее 9 ГиБ свободно для нового приватного образа и Python >=3.10 ARM64")'
if [[ -e "$w/private-r3" || -L "$w/private-r3" ]]; then
    owner_only "$w/private-r3" || die 'Неправильный старый каталог private-r3'
    # Сохраняем, но не выдаём частичный результат. Всегда готовится новый образ.
    mv -T -- "$w/private-r3" "$run/previous-private-r3"
fi
(
    cd release
    sha256sum --strict -c SHA256SUMS.boot
    printf '%s  boot.img\n' "$boot_sha" | sha256sum --strict -c -
    echo '24f3df73503c81d7b5f3cc697811f663a3653e2c4ebcb50494ca87bedf6f82f3  spacewar-bootctrl_0.2.2-3+ci49972059687_arm64.deb' | sha256sum --strict -c -
    grep -Fx 'Профиль: full' SOURCE.txt
    grep -Fx '36afe6ac251c63561066d7a2ae1b38fe3d273a94' SOURCE.txt
    grep -E '^[0-9a-f]{64}  rootfs\.img\.zst\.[0-9]{2}$' SHA256SUMS > "$run/parts.sha256"
)
tar --no-same-owner -C "$run" -xzf release/port.tar.gz debian-spacewar/kernel/source.lock debian-spacewar/extras/network/network.config debian-spacewar/extras/ci/public.py debian-spacewar/packaging/apt/apt-guard debian-spacewar/extras/personal/prepare.py debian-spacewar/extras/slot-confirm/validate-integration.py debian-spacewar/packaging/apt/archive-key.asc debian-spacewar/hw/prepare-private.py debian-spacewar/hw/local-firmware.py debian-spacewar/hw/firmware-tree.lock debian-spacewar/hw/firmware-debian.lock
src=$run/debian-spacewar
sha_ok '0f8522d481c8844c24c11c77b5a00dd0780e830ef1d01e40e72b741c93472c14' "$src/hw/prepare-private.py" || die 'Исходный персонализатор не соответствует №10'
sha_ok 'ded57f81e1411103e979f0aaebb0b6a437ea1b147a3ae11841aea1b7e2622b32' "$kit/prepare-private-fixed.py" || die 'Исправленный персонализатор не совпал с SHA'
cp -- "$kit/prepare-private-fixed.py" "$src/hw/prepare-private.py"
sha_ok '470b36d64eac6619308b762d9524dec4dd21fe75929babc9fca5af714edfdb60' "$src/extras/personal/prepare.py" || die 'Исходная проверка не относится к №10'
sha_ok 'fb3bc27b7b9b634ecd08e12f7547f04ce03364ca38b18f459cd6fbabaab0a055' "$kit/prepare-personal-fixed.py" || die 'Исправленная проверка не совпала с SHA'
cp -- "$kit/prepare-personal-fixed.py" "$src/extras/personal/prepare.py"
python3 -IB "$kit/check-pages.py" "$w/release" "$src/packaging/apt/archive-key.asc" "$TMPDIR"
p=$src/extras/personal/prepare.py
python3 -IB "$p" probe --work "$w"
fetch() { curl --disable --proto '=https' --proto-redir '=https' -fL --retry 2 --max-time 240 -o "$2" "$1"; }
rev=cc01a8900344afb8a8e254f7bb607d1b4affeb3c
fw_sha=3cc55c66647ffce3fcd532029f1b684b23cb90f2d243f88941576496c1a1a003
if ! sha_ok "$fw_sha" "$w/fw.tar.gz"; then
    fetch "https://codeload.github.com/mainlining/firmware-nothing-spacewar/tar.gz/$rev" "$run/fw.tar.gz"
    sha_ok "$fw_sha" "$run/fw.tar.gz" || die 'SHA снимка 1045'
    # Не перезаписываем повреждённое или чужое имя в старом кэше.
    [[ -e "$w/fw.tar.gz" || -L "$w/fw.tar.gz" ]] || cp -- "$run/fw.tar.gz" "$w/fw.tar.gz"
    fw="$run/fw.tar.gz"
else
    fw="$w/fw.tar.gz"
    echo 'Снимок firmware 1045 на Honor уже есть, не скачиваю.'
fi
printf '%s  %s\n' b924e1e02b4718412ed7bb5712af4628b8818f31fbfbf7e10647de36b9913e100a830df1dbe49bff9912ef434c0b00012c7235207ff4b5374d3a24615d8dccb8 "$fw" | sha512sum --strict -c -
mkdir "$run/owner" "$run/debs"
tar --no-same-owner --strip-components=1 -C "$run/owner" -xzf "$fw"
for row in \
  'firmware-atheros 8387a45e9307052858185620ab30efebbf9660b072d6c8309673bf112e291f35' \
  'firmware-qcom-soc 793d3b514e6d79644a2fa8ce97abc82570b8db3d17c2f723708841c9affb151f'; do
    read -r name hash <<<"$row"
    f="${name}_20250410-2_all.deb"
    if sha_ok "$hash" "$w/debs/$f"; then
        cp -- "$w/debs/$f" "$run/debs/$f"
        sha_ok "$hash" "$run/debs/$f" || die "SHA локальной копии $f"
        printf 'Проверенная локальная копия кэша: %s\n' "$f"
    else
        fetch "https://deb.debian.org/debian/pool/non-free-firmware/f/firmware-nonfree/$f" "$run/debs/$f"
        sha_ok "$hash" "$run/debs/$f" || die "SHA $f"
        [[ -e "$w/debs/$f" || -L "$w/debs/$f" ]] || cp -- "$run/debs/$f" "$w/debs/$f"
    fi
done
python3 -IB "$p" make --parts release --parts-manifest "$run/parts.sha256" \
    --raw-manifest release/SHA256SUMS.raw --owner "$run/owner" --debs "$run/debs" --grow --out private-r3
(cd private-r3; sha256sum --strict -c SHA256SUMS.private)
[[ $(stat -c %s private-r3/rootfs.img) == 8589934592 ]] || die 'Размер RAW'
e2fsck -fn private-r3/rootfs.img
python3 -IB "$src/extras/slot-confirm/validate-integration.py" release/spacewar-bootctrl_0.2.2-3+ci49972059687_arm64.deb --image private-r3/rootfs.img
export SW_RUN_SRC="$src"
python3 -IB - <<'PY'
from pathlib import Path
import subprocess as sp,struct,re,hashlib,os
src=Path(os.environ["SW_RUN_SRC"])
v='7.2.9-spacewar49972059687'
boot=Path('release/boot.img').read_bytes()
cmd=f'console=tty1 loglevel=6 fbcon=font:TER16x32 panic=0 spacewar.mode=internal spacewar.kver={v} root=LABEL=SPACEDEB13 rw rootfstype=ext4'
def check(ok,desc):
    if not ok: raise SystemExit('СТОП: '+desc)
check(boot[:8]==b'ANDROID!' and struct.unpack_from('<II',boot,36)==(4096,2) and boot[64:576].rstrip(b'\0')==cmd.encode(),'boot v2 / internal / ABI')
root='private-r3/rootfs.img'
def fs(op,path):
    return sp.run(['debugfs','-R',op+' '+path,root],capture_output=True,check=True).stdout
check(fs('cat',f'/usr/lib/spacewar/boot/{v}/boot.img')==boot,'boot.img не совпал с установленным пакетом')
check(b'SPACEDEB13' in fs('cat','/etc/spacewar-release').splitlines(),'нет идентификатора ОС')
key='/etc/apt/keyrings/spacewar.asc'
fingerprint='E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A'
pub=(src/'packaging/apt/archive-key.asc').read_bytes()
check(pub.startswith(b'-----BEGIN PGP PUBLIC KEY BLOCK-----') and fs('cat',key)==pub,'открытый ключ в образе')
expected='Types: deb\nURIs: https://stanislavdev987.github.io/debian-spacewar/apt\nSuites: trixie-spacewar\nComponents: main\nArchitectures: arm64\nSigned-By: /etc/apt/keyrings/spacewar.asc E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A\nCheck-Date: yes\nCheck-Valid-Until: yes\nValid-Until-Max: 1814400\nBy-Hash: force\n'
check(fs('cat','/etc/apt/sources.list.d/spacewar.sources')==expected.encode('ascii'),'настройки APT в образе')
check(b'apt-guard record' in fs('cat','/etc/apt/apt.conf.d/94spacewar'),'APT hook в образе')
guard='usr/lib/spacewar/apt-guard'
expected_guard=(src/'packaging/apt/apt-guard').read_bytes()
check(fs('cat','/'+guard)==expected_guard,'версия apt-guard в образе')
import tarfile
with sp.Popen(['dpkg-deb','--fsys-tarfile','release/spacewar-system_0.1.0-1+ci49972059687_arm64.deb'],stdout=sp.PIPE) as deb:
    hits=[]
    with tarfile.open(fileobj=deb.stdout,mode='r|*') as data:
        for entry in data:
            if entry.name.removeprefix('./')==guard:
                check(entry.isfile() and entry.mode==0o755 and (entry.uid,entry.gid)==(0,0),'метаданные apt-guard в DEB')
                hits.append(data.extractfile(entry).read())
    while deb.stdout.read(64*1024): pass
    check(deb.wait()==0 and hits==[expected_guard],'apt-guard из spacewar-system не совпал')
check(b'Pin-Priority: -1' in fs('cat','/etc/apt/preferences.d/spacewar'),'изоляция APT в образе')
base='/usr/lib/firmware/qcom/sm7325/nothing/spacewar/'
for f,n in [('/usr/lib/systemd/systemd',None),(f'/usr/lib/modules/{v}/modules.dep',None),('/usr/share/doc/spacewar-firmware-local/SHA256SUMS',None),(base+'focaltech_ts_novatek.bin',119284),(base+'adsp.mbn',18913104),('/root/spacewar-login.hash',None),('/etc/spacewar-grow-userdata',0)]:
    result=fs('stat',f)
    size=re.search(rb'\bSize:\s*(\d+)',result)
    check(b'Type: regular' in result and size and (int(size[1])==n if n is not None else int(size[1])>0),f)
    if f.startswith('/root/'):check(re.search(rb'Mode:\s+0600\b',result) and re.search(rb'User:\s+0\b',result),f)
PY
keycopy="$w/r3-archive-key.asc"
if [[ -e "$keycopy" || -L "$keycopy" ]]; then
    [[ -f "$keycopy" && ! -L "$keycopy" && -O "$keycopy" ]] && cmp -s "$src/packaging/apt/archive-key.asc" "$keycopy" || die 'Старый ключ в домашнем каталоге не совпал'
else
    cp -- "$src/packaging/apt/archive-key.asc" "$keycopy"
fi
printf '%s\n' 'Spacewar №10, local preparation r3' > "$run/ready"
mv -T -- "$run/ready" "$w/$marker"
printf 'SPACEWAR_10_LOCAL_OK\n%s\n%s\n' "$w/release/boot.img" "$w/private-r3/rootfs.img"

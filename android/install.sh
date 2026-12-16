#!/usr/bin/env bash
# Локальная установка после отдельного согласия, никаких глобальных замен SDK.
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "$0")" && pwd)
source "$here/env.sh"
[[ "$(uname -m)" == aarch64 && "$(dpkg --print-architecture)" == arm64 && $EUID -ne 0 ]] || {
    echo 'Нужен обычный пользователь Debian ARM64.' >&2; exit 1; }
[[ ${1:-} == --accept-android-sdk-and-preview-licenses ]] || {
    echo "Сначала прочитайте лицензии Google SDK и Preview (README.md). Пакеты не загружены."; exit 2; }
[[ "$SPACEWAR_HOME" == /* && "$SPACEWAR_HOME" != *[[:space:]]* && ! -e "$SPACEWAR_HOME" ]] ||
    { echo "Нужен новый абсолютный путь SPACEWAR_HOME без пробелов."; exit 1; }
for bin in javac cmake ninja curl tar unzip readelf adb fastboot; do command -v "$bin" >/dev/null; done
cache=${SPACEWAR_DOWNLOADS:-$HOME/.cache/spacewar-downloads}
mkdir -p "$cache" "$(dirname "$SPACEWAR_HOME")"
scratch=$(mktemp -d "$SPACEWAR_HOME".XXXXXX)
trap 'rm -rf -- "$scratch"' EXIT
cd "$cache"
ndk=android-ndk-r31-beta1-linux-arm64.zip
platform=platform-36_r02.zip
sdk=build-tools_r36.1_linux.zip
bt=android-build-tools-36.1.0-linux-arm64-20260522.tar.xz
jdk=OpenJDK17U-jdk_aarch64_linux_hotspot_17.0.21.1_2.tar.gz
gradle=gradle-9.1.0-bin.zip
fetch() {
    local file=$1 url want
    shift
    want=$(awk -v f="$file" '$2==f {print $1}' "$here/hosts.sha256")
    [[ "$want" =~ ^[0-9a-f]{64}$ ]]
    if [[ -f $file ]]; then echo "$want  $file" | sha256sum -c -; return; fi
    for url; do
        if curl --proto '=https' --proto-redir '=https' --fail --location --retry 3 --connect-timeout 25 --show-error --silent "$url/$file" -o "$scratch/temp" &&
           echo "$want  $scratch/temp" | sha256sum -c -; then
            mv -- "$scratch/temp" "$file"; return
        fi
    done
    echo "Ошибка проверки или загрузки $file." >&2; return 1
}
for f in "$ndk" "$platform" "$sdk"; do
    fetch "$f" https://dl.google.com/android/repository https://redirector.gvt1.com/edgedl/android/repository
done
fetch "$bt" https://github.com/Commit451/android-arm-build-tools/releases/download/platform-tools-36.1.0
fetch "$jdk" https://github.com/adoptium/temurin17-binaries/releases/download/jdk-17.0.21.1%2B2
fetch "$gradle" https://services.gradle.org/distributions https://downloads.gradle.org/distributions
sha256sum -c "$here/hosts.sha256"
s=$scratch/sdk
mkdir -p "$s"/{build-tools,ndk,platforms,platform-tools} "$scratch"/{bt,pt,jdk17}
tar --no-same-owner -xzf "$jdk" -C "$scratch/jdk17" --strip-components=1
unzip -qo "$gradle" -d "$scratch"
unzip -qo "$sdk" -d "$scratch/bt"
unzip -qo "$platform" -d "$scratch/pt"
unzip -qo "$ndk" -d "$scratch"
mv "$scratch"/pt/* "$s/platforms/android-36"
b=$s/build-tools/36.1.0
mv "$scratch"/bt/* "$b"
grep -Eq '^Pkg.Revision[[:space:]]*=[[:space:]]*36\.1\.0[[:space:]]*$' "$b/source.properties"
# Дистрибутив Google даёт JVM-инструменты, но не ARM64 ELF для 36.1.0.
# Сохраняем структуру ZIP для AGP, заменяем только вызываемые утилиты.
tar --no-same-owner -xJf "$bt" -C "$b" ./aapt2 ./aidl ./split-select ./zipalign
for n in adb fastboot; do ln -s "/usr/bin/$n" "$s/platform-tools/$n"; done
n=$s/ndk/$SPACEWAR_NDK
mv "$scratch/android-ndk-r31-beta1" "$n"
grep -Fq "Pkg.BaseRevision = $SPACEWAR_NDK" "$n/source.properties"
# Старые CMake/AGP могут использовать Linux-тег без учёта host CPU.
for p in "$n/toolchains/llvm/prebuilt" "$n/prebuilt"; do
    if [[ -d "$p/linux-arm64" && ! -e "$p/linux-x86_64" ]]; then ln -s linux-arm64 "$p/linux-x86_64"; fi
done
for exe in "$b"/{aapt2,aidl,zipalign,split-select} "$n"/toolchains/llvm/prebuilt/linux-arm64/bin/{clang,llvm-strip,ld.lld} "$scratch/jdk17/bin/java"; do
    LC_ALL=C readelf -h "$exe" | grep 'Machine:.*AArch64' >/dev/null || { echo "Не ARM64: $exe"; exit 1; }
done
test -s "$s/platforms/android-36/android.jar"
rmdir "$scratch"/{pt,bt}
mv -T "$scratch" "$SPACEWAR_HOME"
trap - EXIT
bash "$here/check.sh"

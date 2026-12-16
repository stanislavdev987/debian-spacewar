#!/usr/bin/env bash
# Всегда отдельная копия, без работы с ключами.
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "$0")" && pwd)
source "$here/env.sh"
if [[ $# != 2 || -e $2 || -L $2 ]]; then
    echo "Использование: $0 --probe|КАТАЛОГ_LMG НОВЫЙ_КАТАЛОГ" >&2; exit 1
fi
"$here/check.sh"
dest=$(realpath -m "$2")
ver=$(/usr/bin/cmake --version | awk 'NR==1 {print $3}')
flags=()
if [[ $1 == --probe ]]; then
    cp -R "$here/probe" "$dest"
    printf 'org.gradle.jvmargs=-Xmx4096m -Dfile.encoding=UTF-8\n' >"$dest/gradle.properties"
    flags+=(--probe)
else
    python3 "$here/prepare-lmg.py" "$1" "$dest" "$ver" "$SPACEWAR_NDK"
fi
cd "$dest"
printf 'sdk.dir=%s\ncmake.dir=/usr\n' "$ANDROID_HOME" >local.properties
jvm=$(sed -n 's/^org.gradle.jvmargs=//p' gradle.properties)
# -D перекрывает оставшийся от старой сборки пользовательский gradle.properties.
"$SPACEWAR_HOME/gradle-9.1.0/bin/gradle" --no-daemon --no-parallel --max-workers=2 \
    "-Dorg.gradle.jvmargs=$jvm" -Pkotlin.compiler.execution.strategy=in-process \
    -Pandroid.builder.sdkDownload=false -PndkRev="$SPACEWAR_NDK" -PcmakeRev="$ver" \
    -Pandroid.aapt2FromMavenOverride="$ANDROID_HOME/build-tools/36.1.0/aapt2" \
    :app:assembleRelease
python3 "$here/verify.py" app/build/outputs "${flags[@]}"

#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
[[ $(uname -m) == aarch64 ]] || { echo "Тест предназначен для Linux ARM64.";exit 1; }
for java in "$JAVA_HOME/bin/java" "$JAVA_17_HOME/bin/java";do "$java" -version; done
adb version
fastboot --version
aapt2 version
d8 --version
"$JAVA_HOME/bin/java" -cp "$ANDROID_HOME/build-tools/36.1.0/lib/d8.jar" com.android.tools.r8.R8 --version
cmake --version
ninja --version
gradle --version
clang=$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/linux-arm64/bin/aarch64-linux-android29-clang++
"$clang" --version
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
"$clang" -fPIC -shared -std=c++17 -O2 "$(dirname "$0")/probe/app/src/main/cpp/probe.cpp" -landroid -o "$tmp/probe.so"
LC_ALL=C readelf -h "$tmp/probe.so" | grep 'Machine:.*AArch64'
readelf -Ws "$tmp/probe.so" | grep 'Java_com_spacewar_test_MainActivity_probe'

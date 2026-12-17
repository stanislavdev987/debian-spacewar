#!/bin/bash
# Exact original #10 cache. Private outputs stay on this disposable runner.
set -euo pipefail
umask 077
repo=$PWD
here=$repo/extras/personal/qa-r3
[[ $(id -u) -ne 0 && $(uname -m) == aarch64 && $TERMUX_VERSION == QA-Linux-ARM64 ]]
w=$HOME/spacewar-10
mkdir -m 700 "$w" "$w/debs"
mv -- "$ARTIFACT_INPUT" "$w/release"
mv -- "$ARTIFACT_ZIP" "$w/ci.zip"
chmod 0700 "$w/release"
d=$w/debs
fetch() { /usr/bin/curl --disable --proto '=https' --proto-redir '=https' -fLsS --retry 2 -o "$2" "$1"; }
rev=cc01a8900344afb8a8e254f7bb607d1b4affeb3c
fetch "https://codeload.github.com/mainlining/firmware-nothing-spacewar/tar.gz/$rev" "$w/fw.tar.gz"
for name in firmware-atheros firmware-qcom-soc; do
  f="$(printf '%s_20250410-2_all.deb' "$name")"
  fetch "https://deb.debian.org/debian/pool/non-free-firmware/f/firmware-nonfree/$f" "$d/$f"
done
(cd "$w"; sha256sum --strict -c - <<'MANIFEST'
ebfa6a816371ccd25c5ea8c31680ccd92701d6ae29b22c779359e465bdd0328e  ci.zip
3cc55c66647ffce3fcd532029f1b684b23cb90f2d243f88941576496c1a1a003  fw.tar.gz
8387a45e9307052858185620ab30efebbf9660b072d6c8309673bf112e291f35  debs/firmware-atheros_20250410-2_all.deb
793d3b514e6d79644a2fa8ce97abc82570b8db3d17c2f723708841c9affb151f  debs/firmware-qcom-soc_20250410-2_all.deb
MANIFEST
)
(cd "$here/r3"; sha256sum --strict -c - <<'MANIFEST'
1220a4e4c2834b946e9c661566f5858b125481863824616b84f35ce346c80ca2  prepare-10.sh
3dce8552ae5307ab26898aa2824106a54bf65ccb83a35aff415d22ec109ebd21  check-pages.py
fb3bc27b7b9b634ecd08e12f7547f04ce03364ca38b18f459cd6fbabaab0a055  prepare-personal-fixed.py
ded57f81e1411103e979f0aaebb0b6a437ea1b147a3ae11841aea1b7e2622b32  prepare-private-fixed.py
MANIFEST
)
df -h "$w"
b=$PREFIX/bin
export SW_QA_NETWORK="$w/network.log" SW_QA_DENIED="$w/deny.log"
cat > "$b/curl" <<'WRAP'
#!/bin/bash
set -euo pipefail
n=0
for a in "$@"; do
  case $a in
    http://*|https://*)
      [[ "$a" =~ ^https://stanislavdev987\.github\.io/debian-spacewar/apt/dists/trixie-spacewar/(InRelease|main/binary-arm64/by-hash/SHA256/[a-f0-9]{64})$ ]] ||
        { printf 'blocked extra network fetch\n' >&2; exit 89; }
      printf '%s\n' "$a" >> "$SW_QA_NETWORK"
      n=$((n+1))
      ;;
  esac
done
[[ $n -eq 1 ]]
exec /usr/bin/curl "$@"
WRAP
for n in ln mount umount adb fastboot termux-adb termux-fastboot; do
  cat > "$b/$n" <<'DENY'
#!/bin/bash
printf '%s\n' "$(basename "$0")" >> "$SW_QA_DENIED"
printf '%s: Permission denied (QA guard)\n' "$(basename "$0")" >&2
exit 1
DENY
  chmod 0700 "$b/$n"
done
chmod 0700 "$b/curl"
# Assert actual syscall fault injection, not only the PATH-level shim.
printf 'probe\n' > "$w/deny-source"
if /usr/bin/strace -f -qq -o "$w/deny-link.trace" -e trace=linkat \
  -e inject=linkat:error=EPERM /usr/bin/ln "$w/deny-source" "$w/deny-target"; then
    echo 'Hardlink enforcement did not work' >&2; exit 1
fi
test ! -e "$w/deny-target"
grep -E 'EPERM.*INJECTED' "$w/deny-link.trace"
python3 -IB "$here/pty.py" "$here"

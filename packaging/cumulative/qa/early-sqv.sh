#!/bin/bash
# Set up exact upstream pinned native Debian toolchain before downloading root images.
set -euo pipefail
export LC_ALL=C
q="$PWD/packaging/cumulative/qa"
[[ ${GITHUB_REPOSITORY:-} == stanislavdev987/debian-spacewar &&
    ${GITHUB_REF:-} == refs/heads/qa/cumulative-native-12 &&
    $(uname -m) == aarch64 && $EUID != 0 &&
    ! -v GH_TOKEN && ! -v GITHUB_TOKEN && ! -v APT_SIGNING_SUBKEY_B64 ]]
d=$(mktemp -d /tmp/sw-cumulative-sqv.XXXXXXXX)
mkdir "$d"/{rt,bin}
while read -r sha path; do
    [[ $sha =~ ^[0-9a-f]{64}$ && $path == pool/main/*_arm64.deb ]]
    curl --proto '=https' --proto-redir '=https' -fLsS --max-time 90 --retry 2 "https://deb.debian.org/debian/$path" -o "$d/file.deb"
    printf '%s  %s\n' "$sha" "$d/file.deb" | sha256sum --strict -c -
    dpkg-deb -x "$d/file.deb" "$d/rt"
done <"$q/sqv-runtime.sha"
lib="$d/rt/usr/lib/aarch64-linux-gnu"
printf '#!/bin/sh\nexec "%s" --library-path "%s" "%s" "$@"\n'     "$lib/ld-linux-aarch64.so.1" "$lib" "$d/rt/usr/bin/sqv" >"$d/bin/sqv"
chmod 0755 "$d/bin/sqv"
"$d/bin/sqv" --version | grep -Eq '(^| )1\.3\.0( |$)'
"$d/bin/sqv" --help >"$d/help"
grep -Fq -- '--cleartext' "$d/help"
grep -Fq -- '--output' "$d/help"
base=https://github.com/stanislavdev987/debian-spacewar/releases/download/apt-50097000800
for n in SHA256SUMS SHA256SUMS.asc; do
    curl --proto '=https' --proto-redir '=https' -fLsS --max-time 90 --retry 2 --max-filesize 8192 "$base/$n" -o "$d/$n"
done
printf '%s  %s\n' c008fc48f348ed54d5663ec5fd17d862ac28795756c47edb4764a256e69f7c2b "$d/SHA256SUMS" | sha256sum --strict -c -
printf '%s  %s\n' 69f385856b8e37541e5d22a999b76a4945f24bfbe9de0abd79a1598cd3484045 packaging/apt/archive-key.asc | sha256sum --strict -c -
[[ $("$d/bin/sqv" --keyring packaging/apt/archive-key.asc "$d/SHA256SUMS.asc" "$d/SHA256SUMS") == E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A ]]
sudo chown -R root:root "$d"
sudo chmod 0755 "$d"
[[ -x "$d/bin/sqv" && $("$d/bin/sqv" --version) == *1.3.0* ]]
printf 'SW_QA_SQV_DIR=%s\n' "$d" >>"$GITHUB_ENV"
echo SPACEWAR_NATIVE_QA_PINNED_TRIXIE_SQV_SELF_CHECK_OK

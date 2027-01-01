#!/bin/bash
# SPDX-License-Identifier: MIT
# Run after test-package.sh in the same disposable container with read-only inputs.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && -f /.dockerenv && $EUID == 0 && -z ${APT_SIGNING_SUBKEY_B64:-} ]]
[[ $(dpkg --print-architecture) == arm64 && -e /tmp/older.deb && ! -e /usr/bin/spacewar-camera ]]
export DEBIAN_FRONTEND=noninteractive LC_ALL=C
apt-get install -y --no-install-recommends gpg gpg-agent sqv gnome-snapshot
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
chown nobody:nogroup "$work"
runuser -u nobody -- python3 -B /src/test-apt.py "$work"
chmod 755 "$work"
cd "$work"
mkdir -p etc/apt/keyrings var/lib/apt/lists/partial
install -m644 test.asc etc/apt/keyrings/spacewar.asc
echo "deb [signed-by=$work/test.asc by-hash=force] file:$work/repo trixie-spacewar main" > test.list
# Use a private list directory and the actual Spacewar guard with a file: test URI.
opts=(-o "Dir::Etc::sourcelist=$work/test.list" -o Dir::Etc::sourceparts=- -o "Dir::State::lists=$work/var/lib/apt/lists" -o APT::Update::Error-Mode=any)
mv repo1 repo
apt-get "${opts[@]}" update
releases=(var/lib/apt/lists/*_InRelease)
[[ ${#releases[@]} == 1 && -s ${releases[0]} ]]
prefix=$(basename "${releases[0]}" InRelease)
sed -e "s|^PREFIX = .*|PREFIX = \"$prefix\"|" -e "s|^ROOT = .*|ROOT = Path(\"$work\")|" /project/packaging/apt/apt-guard > guard
chmod 755 guard
opts+=(-o "APT::Update::Post-Invoke-Success::=$work/guard record" -o "DPkg::Pre-Install-Pkgs::=$work/guard install")
apt-get "${opts[@]}" update
apt-get "${opts[@]}" install -y spacewar-workstation
test ! -e /usr/bin/spacewar-camera
if printf '%s\n' /out/*.deb | ./guard install 2>error; then exit 1; fi
grep -F 'unlisted Spacewar package' error
for gen in 2 3; do
    mv repo "old$gen"
    mv "repo$gen" repo
    apt-get "${opts[@]}" update
    ./guard check
    test "$(cut -d' ' -f1 var/lib/spacewar/apt/last)" = "$gen"
    if [[ $gen == 2 ]]; then
        apt-get "${opts[@]}" -s --no-install-recommends full-upgrade > opt-out
        if grep -F 'Inst spacewar-camera ' opt-out; then exit 1; fi
        apt "${opts[@]}" -s upgrade > standard
        grep -F 'Inst spacewar-camera ' standard
    fi
    apt-get "${opts[@]}" --no-remove -y full-upgrade
    test "$(dpkg-query -W -f='${Version}' spacewar-workstation)" = "0.1.1-1+ci$gen"
    spacewar-cam --version | grep -F '0.8.0+spacewar'
    if [[ $gen == 2 ]]; then
        install -d /var/lib/spacewar-camera
        echo '{}' > /var/lib/spacewar-camera/tuning.json
    fi
done
test "$(dpkg-query -W -f='${Version}' spacewar-camera)" = "$(dpkg-deb -f /out/*.deb Version)"
grep -Fx '{}' /var/lib/spacewar-camera/tuning.json
printf '%s\n' /out/*.deb | ./guard install
apt-get "${opts[@]}" -y purge spacewar-camera
test "$(dpkg-query -W -f='${db:Status-Status}' spacewar-workstation)" = installed
test ! -e /var/lib/spacewar-camera/tuning.json
echo SPACEWAR_CAMERA_SIGNED_APT_UPGRADE_OK

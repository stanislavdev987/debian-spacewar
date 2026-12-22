#!/bin/bash
# SPDX-License-Identifier: MIT
# CI only: boot a disposable Debian 13 with real systemd and run test-apt-hook.py.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $EUID == 0 && $(uname -m) == aarch64 ]] ||
    { echo 'Only for root on a disposable ARM64 GitHub runner' >&2; exit 1; }
src=$(dirname "$(realpath "$0")")
image=debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
work=$(mktemp -d)
root=$work/root
name=spacewar-hook-$$
trap 'docker rm -f "$name" >/dev/null 2>&1 || :; rm -rf --one-file-system -- "$work"' EXIT
docker run --name "$name" "$image" bash -euc '
    apt-get update
    apt-get install -y --no-install-recommends systemd systemd-sysv dbus python3'
mkdir "$root"
docker export "$name" | tar -C "$root" --numeric-owner -xpf -
rm -f "$root/.dockerenv"
# A fixed machine ID skips the interactive first-boot questions.
tr -d - < /proc/sys/kernel/random/uuid > "$root/etc/machine-id"
mkdir -p "$root/opt/src" "$root/etc/systemd/system/multi-user.target.wants"
cp -r "$src/." "$root/opt/src/"
cat > "$root/etc/systemd/system/hook-test.service" <<'UNIT'
[Unit]
SuccessAction=poweroff
FailureAction=poweroff
[Service]
Type=exec
Environment=SPACEWAR_DISPOSABLE=1 DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8
ExecStart=/usr/bin/python3 -IB /opt/src/test-apt-hook.py /opt/src
ExecStopPost=/bin/sh -c 'journalctl --no-pager -o short-monotonic -u hook-test -u spacewar-auto-enable-ab -u spacewar-r3-stage.timer > /var/lib/spacewar-hook-test/journal.txt'
RuntimeMaxSec=8min
StandardOutput=journal+console
StandardError=journal+console
UNIT
ln -s ../hook-test.service "$root/etc/systemd/system/multi-user.target.wants/"
# The unit's real ConditionKernelCommandLine reads PID 1's arguments in a container.
timeout --kill-after=30 600 systemd-nspawn --quiet --directory="$root" --machine="$name" \
    --private-network --boot spacewar.recovery=r3 || echo "nspawn: $?"
cat "$root/var/lib/spacewar-hook-test/journal.txt" || :
[[ $(cat "$root/var/lib/spacewar-hook-test/result") == OK ]]
echo SPACEWAR_APT_HOOK_REAL_SYSTEMD_OK

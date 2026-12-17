#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Run only in a dedicated Debian VM (snapshot/overlay), never on a user's real phone.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
[[ "${SPACEWAR_DISPOSABLE_VM:-}" == YES && -f /run/spacewar-disposable-vm && $EUID -eq 0 ]] && { [[ "$(systemd-detect-virt)" == qemu ]] || grep -aq linux,dummy-virt /proc/device-tree/model; } || {
    echo 'Тест только для отдельной QEMU VM: SPACEWAR_DISPOSABLE_VM=YES от root' >&2; exit 64; }
test ! -e /etc/spacewar/ssh
deny() {
    if "$@"; then printf 'Недопустимый успешный вызов: %s\n' "$1" >&2; return 1; fi
}
deny getent passwd swsmoke >/dev/null
test -x /usr/sbin/spacewar-ssh
test -x /usr/sbin/spacewar-build
test -x /usr/bin/spacewar-mode
test -x /usr/bin/sudo
test -x /usr/bin/ssh
m=$(mktemp -d)
trap 'rm -rf -- "$m"' EXIT
id_user=swsmoke
useradd -m -s /bin/bash -G sudo "$id_user"
# Random, unpublished password so PAM account state permits key login. SSH
# explicitly prohibits password auth even for this account.
password=$(head -c 24 /dev/urandom | base64)
printf '%s:%s\n' "$id_user" "$password" | chpasswd
ssh-keygen -t ed25519 -N '' -q -f "$m/user"
ssh-keygen -t ed25519 -N '' -q -f "$m/wrong"
deny systemctl is-active --quiet spacewar-sshd.service
spacewar-ssh setup "$id_user" "$m/user.pub" 127.0.0.1 2222
deny systemctl is-active --quiet spacewar-sshd.service
spacewar-ssh start
{
  printf '[127.0.0.1]:2222 '
  cut -d' ' -f1-2 /etc/spacewar/ssh/host_ed25519.pub
} >"$m/hosts"
opts=(-o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$m/hosts"
    -o IdentitiesOnly=yes -o ConnectTimeout=20)
addr=127.0.0.1
uid=$(id -u "$id_user")
as_user() (
    cd "/home/$id_user"
    exec setpriv --reuid="$uid" --regid="$(id -g "$id_user")" --init-groups --reset-env -- "$@"
)
admin() {
    # Authenticate via stdin, no credentials in argv, sudoers or the serial log.
    printf '%s\n' "$password" | as_user /usr/bin/sudo -k -S -p '' -- "$@"
}
deny as_user /usr/bin/sudo -kn -- /usr/bin/true
sudo -V | sed -n '1p'
out=
for _ in {1..10}; do
    if out=$(ssh "${opts[@]}" -p 2222 -i "$m/user" "$id_user@$addr" 'id -u') && [[ "$out" == "$uid" ]]; then break; fi
    sleep 1
done
[[ "$out" == "$uid" ]]
deny ssh "${opts[@]}" -p 2222 -i "$m/wrong" "$id_user@$addr" true
deny ssh "${opts[@]}" -p 2222 -i "$m/user" "root@$addr" true
deny ssh "${opts[@]}" -p 2222 -i "$m/user" -o PubkeyAuthentication=no "$id_user@$addr" true
printf 'local test only\n' >"$m/payload"
scp "${opts[@]}" -P 2222 -i "$m/user" "$m/payload" "$id_user@$addr:scp-file"
printf 'put %s/payload sftp-file\n' "$m"|sftp "${opts[@]}" -P 2222 -i "$m/user" -b - "$id_user@$addr"
cmp "$m/payload" "/home/$id_user/scp-file"
cmp "$m/payload" "/home/$id_user/sftp-file"
if command -v rsync >/dev/null; then
    rs=(ssh "${opts[@]}" -p 2222 -i "$m/user")
    printf -v r '%q ' "${rs[@]}"
    rsync -e "$r" "$m/payload" "$id_user@$addr:rsync-file"
    cmp "$m/payload" "/home/$id_user/rsync-file"
fi
systemctl is-active --quiet systemd-logind
admin /usr/sbin/spacewar-build start test -- /bin/sh -ec '
    test "$(id -u)" -ne 0
    grep -Eq "^NoNewPrivs:[[:space:]]+1$" /proc/self/status
    id -u >build.uid
    exec sleep 300'
for _ in {1..15}; do
    [[ -s /home/$id_user/build.uid ]] && break
    sleep 1
done
[[ "$(cat "/home/$id_user/build.uid")" == "$uid" ]]
systemd-inhibit --list --no-pager | grep 'Build test'
# Preserve an existing authenticated TCP connection across target isolation.
ssh "${opts[@]}" -p 2222 -i "$m/user" -M -S "$m/master" -Nf "$id_user@$addr"
spacewar-mode server --stop-gnome
systemctl is-active --quiet "sw-build-u$uid-test.service"
systemctl is-active --quiet spacewar-sshd.service
systemctl is-active --quiet NetworkManager.service
[[ "$(ssh "${opts[@]}" -p 2222 -i "$m/user" "$id_user@$addr" 'id -u')" == "$uid" ]]
ssh -O check -S "$m/master" -p 2222 "$id_user@$addr"
# No fallback to a new TCP connection if the original one was destroyed.
[[ $(ssh "${opts[@]}" -o ProxyCommand=false -S "$m/master" -p 2222 "$id_user@$addr" 'id -u') == "$uid" ]]
ssh -O exit -S "$m/master" -p 2222 "$id_user@$addr"
echo SPACEWAR_SSH_PERSIST_OK
admin /usr/sbin/spacewar-build stop test
unset password
if systemd-inhibit --list --no-pager | grep 'Build test'; then echo 'inhibitor not released' >&2; exit 1; fi
spacewar-ssh stop
deny systemctl is-active --quiet spacewar-sshd.service
echo SPACEWAR_BUILD_SERVER_VM_OK

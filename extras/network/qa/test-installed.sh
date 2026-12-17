#!/bin/bash
# SPDX-License-Identifier: MIT
# Only on an isolated, disposable QEMU copy of original Debian ARM64 #10.
set -euo pipefail
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
[[ $EUID == 0 && "$(uname -m)" == aarch64 && -f /run/spacewar-disposable-vm ]]
[[ $(systemd-detect-virt) == qemu || $(systemd-detect-virt) == kvm ]]
test -d /sys/module/veth
reject() {
    if "$@"; then printf 'Недопустимый успех: %s\n' "$1" >&2; return 1; fi
}
deb=/root/network-candidate.deb
[[ $(dpkg-query -W -f='${Version}' spacewar-workstation) == 0.1.1-1+ci49972059687 ]]
test -f /etc/spacewar/ssh/host_ed25519.pub
before=$(sha256sum /etc/apt/keyrings/spacewar.asc /etc/apt/sources.list.d/spacewar.sources \
 /etc/spacewar/ssh/host_ed25519.pub /usr/lib/spacewar/boot/7.2.9-spacewar49972059687/boot.img)
printf 'sentinel\n' > /home/swsmoke/network-qa-keep
version=$(dpkg-deb -f "$deb" Version)
dpkg --compare-versions "$version" gt 0.1.1-1+ci49972059687
dpkg -i "$deb"
[[ "$before" == "$(sha256sum /etc/apt/keyrings/spacewar.asc /etc/apt/sources.list.d/spacewar.sources \
 /etc/spacewar/ssh/host_ed25519.pub /usr/lib/spacewar/boot/7.2.9-spacewar49972059687/boot.img)" ]]
grep -Fxq sentinel /home/swsmoke/network-qa-keep
[[ $(dpkg-query -W -f='${Version}' spacewar-workstation) == "$version" ]]
[[ -z $(dpkg --audit) ]]
test ! -e /etc/spacewar/ssh/network.uuid
systemctl daemon-reload
for unit in ssh.service ssh.socket spacewar-sshd.service; do
  reject systemctl is-active --quiet "$unit"
  reject systemctl is-enabled --quiet "$unit"
done
printf 'SPACEWAR_WORKSTATION_INPLACE_OK no_reflash preserved_apt_key_source_boot_hostkey_home\n'
# Simulate only the L2-to-SSH path, never route to any external network.
ip netns add swqa-router
ip link add swqa-client type veth peer name swqa-router0
ip link set swqa-router0 netns swqa-router
ip -n swqa-router address add 198.18.0.1/24 dev swqa-router0
ip -n swqa-router link set swqa-router0 up
ip -n swqa-router link set lo up
m=$(mktemp -d)
arp_mac=$(cat /sys/class/net/swqa-client/address)
ip netns exec swqa-router dnsmasq --no-daemon --no-hosts --no-resolv \
 --listen-address=198.18.0.1 --bind-interfaces --interface=swqa-router0 \
 --dhcp-range=198.18.0.40,198.18.0.60,255.255.255.0,2m \
 --dhcp-host="$arp_mac,198.18.0.40" \
 --dhcp-option=option:dns-server,198.18.0.1 --address=/spacewar-qa.test/198.18.0.42 \
 --dhcp-leasefile="$m/lease" >"$m/dnsmasq.log" 2>&1 &
server=$!
trap 'kill "$server" 2>/dev/null || :; ip netns del swqa-router; rm -rf -- "$m"' EXIT
uuid=9014ddbd-43bc-4259-b726-f17306f6190b
other=bc9c3e37-4833-4c42-8450-14164b728869
nmcli connection add type ethernet ifname swqa-client con-name swqa-main connection.uuid "$uuid" \
    connection.autoconnect no ipv4.method auto ipv6.method disabled
nmcli connection add type ethernet ifname swqa-client con-name swqa-other connection.uuid "$other" \
    connection.autoconnect no ipv4.method manual ipv4.addresses 198.18.0.40/24 ipv6.method disabled
nmcli --wait 30 con up uuid "$uuid"
verify_dhcp() {
    nmcli -g IP4.ADDRESS device show swqa-client | grep -Fxq 198.18.0.40/24
    nmcli -g IP4.DNS device show swqa-client | grep -Fxq 198.18.0.1
    resolvectl flush-caches
    resolvectl -4 query spacewar-qa.test | grep -Fq 198.18.0.42
    systemctl is-active --quiet systemd-resolved
    systemctl is-active --quiet NetworkManager
    reject systemctl is-active --quiet display-manager
}
verify_dhcp
echo SPACEWAR_VETH_DHCP_DNS_HEADLESS_OK
ssh-keygen -t ed25519 -N '' -q -f "$m/new"
ssh-keygen -t ed25519 -N '' -q -f "$m/bad"
addr=198.18.0.40
port=2222
spacewar-ssh setup swsmoke "$m/new.pub" "$addr" "$port"
reject systemctl is-active --quiet spacewar-sshd.service
spacewar-ssh enable --network "$uuid"
{
  printf '[%s]:%s ' "$addr" "$port"
  cut -d' ' -f1-2 /etc/spacewar/ssh/host_ed25519.pub
} >"$m/hosts"
opts=(-o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$m/hosts"
      -o IdentitiesOnly=yes -o ConnectTimeout=3)
ssh_test() {
    local uid
    uid=$(ssh "${opts[@]}" -p "$port" -i "$m/new" "swsmoke@$addr" 'id -u') || return
    [[ "$uid" == "$(id -u swsmoke)" ]]
}
service=spacewar-sshd.service
wait_stopped() {
    for _ in {1..20}; do
        if ! systemctl is-active --quiet "$service"; then return 0; fi
        sleep .25
    done
    return 1
}
wait_connected() {
    for _ in {1..20}; do
        if systemctl is-active --quiet "$service" && ssh_test; then return 0; fi
        sleep .25
    done
    journalctl -u "$service" -u NetworkManager-dispatcher -n 25 --no-pager
    return 1
}
wait_connected
reject ssh "${opts[@]}" -p "$port" -i "$m/bad" "swsmoke@$addr" true
reject ssh "${opts[@]}" -p "$port" -i "$m/new" "root@$addr" true
reject ssh "${opts[@]}" -p "$port" -i "$m/new" -o PubkeyAuthentication=no "swsmoke@$addr" true
nmcli con down uuid "$uuid"
wait_stopped
nmcli --wait 30 con up uuid "$other"
sleep 2
reject systemctl is-active --quiet "$service"
reject ssh_test
nmcli con down uuid "$other"
nmcli --wait 30 con up uuid "$uuid"
verify_dhcp
wait_connected
printf 'SPACEWAR_SCOPED_SSH_RECOVERY_OK no_root no_password wrong_key_refused same_address_other_uuid_closed\n'
spacewar-ssh stop
nmcli con down uuid "$uuid"
nmcli --wait 30 con up uuid "$uuid"
sleep 2
reject systemctl is-active --quiet "$service"
spacewar-ssh start
wait_connected
spacewar-ssh disable
nmcli con down uuid "$uuid"
nmcli --wait 30 con up uuid "$uuid"
sleep 2
reject systemctl is-active --quiet "$service"
reject systemctl is-enabled --quiet "$service"
spacewar-ssh network-off
test ! -e /etc/spacewar/ssh/network.uuid
printf 'SPACEWAR_SCOPED_SSH_OPT_OUT_OK\n'

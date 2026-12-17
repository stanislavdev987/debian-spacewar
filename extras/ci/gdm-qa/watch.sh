#!/bin/bash
# SPDX-License-Identifier: MIT
set -eu
export LC_ALL=C
grep -q 'spacewar.qemu-gdm-qa=1' /proc/cmdline
grep -aq linux,dummy-virt /proc/device-tree/compatible
uid_me=$(id -u spacewar)
uid_gdm=$(id -u Debian-gdm)
session(){
  local uid=$1 class=$2 id data
  while read -r id; do
    data=$(loginctl show-session "$id" -p User -p Class -p Type -p Active -p Seat -p VTNr || :)
    for p in "User=$uid" "Class=$class" Type=wayland Active=yes Seat=seat0; do
      grep -Fxq "$p" <<< "$data" || continue 2
    done
    grep -xqE 'VTNr=[1-9][0-9]*' <<< "$data" || continue
    printf '%s\n' "$id"
    return
  done < <(loginctl list-sessions --no-legend | awk '{print $1}')
  return 1
}
as_uid(){
  local who=$1 user
  shift
  user=$(getent passwd "$who" | cut -d: -f1)
  [[ -n $user ]] || return 1
  runuser -u "$user" -- env "XDG_RUNTIME_DIR=/run/user/$who"     "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$who/bus" "$@"
}
verify_repair(){
  local pid status gs
  pid=$(as_uid "$uid_me" systemctl --user show -p MainPID --value org.gnome.Shell@wayland.service)
  [[ $pid =~ ^[1-9][0-9]*$ ]] || return 1
  grep -zFxq DCONF_PROFILE=/run/spacewar-gnome10/profile "/proc/$pid/environ" || return 1
  status=$(as_uid "$uid_me" systemctl --user show -p LoadState --value 'app-spacewar\x2ddisplay\x2dinit@autostart.service')
  [[ $status == masked ]] || return 1
  gs=$(as_uid "$uid_me" env DCONF_PROFILE=/run/spacewar-gnome10/profile gsettings get org.gnome.shell enabled-extensions)
  [[ $gs == '@as []' ]] || return 1
}
shell_up(){
  local uid=$1
  as_uid "$uid" systemctl --user is-active --quiet org.gnome.Shell@wayland.service &&
    test -S "/run/user/$uid/bus"
}
show_failure() {
  ls -la /dev/dri /dev/input /sys/class/drm /run/systemd/user || :
  dmesg | grep -Ei 'drm|GPU|virtio|video|HID' || :
  journalctl -b --no-pager -n80 -u gdm.service -u systemd-logind.service -u "user@$uid_me.service" || :
  journalctl -b --no-pager -n50 "_UID=$uid_me" || :
  loginctl list-sessions --no-legend || :
}
trap '[[ $? == 0 ]] || show_failure' EXIT
echo SPACEWAR_QA_GRAPHICAL_WATCH_STARTED
ls -d /dev/dri/card* /dev/input/event*
test ! -e /root/spacewar-login.hash
passwd -S spacewar | grep -Eq '^spacewar P '
for i in {1..90}; do
  if systemctl is-active --quiet display-manager.service && gdm_id=$(session "$uid_gdm" greeter) && shell_up "$uid_gdm"; then break; fi
  sleep 2
done
test -n "${gdm_id-}" && shell_up "$uid_gdm"
gdm_pid=$(as_uid "$uid_gdm" systemctl --user show -p MainPID --value org.gnome.Shell@wayland.service)
[[ $gdm_pid =~ ^[1-9][0-9]*$ ]]
if grep -zFxq DCONF_PROFILE=/run/spacewar-gnome10/profile "/proc/$gdm_pid/environ"; then
  echo 'The candidate altered the greeter DCONF_PROFILE' >&2
  exit 1
fi
grep -zEq '^DCONF_PROFILE=(gdm|Debian-gdm)$' "/proc/$gdm_pid/environ"
echo SPACEWAR_QA_GDM_PROFILE_STOCK
echo "SPACEWAR_QA_GDM_WAYLAND_GREETER seat0"
for n in {1..110}; do
  if user_id=$(session "$uid_me" user) && shell_up "$uid_me"; then
    for f in /run/user/"$uid_me"/wayland-*; do
      [[ -S $f ]] || continue
      if info=$(as_uid "$uid_me" env "WAYLAND_DISPLAY=${f##*/}" wayland-info) &&
         grep -Fq wl_compositor <<< "$info" && grep -Fq wl_output <<< "$info" &&
         journalctl -b --no-pager -o cat _EXE=/usr/libexec/gdm-session-worker | grep -F 'pam_unix(gdm-password:session): session opened for user spacewar' >/dev/null; then
        if [[ -e /run/spacewar-gnome10/profile ]]; then
          verify_repair
          echo SPACEWAR_QA_REPAIR_POLICY_ACTIVE
        fi
        echo "SPACEWAR_QA_GDM_PAM_LOGIN_OK seat0 user=$uid_me"
        echo "SPACEWAR_QA_GNOME_WAYLAND_CLIENT_OK user=$uid_me"
        # Allow the QMP host time to sample the displayed desktop.
        sleep 12
        systemctl --no-block poweroff
        exit 0
      fi
    done
  fi
  sleep 2
done
exit 1

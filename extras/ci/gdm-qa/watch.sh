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
shell_pid(){
  local uid=$1 p
  for p in $(pgrep -u "$uid" -x gnome-shell); do
    [[ $(readlink "/proc/$p/exe") == /usr/bin/gnome-shell ]] || continue
    printf '%s\n' "$p"
    return
  done
  return 1
}
show_failure() {
  ls -la /dev/dri /dev/input /sys/class/drm /run/systemd/user || :
  ls -ld "/run/user/$uid_gdm/"{,bus,systemd/private} "/run/user/$uid_me/"{,bus,systemd/private} || :
  dmesg | grep -Ei 'drm|GPU|virtio|video|HID' || :
  journalctl -b --no-pager -n55 -u gdm.service -u systemd-logind.service -u "user@$uid_gdm.service" -u "user-runtime-dir@$uid_gdm.service" -u "user@$uid_me.service" || :
  journalctl -b --no-pager -n35 "_UID=$uid_gdm" || :
  journalctl -b --no-pager -n35 "_UID=$uid_me" || :
  loginctl list-sessions --no-legend || :
}
trap '[[ $? == 0 ]] || show_failure' EXIT
echo SPACEWAR_QA_GRAPHICAL_WATCH_STARTED
ls -d /dev/dri/card* /dev/input/event*
test ! -e /root/spacewar-login.hash
passwd -S spacewar | grep -Eq '^spacewar P '
queued=$(cat /root/spacewar-gdm-qa.expected)
shadow=$(getent shadow spacewar | cut -d: -f2)
[[ $queued == "$shadow" && $queued == '$6$'* ]]
unset queued shadow
rm -- /root/spacewar-gdm-qa.expected
echo SPACEWAR_QA_ENROLLED_HASH_EXACT
for i in {1..90}; do
  if systemctl is-active --quiet display-manager.service && gdm_id=$(session "$uid_gdm" greeter) && gdm_pid=$(shell_pid "$uid_gdm") &&
     journalctl -b --no-pager -o cat "_UID=$uid_gdm" "_COMM=gnome-shell" | grep -F 'Registering session with GDM' >/dev/null; then break; fi
  sleep 2
done
test -n "${gdm_id-}"
test -n "${gdm_pid-}"
[[ $gdm_pid =~ ^[1-9][0-9]*$ ]]
if grep -zFxq DCONF_PROFILE=/run/spacewar-gnome10/profile "/proc/$gdm_pid/environ"; then
  echo 'The candidate altered the greeter DCONF_PROFILE' >&2
  exit 1
fi
grep -zEq '^DCONF_PROFILE=(gdm|Debian-gdm)$' "/proc/$gdm_pid/environ"
echo SPACEWAR_QA_GDM_PROFILE_STOCK
echo "SPACEWAR_QA_GDM_WAYLAND_GREETER seat0"
for n in {1..110}; do
  if user_id=$(session "$uid_me" user) && user_pid=$(shell_pid "$uid_me"); then
    for f in /run/user/"$uid_me"/wayland-*; do
      [[ -S $f ]] || continue
      if info=$(as_uid "$uid_me" env "WAYLAND_DISPLAY=${f##*/}" wayland-info) &&
         grep -Fq wl_compositor <<< "$info" && grep -Fq wl_output <<< "$info" &&
         journalctl -b --no-pager -o cat _EXE=/usr/libexec/gdm-session-worker | grep -F 'pam_unix(gdm-password:session): session opened for user spacewar' >/dev/null; then
        if grep -zEq '^LIBGL_ALWAYS_SOFTWARE=(1|true|yes)$|^(GALLIUM_DRIVER|MESA_LOADER_DRIVER_OVERRIDE|GBM_BACKEND)=' "/proc/$user_pid/environ"; then
          echo 'Unexpected forced software renderer' >&2
          exit 1
        fi
        test ! -e /run/spacewar-gnome10/profile
        grep -Fq 'org.gnome.Shell@wayland.service' "/proc/$user_pid/cgroup"
        [[ $(as_uid "$uid_me" gsettings get org.gnome.desktop.a11y.applications screen-keyboard-enabled) == true ]]
        [[ $(as_uid "$uid_me" gsettings get org.gnome.desktop.a11y always-show-universal-access-status) == true ]]
        [[ $(as_uid "$uid_me" gsettings get org.gnome.desktop.input-sources sources) == "[('xkb', 'us'), ('xkb', 'ru')]" ]]
        [[ $(as_uid "$uid_me" gsettings get org.gnome.shell enabled-extensions) == '@as []' ]]
        test "$(dpkg-query -W -f='${db:Status-Status}' gnome-software)" = installed
        test "$(dpkg-query -W -f='${db:Status-Status}' gnome-software-plugin-deb)" = installed
        test "$(dpkg-query -W -f='${db:Status-Status}' packagekit)" = installed
        gs=$(as_uid "$uid_me" gnome-software --version)
        [[ $gs =~ ^gnome-software\ [0-9] ]]
        pk=$(gdbus call --system --dest org.freedesktop.PackageKit \
          --object-path /org/freedesktop/PackageKit \
          --method org.freedesktop.PackageKit.GetDaemonState)
        [[ $pk == "('State:"* ]]
        echo SPACEWAR_QA_PACKAGEKIT_GNOME_SOFTWARE_OK
        if as_uid "$uid_me" systemctl --user is-active --quiet 'app-spacewar\x2ddisplay\x2dinit@autostart.service'; then
          echo 'Unexpected first-login display switch at GNOME startup' >&2
          exit 1
        fi
        python3 -IB -c 'import runpy,sys; assert runpy.run_path("/usr/sbin/spacewar-confirm-boot")["gnome_wayland"](int(sys.argv[1]))' "$uid_me"
        echo SPACEWAR_QA_GNOME_NATIVE_DEFAULTS_OK
        # Publish authenticated-session markers before optional extensions.
        # An extension must not hide a valid GNOME/Xwayland login.
        echo "SPACEWAR_QA_GDM_PAM_LOGIN_OK seat0 user=$uid_me"
        echo "SPACEWAR_QA_GNOME_WAYLAND_CLIENT_OK user=$uid_me"
        # Exercise the installed extension in Shell after checking the stock login.
        # VirtIO has no A063 cutout. Test the non-DSI path and teardown here.
        uuid=spacewar-touch@spacewar.local
        extension() { as_uid "$uid_me" env XDG_CURRENT_DESKTOP=GNOME LC_ALL=C gnome-extensions "$@"; }
        # A Wayland client can already connect before the Shell extensions
        # service answers GetExtensionInfo. Retry only this read-only probe.
        deadline=$((SECONDS + 60))
        until extension info "$uuid" >/dev/null; do
          if ((SECONDS >= deadline)); then
            echo 'GNOME Shell extension service did not become ready' >&2
            exit 1
          fi
          sleep 2
        done
        echo SPACEWAR_QA_SHELL_EXTENSIONS_READY
        for state in active inactive; do
          if [[ $state == active ]]; then extension enable "$uuid"; else extension disable "$uuid"; fi
          for retry in {1..15}; do
            extension list "--$state" | grep -Fxq "$uuid" && break
            sleep 1
          done
          extension info "$uuid" | grep -Eq "State: ${state^^}$"
        done
        echo SPACEWAR_QA_TOUCH_ENABLE_DISABLE_OK
        # Allow the QMP host time to sample the displayed desktop.
        sleep 22
        systemctl --no-block poweroff
        exit 0
      fi
    done
  fi
  sleep 2
done
exit 1

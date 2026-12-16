#!/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail
shopt -s nullglob
root=$(realpath -m "$1"); debs=$(realpath "$2")
cd "$(dirname "$0")"
[[ ! -e $root && $root != / ]]
mkdir -p "$root"/{usr/{bin,sbin,lib},etc,run,dev,sys,proc,boot,root,var/lib/dpkg,var/cache/apt/archives,tmp,home}
chmod 1777 "$root/tmp"; chmod 700 "$root/root"
for f in bin sbin lib;do ln -s usr/$f "$root/$f";done
while read -r pkg; do
    files=( "$debs/${pkg}_"*.deb )
    (("${#files[@]}"==1)) || { echo "Не найден: $pkg";exit 2; }
    dpkg-deb -x "${files[0]}" "$root"
    cp "${files[0]}" "$root/var/cache/apt/archives/"
done < minbase
touch "$root"/var/lib/dpkg/{status,available}
cp "$root/usr/share/base-passwd/passwd.master" "$root/etc/passwd"
cp "$root/usr/share/base-passwd/group.master" "$root/etc/group"
echo 'spacewar' > "$root/etc/hostname"
echo 'SPACEDEB13' > "$root/etc/spacewar-release"
cat > "$root/etc/hosts" <<'EOT'
127.0.0.1 localhost
127.0.1.1 spacewar
::1 localhost ip6-localhost ip6-loopback
EOT
echo 'LABEL=SPACEDEB13 / ext4 defaults,noatime,errors=remount-ro 0 1' > "$root/etc/fstab"
install -m 755 configure-base "$root/job"

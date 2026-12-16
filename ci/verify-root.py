#!/usr/bin/env python3
"""Проверка сырого образа. Никакого подключения телефона или записи."""
import sys,subprocess,re
from pathlib import Path
image=Path(sys.argv[1])
with image.open('rb') as f:
    f.seek(1024)
    sb=f.read(1024)
assert sb[56:58]==b'\x53\xef' and sb[120:136].rstrip(b'\0')==b'SPACEDEB13'
assert int.from_bytes(sb[4:8],'little')*4096==image.stat().st_size
def command(cmd):
    r=subprocess.run(['debugfs','-R',cmd,str(image)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True)
    return r.stdout.decode()
assert command('cat /etc/spacewar-release').strip()=='SPACEDEB13'
for path in ['usr/lib/systemd/systemd','usr/bin/gnome-shell','usr/sbin/gdm3','usr/bin/spacewar-mode','usr/bin/spacewar-panel','usr/libexec/spacewar-enrol','etc/systemd/zram-generator.conf','usr/lib/systemd/system/spacewar-swap.service']:
    a=command('stat /'+path)
    assert 'Type: regular' in a and re.search(r'User:\s+0\s+Group:\s+0',a),path
for path in ['/root/spacewar-login.hash','/etc/ssh/ssh_host_ed25519_key','/usr/sbin/policy-rc.d','/usr/lib/firmware/qcom/sm7325/nothing/spacewar/adsp.mbn']:
    assert 'Inode:' not in command('stat '+path),path
shadow=command('cat /etc/shadow')
for user in ('spacewar','root'):assert re.search('^'+user+':[!*]',shadow,re.M)
manifest=command('cat /etc/spacewar-packages.tsv')
assert len(manifest.splitlines())>=824
for pkg in ['linux-dtb-spacewar','linux-image-spacewar','spacewar-initramfs','spacewar-system','spacewar-desktop','spacewar-hardware','gnome-session','mesa-vulkan-drivers','modemmanager','pipewire','network-manager','openssh-server']:
    assert re.search(r'^'+re.escape(pkg)+r'(:arm64)?\t',manifest,re.M),pkg
print('OK: SPACEDEB13,',len(manifest.splitlines()),'пакетов, учётные записи закрыты')

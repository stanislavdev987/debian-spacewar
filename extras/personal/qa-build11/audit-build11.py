#!/usr/bin/env python3
"""Read the pinned original Spacewar #11 artifact; never boot, mount or edit it."""
import gzip, hashlib, os, re, runpy, struct, subprocess as sp, sys, tempfile
from pathlib import Path
src = Path.cwd()
archive, image = (Path(p).resolve(strict=True) for p in sys.argv[1:3])
ABI = '7.2.9-spacewar50016600421'
HEAD = '6054a55439ed182f0af98ed02131a46fed5b93e0'
PIN = 'E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A'
BOOT = '1ad0c609ed4548949c4a4725c1dab786bed94beaabd8db90012a041e8a4a4765'
env = {**os.environ,'LC_ALL':'C'}
def req(ok, s):
    if not ok: raise ValueError(s)
def fs(op,p,missing=False):
    r=sp.run(['debugfs','-R',op+' '+str(p),str(image)],capture_output=True,check=True,env=env)
    err=[x for x in r.stderr.decode().splitlines() if x.strip() and not re.fullmatch(r'debugfs [0-9][A-Za-z0-9.+_-]* \([^()]+\)',x.strip())]
    if missing:
        req(err==[f'{p}: File not found by ext2_lookup'] and not r.stdout, 'unexpected ext4 path: '+str(p))
    else:
        req(not err, f'{op} {p}: {err}')
    return r.stdout
def raw(p): return fs('cat',p)
def stat(p): return fs('stat',p)
core=runpy.run_path(str(src/'hw/prepare-private.py'))
def absent(p):
    row=core['stat_paths'](image.parent,image,[p])[p]
    req(row is None,f'unexpected ext4 entry {p}, type/mode: {row[1:3] if row else None}')
def exact(root,origin):
    b=raw(root)
    req(b and b==(src/origin).read_bytes(),'rootfs source mismatch: '+root)

sp.run([sys.executable,'-IB','ci/verify-root.py',str(image)],check=True)
req(image.stat().st_size==8589934592 and not image.is_symlink(),'exact 8GiB regular image')
with image.open('rb') as f:
    hash_raw=hashlib.file_digest(f,'sha256').hexdigest()
req((archive/'SHA256SUMS.raw').read_text().split()==[hash_raw,'rootfs.img'],'original rootfs digest')
source=(archive/'SOURCE.txt').read_text()
req(source.splitlines()[:3]==['Профиль: full',HEAD,'Подготовка профиля: export SPACEWAR_BUILD_ID=50016600421; python3 extras/prepare.py --apply full'],'wrong original source/profile')
print('SPACEWAR11_EXACT_ROOTFS_OK',hash_raw,flush=True)
files={
 '/usr/bin/spacewar-panel':'desktop/spacewar-panel',
 '/etc/xdg/autostart/spacewar-display-init.desktop':'desktop/spacewar-display-init.desktop',
 '/usr/share/gdm/dconf/99-spacewar':'desktop/99-spacewar',
 '/usr/share/glib-2.0/schemas/99_spacewar.gschema.override':'desktop/99_spacewar.gschema.override',
 '/usr/libexec/spacewar-swap':'memory/usr/libexec/spacewar-swap',
 '/usr/lib/systemd/system/spacewar-swap.service':'memory/usr/lib/systemd/system/spacewar-swap.service',
 '/usr/lib/systemd/system/spacewar-sshd.service':'extras/build-server/units/spacewar-sshd.service',
 '/usr/lib/NetworkManager/dispatcher.d/85-spacewar-sshd':'extras/build-server/dispatcher/85-spacewar-sshd',
 '/usr/libexec/spacewar/ssh_config.py':'extras/build-server/libexec/ssh_config.py',
 '/usr/sbin/spacewar-ssh':'extras/build-server/bin/spacewar-ssh',
 '/etc/apt/keyrings/spacewar.asc':'packaging/apt/archive-key.asc',
 '/usr/lib/spacewar/apt-guard':'packaging/apt/apt-guard',
 '/usr/sbin/spacewar-boot':'packaging/boot/spacewar-boot',
}
for p,f in files.items(): exact(p,f)
for p,value in {
 '/etc/systemd/system/default.target':b'/usr/lib/systemd/system/graphical.target',
 '/etc/systemd/system/display-manager.service':b'/usr/lib/systemd/system/gdm3.service',
}.items():
    s=stat(p);req(b'Type: symlink' in s and (value in s or value.removeprefix(b'/usr') in s),p)
for p in ('/usr/share/wayland-sessions/gnome.desktop','/usr/lib/systemd/user/org.gnome.Shell@wayland.service',
          '/usr/lib/aarch64-linux-gnu/dri/msm_dri.so','/usr/lib/aarch64-linux-gnu/libvulkan_freedreno.so'):
    req(b'Inode:' in stat(p),p)
req(b'Hidden=true\n' in raw('/etc/xdg/autostart/spacewar-display-init.desktop'),'first session does not disable custom autostart')
p=raw('/usr/bin/spacewar-panel')
req(re.search(rb'if args.first_login:\s+return\b',p) and b'choices=[60, 90, 120]' in p and
    b'ApplyMonitorsConfig' in p and b'org.gnome.Mutter.DisplayConfig' in p,'native modes not opt-in')
for p in ('/etc/systemd/system/multi-user.target.wants/spacewar-sshd.service',
          '/etc/systemd/system/multi-user.target.wants/ssh.service',
          '/etc/systemd/system/sockets.target.wants/ssh.socket',
          '/etc/spacewar/ssh', '/root/spacewar-login.hash','/etc/spacewar-grow-userdata',
          '/etc/spacewar-growth-in-progress','/.spacewar.swap',
          '/usr/lib/firmware/qcom/sm7325/nothing/spacewar/adsp.mbn',
          '/usr/lib/firmware/updates/ath11k/WCN6750/hw1.0/board-2.bin'):
    absent(p)
cfg=raw('/etc/ssh/sshd_config.d/10-spacewar.conf')
req(cfg.splitlines()==[b'PermitRootLogin no',b'PasswordAuthentication no',b'KbdInteractiveAuthentication no'],'root/password allowed')
req(b'network.uuid' in raw('/usr/sbin/spacewar-ssh') and b'--network' in raw('/usr/sbin/spacewar-ssh'),'scoped SSH not installed')
req(b'qcom-battmgr-bat' in raw('/usr/libexec/spacewar-swap') and b'power_ready' in raw('/usr/libexec/spacewar-swap'),
    'working power guard not installed')
req(b'systemd-inhibit' in raw('/usr/lib/systemd/system/spacewar-swap.service'),'growth not isolated from sleep')
req(f'Signed-By: /etc/apt/keyrings/spacewar.asc {PIN}\n'.encode() in raw('/etc/apt/sources.list.d/spacewar.sources') and
    b'By-Hash: force\n' in raw('/etc/apt/sources.list.d/spacewar.sources') and
    b'DPkg::Pre-Install-Pkgs' in raw('/etc/apt/apt.conf.d/94spacewar'),'APT auth/pin hooks missing')
with tempfile.TemporaryDirectory() as t:
    t=Path(t)
    for n in ('usr/share/gnome-shell/gnome-shell-osk-layouts.gresource','usr/share/glib-2.0/schemas/gschemas.compiled'):
        p=t/n;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw('/'+n));req(p.stat().st_size>10000,n)
    sp.run([sys.executable,'-IB','desktop/test-native-osk.py',str(t)],check=True)
print('SPACEWAR11_GNOME_OSK_PANEL_SSH_APT_SAFEEXT4_OK',len(files),'source-to-live-files',flush=True)
b=(archive/'boot.img').read_bytes()
req(hashlib.sha256(b).hexdigest()==BOOT and raw(f'/usr/lib/spacewar/boot/{ABI}/boot.img')==b and
    b[:8]==b'ANDROID!' and struct.unpack_from('<II',b,36)==(4096,2),'signed boot v2 differs')
cmd=b[64:576].split(b'\0')[0]
req(cmd==f'console=tty1 loglevel=6 fbcon=font:TER16x32 panic=0 spacewar.mode=internal spacewar.kver={ABI} root=LABEL=SPACEDEB13 rw rootfstype=ext4'.encode(),'wrong internal cmdline')
ka,rsz,dsz=[struct.unpack_from('<I',b,p)[0] for p in (8,16,1648)]
pg=lambda x:(x+4095)//4096*4096
rd=4096+pg(ka);dt=rd+pg(rsz)
disk=b[rd:rd+rsz]; fdt=b[dt:dt+dsz]
req(disk==(archive/'initrd-internal.gz').read_bytes() and
    fdt==b[4096+ka-dsz:4096+ka] and dt+pg(dsz)==len(b),'embedded initramfs/DTBs differ')
d=runpy.run_path('kernel/verify.py')
nodes=d['parse_fdt'](fdt);d['check_dt'](fdt);d['check_adsp_remote_heap'](nodes)
req(nodes['/soc@0/wifi@17a10040']['qcom,calibration-variant']==b'Nothing_Spacewar\0','DTB has wrong Wi-Fi variant')
data=gzip.decompress(disk);p=0;files={}
while data[p:p+6]==b'070701':
    fields=[int(data[p+6+8*i:p+14+i*8],16) for i in range(13)]
    sz,ns=fields[6],fields[11]
    name=data[p+110:p+110+ns-1].decode();a=((p+110+ns+3)//4)*4
    req(name not in files and a+sz<=len(data),'invalid initrd cpio')
    if name=='TRAILER!!!': break
    files[name]=data[a:a+sz];p=((a+sz+3)//4)*4
req(name=='TRAILER!!!' and files.get('init')==(src/'boot/init').read_bytes() and files.get('mode')==b'internal\n','ordinary initrd not identical')
req(not any(n.startswith(('lib/firmware','sw-gnome10','etc/systemd','run/')) or 'diag' in n for n in files),'unexpected runtime repair/diagnostic content')
print('SPACEWAR11_INTERNAL_BOOT_ADSP_WIFI_NORMAL_INITRD_OK',BOOT,hashlib.sha256(fdt).hexdigest(),len(files),flush=True)

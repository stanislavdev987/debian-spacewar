#!/usr/bin/python3 -IB
# SPDX-License-Identifier: MIT
"""Две версии реальных пакетов тестового состава, изолированные APT/dpkg и настоящий OpenPGP."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
APT = (HERE.parent/'apt').resolve()
sys.path.insert(0, str(APT))
T = runpy.run_path(str(APT/'test.py'))
F = runpy.run_path(str(HERE/'test.py'))
cmd, require, build = T['cmd'], T['require'], T['build']


def test(t):
    home = t/'gnupg'
    home.mkdir(mode=0o700)
    os.environ['GNUPGHOME'] = str(home)
    key, cert = T['keypair'](2, home)
    root = t/'sysroot'
    for sub in ['etc/apt/sources.list.d','var/lib/dpkg/updates', 'var/lib/apt/lists/partial',
                'var/cache/apt/archives/partial', 'var/log/apt', 'home/test']:
        (root/sub).mkdir(parents=True, exist_ok=True)
    status = root/'var/lib/dpkg/status'
    # Only system dependencies are simulated. No binary or script from any .deb runs.
    status.write_text(''.join('Package: '+p+'\nStatus: install ok installed\nArchitecture: arm64\n'
                              'Version: 1\nMaintainer: test <test@example.invalid>\nDescription: dependency fixture\n\n'
                              for p in 'kmod busybox-static python3 sqv apt systemd util-linux udev'.split()))
    note = root/'home/test/my-file'
    note.write_bytes(b'unchanged')
    pub = root/'etc/apt/keyrings/spacewar.asc'
    pub.parent.mkdir()
    pub.write_text(cert)
    repo = t/'repo'
    (root/'etc/apt/sources.list.d/test.list').write_text(
        'deb [signed-by='+str(pub)+'] '+repo.as_uri()+' trixie-spacewar main\n')
    conf = t/'apt.conf'
    conf.write_text(f'''Dir "{root}";
Dir::Etc "{root}/etc/apt";
Dir::Etc::parts "{root}/etc/apt/apt.conf.d";
Dir::Etc::main "-";
Dir::State "{root}/var/lib/apt";
Dir::State::status "{status}";
Dir::Cache "{root}/var/cache/apt";
Dir::Log "{root}/var/log/apt";
Dir::Bin::dpkg "/usr/bin/dpkg";
Dir::Bin::Methods "/usr/lib/apt/methods";
APT::Architecture "arm64";
APT::Architectures {{ "arm64"; }};
Acquire::Languages "none";
Acquire::Retries "0";
APT::Update::Error-Mode "any";
Dpkg::Use-Pty "0";
DPkg::Options {{ "--root={root}"; "--admindir={root}/var/lib/dpkg"; "--log={root}/var/log/dpkg.log"; "--force-not-root"; "--force-script-chrootless"; "--force-architecture"; }};
''')
    os.environ['APT_CONFIG'] = str(conf)
    opts = cmd('apt-config', 'dump')
    require(str(status) in opts and '--root='+str(root) in opts and 'Post-Invoke' not in opts,
            'host dpkg is not isolated')
    old = None
    born = int(time.time())-20
    prefix = None
    apt = lambda *args: cmd('/usr/bin/apt-get', '-y', *args)
    for i, abi in enumerate([F['abi3'], F['abi4']], 1):
        pkgs = F['fixture'](t, abi)
        # User namespaces on unprivileged builders cannot chown data to uid 0.
        # These synthetic historical package versions predate repair authority.
        # Do not claim that authority on packages repacked as the invoking uid;
        # the separate adoption suite checks genuine root-owned payloads.
        for deb in sorted(pkgs.glob('*.deb')):
            with tempfile.TemporaryDirectory(dir=t) as stage:
                cmd('dpkg-deb','-R',deb,stage)
                if deb.name.startswith('spacewar-boot-manager_'):
                    control = Path(stage)/'DEBIAN/control'
                    repair = ('X-Spacewar-Repair10-SHA256:', 'X-Spacewar-Boot-Manager-SHA256:')
                    lines = control.read_text().splitlines(keepends=True)
                    for field in repair:
                        require(sum(line.startswith(field) for line in lines) == 1,
                                'expected one repair authority field in the new fixture')
                    control.write_text(''.join(line for line in lines if not line.startswith(repair)))
                cmd('dpkg-deb','-b',stage,deb)
        out = t/('archive-'+str(i))
        build(pkgs, out, key, i, old, epoch=born+i, executable=T['GPG'])
        if old:
            shutil.rmtree(repo)
        shutil.copytree(out, repo)
        old = out
        apt('update')
        lists = root/'var/lib/apt/lists'
        inrelease, = lists.glob('*_InRelease')
        prefix = inrelease.name[:-len('InRelease')]
        guard = root/'apt-guard'
        guard.write_text((APT/'apt-guard').read_text().replace('ROOT = Path("/")', f"ROOT = Path({str(root)!r})")
                         .replace('PREFIX = "'+F['U']['INDEX']+'"', 'PREFIX = '+repr(prefix)))
        guard.chmod(0o755)
        cmd(guard, 'record')
        if i == 1:
            with conf.open('a') as f:
                f.write(f'DPkg::Pre-Install-Pkgs {{ "{guard} install"; }};\n')
            apt('install','spacewar-initramfs')
        else:
            apt('full-upgrade')
        cmd(guard,'check')
        require((root/'usr/lib/spacewar-initramfs/candidate').read_text().strip() == abi,
                'candidate did not advance')
        cached = t/('cache-'+str(i))
        cached.mkdir()
        for item in lists.glob(prefix+'*'):
            shutil.copyfile(item, cached/item.name.replace(prefix, F['U']['INDEX']))
        trusted = F['U']['authenticated'](abi, lists=cached, key=pub)
        F['Bundle'](root,abi).verify(trusted)
        print('Verified APT candidate, signature and all payloads:',abi)
    auto = (root/'var/lib/apt/extended_states').read_text()
    require('Package: spacewar-boot-'+F['abi3'] in auto, 'old package not marked automatic')
    require('spacewar-retain-kernels' in ''.join(p.name for p in (root/'etc/apt/apt.conf.d').iterdir()),
            'autoremove rules not installed')
    apt('autoremove')
    for abi in [F['abi3'],F['abi4']]:
        F['Bundle'](root,abi).verify()
    require(note.read_bytes() == b'unchanged' and not (root/'var/lib/spacewar-boot').exists(),
            'user data or boot journal touched')
    versions = cmd('dpkg-query','--admindir='+str(root/'var/lib/dpkg'),'-W','-f=${binary:Package} ${db:Status-Status}\n')
    require(all(line.endswith(' installed') for line in versions.splitlines()),'dpkg state')
    print('SPACEWAR_BOOT_UPGRADE_OK: install, full-upgrade, autoremove, two ABIs retained, no reboot')


if __name__ == '__main__':
    if not os.getuid():
        sys.exit('Запуск только от непривилегированного пользователя')
    subprocess.run([sys.executable, '-IB', str(HERE/'test-repair-adoption.py')], check=True)
    with tempfile.TemporaryDirectory(prefix='sw-boot-apt-') as tmp:
        try:
            test(Path(tmp))
        finally:
            if not T['GPG'].endswith('gpg1'):
                subprocess.run(['gpgconf', '--kill', 'gpg-agent'], check=False)

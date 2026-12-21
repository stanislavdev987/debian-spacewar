#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Профили APT: настоящий dpkg-deb, но без sudo, установки и сетевых запросов."""
from pathlib import Path
import hashlib, os, re, subprocess, sys, tempfile

repo = Path(__file__).resolve().parents[1]
src = (repo/'desktop/optional-apps.sh').read_text()
assert os.geteuid() != 0, 'Проверка должна идти без root'
assert src.count('. /etc/os-release') == 1
with tempfile.TemporaryDirectory() as name:
    folder = Path(name)
    script = folder/'profile'
    script.write_text('''dpkg() { [[ $1 == --print-architecture ]] && echo arm64; }
sudo() {
    if [[ "$*" == 'systemctl enable --now spacewar-voice.service' ]]; then
        grep -q 'python3-alsaaudio' "$TRACE" || exit 1
        return
    fi
    [[ $1 == apt-get ]] || exit 1; echo "$*" >>"$TRACE"
}
''' + src.replace('. /etc/os-release', 'ID=debian; VERSION_CODENAME=trixie'))
    trace = folder/'calls'

    def run(*args, ok=True):
        trace.write_text('')
        proc = subprocess.run(['bash', script, *args], capture_output=True, text=True,
                              env={'PATH':'/usr/bin:/bin', 'TRACE':str(trace), 'TMPDIR':str(folder)})
        lines = trace.read_text().splitlines()
        assert (proc.returncode == 0) == ok, (args, proc)
        if not ok:
            assert not lines, lines
            return
        assert len(lines)==2 and lines[0]=='apt-get update' and lines[1].startswith('apt-get --no-remove '), lines
        return set(lines[1].split(' install ')[1].split())

    desktop = run('desktop')
    phone = run('phone')
    assert phone == {'gnome-calls','chatty','callaudiod','81voltd','python3-alsaaudio','python3-gi'}
    plasma = run('plasma')
    xfce = run('xfce')
    assert {'plasma-desktop','kwin-wayland','maliit-keyboard'} <= plasma
    assert {'xfce4','xserver-xorg-core','xserver-xorg-input-libinput','onboard'} <= xfce
    assert not {'sddm','lightdm','plasma-mobile'} & (plasma | xfce)
    mobile = run('plasma-mobile')
    assert {'plasma-mobile','kwin-wayland','maliit-keyboard','kscreen'} <= mobile
    assert '--no-install-recommends' in trace.read_text()
    run('plasma-mobile','--yes',ok=False)
    dev = run('development')
    docker = run('docker')
    assert {'firefox-esr','chromium','chromium-sandbox'} <= desktop
    assert {'podman','uidmap','passt','slirp4netns','fuse-overlayfs','openjdk-21-jdk-headless',
            'libssl-dev','libelf-dev','dwarves','rustc','clang','build-essential','device-tree-compiler'} <= dev
    assert not any(p.startswith('docker') for p in desktop | dev)
    assert docker == {'docker.io','docker-cli','docker-buildx'}
    run('development','docker',ok=False)
    run('docker','--yes',ok=False)
    run('cider',ok=False)
    (folder/'pkg/DEBIAN').mkdir(parents=True)
    file = folder/'test file.deb'
    link = folder/'link.deb'
    link.symlink_to(file)
    for pkg, arch in [('test','arm64'), ('cider','amd64'), ('cider','arm64')]:
        (folder/'pkg/DEBIAN/control').write_text(f"""Package: {pkg}
Architecture: {arch}
Version: 1
Maintainer: Test <test@localhost>
Description: Empty control metadata fixture only
""")
        subprocess.run(['dpkg-deb','--build',folder/'pkg',file],check=True,capture_output=True)
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        run('cider',file,'0'*64,ok=False)
        run('cider',file,digest[:-1],ok=False)
        run('cider',link,digest,ok=False)
        if pkg == 'cider' and arch == 'arm64':
            assert run('cider',file,digest.upper()) == {'./cider.deb'}
            assert '--no-install-recommends' in trace.read_text()
        else:
            run('cider',file,digest,ok=False)
    assert not list(folder.glob('tmp.*'))
    print('SPACEWAR_APPS_OK: GNOME, Plasma, XFCE, Docker только явно, Cider: имя/архитектура/SHA')

if len(sys.argv)>1:
    # Необязательная проверка входа по тому же SHA, что и у источников выпуска.
    import runpy
    index=runpy.run_path(str(repo/'extras/ci/source-index.py'))
    required = desktop | phone | plasma | xfce | dev | docker | set((repo/'android/packages.txt').read_text().split())
    available = {s.splitlines()[0][9:] for s in index['chunks'](sys.argv[1],index['P'])
                 if re.search(r'^Architecture: (arm64|all)$',s,re.M)}
    assert required | mobile <= available, sorted((required | mobile)-available)
    print(f'TRIXIE_ARM64_PACKAGES_OK: {len(required | mobile)} пакетов в подписанном индексе по SHA')

    # Полностью изолированная симуляция APT: только сверенный индекс,
    # статусы пакетов из двух lock-файлов. Не используются источники хоста.
    locked = {r.split()[1]:r.split()[0] for component in ('base','extras')
              for r in (repo/component/'packages.sha256').read_text().splitlines()}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for sub in ['apt.d','lists/partial','cache/archives/partial','log']:
            (root/sub).mkdir(parents=True)
        with (root/'status').open('w') as status, (root/'lists/deb.debian.org_debian_dists_trixie_main_binary-arm64_Packages').open('w') as packages:
            for stanza in index['chunks'](sys.argv[1],index['P']):
                packages.write(stanza+'\n\n')
                field = index['fields'](stanza)
                if field['Filename'] in locked:
                    assert locked.pop(field['Filename'])==field['SHA256']
                    status.write(stanza.replace('\n','\nStatus: install ok installed\n',1)+'\n\n')
        assert not locked, sorted(locked)
        (root/'sources.list').write_text('deb [arch=arm64] https://deb.debian.org/debian trixie main\n')
        cfg = root/'apt.conf'
        cfg.write_text(f"""Dir::Etc::parts "{root}/apt.d";
Dir::Etc::main "/dev/null";
Dir::Etc::sourcelist "{root}/sources.list";
Dir::Etc::sourceparts "{root}/apt.d";
Dir::State::status "{root}/status";
Dir::State::lists "{root}/lists";
Dir::Cache "{root}/cache";
Dir::Log "{root}/log";
APT::Architecture "arm64";
APT::Architectures {{"arm64";}};
Acquire::Languages "none";
Debug::NoLocking "true";
""")
        for name,pkgs in [('plasma',plasma),('xfce',xfce),('plasma-mobile',mobile),('desktop',desktop),('development',dev),('docker',docker),
                          ('android',set((repo/'android/packages.txt').read_text().split())),
                          ('combined',required)]:
            cmd=['/usr/bin/apt-get','-s','--no-remove','install',*sorted(pkgs)]
            if name in ('plasma','xfce','plasma-mobile','combined'): cmd.insert(3,'--no-install-recommends')
            proc=subprocess.run(cmd,text=True,capture_output=True,check=True,
                                env={'PATH':'/usr/bin:/bin','APT_CONFIG':str(cfg),'LC_ALL':'C'})
            additions=set(re.findall(r'^Inst (\S+)', proc.stdout, re.M))
            if name in ('plasma','xfce','plasma-mobile'):
                assert not {'sddm','lightdm','plasma-mobile-tweaks','pulseaudio','hexagonrpcd'} & additions
            if name in ('desktop','development','android'):
                assert not {'docker.io','docker-cli','docker-buildx'} & additions
            assert not re.search(r'^Remv |\[amd64\]',proc.stdout,re.M)
            print('APT_SIM_OK',name,len(additions))

#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Применение полного профиля к чистой сборочной копии v0.1.0, только по явной команде."""
from pathlib import Path
import hashlib,sys,os,runpy
root=Path(__file__).resolve().parents[1]
def read(name):return (root/name).read_text()
def digest(s):return hashlib.sha256(s.encode()).hexdigest()
args=sys.argv[1:]
if not args or args[0] not in ('--check','--apply') or len(args)>2 or (len(args)==2 and args[1] not in ('base','full')): sys.exit('Укажите --check или --apply и при необходимости base либо full')
full=len(args)<2 or args[1]=='full'
original={
'ci/build-root':'bb866ec7b84e30ea6121449b0e28179ffbd38579fd1e5bed6b793963f00900c2',
'ci/release':'ea1bae377efb1d94266e6384db4bdca8c382f420fac549b3428e9332e5883acc',
'boot/sources.sh':'a03542647a0283f0105510770076645d7ba67216cbd1041de8bb8b6edb0bab46',
'kernel/configure':'fa3c88f23da1042cb5614253b0d67aa45f645e4f43dadb20a1ef5b32a00b8bd8',
'ci/overlay':'50cbfd1d55439287d3fd5c12e797ffed355df27525a3d0b37412b5c3dceed7ca',
'ci/fetch.py':'210f5fd8b151f4f909e547b75c1f0e08642eb6b5dceddb1e963b2e001ea3b9a5',
'ci/check':'2ca4b75fe1addd2baa85dbb3f9e09edb58b8bad772bd48768d1671628fe810f5',
'ci/verify-root.py':'99ab8c514d03940934700393580800b2e01ac4a9e6c3eb4cf0d3cb73a72d0521',
'base/finalize':'48d6a3e6efd4ff17afae9f84ef81c1fd42bddb79c978e034a689d92affd8554b',
'base/packages.sha256':'d495dccdd2e596bc735b32a66663f35e02eac2cc745835b27cae443791a45b95'}
data={}
for file,expected in original.items():
    path=(root/file)
    if path.resolve()!=path or not path.is_file() or digest(read(file))!=expected:
        sys.exit('Требуется исходная версия 0.1.0 без локальных правок: '+file)
    data[file]=read(file)
data['ci/release']=read('extras/ci/release')
data['boot/sources.sh']=read('extras/ci/sources.sh')
# Make security corrections to the client guard deliverable via ordinary APT.
# The initial enrollment step follows dpkg and must not hide a missing payload.
if full:
    system='cp -a memory/. "$root/"\n'
    client='bash packaging/apt/client.sh "$root"\n'
    if data['ci/overlay'].count(system)!=1 or data['ci/build-root'].count(client)!=1:
        sys.exit('Требуется одна точка установки и проверки apt-guard')
    data['ci/overlay']=data['ci/overlay'].replace(system,
        system+'install -Dm755 packaging/apt/apt-guard "$root/usr/lib/spacewar/apt-guard"\n')
    data['ci/build-root']=data['ci/build-root'].replace(client,
        'chroot "$root" dpkg-query -L spacewar-system | grep -Fx /usr/lib/spacewar/apt-guard\n'
        'cmp packaging/apt/apt-guard "$root/usr/lib/spacewar/apt-guard"\n'+client)
build=data['ci/build-root'].replace('cleanup(){','cleanup() (').replace('}\ntrap cleanup EXIT',')\ntrap cleanup EXIT')
build=build.split('e2fsck -fn "$out/rootfs.img"')[0]+'bash extras/ci/finish-image "$out"\n'
code='cp extras/test-desktop.sh desktop/test-native-osk.py "$t/job/"\nchroot "$root" /bin/bash /run/image/test-desktop.sh'+('' if full else ' --base')
code+='''
cp extras/ci/test-system.sh "$t/job/"
chroot "$root" /bin/bash -c 'cd /run/image && bash test-system.sh'
install -d -m755 "$root/run/sshd" "$root/run/test-tmp"
mkdir -p "$t/job/build-server/libexec" "$t/job/build-server/tests"
cp extras/build-server/libexec/ssh_config.py "$t/job/build-server/libexec/"
cp extras/build-server/tests/test_config.py "$t/job/build-server/tests/"
chroot "$root" /usr/bin/env TMPDIR=/run/test-tmp PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -B /run/image/build-server/tests/test_config.py
chroot "$root" /usr/bin/apt-get check
chroot "$root" /bin/bash -c 'test -z "$(dpkg --audit)"'
echo SPACEWAR_RETEST_OK'''
data['ci/build-root']=build.replace('chroot "$root" /bin/bash /run/image/finalize','chroot "$root" /bin/bash /run/image/finalize\n'+code)
# Debian defaults to the benh-signed db, while this kernel embeds upstream keys.
# update-alternatives sets both the data and the detached signature.
data['base/finalize']=data['base/finalize'].replace('dpkg --configure -a\n','''dpkg --configure -a
update-alternatives --set regulatory.db /lib/firmware/regulatory.db-upstream
for f in regulatory.db regulatory.db.p7s; do
    test -s "/lib/firmware/$f" && test "/lib/firmware/$f" -ef "/lib/firmware/$f-upstream" || exit 1
done
''')
matrix=runpy.run_path(str(root/'extras/ci/public.py'))['expected']('full' if full else 'base')
local=dict(matrix.values())
if len(local)!=len(matrix):sys.exit('Дубликат локального пакета')
debian_count=882 if full else 824
if full:
    overlay=local['spacewar-system']
    assert overlay==local['spacewar-hardware']==local['spacewar-desktop']
    assert data['ci/overlay'].count('0.1.0-1')==2
    data['ci/overlay']=data['ci/overlay'].replace('0.1.0-1',overlay)
    data['kernel/configure']+='\nbash "$p/../extras/network/merge-kernel.sh"\n'
    data['ci/overlay']+='\nbash extras/package.sh "$out"\nbash extras/slot-confirm/package-overlay.sh "$out"\n'
    camera,=[name for name,(pkg,_) in matrix.items() if pkg=='spacewar-camera']
    data['ci/overlay']+=f'install -m644 "camera-arm64/{camera}" "$out/"\n'
    finish='bash extras/ci/finish-image "$out"\n'
    if data['ci/build-root'].count(finish)!=1:sys.exit('Требуется единственная точка проверки bootctrl')
    data['ci/build-root']=data['ci/build-root'].replace(finish,
        'python3 -B extras/slot-confirm/validate-integration.py "$out/spacewar-bootctrl_'+local['spacewar-bootctrl']+'_arm64.deb" --image "$out/rootfs.img"\n'
        +finish)
    data['base/packages.sha256']+=read('extras/packages.sha256')
    data['ci/fetch.py']=data['ci/fetch.py'].replace('len(names)==824','len(names)==882')
    data['ci/check']=data['ci/check'].replace("'base/packages.txt']","'base/packages.txt','extras/packages.txt']")
    data['ci/verify-root.py']=data['ci/verify-root.py'].replace("'openssh-server']:","'openssh-server','spacewar-workstation','systemd-resolved','wireguard-tools','strongswan-nm','network-manager-openvpn','tmux','screen']:")
    data['base/finalize']=data['base/finalize'].replace('dpkg-query -W >',read('extras/finalize').replace('0.1.1-1',local['spacewar-workstation'])+'\ndpkg-query -W >')
data['ci/verify-root.py']=data['ci/verify-root.py'].replace('>=824','=='+str(debian_count+len(local)))
data['ci/verify-root.py']+='\nfor name,version in '+repr(local)+'''.items():
    assert re.search(r'^'+re.escape(name)+r'(:arm64)?\\t'+re.escape(version)+r'$',manifest,re.M),(name,version)
'''
files=[s.split()[1].rsplit('/',1)[1] for s in data['base/packages.sha256'].splitlines()]
if len(files)!=debian_count or len(set(files))!=len(files):sys.exit('Нарушена целостность набора пакетов')
data={k:v for k,v in data.items() if digest(v)!=original[k]}
if len(data)!=(10 if full else 5):sys.exit('Не все изменения применимы')
if args[0]=='--apply':
    for file,s in data.items():
        p=root/file
        t=p.with_name(p.name+'.spacewar-new')
        with t.open('x') as out:out.write(s)
        t.chmod(p.stat().st_mode & 0o777)
        os.replace(t,p)
print('Полный' if full else 'Базовый',debian_count,'Debian +',len(local),'Spacewar:',sys.argv[1])

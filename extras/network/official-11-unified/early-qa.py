#!/usr/bin/env python3
"""ARM64 QEMU virt only, no write or mount commands."""
import dataclasses, hashlib, os, runpy, subprocess, sys
from pathlib import Path
assert os.uname().machine=='aarch64'
assert b'linux,dummy-virt' in Path('/proc/device-tree/compatible').read_bytes().split(b'\0')
assert '/dev/vda /new ext4 ro,' in Path('/proc/mounts').read_text()
assert Path('/dev/vda').is_block_device() and not Path('/dev/vdb').exists()
g=runpy.run_path('/sw11/guard.py')
cap='/sw11/capsule'
root='/new'
manifest='669672090f67a012bae8bd9093bdde4cf48dd5482355775d656d6e78f08ffeba'
code=runpy.run_path('/sw11/reconstruct.py')
Part=g['Part']
B=Part('boot_b','sde4','/sys/devices/platform/soc@0/1d84000.ufshc/x/sde4',g['B_SIZE'],4096,(8,68),False,False)
U=Part('userdata','sda10','/sys/devices/platform/soc@0/1d84000.ufshc/x/sda10',g['U_SIZE'],4096,(8,10),False,False)
# This is a gate unit rehearsal on virt, not real hardware identity.
def rejects(fn,*args):
    try:fn(*args)
    except ValueError:return
    raise AssertionError('unsafe admission returned')
cmd='androidboot.slot_suffix=_b spacewar.mode=offline11 spacewar.kver='+g['NEW']
g['loader'](b'nothing,spacewar\0',cmd,g['NEW'])
rejects(g['loader'],b'linux,dummy-virt\0',cmd,g['NEW'])
rejects(g['loader'],b'nothing,spacewar\0',cmd.replace('_b','_a'),g['NEW'])
g['media']([B,U])
for p in (dataclasses.replace(U,byte_size=U.byte_size-4096),dataclasses.replace(U,holders=True),
          dataclasses.replace(U,syspath='/sys/devices/platform/usb1/sda10')):
    rejects(g['media'],[B,p])
battery={'type':'Battery','present':'1','health':'Good','status':'Charging',
         'capacity':'65','temp':'310','voltage_now':'4030000'}
source={'type':'USB','online':'1'}
g['usable_power']({'qcom-battmgr-bat':battery,'qcom-battmgr-usb':source})
rejects(g['usable_power'],{'qcom-battmgr-bat':dict(battery,capacity='0'),'qcom-battmgr-usb':source})
rejects(g['usable_power'],{'qcom-battmgr-bat':battery})
old=Path('/new/usr/lib/spacewar/boot/7.2.9-spacewar49972059687/boot.img').read_bytes()
raw=bytearray(old);raw.extend(bytes(g['B_SIZE']-len(raw)))
g['inspect_boot'](raw);raw[-1]=0x42
rejects(g['inspect_boot'],raw);del raw
# Temporarily unknown baseline via fixture membership: no actual dpkg database
# modification: only use an external ordinary alternate test root in RAM.
fake=Path('/tmp/unknown-baseline')
(fake/'etc').mkdir(parents=True)
(fake/'var/lib/dpkg').mkdir(parents=True)
(fake/'etc/spacewar-release').write_text('SPACEDEB13\n')
(fake/'var/lib/dpkg/status').write_text('Package: some-other-image\nVersion: 1.0\nArchitecture: arm64\nStatus: install ok installed\n')
rejects(code['main'],str(fake),cap,'/tmp/denied-stage',manifest)
assert not Path('/tmp/denied-stage').exists()
assert '/dev/vda /new ext4 ro,' in Path('/proc/mounts').read_text()
print('SPACEWAR11_UNIFIED_NOBLOCK_WRITES_ON_REJECT_OK',flush=True)
code['main'](root,cap,'/tmp/official11-stage',manifest)
actual={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in Path('/tmp/official11-stage').iterdir()}
expected={name:dg for dg,name in [line.split() for line in Path('/rc-fixture/current-debs.sha256').read_text().splitlines()]}
assert actual==expected and len(actual)==13
print('SPACEWAR11_UNIFIED_ACTUAL_RO_ROOT_13_CARRIER_HASHES_OK',flush=True)

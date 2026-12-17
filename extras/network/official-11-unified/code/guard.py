#!/usr/bin/env python3
"""Read-only admission logic for the exact #10 -> #11 offline installer.

Three distinct contracts: stage (verified packages in RAM), permission to do
filesystem writes, permission to replace one known boot_b. This module presents
the latter two facts only and has no commands that attach/remount or write.
"""
from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import re
import struct

B_SIZE=96<<20
U_SIZE=242_889_863_168
NEW='7.2.9-spacewar50016600421'
LABEL=b'SPACEDEB13'+bytes(6)
ROOT_BLOCKS={2_097_152,59_299_283}
EXACT_B={
    13_758_464:'6296dcf65266da4c92c515d1e76cf4890355554b7febca6427a286cf8558225a',
    # The previously supplied repair can only be admitted if QEMU and hardware
    # paths separately pin the exact bytes/length; never guess from its ABI.
}
TARGET_B='1ad0c609ed4548949c4a4725c1dab786bed94beaabd8db90012a041e8a4a4765'
class Refused(ValueError): pass
def need(ok,msg):
    if not ok: raise Refused(msg)
def value(v, low, high):
    need(type(v) is str and re.fullmatch(r'0|[1-9][0-9]{0,9}',v),'Invalid measurement')
    n=int(v)
    need(low<=n<=high,'Out-of-range measurement')
    return n

def loader(compatible, cmdline, kernel):
    need(compatible.endswith(b'\0') and compatible.count(b'nothing,spacewar\0')==1 and
         b'nothing,spacewar' in compatible.split(b'\0'),'Wrong device tree')
    need(kernel==NEW and type(cmdline) is str and len(cmdline)<4096,'Unknown temporary kernel')
    t=cmdline.split()
    need([z for z in t if 'slot_suffix' in z]==['androidboot.slot_suffix=_b'],'Firmware slot B not unambiguous')
    need([z for z in t if z.startswith('spacewar.mode=')]==['spacewar.mode=offline11'],'Not one exact updater profile')
    need([z for z in t if z.startswith('spacewar.kver=')]==['spacewar.kver='+NEW],'Runtime/kernel mismatch')

@dataclass(frozen=True)
class Part:
    label:str
    kernelname:str
    syspath:str
    byte_size:int
    logical_size:int
    device:tuple[int,int]
    readonly:bool
    holders:bool

def media(parts):
    found={}
    for label, size in (('boot_b',B_SIZE),('userdata',U_SIZE)):
        candidates=[p for p in parts if p.label==label]
        need(len(candidates)==1,'Missing or ambiguous '+label)
        p=candidates[0]
        need(re.fullmatch(r'sd[a-z]+[1-9][0-9]*',p.kernelname) and
             p.syspath.startswith('/sys/devices/') and p.syspath.endswith('/'+p.kernelname),'Bad kernel/sysfs identity')
        s=p.syspath.split('/')
        need(any(re.fullmatch(r'0*1d84000\.(ufs|ufshc)',v) for v in s) and
             not any(v.startswith('usb') for v in s),'Not internal UFS')
        need(p.byte_size==size and p.logical_size==4096 and not p.readonly and not p.holders,
             'Unsafe '+label+' geometry, permission or ownership')
        major,minor=p.device
        need(type(major) is type(minor) is int and 0<major<(1<<20) and 0<=minor<(1<<20),'Invalid kernel device number')
        found[label]=p
    need(found['boot_b'].device!=found['userdata'].device,'Aliased block devices')
    return found['boot_b'],found['userdata']

def inspect_boot(raw):
    need(len(raw)==B_SIZE,'Unexpected boot_b read size')
    for size,identity in EXACT_B.items():
        if hashlib.sha256(memoryview(raw)[:size]).hexdigest()==identity:
            need(not any(memoryview(raw)[size:]),'Unknown, dirty or noncanonical boot_b tail')
            return identity
    raise Refused('Unknown or already updated boot_b. No flashing.')

def inspect_ext4(sblock):
    """The compact checks supplement e2fsck -fn; never call a repair."""
    need(len(sblock)==1024 and struct.unpack_from('<H',sblock,0x38)[0]==0xEF53,'Not an ext4 superblock')
    need(sblock[0x78:0x88]==LABEL,'Not Debian-Spacewar userdata')
    num=struct.unpack_from('<I',sblock,0x4)[0]
    high=struct.unpack_from('<I',sblock,0x150)[0]
    bs=1024<<min(7,struct.unpack_from('<I',sblock,0x18)[0])
    state=struct.unpack_from('<H',sblock,0x3A)[0]
    incompat=struct.unpack_from('<I',sblock,0x60)[0]
    ro_compat=struct.unpack_from('<I',sblock,0x64)[0]
    need(high==0 and num in ROOT_BLOCKS and bs==4096 and num*bs<=U_SIZE,'Unknown or interrupted ext4 geometry')
    need(state==1 and not incompat&4,'Unclean ext4 or pending journal replay')
    need(ro_compat&0x400,'Missing ext4 metadata checksums')
    return num

def usable_power(supplies:Mapping):
    present={k for k,v in supplies.items() if v.get('type')=='Battery'}
    need(present=={'qcom-battmgr-bat'} and supplies.get('qcom-battmgr-usb',{}).get('type')=='USB',
         'No two exact usable Qualcomm power supplies')
    b=supplies['qcom-battmgr-bat']
    u=supplies['qcom-battmgr-usb']
    need(b.get('present')=='1' and b.get('health')=='Good' and b.get('status') in {'Full','Charging'} and u.get('online')=='1',
         'Missing verified battery or external source')
    return value(b.get('capacity'),50,100),value(b.get('temp'),100,400),value(b.get('voltage_now'),3_500_000,4_500_000)

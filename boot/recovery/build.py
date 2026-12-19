#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""R2 candidate: stock #10 + matching evdev + static recovery tools."""
import os, hashlib, struct, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import bootimg as b


def pinned(path,digest):
    data=path.read_bytes()
    b.require(hashlib.sha256(data).hexdigest()==digest,'Unexpected '+str(path))
    return data


def build(stock,drivers,box,fsck,menu,*,auto=False):
    image=pinned(stock,'6296dcf65266da4c92c515d1e76cf4890355554b7febca6427a286cf8558225a')
    busy=pinned(box,'7d93682be37cf6ed46699f6fff546b80bf133cf8ec342c2d04bc23387f78bc34')
    checker=pinned(fsck,'fc4d34eb29d434e004f86dc210018048b998ea80e29c7ea0b9a422de0d7729f6')
    mods={name:(drivers/name).read_bytes() for name in ('usb/typec/mux/fsa4480.ko','spi/spi-geni-qcom.ko')}
    ks,rs=struct.unpack_from('<I4xI',image,8)
    start=b.PAGE+((ks+4095)&~4095)+((rs+4095)&~4095)
    kernel=image[b.PAGE:b.PAGE+ks]
    dtb=image[start:start+struct.unpack_from('<I',image,1648)[0]]
    cmd=image[64:576].split(b'\0')[0].decode('ascii')
    b.check_dtb(dtb)
    b.require(b.boot_image(kernel,b.initrd('internal',busy,mods),dtb,cmd)==image,'Not stock #10 init/modules')
    mods['evdev']=pinned(drivers/'input/evdev.ko','1a3baf2c33579128368c280366b23050d7cf1b586c96b51acd5cf4dcc63ea776')
    ram=b.initrd('internal',busy,mods,recovery=(menu.read_bytes(),checker),auto_fsck=auto,root_uuid=os.environ['SPACEWAR_ROOT_UUID_HEX'].encode('ascii'))
    b.require(len(ram)<0xf00000,'ramdisk overlaps DTB')
    profile='r3' if auto else 'r2'
    return b.boot_image(kernel,ram,dtb,cmd+f' consoleblank=0 spacewar.recovery={profile} '
                        'systemd.mask=hexagonrpcd.service systemd.mask=spacewar-swap.service')


if __name__=='__main__':
    auto=sys.argv[1:2]==['--auto']
    blob=build(*map(Path,sys.argv[2 if auto else 1:]),auto=auto)
    Path('np1-r3.img' if auto else 'np1-r2.img').write_bytes(blob)
    print(hashlib.sha256(blob).hexdigest(),len(blob))

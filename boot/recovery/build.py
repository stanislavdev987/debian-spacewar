#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""R2 candidate: stock #10 + matching evdev + static recovery tools."""
import os, gzip, hashlib, re, struct, sys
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


def bind(template, r2):
    # Only the UUID comes from the owner's previously verified R2.
    image=pinned(template,'9237f4cc7bceb9f0950a70b37644797fe46f4bb61e75d8b2e80d95c45302f7fc')
    previous=pinned(r2,'4bd4439fd4ef60e14ebfc271fe3c47a219aa5256acb089c2c744ad154b3344d8')
    def sections(data):
        k,r=struct.unpack_from('<I4xI',data,8)
        start=b.PAGE+((k+4095)&~4095)
        return start,r,gzip.decompress(data[start:start+r])
    label=b'53504143454445423133000000000000'
    uuid,=re.findall(rb'([a-f0-9]{32})'+label,sections(previous)[2])
    start,r,raw=sections(image)
    marker=b'0'*32+label
    b.require(raw.count(marker)==1 and uuid!=b'0'*32,'invalid UUID template')
    ram=b.compress(raw.replace(marker,uuid+label))
    k,=struct.unpack_from('<I',image,8)
    dtb=start+((r+4095)&~4095)
    size,=struct.unpack_from('<I',image,1648)
    return b.boot_image(image[b.PAGE:b.PAGE+k],ram,image[dtb:dtb+size],image[64:576].rstrip(b'\0').decode('ascii'))


if __name__=='__main__':
    auto=sys.argv[1:2]==['--auto']
    if sys.argv[1:2]==['--bind']:
        auto=True
        blob=bind(*map(Path,sys.argv[2:]))
    else:
        blob=build(*map(Path,sys.argv[2 if auto else 1:]),auto=auto)
    with Path('np1-r3.img' if auto else 'np1-r2.img').open('xb') as out:
        out.write(blob)
    print(hashlib.sha256(blob).hexdigest(),len(blob))

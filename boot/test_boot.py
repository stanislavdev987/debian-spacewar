#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Проверка формата на целевом DTB и BusyBox без устройства. Тестовые данные не публикуются."""
import hashlib, gzip, os, shutil, struct, subprocess, sys, tempfile
from pathlib import Path
import bootimg as b

def entries(data):
    data=gzip.decompress(data)
    p=0
    files={}
    while True:
        assert data[p:p+6]==b'070701'
        sizes=[int(data[p+6+8*i:p+14+8*i],16) for i in range(13)]
        assert sizes[2:4]==[0,0]
        p+=110
        name=data[p:p+sizes[11]-1].decode()
        if name=='TRAILER!!!':
            return files
        assert name not in files
        p=(p+sizes[11]+3)&~3
        files[name]=data[p:p+sizes[6]]
        p=(p+sizes[6]+3)&~3

def verify(path,dtb,box):
    for line in (path/'SHA256SUMS.boot').read_text().splitlines():
        digest,name=line.split()
        assert hashlib.sha256((path/name).read_bytes()).hexdigest()==digest
    for mode,name in b.PROFILES.items():
        data=(path/name).read_bytes()
        m,k,ka,r,ra,s,sa,t,ps,v,osver=struct.unpack_from('<8s10I',data)
        assert (m,ka,ra,s,sa,t,ps,v,osver)==(b'ANDROID!',32768,16777216,0,0,256,4096,2,0)
        assert data[ps+k-len(dtb):ps+k]==dtb
        assert struct.unpack_from('<IIQ',data,1644)==(1660,len(dtb),0x1f00000)
        raw=gzip.decompress(data[ps:ps+k-len(dtb)])
        assert raw[56:60]==b'ARM\x64' and len(raw)==struct.unpack_from('<Q',raw,16)[0]
        pos=ps+((k+ps-1)//ps)*ps
        rd=data[pos:pos+r]
        assert rd==(path/('initrd-'+mode+'.gz')).read_bytes()
        pos+=((r+ps-1)//ps)*ps
        assert data[pos:pos+len(dtb)]==dtb
        files=entries(rd)
        assert files['init']==(b.HERE/'init').read_bytes() and files['bin/busybox']==box
        assert files['mode'].decode().strip()==mode
        assert bytes('spacewar.mode='+mode,'ascii') in data[:ps]
        for n in files['modules'].decode().splitlines():
            assert files[n.lstrip('/')]
        print(name,'OK:',len(files),'newc records')

def main():
    if not __debug__:
        raise RuntimeError('Тесты требуют включённых assert')
    kernel, root, images=map(Path,sys.argv[1:4])
    box=(root/'usr/bin/busybox').read_bytes()
    dtb=(kernel/'spacewar.dtb').read_bytes()
    b.check_dtb(dtb)
    b.arm64_static(box)
    verify(images,dtb,box)
    for check,item in [(b.check_dtb,dtb.replace(b'nothing,spacewar',b'nothing,notphone')),
                        (b.arm64_static,box[:18]+b'\x3e\0'+box[20:])]:
        try:
            check(item)
        except ValueError:
            continue
        raise AssertionError('Отрицательная проверка пропустила другой DTB / архитектуру')
    print('Negative DTB, ELF: OK')
if __name__=='__main__': main()

#!/usr/bin/python3 -I
# SPDX-License-Identifier: MIT
"""Repack the exact signed #10 image, not a new kernel, distro or diagnostic boot."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import re
import stat
import struct

HERE = Path(__file__).resolve().parent
SIGNED = "6296dcf65266da4c92c515d1e76cf4890355554b7febca6427a286cf8558225a"
STOCK_DTB = "929f139753494a9bcb0d14cf844e04a31766878776084fa6a016e2aabddfaf33"
ABI = "7.2.9-spacewar49972059687"
PAGE = 4096
CMD = (f"console=tty1 loglevel=6 fbcon=font:TER16x32 panic=0 spacewar.mode=internal "
       f"spacewar.kver={ABI} root=LABEL=SPACEDEB13 rw rootfstype=ext4").encode()
ADSP = "/reserved-memory/adsp-rpc-remote-heap"
DT_VARIANT = b"Nothing_Spacewar\0"
RUNTIME = {
    "runtime-stage.sh": "3bd8b45e725c918daf1108bf9f05b22224e5f6293ebb5032e2b8fb44eef29150",
    "native-defaults": "1c08db6ed3af873f227589fa2f28f0308452713b861baed88f2fbcd47f6a65c9",
    "gnome-native.conf": "217445ece2ed3f43e04bd07553be258a3631a2d3b96dc1e42c4d5863e95af1bb",
    "start-native-gnome": "8fb58fd906666f00dc12a97e2edf2853cd2c51e017c79752e6d2243b923e0f9b",
    "spacewar-swap": "757e236abcb6415c80f040627737529a389d323ff233430d4f90520e4e66001a",
    "storage.conf": "d8e16a8c5555d344c7aa94c1b0e442c1a442046a8bf34bcea70b7d38072c9ce4",
}


def need(test, error):
    if not test:
        raise ValueError(error)


def h(data):
    return hashlib.sha256(data).hexdigest()


def pad(data, align):
    return data + bytes((-len(data)) % align)


def ceil(n, align):
    return n + (-n) % align


def split_boot(data):
    need(len(data) >= PAGE and data[:8] == b"ANDROID!", "Неверный boot magic")
    ks,ka,rs,ra,ss,sa,t,pg,ver,osv = struct.unpack_from("<10I", data, 8)
    need((ka,ra,ss,sa,t,pg,ver,osv)==(0x8000,0x1000000,0,0,0x100,PAGE,2,0),"Нужен header v2 №10")
    ro,doo,hs,ds,da = struct.unpack_from("<IQIIQ", data, 1632)
    need((ro,doo,hs,da)==(0,0,1660,0x1f00000) and ks>ds>40 and rs<0xf00000,"Неверные offsets/sections")
    i=pg+ceil(ks,pg); j=i+ceil(rs,pg)
    need(len(data)==j+ceil(ds,pg),"Неверная длина boot IMG")
    kernel,ram,dtb = data[pg:pg+ks],data[i:i+rs],data[j:j+ds]
    need(kernel.endswith(dtb) and kernel[:3] == b'\x1f\x8b\x08', "DTB должен быть в обеих секциях")
    need(data[576:596]==boot_id(kernel,ram,dtb), "Не совпала контрольная сумма Android v2")
    return data[:pg],kernel,ram,dtb


def boot_id(kernel,ram,dtb):
    check = hashlib.sha1()  # Android header integrity, independent of release SHA-256.
    for blob in (kernel,ram,b"",b"",dtb):
        check.update(blob)
        check.update(struct.pack("<I",len(blob)))
    return check.digest()


def tree(data):
    need(40<len(data)<1<<20, "Неверная длина FDT")
    magic,total,ostr,oswh,orsv,ver,compat,bcpuid,ssz,tsz=struct.unpack_from(">10I", data)
    need(magic==0xd00dfeed and total==len(data) and (ver,compat)==(17,16), "Нужен FDT 17/16")
    need(40<=orsv<ostr<oswh<=total and orsv%8==0 and ostr%4==0 and ostr+tsz<=oswh
         and oswh+ssz<=total, "Неверные смещения FDT")
    strings=data[oswh:oswh+ssz]; reserve=[]; pos=orsv
    while pos+16<=ostr:
        row=struct.unpack_from(">QQ",data,pos); pos+=16
        if row==(0,0):
            break
        reserve.append(row)
    else:
        raise ValueError("Незавершённый reservations FDT")
    pos=ostr; end=ostr+tsz; paths={}; stack=[]
    while pos+4<=end:
        token,=struct.unpack_from(">I",data,pos); pos+=4
        if token==1:
            eos=data.find(b"\0",pos,end)
            need(eos>=0, "Оборванное имя узла")
            name=data[pos:eos].decode("ascii")
            need((not name and not stack and not paths) or
                 (stack and name and re.fullmatch(r"[a-zA-Z0-9_,.+@-]+",name)), "Имя FDT")
            stack.append(name)
            path="/".join(stack) or "/"
            need(path not in paths,"Дубликат узла")
            paths[path]={}
            pos=ceil(eos+1,4)
        elif token==2:
            need(stack,"Незакрытый стек FDT")
            stack.pop()
        elif token==3:
            need(stack and pos+8<=end,"Неверное свойство FDT")
            n,k=struct.unpack_from(">II",data,pos); pos+=8
            eos=strings.find(b"\0",k)
            need(eos>k and pos+n<=end,"Неверное свойство/значение FDT")
            name=strings[k:eos].decode("ascii")
            props=paths["/".join(stack) or "/"]
            need(name not in props, "Дубликат свойства")
            props[name]=data[pos:pos+n]
            pos=ceil(pos+n,4)
        elif token==4:
            pass
        elif token==9:
            need(not stack and pos==end and paths.get("/") is not None,"Некорректный FDT END")
            return bcpuid,tuple(reserve),paths
        else:
            raise ValueError("Неизвестный FDT token")
    raise ValueError("Нет FDT END")


def verify_board_change(original,fw):
    need(h(original)==STOCK_DTB and fw!=original, "Нужен точный DTB №10 и оба исправления")
    lid,res,old=tree(original)
    need(ADSP in old and old[ADSP].get("reusable")==b"" and "no-map" not in old[ADSP],
         "Исходный ADSP memory не совпал")
    board=old.get("/aliases",{}).get("wifi0",b"")
    need(re.fullmatch(rb"/(?:[a-zA-Z0-9_,.+@-]+/)*[a-zA-Z0-9_,.+@-]+\0",board), "Нет точного wifi0 alias")
    wifi=board[:-1].decode("ascii")
    need(wifi in old and "qcom,calibration-variant" not in old[wifi], "Исходная Wi-Fi board конфигурация изменилась")
    del old[ADSP]["reusable"]
    old[ADSP]["no-map"]=b""
    old[wifi]["qcom,calibration-variant"]=DT_VARIANT
    need(tree(fw)==(lid,res,old),"DTB отклонён: есть иные изменения вне двух подтверждённых свойств")
    return wifi


def cpio(data):
    pos=0; out={}
    while pos+110<=len(data):
        need(data[pos:pos+6]==b"070701","Нужен CPIO newc")
        values=[int(data[pos+6+i*8:pos+14+i*8],16) for i in range(13)]
        pos+=110; n=values[11]; length=values[6]
        need(n>=2 and pos+n<=len(data) and data[pos+n-1]==0,"CPIO имя")
        name=data[pos:pos+n-1].decode("ascii")
        pos=ceil(pos+n,4)
        need(pos+length<=len(data) and name not in out,"CPIO границы/дубликат")
        if name=="TRAILER!!!":
            need(length==0 and not any(data[pos:]),"CPIO trailer")
            return out
        need(re.fullmatch(r"(?:[a-zA-Z0-9_.+-]+/)*[a-zA-Z0-9_.+-]+",name) and
             not {".",".."}&set(name.split("/")),"Только локальные CPIO пути")
        out[name]=values,data[pos:pos+length]
        pos=ceil(pos+length,4)
    raise ValueError("Нет CPIO trailer")


def emit(files):
    chunks=[]
    for name,(vals,data) in files.items():
        n=name.encode("ascii")+b"\0"
        v=vals.copy();v[6]=len(data);v[11]=len(n)
        line=b"070701"+b"".join(f"{x:08x}".encode("ascii") for x in v)+n
        chunks.append(pad(line,4)+pad(data,4))
    return pad(b"".join(chunks),512)


def build(original,dtb, runtime=HERE):
    need(h(original)==SIGNED,"Исходный boot.img не совпал с подписанным №10")
    header,packed,ram,fdt=split_boot(original)
    need(header[64:576].rstrip(b"\0")==CMD,"Требуется нативный internal профиль №10")
    wifi=verify_board_change(fdt,dtb)
    files=cpio(gzip.decompress(ram)); need(files["mode"][1]==b"internal\n","Неверный CPIO профиль")
    vals,init=files["init"]
    hook=b'for n in sys proc dev; do mount -o move "/$n" "/root/$n" || stop move; done\n'
    need(init.endswith(hook+b"exec switch_root /root /sbin/init\n") and init.count(hook)==1,
         "Не совпал безопасный переход к systemd")
    insert=b'''if . /repair-10/runtime-stage.sh && stage_desktop_runtime /root /repair-10; then
    echo 'SPACEWAR: native desktop configuration staged'
else
    umount /sw-gnome10-run 2>/dev/null || :
    echo 'SPACEWAR: keeping original desktop configuration'
fi
'''
    files["init"]=(vals,init.replace(hook,insert+hook))
    def add(name,data,mode):
        need(name not in files,"Повтор имени runtime")
        files[name]=[max(x[0][0] for x in files.values())+1,mode,0,0,1,0,len(data),0,1,0,0,0,0],data
    add("repair-10",b"",stat.S_IFDIR|0o755)
    for name,digest in RUNTIME.items():
        block=(runtime/name).read_bytes()
        need(h(block)==digest,"Не совпал runtime policy: "+name)
        add("repair-10/"+name,block,stat.S_IFREG|0o644)
    add("TRAILER!!!",b"",0)
    rd=gzip.compress(emit(files),mtime=0,compresslevel=6)
    compressed=packed[:-len(fdt)]
    newkernel=compressed+dtb
    need(len(newkernel)<0x1000000-0x8000 and len(rd)<0xf00000,"Пересечение областей памяти ABL")
    head=bytearray(header)
    for off,value in ((8,len(newkernel)),(16,len(rd)),(1648,len(dtb))):
        struct.pack_into("<I",head,off,value)
    head[576:596]=boot_id(newkernel,rd,dtb)
    b=bytes(head)+pad(newkernel,PAGE)+pad(rd,PAGE)+pad(dtb,PAGE)
    _,k2,r2,d2=split_boot(b)
    need(len(b)<=96<<20 and compressed==k2[:-len(d2)] and (r2,d2)==(rd,dtb),"Неверный результат упаковки")
    return b,{"abi":ABI,"boot_original":SIGNED,"boot_repair":h(b),"dtb_original":h(fdt),
              "dtb_repair":h(dtb),"compressed_kernel":h(compressed),"initrd":h(rd),"native_renderer":True,
              "wifi_node":wifi,"install_scope":"boot_b only","runtime_profile":"native Wayland, no automatic scale",
              "physical_verified":False}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("stock",type=Path)
    p.add_argument("dtb",type=Path)
    p.add_argument("image",type=Path)
    args=p.parse_args()
    image,receipt=build(args.stock.read_bytes(),args.dtb.read_bytes())
    need(args.image.suffix==".img","Выход только как отдельный файл .img")
    with args.image.open("xb") as f:
        f.write(image)
    print(json.dumps(receipt,ensure_ascii=True,sort_keys=True))


if __name__=="__main__":
    main()

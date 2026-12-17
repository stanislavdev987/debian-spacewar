#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Apply accepted Kodiak and Spacewar DT fixes, preserving the #10 kernel and ABI."""
import argparse
from pathlib import Path
import hashlib
import struct

STOCK_BOOT_SHA='6296dcf65266da4c92c515d1e76cf4890355554b7febca6427a286cf8558225a'
NODE='/reserved-memory/adsp-rpc-remote-heap'
STOCK_DTB_SHA='929f139753494a9bcb0d14cf844e04a31766878776084fa6a016e2aabddfaf33'
WIFI_NODE='/soc@0/wifi@17a10040'
WIFI_PROP='qcom,calibration-variant'
WIFI_VALUE=b'Nothing_Spacewar\0'
UPSTREAM='0848803d3508bcc5ebce717e049e3b0066059037'

def check(ok, msg):
    if not ok: raise ValueError(msg)

def pad(n):
    return (n+4095)&~4095

def sha(x):
    return hashlib.sha256(x).hexdigest()

def components(blob):
    check(len(blob)>4096 and blob[:8]==b'ANDROID!','not Android boot')
    k,ka,rd,ra,s,sa,t,p,v,os=struct.unpack_from('<10I',blob,8)
    check((ka,ra,s,sa,t,p,v)==(0x8000,0x1000000,0,0,0x100,4096,2),'not expected header v2')
    cr,co,hs,d,da=struct.unpack_from('<IQIIQ',blob,1632)
    check((cr,co,hs,da)==(0,0,1660,0x1f00000),'unexpected DTBO/DTB field')
    kr0=p; rr0=kr0+pad(k); dd0=rr0+pad(rd)
    check(k>d>0 and rd>0 and dd0+pad(d)==len(blob),'wrong payload sizes')
    kernel,ramdisk,dtb=blob[kr0:kr0+k],blob[rr0:rr0+rd],blob[dd0:dd0+d]
    check(kernel.endswith(dtb) and kernel.startswith(b'\x1f\x8b\x08'),'DTB copy at kernel tail missing')
    check(blob[576:596]==image_id(kernel,ramdisk,dtb),'boot ID mismatch')
    return (kernel,ramdisk,dtb),(kr0,rr0,dd0)

def image_id(kernel,ramdisk,dtb):
    h=hashlib.sha1()
    for data in kernel,ramdisk,b'',b'',dtb:
        h.update(data); h.update(struct.pack('<I',len(data)))
    return h.digest()

def fdt(blob):
    check(len(blob)>=40,'truncated FDT')
    mg,n,so,to,rv,ver,cv,cp,fsize,ssize=struct.unpack_from('>10I',blob,0)
    check(mg==0xd00dfeed and n==len(blob) and ver>=17 and rv>=40,'FDT header mismatch')
    check(so%4==0 and so+ssize<=n and to+fsize<=n and so+ssize<=to,'FDT ranges')
    end=so+ssize; seen={}
    path=[]; i=so
    while i+4<=end:
        kind,=struct.unpack_from('>I',blob,i);i+=4
        if kind==1:
            e=blob.index(b'\0',i,end)
            nam=blob[i:e].decode('ascii')
            check(('/' not in nam) and (bool(path)==bool(nam)),'node name')
            path.append(nam); cur='/'.join(path) or '/'
            check(cur not in seen,'duplicate path'); seen[cur]={}
            i=(e+4)&~3
        elif kind==2:
            check(path,'extra end node')
            path.pop()
        elif kind==3:
            check(path and i+8<=end,'property header')
            sz,off=struct.unpack_from('>II',blob,i)
            check(i+8+sz<=end and off<fsize,'FDT prop bounds')
            e=blob.index(b'\0',to+off,to+fsize)
            key=blob[to+off:e].decode('ascii')
            cur='/'.join(path) or '/'
            check(key and key not in seen[cur],'empty or duplicate property')
            seen[cur][key]=(blob[i+8:i+8+sz],i+4,off)
            i=(i+8+sz+3)&~3
        elif kind==4:continue
        elif kind==9:
            check(not path and i==end,'unclosed FDT node or extra FDT structure')
            return seen
        else:raise ValueError('unknown FDT token')
    raise ValueError('FDT end marker missing')

def transform_adsp(dtb):
    fields=fdt(dtb)
    need=fields[NODE]
    check(fields['/']['compatible'][0]==b'nothing,spacewar\0qcom,sm7325\0','not Spacewar')
    check('no-map' not in need and 'reusable' in need and need['reusable'][0]==b'', 'expected only reusable')
    required={'compatible':b'shared-dma-pool\0','size':struct.pack('>II',0,0x800000),
              'alignment':struct.pack('>II',0,0x400000),'alloc-ranges':struct.pack('>4I',0,0x80000000,0,0x80000000)}
    check(all(need[k][0]==v for k,v in required.items()) and len(need['phandle'][0])==4 and 'reg' not in need,
          'changed ADSP heap reservation')
    refs=[(k,fields[k].get('label',(b'',))[0]) for k in fields
          if fields[k].get('memory-region',(b'',))[0]==need['phandle'][0]]
    check(len(refs)==1 and 'remoteproc@3700000' in refs[0][0] and refs[0][1]==b'adsp\0','unexpected memory-region consumer')
    nms={p['no-map'][2] for p in fields.values() if 'no-map' in p and p['no-map'][0]==b''}
    check(len(nms)==1,'no canonical FDT no-map name')
    out=bytearray(dtb)
    struct.pack_into('>I',out,need['reusable'][1],nms.pop())
    out=bytes(out)
    after=fdt(out)
    before_v={k:{n:x[0] for n,x in v.items()} for k,v in fields.items()}
    after_v={k:{n:x[0] for n,x in v.items()} for k,v in after.items()}
    del before_v[NODE]['reusable']
    before_v[NODE]['no-map']=b''
    check(after_v==before_v,'changed another device property')
    return out

def payload_fields(blob):
    return {path:{key:prop[0] for key,prop in node.items()} for path,node in fdt(blob).items()}

def patch_dtb(dtb):
    check(sha(dtb)==STOCK_DTB_SHA,'requires exact signed #10 DTB bytes, not another board/revision')
    d1=transform_adsp(dtb)
    fields=fdt(d1)
    check(fields['/aliases']['wifi0'][0]==WIFI_NODE.encode()+b'\0','unexpected wifi0 alias')
    node=fields[WIFI_NODE]
    check(node['compatible'][0]==b'qcom,wcn6750-wifi\0' and node['status'][0]==b'okay\0',
          'unexpected Wi-Fi hardware')
    check(all(WIFI_PROP not in props for props in fields.values()),'unexpected calibration field on original')
    mg,n,so,to,rv,ver,cv,cp,ss,sz=struct.unpack_from('>10I',d1,0)
    p=node['compatible'][1]-8
    check(so<=p<so+sz and struct.unpack_from('>I',d1,p)[0]==3,'invalid property insertion point')
    prop=struct.pack('>III',3,len(WIFI_VALUE),ss)+WIFI_VALUE+b'\0'*(-len(WIFI_VALUE)%4)
    key=WIFI_PROP.encode()+b'\0'
    data=bytearray(d1[:p]+prop+d1[p:to+ss]+key+d1[to+ss:])
    struct.pack_into('>I',data,4,len(data))
    struct.pack_into('>I',data,12,to+len(prop))
    struct.pack_into('>II',data,32,ss+len(key),sz+len(prop))
    out=bytes(data)
    before=payload_fields(dtb)
    del before[NODE]['reusable']
    before[NODE]['no-map']=b''
    before[WIFI_NODE][WIFI_PROP]=WIFI_VALUE
    check(payload_fields(out)==before,'changed another device property')
    check(out[rv:so]==dtb[rv:so], 'reserve map changed')
    return out

def apply_stock_boot(stock):
    check(sha(stock)==STOCK_BOOT_SHA,'need exact signed #10 original boot.img')
    (k,rd,d),(k0,r0,d0)=components(stock)
    dtb=patch_dtb(d)
    newk=k[:-len(d)]+dtb
    h=bytearray(stock[:k0])
    struct.pack_into('<I',h,8,len(newk))
    struct.pack_into('<I',h,1648,len(dtb))
    h[576:596]=image_id(newk,rd,dtb)
    out=bytes(h)+newk.ljust(pad(len(newk)),b'\0')+rd.ljust(pad(len(rd)),b'\0')+dtb.ljust(pad(len(dtb)),b'\0')
    (k1,rd1,d2),_=components(out)
    check(k1[:-len(d2)]==k[:-len(d)] and rd1==rd and d2==dtb,'unrelated payload change')
    return out

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('stock',type=Path);ap.add_argument('output',type=Path)
    args=ap.parse_args()
    stock=args.stock.read_bytes()
    new=apply_stock_boot(stock)
    with args.output.open('xb') as f:f.write(new)
    print('accepted upstream',UPSTREAM)
    print('boot original',sha(stock))
    print('boot amended ',sha(new))
    for b,lab in ((stock,'stock'),(new,'repaired')):
        (k,rd,d),_=components(b)
        print(lab,'kernel(gzip)',sha(k[:-len(d)]),'ramdisk(gzip)',sha(rd),'dtb',sha(d),len(d))
if __name__=='__main__':main()

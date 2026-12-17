#!/usr/bin/env python3
import io, tarfile, struct, zlib
from pathlib import PurePosixPath
MAX=128<<20
def req(ok,s):
    if not ok: raise ValueError(s)
def safe_path(x):
    pp=PurePosixPath(x)
    req(pp.parts and not pp.is_absolute() and pp.as_posix()==x
        and not {'..','.'}.intersection(pp.parts)
        and pp.parts[0] in ('usr','etc','lib','boot','var'), 'Invalid tar path')
def tar_items(data):
    with tarfile.open(fileobj=io.BytesIO(data),mode='r:') as tar:
        for i in tar:
            s=i.name.removeprefix('./')
            if not i.isreg() or not i.size:continue
            safe_path(s)
            if not (0<=i.offset_data<i.offset_data+i.size<=len(data)):raise ValueError('bad tar span')
            yield s,i.offset_data,i.size
def gzip_payload(data):
    a=zlib.decompressobj(31)
    out=a.decompress(data,MAX+1)
    req(a.eof and len(out)<=MAX,'nested gzip unexpected/limit')
    n=len(data)-len(a.unused_data)
    req(n>=18 and data[:3]==b'\x1f\x8b\x08' and data[3]==0,'gzip header not a supported fixed header')
    return n,out
def reversible_transform(data):
    ops=[]
    for name,p,n in tar_items(data):
        content=data[p:p+n]
        if n<4096:continue
        if (name.endswith('.gz') or name.rsplit('/',1)[-1].startswith('vmlinuz-')) and content[:2]==b'\x1f\x8b':
            size,raw=gzip_payload(content)
            req(size==len(content),'unexpected trailing .gz payload '+name)
            ops.append((p,size,raw,name))
        elif name.rsplit('/',1)[1]=='boot.img' and content.startswith(b'ANDROID!'):
            k,r,page,version=[struct.unpack_from('<I',content,q)[0] for q in (8,16,36,40)]
            req(page==4096 and version==2,'expected boot v2')
            pg=lambda x:x+(-x%page)
            for start,size,label in ((page,k,'kernel'),(page+pg(k),r,'ramdisk')):
                consumed,raw=gzip_payload(content[start:start+size])
                if label=='ramdisk':req(consumed==size,'unexpected ramdisk trailing bytes')
                ops.append((p+start,consumed,raw,name+':'+label))
    prev=0; dest=bytearray()
    for p,n,raw,name in sorted(ops):
        req(p>=prev,'overlapping gzip streams')
        dest+=data[prev:p]
        dest+=raw
        prev=p+n
    dest+=data[prev:]
    return bytes(dest)

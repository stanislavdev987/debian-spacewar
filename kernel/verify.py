#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Проверки готовых артефактов. Телефон не нужен."""
import argparse, gzip, struct, subprocess
from pathlib import Path
HERE = Path(__file__).resolve().parent

def require(test, desc):
    if not test: raise ValueError(desc)

def parse_fdt(payload):
    magic,size,tree,strings,_,version,_,_,nstrings,ntree=struct.unpack_from('>10I',payload)
    require(magic==0xd00dfeed and size==len(payload) and version>=17,'Заголовок FDT')
    require(tree+ntree<=size and strings+nstrings<=size,'Границы FDT')
    path=[]
    nodes={}
    i=tree
    while i<tree+ntree:
        tag,=struct.unpack_from('>I',payload,i);i+=4
        if tag==1:
            end=payload.index(b'\x00',i)
            path.append(payload[i:end].decode('ascii'))
            i=(end+4)&~3
            nodes['/'.join(path)]={}
        elif tag==2: path.pop()
        elif tag==3:
            n,off=struct.unpack_from('>II',payload,i);i+=8
            require(i+n<=tree+ntree and off<nstrings,'Свойство FDT')
            key=payload[strings+off:payload.index(b'\x00',strings+off,strings+nstrings)].decode('ascii')
            nodes['/'.join(path)][key]=payload[i:i+n];i=(i+n+3)&~3
        elif tag==4: continue
        elif tag==9:
            require(not path,'Баланс узлов FDT')
            return nodes
        else: raise ValueError('Неизвестный тег FDT')
    raise ValueError('Файл FDT оборван')

def enabled(nodes,p):
    while True:
        if nodes[p].get('status',b'okay\0').rstrip(b'\0') not in (b'okay', b'ok'): return False
        if not p: return True
        p=p.rpartition('/')[0]

def check_adsp_remote_heap(nodes):
    path = '/reserved-memory/adsp-rpc-remote-heap'
    fastrpc = '/soc@0/remoteproc@3700000/glink-edge/fastrpc'
    require(path in nodes and fastrpc in nodes and enabled(nodes, path) and
            enabled(nodes, fastrpc), 'Нет активной резервации ADSP/FastRPC')
    heap = nodes[path]
    require(heap.get('no-map') == b'' and 'reusable' not in heap,
            'Небезопасная карта ADSP: требуется no-map без reusable')
    require(heap.get('compatible') == b'shared-dma-pool\0' and
            heap.get('size') == struct.pack('>2I', 0, 0x800000) and
            heap.get('alignment') == struct.pack('>2I', 0, 0x400000) and
            heap.get('alloc-ranges') == struct.pack('>4I', 0, 0x80000000, 0, 0x80000000),
            'Изменена штатная резервация ADSP')
    handle = heap.get('phandle', b'')
    rpc = nodes[fastrpc]
    require(len(handle) == 4 and handle != b'\0' * 4 and
            rpc.get('compatible') == b'qcom,fastrpc\0' and rpc.get('memory-region') == handle,
            'Неверная привязка ADSP/FastRPC к резервации')


def check_dt(blob):
    nodes=parse_fdt(blob)
    require(nodes['']['compatible']==b'nothing,spacewar\0qcom,sm7325\0','Другое устройство')
    check_adsp_remote_heap(nodes)
    devs = {k:v for k,v in nodes.items() if enabled(nodes,k)}
    for compat,count in [('qcom,wcn6750-wifi',1),('qcom,wcn6750-bt',1),('nxp,tfa9873',2),('focaltech,fts_ts',1),('visionox,rm692e5',1),('qcom,wcd9385-codec',1),('qcom,sm7325-sndcard',1),('qcom,sc7280-venus',1),('ramoops',1)]:
        found = [k for k,v in devs.items() if compat.encode() in v.get('compatible',b'').split(b'\0')]
        require(len(found)==count, compat+' — число активных узлов: '+str(len(found)))
        if compat=='focaltech,fts_ts':
            props=devs[found[0]]
            require(struct.unpack('>4I',props['focaltech,display-coords'])==(0,0,1080,2400),'Сенсор: размер')
            require(struct.unpack('>I',props['focaltech,max-touch-number'])==(10,),'Сенсор: касания')
    for addr in ('1d84000','3d00000','4080000','3700000','8a00000','1e40000'):
        require(any(k.endswith('@'+addr) for k in devs), 'Узел '+addr)
    for fw in ['adsp','cdsp','modem','wpss','ipa_fws','a660_zap','vpu20_1v']:
        name=('qcom/sm7325/nothing/spacewar/'+fw+'.mbn').encode()
        require(any(name in x.get('firmware-name',b'').split(b'\0') for x in devs.values()), name.decode())
    print('Проверено DTB: Spacewar, UFS, GPU, модем, Wi-Fi, BT, звук, тач, видео, 7 путей микропрограмм')

def check_image(p):
    subprocess.run(['sha256sum','-c','--quiet','MANIFEST.sha256'],cwd=p,check=True)
    subprocess.run(['bash',str(HERE/'check-config'),str(p/'kernel.config')],check=True)
    kernel=gzip.decompress((p/'Image.gz').read_bytes())
    require(kernel[56:60]==b'ARM\x64','Сигнатура Linux ARM64')
    memsize,=struct.unpack_from('<Q',kernel,16)
    require(len(kernel)<=memsize<=256<<20, 'Некорректный объём памяти ядра')
    v=(p/'kernel.release').read_text().strip()
    require(('Linux version '+v+' ').encode() in kernel,'Неверная версия ядра')
    d=p/'modules/lib/modules'/v
    files={str(x.relative_to(d)) for x in d.rglob('*.ko')}
    deps={}
    for line in (d/'modules.dep').read_text().splitlines():
        key,names=line.split(':',1)
        deps[key]=set(names.split())
        require(deps[key]<=files,'Зависимость '+key)
    require(set(deps)==files and len(files)>0, 'Ошибка depmod')
    for name in sorted(files):
        raw=(d/name).read_bytes()
        require(raw[:6]==b'\x7fELF\x02\x01' and raw[18:20]==b'\xb7\x00',name+' не ARM64')
        require(('vermagic='+v+' ').encode() in raw,'Версия модуля '+name)
        require(raw.endswith(b'~Module signature appended~\n'), 'Модуль без подписи '+name)
    require(not list(d.rglob('*.pem')) and not any(x.is_symlink() for x in d.rglob('*')), 'Нарушена изоляция пакета')
    for name in ('fts_tp','spi-geni-qcom','ath11k','ath11k_ahb','qcom_q6v5_pas','rmnet','qcom_pd_mapper','snd-soc-tfa9872'):
        require(any(Path(f).stem.replace('-','_')==name.replace('-','_') for f in files), 'Нет '+name)
    subprocess.run(['python3',str(HERE/'check-fts.py'),str(p)],check=True)
    print(f'{v}: размер Image {len(kernel)}, в памяти {memsize}, модулей ARM64 с маркером подписи {len(files)}')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path)
    parser.add_argument('--dtb-only',action='store_true',help='Передан один файл DTB')
    args=parser.parse_args()
    check_dt((args.path if args.dtb_only else args.path/'spacewar.dtb').read_bytes())
    if not args.dtb_only: check_image(args.path)

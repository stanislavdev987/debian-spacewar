#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Проверка внешних релизов. Не извлекает сторонние файлы, не исполняет и не устанавливает их."""
import argparse,hashlib,os,subprocess,tarfile,tempfile,zipfile
from pathlib import Path
ARTIFACTS={
    'sing-box':('SagerNet/sing-box','v1.14.9','sing-box_1.14.9_linux_arm64.deb',29950254,
                'ac6ef0100cd012a770a5d127fa2555bd0d18b0a783cedde8a6ddb044dde516f0'),
    'xray':('XTLS/Xray-core','v26.11.9','Xray-linux-arm64-v8a.zip',15231921,
            '64ed6858982a7f5eb85d88b811089063bd4f17561f4c8f44e0f1dc8e6f6430be')}

def check(key, path):
    repo,version,name,size,expected=ARTIFACTS[key]
    path=path.resolve()
    if path.stat().st_size != size or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
        raise ValueError('Размер или SHA-256 не совпал: '+name)
    if key=='xray':
        with zipfile.ZipFile(path) as z:
            if z.testzip() is not None: raise ValueError('Ошибка CRC архива')
            with z.open('xray') as f: header=f.read(20)
    else:
        for field,need in [('Package',key),('Version',version[1:]),('Architecture','arm64')]:
            if subprocess.check_output(['dpkg-deb','-f',path,field],text=True).strip()!=need:
                raise ValueError(field)
        header=b''
        with subprocess.Popen(['dpkg-deb','--fsys-tarfile',path],stdout=subprocess.PIPE) as proc:
            with tarfile.open(fileobj=proc.stdout,mode='r|') as t:
                for m in t:
                    if m.isfile() and m.name=='./usr/bin/sing-box':
                        header=t.extractfile(m).read(20)
            proc.stdout.read()
            if proc.wait(): raise ValueError('Неверные данные .deb')
    if header[:6]!=b'\x7fELF\x02\x01' or header[18:20]!=b'\xb7\0':
        raise ValueError('Не ELF AArch64')
    print(repo,version,name,expected,'ARM64 OK')

def main():
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument('key',choices=ARTIFACTS)
    args.add_argument('directory',type=Path)
    args.add_argument('--download',action='store_true')
    a=args.parse_args()
    repo,version,name,size,_=ARTIFACTS[a.key]
    path=a.directory/name
    if a.download:
        if os.geteuid()==0: raise SystemExit('Запустите без sudo')
        url=f'https://github.com/{repo}/releases/download/{version}/{name}'
        with tempfile.NamedTemporaryFile(dir=a.directory) as tmp:
            subprocess.run(['curl','-q','--fail','--location','--proto','=https','--proto-redir','=https',
                            '--max-filesize',str(size),'--output',tmp.name,url],check=True)
            check(a.key,Path(tmp.name))
            os.link(tmp.name,path)
    else:
        check(a.key,path)
if __name__=='__main__': main()

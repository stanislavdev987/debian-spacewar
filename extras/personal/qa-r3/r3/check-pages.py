#!/usr/bin/env python3
"""Read-only production Pages check for this exact #8 package set."""
import datetime as dt
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from hashlib import sha256
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

BASE = 'https://stanislavdev987.github.io/debian-spacewar/apt'
DIST = BASE + '/dists/trixie-spacewar'
MIN_GENERATION = 49975607627
FP = 'E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A'
SHA = re.compile(r'[a-f0-9]{64}')
EXACT = '7.2.9+spacewar49972059687-2'
STOCK = {'spacewar-workstation': '0.1.1-1+ci49972059687', 'spacewar-bootctrl': '0.2.2-3+ci49972059687',
         **dict.fromkeys(('spacewar-hardware','spacewar-system','spacewar-desktop'), '0.1.0-1+ci49972059687')}
KERNEL = ('linux-image-spacewar','linux-dtb-spacewar','spacewar-initramfs')
EXPECTED = {**STOCK, **dict.fromkeys((*KERNEL, 'spacewar-boot-manager'), EXACT),
            **dict.fromkeys(tuple(x+'-7.2.9-spacewar49972059687' for x in (*KERNEL,'spacewar-boot')),EXACT)}
PARSER = BytesParser()

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def field(tree, name):
    values = tree.get_all(name, [])
    require(len(values) == 1, 'поле ' + name)
    return values[0].strip()

def download(url, out, max_size):
    # Do not follow a redirect to a different server. The checked URL is the public APT archive.
    sp.run(['curl','--disable','--proto','=https','--fail','--silent','--show-error',
            '--max-time','30','--max-filesize',str(max_size),'-o',str(out),url],check=True,timeout=33)
    require(0 < out.stat().st_size <= max_size, 'размер файла ' + out.name)

def release(data, now):
    m = PARSER.parsebytes(data)
    require(tuple(field(m,x) for x in ('Origin','Suite','Codename','Architectures','Components')) ==
            ('Debian-Spacewar','trixie-spacewar','trixie-spacewar','arm64','main'),'не тот репозиторий или архитектура')
    generation = int(field(m,'X-Spacewar-Generation'))
    start, end = (parsedate_to_datetime(field(m,x)).timestamp() for x in ('Date','Valid-Until'))
    require(generation >= MIN_GENERATION and start-10<= now <end and 0 < end-start <= 21*86400,'срок действия InRelease')
    rows = [r.split() for r in field(m,'SHA256').splitlines()]
    h,n,_ = [r for r in rows if r[2:] == ['main/binary-arm64/Packages']][0]
    require(sum(r[2:] == ['main/binary-arm64/Packages'] for r in rows)==1
            and SHA.fullmatch(h) and n.isascii() and n.isdigit() and 0<int(n)<2**20,'SHA-256 индекса Packages')
    return generation,int(end),h,int(n)

def index(data, manifest):
    rows = {}
    for s in re.split(rb'\n\n+',data.strip()):
        q = PARSER.parsebytes(s)
        p,v,a = (field(q,k) for k in ('Package','Version','Architecture'))
        if EXPECTED.get(p) != v or a != 'arm64':
            continue  # Older revisions can share this signed index.
        name = f'{p}_{v}_{a}.deb'
        h = field(q,'SHA256')
        f = field(q,'Filename')
        n = field(q,'Size')
        require(f == 'pool/main/' + name,'не тот путь DEB: ' + name)
        require(n.isascii() and n.isdigit() and int(n)>0,'некорректный размер DEB: ' + name)
        require(name not in rows and SHA.fullmatch(h) and manifest.get(name)==h,
                'хеш/повтор файла в подписанном индексе: ' + name)
        rows[name]=h
    require(len(rows)==len(EXPECTED)==13,'подписанный индекс не содержит все 13 DEB именно из №10')

def check(folder, key, workspace):
    matches = {}
    for row in (folder/'SHA256SUMS').read_text(encoding='ascii').splitlines():
        result = re.fullmatch(r'([a-f0-9]{64})  ([a-zA-Z0-9._+-]+)', row)
        require(result is not None, 'неожиданный SHA256SUMS')
        h,name = result.groups()
        require(name not in matches, 'повтор имени в SHA256SUMS')
        matches[name]=h
    with tempfile.TemporaryDirectory(prefix='check-pages-10-',dir=workspace) as t:
        t=Path(t)
        home=t/'gnupg'; home.mkdir(mode=0o700)
        g=['gpg','--no-options','--no-autostart','--homedir',str(home),'--batch','--no-tty']
        output=sp.check_output(g+['--with-colons','--show-keys',str(key)],timeout=20).decode('utf-8')
        records=[r.split(':') for r in output.splitlines()]
        types=[r[0] for r in records]
        require(types.count('pub')==1 and not ({'sec','ssb'} & set(types)),'ожидается один открытый ключ')
        first=next(r[9] for r in records if r[0]=='fpr')
        require(first==FP,'отпечаток открытого ключа')
        ring=t/'spacewar.gpg'
        sp.run(g+['--output',str(ring),'--dearmor',str(key)],check=True,timeout=20,stdout=sp.DEVNULL)
        draw=t/'InRelease'; clear=t/'Release'
        download(DIST+'/InRelease',draw,128*1024)
        signed=sp.run(g+['--no-default-keyring','--keyring',str(ring),'--status-fd','1','--output',str(clear),'--decrypt',str(draw)],
                      check=True,timeout=20,stdout=sp.PIPE).stdout.decode('ascii',errors='replace').splitlines()
        sig=[line.split() for line in signed if line.startswith('[GNUPG:] VALIDSIG ')]
        require(len(sig)==1 and sig[0][-1]==FP and
                not any(line.split()[1] in ('BADSIG','ERRSIG','EXPKEYSIG','EXPSIG','REVKEYSIG','NO_PUBKEY')
                        for line in signed if line.startswith('[GNUPG:] ')),
                'InRelease не подписан утверждённым ключом')
        gen,end,digest,length=release(clear.read_bytes(),dt.datetime.now(dt.timezone.utc).timestamp())
        packages=t/'Packages'
        download(DIST+'/main/binary-arm64/by-hash/SHA256/'+digest,packages,length)
        raw=packages.read_bytes()
        require(len(raw)==length and sha256(raw).hexdigest()==digest,'подмена индекса Packages')
        index(raw,matches)
        print(f'SPACEWAR_10_PAGES_OK {gen} {digest} {end}')

if __name__=='__main__':
    try:
        bundle,key,tmp=map(Path,sys.argv[1:])
        check(bundle.resolve(strict=True),key.resolve(strict=True),tmp.resolve(strict=True))
    except (OSError,ValueError,IndexError,TypeError,sp.SubprocessError) as e:
        raise SystemExit(f'СТОП: не подтверждён опубликованный APT Spacewar для №10 ({e})')

#!/usr/bin/env python3
"""Read-only exact published payload and cross-generation version closure check."""
from pathlib import Path
import email.parser, hashlib, io, json, re, subprocess, sys, tarfile, tempfile

PROD='E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A'
RUN='50091843569'
GEN='50097000800'
DIST='dists/trixie-spacewar'
TARSHA='69b6cf5fa974d827f6ca3a685f5d6b57fac17fd0f03126f14103e8c9742213e4'
INDEX='a9c4cfca7ba70abcc7b20b449424222fb6d9896d646f886a00b36bd67c1ddfe4'
SUM='c008fc48f348ed54d5663ec5fd17d862ac28795756c47edb4764a256e69f7c2b'
NAME=re.compile(r'([a-z0-9][a-z0-9.-]*)_([a-zA-Z0-9+~.-]+)_arm64\.deb')
PARSE=email.parser.BytesParser()


def need(v,why):
    if not v:raise ValueError(why)


def sha(x):return hashlib.sha256(x).hexdigest()


def detached(key,sig,artifact):
    out=subprocess.check_output(['sqv','--keyring',key,sig,artifact]).decode().splitlines()
    need(out==[PROD],'signature from unexpected project primary')


def get(c,name,lim):
    m=[m for m in c.getmembers() if m.name==name]
    need(len(m)==1 and m[0].isreg() and 0<m[0].size<=lim,'missing or unsafe member')
    d=c.extractfile(m[0]).read()
    need(len(d)==m[0].size,'short')
    return d


def lt(a,b):
    p=subprocess.run(['dpkg','--compare-versions',a,'lt',b])
    need(p.returncode in (0,1),'invalid Debian version')
    return p.returncode==0


def main(dir):
    t=dir/'apt-state.tar';sums=dir/'SHA256SUMS';key=dir/'archive-key.asc'
    for a,d in [(t,TARSHA),(sums,SUM)]:
        need(sha(a.read_bytes())==d,'immutable release artifact mismatch')
        detached(key,Path(str(a)+'.asc'),a)
    expected={}
    for row in sums.read_text().splitlines():
        digest,fn=row.split('  ')
        m=NAME.fullmatch(fn)
        if m:
            need(RUN in m[2] and fn not in expected,'unexpected package/ABI identity')
            expected[fn]=digest
    need(len(expected)==13,'expected exact full Spacewar package set')
    with tarfile.open(t) as a,tempfile.TemporaryDirectory(prefix='sw12-debs-') as tmp:
        path=Path(tmp);p=path/'InRelease';out=path/'Release'
        p.write_bytes(get(a,DIST+'/InRelease',16384))
        identity=subprocess.check_output(['sqv','--keyring',key,'--output',out,'--cleartext',p]).decode().splitlines()
        need(identity==[PROD],'wrong trusted origin')
        release=PARSE.parsebytes(out.read_bytes())
        need(release['X-Spacewar-Generation']==GEN and release['Suite']=='trixie-spacewar'
             and release['Architectures']=='arm64','wrong release contract')
        packages=get(a,DIST+'/main/binary-arm64/Packages',65536)
        need(sha(packages)==INDEX and len(packages)==15300,'exact Packages index differs')
        need([line.split()[:2] for line in release['SHA256'].splitlines()
              if line.split()[2:]==['main/binary-arm64/Packages']]==[[sha(packages),str(len(packages))]],
             'Packages not covered by InRelease')
        rows=[PARSE.parsebytes(row+b'\n') for row in packages.split(b'\n\n') if row.strip()]
        by={}
        for row in rows:
            n=Path(row['Filename']).name
            need(row['Filename']=='pool/main/'+n and NAME.fullmatch(n) and n not in by,'invalid pool path')
            by[n]=row
        need(len(by)==26 and set(expected)<=set(by),'26 exact pool records required')
        for n,h in expected.items():
            row=by[n]
            deb=get(a,'pool/main/'+n,32<<20)
            need(h==sha(deb)==row['SHA256'] and str(len(deb))==row['Size'],'package bytes mismatch')
            f=path/n;f.write_bytes(deb)
            d=subprocess.check_output(['dpkg-deb','--ctrl-tarfile',f])
            with tarfile.open(fileobj=io.BytesIO(d)) as c:
                ns={m.name.removeprefix('./') for m in c if m.isfile()}
                need(ns in ({'control'},{'control','conffiles'}),'unexpected binary maintainer script')
            needs=PARSE.parsebytes(subprocess.check_output(['dpkg-deb','-f',f]))
            for k in ('Package','Version','Architecture','Depends','Conflicts','Pre-Depends','Breaks','Replaces'):
                need(row[k]==needs[k],'signed index disagrees with embedded control')
        history=json.loads(get(a,'history.json',65536))
        need(history['generation']==int(GEN),'history generation mismatch')
        need(history['kept'][0]==sorted(expected),'history latest package shape mismatch')
        generation_sets={}
        for n,h in history['history'].items():
            match=NAME.fullmatch(n)
            need(match and re.fullmatch('[a-f0-9]{64}',h),'invalid historical package record')
            generation_sets.setdefault(match[1],[]).append(match[2])
        pairs=0
        for n in expected:
            q,v=NAME.fullmatch(n).groups()
            older=set(generation_sets[q])-{v}
            if older:
                need(all(lt(v0,v) for v0 in older),'package downgrade or history conflict')
                pairs+=len(older)
        versioned=[x for x in expected if re.search(r'-7\.2\.9-spacewar'+RUN+'_',x)]
        need(len(versioned)==4 and pairs==27,'historical generation closure incomplete')
        print('SPACEWAR12_SIGNED_FULL_13_OK data+embedded-ctrl; architecture arm64; no custom maintainer scripts')
        print('SPACEWAR12_DPKG_MONOTONIC_27_OK nine shared names across signed #9/#10/#11 + four distinct #12 ABI')
        print('Unrelated apt dependencies, trigger execution and user base still require actual solver/preflight.')


if __name__=='__main__':main(Path(sys.argv[1]))

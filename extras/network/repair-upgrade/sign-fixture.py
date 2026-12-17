#!/usr/bin/env python3
"""Produce private test evidence using the real archive builder with a throwaway key."""
import email.parser
import email.utils
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time

collect=runpy.run_path(str(Path(__file__).with_name('collect.py')))
OLD_SIGN_RUN,pins,require,sha256=(collect[k] for k in ('OLD_SIGN_RUN','pins','require','sha256'))

REPO = Path.cwd()
sys.path.insert(0,str(REPO/'packaging/apt'))
import archive
import publish

PRIMARY = 'E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A'
PRIMARY_SHA256 = '69f385856b8e37541e5d22a999b76a4945f24bfbe9de0abd79a1598cd3484045'
BASE_ABI = '7.2.9-spacewar49972059687'
BASE_WORKSTATION = 'spacewar-workstation_0.1.1-1+ci49972059687_arm64.deb'
BASE_WORKSTATION_SHA256 = 'a23e6c904df550060b855ccad4a8ba1126f311fe3310108481847d025455caae'


def gpgrun(home,*args):
    run=['gpg','--no-options','--batch','--no-tty',*args]
    return subprocess.check_output(run, env={**os.environ,'GNUPGHOME':str(home)},
                                   stderr=subprocess.PIPE,timeout=45)


def test_fingerprint(home):
    vals=gpgrun(home,'--with-colons','--fingerprint','--list-keys').decode().splitlines()
    keys=[line.split(':')[9] for line in vals if line.startswith('fpr:')]
    require(len(keys)==1 and re.fullmatch('[0-9A-F]{40}',keys[0]) and keys[0]!=PRIMARY,
            'Unexpected identity in isolated disposable test keyring')
    return keys[0]


def verify_index(tree):
    d=tree/archive.DIST
    release=(d/'Release').read_text()
    f=email.parser.Parser().parsestr(release)
    p=d/archive.INDEX/'Packages'
    rows=[x.split()[:2] for x in f['SHA256'].splitlines() if x.split()[2:]==['main/binary-arm64/Packages']]
    require(rows==[[sha256(p),str(p.stat().st_size)]], 'Invalid authenticated Packages index')
    require((f['Origin'],f['Suite'],f['Architectures'],f['Components'])==
            ('Debian-Spacewar','trixie-spacewar','arm64','main'),'Incorrect distribution labels')
    before,until=[email.utils.parsedate_to_datetime(f[k]).timestamp() for k in ('Date','Valid-Until')]
    now=time.time()
    require(before-10<=now<until and 0<until-before<=21*86400,'Frozen baseline/index expired')
    return [email.parser.BytesParser().parsebytes(x+b'\n') for x in p.read_bytes().split(b'\n\n') if x.strip()]


def copy_proof(tree, dest):
    d=tree/archive.DIST
    shutil.copyfile(d/'InRelease',dest/'InRelease')
    shutil.copyfile(d/archive.INDEX/'Packages',dest/'Packages')


def prepare():
    require(os.geteuid()!=0 and os.environ.get('GITHUB_ACTIONS')=='true' and
            os.environ.get('GITHUB_REF')!='refs/heads/main' and
            'APT_SIGNING_SUBKEY_B64' not in os.environ and
            'APT_PRIMARY_FINGERPRINT' not in os.environ and
            'GNUPGHOME' not in os.environ,'Disposable isolated host only')
    p=pins()
    require(json.loads(Path('qa-build-lock.json').read_text())==p,'Source/artifact lock changed')
    src=Path('input-rc')
    debs=Path('fixture/debs')
    proof=Path('fixture/proofs')
    expected=publish.current_files()
    require(len(expected)==13,'Expected all 13 full-profile packages')
    publish.validate_input(src,expected)
    for f in sorted(expected):
        shutil.copyfile(src/f,debs/f)
    vals={archive.inspect(x)[:2]:x for x in debs.glob('*.deb')}
    require(len(vals)==13,'Duplicate or missing package metadata')
    images=[name.removeprefix('linux-image-spacewar-') for name,_ in vals
            if name.startswith('linux-image-spacewar-')]
    require(len(images)==1 and re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+-spacewar'+str(p['build']),images[0]),
            'Unexpected compiled ABI')
    abi=images[0]
    for prefix in ('linux-image-spacewar','linux-dtb-spacewar','spacewar-initramfs','spacewar-boot'):
        require(sum(n==f'{prefix}-{abi}' for n,_ in vals)==1,'Incomplete ABI-bound package set')
    (Path('fixture')/'new-abi').write_text(abi+'\n')
    print(f'SPACEWAR_COMBINED_QA_ALL13_VERIFIED new_abi={abi}',flush=True)
    with tempfile.TemporaryDirectory(prefix='sw-combined-test-signing-') as name:
        tmp=Path(name)
        old=tmp/'trusted-previous'
        site=tmp/'signed-by-disposable-test-key'
        home=tmp/'gnupg'
        home.mkdir(mode=0o700)
        try:
            public=Path('packaging/apt/archive-key.asc')
            require(sha256(public)==PRIMARY_SHA256,'Unexpected official public key bytes')
            gpgrun(home,'--import',str(public))
            os.environ['GNUPGHOME']=str(home)
            try:
                previous=publish.load_state(Path('cache/signed-10'),old,PRIMARY,OLD_SIGN_RUN)
            finally:
                del os.environ['GNUPGHOME']
            old_records=verify_index(old)
            require(len(previous['kept'][0])==13 and
                    any(r['Package']==f'spacewar-boot-{BASE_ABI}' for r in old_records),
                    'Missing old exact boot identity')
            copy_proof(old,proof)
            workstation=old/archive.POOL/BASE_WORKSTATION
            require(sha256(workstation)==BASE_WORKSTATION_SHA256,'Baseline workstation changed')
            shutil.copyfile(workstation,Path('fixture/old')/BASE_WORKSTATION)
            # A separate empty keyring: there is no production private key to import or even read.
            throwaway=tmp/'disposable-gnupg'
            throwaway.mkdir(mode=0o700)
            gpgrun(throwaway,'--pinentry-mode','loopback','--passphrase','','--quick-generate-key',
                   'Spacewar Combined QA only <spacewar-qa@example.invalid>','ed25519','sign','1d')
            fp=test_fingerprint(throwaway)
            os.environ['GNUPGHOME']=str(throwaway)
            try:
                created=archive.build(debs,site,fp,p['build'],old)
            finally:
                del os.environ['GNUPGHOME']
            require(created['kept']==[sorted(expected),previous['kept'][0]] and
                    set(created['history'].keys())==set(previous['history'].keys())|expected,
                    'Lost previous release or package history')
            records=verify_index(site)
            by_name={(r['Package'],r['Version']):r for r in records}
            require(len(by_name)==len(records)==26,'Index did not retain exactly both full profiles')
            for (pkg,version),deb in vals.items():
                r=by_name[pkg,version]
                require(r['SHA256']==sha256(deb),'Signed index does not match candidate package')
            managers=[r for r in records if r['Package']=='spacewar-boot-manager' and
                      r['SHA256'] in {sha256(x) for k,x in vals.items() if k[0]=='spacewar-boot-manager'}]
            require(len(managers)==1,'No signed QA manager')
            for field in ('X-Spacewar-Repair10-SHA256','X-Spacewar-Boot-Manager-SHA256'):
                require(re.fullmatch('[0-9a-f]{64}',managers[0][field] or ''),
                        'A reviewed adoption manager required in signed QA fixture')
            dst=proof/'test'
            dst.mkdir(mode=0o700)
            copy_proof(site,dst)
            (dst/'fingerprint').write_text(fp+'\n')
            with (dst/'archive.asc').open('xb') as target:
                target.write(gpgrun(throwaway,'--armor','--export',fp))
            # Noble's sqv 1.1 cannot emit the verified cleartext. Independently
            # use only the QA public key with host gpgv; the Debian guest still
            # exercises its installed sqv and the real Spacewar APT guard.
            qa_public=tmp/'qa-public.gpg'
            qa_public.write_bytes(gpgrun(throwaway,'--export',fp))
            signed_output=tmp/'verified-QA-Release'
            status=subprocess.check_output(['gpgv','--keyring',str(qa_public),'--status-fd','1',
                                            '--output',str(signed_output),str(dst/'InRelease')],
                                           stderr=subprocess.PIPE,timeout=45).decode().splitlines()
            vals=[row.split() for row in status if row.startswith('[GNUPG:] VALIDSIG ')]
            require(len(vals)==1 and fp in (vals[0][2],vals[0][-1])
                    and signed_output.read_bytes()==(site/archive.DIST/'Release').read_bytes(),
                    'Independent host signature verifier declined disposable proof')
            print('SPACEWAR_COMBINED_QA_SIGNED_WITH_DISPOSABLE_KEY_ONLY both=13+13')
        finally:
            for ring in (tmp/'disposable-gnupg',home):
                if ring.is_dir():
                    subprocess.run(['gpgconf','--kill','all'],env={**os.environ,'GNUPGHOME':str(ring)},
                                   capture_output=True,check=False,timeout=15)


if __name__=='__main__':
    prepare()

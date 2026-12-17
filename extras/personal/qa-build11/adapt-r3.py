#!/usr/bin/env python3
"""QA-only derivation of the exact prior R2/R3 legacy test, with #11 input pins."""
import hashlib
from pathlib import Path
import subprocess as sp
r3commit='bc69c0a34548b2d75667ae825c9890bd034803ac'
prefix='extras/personal/qa-r3/'
old={
    'ebfa6a816371ccd25c5ea8c31680ccd92701d6ae29b22c779359e465bdd0328e':
        '99e252b2a247cf1663aa358fbb36435a5a1745d12a4dbdb29d5f8e7f1ed87966',
    '6296dcf65266da4c92c515d1e76cf4890355554b7febca6427a286cf8558225a':
        '1ad0c609ed4548949c4a4725c1dab786bed94beaabd8db90012a041e8a4a4765',
    '24f3df73503c81d7b5f3cc697811f663a3653e2c4ebcb50494ca87bedf6f82f3':
        '8239071aa7211cec6e55cdeeb10756672008ccb0aea441f0aed1a7b673fb968e',
    '36afe6ac251c63561066d7a2ae1b38fe3d273a94':'6054a55439ed182f0af98ed02131a46fed5b93e0',
    '49972059687':'50016600421',
    '49975607627':'50020025288',
    '1034859279':'1038526455',
    'PREPARED-10-':'PREPARED-11-',
    'SPACEWAR_10_':'SPACEWAR_11_',
    'spacewar-10':'spacewar-11',
    'prepare-10':'prepare-11',
    'check-pages-10':'check-pages-11',
    '№10':'№11',
    'extras/personal/qa-r3':'extras/personal/qa-build11/fixture',
}
root=Path(__file__).parent/'fixture';root.mkdir(mode=0o700)
sha=lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
for p in ('r2/check-pages.py','r2/prepare-10.sh','r2/prepare-personal-fixed.py','r2/prepare-private-fixed.py',
          'r3/check-pages.py','r3/prepare-10.sh','r3/prepare-personal-fixed.py','r3/prepare-private-fixed.py','pty.py','run.sh'):
    path=root/p.replace('prepare-10.sh','prepare-11.sh')
    path.parent.mkdir(exist_ok=True)
    s=sp.check_output(['git','show',r3commit+':'+prefix+p],text=True)
    # The input profile and the installed ABI change, not the preparation protocol.
    if 'fixed.py' not in p:
        for a,b in old.items():
            s=s.replace(a,b)
    if p=='run.sh':
        s=s.replace('1220a4e4c2834b946e9c661566f5858b125481863824616b84f35ce346c80ca2',
                    sha(root/'r3/prepare-11.sh'))
        s=s.replace('3dce8552ae5307ab26898aa2824106a54bf65ccb83a35aff415d22ec109ebd21',
                    sha(root/'r3/check-pages.py'))
    path.write_text(s)
    path.chmod(0o700)
assert (root/'r3/prepare-private-fixed.py').read_bytes()==Path('hw/prepare-private.py').read_bytes()
assert (root/'r3/prepare-personal-fixed.py').read_bytes()==Path('extras/personal/prepare.py').read_bytes()
print('SPACEWAR11_APPLIED_PROVEN_R3_CORE',sha(root/'r3/prepare-private-fixed.py'),flush=True)

#!/usr/bin/env python3
"""Read-only fetch for exact existing #10 full image; no content write privileges."""
import os
from pathlib import Path
import runpy

REPO='stanislavdev987/debian-spacewar'
BRANCH='refs/heads/qa/official-11-apt-offline'
FROZEN_RUN=49972059687
FROZEN_COMMIT='36afe6ac251c63561066d7a2ae1b38fe3d273a94'
FROZEN_ARTIFACT=(17080651067,'ebfa6a816371ccd25c5ea8c31680ccd92701d6ae29b22c779359e465bdd0328e')
FROZEN_IMG='bc316bbf4c83961208142093346947ff2e853daf0ec1a1fffda6fbdb3b61c510'

def must(ok,msg):
    if not ok: raise ValueError(msg)

must(os.geteuid()!=0 and os.environ.get('GITHUB_ACTIONS')=='true' and
     os.environ.get('GITHUB_REPOSITORY')==REPO and os.environ.get('GITHUB_REPOSITORY_ID')=='1499586202' and
     os.environ.get('GITHUB_REF')==BRANCH and 'APT_SIGNING_SUBKEY_B64' not in os.environ,
     'QA branch and reader token only')
os.umask(0o077)
a=runpy.run_path('packaging/apt/automation.py')
q=f'actions/runs/{FROZEN_RUN}'
r=a['validate'](a['api'](q),a['api'](q+'/artifacts?per_page=100'),FROZEN_RUN,FROZEN_COMMIT,True)
must(r['image']==FROZEN_ARTIFACT,'expected original #10 image changed')
a['download']('image',Path('input-image'),FROZEN_ARTIFACT)
must((Path('input-image')/'SHA256SUMS.raw').read_text().split()==[FROZEN_IMG,'rootfs.img'],
     'frozen rootfs digest drift')
print('SPACEWAR11_BASE10_FROZEN_ARTIFACT_OK')

#!/usr/bin/env python3
"""Pinned public original and candidate artifacts. Never grants signing permission."""
import os
from pathlib import Path
import runpy
a=runpy.run_path('packaging/apt/automation.py')
api=a['api']
old=49972059687
head='36afe6ac251c63561066d7a2ae1b38fe3d273a94'
key=f'actions/runs/{old}'
p=a['validate'](api(key),api(key+'/artifacts?per_page=100'),old,head,True)
assert p['image']==(17080651067,'ebfa6a816371ccd25c5ea8c31680ccd92701d6ae29b22c779359e465bdd0328e')
signed=api('releases/tags/apt-49975607627')
assert not signed['draft'] and signed['target_commitish']==head
a['download']('image',Path('input-image'),p['image'])
rc=49995545312
sha='02d1e35c196850f2e4b055775d1320aa5120e791'
aid=17089854312
digest='c839986dcd040520caa7d62cbe124340c6c4bac82de9b6fcb920e2232e116cfa'
q=f'actions/runs/{rc}'
r=api(q)
assert (r['status'],r['conclusion'],r['event'],r['head_sha'],r['head_branch'],
        r['id'],r['workflow_id'],r['path'],r['repository']['id'],r['head_repository']['id'])==(
        'completed','success','push',sha,'repair/next-signed-review',rc,457556418,
        '.github/workflows/qa-integrated-repair.yml',1499586202,1499586202)
artifacts=api(q+'/artifacts?per_page=100')
matches=[x for x in artifacts['artifacts'] if x['id']==aid]
assert artifacts['total_count']==len(artifacts['artifacts']) and len(matches)==1
m,=matches
assert (m['name'],m['size_in_bytes'],m['digest'],m['expired'])==(
    'spacewar-apt-1',397449124,'sha256:'+digest,False)
assert all((m['workflow_run']['id']==rc,m['workflow_run']['head_sha']==sha,
            m['workflow_run']['head_branch']==r['head_branch'],
            m['workflow_run']['repository_id']==1499586202,m['workflow_run']['head_repository_id']==1499586202))
try:
    a['validate'](r,artifacts,rc,sha,True)
except ValueError as e:
    assert str(e)=='untrusted or stale build'
else:
    raise AssertionError('Official main-only gate admitted an unsigned QA run')
print('SPACEWAR_RC_PRODUCTION_GATE_REFUSED expected branch-main mismatch',flush=True)
a['download']('debs',Path('input-rc'),(aid,digest))
assert os.environ['SPACEWAR_BUILD_ID']==str(rc)

#!/usr/bin/env python3
"""Explicit read-only retrieval of historical CI inputs for ARM64 QA."""
import os
from pathlib import Path
import runpy
import sys

PY=os.environ
bases={
  '9':(49969965503,'e184ff1af2f385f392f188d4ed466dd85497a4a2',17078017787,
       '4e94f3fc2c002bfc00afcb8f453e61e2915ac52b98800c73f105c548eb8cbfce'),
  '11':(50016600421,'6054a55439ed182f0af98ed02131a46fed5b93e0',17099134330,
       '99e252b2a247cf1663aa358fbb36435a5a1745d12a4dbdb29d5f8e7f1ed87966'),
}
assert PY['GITHUB_REPOSITORY']=='stanislavdev987/debian-spacewar' and PY['GITHUB_REPOSITORY_ID']=='1499586202'
assert PY['GITHUB_REF']=='refs/heads/qa/abl-commit-native-12' and PY['GITHUB_ACTIONS']=='true'
assert 'APT_SIGNING_SUBKEY_B64' not in PY
run,source,artifact,sha=bases[sys.argv[1]]
a=runpy.run_path('packaging/apt/automation.py')
pid=f'actions/runs/{run}'
approved=a['validate'](a['api'](pid),a['api'](pid+'/artifacts?per_page=100'),run,source,True)
assert approved['image']==(artifact,sha)
a['download']('image',Path('input-image'),(artifact,sha))
print('SPACEWAR_CUMULATIVE_FROZEN_PUBLIC_OLD_INPUT_OK',run,source,artifact)

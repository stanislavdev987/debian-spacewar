#!/usr/bin/env python3
"""Read-only pinned official #11 input. Test branch only."""
import os
from pathlib import Path
import re
import runpy
REPO="stanislavdev987/debian-spacewar"
REF="refs/heads/qa/official-12-apt-offline"
RUN=50016600421
COMMIT="6054a55439ed182f0af98ed02131a46fed5b93e0"
ZIP=(17099134330,"99e252b2a247cf1663aa358fbb36435a5a1745d12a4dbdb29d5f8e7f1ed87966")
def need(ok,why):
    if not ok: raise ValueError(why)
need(os.geteuid()!=0 and os.environ.get("GITHUB_ACTIONS")=="true" and
     os.environ.get("GITHUB_REPOSITORY")==REPO and os.environ.get("GITHUB_REPOSITORY_ID")=="1499586202" and
     os.environ.get("GITHUB_REF")==REF and "APT_SIGNING_SUBKEY_B64" not in os.environ,"Wrong scoped QA host")
os.umask(0o077)
api=runpy.run_path("packaging/apt/automation.py")
q=f'actions/runs/{RUN}'
receipt=api["validate"](api["api"](q),api["api"](q+"/artifacts?per_page=100"),RUN,COMMIT,True)
need(receipt["image"]==ZIP,"Wrong immutable #11 artifact")
d=Path("input-image")
api["download"]("image",d,ZIP)
source=(d/"SOURCE.txt").read_text().splitlines()
need(COMMIT in source and "Профиль: full" in source,"Not exact #11 signed source")
need(re.fullmatch('[0-9a-f]{64}  rootfs\\.img\\n',(d/"SHA256SUMS.raw").read_text()),"Invalid frozen rootfs lock")
print("SPACEWAR12_BASE11_FROZEN_ARTIFACT_OK")

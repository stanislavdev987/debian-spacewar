#!/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail
[[ "$GITHUB_REPOSITORY" == stanislavdev987/debian-spacewar ]]
gh api --paginate 'repos/{owner}/{repo}/releases?per_page=100' \
  --jq '.[] | select(.draft == false) | .tag_name' > "$RUNNER_TEMP/releases"
n=$(python3 - "$RUNNER_TEMP/releases" <<'PY'
from pathlib import Path
import sys, re
tags=Path(sys.argv[1]).read_text().splitlines()
print(max([0]+[int(t[4:]) for t in tags if re.fullmatch(r'apt-[1-9][0-9]*',t)]))
PY
)
[[ "$n" -lt "$GITHUB_RUN_ID" ]]
if [[ $n == 0 ]]; then
    [[ "$OPERATION" == publish ]]
    [[ $GITHUB_EVENT_NAME == workflow_run || $BOOTSTRAP == true ]]
    python3 -IB packaging/apt/automation.py bootstrap
else
    [[ $BOOTSTRAP != true ]] || { echo 'History exists: cannot bootstrap'; exit 1; }
    gh release download "apt-$n" --repo "$GITHUB_REPOSITORY" -p apt-state.tar -p apt-state.tar.asc -D last
fi
printf 'previous=%s\n' "$n" >> "$GITHUB_OUTPUT"

#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Trusted main only. No shell evaluation of event data; no signing key in this process."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

REPO = "stanislavdev987/debian-spacewar"
REPO_ID = 1499586202
BUILD_ID = 456885658
SIGN_ID = 457326343
FPR = "E0AB4F64B60CFA4B852043FB3F385C19F7ECAB9A"
# One-time authorization is valid only on the single-parent successor of the
# last approved pre-publication main. Losing history cannot start a new chain.
BOOTSTRAP_PARENT = "90a3310ff2a6501a209b2e4c1bcd8de391aa9824"
ROOT = Path(__file__).resolve().parents[2]


def check(ok, error):
    if not ok:
        raise ValueError(error)


def api(path):
    return json.loads(subprocess.check_output(["gh", "api", f"repos/{REPO}/{path}"]))


def number(value):
    check(re.fullmatch(r"[1-9][0-9]{0,18}", str(value)), "invalid ID")
    return int(value)


def main_guard():
    sha = os.environ["GITHUB_SHA"]
    check(re.fullmatch("[0-9a-f]{40}", sha) and
          os.environ["GITHUB_REPOSITORY"] == REPO and
          number(os.environ["GITHUB_REPOSITORY_ID"]) == REPO_ID and
          os.environ["GITHUB_REF"] == "refs/heads/main" and
          os.environ["GITHUB_WORKFLOW_REF"] == f"{REPO}/.github/workflows/apt.yml@refs/heads/main"
          and (ROOT / "packaging/apt/archive-key.fingerprint").read_text().strip() == FPR,
          "unexpected signing context")
    check(api("git/ref/heads/main")["object"]["sha"] == sha, "superseded main")
    run = api("actions/runs/" + str(number(os.environ["GITHUB_RUN_ID"])))
    check(run["workflow_id"] == SIGN_ID and run["head_sha"] == sha and
          run["head_branch"] == "main" and run["event"] == os.environ["GITHUB_EVENT_NAME"]
          and run["event"] in ("schedule", "workflow_dispatch", "workflow_run"),
          "unexpected publishing run")
    return sha


def bootstrap(sha):
    # Auto-bootstrap is not a permanent empty-history fallback. Both the
    # approved initial commit parent and an untouched tag namespace are needed.
    commit = api(f"git/commits/{sha}")
    check([x["sha"] for x in commit["parents"]] == [BOOTSTRAP_PARENT], "no bootstrap approval")
    check(api("git/matching-refs/tags/apt-") == [], "APT tags already exist")


def validate(run, artifacts, build, sha, automatic):
    check(run["id"] == build and run["workflow_id"] == BUILD_ID and
          run["path"] == ".github/workflows/spacewar.yml" and
          run["head_sha"] == sha and run["head_branch"] == "main" and
          (run["event"] == "push" or (not automatic and run["event"] == "workflow_dispatch"))
          and run["status"] == "completed" and run["conclusion"] == "success"
          and all(run[k]["id"] == REPO_ID and run[k]["full_name"] == REPO
                  for k in ("head_repository", "repository")), "untrusted or stale build")
    n = number(run["run_number"])
    check(artifacts["total_count"] == len(artifacts["artifacts"]), "incomplete artifact list")
    result = {}
    for kind, name in (("debs", f"spacewar-apt-{n}"), ("image", f"spacewar-{n}")):
        matches = [a for a in artifacts["artifacts"] if a["name"] == name]
        check(len(matches) == 1, "full profile artifact missing/ambiguous")
        a, = matches
        w = a["workflow_run"]
        check(w["id"] == build and w["head_sha"] == sha and w["head_branch"] == "main"
              and w["repository_id"] == w["head_repository_id"] == REPO_ID
              and a["expired"] is False and re.fullmatch("sha256:[0-9a-f]{64}", a["digest"])
              and 0 < number(a["size_in_bytes"]) < 4 * 1024**3, "invalid or expired artifact")
        result[kind] = (number(a["id"]), a["digest"][7:])
    check(result["image"][0] != result["debs"][0], "artifact ID collision")
    return result


def unpack(archive, dest, kind):
    dest.mkdir()
    with zipfile.ZipFile(archive) as z:
        check(0 < len(z.infolist()) < 128 and
              sum(f.file_size for f in z.infolist()) <= 5 * 1024**3, "ZIP budget")
        seen = set()
        for f in z.infolist():
            check(f.filename not in seen and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+~-]*", f.filename)
                  and stat.S_IFMT(f.external_attr >> 16) in (0, stat.S_IFREG),
                  "non-flat, duplicate or unsafe entry")
            seen.add(f.filename)
            if kind == "image" and not re.fullmatch(
                    r"rootfs\.img\.zst\.[0-9]{2}|SHA256SUMS(?:\.raw)?|SOURCE\.txt", f.filename):
                continue
            with z.open(f) as src, (dest / f.filename).open("xb") as out:
                shutil.copyfileobj(src, out, length=1024**2)


def resolve(sha):
    build = number(os.environ["BUILD_RUN"])
    event = os.environ["GITHUB_EVENT_NAME"]
    automatic = event == "workflow_run"
    check(automatic or event == "workflow_dispatch", "unexpected trigger")
    if automatic:
        check(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
              ["workflow_run"]["id"] == build, "wrong upstream ID")
    path = f"actions/runs/{build}"
    return validate(api(path), api(path + "/artifacts?per_page=100"), build, sha, automatic)


def download(kind, dest, identity):
    aid, expected = identity
    with tempfile.TemporaryDirectory() as t:
        path = Path(t) / "input.zip"
        with path.open("xb") as out:
            subprocess.run(["gh", "api", f"repos/{REPO}/actions/artifacts/{aid}/zip"],
                           stdout=out, check=True)
        with path.open("rb") as stream:
            check(hashlib.file_digest(stream, "sha256").hexdigest() == expected, "ZIP digest mismatch")
        unpack(path, dest, kind)
        print(f"SPACEWAR_VERIFIED {kind} id={aid} sha256={expected}")


if __name__ == "__main__":
    action, = sys.argv[1:]
    head = main_guard()
    if action == "bootstrap":
        bootstrap(head)
    elif action == "source":
        ids = resolve(head)
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            for k, (i, d) in ids.items():
                print(f"{k}={i}:{d}", file=out)
    elif action in ("debs", "image"):
        identity = resolve(head)[action]
        check(os.environ["EXPECTED"] == "%s:%s" % identity, "artifact replaced")
        download(action, Path("input-" + action), identity)
    else:
        check(action == "guard", "unsupported action")

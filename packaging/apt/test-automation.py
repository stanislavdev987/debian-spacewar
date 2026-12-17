# SPDX-License-Identifier: MIT
import copy
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
import automation as a

SHA = "5" * 40
owner = dict(id=a.REPO_ID, full_name=a.REPO)
run = dict(id=45, run_number=4, repository=owner, head_repository=owner, workflow_id=a.BUILD_ID,
           path=".github/workflows/spacewar.yml", head_sha=SHA, head_branch="main", event="push",
           status="completed", conclusion="success")
linked = dict(id=45, head_sha=SHA, head_branch="main", repository_id=a.REPO_ID, head_repository_id=a.REPO_ID)
art = dict(total_count=2, artifacts=[dict(id=i, name=n, workflow_run=linked.copy(), expired=False,
           size_in_bytes=31, digest="sha256:" + "0"*64) for i, n in enumerate(["spacewar-apt-4", "spacewar-4"], 1)])


class Auto(unittest.TestCase):
    def test_build(self):
        self.assertEqual(a.validate(run, art, 45, SHA, True)["debs"][0], 1)
        manual = dict(run, event="workflow_dispatch")
        a.validate(manual, art, 45, SHA, False)
        for k, v in dict(event="pull_request", head_repository=dict(owner, id=1), repository=dict(owner, id=5),
                         workflow_id=99, path="spoof", head_sha="old", head_branch="dev",
                         conclusion="failure", status="in_progress", id=33, run_number="8;x").items():
            with self.subTest(k=k), self.assertRaises(ValueError):
                a.validate(dict(run, **{k:v}), art, 45, SHA, True)
        with self.assertRaises(ValueError):
            a.validate(manual, art, 45, SHA, True)

    def test_guard(self):
        env = dict(GITHUB_REPOSITORY_ID=str(a.REPO_ID), GITHUB_SHA=SHA, GITHUB_REF="refs/heads/main",
                   GITHUB_WORKFLOW_REF=f"{a.REPO}/.github/workflows/apt.yml@refs/heads/main",
                   GITHUB_RUN_ID="7", GITHUB_EVENT_NAME="workflow_run", GITHUB_REPOSITORY=a.REPO)
        ref = {"object":{"sha":SHA}}
        task = dict(workflow_id=a.SIGN_ID, head_sha=SHA, head_branch="main", event="workflow_run")
        with patch.dict(a.os.environ, env):
            with patch.object(a, "api", side_effect=[ref,task]):
                self.assertEqual(a.main_guard(), SHA)
            for response in [[{"object":{"sha":"old"}}], [ref, dict(task, workflow_id=99)],
                             [ref, dict(task, event="pull_request")]]:
                with patch.object(a, "api", side_effect=response), self.assertRaises(ValueError):
                    a.main_guard()
            for field in ("GITHUB_WORKFLOW_REF", "GITHUB_REPOSITORY", "GITHUB_REF", "GITHUB_REPOSITORY_ID"):
                with patch.dict(a.os.environ, {field:"different"}), self.assertRaises(ValueError):
                    a.main_guard()

    def test_artifacts(self):
        for k, v in dict(name="no-input", id=-1, size_in_bytes=0, expired=True, digest="bad",
                         workflow_run=dict(linked, head_sha="old")).items():
            variant = copy.deepcopy(art)
            variant["artifacts"][0][k] = v
            with self.subTest(k=k), self.assertRaises(ValueError):
                a.validate(run, variant, 45, SHA, True)
        for v in [art["artifacts"][:1], art["artifacts"]+[art["artifacts"][0]]]:
            with self.assertRaises(ValueError):
                a.validate(run, dict(total_count=len(v), artifacts=v), 45, SHA, True)

    def test_archive(self):
        for filename in ("../a", "/bad", ".hidden", "a/b", "a;b", "sym"):
            with tempfile.TemporaryDirectory() as t:
                z = io.BytesIO()
                with zipfile.ZipFile(z, "w") as out:
                    f = zipfile.ZipInfo(filename)
                    if filename == "sym":
                        f.external_attr = 0o120777 << 16
                    out.writestr(f, b"x")
                with self.subTest(n=filename), self.assertRaises(ValueError):
                    a.unpack(z, Path(t)/"out", "debs")

    def test_bootstrap(self):
        correct = {"parents":[{"sha":a.BOOTSTRAP_PARENT}]}
        with patch.object(a, "api", side_effect=[correct, []]):
            a.bootstrap(SHA)
        for v in [[correct,[{"ref":"refs/tags/apt-34"}]], [{"parents":[{"sha":"stale"}]}],
                  [{"parents":[] }]]:
            with patch.object(a, "api", side_effect=v), self.assertRaises(ValueError):
                a.bootstrap(SHA)


if __name__ == "__main__":
    unittest.main()

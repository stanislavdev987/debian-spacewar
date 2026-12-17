#!/usr/bin/env python3
"""Collect the exact audited original and an explicitly pinned unsigned QA build."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import tempfile

REPO = 'stanislavdev987/debian-spacewar'
REPO_ID = 1499586202
BRANCH = 'qa/next-repair-combined'
WORKFLOW = '.github/workflows/qa-combined-repair-build.yml'
OLD_RUN = 49972059687
OLD_HEAD = '36afe6ac251c63561066d7a2ae1b38fe3d273a94'
OLD_ID = 17080651067
OLD_DIGEST = 'ebfa6a816371ccd25c5ea8c31680ccd92701d6ae29b22c779359e465bdd0328e'
OLD_RAW_SHA = 'bc316bbf4c83961208142093346947ff2e853daf0ec1a1fffda6fbdb3b61c510'
OLD_SIGN_RUN = 49975607627
SIGNED_ASSETS = {
    'apt-state.tar': (893977573, 69693440, 'f1dad02296e498874c13921ff239d656ac03ba7fc4418a948dbe2fc25ec890be'),
    'apt-state.tar.asc': (893977569, 659, 'c3a014861ac40dc044de31c5a77c23d2015a9492ec1a2db7484edd855d29301f'),
}


def require(value, reason):
    if not value:
        raise ValueError(reason)


def pins(env=os.environ):
    fields = {
        'build': ('ID', r'[1-9][0-9]{9,18}', int),
        'head': ('HEAD', r'[0-9a-f]{40}', str),
        'workflow': ('WORKFLOW_ID', r'[1-9][0-9]{5,18}', int),
        'artifact': ('ARTIFACT_ID', r'[1-9][0-9]{8,18}', int),
        'sha256': ('ARTIFACT_SHA256', r'[0-9a-f]{64}', str),
        'size': ('ARTIFACT_SIZE', r'[1-9][0-9]{1,9}', int),
    }
    pinned = {}
    for name, (suffix, pat, cast) in fields.items():
        value = env.get('SPACEWAR_BUILD_' + suffix, '')
        require(re.fullmatch(pat, value), 'Missing/invalid QA pin: ' + name)
        pinned[name] = cast(value)
    require(pinned['build'] > OLD_SIGN_RUN and pinned['head'] != OLD_HEAD
            and pinned['artifact'] != OLD_ID and pinned['size'] < 2 * 1024**3,
            'Not a distinct bounded QA generation')
    return pinned


def validate_qa(p, run, workflow, arts, official):
    require((run['status'], run['conclusion'], run['event'], run['head_sha'],
             run['head_branch'],run['id'],run['workflow_id'],run['path']) == (
             'completed','success','push',p['head'],BRANCH,p['build'],
             p['workflow'],WORKFLOW), 'QA run is not the approved exact success')
    require((workflow['id'],workflow['path']) == (p['workflow'],WORKFLOW), 'QA workflow identity changed')
    require(all((run[k]['id'],run[k]['full_name']) == (REPO_ID,REPO)
                for k in ('repository','head_repository')), 'QA repository boundary')
    name = 'spacewar-apt-' + str(run['run_number'])
    selected = [a for a in arts['artifacts'] if a['id'] == p['artifact'] or a['name'] == name]
    require(len(selected) == 1 and arts['total_count'] == len(arts['artifacts']),
            'Candidate artifact list changed or became ambiguous')
    item, = selected
    require((item['id'],item['name'],item['size_in_bytes'],item['digest'],item['expired'])
            == (p['artifact'],name,p['size'],'sha256:'+p['sha256'],False), 'QA artifact differs from pins')
    r = item['workflow_run']
    require((r['id'],r['head_sha'],r['head_branch'],r['repository_id'],r['head_repository_id']) ==
            (p['build'],p['head'],BRANCH,REPO_ID,REPO_ID), 'Cross-repo/cross-run artifact')
    try:
        official(run, arts, p['build'], p['head'], True)
    except ValueError as why:
        require(str(why) == 'untrusted or stale build', 'Unexpected official gate rejection')
    else:
        raise ValueError('Production gate must never admit this unsigned QA run')
    return item


def inspect_published(r):
    require(r['tag_name'] == f'apt-{OLD_SIGN_RUN}' and r['target_commitish'] == OLD_HEAD
            and r['draft'] is False and r['prerelease'] is False, 'Original signed release identity')
    for name, (aid, size, sha) in SIGNED_ASSETS.items():
        xs = [x for x in r['assets'] if x['name'] == name]
        require(len(xs) == 1 and (xs[0]['id'],xs[0]['size'],xs[0]['digest'],xs[0]['state']) ==
                (aid,size,'sha256:'+sha,'uploaded'), 'Frozen original release asset changed: '+name)


def sha256(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def exact_qa_download(unpack,p):
    with tempfile.TemporaryDirectory(prefix='sw-qa-zip-') as t:
        archive=Path(t)/'input.zip'
        with archive.open('xb') as out:
            subprocess.run(['gh','api',f'repos/{REPO}/actions/artifacts/{p["artifact"]}/zip'],
                           stdout=out,check=True,timeout=240)
        require(archive.stat().st_size == p['size'] and sha256(archive) == p['sha256'],
                'Downloaded QA archive size/digest mismatch')
        unpack(archive,Path('input-rc'),'debs')
    print(f'SPACEWAR_COMBINED_QA_ARTIFACT_VERIFIED run={p["build"]},artifact={p["artifact"]},sha={p["sha256"]}')


def main():
    require(os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_REPOSITORY')==REPO
            and os.environ.get('GITHUB_REPOSITORY_ID')==str(REPO_ID)
            and os.environ.get('GITHUB_REF','').startswith('refs/heads/')
            and os.environ.get('GITHUB_REF')!='refs/heads/main' and os.geteuid()!=0
            and 'APT_SIGNING_SUBKEY_B64' not in os.environ, 'Only an unprivileged same-repository QA runner is allowed')
    os.umask(0o077)
    a=runpy.run_path('packaging/apt/automation.py')
    p=pins()
    api=a['api']
    q=f'actions/runs/{p["build"]}'
    validate_qa(p,api(q),api(f'actions/workflows/{p["workflow"]}'),
                api(q+'/artifacts?per_page=100'),a['validate'])
    require(api(f'git/ref/heads/{BRANCH}')['object']['sha']==p['head'], 'QA build branch moved before preparation')
    inspect_published(api(f'releases/tags/apt-{OLD_SIGN_RUN}'))
    q=f'actions/runs/{OLD_RUN}'
    original=a['validate'](api(q),api(q+'/artifacts?per_page=100'),OLD_RUN,OLD_HEAD,True)
    require(original['image']==(OLD_ID,OLD_DIGEST), 'Exact #10 image changed')
    print('SPACEWAR_COMBINED_QA_PRODUCTION_GATE_REFUSED',flush=True)
    a['download']('image',Path('input-image'),original['image'])
    exact_qa_download(a['unpack'],p)
    require((Path('input-image')/'SHA256SUMS.raw').read_text().split()==[OLD_RAW_SHA,'rootfs.img'],
            'Historical raw image manifest drift')
    Path('qa-build-lock.json').write_text(json.dumps(p,sort_keys=True)+'\n')


if __name__=='__main__':
    main()

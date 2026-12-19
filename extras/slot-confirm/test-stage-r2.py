#!/usr/bin/env python3
"""Offline: run the packed tool with synthetic USB and files, never a real phone."""
import hashlib, json, runpy, sys, tempfile
from pathlib import Path
from unittest.mock import Mock, patch

stage=runpy.run_path(str(Path(__file__).with_name('stage-r2.py')))
with tempfile.TemporaryDirectory() as t:
    home=Path(t);app=home/'test.pyz';image=home/'r2.img';image.write_bytes(bytes(14913536))
    stage['build'](app,'a'*64);sys.path.insert(0,str(app))
    import host, receipt
    receipt.R2=hashlib.sha256(image.read_bytes()).hexdigest()
    sums={k+'_'+s:'a'*64 for k in ('boot','vendor_boot','dtbo') for s in 'ab'}
    receipt.backup_hashes=lambda _:sums
    folder=home/'np1-r2';folder.mkdir();attempt=folder/'boot-a.attempt'
    record=dict(scope='backup-only',images=sums,abl_cmdline_ok=False,baseline_b='b'*64,candidate_sha256=receipt.R2)
    (folder/'rollback.json').write_text(json.dumps(record))
    def run(case,expected):
        ops=[]; scans=0
        def call(*cmd,**kw):
            nonlocal scans
            if cmd==('fastboot','devices'):return host.Reply(0,b'ABC fastboot\n',b'')
            assert cmd[:3]==('fastboot','-s','ABC')
            if cmd[3]=='getvar':
                k=cmd[4]
                if k=='product':scans+=1
                v={'product':'spacewar','slot-count':'2','is-userspace':'no','unlocked':'yes',
                   'current-slot':'a' if case=='switch' and scans>=2 else 'b',
                   'snapshot-update-status':'merging' if case=='ota' else 'none','slot-retry-count:a':'6'}.get(k,'unknown')
                if k.startswith(('has-slot:','slot-successful:')):v='yes'
                if k.startswith('slot-unbootable:'):v='no'
                if k.startswith('partition-size:'):v=hex((24 if 'dtbo' in k else 96)<<20)
                return host.Reply(0,b'',f'{k}: {v}'.encode())
            assert cmd[3:5]==('flash','boot_a') and Path(cmd[5]).read_bytes()==bytes(14913536)
            ops.append(cmd[3:5]);msg=b"Writing 'boot_a' OKAY [ 0.331s]"
            return host.Reply(0,b'',msg+(b'\nFAILED' if case=='failed' else b''))
        tools=Mock();tools.call.side_effect=call
        with patch.object(sys.stdin,'isatty',return_value=True),patch('builtins.input',return_value='FLASH A'):
            try:stage['stage'](tools,home,image,case!='dry')
            except (ValueError,host.HostError,FileExistsError):assert case not in ('ok','dry'),case
            else:assert case in ('ok','dry'),case
        assert len(ops)==expected,case
    for case in ('dry','ota','switch'):run(case,0)
    with image.open('r+b') as f:f.write(b'x')
    run('changed',0)
    with image.open('r+b') as f:f.write(b'\0')
    run('failed',1);run('repeat',0);attempt.unlink();run('ok',1)
    print('7 simulated cases OK')

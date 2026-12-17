#!/usr/bin/env python3
import os, subprocess, sys, tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from runtime_layout import verify_shared_swap
assert os.geteuid()==0 and os.environ.get('SPACEWAR_DISPOSABLE_NAMESPACE')=='yes'
with tempfile.TemporaryDirectory() as t:
    p=Path(t)
    data=p/'.spacewar.swap'
    with data.open('xb') as f:f.truncate(2<<20)
    data.chmod(0o600)
    subprocess.run(['/usr/sbin/mkswap','--pagesize','4096',data],check=True,
                   stdout=subprocess.DEVNULL)
    root=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY)
    try:
        dev,ino,sz=verify_shared_swap(root,2,4096)
        assert ino==data.stat().st_ino and sz==2<<20
        with data.open('r+b') as f:f.seek(1028);f.write(b'\0'*4)
        try:verify_shared_swap(root,2,4096)
        except ValueError:pass
        else:raise AssertionError('invalid swap header accepted')
    finally:os.close(root)
print('SPACEWAR_RUNTIME_NESTED_SHARED_SWAP_READONLY_REUSE_CHECK_OK')

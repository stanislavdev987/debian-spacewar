#!/usr/bin/env python3
import os,runpy,shutil,tempfile
from pathlib import Path
s=runpy.run_path(str(Path(__file__).with_name('baseline.py')))
cat=Path(os.environ['SPACEWAR_FROZEN_LINEAGE'])
profiles=s['catalog']()
assert len({p['boot_sha256'] for p in profiles})==4
with tempfile.TemporaryDirectory(prefix='sw-profiles-test-') as t:
    d=Path(t);orig=d/'original';media=d/'regular-only'
    (orig/'etc').mkdir(parents=True)
    (orig/'etc/spacewar-release').write_bytes(b'SPACEDEB13\n')
    (orig/'etc/local-change').write_bytes(b'user state NOT exact immutable image')
    assert not (orig/'opt').exists()
    for p in profiles:
        base=orig/'usr/lib/spacewar/boot'/p['abi'];base.mkdir(parents=True,exist_ok=True)
        signed=cat/p['signed_tag']/'payload/usr/lib/spacewar/boot'/p['abi']
        for n in ('boot.img','manifest.json'):shutil.copyfile(signed/n,base/n)
        with media.open('w+b') as f:
            f.write((signed/'boot.img').read_bytes());f.truncate(s['B_SIZE']);f.flush()
            r=s['identify_boot'](f.fileno())
            assert r==p
            of=os.open(orig,os.O_RDONLY|os.O_DIRECTORY)
            try:
                try:s['check_root'](of,p)
                except s['Refused'] as e:assert 'readonly' in str(e)
                else:raise AssertionError('non-RO source accepted')
                info=s['check_root'](of,p,require_readonly=False) # unit-test fixture only
                assert info['update_needed']==(p['number']!=12)
                assert (orig/'etc/local-change').read_bytes().startswith(b'user state')
            finally:os.close(of)
            f.seek(-1,os.SEEK_END);f.write(b'\x01');f.flush()
            try:s['identify_boot'](f.fileno())
            except s['Refused']:pass
            else:raise AssertionError('dirty tail accepted')
            f.seek(-1,os.SEEK_END);f.write(b'\0');f.seek(777);f.write(b'unknown B despite same size');f.flush()
            try:s['identify_boot'](f.fileno())
            except s['Refused']:pass
            else:raise AssertionError('unknown baseline accepted')
print('SPACEWAR_CUMULATIVE_FOUR_REAL_SIGNED_BASES_OK_UNKNOWN_DIRTY_AND_ALREADY_CURRENT_REFUSED_WRITE')

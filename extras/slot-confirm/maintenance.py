# SPDX-License-Identifier: MIT
"""Run a single privileged R3 audit and retire verified one-shot installers."""
import base64, hashlib, json, os, sys, tempfile, zipfile, zlib
from pathlib import Path

home=Path(__file__).resolve().parent
app=home/'np1-r3-maintain.pyz'
os.umask(0o077)
if hashlib.sha256(app.read_bytes()).hexdigest()!='@KIT_SHA@':sys.exit('Unexpected maintenance kit')
sys.path.insert(0,str(app))
import receipt
with zipfile.ZipFile(app) as z:source=z.read('trial')
remote=br'''
try:
    must(read_regular(ROOT/'tag').decode()==tag and read_regular(ROOT/'baseline').decode()==pin,'different trial')
    confirmation_result()
    state,_=trial_plan(pin)
    must(not state['targets'],'unconfirmed trial')
    ds,w=inventory((*MATCHED,'vendor_boot'))
    report={'verified':True,'flags':{n:hex(ds[d].attrs(n)) for n,d in w.items()}}
    g=ds[w['boot_a']]
    report['last_lba']=g.last
    report['last_partition_end']=max(g.boundary(n)[1] for n in g.names)
    report['last_parti']=('last_parti'.encode('utf-16le') in g.arr)
    report['rotation']=os.path.lexists(ROOT/'enable-ab')
    logs=run(['/usr/bin/journalctl','-k','-b','-p','warning','-o','cat','--no-pager']).lower()
    report['kernel_warnings']={k:logs.count(k) for k in ('ext4-fs','aborting journal','i/o error','ufs','thermal','adreno','gpu','ucsi','battmgr')}
    report['archive']=retire_trials()
    print('NP1='+json.dumps(report))
except (Refused,OSError,ValueError,subprocess.SubprocessError) as e:
    sys.exit('STOP: '+str(e))
'''
def main():
    backup,=home.glob('np1-backup.*/boot')
    pin,_=receipt.saved(home,backup)
    tag=(home/'np1-r3/pending.id').read_text('ascii')
    receipt.require((home/'np1-r3/trial.attempt').is_file() and receipt.re.fullmatch('[a-f0-9]{32}',tag),'missing trial')
    data=source+f'\npin,tag={pin!r},{tag!r}\n'.encode()+remote
    compile(data,'audit','exec')
    request=b'import base64,zlib;exec(zlib.decompress(base64.b64decode('+repr(base64.b64encode(zlib.compress(data))).encode()+b')))'
    if sys.argv[1:]==['--check-local']:return print('Local check OK')
    receipt.require(len(sys.argv)==1,'no options')
    result=receipt.collect(receipt.HOST,request,receipt.ALIAS)
    receipt.require(result.get('verified') is True,'invalid report')
    with tempfile.NamedTemporaryFile(dir=home,mode='w',delete=False) as f:json.dump(result,f)
    os.replace(f.name,home/'np1-r3-report.json')
    print('CHECK OK / A CONFIRMED / B MATCHES',result['archive'] or 'already retired')
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,KeyboardInterrupt) as e:sys.exit('STOP: '+str(e))

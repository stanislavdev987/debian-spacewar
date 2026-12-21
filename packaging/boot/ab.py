# SPDX-License-Identifier: MIT
"""Transactional R3 updates; the old bootable slot stays intact until acceptance."""
from pathlib import Path
import json, os, re, runpy, subprocess, time
from dataclasses import replace

STATE=Path('/var/lib/spacewar-r3')
KIT=Path('/usr/lib/spacewar/bootkit')

def require(ok,reason):
    if not ok: raise ValueError(reason)

def stamp(blob,tag):
    cmd=blob[64:576].rstrip(b'\0')
    require(re.fullmatch('[0-9a-f]{32}',tag) and b'spacewar.trial' not in cmd and b'spacewar.recovery=r3' in cmd.split(),'invalid R3')
    cmd+=b' spacewar.trial='+tag.encode('ascii')
    require(len(cmd)<512,'cmdline overflow')
    return blob[:64]+cmd.ljust(512,b'\0')+blob[576:]

def active(v,ds,where):
    slots=[s for s in 'ab' if ds[where['boot_'+s]].attrs('boot_'+s)&v['ACTIVE']]
    require(len(slots)==1,'ambiguous active slot')
    return slots[0]

def switch_plan(v,ds,where,target):
    # Model exactly the patched qbootctl -s, including both GPT copies.
    current=active(v,ds,where)
    require(target in ('a','b') and current!=target,'refusing active slot')
    tables={d:bytearray(g.arr) for d,g in ds.items()}
    for base in v['MATCHED']:
        old,new=base+'_'+current,base+'_'+target
        if old not in where and new not in where:
            require(base not in ('boot','dtbo'),'missing required pair');continue
        require(old in where and new in where and where[old]==where[new],'split pair')
        d=where[old];g=ds[d];table=tables[d];i,j=g.names[old],g.names[new]
        a,b=g.attrs(old),g.attrs(new)
        require(a&v['ACTIVE'] and a&v['SUCCESS'] and not a&v['BAD'] and not b&(v['ACTIVE']|v['BAD']),'unsafe pair: '+base)
        table[i:i+16],table[j:j+16]=table[j:j+16],table[i:i+16]
        table[i+54]&=~4;table[j+54]=15
    return {d:replace(g,arr=bytes(tables[d])).expected([]) for d,g in ds.items()}

def check_lun(v,slot):
    for s,n in [('a',1),('b',2)]:
        _,dev,_,_=v['partition']('xbl_'+s)
        field=Path('/sys/class/block')/dev.name/'device/unit_descriptor/boot_lun_id'
        require(int(field.read_text(),0)==n,'unexpected XBL boot LUN')
    controller=Path('/sys/bus/platform/devices/1d84000.ufshc')
    require(int((controller/'attributes/boot_lun_enabled').read_text(),0)=={'a':1,'b':2}[slot],'UFS selector mismatch')
    require((controller/'clkscale_enable').read_text().strip()=='0','UFS scaling enabled')
    require(Path('/dev/bsg/ufs-bsg0').is_char_device(),'missing UFS BSG')

def slot_image(m,v,s):
    pair=m['boot_device'](s)
    require(pair[0]==v['partition']('boot_'+s)[0],'device mismatch')
    with m['block'](pair,slot=s) as fd: return m['read_medium'](fd)

def health(m,v,slot,record,media,*,desktop=True):
    cmd=v['text']('/proc/cmdline');args=cmd.split()
    require(os.uname().release==record['abi'] and m['sha'](media)==record['hash'],'running ABI or boot partition mismatch')
    expected=media[64:576].rstrip(b'\0').decode('ascii').split()
    require([a for a in args if a.startswith('spacewar.')]==[a for a in expected if a.startswith('spacewar.')] and
            [a for a in args if 'spacewar.trial' in a]==['spacewar.trial='+record['tag']] and
            'spacewar.recovery=r3' in args and 'spacewar.mode=internal' in args,'wrong trial')
    require(not any('slot_suffix' in x for x in args) or v['cmdline_ok'](cmd,slot),'conflicting slot')
    require(set(v['platform_values']('slot_suffix'))<={'_'+slot},'conflicting bootconfig')
    require(all(v['text'](node/'state').strip()=='not attached' for node in Path('/sys/class/udc').iterdir()),'USB attached')
    return v['check_system'](cmd,desktop,alternatives=True)

def failed_display(v):
    # Waiting for login, a lock screen or a live SSH session is not a boot failure.
    return (float(v['text']('/proc/uptime').split()[0])>=300 and
            v['run'](['/usr/bin/systemctl','show','display-manager.service','-p','ActiveState','--value']).strip()=='failed' and
            not v['run'](['/usr/bin/loginctl','list-sessions','--no-legend','--no-pager']).strip())

def outcome(state,slot):
    if state['phase']=='good':
        require(slot==state['good']['slot'],'unexpected boot');return 'update'
    require(state['phase']=='pending','interrupted transaction: no automatic write')
    if slot==state['good']['slot']:return 'fallback'
    require(slot==state['next']['slot'],'unexpected pending slot');return 'confirm'

def firmware(m,abi,*,stage=False,root=Path('/')):
    # No owner binaries in APT. Compare installed files with the two build locks.
    from hashlib import sha1
    import tempfile
    kit=root/m['BOOT']/m['valid'](abi)
    for row in m['regular'](kit/'firmware-tree.lock').decode().splitlines():
        gid,size,name=row.split(' ',2)
        if name.startswith('lib/'):
            name='usr/'+name.replace('firmware/postmarketos/','firmware/updates/')
        data=m['regular'](root/name,int(size))
        require(len(data)==int(size) and sha1(f'blob {size}\0'.encode()+data).hexdigest()==gid,'local firmware mismatch: '+name)
    base=root/'usr/lib/firmware/updates'
    dest=base/abi
    files={}
    for row in m['regular'](kit/'firmware-debian.lock').decode().splitlines():
        pkg,digest,name=row.split(' ',2)
        if name=='usr/share/doc/'+pkg+'/copyright':continue
        rel=Path(name).relative_to('usr/lib/firmware')
        require('..' not in rel.parts and rel not in files,'invalid firmware path')
        files[rel]=digest
    require(files and base.resolve(strict=True)==base,'invalid firmware tree')
    if stage and not os.path.lexists(dest):
        # Linux searches updates/<uname -r> before the shared updates/ files.
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            tree=Path(tmp)/abi
            for rel,digest in files.items():
                src=base.parent/rel
                if not src.exists() or m['sha'](m['regular'](src))!=digest:src=base/rel
                data=m['regular'](src)
                require(m['sha'](data)==digest,'missing pinned firmware: '+str(rel))
                out=tree/rel
                out.parent.mkdir(parents=True,exist_ok=True)
                with out.open('xb') as f:
                    f.write(data);f.flush();os.fsync(f.fileno())
                m['fsync_state_dir'](out.parent)
            require(not os.path.lexists(dest),'firmware already staged')
            tree.rename(dest)
            m['fsync_state_dir'](dest)
    require(dest.is_dir() and not dest.is_symlink(),'missing ABI firmware')
    entries=list(dest.rglob('*'))
    require(not any(p.is_symlink() for p in entries) and
            {p.relative_to(dest) for p in entries if not p.is_dir()}==files.keys(),'unexpected firmware overrides')
    for rel,digest in files.items():
        require(m['sha'](m['regular'](dest/rel))==digest,'Debian firmware mismatch: '+str(rel))


def verify_bundle(m,record):
    # The APT index may already have moved on by the time this slot boots.
    abi=record['abi']
    pin=record.get('bundle')
    require(isinstance(pin,dict) and pin.get('abi')==abi,'missing signed bundle identity')
    m['Bundle'](m['ROOT'],abi).verify(pin)
    if abi!=m['REPAIR']['abi']:
        firmware(m,abi)


def transaction(m,v,candidate=None):
    journal=STATE/'updates';path=journal/'state.json'; m['ensure_state_dir'](journal)
    store=lambda record:m['store'](journal,record)
    inventory=lambda:v['inventory']((*v['MATCHED'],'vendor_boot'))
    ds,where=inventory();slot=active(v,ds,where);peer='b' if slot=='a' else 'a'
    tag=m['regular'](STATE/'tag').decode('ascii')
    media=slot_image(m,v,slot)
    if not path.exists():
        require(slot=='a' and m['regular'](STATE/'attempt')==m['regular'](STATE/'confirmed'),'unconfirmed migration')
        seed=m['regular'](STATE/'seed.img')
        require(m['sha'](seed)==v['R3_SHA'] and media.startswith(stamp(seed,tag)),'invalid seed')
        pin=m['regular'](STATE/'baseline').decode()
        require(v['baseline'](ds,where,roles=json.loads(m['regular'](STATE/'roles.json')))==pin,'fallback changed')
        good=dict(slot='a',tag=tag,abi=m['REPAIR']['abi'],bundle=m['base_repair_id'](),hash=m['sha'](media))
        state=dict(phase='good',good=good,reserve=m['sha'](slot_image(m,v,'b')))
    else:state=json.loads(m['regular'](path))
    v['verify_roles'](ds,where,json.loads(m['regular'](STATE/'roles.json')))
    action=outcome(state,slot)
    if action=='fallback':
        health(m,v,slot,state['good'],media);check_lun(v,slot)
        flags=ds[where['boot_'+slot]].attrs('boot_'+slot)
        require(flags&v['SUCCESS'] and not flags&v['BAD'],'unconfirmed fallback')
        verify_bundle(m,state['good'])
        store(dict(state,phase='rolled-back'));return
    current=state['good'] if action=='update' else state['next']
    failed=action=='confirm' and failed_display(v)
    h=health(m,v,slot,current,media,desktop=not failed);check_lun(v,slot)
    other=slot_image(m,v,peer)
    require(m['sha'](other)==(state['reserve'] if action=='update' else state['good']['hash']),'peer changed')
    binary=v['pinned_binary']()
    require(v['read_regular'](v['PKG']/'qbootctl.patch.sha256').decode().strip()==v['DURABILITY_PATCH_SHA256'],'old qbootctl')
    def unchanged():
        now,names=inventory()
        require(names==where and now==ds and v['pinned_binary']()==binary and health(m,v,slot,current,media,desktop=not failed)==h,'state changed')
    if action=='confirm':
        if failed and (state.get('reboot_requested') or h[0]==state['source_boot']):return
        verify_bundle(m,state['good'] if failed else current)
        edits={d:[] for d in ds}
        for name,d in where.items():
            if name.startswith('vendor_boot_'):continue
            flags=ds[d].attrs(name)
            require(not flags&v['BAD'],'unbootable')
            if name.endswith('_'+slot):
                require(flags&v['ACTIVE'] and not flags&v['SUCCESS'],'not pending');edits[d].append(name)
            else:require(flags&v['SUCCESS'] and not flags&v['ACTIVE'],'fallback unsafe')
        expected={d:g.expected(edits[d]) for d,g in ds.items()}
        time.sleep(10);unchanged();check_lun(v,slot)
        require(slot_image(m,v,slot)==media and slot_image(m,v,peer)==other,'media changed before confirmation')
        if failed:
            # qbootctl -s starts a trial with one retry. Never loop on a stuck ABL.
            m['power']()
            require(failed_display(v),'display recovered or session started')
            store(dict(state,reboot_requested=h[0]))
            v['run'](['/usr/bin/systemctl','--no-block','reboot'])
            return
        store(dict(state,phase='confirming'))
        v['verify_operation'](binary,expected,slot=slot)
        store(dict(phase='good',good=current,reserve=state['good']['hash']));return
    if not candidate:return
    m['power']()
    identity,image=candidate
    abi=identity['abi']
    if abi==current['abi']:return
    require(subprocess.run(['/usr/bin/dpkg','--compare-versions',abi,'gt',current['abi']]).returncode==0,'downgrade')
    expected=switch_plan(v,ds,where,peer)
    m['check_packages']()
    verify_bundle(m,current)
    firmware(m,abi,stage=True)
    # Flush modules and firmware on the shared EXT4 before touching the spare boot.
    m['run']('/usr/bin/sync','-f','/')
    tag=os.urandom(16).hex();new=stamp(image,tag)
    require(len(new)<=m['LIMIT'] and len(new)%4096==0,'image size')
    new=new.ljust(m['LIMIT'],b'\0');target=dict(abi=abi,bundle=identity,tag=tag,slot=peer,hash=m['sha'](new))
    pair=m['boot_device'](peer);unchanged();m['power']()
    require(pair[0]==v['partition']('boot_'+peer)[0] and pair[1]!=m['boot_device'](slot)[1],'target changed')
    store(dict(state,phase='writing',next=target))
    with m['block'](pair,writing=True,slot=peer) as fd:
        require(m['read_medium'](fd)==other,'target changed')
        try:
            m['write_medium'](fd,new);require(m['read_medium'](fd)==new,'readback')
        except BaseException:
            m['write_medium'](fd,other);require(m['read_medium'](fd)==other,'restore failed')
            store(dict(state,phase='restored'));raise
    unchanged();check_lun(v,slot);m['power']()
    require(slot_image(m,v,peer)==new and slot_image(m,v,slot)==media,'media changed before switch')
    store(dict(state,phase='switching',next=target))
    v['run']([str(binary),'-s',peer],timeout=90)
    v['wait_boot_partitions']()
    check_lun(v,peer)
    for d,(headers,arr) in expected.items():
        g=v['disk'](d);require(g.headers==headers and g.arr==arr,'unexpected GPT after switch')
    store(dict(state,phase='pending',next=target,source_boot=h[0]))


def enable(m,v):
    # First enrollment only. The timer owns all subsequent partition operations.
    with m['exclusive']():
        m['ensure_state_dir'](STATE)
        require(not os.path.lexists(STATE/'updates/state.json'),'A/B journal already exists')
        confirmed=m['regular'](STATE/'confirmed')
        require(confirmed and confirmed==m['regular'](STATE/'attempt'),'incomplete R3 confirmation')
        require(m['sha'](m['regular'](STATE/'seed.img'))==v['R3_SHA'],'invalid recovery seed')
        tag=m['regular'](STATE/'tag')
        require(set(v['platform_values']('slot_suffix'))<={'_a'},'conflicting bootconfig')
        plan,_=v['plan'](trial=m['regular'](STATE/'baseline').decode(),
                         roles=json.loads(m['regular'](STATE/'roles.json')),tag=tag.decode('ascii'))
        require(not plan['targets'],'A is not confirmed')
        check_lun(v,'a')
        m['check_packages']()
        m['Bundle'](m['ROOT'],m['REPAIR']['abi']).verify(m['base_repair_id']())
        flag=STATE/'enable-ab'
        if not os.path.lexists(flag):
            with flag.open('xb') as f:
                f.write(tag);f.flush();os.fsync(f.fileno())
            m['fsync_state_dir'](STATE)
        require(m['regular'](flag)==tag,'different A/B activation')


def main():
    m=runpy.run_path('/usr/sbin/spacewar-boot')
    v=runpy.run_path('/usr/sbin/spacewar-confirm-boot')
    require(os.geteuid()==0 and os.uname().machine=='aarch64','native ARM64 only')
    m['ensure_state_dir'](STATE)
    require(m['regular'](STATE/'enable-ab')==m['regular'](STATE/'tag'),'unarmed A/B')
    with m['exclusive']():
        path=STATE/'updates/state.json'
        if not path.exists() and m['regular'](STATE/'confirmed').decode()==v['text']('/proc/sys/kernel/random/boot_id').strip():return
        if path.exists():
            state=json.loads(m['regular'](path))
            if state['phase'] in ('restored','rolled-back'):return
            if state['phase']!='good':
                # Never let a timer in the old session confirm a future boot.
                if state['phase']=='pending' and v['text']('/proc/sys/kernel/random/boot_id').strip()==state['source_boot']:return
                transaction(m,v);return
        current=m['valid'](m['regular'](m['CURRENT']).decode().strip())
        if current==os.uname().release:return
        r=runpy.run_path(str(KIT/'r3.py'))
        kit=runpy.run_path(str(KIT/'bootimg.py'))
        from contextlib import nullcontext
        candidate=r['stage'](dict(m,exclusive=nullcontext),kit,m['regular'](STATE/'seed.img'),v['R3_SHA'],STATE/'staged')
        transaction(m,v,candidate)

if __name__=='__main__':main()

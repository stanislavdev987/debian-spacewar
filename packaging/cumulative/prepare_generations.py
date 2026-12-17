#!/usr/bin/env python3
"""Join verified offline clone, old fallback and separately authenticated B path.

Internal orchestration API, not a device entry point. No raw/root sys mounts,
reboot, partition changes or hardware discovery live here. A signed runtime
must separately establish the outer userdata FD, exact B origin, current power
and safe write admission. The next-release ledger does not alter the existing
boot or an earlier release ledger.
"""
import ctypes
import fcntl
import os
from pathlib import Path
import re
import stat
import subprocess

import baseline
import generation as g
import offline_install
import payload
import stage

def need(ok,msg):
    if not ok:raise ValueError(msg)
def make_private(root,name):
    p=root/name
    if not os.path.lexists(p):
        p.mkdir(mode=0o700)
        stage.syncdir(root)
    s=p.lstat()
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==os.geteuid() and stat.S_IMODE(s.st_mode)==0o700,
         'Untrusted private directory of deployment')
    return p
def publish_generation_object(d,temp,name):
    libc=ctypes.CDLL(None,use_errno=True)
    rename=libc.renameat2
    rename.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
    rename.restype=ctypes.c_int
    if rename(d,os.fsencode(temp),d,os.fsencode(name),1)!=0: # RENAME_NOREPLACE
        e=ctypes.get_errno()
        raise OSError(e,os.strerror(e),name)
def durable_file(directory,name,data):
    need(isinstance(name,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,150}',name),
         'Unsafe deployment leaf')
    d=os.open(directory,os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY|os.O_CLOEXEC)
    try:
        ds=os.fstat(d)
        need(ds.st_uid==os.geteuid() and not ds.st_mode&0o022,'Untrusted generation directory')
        fcntl.flock(d,fcntl.LOCK_EX|fcntl.LOCK_NB)
        def ours(st):
            return (stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_dev==ds.st_dev and
                    st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o600)
        # Partial objects are never authoritative. Deterministic names plus
        # the directory lock bound retries to one incomplete private inode.
        temp='.pending-'+name
        checked=os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK
        try:
            i=os.open(name,checked,dir_fd=d)
        except FileNotFoundError:
            pass
        else:
            with os.fdopen(i,'rb') as f:
                a=os.fstat(f.fileno())
                need(ours(a) and a.st_size==len(data) and f.read(len(data)+1)==data,
                     'Existing deployment object differs; never overwrite')
            os.fsync(d)
            return
        try:recent=os.stat(temp,dir_fd=d,follow_symlinks=False)
        except FileNotFoundError:pass
        else:
            need(ours(recent) and recent.st_size<=len(data),'Untrusted interrupted private object')
            os.unlink(temp,dir_fd=d)
        i=os.open(temp,os.O_WRONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_CREAT|os.O_EXCL,0o600,dir_fd=d)
        with os.fdopen(i,'wb') as f:
            os.fchmod(f.fileno(),0o600)
            f.write(data);f.flush();os.fsync(f.fileno())
        publish_generation_object(d,temp,name)
        os.fsync(d)
    finally:os.close(d)
def protected_digest(mark,tin):
    return g.digest(g.canonical({'kind':mark,**tin}))
def receipt(path,role,gid,uuid,source,pkg):
    systemd=path/'usr/lib/systemd/systemd'
    modules=path/'usr/lib/modules'/payload.ABI/'modules.dep'
    return g.ready(dict(format='spacewar-ready-v1',generation=gid,role=role,volume=uuid,
        running_abi=payload.ABI,target_authority=payload.I_HASH,source_authority=source['source_authority'],
        package_manifest=pkg,original_boot_sha256=source['original_boot_sha256'],
        systemd_sha256=g.digest(offline_install.read_file(systemd,16<<20)),
        modules_dep_sha256=g.digest(offline_install.read_file(modules,16<<20))))

def prepare(outer,uuid,base_profile,verified_ram,key,jail,authorize):
    """Create dual ready generations after repeated independent trusted admission.

    'authorize' is permanently supplied only by the signed early runtime; a
    caller must not export this function over USB/CLI or accept user callbacks.
    """
    g.key(uuid,g.UUID)
    need(os.geteuid()==0 and outer!=Path('/') and outer.is_absolute() and outer.resolve(strict=True)==outer,
         'Inactive explicit outer data volume only')
    need(base_profile in baseline.catalog(),'Frozen boot source provenance not admitted')
    fd=os.open(outer,os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC|os.O_NOFOLLOW)
    try:
        base=baseline.check_root(fd,base_profile,require_readonly=False) # signed controller proved the earlier RO admission
        if not base['update_needed']:return {'status':'already-current-no-write'}
        need(authorize(base,uuid) is True,'Live source, power or ownership could not be reattested')
        seed={'source':base['source_authority'],'old':base['original_boot_sha256'],
              'target':payload.I_HASH,'uuid':uuid}
        generation_id={k:'g-'+protected_digest(k,seed) for k in ('candidate','fallback')}
        authority=payload.I_HASH
        ready_plan={}
        expected=payload.expected_names()
        # Count both whole clones once before creating a deployment. Each
        # journaled stage thereafter reserves one remaining clone, including
        # after the candidate already consumes space. Original and user
        # data remain untouched even if either reservation later fails.
        if not os.path.lexists(outer/g.DEPLOY):
            stage.preflight(outer)
            stage.budget(outer,stage.inventory(outer),768<<20,os.statvfs,replicas=2)
        def candidate_check(n):
            status=offline_install.statuses(n)
            need(all(status.get((p,'arm64'))==('install ok installed',v) for p,v in expected.items()),'Candidate exact APT set not configured')
            new=n/'usr/lib/spacewar/boot'/payload.ABI/'boot.img'
            need(g.digest(offline_install.read_file(new,20<<20))==
                 '98aa709dc474d98c125c7a9a6633a2b09213cb311aee6d423f28484fa0faa009','Candidate immutable BOOT changed')
        def candidate_apply(n):
            need(authorize(base,uuid) is True,'Power/identity denied before offline APT')
            ready_plan['candidate']=offline_install.apply(n,verified_ram,key,jail)
            import accept_runtime
            accept_runtime.install_desktop(n)
            durable_file(n,'APT-SIGNED-SET.sha256',(ready_plan['candidate']+'\n').encode())
        c=stage.stage(outer,generation_id['candidate'],authority,candidate_apply,candidate_check,extra=512<<20,replicas=1)
        secretless=offline_install.read_file(c/'APT-SIGNED-SET.sha256',128).decode('ascii').strip()
        g.key(secretless,g.HASH)
        good=c/'usr/lib/modules'/payload.ABI
        supported=stage.inventory(good)[0]
        def fallback_apply(n):
            need(authorize(base,uuid) is True,'Power/identity denied before preparing fallback')
            k=n/'usr/lib/modules'/payload.ABI
            if os.path.lexists(k):
                need(stage.inventory(k)[0]==supported,'Fallback has conflicting target-kernel modules')
            else:
                subprocess.run(['/usr/bin/cp','-a','--preserve=all','--reflink=never','--',good,k],
                               check=True,timeout=180,stdin=subprocess.DEVNULL,env={'PATH':'/usr/bin:/bin','LC_ALL':'C'})
        def fallback_check(n):
            need(stage.inventory(n/'usr/lib/modules'/payload.ABI)[0]==supported,
                 'Fallback is not prepared with matched target-kernel modules')
            need(offline_install.statuses(n)==offline_install.statuses(outer),'Fallback old userspace package state changed')
        need(authorize(base,uuid) is True,'Power/identity denied before copying fallback')
        f=stage.stage(outer,generation_id['fallback'],authority,fallback_apply,fallback_check,extra=512<<20,replicas=1)
        need(authorize(base,uuid) is True,'Power/identity denied before durably sealing records')
        deploy=outer/g.DEPLOY
        receipts=make_private(deploy,'receipts')
        backup=make_private(deploy,'boot-saves')
        # The matching original full BOOT is preserved; this is not a blind
        # copy from a claimed filename. Raw writer must independently read B.
        raw=offline_install.read_file(outer/'usr/lib/spacewar/boot'/base['abi']/'boot.img',20<<20)
        need(g.digest(raw)==base['original_boot_sha256'],'Original restore artifact changed')
        durable_file(backup,base['original_boot_sha256']+'.img',raw)
        durable_file(deploy,'selector.lock',b'1')
        returned={}
        for role,n,pkgs in [('candidate',c,secretless),
                            ('fallback',f,protected_digest('old-userspace-target-modules',dict(seed,modules=supported)))]:
            row=receipt(n,role,generation_id[role],uuid,base,pkgs)
            raw=g.canonical(row)
            durable_file(receipts,row['generation']+'.json',raw)
            returned[role]=[row['generation'],g.digest(raw)]
        need(authorize(base,uuid) is True,'Power/identity denied before arming generation ledger')
        with g.Selector(fd,uuid,authority,payload.ABI) as select:
            try:select.arm(returned['candidate'],returned['fallback'])
            except g.Refused as e:
                if str(e)!='A ledger already exists for this release; do not overwrite its trial history':raise
                with select.layout() as (d,roots,receipts_fd):
                    policy=select.pair(d)
                    need(all(policy[k]==returned[k] for k in ('candidate','fallback')),
                         'Existing release policy binds a different generation pair')
        return dict(status='prepared-not-activated',volume=uuid,authority=authority,old_boot=base['original_boot_sha256'],**returned)
    finally:os.close(fd)

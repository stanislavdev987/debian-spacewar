"""Isolated Spacewar userspace generation transaction; no boot, device or dpkg CLI."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile

SHARED={'home','root','srv'}
EMPTY=SHARED|{'dev','proc','sys','run','tmp'}
SKIP={'.__spacewar_deploy','.spacewar.swap'}
LARGE_STATE=('docker','containers','libvirt','machines','portables','postgresql','mysql','redis')
# Debian flatpak.postinst invokes `flatpak remote-list --system` to create
# a repository without any deployments. These are only the names and data
# created by that operation and libostree's empty repo initialisation.
FLATPAK_CORE=('repo/objects','repo/refs','repo/refs/heads','repo/refs/remotes',
              'repo/refs/mirrors','repo/state','repo/extensions','repo/tmp')
FLATPAK_DIRS={'repo','repo/tmp/cache',*FLATPAK_CORE,
             # Some installs leave these standard directories empty.
             'app','runtime','appstream','exports','overrides'}
FLATPAK_FILES={'.changed','repo/.lock','repo/config'}
FLATPAK_CONFIG=(
    b'[core]\nrepo_version=1\nmode=bare-user-only\nmin-free-space-size=500MB\n',
    b'[core]\nrepo_version=1\nmode=bare-user-only\n',
)
HEX='[0-9a-f]{64}'


def need(ok,why):
    if not ok: raise ValueError(why)


def directory(p,private=False):
    s=p.lstat()
    need(stat.S_ISDIR(s.st_mode),'not a plain directory: '+str(p))
    if private:
        need(s.st_uid==os.geteuid() and stat.S_IMODE(s.st_mode)==0o700,'deploy path not private')
    return s


def below(root):
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        name=line.split()[4]
        path=Path(re.sub(r'\\([0-7]{3})',lambda m:chr(int(m[1],8)),name))
        need(root not in path.parents,'nested/bind mount: '+str(path))


def flatpak_scaffold(p,dev):
    # No remote refs, commits, installed trees, migration state or opaque files.
    # Never call flatpak on the existing disk just to determine its layout.
    uid=os.geteuid()
    found=set()
    def walk(node,relative):
        st=node.lstat()
        need(st.st_dev==dev and st.st_uid==uid and not st.st_mode&0o022,
             'unexpected Flatpak repository ownership, mount or permissions')
        if not relative or relative in FLATPAK_DIRS:
            need(stat.S_ISDIR(st.st_mode),'unknown Flatpak directory type')
            for entry in node.iterdir():
                walk(entry,(relative+'/' if relative else '')+entry.name)
        elif relative in FLATPAK_FILES:
            limit=1024 if relative=='repo/config' else 0
            need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_size<=limit,
                 'unexpected Flatpak scaffold file type, link count or size')
            if relative=='repo/config':
                fd=os.open(node,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_NOATIME)
                with os.fdopen(fd,'rb') as f:
                    def same(s):
                        return (s.st_dev,s.st_ino,s.st_size,s.st_ctime_ns)==(
                            st.st_dev,st.st_ino,st.st_size,st.st_ctime_ns)
                    need(same(os.fstat(fd)),'Flatpak config changed')
                    data=f.read(limit+1)
                    need(same(os.fstat(fd)) and data in FLATPAK_CONFIG,
                         'non-stock Flatpak repo config, remotes or parent')
        else:
            raise ValueError('system Flatpak deployment/cache or unrecognised entry: '+relative)
        found.add(relative)
    walk(p,'')
    if 'repo' in found:
        need(set(FLATPAK_CORE)|{'repo/config'}<=found,'incomplete Flatpak OSTree scaffold')
    else:
        need('.changed' not in found,'Flatpak marker without a repository')


def preflight(root):
    dev=directory(root).st_dev
    need(root.is_absolute() and root.resolve(strict=True)==root,'noncanonical source root')
    below(root)
    for a in ('etc','usr','var','var/lib','var/lib/dpkg'):
        need(directory(root/a).st_dev==dev,'unexpected source filesystem')
    s=(root/'var/lib/dpkg/status').lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_nlink==1,'noncanonical dpkg state')
    # The canonical empty original marker only states a future intention.
    # It is preserved in the original and clone and never executed here. A
    # failed/in-progress resize marker can mean unknown media geometry.
    growth=root/'etc/spacewar-growth-in-progress'
    need(not os.path.lexists(growth),'interrupted ext4 growth')
    requested=root/'etc/spacewar-grow-userdata'
    if os.path.lexists(requested):
        g=requested.lstat()
        need(stat.S_ISREG(g.st_mode) and g.st_dev==dev and g.st_uid==0 and
             stat.S_IMODE(g.st_mode)==0o644 and g.st_nlink==1 and g.st_size==0,
             'unsupported ext4 growth marker')
    for a in LARGE_STATE:
        p=root/'var/lib'/a
        if os.path.lexists(p):
            directory(p)
            need(not any(p.iterdir()),'separately mutable application data: '+a)
    flatpak=root/'var/lib/flatpak'
    if os.path.lexists(flatpak):
        flatpak_scaffold(flatpak,dev)
    for a in EMPTY:
        if os.path.lexists(root/a): need(directory(root/a).st_dev==dev,'invalid shared or transient path')


def xd(p):
    return [(os.fsencode(k).hex(),os.getxattr(p,k,follow_symlinks=False).hex())
        for k in sorted(os.listxattr(p,follow_symlinks=False))]


def payload(path,old):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK|os.O_NOATIME)
    with os.fdopen(fd,'rb') as f:
        def ident(s): return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
        need(ident(os.fstat(fd))==ident(old),'source replaced during read')
        h=hashlib.file_digest(f,'sha256').hexdigest()
        need(ident(os.fstat(fd))==ident(old),'source altered during read')
        return h


def inventory(root,clone=False):
    h=hashlib.sha256()
    base=directory(root)
    seen={}
    allocated=inodes=0
    def add(relative,value):
        h.update((json.dumps((os.fsencode(relative).hex(),value),separators=(',',':'))+'\n').encode())
    def walk(p,rel):
        nonlocal allocated,inodes
        s=p.lstat()
        kind=stat.S_IFMT(s.st_mode)
        need(s.st_dev==base.st_dev and kind in (stat.S_IFREG,stat.S_IFDIR,stat.S_IFLNK),'foreign or special inode')
        meta=[s.st_mode,s.st_uid,s.st_gid,xd(p)]
        inodes+=1
        if rel in EMPTY:
            need(kind==stat.S_IFDIR and (not clone or not any(p.iterdir())),'nonempty staged shared/transient directory')
            add(rel,meta);return
        meta.append(s.st_mtime_ns)
        if kind==stat.S_IFREG:
            key=(s.st_dev,s.st_ino)
            item=seen.get(key)
            if item is None:
                item=[rel,s.st_nlink,0,payload(p,s)]
                seen[key]=item
                allocated+=s.st_blocks*512
            item[2]+=1
            meta.extend((s.st_size,os.fsencode(item[0]).hex(),item[-1]))
        if kind==stat.S_IFLNK:
            need(s.st_nlink==1,'unsupported hardlinked symlink')
            meta.append(os.fsencode(os.readlink(p)).hex())
        add(rel,meta)
        if kind==stat.S_IFDIR:
            for q in sorted(p.iterdir(),key=lambda x:os.fsencode(x.name)): walk(q,rel+'/'+q.name)
    add('',[base.st_mode,base.st_uid,base.st_gid,xd(root)])
    for p in sorted(root.iterdir(),key=lambda x:os.fsencode(x.name)):
        if p.name in SKIP:
            need(not clone,'reserved path inside new generation')
        else:
            walk(p,p.name)
    need(all(n==c for _,n,c,_ in seen.values()),'hardlink crosses snapshot/shared boundary')
    return h.hexdigest(),allocated,inodes


def budget(source,stats,extra,space,*,replicas=2):
    need(type(replicas) is int and replicas in {1,2},'invalid generation space request')
    v=space(source)
    need(extra>=0 and v.f_bavail*v.f_frsize>=replicas*stats[1]+extra+(512<<20)
         and v.f_favail>=replicas*stats[2]+1024,'insufficient free blocks or inodes')


def set_dir(src,dst):
    s=directory(src)
    if os.geteuid()==0 or (os.geteuid(),os.getegid())!=(s.st_uid,s.st_gid):
        os.chown(dst,s.st_uid,s.st_gid,follow_symlinks=False)
    shutil.copystat(src,dst,follow_symlinks=False)


def copy(source, dest):
    names=[]
    for p in sorted(source.iterdir()):
        if p.name in SKIP: continue
        if p.name in EMPTY:
            q=dest/p.name;q.mkdir();set_dir(p,q)
        else:
            names.append(str(p))
    subprocess.run(['cp','-a','--preserve=all','--reflink=never','--sparse=always','--one-file-system',
                    '--',*names,str(dest)],check=True)
    set_dir(source,dest)


def syncdir(p):
    f=os.open(p,os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC|os.O_NOFOLLOW)
    try:os.fsync(f)
    finally:os.close(f)


def sync_tree(root):
    for here,dirs,files in os.walk(root,topdown=False,followlinks=False):
        for n in files:
            p=Path(here)/n
            if p.is_symlink(): continue
            fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK)
            try:
                need(stat.S_ISREG(os.fstat(fd).st_mode),'not regular')
                os.fsync(fd)
            finally:os.close(fd)
        syncdir(Path(here))


def journal_read(p):
    fd=os.open(p,os.O_RDONLY|os.O_NONBLOCK|os.O_CLOEXEC|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as f:
        s=os.fstat(fd)
        need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_size<=8192,'bad journal file')
        return json.load(f)


def journal_write(p,row):
    t=None
    try:
        with tempfile.NamedTemporaryFile(dir=p.parent,prefix='.jr-',delete=False) as f:
            t=Path(f.name)
            f.write((json.dumps(row,sort_keys=True,separators=(',',':'))+'\n').encode())
            f.flush();os.fsync(f.fileno())
        os.replace(t,p);syncdir(p.parent)
    finally:
        if t and t.exists(): t.unlink()


@contextlib.contextmanager
def lease(store):
    fd=os.open(store/'.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    try:
        s=os.fstat(fd)
        need(stat.S_ISREG(s.st_mode) and s.st_uid==os.geteuid() and s.st_nlink==1,'bad deploy lease')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);yield
    finally:os.close(fd)


def stage(source,gid,authority,mutate,verify,*,extra=0,space=os.statvfs,cut=lambda point:None,replicas=2):
    """Populate an inactive root. Synthetic callback used by tests; production must sandbox dpkg."""
    need(re.fullmatch('g-'+HEX,gid) and re.fullmatch(HEX,authority),'bad frozen generation identity')
    preflight(source)
    before=inventory(source)
    deploy=source/'.__spacewar_deploy';store=deploy/'roots'
    target=store/gid;partial=store/('.'+gid+'.incoming');j=store/('.'+gid+'.journal')
    if not os.path.lexists(j): budget(source,before,extra,space,replicas=replicas)
    for path in (deploy,store):
        if not os.path.lexists(path):
            path.mkdir(mode=0o700);syncdir(path.parent)
        need(directory(path,private=True).st_dev==source.stat().st_dev,'deployment not on same filesystem')
    fix=dict(source=before[0],release=authority,generation=gid)
    with lease(store):
        def mark(phase,sealed=None):
            journal_write(j,dict(fix,phase=phase,sealed=sealed));cut('journal/'+phase)
        old=journal_read(j) if os.path.lexists(j) else None
        if old is not None:
            need(isinstance(old,dict) and set(old)==set(fix)|{'phase','sealed'}
                and all(old[k]==v for k,v in fix.items()),'journal identity/source/authority changed')
            need(old['phase'] in ('copying','packages-running','verified','ready'),'unknown journal phase')
        if old and old['phase'] in ('verified','ready'):
            sealed=old['sealed']
            need(isinstance(sealed,str) and re.fullmatch(HEX,sealed),'invalid sealed fingerprint')
            need(os.path.lexists(target)!=os.path.lexists(partial),'ambiguous prepared generation')
            prepared=target if os.path.lexists(target) else partial
            need(inventory(prepared,True)[0]==sealed,'prepared generation damaged')
            verify(prepared)
            if old['phase']=='ready':
                need(prepared==target,'journal says ready without durable rename')
                return target
            if prepared==partial:
                os.rename(partial,target);syncdir(store);cut('after-rename')
            mark('ready',sealed)
            return target
        need(not os.path.lexists(target),'unaccounted final generation')
        if os.path.lexists(partial):
            need(old is not None and old['sealed'] is None,'unaccounted private incoming root')
            below(partial);directory(partial)
            need(shutil.rmtree.avoids_symlink_attacks,'safe cleanup unsupported')
            shutil.rmtree(partial);syncdir(store)
        budget(source,before,extra,space,replicas=replicas)
        mark('copying');partial.mkdir(mode=0o700)
        copy(source,partial)
        need(inventory(partial,True)[0]==before[0] and inventory(source)[0]==before[0],'copy lost metadata/source changed')
        mark('packages-running')
        mutate(partial)
        sealed=inventory(partial,True)[0]
        verify(partial);sync_tree(partial)
        need(inventory(source)[0]==before[0] and inventory(partial,True)[0]==sealed,'tree changed during validation')
        mark('verified',sealed)
        os.rename(partial,target);syncdir(store);cut('after-rename')
        mark('ready',sealed)
        return target

"""Exact-generation attachment shared by the permanent wrapper and disposable QA."""
from __future__ import annotations
import contextlib,os
from dataclasses import dataclass
import carrier,generation,mount_generation
@dataclass(frozen=True)
class Selected:
    fd:int
    ticket:generation.BootTicket
    awaiting_choice:bool
@contextlib.contextmanager
def select_root(outer_fd,volume,boot_id,run_dir_fd,target='newroot',*,authority=carrier.TARGET_AUTHORITY,abi=carrier.TARGET_ABI):
    """Outer ext4 FD comes only from a signed admitted media backend.

    This library is not an unprivileged CLI. It permits only the exact
    authenticated project authority and target ABI, never path guessing.
    """
    if authority!=carrier.TARGET_AUTHORITY or abi!=carrier.TARGET_ABI:
        raise ValueError('Unknown signed normal-generation family')
    with generation.Selector(outer_fd,volume,authority,abi) as sel:
        ticket,genfd=sel.choose(boot_id)
        try:
            mounted=mount_generation.assemble(outer_fd,genfd,run_dir_fd,target)
            try:
                with sel.layout() as (dep,_,__):
                    pending=sel.pair(dep)['pending'] and ticket.role=='candidate'
                yield Selected(mounted,ticket,pending)
            finally:os.close(mounted)
        finally:os.close(genfd)

def native_root_mount(rows,path,volume):
    import re
    selected=[]
    for row in rows.splitlines():
        a,b=row.split(' - ',1)
        x,y=a.split(),b.split()
        if x[4]==path:selected.append((x,y))
    if len(selected)!=1:raise ValueError('Expected one exact mounted real Debian root')
    x,y=selected[0]
    opts=set(x[5].split(','))
    if (x[2]!=volume or y[0]!='ext4' or not re.fullmatch(r'/\.__spacewar_deploy/roots/g-[a-f0-9]{64}',x[3]) or
        'rw' not in opts or {'nosuid','noexec'}&opts):
        raise ValueError('Refuse changing the normal Debian permission model: sudo and executable root must remain available')
    return x[3]

def handoff_pid1(active,real_outer_fd,volume):
    """Real mode only, after trusted signed B/media carrier validation.

    The outer root must already be mounted by qualified normal admission.
    No hardware probing/activation occurs in this function. On failed mount
    move or qualification never exec the systemd handoff.
    """
    import subprocess
    from pathlib import Path
    import early_media
    early_media.ident_boot_environment('normal')
    if type(active) is not Selected:raise ValueError('Trusted ready selection missing')
    outer=os.fstat(real_outer_fd)
    chosen=os.fstat(active.fd)
    if chosen.st_dev!=outer.st_dev or chosen.st_ino==outer.st_ino:
        raise ValueError('Normal root is not a separate staged directory on the same real volume')
    mount_table=Path('/proc/self/mountinfo').read_text()
    expected='/.__spacewar_deploy/roots/'+active.ticket.generation
    path=os.readlink('/proc/self/fd/'+str(active.fd))
    if path!='/newroot' or native_root_mount(mount_table,path,f'{os.major(outer.st_dev)}:{os.minor(outer.st_dev)}')!=expected:
        raise ValueError('Boot root is not the exact authenticated selected FSROOT')
    src=Path(os.readlink('/proc/self/fd/'+str(real_outer_fd)))
    if src!=Path('/outer') or '/run/' in str(src):
        raise ValueError('Outer source mount must be separate from initramfs /run and selected /newroot')
    if active.awaiting_choice:
        import accept_runtime
        accept_runtime.populate(Path('/run'),active.ticket,volume,carrier.TARGET_AUTHORITY,carrier.TARGET_ABI,
                                Path('/usr/lib/spacewar-cumulative'))
    for n in ('dev','proc','sys','run'):
        target=Path(path)/n
        if not target.is_dir() or target.is_symlink():raise ValueError('Invalid normal runtime mount holder')
        subprocess.run(['/bin/busybox','mount','--move','/'+n,str(target)],check=True,timeout=15,
                       env={'PATH':'/usr/bin:/bin','LC_ALL':'C'},stdin=subprocess.DEVNULL)
    root_policy=Path('/newroot/run/spacewar-volume')
    root_policy.mkdir(mode=0o700)
    outer_holder=root_policy/'outer'
    outer_holder.mkdir(mode=0o700)
    subprocess.run(['/bin/busybox','mount','--move',str(src),str(outer_holder)],check=True,timeout=15,
                   env={'PATH':'/usr/bin:/bin','LC_ALL':'C'},stdin=subprocess.DEVNULL)
    os.execve('/bin/busybox',['busybox','switch_root',path,'/usr/lib/systemd/systemd'],
              {'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C'})

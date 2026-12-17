#!/usr/bin/env python3
"""FD-only isolated namespace assembly, never a boot or partition command."""
import contextlib
import ctypes
import os
import re
import stat

READ=os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_DIRECTORY
OPEN_TREE=428
MOVE_MOUNT=429
AT_EMPTY_PATH=0x1000
OPEN_TREE_CLONE=1
MOVE_MOUNT_F_EMPTY_PATH=4
MOVE_MOUNT_T_EMPTY_PATH=0x40
LIBC=ctypes.CDLL(None,use_errno=True)
LIBC.syscall.restype=ctypes.c_long
NAMES=('home','root','srv')

class Refused(ValueError):pass
def need(ok,msg):
    if not ok:raise Refused(msg)

def sysno(no,*args):
    need(os.uname().machine in {'aarch64','x86_64'},'Unreviewed syscall ABI')
    result=LIBC.syscall(ctypes.c_long(no),*args)
    if result<0:
        e=ctypes.get_errno();raise OSError(e,os.strerror(e))
    return int(result)
def mount_id(fd):
    with open('/proc/self/fdinfo/'+str(fd),encoding='ascii') as fp:
        result=[re.fullmatch(r'mnt_id:\s*([0-9]+)\s*',l) for l in fp]
    q=[m for m in result if m]
    need(len(q)==1,'Could not attest Linux mount ID')
    return int(q[0][1])
def identity(fd):
    st=os.fstat(fd)
    need(stat.S_ISDIR(st.st_mode),'Not a directory FD')
    return st.st_dev,st.st_ino
def bind_fd(src,dst):
    need(identity(src)!=identity(dst),'Bind target aliases source')
    m=sysno(OPEN_TREE,ctypes.c_int(src),ctypes.c_char_p(b''),
            ctypes.c_uint(AT_EMPTY_PATH|OPEN_TREE_CLONE|os.O_CLOEXEC))
    try:
        sysno(MOVE_MOUNT,ctypes.c_int(m),ctypes.c_char_p(b''),ctypes.c_int(dst),
              ctypes.c_char_p(b''),ctypes.c_uint(MOVE_MOUNT_F_EMPTY_PATH|MOVE_MOUNT_T_EMPTY_PATH))
    finally:os.close(m)
@contextlib.contextmanager
def opendir(parent,name):
    need(re.fullmatch(r'[a-zA-Z0-9._+-]+',name) and name not in {'.','..'},'Unexpected mountpoint name')
    fd=os.open(name,READ,dir_fd=parent)
    try:yield fd
    finally:os.close(fd)
def no_submounts(fd):
    expected=os.readlink('/proc/self/fd/'+str(fd))
    need(expected.startswith('/') and not expected.endswith(' (deleted)'),'Unknown mounted directory path')
    expected=expected.rstrip('/')+'/'
    with open('/proc/self/mountinfo',encoding='ascii') as f:
        for row in f:
            at=row.split()[4]
            path=re.sub(r'\\([0-7]{3})',lambda m:chr(int(m[1],8)),at)
            need(not path.startswith(expected) or path==expected.rstrip('/'),'Recursive mount under the selected root or its shared data')

def inspect_paths(outer,generation,parent,name):
    origin=identity(outer)
    need(identity(generation)[0]==origin[0] and identity(generation)!=origin and
         mount_id(generation)==mount_id(outer),'Generation is not a disjoint directory of admitted volume')
    need(os.fstat(outer).st_uid==os.geteuid() and stat.S_IMODE(os.fstat(generation).st_mode)==0o755,'Untrusted outer or generation mode')
    need(mount_id(parent)!=mount_id(outer),'Mount destination must be on separate trusted initramfs')
    with opendir(parent,name) as dest:
        need(not os.listdir(dest) and mount_id(dest)==mount_id(parent),'Destination already mounted or non-empty')
    no_submounts(generation)
    for n in NAMES:
        with opendir(outer,n) as user,opendir(generation,n) as empty:
            need(mount_id(user)==mount_id(outer) and mount_id(empty)==mount_id(generation),'Unexpected shared/staged submount')
            no_submounts(user);no_submounts(empty)
            need(not os.listdir(empty) and os.fstat(user).st_uid==os.geteuid(),
                 'Staged shared-data location is not an empty placeholder')
def assemble(outer,generation,parent,name):
    """Perform mount assembly ONLY inside trusted private boot/test namespace.

    The caller must pre-attest a private mount namespace; if any step fails it
    must abort that namespace, not attempt switch_root or advertise success.
    """
    inspect_paths(outer,generation,parent,name)
    with opendir(parent,name) as dest:bind_fd(generation,dest)
    with opendir(parent,name) as chosen:
        need(identity(chosen)==identity(generation) and mount_id(chosen)!=mount_id(outer),'Root bind did not land on admitted directory')
        for n in NAMES:
            with opendir(outer,n) as user,opendir(chosen,n) as target:
                bind_fd(user,target)
            with opendir(outer,n) as user,opendir(chosen,n) as visible:
                need(identity(user)==identity(visible) and mount_id(visible)!=mount_id(chosen),'Shared user data bind not attested')
        return os.dup(chosen)
def attest_fsroot(root_line,outer_line,gen):
    """Read-only layout predicate for Linux findmnt's RAW four columns.

    Does NOT accept a filesystem based on st_dev alone. Caller must separately
    attest unique internal GPT UFS userdata, exact volume UUID and boot receipt.
    No flag, A/B, resize, swap or activation is done here.
    """
    need(type(gen) is str and re.fullmatch(r'g-[0-9a-f]{64}',gen),'Unknown generation path')
    r=root_line.split();o=outer_line.split()
    need(len(r)==len(o)==4 and r[0]==o[0] and re.fullmatch(r'[0-9]+:[0-9]+',r[0]),'Root/outer block devices differ')
    need(r[1]==o[1]=='ext4' and o[2]=='/' and
         r[2]=='/.__spacewar_deploy/roots/'+gen and 'rw' in r[3].split(','),
         'Root is not verified ext4 nested generation from true outer volume')
    return tuple(r)

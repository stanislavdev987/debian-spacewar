#!/usr/bin/env python3
"""Offline #12 package application to an inactive clone, never live userdata."""
import email.parser
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess as sp
import tarfile
import tempfile

from payload import META, plan, expected_names, GEN

DEPOT='.spacewar-signed-deposit'
ENV={'PATH':'/usr/bin:/bin','LC_ALL':'C'}
PCONF=r'''
Dir::Etc::main "/dev/null";
Dir::Etc::parts "/.spacewar-signed-deposit/empty";
Dir::Etc::sourcelist "/dev/null";
Dir::Etc::sourceparts "/.spacewar-signed-deposit/empty";
Dir::State::lists "/.spacewar-signed-deposit/lists";
Dir::Cache::archives "/.spacewar-signed-deposit/cache";
Acquire::Retries "0";
Acquire::Languages "none";
APT::Install-Recommends "false";
Dpkg::Use-Pty "false";
'''
MAX_STATUS=16<<20

def need(ok,msg):
    if not ok:raise ValueError(msg)
def read_file(p,maxn,allow_empty=False):
    fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        a=os.fstat(f.fileno())
        need(stat.S_ISREG(a.st_mode) and a.st_nlink==1 and (0 if allow_empty else 1)<=a.st_size<=maxn and
             a.st_uid==os.geteuid() and not a.st_mode&0o022,'Untrusted staged input')
        b=f.read(maxn+1);z=os.fstat(f.fileno())
        need(len(b)==a.st_size and (a.st_ino,a.st_size,a.st_ctime_ns)==(z.st_ino,z.st_size,z.st_ctime_ns),'Input changed')
        return b
def sha(b):return hashlib.sha256(b).hexdigest()
def statuses(root):
    p=email.parser.BytesParser()
    rows={}
    path=root/'var/lib/dpkg/status'
    for row in read_file(path,MAX_STATUS).split(b'\n\n'):
        if not row.strip():continue
        q=p.parsebytes(row)
        k=q['Package'],q['Architecture']
        need(None not in k and k not in rows,'Ambiguous dpkg package status')
        rows[k]=(q['Status'],q['Version'])
    return rows
def no_downgrade(root,want,verified_release):
    known=statuses(root)
    high=root/'var/lib/spacewar/apt/last'
    if os.path.lexists(high):
        words=read_file(high,256).decode('ascii').split()
        need(len(words)==2 and re.fullmatch(r'[0-9]{1,18}',words[0]) and
             re.fullmatch(r'[a-f0-9]{64}',words[1]) and int(words[0])<=int(GEN),
             'A newer or unknown archive generation has already been observed')
        if int(words[0])==int(GEN):
            # sqv implementations serialize the last LF in cleartext slightly
            # differently. Accept only that exact signed content in both known forms.
            canonical=verified_release.removesuffix(b'\n')
            need(words[1] in {sha(canonical),sha(canonical+b'\n')},'Conflicting high-water hash for equal signed generation')
    result={}
    for n,new in want.items():
        records=[(arch,record) for (p,arch),record in known.items() if p==n]
        if not records:result[n]=new;continue
        need(len(records)==1 and records[0][0]=='arm64','Invalid native package architecture')
        live,old=records[0][1]
        need(live=='install ok installed' and old and re.fullmatch(r'[A-Za-z0-9+.~:-]{1,120}',old),
             'An old target package is held, interrupted or unsupported')
        if new==old:continue
        p=sp.run(['/usr/bin/dpkg','--compare-versions',old,'lt',new],env=ENV,timeout=10)
        need(p.returncode==0,'Refusing a downgrade or invalid installed version')
        result[n]=new
    return result
def exact_solver(output,expected):
    unpack,configured={},{}
    name=r'([a-z0-9.+-]+)(?::arm64)?'
    version=r'([A-Za-z0-9+.~:-]{1,120})'
    action_re={
        # apt-pkg RealInstall reports an empty ShortBreaks suffix during
        # temporary dependency reordering. No nonempty broken set is allowed.
        'Inst':re.compile(r'Inst '+name+r'(?: \[[A-Za-z0-9+.~:-]{1,120}\])? \('+version+
                          r' local-deb \[arm64\]\)(?: \[\])?'),
        'Conf':re.compile(r'Conf '+name+r' \('+version+r' local-deb \[arm64\]\)'),
    }
    for line in output.splitlines():
        action=line.partition(' ')[0]
        if action in {'Remv','Purg'}:
            raise ValueError('Offline APT attempted to remove a package')
        if action in action_re:
            m=action_re[action].fullmatch(line)
            rows=unpack if action=='Inst' else configured
            need(m and m[1] not in rows,'Unexpected ARM64 '+action+' solver record')
            rows[m[1]]=m[2]
    need(unpack==configured==expected,'APT planned a different install/configure set')
def rel(n):
    p=PurePosixPath(n.removeprefix('./'))
    need(not p.is_absolute() and '..' not in p.parts,'Unsafe signed DEB member name')
    return p
def clone_path(root,p,allow_missing_parents=False):
    if not p.parts:return root
    parent=(root/Path(*p.parts[:-1])).resolve(strict=not allow_missing_parents)
    need(parent==root or parent.is_relative_to(root),'Package path escaped clone')
    return parent/p.name
def extract_conffiles(deps):
    result=set()
    for f in deps:
        pipe=sp.Popen(['/usr/bin/dpkg-deb','--ctrl-tarfile',f],stdout=sp.PIPE,env=ENV)
        try:
            with tarfile.open(fileobj=pipe.stdout,mode='r|') as t:
                for m in t:
                    name=str(rel(m.name))
                    if m.isdir():continue
                    need(m.isfile() and name in {'conffiles','control'},'Unexpected DEB maintainer program')
                    if name=='conffiles':
                        need(m.size<=32768,'Oversize conffiles record')
                        for line in t.extractfile(m).read().decode('utf-8').splitlines():
                            need(line.startswith('/') and ' ' not in line,'Unexpected conffile record')
                            result.add(rel(line[1:]))
            need(pipe.wait(timeout=25)==0,'DEB control tar extraction failed')
        finally:
            pipe.stdout.close()
            if pipe.poll() is None:pipe.kill();pipe.wait()
    return result
def inherited_conffiles(root,requested):
    parser=email.parser.BytesParser()
    out={}
    wanted={'/'+str(path):path for path in requested}
    for b in read_file(root/'var/lib/dpkg/status',MAX_STATUS).split(b'\n\n'):
        if not b.strip():continue
        field=parser.parsebytes(b)['Conffiles']
        for line in (field or '').splitlines():
            if not line.strip():continue
            fields=line.split()
            n=wanted.get(fields[0])
            if n is None:continue # absent from signed target's conffile list
            md5=None
            if len(fields)==2 and re.fullmatch(r'[a-f0-9]{32}',fields[1]):md5=fields[1]
            # A legacy marker or conflict is conservative: the path was
            # tracked, but there is no reliable claim it is an old default.
            if n in out and out[n]!=md5:out[n]=None
            else:out[n]=md5
    return out
def conffile_state(path):
    data=read_file(path,1<<20,allow_empty=True)
    st=path.lstat()
    attrs=tuple((k,os.getxattr(path,k,follow_symlinks=False)) for k in sorted(os.listxattr(path,follow_symlinks=False)))
    return data,(sha(data),st.st_uid,st.st_gid,stat.S_IMODE(st.st_mode),st.st_mtime_ns,attrs)
def saved_conffiles(root,names):
    keep={}
    prior=inherited_conffiles(root,names)
    for n in names:
        p=clone_path(root,n,allow_missing_parents=True)
        if os.path.lexists(p):
            data,meta=conffile_state(p)
            old=prior.get(n)
            # md5 comes from dpkg only to classify whether the file was locally
            # edited; it confers no source or target authenticity.
            unchanged=(old==hashlib.md5(data,usedforsecurity=False).hexdigest() and
                       not meta[-1] and meta[1:4]==(0,0,0o644))
            if not unchanged:keep[n]=meta
        elif n in prior:
            keep[n]=None # a locally removed conffile must stay absent
    return keep
def sources_ok(deb,root,keep):
    pipe=sp.Popen(['/usr/bin/dpkg-deb','--fsys-tarfile',deb],stdout=sp.PIPE,env=ENV)
    try:
        with tarfile.open(fileobj=pipe.stdout,mode='r|') as t:
            for m in t:
                n=rel(m.name)
                if m.isdir():continue
                dst=clone_path(root,n)
                if n in keep and keep[n] is None:
                    need(not os.path.lexists(dst),'Intentionally absent local conffile reappeared')
                    continue
                st=dst.lstat()
                need((st.st_uid,st.st_gid)==(m.uid,m.gid) or n in keep,'Installed object owner mismatch')
                if m.isfile():
                    f=t.extractfile(m)
                    want=hashlib.file_digest(f,'sha256').hexdigest()
                    if n in keep:
                        wanted=keep[n]
                        _,actual=conffile_state(dst)
                        need(actual==wanted,'Existing user conffile changed')
                    else:
                        need(stat.S_IMODE(st.st_mode)==m.mode and st.st_size==m.size,'Installed object mode/size mismatch')
                        if m.size:
                            need(sha(read_file(dst,32<<20))==want,'Installed object content differs from signed DEB')
                        else:need(stat.S_ISREG(st.st_mode) and st.st_nlink==1,'Not an empty regular file')
                elif m.issym():
                    need(stat.S_ISLNK(st.st_mode) and os.readlink(dst)==m.linkname,'Installed symlink differs')
                else:
                    raise ValueError('Unexpected non-regular signed file type')
        need(pipe.wait(timeout=80)==0,'DEB data extraction failed')
    finally:
        pipe.stdout.close()
        if pipe.poll() is None:pipe.kill();pipe.wait()
def same_package_state(old,new,want):
    names={(n,'arm64') for n in want}
    need({k:v for k,v in old.items() if k not in names}==
         {k:v for k,v in new.items() if k not in names},'Unrelated dpkg package state changed')
    need(all(new.get((n,'arm64'))==('install ok installed',v) for n,v in want.items()),'Target package not wholly configured')
def saved_seal(jail,fd):
    s=os.fstat(fd)
    need(stat.S_ISREG(s.st_mode) and s.st_uid==os.geteuid() and not s.st_mode&0o022 and
         s.st_nlink==1 and s.st_mode&0o100 and jail.is_absolute(),'Jail executable not trusted runtime file')
def apply(root,verified_dir,key,jail):
    """Calls actual offline APT in contained clone; requires already trusted staging API."""
    need(os.geteuid()==0 and root.is_absolute() and root.resolve(strict=True)==root and
         root.name.startswith('.g-') and root.name.endswith('.incoming') and
         root.parent.name=='roots' and root.parent.parent.name=='.__spacewar_deploy'
         and root!=Path('/'),'No direct/live root installation')
    depot=root/DEPOT
    need(not os.path.lexists(depot),'Existing offline deposit; no unsafe overwrite')
    original=statuses(root)
    expected=expected_names()
    meta=[read_file(verified_dir/n,128<<10) for n in META]
    with tempfile.TemporaryDirectory(prefix='sw12authority-') as t:
        files=plan(meta,key,Path(t))
        changes=no_downgrade(root,expected,(Path(t)/'Release').read_bytes())
        depot.mkdir(mode=0o755)
        try:
            for n,(dg,sz) in files.items():
                b=read_file(verified_dir/n,24<<20)
                need(len(b)==sz and sha(b)==dg,'Verified RAM deposit changed')
                dest=depot/n
                dest.write_bytes(b);dest.chmod(0o644)
            for n in ('empty','lists','cache'):(depot/n).mkdir(mode=0o755)
            (depot/'apt.conf').write_text(PCONF);(depot/'apt.conf').chmod(0o644)
            debs=[depot/n for n in files]
            conf=saved_conffiles(root,extract_conffiles(debs))
            f=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            command=os.open(jail,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
            try:
                saved_seal(jail,command)
                def call(which,timeout):
                    result=sp.run([jail,str(f),which],executable=f'/proc/self/fd/{command}',
                        pass_fds=(f,command),text=True,stdin=sp.DEVNULL,stdout=sp.PIPE,
                        stderr=sp.PIPE,env=ENV,timeout=timeout)
                    if result.returncode:
                        raise ValueError('Detached offline APT failed: '+result.stderr[-3500:]+result.stdout[-3500:])
                    return result.stdout
                exact_solver(call('plan',180),changes)
                if changes:call('apply',600)
            finally:os.close(command);os.close(f)
            same_package_state(original,statuses(root),expected)
            for f in debs:sources_ok(f,root,conf)
        finally:
            need(shutil.rmtree.avoids_symlink_attacks,'Cannot remove the private deposit safely')
            shutil.rmtree(depot)
    package_manifest=''.join(f'{x[0]}  {n}\n' for n,x in files.items()).encode()
    return sha(package_manifest)

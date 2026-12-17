"""One explicit local desktop confirmation; only the generation ledger can change."""
import dataclasses,grp,os,pwd,re,socket,stat,struct,subprocess,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import generation as g,runtime_layout as layout

ENV={'PATH':'/usr/bin:/bin','LC_ALL':'C'}
TOP=Path('/run/spacewar-generation/private')
MESSAGE=b'KEEP\n'
BASICS={'format','boot_id','volume','authority','abi','generation','role','receipt_sha256','ledger_serial'}
def need(ok,msg):
    if not ok:raise ValueError(msg)
def cmd(*args):
    return subprocess.check_output(args,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,text=True,env=ENV,timeout=4)
def identity_table(text):
    rows={}
    for line in text.splitlines():
        k,sep,v=line.partition('=')
        need(sep and k not in rows,'Ambiguous local login manager identity')
        rows[k]=v
    return rows
PROPS=('Active','Remote','Type','Class','Desktop','Seat','User','State')

def desktop_sessions(uid,listing,properties,sockets,compositor):
    need(uid>=1000,'An actual local account must keep its own desktop')
    cont=[]
    for row in listing.splitlines():
        if not row.split():continue
        sid=row.split()[0]
        if not re.fullmatch(r'[A-Za-z0-9]{1,24}',sid):continue
        data=identity_table(properties(sid))
        if all(data.get(k)==v for k,v in dict(Active='yes',State='active',Remote='no',Type='wayland',
             Class='user',Seat='seat0',User=str(uid)).items()) and                 data.get('Desktop','').lower() in {'','gnome','gnome-wayland','gnome-classic'}:
            cont.append(sid)
    # Debian GNOME 48 can leave logind Desktop= blank. Matching the actual
    # installed executable and GNOME's uid-scoped Wayland unit is stronger
    # than treating this optional string or a Wayland socket alone as proof.
    need(len(cont)==1 and sockets(uid) and compositor(uid),'No unique active owner GNOME Wayland session')

def real_socket(uid):
    d=Path('/run/user')/str(uid)
    v=d.lstat()
    if not stat.S_ISDIR(v.st_mode) or v.st_uid!=uid or v.st_mode&0o077:return False
    for p in list(d.glob('wayland-*'))[:32]:
        v=p.lstat()
        if stat.S_ISSOCK(v.st_mode) and v.st_uid==uid:return True
    return False

def running_gnome_shell(uid):
    exe=Path('/usr/bin/gnome-shell')
    st=exe.lstat()
    need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022 and st.st_mode&0o111,
         'Installed GNOME compositor missing')
    prefix=f'/user.slice/user-{uid}.slice/user@{uid}.service/'
    suffix='/org.gnome.Shell@wayland.service'
    winners=0
    for p in Path('/proc').iterdir():
        if not p.name.isascii() or not p.name.isdecimal():continue
        try:
            if p.stat().st_uid!=uid or (p/'comm').read_text(encoding='ascii').strip()!='gnome-shell':continue
            ref=(p/'exe').stat()
            if (ref.st_dev,ref.st_ino)!=(st.st_dev,st.st_ino):continue
            cg=(p/'cgroup').read_text(encoding='ascii').splitlines()
            if len(cg)==1 and cg[0].startswith('0::'+prefix) and cg[0].endswith(suffix):
                winners+=1
                if winners>1:return False
        except (OSError,UnicodeError):continue
    return winners==1

def desktop(uid):
    user=pwd.getpwuid(uid)
    need(grp.getgrnam('sudo').gr_gid in os.getgrouplist(user.pw_name,user.pw_gid),'Administrator’s local desktop is required')
    ls=cmd('/usr/bin/loginctl','list-sessions','--no-legend','--no-pager')
    need(len(ls)<=8192 and len(ls.splitlines())<=32,'Ambiguous active sessions')
    descriptor=lambda sid:cmd('/usr/bin/loginctl','show-session',sid,*('--property='+p for p in PROPS))
    desktop_sessions(uid,ls,descriptor,real_socket,running_gnome_shell)

def parse_ticket(raw):
    x=g.decode(raw)
    need(x.keys()==BASICS and x['format']=='spacewar-generation-click-v1','No checked boot-time generation ticket')
    for key,rx in [('boot_id',g.UUID),('volume',g.UUID),('authority',g.HASH),('abi',g.ABI),('generation',g.GEN),
                   ('receipt_sha256',g.HASH)]:g.key(x[key],rx)
    need(type(x['ledger_serial']) is int and 0<x['ledger_serial']<2**32-1 and x['role']=='candidate','No pending candidate')
    return x

def complete(raw,uid,boot_id,outerfd,*,check_layout,check_desktop):
    x=parse_ticket(raw)
    need(x['boot_id']==boot_id,'Old acceptance cannot authorize another reboot')
    check_layout(x['generation'],x['volume'],x['abi'])
    check_desktop(uid)
    ticket=g.BootTicket(**{k:x[k] for k in ('generation','role','receipt_sha256','boot_id','ledger_serial')})
    # Explicit choice from the actual logged-in owner, not inference that GPU,
    # physical scanout or unrelated hardware passed. Does not mark ABL B.
    with g.Selector(outerfd,x['volume'],x['authority'],x['abi']) as selector:
        selector.healthy(ticket,g.Health(ticket.generation,ticket.boot_id,True,True,True))

def main():
    if os.geteuid()!=0 or len(sys.argv)!=1:return 1
    with socket.socket(fileno=os.dup(0)) as link:
        link.settimeout(3)
        _pid,uid,_gid=struct.unpack('3i',link.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        try:
            request=bytearray()
            while len(request)<=len(MESSAGE):
                chunk=link.recv(len(MESSAGE)+1-len(request))
                if not chunk:break
                request.extend(chunk)
            need(request==MESSAGE,'Unsupported acceptance request')
            f=os.open(TOP,os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY|os.O_CLOEXEC)
            try:
                s=os.fstat(f)
                need(s.st_uid==0 and stat.S_IMODE(s.st_mode)==0o700,'Runtime witness directory not private')
                raw=g.read(f,'ticket.json',s.st_dev,0,4096,0o600)
            finally:os.close(f)
            of=os.open(layout.OUTER,os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY|os.O_CLOEXEC)
            try:
                current=Path('/proc/sys/kernel/random/boot_id').read_text(encoding='ascii').strip()
                complete(raw,uid,current,of,check_layout=layout.physical_layout,check_desktop=desktop)
            finally:os.close(of)
            link.sendall(b'KEPT\n');return 0
        except (ValueError,OSError,KeyError,subprocess.SubprocessError):
            try:link.sendall(b'REFUSED\n')
            except OSError:pass
            return 1
if __name__=='__main__':raise SystemExit(main())

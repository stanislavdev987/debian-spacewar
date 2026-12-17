"""Put scoped GNOME acceptance tooling in trusted volatile /run at boot."""
import os,stat
from pathlib import Path
import generation as g

TOOL='spacewar-generation'
SOCKET=b'''[Socket]
ListenStream=/run/spacewar-generation/accept.sock
SocketMode=0666
Accept=yes
MaxConnections=4
'''
SERVICE=b'''[Service]
Type=oneshot
StandardInput=socket
StandardOutput=socket
StandardError=journal
ExecStart=/usr/bin/python3 -I /run/spacewar-generation/private/accept_guard.py
TimeoutStartSec=20
NoNewPrivileges=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_UNIX
'''

DESKTOP=b'''[Desktop Entry]
Type=Application
Name=Keep This Debian Version
Name[ru]=\xd0\x9e\xd1\x81\xd1\x82\xd0\xb0\xd0\xb2\xd0\xb8\xd1\x82\xd1\x8c \xd1\x8d\xd1\x82\xd1\x83 \xd0\xb2\xd0\xb5\xd1\x80\xd1\x81\xd0\xb8\xd1\x8e Debian
Exec=/usr/bin/python3 -I /run/spacewar-generation/accept_ui.py
TryExec=/usr/bin/python3
Icon=emblem-ok-symbolic
OnlyShowIn=GNOME;
Terminal=false
'''
# No persistent policy daemon or D-Bus service is installed in original Debian.
def populate(path,ticket,volume,authority,abi,code):
    need=lambda ok,msg:g.need(ok,msg)
    need(type(ticket) is g.BootTicket and ticket.role=='candidate','No candidate owns user acceptance')
    need(path==Path('/run') and code==Path('/usr/lib/spacewar-cumulative'),'Only trusted PID1 runtime paths')
    top=path/TOOL
    top.mkdir(mode=0o755)
    private=top/'private';private.mkdir(mode=0o700)
    row=g.canonical(dict(format='spacewar-generation-click-v1',volume=volume,authority=authority,abi=abi,
                         **ticket.__dict__))
    def write(out,data,mode):
        fd=os.open(out,os.O_WRONLY|os.O_NOFOLLOW|os.O_EXCL|os.O_CREAT|os.O_CLOEXEC,mode)
        with os.fdopen(fd,'wb') as f:os.fchmod(f.fileno(),mode);f.write(data)
    for n in ('generation.py','runtime_layout.py','mount_generation.py','accept_guard.py','accept_ui.py'):
        lib=code/n;s=lib.lstat()
        need(stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1 and not s.st_mode&0o022 and
             0<s.st_size<=48<<10,'Immutable runtime acceptance source missing')
        write((top if n=='accept_ui.py' else private)/n,lib.read_bytes(),0o644)
    write(private/'ticket.json',row,0o600)
    units=path/'systemd/system';units.mkdir(mode=0o755,parents=True,exist_ok=True)
    sockets=units/'sockets.target.wants';sockets.mkdir(exist_ok=True,mode=0o755)
    write(units/(TOOL+'.socket'),SOCKET,0o644)
    write(units/(TOOL+'@.service'),SERVICE,0o644)
    (sockets/(TOOL+'.socket')).symlink_to('../'+TOOL+'.socket')

def install_desktop(root):
    """Add one local chooser to this staged candidate only, never touch source."""
    mount=root.stat().st_dev
    for parts in (('etc','xdg','autostart'),('usr','local','share','applications')):
        path=root
        for n in parts:
            path/=n
            path.mkdir(mode=0o755,exist_ok=True)
            st=path.lstat()
            g.need(stat.S_ISDIR(st.st_mode) and st.st_uid==0 and st.st_dev==mount and not st.st_mode&0o022,
                   'Unsafe staged desktop launcher container')
        new=path/'spacewar-keep-generation.desktop'
        if os.path.lexists(new):
            st=new.lstat()
            g.need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and
                   stat.S_IMODE(st.st_mode)==0o644 and new.read_bytes()==DESKTOP,'A local desktop launcher already differs')
        else:
            fd=os.open(new,os.O_WRONLY|os.O_NOFOLLOW|os.O_EXCL|os.O_CREAT|os.O_CLOEXEC,0o644)
            with os.fdopen(fd,'wb') as f:
                os.fchmod(f.fileno(),0o644)
                f.write(DESKTOP);f.flush();os.fsync(f.fileno())

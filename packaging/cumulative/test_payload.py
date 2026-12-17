#!/usr/bin/env python3
import fcntl,os,runpy,tempfile,tarfile
from pathlib import Path
m=runpy.run_path(str(Path(__file__).with_name('payload.py')))
src=Path(os.environ['SPACEWAR_CURRENT_SIGNED'])
key=(src/'archive-key.asc').read_bytes()
meta=[(src/n).read_bytes() for n in m['META']]
assert os.geteuid()==0 and os.environ.get('SPACEWAR_DISPOSABLE_NAMESPACE')=='yes'
def make(dst):
    with tempfile.TemporaryDirectory() as t:
        q=m['plan'](meta,key,Path(t))
        with tarfile.open(src/'apt-state.tar','r:') as z,dst.open('xb') as fp:
            fp.write(m['HEADER'].pack(m['MAGIC'],*[len(x) for x in meta]))
            for x in meta:fp.write(x)
            for n,(sha,sz) in q.items():
                i=z.getmember('pool/main/'+n);assert i.isfile() and i.size==sz
                b=z.extractfile(i).read();assert len(b)==sz and m['h'](b)==sha;fp.write(b)
        return q
with tempfile.TemporaryDirectory(prefix='spacewar-payload-test-') as t:
    ram=Path(t)/'ram';ram.mkdir(mode=0o700)
    cmd=__import__('subprocess')
    cmd.run(['mount','-t','tmpfs','-o','mode=0700,size=85m','tmpfs',ram],check=True)
    try:
        capsule=Path(t)/'whole-12';members=make(capsule);capsule.chmod(0o600)
        assert len(members)==13 and capsule.stat().st_size>15*(1<<20)
        def consume(p,public=key):
            with p.open('rb') as fp:return m['consume'](fp.fileno(),ram,public)
        def reject(fn):
            try:fn()
            except (ValueError,OSError):pass
            else:raise AssertionError('untrusted stage accepted')
            assert not list(ram.iterdir())
        reject(lambda:consume(capsule,key+b'\n'))
        corrupted=Path(t)/'corrupt'
        corrupted.write_bytes(capsule.read_bytes()+b'\0')
        reject(lambda:consume(corrupted))
        with corrupted.open('r+b') as f:
            f.truncate(capsule.stat().st_size)
            f.seek(-1,os.SEEK_END);b=f.read(1);f.seek(-1,os.SEEK_END);f.write(bytes([b[0]^0xff]))
        reject(lambda:consume(corrupted))
        wrong=bytearray(capsule.read_bytes());wrong[m['HEADER'].size+1]^=1
        corrupted.write_bytes(wrong)
        reject(lambda:consume(corrupted))
        with tempfile.TemporaryDirectory() as k:
            reject(lambda:m['plan'](meta,key,Path(k),now=1))
        fd=os.memfd_create('qa-only-fixture',os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING)
        try:
            os.fchmod(fd,0o600)
            data=capsule.read_bytes()
            assert os.write(fd,data)==len(data)
            fcntl.fcntl(fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_WRITE|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_SEAL)
            stage=m['consume'](fd,ram,key)
        finally:os.close(fd)
        assert {p.name for p in stage.iterdir()}==set(members)|set(m['META'])
        for n,(sha,sz) in members.items():
            b=(stage/n).read_bytes();assert len(b)==sz and m['h'](b)==sha
        try:consume(capsule)
        except ValueError:pass
        else:raise AssertionError('stage replaced')
        print('SPACEWAR_FULL13_SIGNED_BASE_INDEPENDENT_RAM_IMPORT_OK',capsule.stat().st_size,m['h'](capsule.read_bytes()))
    finally:
        cmd.run(['umount',ram],check=True)

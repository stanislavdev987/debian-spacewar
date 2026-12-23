#!/usr/bin/python3 -IB
# SPDX-License-Identifier: MIT
"""Real APT -> Post-Invoke -> systemd service, inside a disposable Debian 13 only.

Usage: test-apt-hook.py SOURCE_DIR. The hooks, postinst, unit and spacewar-boot
are the shipped files. Only ab.py and spacewar-confirm-boot are stubs: enable()
takes the real exclusive() and checks the locks. No partition code is installed.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

UNIT = 'spacewar-auto-enable-ab.service'
TIMER = 'spacewar-r3-stage.timer'
STATE = Path('/var/lib/spacewar-r3')
LOG = Path('/var/lib/spacewar-hook-test')
CONF = Path('/etc/apt/apt.conf.d/zz-hook-test')
DROPIN = Path('/etc/systemd/system')/(UNIT+'.d')/'test.conf'
LOCKS = ('/var/lib/dpkg/lock-frontend', '/var/lib/dpkg/lock', '/var/lib/apt/lists/lock')

# Runs as an APT hook after 90/91: APT must still own the frontend lock while the
# service is already waiting. A blocking "systemctl start" could never get here.
PROBE = '''import fcntl, subprocess, sys, time
from pathlib import Path
def busy():
    with open('/var/lib/dpkg/lock-frontend', 'a') as f:
        try: fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: return True
    return False
log = Path('/var/lib/spacewar-hook-test')
state = ''
for _ in range(8):
    state = subprocess.run(['systemctl', 'show', '-p', 'ActiveState', '--value', 'UNIT'],
                           capture_output=True, text=True).stdout.strip()
    if state == 'activating': break
    time.sleep(.5)
time.sleep(float((log/'hold').read_text()))
(log/'probe').write_text(f'{state} {busy()} {time.monotonic()}')
'''.replace('UNIT', UNIT)

AB = '''import fcntl, os, subprocess, sys, time
from pathlib import Path
LOCKS = %r
def enable(m, v):
    with m['exclusive']():
        for path in LOCKS:  # another process must see every lock taken
            code = ('import fcntl,sys\\nf=open(sys.argv[1],"a")\\ntry: fcntl.lockf(f,fcntl.LOCK_EX|fcntl.LOCK_NB)\\n'
                    'except BlockingIOError: sys.exit(7)')
            if subprocess.run([sys.executable, '-c', code, path]).returncode != 7:
                raise ValueError('lock is not held: '+path)
        with open('/var/lib/spacewar-hook-test/calls', 'a') as f:
            f.write(f'{time.monotonic()}\\n')
        Path('/var/lib/spacewar-r3/enable-ab').write_text('stub')
''' % (LOCKS,)


def need(ok, message):
    if not ok:
        raise SystemExit('FAIL: '+message)


def run(*args, ok=True):
    r = subprocess.run([str(a) for a in args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    need(not ok or r.returncode == 0, f'{args}: {r.returncode}\n{r.stdout}')
    return r


def put(path, text, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)


def package(tmp, name, version, src=None):
    tree = tmp/f'{name}-{version}'
    put(tree/'DEBIAN/control', f'Package: {name}\nVersion: {version}\nArchitecture: all\n'
        'Maintainer: test <test@example.invalid>\nDescription: hook test fixture\n')
    if src:
        for file, dest, mode in (
                ('spacewar-boot-manager.postinst', 'DEBIAN/postinst', 0o755),
                ('spacewar-boot', 'usr/sbin/spacewar-boot', 0o755),
                ('90spacewar-stage-boot', 'etc/apt/apt.conf.d/90spacewar-stage-boot', 0o644),
                ('91spacewar-auto-enable-ab', 'etc/apt/apt.conf.d/91spacewar-auto-enable-ab', 0o644),
                (UNIT, 'usr/lib/systemd/system/'+UNIT, 0o644),
                ('spacewar-r3-stage.service', 'usr/lib/systemd/system/spacewar-r3-stage.service', 0o644),
                (TIMER, 'usr/lib/systemd/system/'+TIMER, 0o644)):
            put(tree/dest, (src/file).read_text(), mode)
        put(tree/'usr/lib/spacewar/bootkit/ab.py', AB)
        put(tree/'usr/sbin/spacewar-confirm-boot', 'class Refused(RuntimeError): pass\n', 0o755)
    deb = tmp/f'{name}_{version}_all.deb'
    run('dpkg-deb', '--root-owner-group', '-b', tree, deb)
    return deb


def apt(*args):
    (LOG/'probe').unlink(missing_ok=True)
    out = run('apt-get', '-y', '-o', 'Dpkg::Use-Pty=0', *args).stdout
    need('hook-test-canary' in out, 'DPkg::Post-Invoke did not run\n'+out)
    state, busy, stamp = (LOG/'probe').read_text().split()
    return state, busy == 'True', float(stamp)


def settled():
    for _ in range(120):
        show = dict(line.split('=', 1) for line in
                    run('systemctl', 'show', '-p', 'ActiveState', '-p', 'Result', UNIT).stdout.split())
        if show['ActiveState'] in ('inactive', 'failed'):
            return show['ActiveState'], show['Result']
        time.sleep(.5)
    need(False, 'service did not finish')


def journal():
    return run('journalctl', '--no-pager', '-o', 'cat', '-u', UNIT).stdout


def calls():
    path = LOG/'calls'
    return [float(x) for x in path.read_text().split()] if path.exists() else []


def waited(result, what):
    state, busy, stamp = result
    need(busy, what+': APT did not hold its lock during Post-Invoke')
    need(state == 'activating', what+': service was not started from APT without blocking: '+state)
    return stamp


def test(src, tmp):
    boot = package(tmp, 'spacewar-boot-manager', 1, src)
    boot2 = package(tmp, 'spacewar-boot-manager', 2, src)
    other = package(tmp, 'hook-test-other', 1)
    LOG.mkdir()
    (LOG/'hold').write_text('4')
    put(tmp/'probe.py', PROBE)
    put(CONF, 'DPkg::Post-Invoke-Success { "touch /var/lib/spacewar-hook-test/wrong-name"; };\n'
        f'DPkg::Post-Invoke {{ "echo hook-test-canary; {sys.executable} -IB {tmp}/probe.py"; }};\n')

    apt('install', boot)
    need(not (LOG/'wrong-name').exists(), 'APT ran DPkg::Post-Invoke-Success')
    need(run('systemctl', 'try-start', TIMER, ok=False).returncode != 0, 'systemctl try-start exists')
    need(settled()[1] == 'success' and not calls(), 'unconfirmed system was enrolled')
    print('OK 1: DPkg::Post-Invoke runs, Post-Invoke-Success does not; unconfirmed R3 is left alone', flush=True)

    # A package without maintainer scripts: only Post-Invoke can start the service.
    put(STATE/'confirmed', 'x')
    put(STATE/'seed.img', 'x')
    released = waited(apt('install', other), 'Post-Invoke')
    need(settled() == ('inactive', 'success'), 'enrollment failed\n'+journal())
    need(len(calls()) == 1 and calls()[0] > released, 'enable-ab did not run once after the locks were released')
    need(run('systemctl', 'is-active', TIMER).stdout.strip() == 'active', 'timer not started')
    print('OK 2: Post-Invoke queued the service, it waited for APT, enable-ab ran once', flush=True)

    waited(apt('install', '--reinstall', other), 'reinstall')
    need(settled() == ('inactive', 'success'), 'second run failed\n'+journal())
    waited(apt('install', boot2), 'upgrade')
    need(settled() == ('inactive', 'success'), 'run after upgrade failed\n'+journal())
    jobs = [subprocess.Popen(['systemctl', 'start', UNIT]) for _ in range(3)]
    need(all(job.wait() == 0 for job in jobs), 'parallel starts failed\n'+journal())
    need(settled() == ('inactive', 'success') and len(calls()) == 1, 'enable-ab was repeated')
    print('OK 3: reinstall, upgrade and parallel starts are safe, enable-ab still ran once', flush=True)

    # First installation: APT has not read hook 91 yet, so the postinst is alone.
    run('apt-get', '-y', 'purge', 'spacewar-boot-manager')
    settled()
    (STATE/'enable-ab').unlink()
    (LOG/'calls').unlink()
    released = waited(apt('install', boot), 'postinst')
    need(settled() == ('inactive', 'success') and len(calls()) == 1 and calls()[0] > released,
         'postinst path failed\n'+journal())
    print('OK 4: the first installation enrolls through postinst', flush=True)

    (STATE/'enable-ab').unlink()
    put(DROPIN, '[Service]\nExecStart=\nExecStart=/usr/sbin/spacewar-boot enable-ab --wait=5\n')
    (LOG/'hold').write_text('15')
    run('systemctl', 'daemon-reload')
    waited(apt('install', '--reinstall', other), 'timeout')  # apt() requires exit status 0
    need(settled() == ('failed', 'exit-code'), 'service did not report the timeout')
    need('Истекло ожидание блокировок APT/dpkg (5 с): /var/lib/dpkg/lock-frontend' in journal(),
         'no timeout reason in the journal\n'+journal())
    need(len(calls()) == 1 and not (STATE/'enable-ab').exists(), 'enable-ab ran without the locks')
    print('OK 5: timeout leaves APT successful and its reason in the journal', flush=True)

    DROPIN.unlink()
    (LOG/'hold').write_text('4')
    run('systemctl', 'daemon-reload')
    waited(apt('install', '--reinstall', other), 'retry')
    need(settled() == ('inactive', 'success') and len(calls()) == 2, 'no recovery\n'+journal())
    print('OK 6: the next APT run recovers from the timeout', flush=True)


if __name__ == '__main__':
    need(os.environ.get('SPACEWAR_DISPOSABLE') == '1' and os.getuid() == 0 and
         not os.path.lexists('/etc/spacewar-release') and not STATE.exists() and
         Path('/etc/debian_version').read_text().startswith('13') and Path('/run/systemd/system').is_dir(),
         'only for root in a disposable Debian 13 with systemd')
    with tempfile.TemporaryDirectory(prefix='hook-', dir='/var/tmp') as work:
        Path(work).chmod(0o755)
        test(Path(sys.argv[1]).resolve(), Path(work))
    (LOG/'result').write_text('OK\n')
    print('SPACEWAR_APT_HOOK_OK', flush=True)

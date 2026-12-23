#!/usr/bin/python3 -IB
# SPDX-License-Identifier: MIT
"""Проверки формата, DEB, журнала, ошибок чтения и записи. Только файлы."""
import hashlib
import os
from pathlib import Path
import re
import runpy
import shlex
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
B = runpy.run_path(str(REPO/'boot/bootimg.py'))
U = runpy.run_path(str(HERE/'spacewar-boot'))
Bundle = U['Bundle']
plan = U['plan']
abi3, abi4 = '7.2.9-spacewar3', '7.2.9-spacewar4'
LIMIT = 1 << 20  # smaller, disposable file; production constant remains 96 MiB


def digest(x):
    return hashlib.sha256(x).hexdigest()


def manifest(directory, files, name):
    (directory/name).write_text(''.join(digest(p.read_bytes())+'  '+str(p.relative_to(directory))+'\n'
                                       for p in files))


def fixture(root, abi):
    """Exercise production packagers with deliberately non-bootable format fixtures."""
    kernel = root/'kernel'
    boot = root/'out'
    pkgs = root/('v'+abi.rsplit('spacewar', 1)[1])
    for folder in (boot, kernel, pkgs):
        folder.mkdir(parents=True, exist_ok=True)
    raw = bytearray(8192)
    struct.pack_into('<Q', raw, 16, 12288)
    raw[56:60] = b'ARM\x64'
    raw += b'Linux version '+abi.encode()+b' '
    if abi == abi4:
        raw += bytes(range(255))*3
    z = B['compress'](raw)
    dtb = b'nothing,spacewar\0qcom,sm7325\0'
    dtb = struct.pack('>II', 0xd00dfeed, 8+len(dtb))+dtb
    (kernel/'Image.gz').write_bytes(z)
    (kernel/'spacewar.dtb').write_bytes(dtb)
    (kernel/'spacewar.dts').write_text('/* format test only */\n')
    (kernel/'kernel.release').write_text(abi+'\n')
    conf = {}
    for row in (REPO/'kernel/check-config').read_text().splitlines():
        if row.startswith('require '):
            _, flag, *names = shlex.split(row)
            for name in names:
                conf[name] = 'm' if flag == '[ym]' else flag
    (kernel/'kernel.config').write_text(''.join('CONFIG_'+k+'='+v+'\n' for k,v in conf.items()))
    mods = kernel/'modules/lib/modules'/abi
    (mods/'kernel').mkdir(parents=True)
    mod = bytes(18)+b'\xb7\x00vermagic='+abi.encode()+b' test\n~Module signature appended~\n'
    (mods/'kernel/one.ko').write_bytes(mod)
    (mods/'modules.dep').write_text('kernel/one.ko:\n')
    manifest(kernel, [p for p in kernel.rglob('*') if p.is_file() and p.name != 'MANIFEST.sha256'],
             'MANIFEST.sha256')
    rd = B['initrd']('internal', b'not a real executable', {'one': mod})
    cmd = B['CMDLINE']+' spacewar.mode=internal spacewar.kver='+abi+' root=LABEL=SPACEDEB13 rw rootfstype=ext4'
    img = B['boot_image'](B['kernel_dtb'](z,dtb), rd, dtb, cmd)
    (boot/'boot.img').write_bytes(img)
    (boot/'initrd-internal.gz').write_bytes(rd)
    manifest(boot, [boot/'boot.img', boot/'initrd-internal.gz'], 'SHA256SUMS.boot')
    for path,args in [('kernel/package.sh',[kernel,pkgs]), ('boot/package.sh',[kernel,boot,pkgs]),
                      ('packaging/boot/package.sh',[kernel,boot,pkgs])]:
        subprocess.run(['bash',REPO/path,*args], stdout=subprocess.PIPE, check=True)
    return pkgs


class Updates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.installed = cls.root/'installed'
        cls.lists = {}
        for abi in (abi3,abi4):
            packages = fixture(cls.root,abi)
            index = []
            for pkg in sorted(packages.glob('*.deb')):
                index.append(subprocess.check_output(['dpkg-deb', '-f', pkg]).rstrip())
                subprocess.run(['dpkg-deb', '-x', pkg, cls.installed], check=True)
            cls.lists[abi] = b'\n\n'.join(index)+b'\n\n'
        cls.a = Bundle(cls.installed, abi3).verify()
        cls.b = Bundle(cls.installed, abi4).verify()
        cls.initial = {'good': cls.a.ident, 'pending': None, 'previous': None}
        cls.trial, _ = plan('activate', cls.initial, cls.a.ident, cls.a.ident, cls.b.ident)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.directory = Path(self.work.name)/'state'
        self.f = tempfile.TemporaryFile(dir=self.work.name)
        self.addCleanup(self.f.close)
        self.fd = self.f.fileno()
        self.g = U['apply'].__globals__
        fixture_limits = patch.dict(self.g, {'LIMIT': LIMIT})
        fixture_limits.start()
        self.addCleanup(fixture_limits.stop)
        self.swap(self.a)

    def swap(self, bundle):
        os.pwrite(self.fd, bundle.blob.ljust(LIMIT,b'\0'), 0)
        os.fsync(self.fd)

    def test_debs(self):
        for abi, idx in self.lists.items():
            self.assertEqual(len(re.findall(b'^Package:',idx,re.M)),8)
            version = abi.replace('-spacewar','+spacewar')+'-2'
            for name in ('spacewar-initramfs','linux-image-spacewar','linux-dtb-spacewar','spacewar-boot'):
                self.assertIn(('Package: '+name+'-'+abi+'\n').encode(),idx)
                self.assertIn((name+'-'+abi+' (= '+version+')').encode(),idx)
            for deb in (self.root/('v'+abi[-1])).glob('*.deb'):
                with tempfile.TemporaryDirectory() as tmp:
                    subprocess.run(['dpkg-deb','-e',deb,tmp],check=True)
                    allowed = {'control', 'conffiles'}
                    if deb.name.startswith('spacewar-boot-manager_'):
                        allowed.add('postinst')
                        postinst = Path(tmp) / 'postinst'
                        self.assertTrue(postinst.is_file() and os.access(postinst, os.X_OK))
                        self.assertIn('spacewar-auto-enable-ab', postinst.read_text())
                        self.assertEqual((Path(tmp)/'conffiles').read_text().splitlines(),
                                         ['/etc/apt/apt.conf.d/90spacewar-retain-kernels',
                                          '/etc/apt/apt.conf.d/90spacewar-stage-boot'])
                    self.assertLessEqual({p.name for p in Path(tmp).iterdir()}, allowed)
        self.assertEqual((self.installed/'usr/lib/spacewar-initramfs/candidate').read_text().strip(),abi4)
        self.assertFalse((self.installed/'usr/lib/spacewar/bootkit/trial-r3.py').exists())
        unit = self.installed/'usr/lib/systemd/system/spacewar-auto-enable-ab.service'
        self.assertRegex(unit.read_text(), r'(?m)^ExecStart=/usr/sbin/spacewar-boot enable-ab --wait=[1-9][0-9]*$')
        for name in ('90spacewar-stage-boot', '91spacewar-auto-enable-ab'):
            hook = (self.installed/'etc/apt/apt.conf.d'/name).read_text()
            self.assertRegex(hook, r'(?m)^DPkg::Post-Invoke \{$')
            self.assertIn('systemctl start --no-block '+unit.name, hook)
        self.a.verify()
        self.b.verify()
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)/'apt.conf'
            (Path(tmp)/'parts').mkdir()
            cfg.write_text('Dir::Etc::parts "'+tmp+'/parts";\n'+(HERE/'retention.conf').read_text())
            dumped = subprocess.check_output(['apt-config','dump'], env={**os.environ,'APT_CONFIG':str(cfg)})
            self.assertEqual(dumped.count(b'APT::NeverAutoRemove:: "^'),4)

    def test_signed_index_binding(self):
        packages = b''.join(self.lists.values())
        release = 'Suite: trixie-spacewar\nSHA256:\n '+digest(packages)+' '+str(len(packages))+' main/binary-arm64/Packages\n'
        for b in (self.a, self.b):
            i = U['index_identity'](release, packages, b.abi)
            self.assertEqual(i,b.ident)
            b.verify(i)
        for corrupt in (b'',packages+b'A', packages[:-1]):
            with self.assertRaises(ValueError):
                U['index_identity'](release,corrupt,abi4)
        with self.assertRaises(ValueError):
            self.b.verify(self.a.ident)

    def test_data_tamper(self):
        for item in (self.b.path/'firmware-debian.lock',self.b.path/'firmware-tree.lock',
                     self.b.dtb,self.b.ram,self.b.kernel,self.b.config,self.b.img,self.b.manifest,
                     self.b.modules/'modules.dep',self.b.modules/'kernel/one.ko'):
            saved = item.read_bytes()
            try:
                item.write_bytes(saved+b'X')
                with self.assertRaises(ValueError,msg=str(item)):
                    self.b.verify(self.b.ident)
            finally:
                item.write_bytes(saved)
        self.b.verify()

    def test_path_checks(self):
        for bad in ('../bad','7.2.9-spacewar0',abi3+'/xx',abi4+'\n'):
            with self.assertRaises(ValueError):
                Bundle(self.installed, bad)
        extra = self.b.modules/'untrusted.ko'
        extra.symlink_to('kernel/one.ko')
        try:
            with self.assertRaises(ValueError):
                self.b.verify()
        finally:
            extra.unlink()

    def test_transition_and_rollback(self):
        U['apply'](self.fd,self.directory,self.trial,self.a,self.b)
        self.assertTrue(U['matches'](U['read_medium'](self.fd),self.b))
        self.assertEqual(U['read_state'](self.directory),self.trial)
        with self.assertRaises(ValueError):
            plan('accept',self.trial,self.a.ident,self.b.ident)
        accepted,_ = plan('accept',self.trial,self.b.ident,self.b.ident)
        self.assertEqual(accepted['previous'],self.a.ident)
        back,target = plan('rollback',accepted,self.b.ident,self.b.ident)
        self.assertEqual(target,self.a.ident)
        U['apply'](self.fd,self.directory,back,self.b,self.a)
        self.assertTrue(U['matches'](U['read_medium'](self.fd),self.a))
        self.assertEqual(plan('accept',back,self.a.ident,self.a.ident)[0]['good'],self.a.ident)

    def test_cancel_before_boot(self):
        self.swap(self.b)
        after,target = plan('rollback',self.trial,self.a.ident,self.b.ident)
        self.assertEqual(target,self.a.ident)
        U['apply'](self.fd,self.directory,after,self.b,self.a)
        self.assertEqual(U['read_state'](self.directory),self.initial)
        self.assertTrue(U['matches'](U['read_medium'](self.fd),self.a))

    def test_reject_bad_state(self):
        for state,r,a,new in ((self.initial,self.a,self.a,self.a), (self.initial,self.a,self.b,self.b),
                              (self.trial,self.a,self.b,self.b), (self.trial,self.b,self.b,self.a)):
            with self.assertRaises(ValueError):
                plan('activate',state,r.ident,a.ident,new.ident)
        with self.assertRaises(ValueError):
            plan('rollback',self.initial,self.a.ident,self.a.ident)
        self.directory.mkdir()
        (self.directory/'state.json').write_text('{"x":0}')
        with self.assertRaises(ValueError):
            U['read_state'](self.directory)

    def test_interrupted_journal(self):
        with patch('os.fsync',side_effect=OSError('ENOSPC')):
            with self.assertRaises(OSError):
                U['apply'](self.fd,self.directory,self.trial,self.a,self.b)
        self.assertTrue(U['matches'](U['read_medium'](self.fd),self.a))

    def test_wrong_image_and_unknown_tail(self):
        for pos in (0,LIMIT-1):
            self.swap(self.a)
            os.pwrite(self.fd,b'?',pos)
            before = U['read_medium'](self.fd)
            with self.assertRaises(ValueError):
                U['replace'](self.fd,self.a,self.b)
            self.assertEqual(U['read_medium'](self.fd),before)

    def test_short_write_repaired(self):
        write = os.pwrite
        attempts = []
        def first_short(fd,data,offset):
            attempts.append(1)
            return write(fd, data[:1024] if len(attempts)==1 else data, offset)
        with patch('os.pwrite',first_short):
            with self.assertRaisesRegex(RuntimeError,'восстановлен'):
                U['replace'](self.fd,self.a,self.b)
        self.assertTrue(U['matches'](U['read_medium'](self.fd),self.a))
        self.assertEqual(len(attempts),2)

    def test_failure_after_write(self):
        flush = os.fsync
        calls = []
        def failed(fd):
            calls.append(1)
            if len(calls)==1:
                raise OSError('IO error')
            flush(fd)
        with patch('os.fsync',failed):
            with self.assertRaisesRegex(RuntimeError,'восстановлен'):
                U['replace'](self.fd,self.a,self.b)
        self.assertTrue(U['matches'](U['read_medium'](self.fd),self.a))
        with patch('os.pwrite',side_effect=OSError('unrecoverable')):
            with self.assertRaisesRegex(RuntimeError,'КРИТИЧНО'):
                U['replace'](self.fd,self.a,self.b)

    def test_readback_corruption(self):
        read = U['read_medium']
        calls = []
        def corrupt(fd):
            calls.append(1)
            return bytes(LIMIT) if len(calls)==2 else read(fd)
        with patch.dict(self.g,{'read_medium':corrupt}):
            with self.assertRaisesRegex(RuntimeError,'восстановлен'):
                U['replace'](self.fd,self.a,self.b)
        self.assertTrue(U['matches'](read(self.fd),self.a))

    def test_different_board_cli(self):
        with patch('os.uname') as uname, patch.dict(self.g,{'boot_device':unittest.mock.Mock()}):
            uname.return_value.machine = 'x86_64'
            with self.assertRaises(ValueError):
                U['live']()
            self.g['boot_device'].assert_not_called()

    def test_failed_confirmation_check(self):
        with patch('os.uname') as uname, patch('os.geteuid',return_value=0), patch.dict(
                self.g,{'boot_device':unittest.mock.Mock(),'run':unittest.mock.Mock(return_value=b'')}):
            uname.return_value.machine = 'aarch64'
            with self.assertRaises(ValueError):
                U['live']()
            self.g['run'].assert_called_once_with('/usr/sbin/spacewar-confirm-boot','--check-successful')
            self.g['boot_device'].assert_not_called()

    def test_power_gate(self):
        with patch.dict(self.g, {'Path':lambda path:Path(self.work.name)}):
            with self.assertRaises(ValueError):
                U['power']()
            battery = Path(self.work.name)/'battery'
            battery.mkdir()
            for name,value in {'type':'Battery','present':'1','voltage_now':'4010000','capacity':'70','temp':'280','health':'Good'}.items():
                (battery/name).write_text(value)
            U['power']()
            for name,value in (('capacity','15'),('temp','430'),('health','Unknown'),('present','0'),('voltage_now','4700000')):
                p = battery/name
                old = p.read_text()
                p.write_text(value)
                with self.assertRaises(ValueError):
                    U['power']()
                p.write_text(old)

    def test_layout_rejection(self):
        for pos in (0,36,64,576,1644,4096,len(self.b.blob)-1):
            data = bytearray(self.b.blob)
            data[pos] ^= 1
            with self.assertRaises(ValueError):
                U['layout'](bytes(data),self.b.kernel.read_bytes(),self.b.dtb.read_bytes(),
                            self.b.ram.read_bytes(),abi4)


if __name__ == '__main__':
    unittest.main(verbosity=2)

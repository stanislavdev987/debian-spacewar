#!/usr/bin/env python3
"""Не использует устройство, Qualcomm firmware, пароль пользователя или сеть."""
import argparse
import contextlib
import io
import os
import re
from pathlib import Path
import runpy
from types import SimpleNamespace
import subprocess as sp
import tarfile
import tempfile
import unittest
from unittest.mock import patch

P=Path(__file__).with_name('prepare.py').resolve()
M=runpy.run_path(str(P))
G=M['make'].__globals__

class Common(unittest.TestCase):
    def setUp(self):
        stack=self.enterContext(contextlib.ExitStack())
        self.d=Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='spacewar-tests-')))
        self.env={**os.environ,'LC_ALL':'C'}
        self.core=runpy.run_path(str(P.parents[2]/'hw'/'prepare-private.py'))
        ref=self.d/'minimal'
        for name in ('root','etc','usr/lib','usr/share/doc'): (ref/name).mkdir(parents=True)
        (ref/'root').chmod(0o700)
        self.ref = ref
        (ref/'etc/spacewar-release').write_text('SPACEDEB13\n')
        self.img=self.d/'rootfs.img'
        sp.run(['mkfs.ext4','-q','-L','SPACEDEB13','-b','4096','-d',str(ref),str(self.img),'16M'],check=True)
        z=self.d/'tmp.zst'
        with z.open('xb') as f: sp.run(['zstd','-q','-c',str(self.img)],stdout=f,check=True)
        zbytes=z.read_bytes()
        rows=[]
        for i,b in enumerate((zbytes[:250],zbytes[250:])):
            part=self.d/f'rootfs.img.zst.{i:02d}'
            part.write_bytes(b)
            rows.append(M['digest'](part)+'  '+part.name+'\n')
        self.mfest=self.d/'SHA256SUMS.parts'
        self.mfest.write_text(''.join(rows))
        self.rawmf=self.d/'SHA256SUMS.raw'
        self.want=M['digest'](self.img)
        self.rawmf.write_text(self.want+'  rootfs.img\n')

    def make_args(self,parts=True,grow=False):
        a=argparse.Namespace(out=self.d/'out',parts=self.d if parts else None,parts_manifest=self.mfest,
            raw=self.img,raw_manifest=self.rawmf,owner=self.d/'unused',debs=self.d/'unused',
            deb=False,grow=grow,fetch_firmware=False)
        self.core['password']=lambda: sp.run(['openssl','passwd','-6','-stdin'],
            input=os.urandom(24).hex().encode()+b'\n',stdout=sp.PIPE,check=True).stdout
        def stage(_owner,_debs,data,_pkg):
            p=data/'usr/lib/firmware/test.bin'
            p.parent.mkdir(parents=True)
            p.write_bytes(b'synthetic firmware fixture\n')
        self.core['FW']['stage']=stage
        return a

    def go(self,parts,grow=False):
        a=self.make_args(parts,grow)
        with patch.dict(G,{'load_upstream':lambda env:self.core}),patch.dict(os.environ,{'CI':'','GITHUB_ACTIONS':''}),patch.object(M['shutil'],'disk_usage',return_value=SimpleNamespace(free=2**34)),contextlib.redirect_stdout(io.StringIO()):
            M['make'](a)
        new=a.out/'rootfs.img'
        self.assertTrue(M['normal_mode_at'](new,0o600))
        self.assertEqual(M['digest'](self.img),self.want)
        self.assertEqual(M['read_hashes'](a.out/'SHA256SUMS.private'),{'rootfs.img':M['digest'](new)})
        cmd=lambda p: sp.check_output(['debugfs','-R','cat /'+p,str(new)],env=self.env,stderr=sp.DEVNULL)
        self.assertEqual(cmd('usr/lib/firmware/test.bin'),b'synthetic firmware fixture\n')
        # The first-boot enrol and resize services require different modes.
        login=cmd('root/spacewar-login.hash')
        self.assertIsNotNone(re.fullmatch(rb'\$6\$[a-zA-Z0-9./]{1,16}\$[a-zA-Z0-9./]{86}\n',login))
        for path,mode,size in [('root/spacewar-login.hash',b'0600',len(login)),
                               ('etc/spacewar-grow-userdata',b'0644',0)]:
            with self.subTest(path=path,grow=grow):
                info=sp.check_output(['debugfs','-R','stat /'+path,str(new)],
                                     env=self.env,stderr=sp.STDOUT)
                if path.startswith('etc/') and not grow:
                    self.assertNotIn(b'Inode:',info)
                    continue
                self.assertRegex(info,rb'Type: regular\s+Mode:\s+'+mode+rb'\b')
                self.assertRegex(info,rb'User:\s+0\s+Group:\s+0\b')
                self.assertRegex(info,rb'\bSize:\s+'+str(size).encode()+rb'\b')
                self.assertRegex(info,rb'\bLinks:\s+1\b')

    def reset_test_raw(self):
        self.img.unlink()
        sp.run(['mkfs.ext4','-q','-L','SPACEDEB13','-b','4096','-d',str(self.ref),
                str(self.img),'16M'],check=True)
        self.want=M['digest'](self.img)
        self.rawmf.write_text(self.want+'  rootfs.img\n')

    def test_existing_firmware_directory_untouched(self):
        fw = self.ref/'usr/lib/firmware'
        fw.mkdir(mode=0o750)
        (fw/'existing').write_text('appointed mode and ownership\n')
        self.reset_test_raw()
        name='/usr/lib/firmware'
        before=self.core['stat_paths'](self.d,self.img,[name])[name]
        self.go(parts=False)
        new=self.d/'out/rootfs.img'
        after=self.core['stat_paths'](self.d,new,[name])[name]
        self.assertEqual(before[:5],after[:5])
        self.assertEqual(self.core['batch'](self.d,new,['cat '+name+'/existing']).splitlines()[-1],
                         'appointed mode and ownership')

    def test_wrong_type_and_symlink_paths_fail_closed(self):
        fw = self.ref/'usr/lib/firmware'
        for fixture in ('regular','symlink'):
            with self.subTest(fixture=fixture):
                if fixture=='regular':
                    fw.write_text('was not a directory')
                else:
                    fw.symlink_to('../share/doc')
                self.reset_test_raw()
                a=self.make_args(parts=False)
                with patch.dict(G,{'load_upstream':lambda env:self.core}),patch.dict(os.environ,{'CI':'','GITHUB_ACTIONS':''}),patch.object(M['shutil'],'disk_usage',return_value=SimpleNamespace(free=2**34)),contextlib.redirect_stdout(io.StringIO()),self.assertRaises(ValueError):
                    M['make'](a)
                self.assertFalse(a.out.exists())
                self.assertEqual(M['digest'](self.img),self.want)
                fw.unlink()

    def test_real_debugfs_error_is_not_treated_as_existing_directory(self):
        for command,token in [('not-a-debugfs-command','not-a-debugfs-command'),
                              ('stat /not-a-real-ext4-path','not-a-real-ext4-path')]:
            with self.subTest(command=command),self.assertRaises((ValueError,sp.CalledProcessError)) as caught:
                self.core['batch'](self.d,self.img,[command])
            error=caught.exception
            if isinstance(error,sp.CalledProcessError):
                self.assertNotEqual(error.returncode,0)
                self.assertIn(token,error.stderr)
            else:
                self.assertIn('debugfs:',str(error))
                self.assertIn(token,str(error))
            self.assertEqual(M['digest'](self.img),self.want)

    def test_full_raw(self): self.go(parts=False)
    def test_full_split(self): self.go(parts=True,grow=True)
    def test_firmware_archive(self):
        fw=self.core['FW']
        (self.d/'firmware-tree.lock').write_text('hash 3 lib/example.bin\n')
        def download(cmd,check):
            path=Path(cmd[cmd.index('-o')+1])
            if path.suffix=='.deb':
                path.write_bytes(b'deb')
                return
            with tarfile.open(path,'w:gz') as ar:
                for name in entries:
                    info=tarfile.TarInfo('firmware-nothing-spacewar-'+fw['REV']+'/'+name)
                    info.size=3
                    if symlink: info.type=tarfile.SYMTYPE
                    ar.addfile(info,io.BytesIO(b'abc'))
        with patch.dict(os.environ,{'CI':'','GITHUB_ACTIONS':''}),patch.dict(G,HW=self.d),patch.object(sp,'run',download):
            for i,(entries,symlink) in enumerate([([],False),(['../escape'],False),
                (['lib/example.bin']*2,False),(['lib/example.bin'],True)]):
                dest=self.d/str(i)
                dest.mkdir()
                with self.assertRaises(ValueError):
                    M['fetch_firmware'](dest,fw)
            entries,symlink=['lib/example.bin'],False
            M['fetch_firmware'](self.d,fw)
            self.assertEqual((self.d/'lib/example.bin').read_bytes(),b'abc')
            self.assertEqual(len(list(self.d.glob('firmware-*.deb'))),2)
    def test_tampered_part(self):
        a=self.make_args()
        (self.d/'rootfs.img.zst.01').write_text('wrong')
        with self.assertRaisesRegex(ValueError,'сумма части'):
            M['part_inputs'](a.parts,a.parts_manifest)
        self.assertFalse(a.out.exists())
    def test_gap(self):
        self.mfest.write_text(self.mfest.read_text().replace('zst.01','zst.02'))
        with self.assertRaisesRegex(ValueError,'пропусков'): M['part_inputs'](self.d,self.mfest)
    def test_duplicate(self):
        row=self.mfest.read_text().splitlines()[0]
        self.mfest.write_text(row+'\n'+row+'\n')
        with self.assertRaisesRegex(ValueError,'повторный'): M['read_hashes'](self.mfest)
    def test_wrong_hash_and_cleanup(self):
        a=self.make_args()
        self.rawmf.write_text('0'*64+'  rootfs.img\n')
        with patch.dict(G,{'load_upstream':lambda env:self.core}),patch.dict(os.environ,{'CI':'','GITHUB_ACTIONS':''}),patch.object(M['shutil'],'disk_usage',return_value=SimpleNamespace(free=2**34)),self.assertRaisesRegex(ValueError,'сумма RAW'):
            M['make'](a)
        self.assertFalse(a.out.exists())
    def test_block_ci_without_output(self):
        a=self.make_args()
        with patch.dict(os.environ,{'CI':'true','GITHUB_ACTIONS':'true'}):
            with self.assertRaisesRegex(ValueError,'локальная подготовка'):
                M['make'](a)
        self.assertFalse(a.out.exists())
    def test_declared_size(self):
        with self.img.open('rb') as f: f.seek(1024); sb=f.read(1024)
        self.assertEqual(M['extent'](sb),16<<20)
        bad=bytearray(sb); bad[0x150]=1
        with self.assertRaisesRegex(ValueError,'размер'): M['extent'](bad)
    def test_traversal(self):
        self.rawmf.write_text('0'*64+'  ../rootfs.img\n')
        with self.assertRaisesRegex(ValueError,'формат'): M['read_hashes'](self.rawmf)
    def test_symlink_and_android_storage(self):
        path=self.d/'link'; path.symlink_to(self.img)
        with self.assertRaisesRegex(ValueError,'симлинк'): M['regular'](path)
        with self.assertRaisesRegex(ValueError,r'\$HOME'): M['validate_dir'](self.d,True)

if __name__=='__main__': unittest.main()

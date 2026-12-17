#!/usr/bin/env python3
"""Host contract tests. Intentionally exercises no actual /dev."""
import ast,dataclasses, os,runpy,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
m=runpy.run_path(str(Path(__file__).with_name('hardware-readonly.py')))
m=m['parts'].__globals__
class Adapter(unittest.TestCase):
    def write(self,base,name,data):
        t=base/name
        t.parent.mkdir(parents=True,exist_ok=True)
        t.write_text(data)
    def test_strict_filter_valid_boot_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=Path(tmp)/'sys'; (s/'class/block').mkdir(parents=True)
            cp=s/'devices/platform/soc@0/1d84000.ufshc'
            for label,name,dname,index,sec in [('boot_a','sde4','sde',68,196608),
                                               ('boot_b','sde5','sde',69,196608),
                                               ('userdata','sda10','sda',10,242889863168//512)]:
                d=cp/dname/name
                for file,body in [('partition','1\n'),('dev',f'8:{index}'),('ro','0\n'),
                                  ('size',str(sec)),('uevent','DEVTYPE=partition\nDEVNAME='+name+'\nPARTNAME='+label+'\n')]:
                    self.write(d,file,body)
                (d/'holders').mkdir()
                self.write(d.parent,'queue/logical_block_size','4096')
                (s/'class/block'/name).symlink_to(d)
            with patch.dict(m,{'SYS':s}):
                rows=list(m['parts']())
                self.assertEqual({x.label for x in rows},{'userdata','boot_b'})
                rows=[dataclasses.replace(x,syspath=x.syspath.removeprefix(tmp)) for x in rows]
                self.assertEqual(m['g']['media'](rows)[0].byte_size,100663296)
                self.assertEqual(m['g']['media'](rows)[1].byte_size,242889863168)
                bogus=s/'class/block/sde5'
                p=bogus.resolve()/'uevent';p.write_text(p.read_text()+'PARTNAME=boot_b\n')
                with self.assertRaises(ValueError):list(m['parts']())
    def test_exactread_only_in_regular_file_fixture(self):
        with tempfile.TemporaryFile() as f:
            f.write(b'12345678');f.flush()
            self.assertEqual(m['exactread'](f.fileno(),4,2),b'3456')
            with self.assertRaises(ValueError):m['exactread'](f.fileno(),100)
    def test_adapter_has_only_one_statically_audited_block_open(self):
        tree=ast.parse(Path(__file__).with_name('hardware-readonly.py').read_text())
        ex=[node for node in ast.walk(tree) if isinstance(node,ast.Call) and
            ast.unparse(node.func)=='os.open']
        self.assertEqual([ast.unparse(q) for q in ex],['os.open(p, F | os.O_EXCL)'])
        self.assertEqual(m['F']&os.O_ACCMODE,os.O_RDONLY)
if __name__=='__main__':unittest.main(verbosity=2)

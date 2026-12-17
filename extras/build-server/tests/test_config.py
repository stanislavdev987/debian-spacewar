#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
import contextlib
import os
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

here = Path(__file__).resolve().parents[1]
p = runpy.run_path(str(here/'libexec/ssh_config.py'))


class SshPolicy(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.d = Path(self.temp.name)
        for name in ('host_ed25519', 'user'):
            subprocess.run(['ssh-keygen', '-t', 'ed25519', '-N', '', '-q',
                            '-f', str(self.d/name)], check=True)
        self.c = self.d/'sshd_config'
        (self.d/'authorized_keys').write_text(p['public_key'](self.d/'user.pub'))

    def write(self, host='127.0.0.1'):
        self.c.write_text(p['config']('swtest', host, '2222', self.d))

    def test_sshd_parses_ipv4_and_ipv6(self):
        for addrval, listen in (('127.0.0.1', '127.0.0.1:2222'), ('::1', '[::1]:2222')):
            self.write(addrval)
            values = p['validate'](self.c, False)
            self.assertEqual(values['listenaddress'], [listen])
            self.assertEqual(values['permitrootlogin'], ['no'])
            self.assertEqual(values['authenticationmethods'], ['publickey'])
            self.assertEqual(values['passwordauthentication'], ['no'])
            self.assertEqual(values['kbdinteractiveauthentication'], ['no'])
            self.assertEqual(values['disableforwarding'], ['yes'])

    def test_endpoint_input(self):
        for ip in ('0.0.0.0', '::', '224.0.0.1', '::ffff:127.0.0.1', 'fe80::1%wlan0', 'local.example'):
            with self.assertRaises(ValueError):
                p['address'](ip)
        for port in ('0', '22', '-1024', '65536', '22\n25', ''):
            with self.assertRaises(ValueError):
                p['portnum'](port)
        for acc in ('root', 'test\nInclude file', '@*', 'user root', '*'):
            with self.assertRaises(ValueError):
                p['config'](acc, '127.0.0.1', '2222', self.d)

    def test_only_one_regular_public_key(self):
        path = self.d/'user.pub'
        ok = path.read_text()
        with self.assertRaises(ValueError):
            p['public_key'](self.d/'user')
        symlink = self.d/'link'
        symlink.symlink_to(path)
        with self.assertRaises(OSError):
            p['public_key'](symlink)
        fifo = self.d/'fifo'
        os.mkfifo(fifo)
        with self.assertRaises(ValueError):
            p['public_key'](fifo)
        for bad in (ok + ok, 'command="sh" ' + ok, 'ssh-ed25519 AA== invalid\n',
                    ok + ' ' * 4097, 'ssh-rsa AAA='):
            path.write_text(bad)
            with self.assertRaises(ValueError):
                p['public_key'](path)

    def test_tampering_is_rejected_by_effective_and_exact_policy(self):
        self.write()
        orig = self.c.read_text()
        for bad in (
            orig.replace('PermitRootLogin no', 'PermitRootLogin yes'),
            orig.replace('PasswordAuthentication no', 'PasswordAuthentication yes'),
            orig.replace('ListenAddress 127.0.0.1', 'ListenAddress 0.0.0.0'),
            orig.replace('AllowUsers swtest', 'AllowUsers swtest another'),
            orig + 'Match all\n  AllowTcpForwarding yes\n',
        ):
            self.c.write_text(bad)
            with self.assertRaises(ValueError):
                with open(os.devnull, 'w') as sink, contextlib.redirect_stderr(sink):
                    p['validate'](self.c, False)

    def test_ip_check(self):
        fake = '[{"addr_info":[{"local":"127.0.0.1"},{"local":"::1"}]}]'
        with patch.object(subprocess, 'check_output', return_value=fake):
            self.assertTrue(p['assigned']('127.0.0.1'))
            self.assertTrue(p['assigned']('::1'))
            self.assertFalse(p['assigned']('192.0.2.1'))

    def test_approved_network_is_unique_and_active(self):
        chosen = '12345678-abcd-abcd-abcd-0123456789ab'
        other = '12345678-abcd-abcd-abcd-0123456789ac'
        for data in ('', chosen + ':\n', chosen + ':wlan0\n' + chosen + ':wlan1\n',
                     chosen + ':more-than-15-chars\n', other + ':wlan0\n'):
            with patch.object(subprocess, 'check_output', return_value=data):
                with self.assertRaises(ValueError):
                    p['active_interface'](chosen)
        with patch.object(subprocess, 'check_output', return_value=chosen + ':wlan0\n'):
            self.assertEqual(p['active_interface'](chosen), 'wlan0')
            with self.assertRaises(ValueError):
                p['active_interface'](chosen + ';invalid')

    def test_network_gate_rejects_wrong_device_and_missing_address(self):
        wanted = '12345678-abcd-abcd-abcd-0123456789ab'
        fields = {'listenaddress': ['198.18.0.2:2222']}
        nm = wanted + ':wlan0\n'
        valid = '[{"ifname":"wlan0","addr_info":[{"local":"198.18.0.2"}]}]'
        tentative = valid.replace('"local":','"tentative":true,"local":')
        with patch.object(subprocess, 'check_output', side_effect=[nm]):
            with self.assertRaises(ValueError):
                p['network_gate'](fields, wanted, 'wlan1')
        with patch.object(subprocess, 'check_output', side_effect=[nm, tentative]):
            with self.assertRaises(ValueError):
                p['network_gate'](fields, wanted, 'wlan0')
        with patch.object(subprocess, 'check_output', side_effect=[nm, valid]):
            self.assertIsNone(p['network_gate'](fields, wanted, 'wlan0'))

    def test_scope_never_follows_symlink(self):
        path=self.d/'scope'
        self.assertIsNone(p['read_scope'](path))
        path.symlink_to(self.d/'user.pub')
        with self.assertRaises(OSError):
            p['read_scope'](path)

    def test_atomic_key_permissions(self):
        out = self.d/'next'
        p['atomic'](out, 'original\n', 0o644)
        p['atomic'](out, 'new\n', 0o600)
        self.assertEqual(out.read_text(), 'new\n')
        self.assertEqual(out.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len([f for f in self.d.iterdir() if f.name.startswith('.next')]), 0)


if __name__ == '__main__':
    unittest.main()

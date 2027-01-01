#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Read-only checks, independent of GJS, D-Bus and personal account data."""
import ast
import configparser
import json
from pathlib import Path
import runpy
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
UUID = 'spacewar-greeter@spacewar.local'


class Greeter(unittest.TestCase):
    def test_scope(self):
        spec = json.loads((HERE / 'metadata.json').read_text())
        self.assertEqual(spec['uuid'], UUID)
        self.assertEqual(spec['session-modes'], ['gdm'])
        self.assertEqual(spec['shell-version'], ['48'])
        settings = configparser.ConfigParser()
        settings.read(HERE / '99-spacewar-greeter')
        section = settings['org/gnome/shell']
        self.assertEqual(ast.literal_eval(section['enabled-extensions']), [UUID])
        self.assertFalse(section.getboolean('allow-extension-installation'))
        self.assertIn('bash greeter/install.sh "$root"', (HERE.parent / 'package.sh').read_text())
        for directory in [HERE.parent, HERE.parent / 'touch', HERE.parents[1] / 'desktop']:
            for f in directory.glob('*.gschema.override'):
                self.assertNotIn(UUID, f.read_text())

    def test_gdm_owns_login(self):
        code = (HERE / 'extension.js').read_text()
        for forbidden in ('get_text(', '.clutter_text.text', '._userVerifier', '.answerQuery(',
                          '.call_select_session', '._gdmClient', 'set_password', 'password_visible'):
            self.assertNotIn(forbidden, code)

    def test_new_user(self):
        helper = runpy.run_path(str(HERE / 'add-user'))
        valid = helper['valid']
        sample = 'демонстрация-123'
        self.assertTrue(valid('guest-2', sample))
        self.assertTrue(valid('u' * 32, sample))
        for name in ('', ' ', 'root', 'nobody', 'Daemon', '1dev', '-u', 'a,',
                     'debian-gdm', 'нет', 'user:1', 'a/b', 'a b', 'a\n', 'x' * 33):
            self.assertFalse(valid(name, sample), repr(name))
        for secret in ('', 'test', '  ' * 8, 'a' * 130, 'new\nrecord1234', 'a\0b12345678'):
            self.assertFalse(valid('new-user', secret))
        self.assertFalse(valid('new-user', 'new-user'))


    def test_create_requires_fresh_authorization(self):
        module = runpy.run_path(str(HERE / 'add-user'))
        perm = Mock()
        polkit = Mock()
        polkit.Permission.new_sync.return_value = perm
        perm.get_allowed.return_value = True
        perm.get_can_release.return_value = False
        with self.assertRaises(PermissionError):
            module['drop_permission'](polkit)
        perm.get_can_release.return_value = True
        module['drop_permission'](polkit)
        perm.release.assert_called_once_with(None)

    def test_creation_failures(self):
        mod = runpy.run_path(str(HERE / 'add-user'))
        service, gio, glib = Mock(), Mock(), Mock()
        glib.Error = PermissionError
        service.UserAccountType.STANDARD = 0
        request = service.UserManager.get_default().create_user
        create = lambda: mod['create']('guest', 'unused-test', service, gio, glib)
        with patch.object(mod['pwd'], 'getpwnam', return_value=SimpleNamespace()):
            self.assertEqual(create(), mod['TAKEN'])
            request.assert_not_called()
        with patch.object(mod['pwd'], 'getpwnam', side_effect=KeyError):
            request.side_effect = PermissionError
            self.assertEqual(create(), mod['DENIED'])
            request.side_effect = None
            request.assert_called_once_with('guest', 'guest', 0)
            user = request.return_value
            user.get_user_name.return_value = 'someone'
            self.assertEqual(create(), mod['INCOMPLETE'])
            user.set_password.assert_not_called()
            user.get_user_name.return_value = 'guest'
            user.get_uid.return_value = 1101
            user.is_system_account.return_value = False
            user.get_account_type.return_value = 0
            user.get_locked.return_value = False
            self.assertEqual(create(), mod['INCOMPLETE'])
            user.set_password.assert_not_called()
            user.get_locked.return_value = True
            props = dict(Locked=True, UserName='guest', Uid=1101, PasswordMode=0)
            gio.bus_get_sync().call_sync().unpack.return_value = (props,)
            self.assertEqual(create(), mod['INCOMPLETE'])
            props['Locked'] = False
            self.assertEqual(create(), 0)
            user.set_password.assert_called_with('unused-test', '')


if __name__ == '__main__':
    unittest.main()

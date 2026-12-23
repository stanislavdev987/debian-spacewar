#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Старая копия расширения в домашней папке: предупреждать, ничего не удалять."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest

CHECK = runpy.run_path(str(Path(__file__).resolve().parent/'spacewar-touch-copy'))['check']


class Copy(unittest.TestCase):
    def test_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            system, user = Path(tmp)/'system', Path(tmp)/'user'

            def put(path, text):
                path.mkdir(exist_ok=True)
                (path/'metadata.json').write_text(text)

            put(system, '{"version": 7}')
            self.assertIsNone(CHECK(user, system))              # копии нет
            for text in ('{"version": 5}', '{"version": 6}', '{}', '[]', 'broken'):
                put(user, text)
                message = CHECK(user, system)
                self.assertIn(str(user), message)
                self.assertIn('версия 7', message)
            for text in ('{"version": 7}', '{"version": 8}'):   # своя сборка не старее
                put(user, text)
                self.assertIsNone(CHECK(user, system))
            put(user, '{"version": 5}')
            before = sorted(p.name for p in user.iterdir())
            CHECK(user, system)
            self.assertEqual(sorted(p.name for p in user.iterdir()), before)
            self.assertIsNone(CHECK(user, Path(tmp)/'absent'))  # пакет удалён

    def test_autostart(self):
        here = Path(__file__).resolve().parent
        self.assertIn('Exec=/usr/bin/spacewar-touch-copy\n', (here/'spacewar-touch-copy.desktop').read_text())
        self.assertIsInstance(json.loads((here/'spacewar-touch@spacewar.local/metadata.json').read_text())['version'], int)


if __name__ == '__main__':
    unittest.main()

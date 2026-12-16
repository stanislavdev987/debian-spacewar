#!/usr/bin/python3
"""Тест диагностики Visionox на локальной копии sysfs, без доступа к устройству."""
from pathlib import Path
import runpy
import tempfile
import unittest
from gi.repository import GLib

api = runpy.run_path(str(Path(__file__).with_name('spacewar-backlight')))
read, validate = api['read_panel'], api['validate']


class Panel(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        self.root = Path(tree.name)
        self.node = self.root / 'ae94000.dsi.0'
        (self.node / 'device/of_node').mkdir(parents=True)
        self.compatible = self.node / 'device/of_node/compatible'
        self.compatible.write_bytes(b'other\0visionox,rm692e5\0')
        for name, value in dict(type='raw', max_brightness=4095, brightness=2047,
                                actual_brightness=2047, bl_power=0).items():
            (self.node / name).write_text(f'{value}\n')

    def test_on(self):
        validate(read(self.root), 0, False)
        for level in (1, 2047, 4095):
            for name in ('brightness', 'actual_brightness'):
                (self.node / name).write_text(str(level))
            validate(read(self.root), 0, False)

    def test_off(self):
        (self.node / 'actual_brightness').write_text('0')
        with self.assertRaises(ValueError):
            validate(read(self.root), 3, True)
        (self.node / 'bl_power').write_text('4')
        validate(read(self.root), 3, True)
        for mode in (-1, 0, 1, 2):
            with self.assertRaises(ValueError):
                validate(read(self.root), mode, True)
        with self.assertRaises(ValueError):
            validate(read(self.root), 0, False)

    def test_inconsistent(self):
        for target in (0, 22):
            (self.node / 'brightness').write_text(str(target))
            with self.assertRaises(ValueError):
                validate(read(self.root), 0, False)

    def test_range(self):
        for name, value in [('brightness', '-1'), ('actual_brightness', '4096'),
                            ('max_brightness', '1023'), ('type', 'platform')]:
            path = self.node / name
            prev = path.read_text()
            path.write_text(value)
            with self.assertRaises(ValueError):
                read(self.root)
            path.write_text(prev)

    def test_incomplete(self):
        (self.node / 'actual_brightness').unlink()
        with self.assertRaises(FileNotFoundError):
            read(self.root)

    def test_wrong_device(self):
        self.compatible.write_bytes(b'visionox,rm692e55\0')
        with self.assertRaises(ValueError):
            read(self.root)

    def test_duplicate(self):
        (self.root / 'second').symlink_to(self.node)
        with self.assertRaises(ValueError):
            read(self.root)

    def test_dbus(self):
        class Bus:
            def call_sync(self, dest, path, interface, method, args, sig, flags, timeout, cancel):
                assert dest == api['DEST'] and method == 'Get'
                assert args.unpack() == (dest, 'PowerSaveMode')
                return GLib.Variant('(v)', (GLib.Variant('i', 3),))
        self.assertEqual(api['power_mode'](Bus()), 3)


if __name__ == '__main__':
    unittest.main()

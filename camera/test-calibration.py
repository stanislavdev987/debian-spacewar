#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Artificial EEPROMs only. Run with the standard library on any host."""
import contextlib
import io
from pathlib import Path
import runpy
import struct
import tempfile
import unittest

cam = runpy.run_path(Path(__file__).with_name('spacewar-camera'))


def put(data, offset, raw):
    data[offset:offset + len(raw) + 2] = raw + bytes([1, sum(raw) % 255])


def eeprom(sample=None):
    data = bytearray(0x528)
    put(data, 0x92, struct.pack('<3H', 820, 120, 330))
    put(data, 0x20, struct.pack('<8H', 100, 160, 160, 120, 110, 160, 160, 108))
    packed = bytearray()
    for y in range(13):
        for x in range(17):
            v = 64 + 12 * abs(y - 6)
            values = [v + 32 * abs(x - 8), v, v, v + 4 * abs(x - 8)]
            if sample:
                values = sample(x, y)
            packed.extend([c & 255 for c in values])
            packed.append(sum((c >> 8) << (6 - 2 * i) for i, c in enumerate(values)))
    raw = b''.join(packed[i:i + 255] + b'\xff' for i in range(0, len(packed), 255))
    put(data, 0xd0, raw.ljust(0x526 - 0xd0, b'\0'))
    return data


class TestCal(unittest.TestCase):
    def test_blocks(self):
        data = eeprom()
        cal = cam['calibration']('imx766', data)
        self.assertEqual(cal['focus'], (120, 820))
        self.assertEqual(cal['awb'], [1.1, 0.9])
        self.assertNotIn('focus', cam['calibration']('imx471', data))
        self.assertEqual(set(cal['lsc']), set('rgb'))
        for plane in cal['lsc'].values():
            self.assertEqual(len(plane), 289)
            self.assertEqual(plane[144], 64)
        self.assertEqual(cal['lsc']['r'][0], 255)
        self.assertEqual(cal['lsc']['b'][0], 168)
        self.assertEqual(cal['lsc']['g'][17], 127)
        self.assertEqual(cal['lsc']['g'][-1], 136)

    def test_lsc_sensitivity(self):
        def sample(x, y):
            radius = (x - 8)**2 + (y - 6)**2
            return [1023 - k * radius for k in (8, 6, 4, 7)]
        data = eeprom(sample)
        for sensor in cam['CAMERAS']:
            grid = cam['calibration'](sensor, data)['lsc']
            for plane in grid.values():
                self.assertEqual(len(plane), 289)
                self.assertEqual(plane[144], 64)
                self.assertTrue(all(64 <= gain <= 255 for gain in plane))
            self.assertEqual(grid['r'][0], 255)
            self.assertEqual(grid['g'][-1], round(64 * 1023 / 523))
            self.assertEqual(grid['b'][0], round(64 * 1023 / 323))
            self.assertEqual(grid['b'][17], round(16 * 1023 * (1/323 + 3/400)))

        for x, y, value in [(0, 0, 0), (0, 0, 75), (8, 6, 1022),
                            (0, 12, 1023), (8, 5, 120)]:
            def bad(sx, sy):
                values = sample(sx, sy)
                if (sx, sy) == (x, y):
                    values[2] = value
                return values
            cal = cam['calibration']('imx766', eeprom(bad))
            self.assertEqual(set(cal), {'awb', 'focus'})

    def test_bad_blocks_are_independent(self):
        for offset, key in [(0x20, 'awb'), (0x98, 'focus'), (0x527, 'lsc')]:
            data = eeprom()
            data[offset] ^= 1
            self.assertEqual(set(cam['calibration']('s5kjn1', data)), {'focus', 'awb', 'lsc'} - {key})
        valid = eeprom()
        for n in range(0x528):
            cal = cam['calibration']('imx766', valid[:n])
            self.assertNotIn('lsc', cal)

    def test_sanity(self):
        data = eeprom()
        put(data, 0x20, bytes(16))
        put(data, 0x92, struct.pack('<3H', 1500, 100, 500))
        put(data, 0xd0, bytes(0x456))
        self.assertEqual(cam['calibration']('s5kjn1', data), {})
        self.assertEqual(set(cam['calibration']('imx766', data)), {'focus'})
        put(data, 0x92, struct.pack('<3H', 1500, 500, 300))
        self.assertEqual(cam['calibration']('imx766', data), {})

    def test_pairing(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
            tree = Path(tmp)
            for bus in ('41', '12'):
                d = tree / (bus + '-0051')
                d.mkdir()
                (d / 'eeprom').write_bytes(eeprom())
                p = tree / (bus + '-002d')
                p.mkdir()
                (p / 'name').write_text('imx766')
            self.assertEqual(cam['read_device']('s5kjn1', tree), {})
            (tree / '41-002d/name').write_text('s5kjn1\n')
            self.assertIn('focus', cam['read_device']('s5kjn1', tree))
            (tree / '12-002d/name').write_text('s5kjn1')
            self.assertEqual(cam['read_device']('s5kjn1', tree), {})

    def test_read_only_needed_ranges(self):
        class Eeprom(io.BytesIO):
            def read(self, n=-1):
                reads.append((self.tell(), n))
                if self.tell() == 0x92:
                    raise OSError('unreadable focus data')
                return super().read(n)
        reads = []
        with contextlib.redirect_stderr(io.StringIO()):
            data = cam['read_blocks'](Eeprom(eeprom()), 'imx766')
        self.assertEqual(reads, [(0x20, 54), (0x92, 8), (0xd0, 0x458)])
        self.assertEqual(set(cam['calibration']('imx766', data)), {'awb', 'lsc'})
        reads.clear()
        cam['read_blocks'](Eeprom(eeprom()), 'imx471')
        self.assertEqual(reads, [(0x20, 54), (0xd0, 0x458)])

    def test_partial_reads(self):
        class Partial(io.BytesIO):
            def read(self, n=-1):
                return super().read(min(n, 32))
        expected = cam['calibration']('s5kjn1', eeprom())
        data = cam['read_blocks'](Partial(eeprom()), 's5kjn1')
        self.assertEqual(cam['calibration']('s5kjn1', data), expected)

    def test_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp)
            for name in ('12-0010', '12-000c/power', '13-000c/power', 'run', 'etc'):
                (tree / name).mkdir(parents=True)
            (tree / '12-0010/name').write_text('imx766')
            (tree / '12-000c/power/runtime_status').write_text('suspended')
            (tree / '13-000c/power/runtime_status').write_text('active')
            (tree / 'run/imx766.yaml').write_text(cam['render']('imx766', None, {'focus': (120, 820)}))
            with contextlib.redirect_stdout(io.StringIO()) as out:
                cam['status'](tree, tree / 'run', tree / 'etc')
            self.assertIn('suspended', out.getvalue())
            self.assertIn('imx766.yaml', out.getvalue())
            self.assertNotIn('active', out.getvalue())
            self.assertNotIn('820', out.getvalue())
            (tree / 'etc/imx766.yaml').write_text('manual')
            with contextlib.redirect_stdout(io.StringIO()) as out:
                cam['status'](tree, tree / 'run', tree / 'etc')
            self.assertIn('etc/imx766.yaml', out.getvalue())

    def test_render(self):
        cal = cam['calibration']('s5kjn1', eeprom())
        output = cam['render']('s5kjn1', None, cal)
        self.assertIn('map: [ 0.0, 120, 25.00, 820 ]', output)
        self.assertNotIn('Af:', cam['render']('imx471', None, cal))
        self.assertNotIn('Af:', cam['render']('imx766', None, {}))
        self.assertIn('blackLevel: 4096', output)
        self.assertIn('Lsc:', output)
        profile = {'black': 4096, 'gains': [[5000, 2, 1.5]], 'ccms': [[5000, [1,0,0,0,1,0,0,0,1]]], 'near': .1}
        output = cam['render']('imx766', profile, cal)
        self.assertIn('gains: [ 2.2000, 1.3500 ]', output)
        self.assertIn('10.00, 820', output)
        self.assertNotIn('serial', output)

    def test_preview_profile(self):
        for sensor in cam['CAMERAS']:
            cal = cam['calibration'](sensor, eeprom())
            tuning = dict(black=4096, near=.1, gains=[[2300, 1.5, 2], [6500, 2, 1.5]],
                          ccms=[[5000, [1, 0, 0, 0, 1, 0, 0, 0, 1]]])
            text = cam['render'](sensor, tuning, cal, 19_200_000)
            self.assertEqual(text.count('flicker-period-us: 10000'), 1)
            self.assertIn('algorithm: bayes', text)
            self.assertIn('offsets: [ 0, 0, 0 ]', text)
            self.assertIn('qLo: 0.985', text)
            self.assertIn('exposureTime: [ 10000, 20000, 30000, 60000 ]', text)
            self.assertIn('r: [112,', text)
            if sensor == 'imx471':
                self.assertIn('imx471-xclk-hz: 19200000', text)
                self.assertNotIn('imx471-xclk-hz', cam['render'](sensor, tuning, cal, 24_000_000))
                self.assertNotIn('Af:', text)
                self.assertIn('relativeLuminanceTarget: 0.18', text)
                self.assertIn('yTarget: 0.75', text)
                self.assertIn('gain: [ 1.5, 2.0, 4.0, 22.0 ]', text)
            else:
                self.assertNotIn('imx471-xclk-hz', text)
                self.assertIn('relativeLuminanceTarget: 0.14', text)
                self.assertIn('yTarget: 0.74', text)
                self.assertIn('gain: [ 1.5, 2.0, 4.0, 16.0 ]', text)
                self.assertIn('skip-frames: 1', text)
                self.assertIn('scan-drop: 0.15', text)
                self.assertIn('max-change: 0.42', text)

    def test_module_clock(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp)
            node = tree / '17-001a'
            (node / 'of_node').mkdir(parents=True)
            (node / 'name').write_text('imx471')
            clock = node / 'of_node/clock-frequency'
            self.assertIsNone(cam['sensor_clock']('imx471', tree))
            for frequency in [19_200_000, 24_000_000]:
                clock.write_bytes(struct.pack('>I', frequency))
                self.assertEqual(cam['sensor_clock']('imx471', tree), frequency)
            clock.write_bytes(b'broken')
            self.assertIsNone(cam['sensor_clock']('imx471', tree))
            self.assertIsNone(cam['sensor_clock']('imx766', tree))

    def test_wrong_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'fake.tar.gz'
            src.write_bytes(b'unknown')
            with self.assertRaises(ValueError):
                cam['read_archive'](src, 'qtech')

    def test_chromatix(self):
        buf = bytearray(268)
        buf[:21] = b'QTI Chromatix Header\0'
        struct.pack_into('<III', buf, 28, len(buf), 3, 1)
        buf[88:91] = b'tst'
        struct.pack_into('<9I', buf, 168, 0, 204, 56, 1, 260, 8, 2, 268, 0)
        struct.pack_into('<I40sIII', buf, 204, 1, b'gain', 0, 0, 4)
        buf[260] = 2
        self.assertEqual(cam['symbols'](buf, 'tst', ['gain'])['gain'], [b'\x02\0\0\0'])
        buf[256] = 9
        with self.assertRaises(ValueError):
            cam['symbols'](buf, 'tst', ['gain'])


if __name__ == '__main__':
    unittest.main()


def fixture(out):
    """No personal values. This is the data source for test-isp.cpp."""
    for name in cam['CAMERAS']:
        tuning = dict(black=4096, near=.1, gains=[[2800, 1.5, 2], [6500, 2, 1.5]],
                      ccms=[[3000, [1.2, -.2, 0, 0, 1, 0, 0, 0, 1]],
                            [6500, [1, 0, 0, 0, 1, 0, 0, -.2, 1.2]]])
        data = cam['calibration'](name, eeprom())
        for suffix, profile, blocks in [('', tuning, data), ('-eeprom', None, data), ('-neutral', None, {})]:
            text = cam['render'](name, profile, blocks, 19_200_000)
            cam['write_atomic'](Path(out, name + suffix + '.yaml'), text, 0o644)

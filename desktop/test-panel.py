#!/usr/bin/python3
"""Проверка данных D-Bus на машине сборки. Не вызывает GNOME и не меняет KMS."""
from pathlib import Path
import runpy
import unittest
from gi.repository import GLib

PANEL = runpy.run_path(str(Path(__file__).with_name('spacewar-panel')))
select = PANEL['select']
spec = ('DSI-1', 'V', 'M', 'S')
pack = '(ua((ssss)a(siiddada{sv})a{sv})a(iiduba(ssss)a{sv})a{sv})'


def sample(rates=(120., 90., 60.), scales=(1., 1.5, 2.), rot=0):
    modes = [
        ('1080x2400@%d' % rate, 1080, 2400, rate - .0003, 2., list(scales),
         {'is-current': GLib.Variant('b', rate==60)})
        for rate in rates
    ]
    state = (11, [(spec, modes, {'color-mode': GLib.Variant('u', 0)})],
             [(0, 0, 2., rot, True, [spec], {})], {'layout-mode': GLib.Variant('u', 1)})
    return GLib.Variant(pack, state).unpack()


class Panel(unittest.TestCase):
    def test_auto(self):
        serial, layout, changed = select(sample(), first=True)
        self.assertTrue(changed)
        message = GLib.Variant(PANEL['SIG'], (serial, 0, layout, {})).unpack()
        self.assertEqual(message[2][0], (0,0,1.5,0,True,[('DSI-1','1080x2400@60',{'color-mode':0})]))

    def test_keep60(self):
        self.assertFalse(select(sample([60], [1.,2.]), first=True)[2])

    def test_each_fixed_rate(self):
        for hz in (60, 90, 120):
            self.assertEqual(select(sample(), hz=hz)[1][0][5][0][1], f'1080x2400@{hz}')

    def test_first_does_not_override_high_refresh(self):
        state = sample()
        for mode in state[1][0][1]:
            mode[6]['is-current'] = mode[0].endswith('@120')
        self.assertEqual(select(state, first=True)[1][0][5][0][1], '1080x2400@120')

    def test_no_vrr_or_interlace_without_support(self):
        for props in [{'is-interlaced': True}, {'refresh-rate-mode': 'variable'},
                      {'refresh-rate-mode': 'future'}]:
            state = sample()
            state[1][0][1][0][6].update(props)
            with self.assertRaises(ValueError):
                select(state, hz=120)
            state[1][0][1][-1][6].update(props)
            with self.assertRaises(ValueError):
                select(state, first=True)

    def test_reject_ambiguous_request(self):
        with self.assertRaises(ValueError):
            select(sample(), first=True, hz=120)

    def test_strict_rate(self):
        with self.assertRaises(ValueError):
            select(sample([60,90]), hz=120)

    def test_rotate(self):
        for old, new in [(0,1),(1,0),(2,1),(3,0)]:
            self.assertEqual(select(sample(rot=old), rotation='toggle')[1][0][3], new)

    def test_manual(self):
        self.assertEqual(select(sample(), hz=90, rotation='270')[1][0][5][0][1], '1080x2400@90')

    def test_unsupported(self):
        for x in (0,-1,float('nan'),1.8):
            with self.assertRaises(ValueError):
                select(sample(), scale=x)

    def test_multidisplay(self):
        state=sample()
        state[1].append(state[1][0])
        with self.assertRaises(ValueError):
            select(state, first=True)

    def test_hdmi(self):
        state=sample()
        state[1][0]=(('HDMI-1', 'V', 'M', 'S'),*state[1][0][1:])
        with self.assertRaises(ValueError):
            select(state, first=True)


class Profile(unittest.TestCase):
    def setUp(self):
        self.state = sample()
        self.requests = []
        self.watch = PANEL['ProfileFollower'](lambda: self.state,
            lambda serial, layout: self.requests.append(layout[0][5][0][1]))
        self.set_active(120)

    def set_active(self, hz):
        for mode in self.state[1][0][1]:
            mode[6]['is-current'] = mode[0] == f'1080x2400@{hz}'

    def test_roundtrip(self):
        for hz in (90, 120):
            self.requests.clear()
            self.set_active(hz)
            self.watch.profile_changed('balanced')
            self.watch.profile_changed('power-saver')
            self.set_active(60)
            self.watch.display_changed()
            self.watch.profile_changed('power-saver')
            self.watch.profile_changed('balanced')
            self.assertEqual(self.requests, ['1080x2400@60', f'1080x2400@{hz}'])

    def test_reject(self):
        self.watch.profile_changed('power-saver')
        self.watch.profile_changed('balanced')
        self.assertEqual(self.requests, ['1080x2400@60'])

    def test_manual(self):
        self.watch.profile_changed('power-saver')
        for rate in (60, 90, 60):
            self.set_active(rate)
            self.watch.display_changed()
        self.watch.profile_changed('performance')
        self.assertEqual(self.requests, ['1080x2400@60'])

    def test_no_60(self):
        self.state[1][0][1].pop()
        with self.assertRaises(ValueError):
            self.watch.profile_changed('power-saver')
        self.assertFalse(self.requests)

    def test_noop(self):
        self.set_active(60)
        self.watch.profile_changed('power-saver')
        self.watch.profile_changed('balanced')
        self.assertFalse(self.requests)

    def test_failed_apply(self):
        self.watch.apply = lambda *_: (_ for _ in ()).throw(ValueError('no mode'))
        with self.assertRaises(ValueError):
            self.watch.profile_changed('power-saver')
        self.assertIsNone(self.watch.saved)


if __name__ == '__main__':
    unittest.main()

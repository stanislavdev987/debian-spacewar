#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Test data of the quick settings menu in the mocks that test-shell.sh starts: Wi-Fi with
# ten networks, a connected mobile network, a VPN and a Bluetooth adapter.
import os

import dbus

MOCK = 'org.freedesktop.DBus.Mock'
NM = 'org.freedesktop.NetworkManager'
DEVICE = f'{NM}.Device'
MODEM = '/org/freedesktop/ModemManager1/Modem/0'

system = dbus.bus.BusConnection(os.environ['DBUS_SYSTEM_BUS_ADDRESS'])


def mock(name, path):
    return dbus.Interface(system.get_object(name, path), MOCK)


nm = mock(NM, '/org/freedesktop/NetworkManager')
wifi = nm.AddWiFiDevice('wlan0', 'wlan0', 30)
NETWORKS = [('Дом', 90, True), ('HONOR Magic6 Pro', 85, True), ('Сосед', 55, True), ('Кафе', 40, False),
            ('Квартира 12', 38, True), ('TP-Link_2G', 35, True), ('Guest', 30, False), ('MTS_Router', 25, True),
            ('Офис', 20, True), ('Очень длинное имя сети соседей с пятого этажа', 15, True)]
points = []
for i, (ssid, strength, secure) in enumerate(NETWORKS):
    points.append(nm.AddAccessPoint(wifi, f'ap{i}', ssid, f'00:23:F8:7E:12:{i:02X}', 2, 2425, 54000,
                                    dbus.Byte(strength), 0x100 if secure else 0))
home = nm.AddWiFiConnection(wifi, 'home', NETWORKS[0][0], 'wpa-psk')
nm.AddActiveConnection([wifi], home, points[0], 'home', 2)
# The mock knows a bare key management only when it makes a connection. Shell lists a
# secured network only with its ciphers too.
for point, (_ssid, _strength, secure) in zip(points, NETWORKS):
    if secure:
        mock(NM, point).UpdateProperties(f'{NM}.AccessPoint', {
            'Flags': dbus.UInt32(1), 'WpaFlags': dbus.UInt32(0x188), 'RsnFlags': dbus.UInt32(0x188)})
mock(NM, wifi).AddProperty(f'{DEVICE}.Wireless', 'ActiveAccessPoint', dbus.ObjectPath(points[0]))
nm.SetProperty(wifi, DEVICE, 'State', dbus.UInt32(100))

# The mobile network: a NetworkManager device that points to the ModemManager modem.
modem = '/org/freedesktop/NetworkManager/Devices/wwan0qmi0'
gsm = dbus.Interface(system.get_object(NM, '/org/freedesktop/NetworkManager/Settings'), f'{NM}.Settings') \
    .AddConnection({'connection': {'id': 'T2', 'type': 'gsm'}, 'gsm': {'apn': 'internet'}})
nm.AddObject(modem, DEVICE, {
    'DeviceType': dbus.UInt32(8), 'State': dbus.UInt32(30), 'Interface': 'wwan0qmi0',
    'IpInterface': 'wwan0', 'Udi': MODEM, 'Managed': True, 'Driver': 'qmi_wwan', 'AutoConnect': True,
    'ActiveConnection': dbus.ObjectPath('/'), 'AvailableConnections': dbus.Array([gsm], signature='o'),
    'StateReason': (dbus.UInt32(0), dbus.UInt32(0)), 'HwAddress': '',
}, dbus.Array([], signature='(ssss)'))
mock(NM, modem).AddProperties(f'{DEVICE}.Modem', {'ModemCapabilities': dbus.UInt32(12),
                                                  'CurrentCapabilities': dbus.UInt32(12)})
manager = dbus.Interface(system.get_object(NM, '/org/freedesktop/NetworkManager'), dbus.PROPERTIES_IFACE)
devices = manager.Get(NM, 'Devices')
devices.append(dbus.ObjectPath(modem))
nm.SetProperty('/org/freedesktop/NetworkManager', NM, 'Devices', devices)
nm.AddActiveConnection([modem], gsm, '/', 'mobile', 2)
nm.SetProperty(modem, DEVICE, 'State', dbus.UInt32(100))
mock('org.freedesktop.ModemManager1', MODEM).AddProperties('org.freedesktop.ModemManager1.Modem.Modem3gpp',
                                                           {'OperatorName': 'T2'})

dbus.Interface(system.get_object(NM, '/org/freedesktop/NetworkManager/Settings'), f'{NM}.Settings') \
    .AddConnection({'connection': {'id': 'Работа', 'type': 'vpn'},
                    'vpn': {'service-type': 'org.freedesktop.NetworkManager.openvpn'}})

bluez = dbus.Interface(system.get_object('org.bluez', '/'), 'org.bluez.Mock')
bluez.AddAdapter('hci0', 'spacewar')

#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Совместимое подмножество профилей питания GNOME для Spacewar.
Без root, команд оболочки, записи в sysfs, постоянного опроса или хранения данных.
"""
import argparse
import os
from pathlib import Path
import re
import signal
import sys
from gi.repository import Gio, GLib

API = "org.freedesktop.UPower.PowerProfiles"
OBJ = "/org/freedesktop/UPower/PowerProfiles"
PROPS = "org.freedesktop.DBus.Properties"
DBUS = "org.freedesktop.DBus"
V = GLib.Variant
NAMES = ("power-saver", "balanced", "performance")
XML = f"""<node><interface name="{API}">
  <property name="ActiveProfile" type="s" access="readwrite"/>
  <property name="PerformanceDegraded" type="s" access="read"/>
  <property name="PerformanceInhibited" type="s" access="read"/>
  <property name="Profiles" type="aa{{sv}}" access="read"/>
  <property name="ActiveProfileHolds" type="aa{{sv}}" access="read"/>
  <property name="Version" type="s" access="read"/>
  <method name="HoldProfile">
    <arg type="s" direction="in"/><arg type="s" direction="in"/>
    <arg type="s" direction="in"/><arg type="u" direction="out"/>
  </method>
  <method name="ReleaseProfile"><arg type="u" direction="in"/></method>
  <signal name="ProfileReleased"><arg type="u"/></signal>
</interface></node>"""


def call(bus, name, path, interface, method, args, start=False):
    flags = Gio.DBusCallFlags.NONE if start else Gio.DBusCallFlags.NO_AUTO_START
    return bus.call_sync(name, path, interface, method, args, None, flags, 3000, None).unpack()


def authorize(bus, sender, action):
    # Polkit сам сопоставляет уникальное имя подключения с сессией logind.
    if not sender or not Gio.dbus_is_unique_name(sender):
        return False
    subject = ("system-bus-name", {"name": V("s", sender)})
    args = V("((sa{sv})sa{ss}us)", (subject, "org.spacewar.profiles."+action, {}, 0, ""))
    try:
        answer = call(bus, "org.freedesktop.PolicyKit1", "/org/freedesktop/PolicyKit1/Authority",
                      "org.freedesktop.PolicyKit1.Authority", "CheckAuthorization", args, True)
        return len(answer) == 1 and len(answer[0]) == 3 and answer[0][0] is True
    except (GLib.Error, IndexError, TypeError):
        return False


def variants(data):
    return {k: V("s", v) for k, v in data.items()}


class Service:
    def __init__(self, bus):
        self.bus = bus
        self.manual = "balanced"
        self.holds = {}
        self.cookie = 0

    @property
    def active(self):
        names = {x[1] for x in self.holds.values()}
        return "power-saver" if "power-saver" in names else ("performance" if names else self.manual)

    def state(self):
        holds = [variants({"Profile": p, "Reason": r, "ApplicationId": a})
                 for _, p, r, a in self.holds.values()]
        return {"ActiveProfile": V("s", self.active), "ActiveProfileHolds": V("aa{sv}", holds)}

    def get(self, bus, sender, obj, interface, key):
        profiles = [variants({"Profile": p, "Driver": "spacewar-workload"}) for p in NAMES]
        return dict(self.state(), Profiles=V("aa{sv}", profiles),
                    PerformanceDegraded=V("s", ""), PerformanceInhibited=V("s", ""),
                    Version=V("s", "spacewar-1")).get(key)

    def changed(self):
        self.bus.emit_signal(None, OBJ, PROPS, "PropertiesChanged",
                             V("(sa{sv}as)", (API, self.state(), [])))

    def set(self, bus, sender, obj, interface, key, value):
        name = value.unpack()
        if key != "ActiveProfile" or name not in NAMES or not authorize(bus, sender, "set"):
            return False
        releases, self.holds = self.holds, {}
        self.manual = name
        self.changed()
        for cookie, (owner, *_) in releases.items():
            bus.emit_signal(owner, OBJ, API, "ProfileReleased", V("(u)", (cookie,)))
        return True

    def vanished(self, bus, sender, path, interface, key, args):
        name, _, new = args.unpack()
        if new or not name.startswith(":"):
            return
        owners = [key for key, hold in self.holds.items() if hold[0] == name]
        for k in owners:
            del self.holds[k]
        if owners:
            self.changed()

    def method(self, bus, sender, obj, interface, method, args, invocation):
        def fail(reason):
            invocation.return_dbus_error(DBUS + ".Error.AccessDenied", reason)
        if method == "HoldProfile":
            name, reason, app = args.unpack()
            if (name not in ("performance", "power-saver") or len(self.holds) >= 32 or
                    sum(h[0] == sender for h in self.holds.values()) >= 8 or
                    self.cookie >= 0xffffffff or not 1 <= len(reason) <= 200 or
                    not reason.isprintable() or not re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", app)):
                return fail("Неверная заявка или достигнут лимит")
            if not authorize(bus, sender, "hold"):
                return fail("Отказ polkit")
            self.cookie += 1
            self.holds[self.cookie] = (sender, name, reason, app)
            self.changed()
            invocation.return_value(V("(u)", (self.cookie,)))
        elif method == "ReleaseProfile":
            cookie, = args.unpack()
            if cookie not in self.holds or self.holds[cookie][0] != sender:
                return fail("Это не ваша заявка")
            del self.holds[cookie]
            self.changed()
            invocation.return_value(V("()", ()))
        else:
            fail("Неизвестный метод")

    def serve(self):
        info = Gio.DBusNodeInfo.new_for_xml(XML)
        self.bus.register_object(OBJ, info.interfaces[0], self.method, self.get, self.set)
        self.bus.signal_subscribe(DBUS, DBUS, "NameOwnerChanged", "/org/freedesktop/DBus",
                                  None, Gio.DBusSignalFlags.NONE, self.vanished)
        # Не отбирать имя, не ждать очереди и не заменять штатный PPD.
        result = call(self.bus, DBUS, "/org/freedesktop/DBus", DBUS,
                      "RequestName", V("(su)", (API, 4)))
        if result != (1,):
            raise RuntimeError("Уже есть менеджер питания")
        loop = GLib.MainLoop()
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, loop.quit)
        loop.run()


def conflicts(root=Path("/")):
    managers = ("power-profiles-daemon", "tuned", "tuned-ppd", "tlp", "auto-cpufreq")
    return any((root/d/(m+".service")).is_file() for m in managers
               for d in ("usr/lib/systemd/system", "etc/systemd/system", "run/systemd/system"))


def cli():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("profile", choices=NAMES, nargs="?")
    p.add_argument("--service", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args()
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    if args.service:
        compatible = Path("/sys/firmware/devicetree/base/compatible").read_bytes()
        if (os.geteuid() == 0 or b"nothing,spacewar" not in compatible.split(b"\0")
                or args.profile or conflicts()):
            raise RuntimeError("Неверная плата, права или другой менеджер")
        Service(bus).serve()
        return
    if args.profile:
        call(bus, API, OBJ, PROPS, "Set", V("(ssv)", (API, "ActiveProfile", V("s", args.profile))))
    print(call(bus, API, OBJ, PROPS, "Get", V("(ss)", (API, "ActiveProfile")))[0])


if __name__ == "__main__":
    try:
        cli()
    except (GLib.Error, OSError, RuntimeError) as err:
        sys.exit(f"Профили Spacewar: {err}")

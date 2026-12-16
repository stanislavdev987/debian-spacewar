#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-only
"""Реальная отдельная шина dbus-run-session, без системной шины и root."""
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from gi.repository import Gio, GLib

ROOT = Path(__file__).resolve().parents[1]
USR = ROOT/"memory/usr"
M = runpy.run_path(str(USR/"share/spacewar/profiles.py"))
POWER = runpy.run_path(str(USR/"share/spacewar/power.py"))
API, OBJ, DBUS, V, PROPS, call = (M[k] for k in ("API", "OBJ", "DBUS", "V", "PROPS", "call"))
PK = "org.freedesktop.PolicyKit1"
AUTH = PK+".Authority"
XML = f"""<node><interface name="{AUTH}">
    <method name="CheckAuthorization">
    <arg type="(sa{{sv}})" direction="in"/><arg type="s" direction="in"/>
    <arg type="a{{ss}}" direction="in"/><arg type="u" direction="in"/>
    <arg type="s" direction="in"/><arg type="(bba{{ss}})" direction="out"/>
    </method></interface></node>"""


def bus():
    return Gio.DBusConnection.new_for_address_sync(os.environ["DBUS_SESSION_BUS_ADDRESS"],
        Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
        None, None)


def authority(accepted):
    def check(conn, sender, path, iface, method, args, invocation):
        (kind, who), action, details, flags, cid = args.unpack()
        valid = (accepted and kind == "system-bus-name" and who["name"].startswith(":") and
                 action in ("org.spacewar.profiles.set", "org.spacewar.profiles.hold") and
                 not details and flags == 0 and not cid)
        invocation.return_value(V("((bba{ss}))", ((valid, False, {}),)))
    conn = bus()
    info = Gio.DBusNodeInfo.new_for_xml(XML)
    conn.register_object("/org/freedesktop/PolicyKit1/Authority", info.interfaces[0], check)
    assert call(conn, DBUS, "/org/freedesktop/DBus", DBUS, "RequestName", V("(su)", (PK, 4))) == (1,)
    GLib.MainLoop().run()


def properties(c):
    return call(c, API, OBJ, PROPS, "GetAll", V("(s)", (API,)))[0]


def set_profile(c, name):
    return call(c, API, OBJ, PROPS, "Set", V("(ssv)", (API, "ActiveProfile", V("s", name))))


def hold(c, name):
    return call(c, API, OBJ, API, "HoldProfile", V("(sss)", (name, "test", "org.test")))[0]


def release(c, n):
    return call(c, API, OBJ, API, "ReleaseProfile", V("(u)", (n,)))


class Live(unittest.TestCase):
    def begin(self, name, mode):
        proc = sp.Popen([sys.executable, "-B", __file__, mode])
        def stop():
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=5)
        self.addCleanup(stop)
        for _ in range(150):
            if proc.poll() is not None:
                self.fail("Процесс завершился раньше времени")
            if call(self.c, DBUS, "/org/freedesktop/DBus", DBUS, "NameHasOwner", V("(s)", (name,)))[0]:
                return
            time.sleep(.02)
        self.fail("Не получено имя на отдельной шине")

    def setUp(self):
        self.c = bus()
        self.addCleanup(self.c.close_sync, None)
        self.begin(API, "provider")

    def test_denied(self):
        self.begin(PK, "deny")
        with self.assertRaises(GLib.Error):
            set_profile(self.c, "performance")
        with self.assertRaises(GLib.Error):
            hold(self.c, "power-saver")
        self.assertEqual(properties(self.c)["ActiveProfile"], "balanced")

    def test_no_polkit(self):
        with self.assertRaises(GLib.Error):
            set_profile(self.c, "power-saver")
        self.assertEqual(properties(self.c)["ActiveProfile"], "balanced")

    def test_gnome_properties(self):
        self.begin(PK, "allow")
        p = properties(self.c)
        self.assertEqual(p["ActiveProfile"], "balanced")
        self.assertEqual([x["Profile"] for x in p["Profiles"]], list(M["NAMES"]))
        for profile in M["NAMES"]:
            set_profile(self.c, profile)
            self.assertEqual(properties(self.c)["ActiveProfile"], profile)
        with self.assertRaises(GLib.Error):
            set_profile(self.c, "not-valid")

    def test_holds(self):
        self.begin(PK, "allow")
        other = bus()
        fast = hold(self.c, "performance")
        slow = hold(other, "power-saver")
        self.assertEqual(properties(self.c)["ActiveProfile"], "power-saver")
        with self.assertRaises(GLib.Error):
            release(self.c, slow)
        other.close_sync(None)
        for _ in range(100):
            if properties(self.c)["ActiveProfile"] == "performance":
                break
            time.sleep(.01)
        self.assertEqual(properties(self.c)["ActiveProfile"], "performance")
        release(self.c, fast)
        self.assertEqual(properties(self.c)["ActiveProfile"], "balanced")
        with self.assertRaises(GLib.Error):
            hold(self.c, "balanced")

    def test_manual_override(self):
        self.begin(PK, "allow")
        signals = []
        self.c.signal_subscribe(None, API, "ProfileReleased", OBJ, None,
                Gio.DBusSignalFlags.NONE, lambda *args: signals.append(args[-1].unpack()))
        n = hold(self.c, "performance")
        set_profile(self.c, "power-saver")
        self.assertFalse(properties(self.c)["ActiveProfileHolds"])
        for _ in range(100):
            GLib.MainContext.default().iteration(False)
            if signals:
                break
            time.sleep(.01)
        self.assertEqual(signals, [(n,)])
        with self.assertRaises(GLib.Error):
            release(self.c, n)

    def test_exclusivity(self):
        with self.assertRaises(RuntimeError):
            M["Service"](self.c).serve()
        self.assertEqual(properties(self.c)["ActiveProfile"], "balanced")



def connection(fd):
    s = Gio.Socket.new_from_fd(fd)
    return Gio.DBusConnection.new_sync(Gio.SocketConnection(socket=s), None,
            Gio.DBusConnectionFlags.NONE, None, None)


def peer_server(fd, allowed):
    wire = connection(fd)
    service = M["Service"](wire)
    xml = Gio.DBusNodeInfo.new_for_xml(M["XML"])
    # Peer-канал не имеет диспетчера: воспроизводятся только назначения ID
    # и ответ polkit. Сериализация, сигнал и обе стороны GDBus настоящие.
    def decision(conn, service_name, path, interface, method, args, start=False):
        assert (service_name, path, interface, method, start) == (
            PK, "/org/freedesktop/PolicyKit1/Authority", AUTH, "CheckAuthorization", True)
        (kind, who), action, details, flags, cid = args.unpack()
        assert kind == "system-bus-name" and who["name"] == ":1.16"
        assert not details and not flags and not cid
        assert action in ("org.spacewar.profiles.set", "org.spacewar.profiles.hold")
        return ((allowed, False, {}),)
    M["authorize"].__globals__["call"] = decision
    def named(callback):
        def dispatch(conn, sender, *args):
            return callback(conn, ":1.16", *args)
        return dispatch
    wire.register_object(OBJ, xml.interfaces[0], named(service.method),
                         named(service.get), named(service.set))
    wire.emit_signal(None, OBJ, API, "Ready", V("()", ()))
    wire.flush_sync(None)
    print("ready", flush=True)
    GLib.MainLoop().run()


class Peer(unittest.TestCase):
    def begin(self, accepted):
        import socket
        c, s = socket.socketpair()
        proc = sp.Popen([sys.executable, "-B", __file__, "peer-server", str(s.fileno()),
                         "1" if accepted else "0"], pass_fds=(s.fileno(),),
                         stdout=sp.PIPE, text=True)
        s.close()
        def stop():
            proc.terminate()
            proc.wait(timeout=5)
            proc.stdout.close()
        self.addCleanup(stop)
        self.c = connection(c.detach())
        self.addCleanup(self.c.close_sync, None)
        self.assertEqual(proc.stdout.readline(), "ready\n")

    def test_allowed(self):
        self.begin(True)
        self.assertEqual(properties(self.c)["ActiveProfile"], "balanced")
        seen = []
        self.c.signal_subscribe(None, PROPS, "PropertiesChanged", OBJ, None,
                Gio.DBusSignalFlags.NONE, lambda *args: seen.append(args[-1].unpack()))
        for p in M["NAMES"]:
            set_profile(self.c, p)
            self.assertEqual(properties(self.c)["ActiveProfile"], p)
        for _ in range(100):
            GLib.MainContext.default().iteration(False)
            if len(seen) == 3:
                break
            time.sleep(.005)
        self.assertEqual([x[1]["ActiveProfile"] for x in seen], list(M["NAMES"]))
        fast = hold(self.c, "performance")
        saver = hold(self.c, "power-saver")
        self.assertEqual(properties(self.c)["ActiveProfile"], "power-saver")
        release(self.c, saver)
        self.assertEqual(properties(self.c)["ActiveProfile"], "performance")
        set_profile(self.c, "balanced")
        self.assertFalse(properties(self.c)["ActiveProfileHolds"])
        with self.assertRaises(GLib.Error):
            release(self.c, fast)
        with self.assertRaises(GLib.Error):
            set_profile(self.c, "unknown")

    def test_denied(self):
        self.begin(False)
        with self.assertRaises(GLib.Error):
            set_profile(self.c, "performance")
        with self.assertRaises(GLib.Error):
            hold(self.c, "power-saver")
        self.assertEqual(properties(self.c)["ActiveProfile"], "balanced")


class Config(unittest.TestCase):
    def test_no_competing_manager(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertFalse(M["conflicts"](root))
            p = root/"etc/systemd/system/tlp.service"
            p.parent.mkdir(parents=True)
            p.touch()
            self.assertTrue(M["conflicts"](root))

    def test_service(self):
        unit = (USR/"lib/systemd/system/spacewar-profiles.service").read_text()
        self.assertIn("User=swprofile", unit)
        self.assertIn("ProtectSystem=strict", unit)
        self.assertIn("NoNewPrivileges=yes", unit)
        self.assertIn("ProtectKernelTunables=yes", unit)
        self.assertIn("ProtectControlGroups=yes", unit)
        self.assertIn("CapabilityBoundingSet=", unit)
        self.assertIn("RestrictAddressFamilies=AF_UNIX", unit)
        self.assertIn("PrivateDevices=yes", unit)
        self.assertNotIn("[Install]", unit)
        self.assertNotIn("WantedBy=", unit)
        preset = USR/"lib/systemd/system-preset/85-spacewar-opt-in.preset"
        self.assertIn("disable spacewar-profiles.service", preset.read_text().splitlines())
        self.assertIn("IgnoreOnIsolate=yes", unit)
        ET.parse(USR/"share/dbus-1/system.d/org.spacewar.Profiles.conf")
        tree = ET.parse(USR/"share/polkit-1/actions/org.spacewar.profiles.policy")
        for rule in tree.findall("action/defaults"):
            self.assertEqual(rule.find("allow_active").text, "yes")
            self.assertEqual(rule.find("allow_inactive").text, "no")
            self.assertEqual(rule.find("allow_any").text, "no")


    def test_systemd_first_boot_cannot_enable_provider(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for relative in (
                "lib/systemd/system/spacewar-profiles.service",
                "lib/systemd/system-preset/85-spacewar-opt-in.preset",
            ):
                p = root/"usr"/relative
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes((USR/relative).read_bytes())
            distro = root/"usr/lib/systemd/system-preset/90-distro.preset"
            distro.write_text("enable *\n")
            sp.run(["systemctl", "--root="+d, "preset", "spacewar-profiles.service"],
                   check=True, capture_output=True)
            result=sp.run(["systemctl", "--root="+d, "is-enabled", "spacewar-profiles.service"],
                          check=False, capture_output=True, text=True)
            self.assertEqual(result.stdout.strip(), "static")
            self.assertFalse(any((root/"etc/systemd/system").glob("*.wants/spacewar-profiles.service")))

    def test_build_constraints(self):
        src = (ROOT/"extras/build-server/bin/spacewar-build").read_text()
        self.assertIn("--what=sleep --mode=block", src)
        self.assertIn("IgnoreOnIsolate=yes", src)
        self.assertIn("--no-new-privs", src)
        self.assertIn('"${priority[@]}"', src)
        code = src[src.index("        priority=()"):src.index("        # The inhibitor holds")]
        code = code.replace("/usr/bin/spacewar-power-report", "report")
        shell = """set -euo pipefail
systemctl() { [[ $enabled == yes ]]; }
busctl() { printf '%s' "$reply"; }
report() { [[ $verify == good && $1 == --check-performance ]]; }
""" + code + '\nprintf "%s" "${priority[*]}"'
        for profile, enabled, verify, rc, weight in [
            ('s "performance"', "yes", "good", 0, "200"),
            ('s "performance"', "yes", "unknown", 69, ""),
            ('s "balanced"', "yes", "good", 0, ""),
            ('s "power-saver"', "yes", "good", 0, "25"),
            ('s "performance"', "no", "good", 0, ""),
            ('s "performance" --shell', "yes", "good", 0, "")]:
            p = sp.run(["/bin/bash", "-c", shell], capture_output=True, text=True,
                       env=dict(reply=profile, enabled=enabled, verify=verify))
            self.assertEqual(p.returncode, rc, p.stderr)
            if weight:
                self.assertIn("CPUWeight="+weight, p.stdout)
                self.assertIn("IOWeight="+weight, p.stdout)
            else:
                self.assertFalse(p.stdout)

    def test_holds_cancellation(self):
        class Fake:
            def __init__(self):
                self.got = []
            def emit_signal(self, *args):
                self.got.append(args)
        f = Fake()
        service = M["Service"](f)
        service.holds = {1:(":1.23", "power-saver", "test", "org.test"),
                         2:(":1.24", "performance", "test", "org.test")}
        self.assertEqual(service.active, "power-saver")
        service.vanished(f, DBUS, OBJ, DBUS, "", V("(sss)", (":1.23", ":1.23", "")))
        self.assertEqual(service.active, "performance")
        self.assertEqual(len(f.got), 1)
        self.assertEqual(f.got[0][3], "PropertiesChanged")
        body = f.got[0][4].unpack()
        self.assertEqual(body[1]["ActiveProfile"], "performance")
        service.vanished(f, DBUS, OBJ, DBUS, "", V("(sss)", (":1.24", ":1.24", "")))
        self.assertEqual(service.active, "balanced")

    def test_deny_untrusted_name(self):
        for name in (None, "", "org.test.forged", "system"):
            self.assertFalse(M["authorize"](None, name, "set"))

    def test_discharge(self):
        for usb in (None, 0, 1):
            for wl in (None, 0, 1):
                for status in ("Discharging", "Charging", "Full", "Unknown"):
                    result = {"battery":{"status":status}, "usb":{"online":usb}, "wireless":{"online":wl}}
                    self.assertEqual(POWER["discharging"](result), usb == wl == 0 and status == "Discharging")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        sys.exit(sp.call(["dbus-run-session", "--", sys.executable, "-B", __file__, "tests"]))
    if sys.argv[1] == "peer-server":
        peer_server(int(sys.argv[2]), sys.argv[3] == "1")
    mode = sys.argv.pop()
    if mode == "--peer":
        unittest.main(argv=[sys.argv[0], "Peer", "Config"], verbosity=2)
    elif mode == "provider":
        M["Service"](bus()).serve()
    elif mode in ("allow", "deny"):
        authority(mode == "allow")
    elif mode == "tests":
        unittest.main(verbosity=2)
    else:
        sys.exit("Запускайте тест без аргументов")

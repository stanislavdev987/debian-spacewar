#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline checks of installed GNOME 48 schemas and stock OSK model resources."""
import argparse
import ast
import json
import os
from pathlib import Path
import subprocess


def output(args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root", nargs="?", type=Path, default=Path("/"))
    ap.add_argument("--schema-dir", type=Path, help="isolated compiled schemas for a fixture")
    args = ap.parse_args()
    resource = args.root / "usr/share/gnome-shell/gnome-shell-osk-layouts.gresource"
    prefix = "/org/gnome/shell/osk-layouts/"
    names = set(output(["gresource", "list", resource]).splitlines())

    def keys(name, level="default"):
        path = prefix + name + ".json"
        assert path in names, name
        data = json.loads(output(["gresource", "extract", resource, path]))
        return [key for page in data["levels"] if page["level"] == level
                for row in page["rows"] for key in row]

    def letters(name, level):
        return {piece for key in keys(name, level) for piece in key.get("strings", [])}

    ru = set("абвгдеёжзийклмнопрстуфхцчшщъыьэюя")
    us = set("abcdefghijklmnopqrstuvwxyz")
    for name, alphabet in (("ru", ru), ("us", us)):
        assert alphabet <= letters(name, "default"), name
        assert {c.upper() for c in alphabet} <= letters(name, "shift"), name
        assert {"languageMenu", "levelSwitch", "hide", "delete"} <= {
            key.get("action") for key in keys(name)
        }, name

    for aux in ("digits", "number", "phone", "email", "url"):
        assert keys(aux), aux

    term = {int(k["keyval"], 16) for k in keys("us-extended") if "keyval" in k}
    assert {0xff09, 0xff0d, 0xff51, 0xff52, 0xff53, 0xff54, 0xffe3, 0xffe9} <= term
    ru_terminal = prefix + "ru-extended.json"
    if ru_terminal in names:
        assert ru <= letters("ru-extended", "default")
        print("Native Russian terminal layout resource found")
    else:
        print("GNOME 48: no native Russian terminal model; uses built-in US extended fallback")

    env = dict(os.environ, GSETTINGS_BACKEND="memory", XDG_CURRENT_DESKTOP="GNOME", LC_ALL="C")
    env["GSETTINGS_SCHEMA_DIR"] = str(args.schema_dir or args.root / "usr/share/glib-2.0/schemas")

    def setting(schema, key):
        return output(["gsettings", "get", schema, key], env=env)

    assert setting("org.gnome.desktop.a11y", "always-show-universal-access-status") == "true"
    assert setting("org.gnome.desktop.a11y.applications", "screen-keyboard-enabled") == "true"
    sources = ast.literal_eval(setting("org.gnome.desktop.input-sources", "sources"))
    assert {("xkb", "us"), ("xkb", "ru")} <= set(sources)
    enabled = setting("org.gnome.shell", "enabled-extensions")
    assert "spacewar-touch@spacewar.local" not in enabled
    print("SPACEWAR_NATIVE_OSK_DEFAULTS_OK (static schemas and exact resource files)")


if __name__ == "__main__":
    main()

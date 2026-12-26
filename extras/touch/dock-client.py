#!/usr/bin/python3
# SPDX-License-Identifier: MIT
# A small application for the dock case of test-shell.js: dock-client.py ID TITLE [small|dialog]
# A second start of the same ID opens a second window.
import sys

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gio, Gtk  # noqa: E402

ident, title = sys.argv[1], sys.argv[2]
mode = sys.argv[3] if len(sys.argv) > 3 else ''
small = mode == 'small'
app = Gtk.Application(application_id=ident, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)


def activate(app):
    window = Gtk.ApplicationWindow(application=app, title=title)
    window.set_titlebar(Gtk.HeaderBar())
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                  margin_top=24, margin_start=24, margin_end=24)
    box.append(Gtk.Entry(placeholder_text='Поиск'))
    grid = Gtk.Grid(row_spacing=24, column_spacing=24, halign=Gtk.Align.CENTER)
    for i in range(4 if small else 12):
        grid.attach(Gtk.Button(label=f'Папка {i + 1}', width_request=130, height_request=110),
                    i % (2 if small else 3), i // (2 if small else 3), 1, 1)
    box.append(grid)
    # It fits the low screen of the landscape.
    window.set_child(Gtk.ScrolledWindow(child=box))
    if small:
        window.set_default_size(340, 380)
    else:
        window.maximize()
    window.present()
    window.set_focus(None)
    if mode == 'dialog':
        dialog = Gtk.Window(application=app, title=f'{title}: диалог', transient_for=window)
        dialog.set_default_size(320, 220)
        dialog.set_child(Gtk.Label(label='Диалог'))
        dialog.present()


app.connect('activate', activate)
app.run([])

#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Test client of the "erase" case: one text field, its value is written to a file.
# Argument: toolkit-purpose, for example web-password, gtk3-text or gtk4-text.
# gtk4-lift max|full|small|none: a window with its field at the bottom (none: no field),
# for the place of the window over the keyboard.
import sys

import gi

toolkit, purpose = sys.argv[1].split('-')
gi.require_version('Gtk', '4.0' if toolkit == 'gtk4' else '3.0')
from gi.repository import GLib, Gtk  # noqa: E402


def save(text):
    GLib.file_set_contents('/tmp/erase-value', text.encode())


window = Gtk.Window(title=f'erase {sys.argv[1]}')
window.set_default_size(500, 300)
if purpose == 'lift':
    mode = sys.argv[2]
    window.set_title(f'lift {mode}')
    window.set_default_size(340, 320)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    box.append(Gtk.Label(label=mode, vexpand=True))
    if mode != 'none':
        entry = Gtk.Entry(height_request=50, margin_bottom=8)
        box.append(entry)
    window.set_child(box)
    if mode in ('max', 'none'):
        window.maximize()
    elif mode == 'full':
        window.fullscreen()
    window.present()
    if mode != 'none':
        entry.grab_focus()
elif toolkit == 'web':
    gi.require_version('WebKit2', '4.1')
    from gi.repository import WebKit2

    # The page puts the value of the field into its title. A title loses the spaces at its
    # ends, so the value stands between "v:" and "|".
    view = WebKit2.WebView()
    view.connect('notify::title', lambda *_: (view.get_title() or '').startswith('v:') and save(view.get_title()[2:-1]))
    view.load_html(f'<input id=i type={purpose} style="font-size:30px;position:fixed;left:5px;top:5px;'
                   'width:92vw;height:90vh"><script>i.focus();setInterval(()=>{document.title="v:"+i.value+"|"},50)'
                   '</script>', 'http://localhost/')
    window.add(view)
    window.show_all()
    view.grab_focus()
else:
    entry = Gtk.Entry(vexpand=True)
    if purpose == 'password':
        entry.set_visibility(False)
        entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
    entry.connect('changed', lambda *_: save(entry.get_text()))
    if toolkit == 'gtk4':
        window.set_child(entry)
        window.present()
    else:
        window.add(entry)
        window.show_all()
    entry.grab_focus()
    save('')
GLib.MainLoop().run()

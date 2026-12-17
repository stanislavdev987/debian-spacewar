"""Transparent one-click acceptance in the actual user GNOME desktop."""
import os,socket,threading
import gi
gi.require_version('Gtk','4.0')
from gi.repository import Gio,GLib,Gtk

ROOT='/run/spacewar-generation'
class Accept(Gtk.Application):
    def __init__(self):
        super().__init__(application_id='org.debian.Spacewar.KeepGeneration')
        self.controls=None
        self.choice=Gio.SimpleAction.new('keep',None)
        self.choice.set_enabled(False)
        self.choice.connect('activate',self.activated)
        self.add_action(self.choice)

    def activated(self,*_):
        if self.controls is None:return
        window,line,keep=self.controls
        self.choice.set_enabled(False)
        threading.Thread(target=self.confirm,args=(window,line,keep),daemon=True).start()
    def do_activate(self):
        if self.get_active_window():
            self.get_active_window().present();return
        window=Gtk.ApplicationWindow(application=self,title='Оставить эту версию Debian?',default_width=420)
        box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=16,
                    margin_top=20,margin_bottom=20,margin_start=20,margin_end=20)
        line=Gtk.Label(label='Если рабочий стол открылся нормально, оставьте эту версию. Предыдущая останется доступна для отката.',wrap=True)
        row=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=10)
        keep=Gtk.Button(label='Оставить эту версию');keep.add_css_class('suggested-action')
        close=Gtk.Button(label='Не сейчас')
        keep.set_action_name('app.keep')
        self.controls=(window,line,keep)
        window.connect('close-request',self.close_window)
        self.choice.set_enabled(True)
        close.connect('clicked',lambda _:window.close())
        row.append(keep);row.append(close);box.append(line);box.append(row);window.set_child(box);window.set_default_widget(keep);window.present();keep.grab_focus()
    def close_window(self,*_):
        self.controls=None
        self.choice.set_enabled(False)
        return False

    def confirm(self,window,line,keep):
        try:
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(10);s.connect(ROOT+'/accept.sock');s.sendall(b'KEEP\n');s.shutdown(socket.SHUT_WR)
                ok=s.recv(16)==b'KEPT\n'
        except OSError:ok=False
        if ok:GLib.idle_add(window.close);return
        def display():
            line.set_text('Debian не смог сохранить выбор. Предыдущая версия осталась доступна.')
            if self.controls is not None:self.choice.set_enabled(True)
            return False
        GLib.idle_add(display)

if __name__=='__main__' and os.geteuid()>=1000 and os.path.exists(ROOT+'/accept.sock'):
    Accept().run()

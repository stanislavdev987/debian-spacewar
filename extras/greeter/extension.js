// SPDX-License-Identifier: MIT
// GNOME 48, greeter only. GDM still owns the list of users, authentication,
// session menu and keyboard. Leave the stock layout on other displays.
import AccountsService from 'gi://AccountsService';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GnomeDesktop from 'gi://GnomeDesktop';
import St from 'gi://St';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {getInputSourceManager} from 'resource:///org/gnome/shell/ui/status/keyboard.js';
import {Avatar} from 'resource:///org/gnome/shell/ui/userWidget.js';
import {Accounts, createLabel, tr} from './accounts.js';
import {safeArea, place, recent} from './geometry.js';
import {panelLayout} from './logic.js';
import {Keys} from './keys.js';

const {CENTER} = Clutter.ActorAlign;
const {HORIZONTAL, VERTICAL} = Clutter.Orientation;
const ICONS = '/usr/share/gnome-shell/extensions/spacewar-touch@spacewar.local/icons/';
const icon = name => new Gio.FileIcon({file: Gio.File.new_for_path(ICONS + name + '.svg')});
const symbol = name => new St.Icon({icon_name: name, y_align: CENTER});
const label = (text, style = '') => new St.Label({
    text, style_class: style, x_align: CENTER, y_align: CENTER,
});

function row(...children) {
    const box = new St.BoxLayout({style_class: 'swg-row', x_align: CENTER, y_align: CENTER});
    for (const child of children)
        box.add_child(child);
    return box;
}

class Greeter {
    constructor(dialog, screen, fail, first) {
        this.d = dialog;
        this.p = dialog._authPrompt;
        this._fail = fail;
        this._first = first;
        this._undo = [];
        this._signals = [];
        this._screen = screen;
        this._accounts = new Accounts();
        try {
            this._build();
        } catch (error) {
            this.destroy();
            throw error;
        }
    }

    _watch(object, signal, fn) {
        const id = object.connect(signal, (...args) => {
            if (this._gone)
                return;
            try {
                fn(...args);
            } catch (e) {
                this._fail(e);
            }
        });
        this._signals.push([object, id]);
    }

    _style(actor, name) {
        actor.add_style_class_name(name);
        this._undo.push(() => actor.remove_style_class_name(name));
    }

    _own(actor) {
        this._undo.push(() => actor.destroy());
        return actor;
    }

    _build() {
        const {d, p} = this;
        if (!p?._mainBox || !p.cancelButton || !p._userWell || !p._defaultButtonWell ||
            !p._spinner || !p._authList || !d._sessionMenuButton?._button ||
            !d._userList?._items || typeof d._getCenterActorAllocation !== 'function')
            throw new Error('Unsupported GNOME login dialog');
        this._style(d.get_parent(), 'swg-wallpaper');
        this._style(d, 'swg-login');
        const logoVisible = d._logoBin.visible;
        d._logoBin.hide();
        this._undo.push(() => { d._logoBin.visible = logoVisible; });
        this._style(Main.panel, 'swg-panel');
        const panel = Main.panel;
        const panelStyle = panel.style;
        const leftX = panel._leftBox.translation_x;
        const rightX = panel._rightBox.translation_x;
        const date = panel.statusArea.dateMenu.container;
        const dateVisible = date.visible;
        date.hide();
        this._undo.push(() => {
            panel.style = panelStyle;
            panel._leftBox.translation_x = leftX;
            panel._rightBox.translation_x = rightX;
            date.visible = dateVisible;
        });
        this._clock();
        this._prompt();
        this._sessions();
        this._sources();
        this._layout();
        const queue = () => this._queue();
        this._watch(p, 'prompted', () => this._sync());
        this._watch(p, 'notify::visible', () => this._sync());
        this._watch(p._userWell, 'notify::child', () => this._sync());
        this._watch(p._authList, 'notify::visible', () => this._sync());
        this._watch(d._userSelectionBox, 'notify::visible', queue);
        this._watch(d._userList, 'item-added', queue);
        this._watch(Main.keyboard, 'visibility-changed', queue);
        this._watch(Main.layoutManager.modalDialogGroup, 'child-added', queue);
        const box = Main.layoutManager.keyboardBox;
        for (const signal of ['child-added', 'child-removed', 'notify::height'])
            this._watch(box, signal, queue);
        this.update(this._screen);
    }

    _clock() {
        const time = label('', 'swg-time');
        const date = label('', 'swg-date');
        const clock = this.clock = this._own(new St.BoxLayout({
            orientation: VERTICAL, visible: false, style_class: 'swg-clock',
        }));
        clock.add_child(date);
        clock.add_child(time);
        this.d.get_parent().add_child(clock);
        const wall = new GnomeDesktop.WallClock({time_only: true});
        this._undo.push(() => wall.run_dispose());
        const tick = () => {
            time.text = wall.clock.trim();
            const day = GLib.DateTime.new_now_local().format(tr('%A, %-d %B', '%A, %B %-d'));
            date.text = day.charAt(0).toUpperCase() + day.slice(1);
            this._queue();
        };
        this._watch(wall, 'notify::clock', tick);
        tick();
    }

    _addButton() {
        const button = this._own(new St.Button({
            style_class: 'swg-action', accessible_name: createLabel, x_align: CENTER,
            can_focus: true, child: row(symbol('system-users-symbolic'), label(createLabel)),
        }));
        this._watch(button, 'clicked', () => {
            if (this.p.visible) {
                if (!this.p.cancelButton.reactive)
                    return;
                this.p.cancel();
            }
            this._accounts.open();
        });
        return button;
    }

    _prompt() {
        const {p, d} = this;
        const well = p._defaultButtonWell;
        const binding = well.get_constraints()[0];
        if (binding) {
            well.remove_constraint(binding);
            this._undo.push(() => well.add_constraint(binding));
        }
        const go = this.go = this._own(new St.Button({
            style_class: 'spacewar-go swg-go', accessible_name: tr('Войти', 'Sign in'),
            x_align: CENTER, y_align: CENTER, can_focus: false,
            child: new St.Icon({gicon: icon('spacewar-right-symbolic')}),
        }));
        // Exactly the same native signal as pressing Return in the current
        // prompt. Never read or replace GDM's entry, PAM question or response.
        this._watch(go, 'clicked', () => {
            if (p._entry?.reactive && !p._authList.visible)
                p._entry.clutter_text.activate();
        });
        well.add_child(go);
        const spin = () => (go.opacity = 255 - p._spinner.opacity);
        this._watch(p._spinner, 'notify::opacity', spin);
        spin();
        this._style(p._mainBox, 'swg-capsule');
        const who = this.who = this._own(new St.Button({
            style_class: 'swg-who', x_align: CENTER, can_focus: true, visible: false,
        }));
        p.insert_child_at_index(who, 0);
        this._watch(who, 'clicked', () => {
            if (p.cancelButton.reactive)
                p.cancel(); // return to GDM's own filtered list, clearing the old prompt
        });
        this._undo.push(() => {
            p._userWell.show();
            d._updateCancelButton();
        });
        const actions = this.actions = this._own(row());
        actions.add_style_class_name('swg-actions');
        p.insert_child_above(actions, p._mainBox);
        actions.add_child(this._addButton());
        d._userSelectionBox.add_child(this._addButton());
    }

    // Move the existing session button, preserving GDM's item activation,
    // policy, current user's default and the "already logged in" restriction.
    _sessions() {
        const menu = this.d._sessionMenuButton;
        if (menu._items.size < 2)
            return;
        const btn = menu._button;
        const oldChild = btn.child;
        const oldStyle = btn.style_class;
        const oldVisible = btn.visible;
        const popup = menu._menu;
        const alignment = popup._arrowAlignment;
        const side = popup.actor._userArrowSide;
        this._style(popup.actor, 'swg-sessions');
        // Opening a menu drops entry focus. The keyboard then slides away
        // and the whole prompt moves, without changing the button's size.
        let reposition = 0;
        this._watch(this.p, 'notify::allocation', () => {
            if (!popup.isOpen || reposition)
                return;
            reposition = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                reposition = 0;
                if (popup.isOpen)
                    popup.actor.queue_relayout();
                return GLib.SOURCE_REMOVE;
            });
        });
        const title = label('', 'swg-session');
        const content = row(symbol('video-display-symbolic'), title, symbol('pan-down-symbolic'));
        this._undo.push(() => {
            if (reposition)
                GLib.source_remove(reposition);
            menu.close();
            popup._arrowAlignment = alignment;
            popup.actor._userArrowSide = side;
            if (btn.get_parent() === this.actions)
                this.actions.remove_child(btn);
            menu.set_child(btn);
            btn.style_class = oldStyle;
            btn.visible = oldVisible;
            btn.set_child(oldChild);
            content.destroy();
        });
        popup._arrowAlignment = 0.5;
        popup.actor._userArrowSide = St.Side.TOP;
        menu.set_child(null);
        btn.style_class = 'swg-action';
        btn.set_child(content);
        this.actions.add_child(btn);
        const update = () => {
            btn.visible = menu.visible && menu.opacity > 0;
            title.text = menu._items.get(menu._activeSessionId)?.label?.text ??
                tr('Среда', 'Session');
        };
        this._watch(menu, 'notify::visible', update);
        this._watch(menu, 'notify::opacity', update);
        this._watch(menu, 'session-activated', update);
        // Default-session-name-changed can arrive after the initial prompt.
        const original = menu.setActiveSession;
        menu.setActiveSession = function (id) {
            original.call(this, id);
            update();
        };
        this._undo.push(() => { delete menu.setActiveSession; });
        update();
    }

    // Shell 48's greeter reads locale1 rather than the input sources in
    // Debian-gdm's dconf profile. Preserve every system layout and its order.
    _sources() {
        const manager = getInputSourceManager();
        const system = manager._settings;
        const read = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(system), 'inputSources')?.get;
        if (!read || Object.hasOwn(system, 'inputSources'))
            return;
        const settings = new Gio.Settings({schema_id: 'org.gnome.desktop.input-sources'});
        Object.defineProperty(system, 'inputSources', {
            configurable: true,
            get() {
                const sources = [...read.call(system)];
                for (const [type, id] of settings.get_value('sources').recursiveUnpack()) {
                    if (type === 'xkb' && !sources.some(s => s.type === type && s.id === id))
                        sources.push({type, id});
                }
                return sources;
            },
        });
        this._undo.push(() => {
            delete system.inputSources;
            manager.reload();
        });
        this._watch(settings, 'changed::sources', () => manager.reload());
        manager.reload();
    }

    _identity(user) {
        const name = user.get_real_name() || user.get_user_name();
        const text = label(name, 'swg-name');
        const image = user.get_icon_file();
        let avatar;
        if (image && GLib.file_test(image, GLib.FileTest.IS_REGULAR)) {
            avatar = new Avatar(user, {styleClass: 'swg-avatar', iconSize: 96});
            avatar.update();
        } else {
            avatar = new St.Bin({
                style_class: 'swg-avatar', child: label([...name][0].toUpperCase()),
            });
        }
        avatar.x_align = CENTER;
        const stack = this._identityBox = new St.BoxLayout({style_class: 'swg-identity'});
        stack.add_child(avatar);
        stack.add_child(row(text, symbol('pan-down-symbolic')));
        this.who.accessible_name = name + ', ' + tr('Выбрать пользователя', 'Select user');
        this.who.child?.destroy();
        this.who.child = stack;
    }

    _sync() {
        const {d, p} = this;
        const user = p.visible && !d._disableUserList && !p._authList.visible ? d._user : null;
        if (user && user !== this._shown)
            this._identity(user);
        this._shown = user;
        this.who.visible = !!user;
        p._userWell.visible = !user;
        if (user)
            p.cancelButton.hide();
        else
            d._updateCancelButton();
        this.go.visible = !p._authList.visible;
        this.actions.visible = !p._authList.visible;
        this._queue();
    }

    _select() {
        const d = this.d;
        if (!this._first || !d._userListLoaded || !d._userSelectionBox.visible ||
            d._disableUserList || d._user || d._timedLoginUserListHold || this.p.visible)
            return;
        // Only once, never on a failed password, cancellation or rotation. Do
        // not start a passwordless login or override an in-progress selection.
        this._first = false;
        const item = recent([...d._userList._items.values()]);
        if (item?.user.get_password_mode() === AccountsService.UserPasswordMode.REGULAR &&
            !item.user.get_locked() && !item.user.is_system_account())
            item.emit('activate');
    }

    _layout() {
        const {d, p} = this;
        const original = d._getCenterActorAllocation;
        d._getCenterActorAllocation = (container, actor) => {
            const stock = original.call(d, container, actor);
            if (actor !== p || !this._area)
                return stock;
            try {
                const {box} = this._measure(stock.x2 - stock.x1, stock.y2 - stock.y1);
                return new Clutter.ActorBox({
                    x1: box.x, y1: box.y, x2: box.x + box.w, y2: box.y + box.h,
                });
            } catch (e) {
                this._fail(e);
                return stock;
            }
        };
        this._undo.push(() => {
            delete d._getCenterActorAllocation;
            d.queue_relayout();
        });
        this._watch(p, 'notify::allocation', () => this._positionClock());
    }

    _measure(w, h) {
        const clockHeight = this.clock.get_preferred_height(this._area.clockEnd - this._area.left)[1];
        return place(this._area, Main.layoutManager.primaryMonitor.height, this._kb,
            {w, h}, clockHeight);
    }

    _positionClock() {
        if (!this._area || !this.p.visible) {
            this.clock.hide();
            return;
        }
        const {clock} = this._measure(this.p.width, this.p.height);
        this.clock.visible = !!clock;
        if (clock) {
            this.clock.set_position(clock.x, clock.y);
            this.clock.width = clock.w;
        }
    }

    _keyboard() {
        const actor = Main.keyboard.keyboardActor;
        if (this._actor && this._actor !== actor)
            this._detach();
        if (!actor || actor === this._actor || !actor.get_parent())
            return;
        this._actor = actor;
        this._oldStyle = actor.style;
        this._actorId = actor.connect('destroy', () => this._detach(false));
        // Reuse only the locked keyboard layout. No keyboard-event hooks,
        // desktop shortcuts, clipboard, emoji or text recording in the greeter.
        this._keys = new Keys(actor, {
            icon, screen: () => this._screen, locked: () => true,
            clear() {}, fail: this._fail,
        });
    }

    _detach(alive = true) {
        if (this._actor && alive) {
            this._actor.disconnect(this._actorId);
            this._actor.style = this._oldStyle;
        }
        this._keys?.destroy(alive);
        this._keys = this._actor = null;
    }

    update(screen) {
        this._screen = screen;
        this._keys?.relayout();
        this._queue();
    }

    _queue() {
        if (this._idle || this._gone)
            return;
        this._idle = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._idle = 0;
            try {
                this._refresh();
            } catch (e) {
                this._fail(e);
            }
            return GLib.SOURCE_REMOVE;
        });
    }

    _refresh() {
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return;
        this._select();
        this._keyboard();
        const {width, height} = monitor;
        const {side, edge, inset} = this._screen;
        if (this._actor) {
            const style = side === 'bottom' ? 'padding-bottom: ' + (edge + 6) + 'px;' : this._oldStyle;
            if (this._actor.style !== style)
                this._actor.style = style;
        }
        this._kb = Main.keyboard.visible ? Main.layoutManager.keyboardBox.height : 0;
        this._accounts.positionConfirmation(width, height, this._kb);
        const a = this._area = safeArea(this._screen, width, height, this._kb);
        // Panel.vfunc_allocate uses the full width even when the stylesheet
        // specifies padding. Move the actual boxes, including their hit areas.
        const left = side === 'top' ? inset : Math.max(a.left, 26);
        const right = Math.max(width - a.right, 26);
        const panel = Main.panel;
        const rtl = panel.get_text_direction() === Clutter.TextDirection.RTL;
        panel._leftBox.translation_x = rtl ? -right : left;
        panel._rightBox.translation_x = rtl ? left : -right;
        const style = 'height: ' + a.top + 'px;';
        if (panel.style !== style)
            panel.style = style;
        const tight = a.wide && height - this._kb < 280;
        for (const actor of [this.d, this.clock]) {
            for (const [name, on] of [['swg-wide', a.wide], ['swg-compact', a.compact], ['swg-tight', tight]]) {
                if (on)
                    actor.add_style_class_name(name);
                else
                    actor.remove_style_class_name(name);
            }
        }
        if (this._identityBox)
            this._identityBox.orientation = a.compact ? HORIZONTAL : VERTICAL;
        this.d.queue_relayout();
        this._positionClock();
    }

    destroy() {
        if (this._gone)
            return;
        this._gone = true;
        if (this._idle)
            GLib.source_remove(this._idle);
        for (const [actor, id] of this._signals)
            actor.disconnect(id);
        this._accounts.destroy();
        this._detach();
        this.d.remove_style_class_name('swg-wide');
        this.d.remove_style_class_name('swg-compact');
        this.d.remove_style_class_name('swg-tight');
        for (const undo of this._undo.reverse()) {
            try {
                undo();
            } catch (error) {
                console.error('Spacewar GDM restore', error);
            }
        }
    }
}

export default class SpacewarGreeter extends Extension {
    enable() {
        if (Main.sessionMode.currentMode !== 'gdm' || !Main.sessionMode.isGreeter)
            return;
        this._active = true;
        this._first = true;
        this._monitors = Main.layoutManager.connect('monitors-changed', () => this._query());
        this._startup = Main.layoutManager.connect('startup-complete', () => this._query());
        this._settings = new Gio.Settings({schema_id: 'org.gnome.login-screen'});
        this._policy = this._settings.connect('changed', () => this._query());
        if (!Main.layoutManager._startingUp)
            this._query();
    }

    _query() {
        this._pending?.cancel();
        const d = Main.screenShield?._dialog;
        if (!d || this._settings.get_boolean('disable-user-list') ||
            this._settings.get_boolean('banner-message-enable') ||
            !['', '/usr/share/images/vendor-logos/logo-text-version-64.png']
                .includes(this._settings.get_string('logo'))) {
            this._restore();
            return;
        }
        const query = this._pending = new Gio.Cancellable();
        const dest = 'org.gnome.Mutter.DisplayConfig';
        Gio.DBus.session.call(dest, '/org/gnome/Mutter/DisplayConfig', dest, 'GetCurrentState',
            null, null, Gio.DBusCallFlags.NONE, 4000, query, (bus, result) => {
                if (query.is_cancelled() || !this._active || this._failed)
                    return;
                try {
                    const screen = panelLayout(bus.call_finish(result).recursiveUnpack());
                    if (!screen || !Main.layoutManager.primaryMonitor || d !== Main.screenShield._dialog) {
                        this._restore();
                        return;
                    }
                    if (this._ui) {
                        this._ui.update(screen);
                        return;
                    }
                    this._ui = new Greeter(d, screen, e => this._fallback(e), this._first);
                    this._first = false;
                    this._destroyId = d.connect('destroy', () => this._restore(true));
                } catch (e) {
                    this._fallback(e);
                }
            });
    }

    _fallback(error) {
        if (this._failed || !this._active)
            return;
        console.error('Spacewar GDM returning to the stock login screen', error);
        // Never destroy actors in the middle of Clutter allocation.
        this._failed = GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
            this._failed = 0;
            this.disable();
            return GLib.SOURCE_REMOVE;
        });
    }

    _restore(destroying = false) {
        if (!this._ui)
            return;
        if (!destroying)
            this._ui.d.disconnect(this._destroyId);
        this._ui.destroy();
        this._ui = null;
    }

    disable() {
        if (!this._active)
            return;
        this._active = false;
        if (this._failed)
            GLib.source_remove(this._failed);
        this._failed = 0;
        this._pending?.cancel();
        Main.layoutManager.disconnect(this._monitors);
        Main.layoutManager.disconnect(this._startup);
        this._settings.disconnect(this._policy);
        this._restore();
    }
}

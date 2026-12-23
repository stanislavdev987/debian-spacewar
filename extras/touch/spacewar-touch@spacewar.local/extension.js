// SPDX-License-Identifier: MIT
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import GUdev from 'gi://GUdev';
import Graphene from 'gi://Graphene';
import Meta from 'gi://Meta';
import St from 'gi://St';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as SystemActions from 'resource:///org/gnome/shell/misc/systemActions.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {MODS, mergedKeys, PAD, chord, panelInset, panelLayout, physicalKeyboard, shortcutCharacters} from './logic.js';

const KBSETTING = 'screen-keyboard-enabled';
const KEYBOARD = Clutter.InputDeviceType.KEYBOARD_DEVICE;
const TERMINAL = Clutter.InputContentPurpose.TERMINAL;

function isSpacewarKernel() {
    try {
        const [, bytes] = Gio.File.new_for_path('/proc/device-tree/compatible').load_contents(null);
        let text = '';
        for (const byte of bytes)
            text += String.fromCharCode(byte);
        return /(?:^|\0)(?:qcom,sm7325|nothing,spacewar|spacewar)(?:\0|$)/.test(text);
    } catch (e) {
        return false;
    }
}

export default class SpacewarTouch extends Extension {
    enable() {
        // GNOME 48 private OSK ABI: fail before changing the session if API is absent.
        if (!Meta.is_wayland_compositor() || !Main.keyboard ||
            !Main.layoutManager.keyboardBox || !Main.keyboard.open)
            return;
        // The extension is installed in every image, but only the A063 phone
        // display owns this cutout. Do not touch the QEMU/desktop panel or
        // block GNOME Shell's extension D-Bus service on non-phone systems.
        if (!isSpacewarKernel())
            return;
        this._active = true;
        this._sessionSignals = [];
        this._signals = [];
        this._layoutKey = null;
        this._user = null;
        Main.panel.add_style_class_name('spacewar-macos-statusbar');
        this._createButtons();
        const {_leftBox: left, _rightBox: right} = Main.panel;
        this._watchSession(Main.layoutManager, 'monitors-changed', () => this._updatePanel());
        this._watchSession(Main.panel, 'notify::text-direction', () => this._placeInset());
        // Other extensions may insert their items before the inset.
        for (const box of [left, right])
            this._watchSession(box, 'child-added', () => this._placeInset());
        // The panel handles this signal first, so its own items are already placed.
        this._watchSession(Main.sessionMode, 'updated', () => this._syncMode());
        // Connected after the panel's own handler, so no frame shows another background.
        this._watchSession(Main.overview, 'showing', () => this._syncOverview(true));
        this._watchSession(Main.overview, 'hiding', () => this._syncOverview(false));
        this._syncOverview(Main.overview.visible);
        this._syncMode();
        this._updatePanel();
    }

    // Themes make the panel transparent in the overview. Keep its usual background.
    _syncOverview(shown) {
        Main.panel.remove_style_pseudo_class('overview');
        if (shown)
            this._recent.add_style_pseudo_class('checked');
        else
            this._recent.remove_style_pseudo_class('checked');
    }

    // The lock screen keeps the inset, the height and the item sizes. The buttons
    // and the input hooks are user-only.
    _syncMode() {
        const user = !Main.sessionMode.isLocked;
        // The workspace dots change the width of Activities, and with it the position
        // of everything on the left. The panel shows it again on each mode change.
        Main.panel.statusArea.activities?.container.hide();
        if (user && !this._user)
            this._enableUser();
        else if (!user && this._user)
            this._disableUser();
        this._user = user;
        this._placeInset();
    }

    _enableUser() {
        this._user = true;
        this._os = new Gio.Settings({schema_id: 'org.gnome.desktop.a11y.applications'});
        this._restore = this._os.get_user_value(KBSETTING);
        this._seat = global.stage.context.get_backend().get_default_seat();
        this._udev = new GUdev.Client({subsystems: ['input']});
        this._mods = new Set();
        this._page = null;
        this._manual = false;
        this._synthetic = false;
        this._overrideHardware = false;
        this._physicalNodes = new Set();
        this._recent.show();
        this._panel.container.show();
        const actions = SystemActions.getDefault();
        const updateLock = () => {
            this._lock.visible = actions.canLockScreen;
        };
        this._watch(actions, 'notify::can-lock-screen', updateLock);
        updateLock();

        // Patch only the instance in the user session, never shell resources or GDM.
        this._watch(Main.layoutManager.keyboardBox, 'child-added', () => this._queueAttach());
        this._watch(Main.layoutManager.keyboardBox, 'child-removed', () => this._queueAttach());
        this._watch(this._seat, 'device-added', () => this._once(() => this._deviceChanged()));
        this._watch(this._seat, 'device-removed', () => this._once(() => this._deviceChanged()));
        this._watch(global.display, 'notify::focus-window', () => {
            this._manual = false;
            this._clear();
            this._removeHandle();
        });
        // Track the last physical input without consuming an event.
        this._watch(global.stage, 'captured-event', (_stage, event) => {
            const type = event.type();
            if (type === Clutter.EventType.KEY_PRESS && !this._synthetic &&
                this._physicalNodes.has(event.get_source_device()?.get_device_node())) {
                this._manual = false;
                this._clear();
                Main.keyboard.close();
            }
            return Clutter.EVENT_PROPAGATE;
        });
        this._os.set_boolean(KBSETTING, true);
        this._deviceChanged();
        this._attach();
    }

    _icon(name) {
        return new Gio.FileIcon({file: Gio.File.new_for_path(`${this.path}/icons/${name}.svg`)});
    }

    _createButtons() {
        // Looks like Activities with one workspace, but its width never changes.
        // The same name gives it the same theme rules.
        this._recent = new St.Button({
            name: 'panelActivities',
            style_class: 'panel-button spacewar-recent', accessible_name: 'Недавние',
            can_focus: true, reactive: true, track_hover: true, width: 44,
            child: new St.Widget({
                style_class: 'workspace-dot spacewar-recent-pill',
                x_align: Clutter.ActorAlign.CENTER, y_align: Clutter.ActorAlign.CENTER,
            }),
        });
        this._recent.connect('clicked', () => {
            if (Main.overview.shouldToggleByCornerOrButton())
                Main.overview.toggle();
        });
        Main.panel._leftBox.insert_child_at_index(this._recent, 0);
        this._panel = new PanelMenu.Button(0.5, 'Клавиатура, окна и масштаб');
        this._panel.add_child(new St.Icon({
            gicon: this._icon('spacewar-keyboard-symbolic'), style_class: 'spacewar-touch-indicator',
        }));
        this._panel.menu.actor.add_style_class_name('spacewar-touch-menu');
        const item = (name, action) => this._panel.menu.addAction(name, () => {
            this._panel.menu.close();
            this._once(action);
        });
        item('Экранная клавиатура', () => this._toggle());
        this._scale = new PopupMenu.PopupSubMenuMenuItem('Масштаб окон');
        this._scale.hide();
        this._panel.menu.addMenuItem(this._scale);
        item('Развернуть / восстановить', () => this._windowMode('toggle'));
        item('Переместить окно', () => this._windowMode('move'));
        item('Изменить размер окна', () => this._windowMode('resize'));
        item('Обзор приложений', () => Main.overview.toggle());
        this._panel.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        item('Автопоказ с USB / Bluetooth', () => {
            this._overrideHardware = !this._overrideHardware;
            Main.notify('Spacewar Touch', this._overrideHardware
                ? 'Автопоказ разрешён' : 'Автопоказ при подключении клавиатуры выключен');
            this._deviceChanged();
        });
        Main.panel.addToStatusArea('spacewar-touch', this._panel, 1, 'left');
        const actions = SystemActions.getDefault();
        this._lock = new St.Button({
            style_class: 'panel-button spacewar-touch-lock', accessible_name: 'Заблокировать экран',
            can_focus: true, reactive: true, track_hover: true,
            child: new St.Icon({gicon: this._icon('spacewar-lock-keyhole-symbolic')}),
        });
        this._lock.connect('clicked', () => {
            if (actions.canLockScreen)
                actions.activateLockScreen();
        });
        Main.panel._leftBox.add_child(this._lock);
        // Shown by _enableUser(): the lock screen must not offer them.
        this._recent.hide();
        this._panel.container.hide();
        this._lock.hide();
    }

    _disableUser() {
        this._user = false;
        for (const id of this._idle ?? [])
            GLib.source_remove(id);
        this._idle?.clear();
        this._queued = false;
        for (const [obj, id] of this._signals)
            obj.disconnect(id);
        this._signals = [];
        this._detach();
        this._removeHandle();
        this._panel.menu.close();
        this._recent.hide();
        this._panel.container.hide();
        this._lock.hide();
        if (this._os.get_boolean(KBSETTING)) {
            if (this._restore)
                this._os.set_value(KBSETTING, this._restore);
            else
                this._os.reset(KBSETTING);
        }
        this._physicalNodes.clear();
        this._restore = this._os = this._udev = this._seat = null;
    }

    _resetPanel() {
        this._layoutKey = null;
        this._strut?.destroy();
        this._inset?.destroy();
        this._strut = this._inset = null;
        this._scale?.hide();
        if (!this._original)
            return;
        const {clock, timeOnly, height} = this._original;
        this._original = null;
        Main.panel.remove_style_class_name('spacewar-phone');
        clock.time_only = timeOnly;
        Main.panel.set_height(height);
    }

    _updatePanel() {
        this._query?.cancel();
        const query = this._query = new Gio.Cancellable();
        const dest = 'org.gnome.Mutter.DisplayConfig';
        Gio.DBus.session.call(dest, '/org/gnome/Mutter/DisplayConfig', dest, 'GetCurrentState',
            null, null, Gio.DBusCallFlags.NONE, 4000, query, (bus, result) => {
                if (query.is_cancelled())
                    return;
                try {
                    const layout = panelLayout(bus.call_finish(result).recursiveUnpack());
                    if (!layout)
                        this._resetPanel();
                    else if (Main.layoutManager.primaryMonitor)
                        this._applyPanel(layout);
                } catch (err) {
                    // Keep the last known layout.
                    console.error('Spacewar Touch:', err);
                }
            });
    }

    // Changes values in place: the panel is never reset between two layouts.
    _applyPanel(layout) {
        const {scale, scales, side, edge, portrait} = layout;
        const {width, height} = Main.layoutManager.primaryMonitor;
        const key = JSON.stringify([layout, width, height]);
        if (key === this._layoutKey)
            return;
        this._layoutKey = key;
        this._layout = layout;

        const panel = Main.panel;
        const clock = panel.statusArea.dateMenu._clock;
        this._original ??= {
            clock, timeOnly: clock.time_only,
            height: panel.natural_height_set ? panel.natural_height : -1,
        };
        panel.add_style_class_name('spacewar-phone');
        clock.time_only = portrait || this._original.timeOnly;
        // Level with the camera when it is above the panel. Items are centered.
        panel.set_height(side === 'top' ? edge : this._original.height);

        this._inset ??= new St.Widget({style_class: 'spacewar-safe-inset', reactive: false});
        this._placeInset();

        const strut = {
            top: [0, 0, width, edge],
            right: [width - edge, 0, edge, height],
            bottom: [0, height - edge, width, edge],
            left: [0, 0, edge, height],
        }[side];
        const created = !this._strut;
        this._strut ??= new St.Widget();
        this._strut.set_position(strut[0], strut[1]);
        this._strut.set_size(strut[2], strut[3]);
        if (created) {
            Main.layoutManager.addChrome(this._strut, {
                affectsStruts: true, affectsInputRegion: false,
            });
        }

        const percent = s => `${Math.round(s * 100)}%`;
        this._scale.label.text = `Масштаб окон  ${percent(scale)}`;
        this._scale.menu.removeAll();
        for (const s of scales) {
            const row = this._scale.menu.addAction(percent(s), () => {
                if (s !== scale)
                    this._once(() => this._setScale(s));
            });
            if (s === scale)
                row.setOrnament(PopupMenu.Ornament.CHECK);
        }
        this._scale.visible = scales.length > 0;
    }

    // A transparent actor keeps the panel items clear of the camera. The left box
    // starts with it and the right box ends with it, in both text directions.
    _placeInset() {
        if (!this._inset)
            return;
        const {_leftBox: left, _rightBox: right} = Main.panel;
        const rtl = Main.panel.get_text_direction() === Clutter.TextDirection.RTL;
        const {width, box} = panelInset(this._layout, rtl);
        const target = box === 'left' ? left : right;
        this._inset.set_size(width, 1);
        this._inset.visible = width > 0;
        const parent = this._inset.get_parent();
        if (parent !== target) {
            parent?.remove_child(this._inset);
            target.add_child(this._inset);
        }
        target.set_child_at_index(this._inset, box === 'left' ? 0 : target.get_n_children() - 1);
    }

    _setScale(scale) {
        try {
            const proc = Gio.Subprocess.new(['/usr/bin/spacewar-panel', '--scale', String(scale)],
                Gio.SubprocessFlags.STDERR_PIPE);
            proc.communicate_utf8_async(null, null, (p, result) => {
                try {
                    const [, , error] = p.communicate_utf8_finish(result);
                    if (!p.get_successful() && this._active)
                        Main.notify('Масштаб не изменён', error.trim());
                } catch (err) {
                    console.error('Spacewar Touch:', err);
                }
            });
        } catch (err) {
            Main.notify('Масштаб не изменён', err.message);
        }
    }

    _watchSession(obj, signal, fn) {
        this._sessionSignals.push([obj, obj.connect(signal, fn)]);
    }

    _watch(obj, signal, fn) {
        this._signals.push([obj, obj.connect(signal, fn)]);
    }

    _once(run) {
        if (!this._idle)
            this._idle = new Set();
        const id = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._idle.delete(id);
            if (this._active) {
                try { run(); } catch (e) { console.error('Spacewar Touch:', e); }
            }
            return GLib.SOURCE_REMOVE;
        });
        this._idle.add(id);
    }

    _queueAttach() {
        if (this._queued)
            return;
        this._queued = true;
        this._once(() => {
            this._queued = false;
            this._attach();
        });
    }

    _isKeyboard(device) {
        if (!device || device.get_device_type() !== KEYBOARD)
            return false;
        const node = device.get_device_node();
        if (!node)
            return false;
        const d = this._udev.query_by_device_file(node);
        return physicalKeyboard(d ? {
            node, keyboard: d.get_property('ID_INPUT_KEYBOARD'),
            bus: d.get_property('ID_BUS'), path: d.get_sysfs_path(),
        } : null);
    }

    _deviceChanged() {
        // Query GUdev on hotplug, not synchronously for every key event.
        this._physicalNodes = new Set(this._seat.list_devices()
            .filter(d => this._isKeyboard(d)).map(d => d.get_device_node()));
        this._hardware = this._physicalNodes.size > 0;
        if (this._hardware && !this._overrideHardware && !this._manual) {
            this._clear();
            Main.keyboard.close();
        }
    }

    _clear() {
        this._mods?.clear();
        for (const b of this._modButtons ?? [])
            b.checked = false;
    }

    _restoreIfOwned(actor, key, wrapper, orig) {
        if (actor?.[key] === wrapper && orig)
            actor[key] = orig;
    }

    _detach() {
        this._releasedEarly = undefined;
        const old = this._actor;
        const controller = this._controller;
        if (this._destroyId) {
            old.disconnect(this._destroyId);
            this._destroyId = 0;
        }
        if (this._visibilityId) {
            old.disconnect(this._visibilityId);
            this._visibilityId = 0;
        }
        this._restoreIfOwned(old, 'open', this._openWrapper, this._openOrig);
        this._restoreIfOwned(old, 'gestureActivate', this._activateWrapper, this._activateOrig);
        this._restoreIfOwned(old, '_updateLayout', this._layoutWrapper, this._layoutOrig);
        this._restoreIfOwned(controller, 'commit', this._commitWrapper, this._commitOrig);
        this._restoreIfOwned(controller, 'keyvalPress', this._pressWrapper, this._pressOrig);
        this._restoreIfOwned(controller, 'keyvalRelease', this._releaseWrapper, this._releaseOrig);
        this._root?.destroy();
        this._actor = this._controller = this._root = this._rows = null;
        this._modButtons = [];
        this._clear();
    }

    _attach() {
        const actor = Main.keyboard.keyboardActor;
        if (actor === this._actor)
            return;
        this._detach();
        if (!actor)
            return;
        const controller = actor._keyboardController;
        if (typeof actor._updateLayout !== 'function' || typeof actor.open !== 'function' ||
            typeof controller?.commit !== 'function' || typeof controller.keyvalPress !== 'function' ||
            typeof controller.keyvalRelease !== 'function')
            throw new Error('ABI экранной клавиатуры GNOME изменился. Оставлена штатная клавиатура.');
        this._actor = actor;
        this._controller = controller;
        this._destroyId = actor.connect('destroy', () => {
            this._releasedEarly = undefined;
            this._destroyId = this._visibilityId = 0;
            this._actor = this._controller = this._root = this._rows = null;
            this._modButtons = [];
            this._clear();
        });
        this._visibilityId = actor.connect('visibility-changed', () => {
            if (!actor.visible) {
                this._releasedEarly = undefined;
                this._manual = false;
                this._clear();
                this._showPage(null);
            }
        });

        const open = this._openOrig = actor.open;
        this._openWrapper = (...args) => {
            if (this._manual || this._overrideHardware || !this._hardware)
                return open.call(actor, ...args);
        };
        actor.open = this._openWrapper;
        const activate = this._activateOrig = actor.gestureActivate;
        this._activateWrapper = (...args) => {
            this._manual = true;
            return activate.call(actor, ...args);
        };
        if (typeof activate === 'function')
            actor.gestureActivate = this._activateWrapper;

        // GNOME 48 lacks ru-extended.json and otherwise silently falls back to US
        // in a terminal text-input context. Use the actual RU layout + our key pad.
        const update = this._layoutOrig = actor._updateLayout;
        this._layoutWrapper = (group, purpose) => update.call(actor, group,
            /^ru(?:\+|$)/.test(group) && purpose === TERMINAL
                ? Clutter.InputContentPurpose.NORMAL : purpose);
        actor._updateLayout = this._layoutWrapper;
        if (controller.purpose === TERMINAL && /^ru(?:\+|$)/.test(controller.getCurrentGroup()))
            actor._updateKeys();

        const commit = this._commitOrig = controller.commit;
        const press = this._pressOrig = controller.keyvalPress;
        const release = this._releaseOrig = controller.keyvalRelease;
        this._commitWrapper = async (str, mods) => {
            if (!this._mods.size)
                return commit.call(controller, str, mods);
            const latched = new Set(this._mods);
            this._clear();
            for (const c of shortcutCharacters(str, latched))
                this._chord(Clutter.unicode_to_keysym(c.codePointAt(0)), latched, mods);
        };
        this._pressWrapper = value => {
            if (!this._mods.size)
                return press.call(controller, value);
            const latched = new Set(this._mods);
            this._clear();
            this._chord(value, latched);
            this._releasedEarly = value;
        };
        this._releaseWrapper = value => {
            if (this._releasedEarly === value)
                this._releasedEarly = undefined;
            else
                return release.call(controller, value);
        };
        controller.commit = this._commitWrapper;
        controller.keyvalPress = this._pressWrapper;
        controller.keyvalRelease = this._releaseWrapper;
        this._root = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL, style_class: 'spacewar-touch-top',
        });
        actor.insert_child_at_index(this._root, 0);
        const toolbar = this._row(this._root);
        this._button(toolbar, '123↔', 'Стрелки и навигация', () => this._showPage(this._page === 'nav' ? null : 'nav'));
        this._button(toolbar, 'F1–12', 'Функциональные клавиши', () => this._showPage(this._page === 'function' ? null : 'function'));
        this._modButtons = MODS.map(name => this._button(toolbar, name === 'Control' ? 'Ctrl' : name,
            name, b => {
                if (b.checked)
                    this._mods.add(name);
                else
                    this._mods.delete(name);
            }, true));
        this._rows = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL, style_class: 'spacewar-touch-top-row'});
        this._root.add_child(this._rows);
        this._showPage(null);
    }

    _row(parent) {
        const row = new St.BoxLayout({style_class: 'spacewar-touch-top-row', x_expand: true});
        parent.add_child(row);
        return row;
    }

    _button(parent, label, name, fn, toggle = false) {
        const b = new St.Button({
            label, accessible_name: name, style_class: 'spacewar-touch-key',
            can_focus: false, reactive: true, x_expand: true, toggle_mode: toggle, track_hover: true,
        });
        b.connect('clicked', () => fn(b));
        parent.add_child(b);
        return b;
    }

    _showPage(page) {
        this._page = page;
        if (!this._rows)
            return;
        this._rows.destroy_all_children();
        if (!page) {
            this._rows.hide();
            return;
        }
        for (const keys of PAD[page]) {
            const r = this._row(this._rows);
            for (const [label, name] of keys)
                this._button(r, label, name, () => {
                    const set = new Set(this._mods);
                    this._clear();
                    try {
                        this._chord(Clutter[`KEY_${name}`], set, this._actor?._modifiers);
                    } finally {
                        this._actor?._disableAllModifiers?.();
                    }
                });
        }
        this._rows.show();
    }

    _chord(key, names, native = []) {
        const ctr = this._controller;
        if (!key || !ctr)
            return;
        this._synthetic = true;
        try {
            chord(mergedKeys(names, native, Clutter),
                key, (k, down) => (down ? this._pressOrig : this._releaseOrig).call(ctr, k));
        } finally {
            this._synthetic = false;
        }
    }

    _toggle() {
        this._attach();
        if (Main.keyboard.visible) {
            this._manual = false;
            this._clear();
            Main.keyboard.close();
        } else {
            this._manual = true;
            Main.keyboard.open(Main.layoutManager.focusIndex);
        }
    }

    _windowMode(mode) {
        const w = global.display.focus_window;
        const types = [Meta.WindowType.NORMAL, Meta.WindowType.DIALOG];
        if (!w || !types.includes(w.get_window_type()) || w.is_fullscreen()) {
            Main.notify('Spacewar Touch', 'Сначала активируйте обычное окно.');
            return;
        }
        this._removeHandle();
        if (mode === 'toggle') {
            if (w.get_maximized())
                w.unmaximize(Meta.MaximizeFlags.BOTH);
            else if (w.can_maximize())
                w.maximize(Meta.MaximizeFlags.BOTH);
            return;
        }
        const move = mode === 'move';
        if (w.get_maximized() || !(move ? w.allows_move() : w.allows_resize())) {
            Main.notify('Spacewar Touch', 'Операция недоступна. Восстановите размер окна.');
            return;
        }
        const monitor = Main.layoutManager.monitors[w.get_monitor()];
        if (!monitor)
            return;
        const pad = this._handle = new St.BoxLayout({style_class: 'spacewar-touch-grab', reactive: true});
        const label = move ? '↔ Перетащите окно' : '↘ Потяните для изменения размера';
        const grip = new St.Button({label, style_class: 'spacewar-touch-key', reactive: true, can_focus: false});
        pad.add_child(grip);
        this._button(pad, '×', 'Отмена', () => this._removeHandle());
        Main.layoutManager.addTopChrome(pad);
        const work = Main.layoutManager.getWorkAreaForMonitor(monitor.index);
        pad.set_position(work.x + 12, work.y + 8);
        grip.connect('touch-event', (_actor, event) => {
            if (event.type() !== Clutter.EventType.TOUCH_BEGIN)
                return Clutter.EVENT_PROPAGATE;
            const [x, y] = event.get_coords();
            const op = move ? Meta.GrabOp.MOVING : Meta.GrabOp.RESIZING_SE;
            const active = w === global.display.focus_window && Main.modalCount === 0;
            if (active && w.begin_grab_op(op, event.get_device(), event.get_event_sequence(),
                event.get_time(), new Graphene.Point({x, y})))
                this._once(() => this._removeHandle());
            return Clutter.EVENT_STOP;
        });
    }

    _removeHandle() {
        if (!this._handle)
            return;
        Main.layoutManager.removeChrome(this._handle);
        this._handle.destroy();
        this._handle = null;
    }

    disable() {
        if (!this._active)
            return;
        this._active = false;
        for (const [obj, id] of this._sessionSignals)
            obj.disconnect(id);
        this._sessionSignals = [];
        if (this._user)
            this._disableUser();
        this._query?.cancel();
        this._query = null;
        this._resetPanel();
        this._recent.destroy();
        this._lock.destroy();
        this._panel.destroy();
        this._recent = this._lock = this._panel = this._scale = this._layout = null;
        Main.panel.remove_style_class_name('spacewar-macos-statusbar');
        if (Main.overview.visible)
            Main.panel.add_style_pseudo_class('overview');
        const {_leftBox: left, statusArea: {activities}} = Main.panel;
        if (activities?.container.get_parent() === left) {
            left.set_child_at_index(activities.container, 0);
            activities.container.visible = Main.sessionMode.panel.left.includes('activities');
        }
    }
}

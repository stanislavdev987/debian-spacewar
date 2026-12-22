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
import {MODS, mergedKeys, PAD, chord, panelLayout, physicalKeyboard, shortcutCharacters} from './logic.js';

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
        Main.panel.add_style_class_name('spacewar-macos-statusbar');
        this._os = new Gio.Settings({schema_id: 'org.gnome.desktop.a11y.applications'});
        this._restore = this._os.get_user_value(KBSETTING);
        this._seat = global.stage.context.get_backend().get_default_seat();
        this._udev = new GUdev.Client({subsystems: ['input']});
        this._signals = [];
        this._mods = new Set();
        this._page = null;
        this._manual = false;
        this._synthetic = false;
        this._overrideHardware = false;
        this._physicalNodes = new Set();
        this._panelLayout = null;
        this._panelAllocator = null;

        this._panel = new PanelMenu.Button(0.5, 'Клавиатура, окна и масштаб');
        this._panel.add_child(new St.Icon({
            icon_name: 'spacewar-keyboard-symbolic', style_class: 'spacewar-touch-indicator',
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
        this._canLock = actions.canLockScreen;
        this._lock = new St.Button({
            style_class: 'panel-button spacewar-touch-lock', accessible_name: 'Заблокировать экран',
            can_focus: true, reactive: true, track_hover: true, visible: this._canLock,
            child: new St.Icon({icon_name: 'spacewar-lock-keyhole-symbolic'}),
        });
        this._lock.connect('clicked', () => {
            if (actions.canLockScreen)
                actions.activateLockScreen();
        });
        this._watch(actions, 'notify::can-lock-screen', () => {
            this._canLock = actions.canLockScreen;
            this._lock.visible = this._canLock;
        });
        Main.panel._leftBox.add_child(this._lock);
        this._updatePanel();

        // Patch only the instance in the user session, never shell resources or GDM.
        this._watch(Main.layoutManager.keyboardBox, 'child-added', () => this._queueAttach());
        this._watch(Main.layoutManager.keyboardBox, 'child-removed', () => this._queueAttach());
        this._watch(this._seat, 'device-added', () => this._once(() => this._deviceChanged()));
        this._watch(this._seat, 'device-removed', () => this._once(() => this._deviceChanged()));
        this._watch(Main.layoutManager, 'monitors-changed', () => this._updatePanel());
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

    _resetPanel() {
        this._removePanelAllocator();
        this._strut?.destroy();
        this._strut = null;
        if (!this._original) {
            this._scale?.hide();
            return;
        }
        const {clock, timeOnly, height} = this._original;
        Main.panel.remove_style_class_name('spacewar-phone');
        clock.time_only = timeOnly;
        if (height >= 0)
            Main.panel.height = height;
        this._original = null;
        this._scale?.hide();
    }

    _removePanelAllocator() {
        const hook = this._panelAllocator;
        if (!hook)
            return;
        this._panelAllocator = null;
        if (Main.panel.vfunc_allocate === hook.wrapper)
            Main.panel.vfunc_allocate = hook.original;
        if (hook.prototype && hook.prototype.vfunc_allocate === hook.wrapper)
            hook.prototype.vfunc_allocate = hook.original;
        this._panelLayout = null;
    }

    _installPanelAllocator() {
        const panel = Main.panel;
        if (this._panelAllocator)
            return;
        // GNOME Shell's Panel vfunc_allocate is the actual layout contract.
        // Keep the reservation in that contract so app-menu/focus reflows,
        // Open Bar, and Blur My Shell cannot move children through the notch.
        const prototype = Object.getPrototypeOf(panel);
        const original = panel.vfunc_allocate;
        const owner = this;
        const wrapper = function (box, flags) {
            const state = owner._panelLayout;
            if (!state || !owner._active)
                return original?.call(this, box, flags);
            return owner._allocatePanelSafe(this, box, flags, original);
        };
        let installed = false;
        try {
            panel.vfunc_allocate = wrapper;
            installed = panel.vfunc_allocate === wrapper;
        } catch (e) {
            console.error('Spacewar Touch: panel allocator instance hook failed', e);
        }
        let prototypeInstalled = false;
        if (!installed && prototype && typeof prototype.vfunc_allocate === 'function') {
            const protoOriginal = prototype.vfunc_allocate;
            try {
                const protoWrapper = function (box, flags) {
                    const state = owner._panelLayout;
                    if (!state || !owner._active)
                        return protoOriginal.call(this, box, flags);
                    return owner._allocatePanelSafe(this, box, flags, protoOriginal);
                };
                prototype.vfunc_allocate = protoWrapper;
                prototypeInstalled = prototype.vfunc_allocate === protoWrapper;
                if (prototypeInstalled)
                    this._panelAllocator = {original: protoOriginal, wrapper: protoWrapper, prototype};
            } catch (e) {
                console.error('Spacewar Touch: panel allocator prototype hook failed', e);
            }
        }
        if (installed)
            this._panelAllocator = {original, wrapper, prototype: null};
        else if (!prototypeInstalled)
            console.error('Spacewar Touch: no supported Panel.vfunc_allocate hook; safe area disabled');
    }

    _allocatePanelSafe(panel, box, flags, fallback) {
        const state = this._panelLayout;
        if (!state?.gap || state.side !== 'top' || !panel._leftBox || !panel._centerBox || !panel._rightBox)
            return fallback?.call(panel, box, flags);
        panel.set_allocation(box, flags);
        const width = box.x2 - box.x1;
        const height = box.y2 - box.y1;
        const rtl = panel.get_text_direction() === Clutter.TextDirection.RTL;
        const leftActor = rtl ? panel._rightBox : panel._leftBox;
        const rightActor = rtl ? panel._leftBox : panel._rightBox;
        const [, leftNatural] = leftActor.get_preferred_width(-1);
        const [, centerNatural] = panel._centerBox.get_preferred_width(-1);
        const [, rightNatural] = rightActor.get_preferred_width(-1);

        // The camera gap is centered in the physical panel, independently of
        // the application title and indicator natural widths. The clock is
        // right-aligned into the slot immediately left of the gap; indicators
        // stay right-aligned in the slot immediately right of it.
        const monitor = Main.layoutManager.findMonitorForActor(panel);
        let centerOffset = 0;
        if (monitor) {
            const work = Main.layoutManager.getWorkAreaForMonitor(monitor.index);
            centerOffset = 2 * (work.x - monitor.x) + work.width - monitor.width;
        }
        const center = width / 2 + centerOffset / 2;
        const gap = Math.max(1, Math.min(state.gap, width));
        const gapStart = Math.max(0, Math.floor(center - gap / 2));
        const gapEnd = Math.min(width, Math.ceil(center + gap / 2));
        const leftLimit = Math.max(0, gapStart);
        const rightLimit = Math.min(width, gapEnd);
        const centerStart = Math.max(0, leftLimit - centerNatural);
        const centerEnd = leftLimit;
        const leftEnd = Math.min(leftLimit, leftNatural);
        const rightStart = Math.max(rightLimit, width - rightNatural);

        const alloc = (actor, x1, x2) => {
            const child = new Clutter.ActorBox();
            child.x1 = x1; child.x2 = Math.max(x1, x2);
            child.y1 = 0; child.y2 = height;
            actor.allocate(child, flags);
        };
        alloc(leftActor, 0, leftEnd);
        alloc(panel._centerBox, centerStart, centerEnd);
        alloc(rightActor, rightStart, width);
    }

    _updatePanel() {
        this._query?.cancel();
        const query = this._query = new Gio.Cancellable();
        const dest = 'org.gnome.Mutter.DisplayConfig';
        Gio.DBus.session.call(dest, '/org/gnome/Mutter/DisplayConfig', dest, 'GetCurrentState',
            null, null, Gio.DBusCallFlags.NONE, 4000, query, (bus, result) => {
                if (query.is_cancelled())
                    return;
                this._resetPanel();
                try {
                    const layout = panelLayout(bus.call_finish(result).recursiveUnpack());
                    if (layout && Main.layoutManager.primaryMonitor)
                        this._applyPanel(layout);
                } catch (err) {
                    this._resetPanel();
                    console.error('Spacewar Touch:', err);
                }
            });
    }

    _applyPanel({scale, scales, side, edge, inset, portrait}) {
        const panel = Main.panel;
        const rtl = panel.get_text_direction() === Clutter.TextDirection.RTL;
        const right = side === 'right';
        const box = right === rtl ? panel._leftBox : panel._rightBox;
        const clock = panel.statusArea.dateMenu._clock;
        this._original = {
            box, left: box.margin_left, right: box.margin_right, clock, timeOnly: clock.time_only,
            height: panel.natural_height_set ? panel.natural_height : -1,
        };
        panel.add_style_class_name('spacewar-phone');
        clock.time_only = portrait || clock.time_only;

        // Portrait uses Panel.vfunc_allocate itself to reserve a centered,
        // immutable notch gap. No actor is reparented and no repair callback can
        // race Open Bar/Blur My Shell. Other rotations retain the full edge
        // reservation in Mutter's work area.
        this._panelLayout = {side, gap: side === 'top' ? inset : 0};
        this._installPanelAllocator();

        const {width, height} = Main.layoutManager.primaryMonitor;
        const strut = {
            top: {x: 0, y: 0, width, height: edge},
            right: {x: width - edge, y: 0, width: edge, height},
            bottom: {x: 0, y: height - edge, width, height: edge},
            left: {x: 0, y: 0, width: edge, height},
        }[side];
        this._strut = new St.Widget({
            x: strut.x, y: strut.y, width: strut.width, height: strut.height,
        });
        Main.layoutManager.addChrome(this._strut, {
            affectsStruts: true, affectsInputRegion: false,
        });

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
        for (const id of this._idle ?? [])
            GLib.source_remove(id);
        this._idle?.clear();
        this._queued = false;
        for (const [obj, id] of this._signals)
            obj.disconnect(id);
        this._signals = [];
        this._detach();
        this._removeHandle();
        this._query?.cancel();
        this._query = null;
        this._resetPanel();
        Main.panel.remove_style_class_name('spacewar-macos-statusbar');
        this._lock?.destroy();
        this._lock = this._scale = null;
        this._panel?.destroy();
        this._panel = null;
        if (this._os.get_boolean(KBSETTING)) {
            if (this._restore)
                this._os.set_value(KBSETTING, this._restore);
            else
                this._os.reset(KBSETTING);
        }
        this._physicalNodes.clear();
        this._restore = this._os = this._udev = this._seat = null;
    }
}

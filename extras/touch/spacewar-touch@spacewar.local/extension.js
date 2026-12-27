// SPDX-License-Identifier: MIT
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Gio from 'gi://Gio';
import GUdev from 'gi://GUdev';
import Graphene from 'gi://Graphene';
import Meta from 'gi://Meta';
import Pango from 'gi://Pango';
import Shell from 'gi://Shell';
import St from 'gi://St';
import {Extension, InjectionManager} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as SystemActions from 'resource:///org/gnome/shell/misc/systemActions.js';
import * as DND from 'resource:///org/gnome/shell/ui/dnd.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {cornerGap, mergedKeys, chord, onSide, panelFit, panelInset, panelLayout, physicalKeyboard, shortcutCharacters} from './logic.js';
import {Status} from './status.js';
import {DateMenu} from './datemenu.js';
import {barHeight, Menu} from './menu.js';
import {Keys} from './keys.js';
import {LockScreen} from './lockscreen.js';
import {DockArea} from './dock.js';

const KBSETTING = 'screen-keyboard-enabled';
const KEYBOARD = Clutter.InputDeviceType.KEYBOARD_DEVICE;
const BUTTON = 44;
// Corner radius of a panel button, as in stylesheet.css.
const ROUND = 12;
// The place of the application name never changes, whatever the name is: 150 px of text
// and the button padding.
const APP_SLOT = 166;
// Strip of the panel colour under the windows, at the seam with the panel.
const SEAM = 2;
// Free space at the ends of the panel that have no camera.
const EDGE = {left: 10, right: 4};
// Indicators from left to right. The first group gives way to the application name when
// the panel is too narrow. The second one can stop a recording and stays longer.
const SOFT = ['keyboard', 'a11y', 'dwellClick'];
const HARD = ['screenSharing', 'screenRecording'];
// Moves an item out of sight and touch without a new layout pass.
const AWAY = -10000;

// Moves a child only when it is not there yet: each move costs a relayout.
function place(box, actor, index) {
    if (actor.get_parent() !== box) {
        // Clutter shows a hidden actor when it gets a new parent.
        const {visible} = actor;
        actor.get_parent()?.remove_child(actor);
        box.add_child(actor);
        actor.visible = visible;
    }
    if (box.get_child_at_index(index) !== actor)
        box.set_child_at_index(actor, index);
}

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
        this._keyboardSignals = [];
        this._layoutKey = null;
        this._user = null;
        this._stockItems = new Map();
        this._createButtons();
        // The stock layout gives each side at most half of the panel. Assigning the
        // method would not reach C, InjectionManager installs it properly.
        this._injections = new InjectionManager();
        const extension = this;
        this._injections.overrideMethod(Object.getPrototypeOf(Main.panel), 'vfunc_allocate',
            original => function (box) {
                if (extension._layout)
                    extension._allocatePanel(this, box);
                else
                    original.call(this, box);
            });
        this._guardDrag();
        // Where the menus hang while the panel stands on its side: the top corner of the
        // screen next to the camera strip, as high as the landscape panel was.
        this._anchor = new St.Widget({width: 1, height: BUTTON});
        Main.layoutManager.uiGroup.add_child(this._anchor);
        this._injections.overrideMethod(Object.getPrototypeOf(Main.panel.statusArea.dateMenu.menu._boxPointer),
            'setPosition', original => function (source, alignment) {
                if (onSide(extension._layout) && source && Main.panel.contains(source)) {
                    original.call(this, extension._anchor, extension._layout.side === 'left' ? 0 : 1);
                    return;
                }
                original.call(this, source, alignment);
            });
        const {_leftBox: left, _rightBox: right} = Main.panel;
        this._watchSession(Main.layoutManager, 'monitors-changed', () => {
            // Shell has just put the panel back to the top of the screen.
            this._placePanel();
            this._updatePanel();
        });
        this._watchSession(Main.panel, 'notify::text-direction', () => this._arrange());
        // Other extensions may insert their items anywhere.
        for (const box of [left, right])
            this._watchSession(box, 'child-added', () => this._arrange());
        // The panel handles this signal first, so its own items are already placed.
        this._watchSession(Main.sessionMode, 'updated', () => this._syncMode());
        // Connected after the panel's own handler, so no frame shows another background.
        this._watchSession(Main.overview, 'showing', () => this._syncOverview(true));
        this._watchSession(Main.overview, 'hiding', () => this._syncOverview(false));
        this._syncOverview(Main.overview.visible);
        this._enableKeyboard();
        this._syncMode();
        this._updatePanel();
    }

    // GNOME 48: a long press starts its drag later. When the window preview is gone by
    // then, startDrag() takes the input grab, throws and never gives the grab back.
    _guardDrag() {
        const probe = new Clutter.Actor();
        const draggable = DND.makeDraggable(probe, {manualMode: true});
        probe.destroy();
        // Another Shell may have changed these, then nothing is replaced.
        if (typeof draggable.startDrag !== 'function' || draggable._actorDestroyed !== true)
            return;
        this._injections.overrideMethod(Object.getPrototypeOf(draggable), 'startDrag',
            original => function (...args) {
                if (!this._actorDestroyed)
                    original.apply(this, args);
            });
    }

    // Themes make the panel transparent in the overview. Keep its usual background.
    _syncOverview(shown) {
        Main.panel.remove_style_pseudo_class('overview');
        if (shown)
            this._recent.add_style_pseudo_class('checked');
        else
            this._recent.remove_style_pseudo_class('checked');
    }

    // The lock screen keeps the inset, the height, the item sizes and our keyboard. The
    // buttons and every other input hook are user-only.
    _syncMode() {
        const user = !Main.sessionMode.isLocked;
        // The workspace dots change the width of Activities, and with it the position
        // of everything on the left. The panel shows it again on each mode change.
        Main.panel.statusArea.activities?.container.hide();
        // The lock screen has no clock and no buttons. Empty space of the same width
        // keeps the status icons where they were.
        this._buttonsGap.visible = !user;
        this._clockGap.visible = !user;
        this._clockGap.width = this._clockWidth ?? 0;
        if (user && !this._user)
            this._enableUser();
        else if (!user && this._user)
            this._disableUser();
        this._user = user;
        this._syncKeyboard();
        this._syncLockScreen();
        this._syncStrip();
        this._arrange();
    }

    // The look of the lock screen lives as long as GNOME's dialog, which still slides
    // away after unlocking.
    _syncLockScreen() {
        const dialog = this._user ? null : Main.screenShield?._dialog;
        if (!dialog || this._lockScreen?.dialog === dialog)
            return;
        this._dropLockScreen();
        try {
            this._lockScreen = new LockScreen(dialog, {
                icon: name => this._icon(name),
                screen: () => this._layout,
                gone: screen => {
                    if (this._lockScreen === screen)
                        this._lockScreen = null;
                },
                fail: error => {
                    console.warn(`Spacewar Touch: the lock screen stays stock: ${error.message}\n${error.stack}`);
                    this._dropLockScreen();
                },
            });
        } catch (e) {
            console.warn(`Spacewar Touch: the lock screen stays stock: ${e.message}\n${e.stack}`);
        }
    }

    _dropLockScreen() {
        const screen = this._lockScreen;
        this._lockScreen = null;
        try {
            screen?.destroy();
        } catch (e) {
            console.warn(`Spacewar Touch: the lock screen was not fully restored: ${e.message}`);
        }
    }

    // Our keyboard serves the session and the lock screen alike, so does the rule about
    // physical keyboards. Nothing here touches the password or the way it is checked.
    _enableKeyboard() {
        this._seat = global.stage.context.get_backend().get_default_seat();
        this._udev = new GUdev.Client({subsystems: ['input']});
        this._mods = new Set();
        this._manual = false;
        this._synthetic = false;
        this._overrideHardware = false;
        this._physicalNodes = new Set();
        // The last text cursor each window has sent, to lift it when the keyboard opens.
        this._carets = new WeakMap();
        this._watchKeyboard(Main.inputMethod, 'cursor-location-changed', (_method, rect) => {
            try {
                this._rememberCaret(rect);
            } catch (e) {
                this._failKeyboard(e);
            }
        });
        // Patch only the instance in the user's Shell, never shell resources or GDM.
        this._watchKeyboard(Main.layoutManager.keyboardBox, 'child-added', () => this._queueAttach());
        this._watchKeyboard(Main.layoutManager.keyboardBox, 'child-removed', () => this._queueAttach());
        this._watchKeyboard(this._seat, 'device-added', () => this._once(() => this._deviceChanged()));
        this._watchKeyboard(this._seat, 'device-removed', () => this._once(() => this._deviceChanged()));
        // Track the last physical input without consuming an event.
        this._watchKeyboard(global.stage, 'captured-event', (_stage, event) => {
            try {
                const type = event.type();
                if (type === Clutter.EventType.KEY_PRESS && !this._synthetic &&
                    this._physicalNodes.has(event.get_source_device()?.get_device_node())) {
                    this._manual = false;
                    this._clear();
                    Main.keyboard.close();
                }
            } catch (e) {
                this._failKeyboard(e);
            }
            return Clutter.EVENT_PROPAGATE;
        });
    }

    _disableKeyboard() {
        this._letWindowGo();
        for (const [obj, id] of this._keyboardSignals)
            obj.disconnect(id);
        this._keyboardSignals = [];
        this._dropIdle();
        this._detach();
        this._gone = this._broken = null;
        this._physicalNodes.clear();
        this._udev = this._seat = this._carets = null;
    }

    // The panel is about to change and Mutter to lay the windows out anew. A lifted one is
    // back at its place before that, at once, and the keyboard closes.
    _letWindowGo() {
        const actor = this._actor;
        try {
            if (actor?.visible && actor._focusWindow && actor._animateWindow === this._animateWrapper) {
                const window = actor._focusWindow.get_compositor_private();
                actor.close(true);
                window?.remove_transition('y');
            }
        } catch (e) {
            console.warn(`Spacewar Touch: the window was not moved back: ${e.message}`);
        }
    }

    // Kept relative to the window: it moves, and the keyboard itself lifts it. A cursor of
    // the Shell's own fields, or of the lock screen, is nobody's.
    _rememberCaret(rect) {
        const window = global.display.focus_window;
        const actor = window?.get_compositor_private();
        if (!this._user || !actor || global.stage.key_focus)
            return;
        const frame = window.get_frame_rect();
        const buffer = window.get_buffer_rect();
        const x = rect.origin.x - actor.x, y = rect.origin.y - actor.y;
        const width = Math.max(1, rect.size.width), height = Math.max(1, rect.size.height);
        const left = x - (frame.x - buffer.x), top = y - (frame.y - buffer.y);
        if (left < frame.width && left + width > 0 && top < frame.height && top + height > 0)
            this._carets.set(window, {x, y, width, height, size: `${frame.width}x${frame.height}`});
    }

    // GNOME 48 forgets the window when the keyboard closes and hears of the cursor again
    // only when it moves. So tell it the last place itself. A window that has sent none, or
    // has changed its size since, stays where it is.
    _liftToCaret(keyboard) {
        const window = global.display.focus_window;
        const actor = window?.get_compositor_private();
        const caret = window && this._carets.get(window);
        if (!this._user || !actor || !caret || keyboard._focusWindow === window ||
            global.stage.key_focus || Main.overview.visible || Main.modalCount)
            return;
        const frame = window.get_frame_rect();
        if (caret.size !== `${frame.width}x${frame.height}`)
            return;
        // A window on its way down from the last time gets to its place first.
        actor.remove_transition('y');
        keyboard.setCursorLocation(window, actor.x + caret.x, actor.y + caret.y, caret.width, caret.height);
    }

    // How much of the window the open keyboard covers, with the window at its own place
    // "y". With a dock below the window it is less than the height of the keyboard. That
    // height is the keyboard's own: the box around it, still hidden, may hold an old one.
    _overlap(window, y, height) {
        const monitor = Main.layoutManager.keyboardMonitor;
        const frame = window.get_frame_rect();
        const bottom = y + frame.y - window.get_buffer_rect().y + frame.height;
        return Math.max(0, Math.min(height, bottom - (monitor.y + monitor.height - height)));
    }

    // GNOME lifts the focused window by the whole height of the keyboard. In the user's
    // session it goes up only by what the keyboard covers.
    _hookLift(actor) {
        const animate = this._animateOrig = actor._animateWindow;
        const gesture = this._gestureOrig = actor.gestureProgress;
        if (typeof animate !== 'function' || typeof gesture !== 'function')
            throw new Error('GNOME keyboard moves windows in another way');
        // A fault here comes in the middle of GNOME's own change of windows, and often of
        // the slide of the keyboard: it goes back to stock only after both.
        const fail = error => this._once(() => {
            if (actor !== this._actor)
                return;
            const sliding = actor.get_transition('translation-y');
            if (sliding)
                sliding.connect('stopped', () => fail(error));
            else
                this._failKeyboard(error);
        });
        this._animateWrapper = (window, show) => {
            const start = actor._focusWindowStartY;
            let moved = start;
            try {
                if (show && this._user && start !== null)
                    moved = start + Main.layoutManager.keyboardBox.height - this._overlap(window, start, actor.height);
            } catch (e) {
                fail(e);
            }
            // GNOME's own animation takes the height off the start it keeps.
            actor._focusWindowStartY = moved;
            try {
                animate.call(actor, window, show);
            } finally {
                actor._focusWindowStartY = start;
            }
        };
        actor._animateWindow = this._animateWrapper;
        // The same while the finger pulls the keyboard up.
        this._gestureWrapper = delta => {
            gesture.call(actor, delta);
            try {
                const window = actor._focusWindow;
                const windowActor = window?.get_compositor_private();
                const start = actor._focusWindowStartY;
                if (!this._user || !windowActor || start === null)
                    return;
                const hidden = actor.height - Math.min(delta, actor.height);
                windowActor.y = start - Math.max(0, this._overlap(window, start, actor.height) - hidden);
            } catch (e) {
                fail(e);
            }
        };
        actor.gestureProgress = this._gestureWrapper;
    }

    // True when the keyboard was ours to move windows.
    _unhookLift(actor) {
        const hooked = !!actor && actor._animateWindow === this._animateWrapper;
        this._restoreIfOwned(actor, '_animateWindow', this._animateWrapper, this._animateOrig);
        this._restoreIfOwned(actor, 'gestureProgress', this._gestureWrapper, this._gestureOrig);
        this._animateWrapper = this._gestureWrapper = null;
        return hooked;
    }

    // After a change between the session and the lock screen.
    _syncKeyboard() {
        if (!this._user)
            this._manual = false;
        this._clear();
        this._deviceChanged();
        this._attach();
        if (!this._actor)
            return;
        if (this._user)
            this._wrapController();
        else
            this._unwrapController();
        this._keys?.refresh();
    }

    // Any fault of ours in the keyboard: everything of ours goes and GNOME's own keyboard
    // works, on the lock screen too. That keyboard stays stock until Shell makes a new one.
    _failKeyboard(error) {
        console.warn(`Spacewar Touch: the keyboard stays stock: ${error.message}\n${error.stack}`);
        const actor = this._actor;
        this._broken = actor;
        this._detach();
        // It was open with our height.
        if (actor && Main.keyboard.visible && !actor.get_transition('translation-y'))
            actor.translation_y = -actor.height;
    }

    _enableUser() {
        this._user = true;
        this._os = new Gio.Settings({schema_id: 'org.gnome.desktop.a11y.applications'});
        this._restore = this._os.get_user_value(KBSETTING);
        this._overrideHardware = false;
        this._recent.show();
        this._app.container.show();
        this._panel.container.show();
        const tracker = Shell.WindowTracker.get_default();
        this._watch(tracker, 'notify::focus-app', () => this._syncApp());
        this._watch(global.workspace_manager, 'active-workspace-changed', () => this._syncApp());
        this._syncApp();
        const actions = SystemActions.getDefault();
        const updateLock = () => {
            this._lock.visible = actions.canLockScreen;
        };
        this._watch(actions, 'notify::can-lock-screen', updateLock);
        updateLock();

        this._watch(global.display, 'notify::focus-window', () => {
            this._manual = false;
            this._clear();
            this._removeHandle();
        });
        // The new menu is for the user session only, the lock screen keeps the stock one.
        this._quickMenu = new Menu(Main.panel.statusArea.quickSettings, name => this._icon(name));
        this._quickMenu.setNetwork(() => this._status?.network ?? '');
        this._dateMenu = new DateMenu(Main.panel.statusArea.dateMenu, name => this._icon(name));
        if (this._layout) {
            this._quickMenu.setLayout(!this._layout.portrait);
            this._dateMenu.setLayout(!this._layout.portrait);
        }
        this._os.set_boolean(KBSETTING, true);
        this._enableDock();
    }

    // The dock belongs to the user session. Should it fail, the rest stays.
    _enableDock() {
        try {
            this._dockArea = new DockArea({icon: name => this._icon(name), keyboard: () => this._toggle()});
        } catch (e) {
            console.warn(`Spacewar Touch: the dock is off: ${e.message}\n${e.stack}`);
        }
    }

    _disableDock() {
        const area = this._dockArea;
        this._dockArea = null;
        try {
            area?.destroy();
        } catch (e) {
            console.warn(`Spacewar Touch: the dock was not fully removed: ${e.message}`);
        }
    }

    _icon(name) {
        return new Gio.FileIcon({file: Gio.File.new_for_path(`${this.path}/icons/${name}.svg`)});
    }

    _createButtons() {
        this._recent = new St.Button({
            style_class: 'panel-button', accessible_name: 'Недавние',
            can_focus: true, reactive: true, track_hover: true,
            width: BUTTON, height: BUTTON, y_align: Clutter.ActorAlign.CENTER,
            child: new St.Icon({gicon: this._icon('spacewar-recent-symbolic'), style_class: 'spacewar-panel-icon'}),
        });
        this._recent.connect('clicked', () => {
            if (Main.overview.shouldToggleByCornerOrButton())
                Main.overview.toggle();
        });
        Main.panel._leftBox.insert_child_at_index(this._recent, 0);

        this._app = new PanelMenu.Button(0, 'Активное приложение');
        this._app.add_style_class_name('spacewar-app');
        this._app.x_align = Clutter.ActorAlign.START;
        this._app.container.set({min_width: 0, natural_width: APP_SLOT});
        this._appName = new St.Label({style_class: 'spacewar-app-name', y_align: Clutter.ActorAlign.CENTER});
        this._appName.clutter_text.ellipsize = Pango.EllipsizeMode.END;
        this._app.add_child(this._appName);
        this._appIcon = null;
        this._newWindow = this._app.menu.addAction('Новое окно', () => this._target?.open_new_window(-1));
        this._app.menu.addAction('Завершить', () => this._target?.request_quit());
        this._app.menu.connect('open-state-changed', (_menu, open) => {
            if (open)
                this._newWindow.visible = this._target?.can_open_new_window() ?? false;
        });
        Main.panel.addToStatusArea('spacewar-app', this._app, 1, 'left');

        this._panel = new PanelMenu.Button(0.5, 'Клавиатура, окна и масштаб');
        this._panel.add_child(new St.Icon({
            gicon: this._icon('spacewar-keyboard-symbolic'), style_class: 'spacewar-panel-icon', icon_size: 25,
        }));
        this._panel.add_style_class_name('spacewar-touch');
        this._panel.width = BUTTON;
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
        Main.panel.addToStatusArea('spacewar-touch', this._panel, 0, 'right');
        const actions = SystemActions.getDefault();
        this._lock = new St.Button({
            style_class: 'panel-button', accessible_name: 'Заблокировать экран',
            can_focus: true, reactive: true, track_hover: true,
            width: BUTTON, height: BUTTON, y_align: Clutter.ActorAlign.CENTER,
            child: new St.Icon({gicon: this._icon('spacewar-lock-symbolic'), style_class: 'spacewar-panel-icon'}),
        });
        this._lock.connect('clicked', () => {
            if (actions.canLockScreen)
                actions.activateLockScreen();
        });
        Main.panel._rightBox.add_child(this._lock);
        this._buttonsGap = new St.Widget({width: 2 * BUTTON, visible: false});
        this._clockGap = new St.Widget({visible: false});
        this._edges = [new St.Widget({width: EDGE.left}), new St.Widget({width: EDGE.right})];
        Main.panel._leftBox.add_child(this._edges[0]);
        Main.panel._rightBox.add_child(this._edges[1]);
        this._status = new Status(Main.panel.statusArea.quickSettings, name => this._icon(name));
        Main.panel._rightBox.add_child(this._buttonsGap);
        Main.panel._rightBox.add_child(this._clockGap);
        // Shown by _enableUser(): the lock screen must not offer them.
        this._app.container.hide();
        this._recent.hide();
        this._panel.container.hide();
        this._lock.hide();
    }

    _disableUser() {
        this._user = false;
        this._dropIdle();
        for (const [obj, id] of this._signals)
            obj.disconnect(id);
        this._signals = [];
        this._disableDock();
        this._removeHandle();
        this._quickMenu.destroy();
        this._quickMenu = null;
        this._dateMenu.destroy();
        this._dateMenu = null;
        this._panel.menu.close();
        this._app.menu.close();
        this._target = null;
        this._app.container.hide();
        this._recent.hide();
        this._panel.container.hide();
        this._lock.hide();
        if (this._os.get_boolean(KBSETTING)) {
            if (this._restore)
                this._os.set_value(KBSETTING, this._restore);
            else
                this._os.reset(KBSETTING);
        }
        this._restore = this._os = null;
    }

    // Work that has not run yet, a queued attach of the keyboard among it.
    _dropIdle() {
        for (const id of this._idle ?? [])
            GLib.source_remove(id);
        this._idle?.clear();
        this._queued = false;
    }

    _resetPanel() {
        this._layoutKey = null;
        this._strut?.destroy();
        this._inset?.destroy();
        this._strut = this._inset = null;
        for (const seam of this._seams ?? [])
            seam.destroy();
        this._seams = null;
        this._scale?.hide();
        if (!this._original)
            return;
        const {clock, timeOnly, height} = this._original;
        this._original = null;
        this._layout = null;
        this._fit(null);
        this._placePanel();
        this._upright();
        Main.panel.remove_style_class_name('spacewar-side');
        if (this._user)
            this._syncApp();
        Main.panel.remove_style_class_name('spacewar-phone');
        this._edges[1].width = EDGE.right;
        clock.time_only = timeOnly;
        this._holdDot(false);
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
        const {scale, scales, side, edge} = layout;
        const {width, height} = Main.layoutManager.primaryMonitor;
        const key = JSON.stringify([layout, width, height]);
        if (key === this._layoutKey) {
            this._placePanel();
            return;
        }
        this._layoutKey = key;
        this._layout = layout;

        const panel = Main.panel;
        const clock = panel.statusArea.dateMenu._clock;
        this._original ??= {
            clock, timeOnly: clock.time_only,
            height: panel.natural_height_set ? panel.natural_height : -1,
        };
        panel.add_style_class_name('spacewar-phone');
        clock.time_only = true;
        this._holdDot(true);
        this._dateMenu?.setLayout(!layout.portrait);
        // Level with the camera when it is above the panel or beside the screen: there the
        // portrait panel stands on its side in the camera strip. Items are centered.
        panel.set_height(side === 'bottom' ? BUTTON : edge);
        if (onSide(layout))
            panel.add_style_class_name('spacewar-side');
        else
            panel.remove_style_class_name('spacewar-side');
        this._placePanel();
        this._anchor.set_position(side === 'left' ? edge : width - edge - 1, 0);
        panel.queue_relayout();
        if (this._user)
            this._syncApp();

        this._inset ??= new St.Widget({style_class: 'spacewar-safe-inset', reactive: false});
        this._arrange();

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
                affectsStruts: true, affectsInputRegion: false, trackFullscreen: true,
            });
        }
        this._syncStrip();
        this._syncSeams(side === 'top' ? edge : BUTTON);
        // Shell lays the keyboard out before the panel knows the new side of the camera.
        this._keys?.relayout();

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
        this._quickMenu?.setLayout(!layout.portrait);
        this._lockScreen?.relayout();
    }

    // With the camera at the left or right the whole panel turns into the camera strip,
    // so every item stays at the same place of the phone as in portrait: its length is the
    // width of the portrait screen and the camera end stays by the camera. The box turns,
    // not the panel alone, so that no space is reserved at the top any more.
    _placePanel() {
        const box = Main.layoutManager.panelBox;
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return;
        const {x, y, width, height} = monitor;
        const {side} = this._layout ?? {};
        const turned = onSide(this._layout);
        const [bx, by] = side === 'left' ? [x, y + height] : side === 'right' ? [x + width, y] : [x, y];
        box.set_position(bx, by);
        box.set_size(turned ? height : width, -1);
        box.rotation_angle_z = side === 'left' ? -90 : side === 'right' ? 90 : 0;
    }

    // Turns every icon and text of the panel back, so that it reads upright. Only
    // transforms change, so it may run inside the allocation.
    _upright() {
        const {side} = this._layout ?? {};
        const angle = side === 'left' ? 90 : side === 'right' ? -90 : 0;
        const walk = actor => {
            if (!(actor instanceof St.Icon || actor instanceof St.Label)) {
                actor.get_children().forEach(walk);
            } else if (actor.rotation_angle_z !== angle) {
                actor.set_pivot_point(0.5, 0.5);
                actor.rotation_angle_z = angle;
            }
        };
        walk(Main.panel);
    }

    // The notification dot appears beside the clock and a twin on the other side keeps the
    // clock centered. Here the dot always has its place, so that nothing moves.
    _holdDot(hold) {
        const dot = Main.panel.statusArea.dateMenu._indicator;
        const area = dot?.get_parent();
        if (!area || hold === !!this._dotSpace)
            return;
        if (hold) {
            this._dotTwin = area.get_first_child();
            area.remove_child(this._dotTwin);
            this._dotSpace = new St.Widget({style_class: 'spacewar-dot-space'});
            dot.bind_property('visible', this._dotSpace, 'visible',
                GObject.BindingFlags.SYNC_CREATE | GObject.BindingFlags.INVERT_BOOLEAN);
            area.add_child(this._dotSpace);
        } else {
            this._dotSpace.destroy();
            area.insert_child_at_index(this._dotTwin, 0);
            this._dotTwin.visible = dot.visible;
            this._dotSpace = this._dotTwin = null;
        }
    }

    // The camera side has the panel colour. Above the panel it would cover the panel.
    _syncStrip() {
        if (!this._strut)
            return;
        // Left and right the turned panel paints the strip itself.
        if (this._user && this._layout.side === 'bottom')
            this._strut.add_style_class_name('spacewar-camera-strip');
        else
            this._strut.remove_style_class_name('spacewar-camera-strip');
    }

    // At a fractional scale the panel ends inside a physical pixel and a window starts at
    // the next whole one, so the wallpaper shows between them. A strip of the panel colour
    // lies under the windows along the panel and along the camera side.
    _syncSeams(height) {
        const {x, y, width, height: screen} = Main.layoutManager.primaryMonitor;
        const {side, edge} = this._layout;
        // Centred on the seam: the pixel the panel covers only in part is under it too.
        const half = SEAM / 2;
        const camera = {
            right: [width - edge - half, 0, SEAM, screen],
            bottom: [0, screen - edge - half, width, SEAM],
            left: [edge - half, 0, SEAM, screen],
        }[side];
        this._seams ??= [0, 1].map(() => {
            const seam = new St.Widget({style_class: 'spacewar-seam', reactive: false});
            // Above the wallpaper, below every window.
            global.window_group.insert_child_above(seam, Main.layoutManager._backgroundGroup);
            return seam;
        });
        [onSide(this._layout) ? undefined : [0, height - half, width, SEAM], camera].forEach((rect, i) => {
            const seam = this._seams[i];
            seam.visible = rect !== undefined;
            if (rect) {
                seam.set_position(x + rect[0], y + rect[1]);
                seam.set_size(rect[2], rect[3]);
            }
        });
    }

    _syncApp() {
        const app = Shell.WindowTracker.get_default().focus_app;
        this._target = app?.is_on_workspace(global.workspace_manager.get_active_workspace()) ? app : null;
        this._appName.text = this._target?.get_name() ?? '';
        // Only the button goes away, its place stays.
        this._app.visible = this._target !== null;
        // The name does not fit across the camera strip, the icon of the application does.
        const side = onSide(this._layout);
        this._appName.visible = !side;
        this._appIcon?.destroy();
        this._appIcon = null;
        if (side && this._target) {
            this._appIcon = this._target.create_icon_texture(24);
            this._appIcon.set({x_align: Clutter.ActorAlign.START, y_align: Clutter.ActorAlign.CENTER});
            this._app.add_child(this._appIcon);
        }
    }

    // The whole order of the panel. Shell rebuilds it on each session mode change, and
    // this runs in the same frame. Children run from right to left in RTL.
    _arrange() {
        if (this._arranging)
            return;
        this._arranging = true;
        const {_leftBox: left, _rightBox: right, statusArea} = Main.panel;
        const rtl = Main.panel.get_text_direction() === Clutter.TextDirection.RTL;
        const head = [this._recent, this._app.container];
        const tail = [this._panel.container, this._lock, this._buttonsGap,
            statusArea.quickSettings?.container, statusArea.dateMenu?.container, this._clockGap, this._edges[1]];
        let camera = false;
        let end = EDGE.right;
        if (this._inset && this._layout) {
            // A transparent actor keeps the items clear of the camera. A panel on its side
            // is arranged as in portrait, the camera at its start.
            const layout = onSide(this._layout) ? {...this._layout, side: 'top'} : this._layout;
            const {width, box} = panelInset(layout, rtl);
            // Without the camera the clock ends at the screen corner, which would cut it.
            if (box === 'left' || width === 0) {
                const {scale, side, edge} = layout;
                const top = Math.floor(((side === 'top' ? edge : BUTTON) - BUTTON) / 2);
                end = Math.max(end, cornerGap(scale, top, ROUND));
            }
            this._inset.set_size(width, 1);
            this._inset.visible = width > 0;
            if (box === 'left') {
                head.unshift(this._inset);
                camera = width > 0;
            } else {
                tail.push(this._inset);
            }
        }
        this._edges[1].width = end;
        // Next to the camera its inset is enough.
        head.unshift(this._edges[0]);
        this._edges[0].visible = !camera;
        head.forEach((actor, i) => place(left, actor, i));
        [...SOFT, ...HARD].map(role => statusArea[role]?.container).filter(c => c?.get_parent() === right)
            .forEach((actor, i) => place(right, actor, i));
        const last = tail.filter(actor => actor);
        last.forEach(actor => actor.get_parent() !== right && place(right, actor, right.get_n_children()));
        const start = right.get_n_children() - last.length;
        last.forEach((actor, i) => place(right, actor, start + i));

        for (const item of Object.values(statusArea)) {
            if (this._stockItems.has(item))
                continue;
            this._stockItems.set(item, item.y_align);
            item.connectObject('destroy', () => this._stockItems.delete(item), this);
            item.set({y_align: Clutter.ActorAlign.CENTER, height: BUTTON});
        }
        this._arranging = false;
    }

    // Takes items that do not fit out of sight. Runs inside the allocation, so it may
    // change only transforms.
    _fit(fit) {
        const {statusArea} = Main.panel;
        this._app.container.translation_x = fit && !fit.app ? AWAY : 0;
        [...SOFT, ...HARD].map(role => statusArea[role]?.container).filter(c => c?.visible).forEach((actor, i) => {
            actor.translation_x = fit && i < fit.hidden ? AWAY : 0;
        });
    }

    _allocatePanel(panel, box) {
        panel.set_allocation(box);
        const [width, height] = [box.x2 - box.x1, box.y2 - box.y1];
        const natural = actor => actor.visible ? actor.get_preferred_width(-1)[1] : 0;
        const {_leftBox: left, _centerBox: center, _rightBox: right, statusArea} = panel;
        if (this._user)
            this._clockWidth = natural(statusArea.dateMenu.container);

        // The lock screen hides the left side. Count it all the same, so that the
        // indicators on the right do not come and go.
        const app = natural(this._app.container);
        const fixed = natural(left) - app;
        const widths = roles => roles.map(role => statusArea[role]?.container).filter(c => c?.visible).map(natural);
        const sizes = {left: 0, center: natural(center), right: natural(right)};
        const fit = panelFit(width, {
            fixed: this._user ? fixed : fixed + BUTTON, app: APP_SLOT,
            right: sizes.right, soft: widths(SOFT), hard: widths(HARD),
        });
        this._fit(fit);
        sizes.left = fixed + Math.min(app, fit.app);

        const rtl = panel.get_text_direction() === Clutter.TextDirection.RTL;
        const put = (actor, x, size) => {
            const child = new Clutter.ActorBox();
            child.set_origin(rtl ? width - x - size : x, 0);
            child.set_size(size, height);
            actor.allocate(child);
        };
        put(left, 0, sizes.left);
        put(right, width - sizes.right, sizes.right);
        // Empty unless another extension uses it.
        const middle = Math.min((width - sizes.center) / 2, width - sizes.right - sizes.center);
        put(center, Math.floor(Math.max(sizes.left, middle)), sizes.center);
        this._upright();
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

    _watchKeyboard(obj, signal, fn) {
        this._keyboardSignals.push([obj, obj.connect(signal, fn)]);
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
        try {
            // Query GUdev on hotplug, not synchronously for every key event.
            this._physicalNodes = new Set(this._seat.list_devices()
                .filter(d => this._isKeyboard(d)).map(d => d.get_device_node()));
            this._hardware = this._physicalNodes.size > 0;
            if (this._hardware && !this._overrideHardware && !this._manual) {
                this._clear();
                Main.keyboard.close();
            }
        } catch (e) {
            // Unknown hardware must not keep the keyboard away from the lock screen.
            this._hardware = false;
            this._failKeyboard(e);
        }
    }

    _clear() {
        this._mods?.clear();
        for (const b of this._keys?.modifiers ?? [])
            b.checked = false;
    }

    _restoreIfOwned(actor, key, wrapper, orig) {
        // Nothing was attached yet.
        if (!actor || !wrapper || actor[key] !== wrapper)
            return;
        // Methods of the class come back by themselves.
        delete actor[key];
        if (orig && actor[key] !== orig)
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
        const lifted = this._unhookLift(old);
        this._unwrapController(controller);
        const keys = this._keys;
        this._actor = this._controller = this._keys = null;
        try {
            keys?.destroy();
        } catch (e) {
            console.warn(`Spacewar Touch: the keyboard was not fully restored: ${e.message}`);
        }
        // An open keyboard has lifted a window our way: it goes where GNOME would have it.
        try {
            const start = lifted && old.visible && old._focusWindow ? old._focusWindowStartY : null;
            if (start !== null) {
                old._focusWindowStartY = start + Main.layoutManager.keyboardBox.height - old.height;
                old._animateWindow(old._focusWindow, true);
                old._focusWindowStartY = start;
            }
        } catch (e) {
            console.warn(`Spacewar Touch: the window was not moved back: ${e.message}`);
        }
        this._clear();
    }

    _attach() {
        const actor = Main.keyboard.keyboardActor;
        // Shell still offers its destroyed keyboard while it shuts down.
        if (actor === this._actor || (actor && actor === this._gone))
            return;
        this._detach();
        if (!actor || actor === this._broken)
            return;
        const controller = actor._keyboardController;
        if (['open', 'close'].some(name => typeof actor[name] !== 'function') ||
            ['commit', 'keyvalPress', 'keyvalRelease'].some(name => typeof controller?.[name] !== 'function')) {
            console.warn('Spacewar Touch: GNOME keyboard has changed, it stays stock');
            return;
        }
        this._actor = actor;
        this._controller = controller;
        try {
            this._hook(actor);
        } catch (e) {
            this._failKeyboard(e);
        }
    }

    _hook(actor) {
        this._destroyId = actor.connect('destroy', () => {
            this._gone = actor;
            this._releasedEarly = undefined;
            this._destroyId = this._visibilityId = 0;
            this._keys?.destroy(false);
            this._actor = this._controller = this._keys = null;
            this._clear();
        });
        this._visibilityId = actor.connect('visibility-changed', () => {
            if (!actor.visible) {
                if (this._erasing)
                    this._eraseWrapper(false);
                this._releasedEarly = undefined;
                this._manual = false;
                this._clear();
                this._keys?.reset();
                return;
            }
            try {
                this._liftToCaret(actor);
            } catch (e) {
                this._failKeyboard(e);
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
        this._hookLift(actor);

        if (this._user)
            this._wrapController();
        this._keys = new Keys(actor, {
            icon: name => this._icon(name),
            screen: () => this._layout,
            press: name => this._pressKey(name),
            modifier: (name, on) => on ? this._mods.add(name) : this._mods.delete(name),
            latched: name => this._mods.has(name),
            clear: () => this._clear(),
            locked: () => Main.sessionMode.isLocked,
            fail: error => {
                if (actor === this._actor)
                    this._failKeyboard(error);
            },
        });
    }

    // Latched modifiers of the keys around the letters. The lock screen has no such keys,
    // and what is typed there passes through GNOME's own methods only.
    _wrapController() {
        const controller = this._controller;
        if (!controller || this._commitWrapper)
            return;
        const commit = this._commitOrig = controller.commit;
        const press = this._pressOrig = controller.keyvalPress;
        const release = this._releaseOrig = controller.keyvalRelease;
        this._commitWrapper = async (str, mods) => {
            if (!this._mods.size)
                return commit.call(controller, str, mods);
            const latched = this._latched();
            this._clear();
            for (const c of shortcutCharacters(str, latched))
                this._chord(Clutter.unicode_to_keysym(c.codePointAt(0)), latched, mods);
        };
        this._pressWrapper = value => {
            if (!this._mods.size)
                return press.call(controller, value);
            const latched = this._latched();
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
        // GNOME erases by asking the app to delete the text before the cursor. WebKitGTK
        // ignores that request, the real key works everywhere and repeats while held.
        if (typeof controller.toggleDelete !== 'function')
            return;
        this._eraseOrig = controller.toggleDelete;
        this._eraseWrapper = on => {
            if (!!on === !!this._erasing)
                return;
            this._erasing = !!on;
            if (on)
                controller.keyvalPress(Clutter.KEY_BackSpace);
            else
                controller.keyvalRelease(Clutter.KEY_BackSpace);
        };
        controller.toggleDelete = this._eraseWrapper;
    }

    _unwrapController(controller = this._controller) {
        if (this._erasing)
            this._eraseWrapper(false);
        this._restoreIfOwned(controller, 'toggleDelete', this._eraseWrapper, this._eraseOrig);
        this._eraseWrapper = this._eraseOrig = null;
        this._restoreIfOwned(controller, 'commit', this._commitWrapper, this._commitOrig);
        this._restoreIfOwned(controller, 'keyvalPress', this._pressWrapper, this._pressOrig);
        this._restoreIfOwned(controller, 'keyvalRelease', this._releaseWrapper, this._releaseOrig);
        this._commitWrapper = this._pressWrapper = this._releaseWrapper = null;
        this._releasedEarly = undefined;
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

    // The capitals page is Shift: Ctrl+Shift+C copies in a terminal, Ctrl+C interrupts.
    _latched() {
        return new Set(this._keys?.shifted ? [...this._mods, 'Shift'] : this._mods);
    }

    // A key around the letters, with the latched modifiers and the shifted page.
    _pressKey(name) {
        const names = this._latched();
        this._clear();
        try {
            this._chord(Clutter[`KEY_${name}`], names, this._actor?._modifiers);
        } finally {
            this._actor?._disableAllModifiers?.();
            this._actor?._updateLevelFromHints?.(true);
        }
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
        this._dropLockScreen();
        this._disableKeyboard();
        if (this._user)
            this._disableUser();
        this._query?.cancel();
        this._query = null;
        this._resetPanel();
        this._anchor.destroy();
        this._anchor = null;
        this._injections.clear();
        this._fit(null);
        this._status.destroy();
        for (const [item, yAlign] of this._stockItems) {
            item.disconnectObject(this);
            item.set({y_align: yAlign, height: -1});
        }
        this._stockItems.clear();
        for (const actor of [this._recent, this._app, this._panel, this._lock, this._buttonsGap, this._clockGap,
            ...this._edges])
            actor.destroy();
        this._recent = this._app = this._appName = this._newWindow = this._panel = this._lock = null;
        this._buttonsGap = this._clockGap = this._edges = this._status = this._scale = this._injections = null;
        if (Main.overview.visible)
            Main.panel.add_style_pseudo_class('overview');
        // Shell puts its own items back where the session mode wants them.
        Main.panel._updatePanel();
    }
}

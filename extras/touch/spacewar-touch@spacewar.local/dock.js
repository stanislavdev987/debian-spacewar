// SPDX-License-Identifier: MIT
// The dock of the approved sketch: favorite and running applications, a wave under the
// finger, the gesture from the bottom edge. Other docks and effects take precedence.
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as AppFavorites from 'resource:///org/gnome/shell/ui/appFavorites.js';
import {AppMenu} from 'resource:///org/gnome/shell/ui/appMenu.js';
import * as EdgeDragAction from 'resource:///org/gnome/shell/ui/edgeDragAction.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {DOCK, HOP_SPRING, PULL, dockAction, dockWave, pullDock, pullMinimizes, pullWindow} from './logic.js';
import {Motion} from './spring.js';
import {Genies} from './windows.js';

const DASH = 'dash-to-dock@micxgx.gmail.com';
const LAMP = 'compiz-alike-magic-lamp-effect@hermes83.github.com';
// ExtensionState.ACTIVE of GNOME 48.
const ACTIVE = 1;
// Icons are painted at this size and scaled down, so the wave does not blur them.
const TEXTURE = 96;
// The dock slides this far down when it hides.
const DROP = 160;
const LONG_PRESS = 600;
// The finger may move this far during a long press.
const STEADY = 12;
// Above the dock by this much from its middle, a release opens nothing.
const AWAY = 180;
// A dock wider than the screen scrolls while the finger is this close to an end.
const EDGE = 56;
const SCROLL = 420;

const clamp = v => Math.max(0, Math.min(1, v));

// The part that decides what of ours may run, next to the extensions of the owner.
export class DockArea {
    constructor() {
        this._dock = null;
        this._genies = null;
        this._reasons = '';
        this._stateId = Main.extensionManager.connect('extension-state-changed', () => this._sync());
        this._sync();
    }

    _active(uuid) {
        return Main.extensionManager.lookup(uuid)?.state === ACTIVE;
    }

    _sync() {
        const dash = this._active(DASH);
        const lamp = this._active(LAMP);
        const reasons = [dash && `${DASH} is on, our dock and genie give way`,
            !dash && lamp && `${LAMP} is on, our genie gives way`].filter(r => r).join('; ');
        if (reasons !== this._reasons && reasons)
            console.log(`spacewar-dock: ${reasons}`);
        this._reasons = reasons;
        try {
            if (dash || lamp) {
                this._genies?.destroy();
                this._genies = null;
            }
            if (dash) {
                this._dock?.destroy();
                this._dock = null;
                return;
            }
            this._dock ??= new Dock(() => this._genies);
            if (!lamp)
                this._genies ??= new Genies(this._dock.motion, {
                    target: window => this._dock.target(window),
                    changed: () => this._dock?.refresh(),
                });
        } catch (e) {
            console.warn(`Spacewar Touch: the dock is off: ${e.message}\n${e.stack}`);
            this.destroy();
        }
    }

    get dock() {
        return this._dock;
    }

    get genies() {
        return this._genies;
    }

    destroy() {
        if (this._stateId)
            Main.extensionManager.disconnect(this._stateId);
        this._stateId = 0;
        const [genies, dock] = [this._genies, this._dock];
        this._genies = this._dock = null;
        genies?.destroy();
        dock?.destroy();
    }
}

class Dock {
    // genies() is null when another effect takes their place.
    constructor(genies) {
        this._genies = genies;
        this.motion = new Motion();
        this._signals = [];
        this._items = [];
        this._running = [];
        this._scroll = 0;
        this._limit = 0;
        this._finger = 0;
        this._press = null;
        this._peek = false;
        this._pull = null;
        this._later = 0;
        this._hot = -1;

        this.actor = new St.Widget({name: 'spacewarDock', reactive: true});
        this._plate = new St.Widget({style_class: 'spacewar-dock-plate'});
        this._row = new St.Widget();
        this._name = new St.Label({style_class: 'spacewar-dock-name', opacity: 0});
        for (const child of [this._plate, this._row, this._name])
            this.actor.add_child(child);
        Main.layoutManager.addChrome(this.actor);
        Main.uiGroup.set_child_above_sibling(this.actor, global.window_group);
        this._grip = new St.Widget({style_class: 'spacewar-dock-grip', width: 150, height: 5, visible: false});
        Main.uiGroup.insert_child_below(this._grip, this.actor);
        this._menuManager = new PopupMenu.PopupMenuManager(this.actor);
        this._shown = this.motion.spring(0, d => this._drawShown(d));
        this._wave = this.motion.spring(0, () => this._draw());
        this._drawShown(0);

        this._watch(this.actor, 'touch-event', (_a, event) => this._touch(event));
        this._watch(this.actor, 'button-press-event', (_a, event) => {
            this._down(event);
            return Clutter.EVENT_STOP;
        });
        this._watch(this.actor, 'motion-event', (_a, event) => {
            this._move(event);
            return Clutter.EVENT_PROPAGATE;
        });
        this._watch(this.actor, 'button-release-event', () => {
            this._up();
            return Clutter.EVENT_STOP;
        });

        const rebuild = () => this._queue(true);
        const sync = () => this._queue(false);
        this._watch(AppFavorites.getAppFavorites(), 'changed', rebuild);
        this._watch(Shell.AppSystem.get_default(), 'app-state-changed', rebuild);
        this._watch(global.display, 'notify::focus-window', () => {
            this._peek = false;
            sync();
        });
        for (const [obj, signals] of [
            [global.display, ['restacked', 'in-fullscreen-changed']],
            [global.window_manager, ['size-changed', 'minimize', 'unminimize', 'destroy', 'map']],
            [Main.overview, ['hidden']],
            [Main.keyboard, ['visibility-changed']],
        ]) {
            for (const signal of signals)
                this._watch(obj, signal, sync);
        }
        this._watch(Main.overview, 'showing', () => {
            this._genies()?.finishAll();
            this._cancelPress();
            sync();
        });
        this._watch(global.workspace_manager, 'active-workspace-changed', () => {
            this._genies()?.finishAll();
            sync();
        });
        this._watch(global.display, 'workareas-changed', () => {
            this._genies()?.finishAll();
            this._queue(true);
        });
        this._watch(Main.layoutManager, 'monitors-changed', () => {
            this._genies()?.finishAll();
            this._queue(true);
        });
        // A touch elsewhere puts away a dock that was called over a window.
        this._watch(global.stage, 'captured-event', (_stage, event) => {
            const type = event.type();
            if (this._peek && (type === Clutter.EventType.TOUCH_BEGIN || type === Clutter.EventType.BUTTON_PRESS) &&
                !this._menu) {
                const target = global.stage.get_event_actor(event);
                if (target && !this.actor.contains(target)) {
                    this._peek = false;
                    sync();
                }
            }
            return Clutter.EVENT_PROPAGATE;
        });

        this._addGesture();
        this._rebuild();
        this._sync();
    }

    _watch(obj, signal, fn) {
        this._signals.push([obj, obj.connect(signal, fn)]);
    }

    // GNOME's swipe from the bottom edge opens the keyboard: ours takes its place while
    // the dock is here. A text field and the panel still open the keyboard.
    _addGesture() {
        const stock = Main.keyboard._bottomDragAction;
        if (stock?.get_actor()) {
            global.stage.remove_action(stock);
            this._stock = stock;
        }
        this._gesture = new EdgeDragAction.EdgeDragAction(St.Side.BOTTOM, Shell.ActionMode.NORMAL);
        this._gesture.connect('progress', (_a, far) => this.pull(far));
        this._gesture.connect('activated', () => this.release(true));
        this._gesture.connect('gesture-cancel', () => this.release(false));
        global.stage.add_action_full('spacewar-dock', Clutter.EventPhase.CAPTURE, this._gesture);
    }

    _removeGesture() {
        global.stage.remove_action(this._gesture);
        this._gesture = null;
        if (this._stock && !this._stock.get_actor())
            global.stage.add_action_full('osk', Clutter.EventPhase.CAPTURE, this._stock);
        this._stock = null;
    }

    // A window started or stopped its way into the dock.
    refresh() {
        this._queue(false);
    }

    // Changes of windows and applications are handled once, after they are over.
    _queue(rebuild) {
        this._stale ||= rebuild;
        if (this._later)
            return;
        this._later = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._later = 0;
            try {
                if (this._stale && !this._press)
                    this._rebuild();
                this._sync();
            } catch (e) {
                console.warn(`Spacewar Touch: the dock failed: ${e.message}\n${e.stack}`);
            }
            return GLib.SOURCE_REMOVE;
        });
    }

    _apps() {
        const favorites = AppFavorites.getAppFavorites().getFavorites();
        const running = Shell.AppSystem.get_default().get_running()
            .filter(app => !favorites.includes(app) && app.get_windows().some(w => !w.skip_taskbar));
        // Newly started ones go to the end and stay in their place.
        this._running = this._running.filter(app => running.includes(app))
            .concat(running.filter(app => !this._running.includes(app)));
        return [...favorites, ...this._running];
    }

    _rebuild() {
        this._stale = false;
        const apps = this._apps();
        const same = this._items.length === apps.length + 2 && apps.every((app, i) => this._items[i].app === app);
        if (!same) {
            this._menu?.close();
            this._row.destroy_all_children();
            this._items = apps.map(app => {
                const icon = app.create_icon_texture(TEXTURE);
                // The theme's icon size would win over the one asked for.
                if (icon instanceof St.Icon)
                    icon.style = `icon-size: ${TEXTURE}px;`;
                return this._item({app, name: app.get_name(), child: icon});
            });
            const line = new St.Widget({style_class: 'spacewar-dock-separator', width: 1, height: 44});
            this._row.add_child(line);
            this._items.push({kind: 'separator', actor: line, width: 1, zoom: false});
            const grid = new St.Bin({style_class: 'spacewar-dock-apps',
                width: TEXTURE, height: TEXTURE,
                child: new St.Icon({icon_name: 'view-app-grid-symbolic', icon_size: 48})});
            this._items.push(this._item({app: null, name: 'Все приложения', child: grid}));
        }
        for (const item of this._items) {
            if (item.dot)
                item.dot.visible = item.app.state === Shell.AppState.RUNNING;
        }
        this._relayout();
    }

    _item({app, name, child}) {
        const actor = new St.Bin({width: TEXTURE, height: TEXTURE, child, accessible_name: name});
        actor.set_pivot_point(0.5, 1);
        this._row.add_child(actor);
        const item = {kind: app ? 'app' : 'apps', app, name, actor, width: DOCK.icon, zoom: true};
        if (app) {
            item.dot = new St.Widget({style_class: 'spacewar-dock-dot', width: DOCK.dot, height: DOCK.dot});
            this._row.add_child(item.dot);
            item.hop = this.motion.spring(0, () => this._draw(), HOP_SPRING, 40);
        }
        return item;
    }

    get _monitor() {
        return Main.layoutManager.primaryMonitor;
    }

    // At rest: the middle of the visible part, above its lower edge.
    _relayout() {
        if (!this._monitor)
            return;
        const area = Main.layoutManager.getWorkAreaForMonitor(Main.layoutManager.primaryIndex);
        const total = this._items.reduce((sum, item) => sum + item.width + DOCK.gap, 0);
        const room = area.width - 2 * DOCK.margin;
        // The dock with its widest wave fits the screen: smaller icons first, then scrolling.
        const {centres} = dockWave(this._items, 0, 0);
        const widest = Math.max(...centres.map(c => {
            const wave = dockWave(this._items, c, 1);
            return wave.right - wave.left;
        })) + 2 * DOCK.pad;
        this._fit = room / widest >= DOCK.least ? Math.min(1, room / widest) : 1;
        this._room = room;
        const width = Math.min((total + 2 * DOCK.pad) * this._fit, room);
        // Half of what does not fit. A long dock starts at its left end.
        const before = this._limit;
        this._limit = this._fit < 1 ? 0 : Math.max(0, (total + 2 * DOCK.pad - width) / 2);
        this._scroll = before ? Math.max(-this._limit, Math.min(this._limit, this._scroll)) : -this._limit;
        this._width = width;
        this.actor.set_size(width, DOCK.plate);
        this.actor.set_position(Math.round(area.x + (area.width - width) / 2),
            area.y + area.height - DOCK.bottom - DOCK.plate);
        if (this._limit)
            this._row.set_clip(0, -2 * DOCK.plate, width, 4 * DOCK.plate);
        else
            this._row.remove_clip();
        this._grip.set_position(Math.round(area.x + (area.width - 150) / 2), area.y + area.height - 16);
        this._draw();
    }

    // Only transforms move the icons, the plate alone changes its size.
    _draw() {
        if (!this._width)
            return;
        const wave = dockWave(this._items, this._finger, Math.max(0, this._wave.x));
        const middle = this._width / 2;
        const k = this._fit;
        // Near an end of the dock the row gives way, so that the plate stays on the screen.
        const half = this._room / 2 - DOCK.pad;
        const shift = this._limit ? 0 : Math.max(0, -half - wave.left * k) - Math.max(0, wave.right * k - half);
        const x = centre => middle + centre * k + shift - this._scroll;
        const centreY = DOCK.plate / 2;
        this._items.forEach((item, i) => {
            const cx = x(wave.centres[i]);
            if (item.kind === 'separator') {
                item.actor.translation_x = cx;
                item.actor.translation_y = centreY - 22;
                return;
            }
            const scale = wave.scales[i] * k * DOCK.icon / TEXTURE;
            item.actor.translation_x = cx - TEXTURE / 2;
            item.actor.translation_y = centreY + DOCK.icon * k / 2 - TEXTURE - Math.abs(item.hop?.x ?? 0);
            item.actor.set_scale(scale, scale);
            if (item.dot) {
                item.dot.translation_x = cx - DOCK.dot / 2;
                item.dot.translation_y = centreY + 36;
            }
        });
        const left = this._limit ? 0 : x(wave.left) - DOCK.pad;
        const right = this._limit ? this._width : x(wave.right) + DOCK.pad;
        this._plate.set_position(left, 0);
        this._plate.set_size(right - left, DOCK.plate);
        const item = this._items[this._hot];
        this._name.opacity = item ? Math.round(255 * clamp(this._wave.x * 1.6 - 0.4)) : 0;
        if (item) {
            if (this._name.text !== item.name)
                this._name.text = item.name;
            const [, width] = this._name.get_preferred_width(-1);
            const at = this.actor.x - this._monitor.x;
            const min = 8 - at;
            const max = this._monitor.width - 8 - at - width;
            this._name.translation_x = Math.max(min, Math.min(max, x(wave.centres[this._hot]) - width / 2));
            this._name.translation_y = centreY - 134;
        }
    }

    _drawShown(d) {
        this.actor.translation_y = DROP * (1 - clamp(d));
        this.actor.opacity = Math.round(255 * clamp(d * 2));
        this.actor.visible = d > 0.001;
        this._grip.opacity = Math.round(217 * clamp(1 - d));
    }

    _covered() {
        const workspace = global.workspace_manager.get_active_workspace();
        return global.get_window_actors().map(a => a.meta_window).filter(w => !w.minimized &&
            w.located_on_workspace(workspace) && w.get_monitor() === Main.layoutManager.primaryIndex &&
            (w.is_fullscreen() || w.get_maximized() === Meta.MaximizeFlags.BOTH));
    }

    // Also while a window is on its way to its icon or back, so that the icon is there.
    get wanted() {
        return !Main.overview.visible && !Main.keyboard.visible &&
            (this._peek || this._genies()?.running > 0 || !this._covered().length);
    }

    _sync() {
        const covered = this._covered();
        const wanted = this.wanted;
        this.actor.reactive = wanted;
        this._grip.visible = !Main.overview.visible && !Main.keyboard.visible && covered.length > 0 &&
            !covered.some(w => w.is_fullscreen());
        this._gesture.enabled = !Main.keyboard.visible;
        if (!wanted)
            this._cancelPress();
        const show = wanted ? 1 : 0;
        if (!this._pull && (this._shown.target !== show || !this._shown.moving && this._shown.x !== show))
            this._shown.to(show);
    }

    // Where the window of an application flows to, on the monitor, with the dock at rest.
    target(window) {
        const app = Shell.WindowTracker.get_default().get_window_app(window);
        if (!app || !this._monitor || window.get_monitor() !== Main.layoutManager.primaryIndex)
            return null;
        if (!this._items.some(item => item.app === app))
            this._rebuild();
        const index = this._items.findIndex(item => item.app === app);
        if (index < 0)
            return null;
        const {centres} = dockWave(this._items, 0, 0);
        const cx = Math.max(24, Math.min(this._width - 24, this._width / 2 + centres[index] * this._fit - this._scroll));
        return {
            x: this.actor.x + cx - 24 - this._monitor.x,
            y: this.actor.y + DOCK.plate / 2 - 6 - this._monitor.y,
            width: 48, height: 48,
        };
    }

    // The window in front, which the gesture pulls down.
    _front() {
        const window = global.display.focus_window;
        const types = [Meta.WindowType.NORMAL, Meta.WindowType.DIALOG, Meta.WindowType.MODAL_DIALOG];
        if (!window || window.minimized || !types.includes(window.get_window_type()) ||
            !window.located_on_workspace(global.workspace_manager.get_active_workspace()))
            return null;
        return window;
    }

    // far: how high the finger is above where it started. On the desktop nothing happens.
    pull(far) {
        const now = GLib.get_monotonic_time();
        if (!this._pull) {
            const window = this._front();
            if (!window)
                return;
            this._pull = {window, far: 0, speed: 0, time: now, session: null, from: this._peek ? 1 : 0};
        }
        const pull = this._pull;
        const dt = Math.max(1, now - pull.time) / 1e6;
        pull.speed = pull.speed * 0.4 + 0.6 * (far - pull.far) / dt;
        pull.far = far;
        pull.time = now;
        this._shown.set(Math.max(pull.from, pullDock(far)));
        const progress = pullWindow(far);
        if (progress && !pull.session)
            pull.session = this._genies()?.take(pull.window) ?? null;
        pull.session?.follow(progress);
    }

    release(activated) {
        const pull = this._pull;
        this._pull = null;
        if (!pull)
            return;
        // The finger rested before it left.
        const speed = GLib.get_monotonic_time() - pull.time > 100000 ? 0 : pull.speed;
        const run = speed * PULL.most / PULL.run;
        if (activated && pullMinimizes(pull.far, speed) && pull.window.can_minimize()) {
            pull.session?.commit(run);
            this._peek = false;
            pull.window.minimize();
        } else {
            pull.session?.cancel(run);
            this._peek = activated && pull.far > PULL.peek;
        }
        this._sync();
    }

    _point(event) {
        const [x, y] = event.get_coords();
        const centre = this.actor.x + this._width / 2;
        return {x: x - centre, y: y - this.actor.y - DOCK.plate / 2, at: [x, y]};
    }

    _touch(event) {
        const type = event.type();
        if (type === Clutter.EventType.TOUCH_BEGIN) {
            if (!this._press)
                this._down(event, event.get_event_sequence().get_slot());
        } else if (this._press && this._press.slot === event.get_event_sequence().get_slot()) {
            if (type === Clutter.EventType.TOUCH_UPDATE)
                this._move(event);
            else if (type === Clutter.EventType.TOUCH_END)
                this._up();
            else if (type === Clutter.EventType.TOUCH_CANCEL)
                this._cancelPress();
        }
        return Clutter.EVENT_STOP;
    }

    _down(event, slot = -1) {
        if (!this.actor.reactive || this._press)
            return;
        const point = this._point(event);
        this._press = {slot, at: point.at, timer: 0};
        this._aim(point);
        this._press.timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, LONG_PRESS, () => {
            this._press.timer = 0;
            this._popup();
            return GLib.SOURCE_REMOVE;
        });
        this._wave.to(1);
        if (this._limit)
            this._press.stop = this.motion.every(dt => this._autoScroll(dt));
    }

    _aim(point) {
        this._press.x = point.x;
        this._press.y = point.y;
        this._finger = (point.x + this._scroll) / this._fit;
        const {under} = dockWave(this._items, this._finger, 0);
        this._press.away = point.y < -AWAY;
        this._hot = this._press.away || this._items[under]?.kind === 'separator' ? -1 : under;
        this._draw();
    }

    _autoScroll(dt) {
        const press = this._press;
        const near = Math.abs(press.x) - (this._width / 2 - EDGE);
        if (near <= 0 || press.away)
            return;
        const before = this._scroll;
        this._scroll = Math.max(-this._limit, Math.min(this._limit, before + Math.sign(press.x) * SCROLL * dt));
        if (before !== this._scroll)
            this._aim({x: press.x, y: press.y});
    }

    _move(event) {
        const press = this._press;
        if (!press)
            return;
        const point = this._point(event);
        if (press.timer && Math.hypot(point.at[0] - press.at[0], point.at[1] - press.at[1]) > STEADY) {
            GLib.source_remove(press.timer);
            press.timer = 0;
        }
        this._aim(point);
    }

    _endPress() {
        const press = this._press;
        this._press = null;
        if (!press)
            return false;
        if (press.timer)
            GLib.source_remove(press.timer);
        press.stop?.();
        this._wave.to(0, undefined, () => {
            this._hot = -1;
            this._draw();
        });
        if (this._stale)
            this._queue(true);
        return true;
    }

    _cancelPress() {
        if (this._endPress())
            this._hot = -1;
    }

    _up() {
        const item = this._items[this._hot];
        if (this._endPress() && item)
            this.activate(item);
        this._hot = -1;
        this._draw();
    }

    activate(item) {
        if (item.kind === 'apps') {
            this._peek = false;
            Main.overview.showApps();
            return;
        }
        const {app} = item;
        const workspace = global.workspace_manager.get_active_workspace();
        const focus = global.display.focus_window;
        const windows = app.get_windows().filter(w => !w.skip_taskbar);
        const front = w => w.located_on_workspace(workspace) && (w === focus || focus?.get_transient_for() === w);
        const action = dockAction(app.state !== Shell.AppState.STOPPED,
            windows.map(w => ({minimized: w.minimized, front: front(w)})));
        this._peek = false;
        if (action === 'launch') {
            if (St.Settings.get().enable_animations)
                item.hop.to(0, -620);
            this._genies()?.launching(app);
            app.activate();
        } else if (action === 'minimize') {
            const window = windows.find(front);
            if (window.can_minimize())
                window.minimize();
        } else {
            Main.activateWindow(windows[0]);
        }
        this._sync();
    }

    // GNOME's own menu of an application.
    _popup() {
        const item = this._items[this._hot];
        if (item?.kind !== 'app')
            return;
        this._cancelPress();
        const menu = new AppMenu(item.actor, St.Side.BOTTOM, {favoritesSection: true, showSingleWindows: true});
        menu.setApp(item.app);
        // The colours of the theme, for this menu only.
        menu.actor.add_style_class_name('spacewar-dock-menu');
        Main.uiGroup.add_child(menu.actor);
        this._menuManager.addMenu(menu);
        this._menu = menu;
        menu.connect('open-state-changed', (_menu, open) => {
            if (open)
                return;
            // The menu closes from its own handlers.
            this._menuDrop = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                this._menuDrop = 0;
                this._dropMenu(menu);
                this._queue(true);
                return GLib.SOURCE_REMOVE;
            });
        });
        menu.open();
        this._menuManager.ignoreRelease();
    }

    _dropMenu(menu) {
        if (this._menu === menu)
            this._menu = null;
        this._menuManager.removeMenu(menu);
        menu.destroy();
    }

    destroy() {
        for (const [obj, id] of this._signals)
            obj.disconnect(id);
        this._signals = [];
        this._pull = null;
        this._cancelPress();
        if (this._later)
            GLib.source_remove(this._later);
        this._later = 0;
        if (this._menuDrop)
            GLib.source_remove(this._menuDrop);
        this._menuDrop = 0;
        if (this._menu) {
            this._menu.close();
            this._dropMenu(this._menu);
        }
        this._removeGesture();
        this.motion.destroy();
        this._grip.destroy();
        Main.layoutManager.removeChrome(this.actor);
        this.actor.destroy();
    }
}

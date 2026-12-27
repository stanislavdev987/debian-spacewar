// SPDX-License-Identifier: MIT
// The dock of the approved sketch: favorite and running applications, a wave under the
// finger, the gesture from the bottom edge. Other docks and effects take precedence.
import Clutter from 'gi://Clutter';
import Cogl from 'gi://Cogl';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';
import Gettext from 'gettext';
import * as AppFavorites from 'resource:///org/gnome/shell/ui/appFavorites.js';
import {AppMenu} from 'resource:///org/gnome/shell/ui/appMenu.js';
import * as EdgeDragAction from 'resource:///org/gnome/shell/ui/edgeDragAction.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {DOCK, HOP_SPRING, PULL, SPRING, dockAction, dockScroll, dockSize, dockWave, pullDock, pullMinimizes,
    pullWindow, rubber} from './logic.js';
import {Motion} from './spring.js';
import {Genies} from './windows.js';

const DASH = 'dash-to-dock@micxgx.gmail.com';
const LAMP = 'compiz-alike-magic-lamp-effect@hermes83.github.com';
// ExtensionState.ACTIVE of GNOME 48.
const ACTIVE = 1;
// Icons are painted at this size and scaled down, so the wave does not blur them.
const TEXTURE = 96;
// Our own tiles, in shares of the texture: the icons of a theme have margins inside their
// picture, so a tile of the full size looks larger than they do.
const TILE = 84;
// The dock slides this far down when it hides.
const DROP = 160;
const LONG_PRESS = 600;
// The finger may move this far during a long press.
const STEADY = 12;
// Above the dock by this much from its middle, a release opens nothing.
const AWAY = 180;
// Room above the plate for the wave and the hop, where the row of a long dock is clipped.
const HEAD = 96;
// The row of a long dock coasts for this long after the finger, seconds.
const COAST = 0.18;
// The finger rested: no coasting, microseconds.
const REST = 80000;

const clamp = v => Math.max(0, Math.min(1, v));

// The row of a long dock, cut by the plate with its round lower corners, and fading over
// 24 px towards a side where it goes on. Above the plate the sides run straight up.
const DECLARATIONS = `
uniform vec2 area;
uniform vec2 sides;
uniform vec2 fade;
uniform float bottom;`;
// Mutter paints an effect into a picture 3 px larger than the actor.
const CODE = `
vec2 at = cogl_tex_coord_in[0].st * (area + 3.0) - 1.5;
float round_ = ${DOCK.radius}.0;
vec2 q = vec2(max(sides.x + round_ - at.x, at.x - sides.y + round_), at.y - bottom + round_);
float outside = length(max(q, vec2(0.0))) + min(max(q.x, q.y), 0.0) - round_;
float alpha = clamp(0.5 - outside, 0.0, 1.0);
alpha *= mix(1.0, clamp((at.x - sides.x) / 24.0, 0.0, 1.0), fade.x);
alpha *= mix(1.0, clamp((sides.y - at.x) / 24.0, 0.0, 1.0), fade.y);
cogl_color_out *= alpha;`;

const FadeEffect = GObject.registerClass(
class SpacewarDockFade extends Shell.GLSLEffect {
    _init() {
        this._at = {};
        super._init();
        for (const name of ['area', 'sides', 'fade', 'bottom'])
            this._at[name] = this.get_uniform_location(name);
    }

    vfunc_build_pipeline() {
        this.add_glsl_snippet(Cogl.SnippetHook.FRAGMENT, DECLARATIONS, CODE, false);
    }

    send(name, ...values) {
        this.set_uniform_float(this._at[name], values.length, values);
    }
});

// The part that decides what of ours may run, next to the extensions of the owner.
export class DockArea {
    // hooks: icon(name) of this extension, keyboard() opens or closes the keyboard.
    constructor(hooks) {
        this._hooks = hooks;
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
            this._dock ??= new Dock(() => this._genies, this._hooks);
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
    constructor(genies, hooks) {
        this._genies = genies;
        this._hooks = hooks;
        this.motion = new Motion();
        this._signals = [];
        // _items are the icons on the screen: _base, and before them _extra while the
        // dock is called over a window.
        this._items = [];
        this._base = [];
        this._extra = [];
        this._keys = false;
        this._layout = null;
        this._running = [];
        this._scroll = 0;
        this._limit = 0;
        this._finger = 0;
        this._press = null;
        this._peek = false;
        this._pull = null;
        this._later = 0;
        this._hot = -1;
        // The last icon under the finger, kept whole while its wave goes down.
        this._kept = -1;

        this.actor = new St.Widget({name: 'spacewarDock', reactive: true});
        this._plate = new St.Widget({style_class: 'spacewar-dock-plate'});
        this._row = new St.Widget();
        // Clips and fades the row of a long dock.
        this._window = new St.Widget();
        this._window.add_child(this._row);
        this._fade = new FadeEffect();
        this._fade.enabled = false;
        this._window.add_effect(this._fade);
        this._name = new St.Label({style_class: 'spacewar-dock-name', opacity: 0});
        for (const child of [this._plate, this._window, this._name])
            this.actor.add_child(child);
        Main.layoutManager.addChrome(this.actor);
        Main.uiGroup.set_child_above_sibling(this.actor, global.window_group);
        this._grip = new St.Widget({style_class: 'spacewar-dock-grip', width: 150, height: 5, visible: false});
        Main.uiGroup.insert_child_below(this._grip, this.actor);
        this._menuManager = new PopupMenu.PopupMenuManager(this.actor);
        this._shown = this.motion.spring(0, d => this._drawShown(d));
        this._wave = this.motion.spring(0, () => this._draw());
        this._roll = this.motion.spring(0, x => {
            this._scroll = x;
            this._draw();
        }, SPRING, 100);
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
        ]) {
            for (const signal of signals)
                this._watch(obj, signal, sync);
        }
        // The swipe comes back at once, not with the idle: a finger may follow the keyboard.
        this._watch(Main.keyboard, 'visibility-changed', () => {
            this._gesture.enabled = !Main.keyboard.visible;
            sync();
        });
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
        const same = this._base.length === apps.length + 2 && apps.every((app, i) => this._base[i].app === app);
        if (!same) {
            this._menu?.close();
            this._row.destroy_all_children();
            this._base = apps.map(app => {
                const icon = app.create_icon_texture(TEXTURE);
                // The theme's icon size would win over the one asked for.
                if (icon instanceof St.Icon)
                    icon.style = `icon-size: ${TEXTURE}px;`;
                return this._item({app, name: app.get_name(), child: icon});
            });
            this._base.push(this._separator());
            // GNOME's own words, in the language of the session.
            const shell = Gettext.domain('gnome-shell');
            this._base.push(this._tile('apps', shell.gettext('Show Apps'), {icon_name: 'view-app-grid-symbolic'}));
            this._extra = [
                this._tile('keyboard', shell.gettext('Screen Keyboard'),
                    {gicon: this._hooks.icon('spacewar-keyboard-symbolic')}),
                this._separator(),
            ];
        }
        for (const item of this._base) {
            if (item.dot)
                item.dot.visible = item.app.state === Shell.AppState.RUNNING;
        }
        this._compose();
        this._relayout();
    }

    _compose() {
        for (const item of this._extra)
            item.actor.visible = this._keys;
        this._items = this._keys ? [...this._extra, ...this._base] : this._base;
    }

    // The keyboard tile: there while the dock is called over a window. It is the first one,
    // so a long dock shows its left end then.
    _setKeys(keys) {
        if (keys === this._keys || this._press || !this._extra.length)
            return;
        this._keys = keys;
        this._hot = this._kept = -1;
        this._compose();
        this._relayout(keys);
    }

    _separator() {
        const line = new St.Widget({style_class: 'spacewar-dock-separator', width: 1, height: 44});
        this._row.add_child(line);
        return {kind: 'separator', actor: line, width: 1, zoom: false};
    }

    _tile(kind, name, icon) {
        const tile = new St.Bin({style_class: 'spacewar-dock-apps', width: TILE, height: TILE,
            x_align: Clutter.ActorAlign.CENTER, y_align: Clutter.ActorAlign.CENTER,
            child: new St.Icon({...icon, icon_size: 42})});
        return this._item({kind, name, child: tile});
    }

    _item({kind = 'app', app = null, name, child}) {
        const actor = new St.Bin({width: TEXTURE, height: TEXTURE, child, accessible_name: name});
        actor.set_pivot_point(0.5, 1);
        this._row.add_child(actor);
        const item = {kind, app, name, actor, width: DOCK.icon, zoom: true};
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

    // The dock of these icons on this screen. The dock with its widest wave fits: smaller
    // icons first. When even the smallest do not, it is long: they stay small and the row
    // scrolls, see dockSize().
    _measure(items) {
        const area = Main.layoutManager.getWorkAreaForMonitor(Main.layoutManager.primaryIndex);
        const total = items.reduce((sum, item) => sum + item.width + DOCK.gap, 0);
        const room = area.width - 2 * DOCK.margin;
        const {centres} = dockWave(items, 0, 0);
        const widest = Math.max(...centres.map(c => {
            const wave = dockWave(items, c, 1);
            return wave.right - wave.left;
        })) + 2 * DOCK.pad;
        // limit: half of what does not fit at rest.
        const {long, fit, limit} = dockSize(total, widest, room);
        // The plate of a long dock may grow with the wave up to the whole room.
        const width = long ? room : Math.min((total + 2 * DOCK.pad) * fit, room);
        return {area, room, long, fit, width, limit, shown: long ? Math.min(total * fit + 2 * DOCK.pad, room) : width};
    }

    // At rest: the middle of the visible part, above its lower edge. A long dock starts at
    // its left end, and goes back there with start.
    _relayout(start = false) {
        if (!this._monitor)
            return;
        const layout = this._layout = this._measure(this._items);
        const {area, width, limit} = layout;
        const before = this._limit;
        this._fit = layout.fit;
        this._room = layout.room;
        this._limit = limit;
        this._width = width;
        this._roll.stop();
        // A row at its left end stays there when the dock gets longer.
        this._scroll = start || !before || this._scroll < 1 - before ? -limit
            : Math.max(-limit, Math.min(limit, this._scroll));
        this._roll.x = this._roll.target = this._scroll;
        this.actor.set_size(width, DOCK.plate);
        this.actor.set_position(Math.round(area.x + (area.width - width) / 2),
            area.y + area.height - DOCK.bottom - DOCK.plate);
        this._window.set_position(0, -HEAD);
        this._window.set_size(width, HEAD + DOCK.plate);
        this._window.clip_to_allocation = layout.long;
        this._row.set_position(0, HEAD);
        this._fade.enabled = layout.long;
        if (layout.long) {
            this._fade.send('area', width, HEAD + DOCK.plate);
            this._fade.send('bottom', HEAD + DOCK.plate);
        }
        this._grip.set_position(Math.round(area.x + (area.width - 150) / 2), area.y + area.height - 16);
        this._draw();
    }

    // Only transforms move the icons, the plate alone changes its size.
    _draw() {
        if (!this._width)
            return;
        const strength = Math.max(0, this._wave.x);
        const wave = dockWave(this._items, this._finger, strength);
        const middle = this._width / 2;
        const k = this._fit;
        const hot = this._items[this._hot];
        const kept = this._layout.long && this._items[this._kept];
        // Near an end of the dock the row gives way, so that the plate stays on the screen.
        const {offset, over} = dockScroll({
            scroll: this._scroll, limit: this._limit, left: wave.left * k, right: wave.right * k,
            half: this._room / 2 - DOCK.pad, strength,
            hot: kept && {
                centre: wave.centres[this._kept] * k, size: kept.width * wave.scales[this._kept] * k,
            },
        });
        const x = centre => middle + centre * k - offset - over;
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
        // The plate does not follow the row where it is pulled past its end.
        let left = middle + wave.left * k - offset - DOCK.pad;
        let right = middle + wave.right * k - offset + DOCK.pad;
        if (this._layout.long) {
            left = Math.max(left, middle - this._room / 2);
            right = Math.min(right, middle + this._room / 2);
            this._fade.send('sides', left, right);
            this._fade.send('fade', clamp((left - x(wave.left) + DOCK.pad) / 24),
                clamp((x(wave.right) + DOCK.pad - right) / 24));
        }
        this._plate.set_position(left, 0);
        this._plate.set_size(right - left, DOCK.plate);
        this._name.opacity = hot ? Math.round(255 * clamp(this._wave.x * 1.6 - 0.4)) : 0;
        if (hot) {
            if (this._name.text !== hot.name)
                this._name.text = hot.name;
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
        // A dock that is on its way down keeps its icons.
        if (this._peek)
            this._setKeys(true);
        else if (wanted || !this.actor.visible)
            this._setKeys(false);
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

    // Where the window of an application flows to, on the monitor, with the dock at rest
    // and without the keyboard tile: a window on its way leaves that dock behind.
    target(window) {
        const app = Shell.WindowTracker.get_default().get_window_app(window);
        if (!app || !this._monitor || window.get_monitor() !== Main.layoutManager.primaryIndex)
            return null;
        if (!this._base.some(item => item.app === app))
            this._rebuild();
        const index = this._base.findIndex(item => item.app === app);
        if (index < 0)
            return null;
        const {area, fit, limit, shown} = this._measure(this._base);
        const scroll = !this._limit || this._scroll < 1 - this._limit ? -limit
            : Math.max(-limit, Math.min(limit, this._scroll));
        const {centres} = dockWave(this._base, 0, 0);
        const half = shown / 2 - 24;
        const cx = Math.max(-half, Math.min(half, centres[index] * fit - scroll));
        return {
            x: area.x + area.width / 2 + cx - 24 - this._monitor.x,
            y: area.y + area.height - DOCK.bottom - DOCK.plate / 2 - 6 - this._monitor.y,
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
        // Further up the window leaves, and the desktop dock has no keyboard tile.
        this._setKeys(far <= PULL.window);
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
        // A finger on a row that is still coasting only stops it.
        const caught = this._roll.moving && Math.abs(this._roll.v) > 60;
        this._roll.stop();
        this._press = {slot, at: point.at, timer: 0, caught, roll: null};
        if (caught) {
            this._press.x = point.x;
            return;
        }
        this._aim(point);
        this._press.timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, LONG_PRESS, () => {
            this._press.timer = 0;
            this._popup();
            return GLib.SOURCE_REMOVE;
        });
        this._wave.to(1);
    }

    _aim(point) {
        this._press.x = point.x;
        this._press.y = point.y;
        this._finger = (point.x + this._scroll) / this._fit;
        const {under} = dockWave(this._items, this._finger, 0);
        this._press.away = point.y < -AWAY;
        this._hot = this._press.away || this._items[under]?.kind === 'separator' ? -1 : under;
        if (this._hot >= 0)
            this._kept = this._hot;
        this._draw();
    }

    _move(event) {
        const press = this._press;
        if (!press)
            return;
        const point = this._point(event);
        const dx = point.at[0] - press.at[0], dy = point.at[1] - press.at[1];
        if (press.timer && Math.hypot(dx, dy) > STEADY) {
            GLib.source_remove(press.timer);
            press.timer = 0;
        }
        // Sideways on a long dock the finger takes the row.
        if (!press.roll && this._limit && Math.abs(dx) > STEADY && Math.abs(dx) > Math.abs(dy)) {
            if (press.timer)
                GLib.source_remove(press.timer);
            press.timer = 0;
            press.roll = {x: point.at[0], from: this._scroll, speed: 0, time: GLib.get_monotonic_time()};
            this._wave.to(0, undefined, () => {
                this._hot = -1;
                this._draw();
            });
        }
        if (press.roll)
            this._drag(point);
        else if (!press.caught)
            this._aim(point);
    }

    _drag(point) {
        const roll = this._press.roll;
        const now = GLib.get_monotonic_time();
        const before = this._scroll;
        // Past an end the row follows a third of the way.
        const at = rubber(roll.from - (point.at[0] - roll.x), this._limit);
        const dt = Math.max(1000, now - roll.time) / 1e6;
        roll.speed = roll.speed * 0.4 + 0.6 * (at - before) / dt;
        roll.time = now;
        this._roll.set(at);
    }

    // The row goes on for a moment and comes to rest inside its ends.
    _coast(roll) {
        const rested = !roll || GLib.get_monotonic_time() - roll.time > REST;
        const speed = rested ? 0 : Math.max(-3000, Math.min(3000, roll.speed));
        const to = Math.max(-this._limit, Math.min(this._limit, this._scroll + speed * COAST));
        this._roll.x = this._scroll;
        if (to !== this._scroll || speed)
            this._roll.to(to, speed);
    }

    // Whether the finger was still choosing an icon.
    _endPress() {
        const press = this._press;
        this._press = null;
        if (!press)
            return false;
        if (press.timer)
            GLib.source_remove(press.timer);
        const chose = !press.roll && !press.caught;
        if (chose) {
            this._wave.to(0, undefined, () => {
                this._hot = -1;
                this._draw();
            });
        } else {
            this._coast(press.roll);
        }
        if (this._stale || this._keys !== this._peek)
            this._queue(this._stale);
        return chose;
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
        if (item.kind === 'keyboard') {
            this._peek = false;
            this._hooks.keyboard();
            this._sync();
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

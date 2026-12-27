// SPDX-License-Identifier: MIT
// A window flows into its icon in the dock and out of it (genie.js).
//
// GNOME's own effect of the same signal has started when ours runs. For a window we take
// over it is ended at once, by GNOME's own method, so GNOME never waits for us. Nothing of
// GNOME is replaced: other effects do that and may leave a copy behind when they go.
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {GenieLayer} from './genie.js';
import {GENIE_SPRING} from './logic.js';

const TYPES = [Meta.WindowType.NORMAL, Meta.WindowType.DIALOG, Meta.WindowType.MODAL_DIALOG];
// A window that shows this long after a tap on the icon comes out of it, microseconds.
const LAUNCH = 15e6;

// GNOME's own effect of this signal ends here, at the place of the window.
function endStock(actor, name) {
    const done = {minimize: '_minimizeWindowDone', unminimize: '_unminimizeWindowDone', map: '_mapWindowDone'}[name];
    Main.wm[done]?.(Main.wm._shellwm, actor);
    settle(actor);
}

function settle(actor) {
    const rect = actor.meta_window.get_buffer_rect();
    actor.remove_all_transitions();
    actor.set_pivot_point(0, 0);
    actor.set_scale(1, 1);
    actor.set_position(rect.x, rect.y);
}

const clamp = v => Math.max(0, Math.min(1, v));

export class Genies {
    // hooks: target(window) with the icon on the monitor or null when there is none,
    // changed() when a window starts or ends its way.
    constructor(motion, hooks) {
        this._motion = motion;
        this._hooks = hooks;
        this._sessions = new Map();
        this._fresh = new Set();
        this._launched = null;
        this._signals = [];
        for (const actor of global.get_window_actors())
            this._watchWindow(actor.meta_window);
        this._watch(global.display, 'window-created', (_display, window) => {
            this._fresh.add(window);
            this._watchWindow(window);
        });
        for (const name of ['minimize', 'unminimize', 'map'])
            this._watch(global.window_manager, name, (_wm, actor) => this._run(actor, name));
        this._watch(global.window_manager, 'destroy', (_wm, actor) => this._sessions.get(actor)?.finish());
        this._watch(global.window_manager, 'kill-window-effects', (_wm, actor) => this._sessions.get(actor)?.finish());
    }

    _watch(obj, signal, fn) {
        this._signals.push([obj, obj.connect(signal, fn)]);
    }

    _watchWindow(window) {
        window.connectObject('unmanaged', () => this._fresh.delete(window), this);
    }

    // A tap on the icon of an application that had no window.
    launching(app) {
        this._launched = {app, until: GLib.get_monotonic_time() + LAUNCH};
    }

    _claim(actor, name) {
        const window = actor.meta_window;
        if (!TYPES.includes(window.get_window_type()) || !this._possible(window))
            return false;
        return name !== 'map' || this._fresh.has(window) && this._launched !== null &&
            GLib.get_monotonic_time() < this._launched.until &&
            window.get_window_type() === Meta.WindowType.NORMAL &&
            Shell.WindowTracker.get_default().get_window_app(window) === this._launched.app;
    }

    _possible(window) {
        return St.Settings.get().enable_animations && !Main.overview.visible && (Main.wm._shouldAnimate?.() ?? true) &&
            window.located_on_workspace(global.workspace_manager.get_active_workspace()) &&
            this._hooks.target(window) !== null;
    }

    // Runs after GNOME's own handler of the same signal.
    _run(actor, name) {
        const claimed = this._claim(actor, name);
        if (name === 'map') {
            this._fresh.delete(actor.meta_window);
            if (claimed)
                this._launched = null;
        }
        let session = this._sessions.get(actor);
        if (!claimed) {
            session?.finish();
            return;
        }
        try {
            const out = name !== 'minimize';
            endStock(actor, name);
            session ??= this._start(actor, out ? 1 : 0);
            // GNOME has just made the window opaque again.
            actor.opacity = 0;
            session?.go(out ? 0 : 1);
        } catch (e) {
            console.warn(`Spacewar Touch: the genie failed: ${e.message}\n${e.stack}`);
            this._sessions.get(actor)?.finish();
            actor.opacity = 255;
        }
    }

    _start(actor, progress) {
        const window = actor.meta_window;
        const icon = this._hooks.target(window);
        const monitor = Main.layoutManager.monitors[window.get_monitor()];
        if (!icon || !monitor || actor.width <= 0 || actor.height <= 0)
            return null;
        const session = new Session(this, actor, monitor, icon, progress);
        this._sessions.set(actor, session);
        this._hooks.changed();
        return session;
    }

    // The window follows the finger: follow(progress), then commit(speed) or cancel(speed),
    // speed in progress per second.
    take(window) {
        const actor = window.get_compositor_private();
        if (!actor || !this._possible(window) || !window.can_minimize())
            return null;
        return this._sessions.get(actor) ?? this._start(actor, 0);
    }

    finishAll() {
        for (const session of [...this._sessions.values()])
            session.finish();
    }

    get running() {
        return this._sessions.size;
    }

    destroy() {
        this.finishAll();
        for (const [obj, id] of this._signals)
            obj.disconnect(id);
        this._signals = [];
        for (const actor of global.get_window_actors())
            actor.meta_window.disconnectObject(this);
        this._fresh.clear();
    }
}

// One window on its way. The window itself is hidden, a layer draws its copy.
class Session {
    constructor(owner, actor, monitor, icon, progress) {
        this._owner = owner;
        this._actor = actor;
        this._frames = [];
        this._layer = new GenieLayer(actor, monitor,
            {x: actor.x - monitor.x, y: actor.y - monitor.y, width: actor.width, height: actor.height}, icon);
        // Above the windows, below the dock.
        Main.uiGroup.insert_child_above(this._layer, global.window_group);
        this._destroyId = actor.connect('destroy', () => {
            this._destroyId = 0;
            this._actor = null;
            this.finish();
        });
        this._spring = owner._motion.spring(progress, p => this._draw(p), GENIE_SPRING);
        actor.opacity = 0;
        this._draw(progress);
    }

    // rounded-window-corners draws the shadow of a window in an actor of its own.
    _shade(opacity) {
        const shadow = this._actor?.rwcCustomData?.shadow;
        if (shadow)
            shadow.opacity = opacity;
    }

    _draw(value) {
        const p = clamp(value);
        this._layer.progress = p;
        // On every frame: a new window may get its shadow, and GNOME's effect of a new window
        // may start, after it has set off.
        this._shade(0);
        if (this._actor?.get_transition('opacity')) {
            settle(this._actor);
            this._actor.opacity = 0;
        }
        this._layer.opacity = Math.round(255 * clamp((1 - p) * 14));
    }

    // Frame times on this device, one line per motion in the journal.
    _count(on) {
        if (on && !this._stopCount) {
            this._stopCount = this._owner._motion.every(dt => this._frames.push(dt * 1000));
        } else if (!on && this._stopCount) {
            this._stopCount();
            this._stopCount = null;
        }
    }

    // The gesture may still hold a session that a rotation or the window has ended.
    follow(progress) {
        if (this._layer)
            this._spring.set(progress);
    }

    commit(speed) {
        this._speed = speed;
    }

    cancel(speed) {
        this.go(0, speed);
    }

    go(target, speed = this._speed) {
        if (!this._layer)
            return;
        this._speed = undefined;
        this._count(true);
        this._spring.to(target, speed, () => this.finish());
    }

    finish() {
        if (!this._layer)
            return;
        this._spring.stop();
        this._count(false);
        // The first interval is the guess of the first frame.
        const times = this._frames.slice(1);
        if (times.length) {
            const average = times.reduce((a, b) => a + b, 0) / times.length;
            console.log(`spacewar-genie: ${times.length} frames, average ${average.toFixed(1)} ms, ` +
                `longest ${Math.max(...times).toFixed(1)} ms`);
        }
        this._layer.destroy();
        this._layer = null;
        this._owner._hooks.changed();
        if (this._actor) {
            this._actor.disconnect(this._destroyId);
            this._actor.opacity = 255;
            this._shade(255);
            this._owner._sessions.delete(this._actor);
        } else {
            for (const [actor, session] of this._owner._sessions) {
                if (session === this)
                    this._owner._sessions.delete(actor);
            }
        }
    }
}

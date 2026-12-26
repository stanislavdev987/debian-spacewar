// SPDX-License-Identifier: MIT
// The motion of the approved sketch for GNOME's own menus, buttons, sliders, calendar and
// notifications. Sizes, colours and places are not touched: only transforms, opacity and
// one shader move, and at rest every actor is as GNOME left it. A fault here leaves a
// thing without its motion, never without its action.
import Clutter from 'gi://Clutter';
import Cogl from 'gi://Cogl';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as BoxPointer from 'resource:///org/gnome/shell/ui/boxpointer.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {MENU_PULL, menuFrame, menuRow, pullShare, releaseOpens, swipeGoes} from './logic.js';
import {Motion} from './spring.js';

// A finger that has moved this far is no longer a tap, logical pixels.
const SLOP = 9;
const CASCADE = 70;

const BEGINS = [Clutter.EventType.TOUCH_BEGIN, Clutter.EventType.BUTTON_PRESS];
const MOVES = [Clutter.EventType.TOUCH_UPDATE, Clutter.EventType.MOTION];
const ENDS = [Clutter.EventType.TOUCH_END, Clutter.EventType.BUTTON_RELEASE, Clutter.EventType.TOUCH_CANCEL];

// The finger or the mouse button an event belongs to.
const same = (press, event) => press && (press.sequence?.get_slot() ?? -1) ===
    (event.get_event_sequence()?.get_slot() ?? -1);

const pressOf = (event, target) => {
    const [x, y] = event.get_coords();
    return {sequence: event.get_event_sequence(), x, y, target};
};

// From actor up to, not including, top.
function* upTo(actor, top) {
    for (let a = actor; a && a !== top; a = a.get_parent())
        yield a;
}

// The buttons under a finger that turned into a drag must not click.
function letGo(target, top) {
    for (const actor of upTo(target, top))
        actor.fake_release?.();
}

// The speed of a value under the finger, per second, smoothed over the last moves.
class Speed {
    constructor(value, time) {
        this.value = value;
        this.time = time;
        this.v = 0;
    }

    add(value, time) {
        const dt = Math.max(1, time - this.time) / 1000;
        this.v = this.v * 0.4 + 0.6 * (value - this.value) / dt;
        this.value = value;
        this.time = time;
    }
}

const DECLARATIONS = `
uniform vec2 size;
uniform float cut;
uniform float radius;`;
// The window ends at 'cut' with round corners, as if it were that high.
const CODE = `
vec2 at = cogl_tex_coord_in[0].st * size;
vec2 q = vec2(abs(at.x - size.x * 0.5) - (size.x * 0.5 - radius), at.y - (cut - radius));
float d = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - radius;
cogl_color_out *= clamp(0.5 - d * 2.0, 0.0, 1.0);`;

const RevealEffect = GObject.registerClass(
class SpacewarRevealEffect extends Shell.GLSLEffect {
    _init() {
        this._at = {};
        super._init();
        for (const name of ['size', 'cut', 'radius'])
            this._at[name] = this.get_uniform_location(name);
    }

    vfunc_build_pipeline() {
        this.add_glsl_snippet(Cogl.SnippetHook.FRAGMENT, DECLARATIONS, CODE, false);
    }

    show(width, height, cut, radius) {
        this.set_uniform_float(this._at.size, 2, [width, height]);
        this.set_uniform_float(this._at.cut, 1, [cut]);
        this.set_uniform_float(this._at.radius, 1, [radius]);
        this.queue_repaint();
    }
});

// Scales of one actor that come from two places, such as a row and a press.
class Scales {
    constructor() {
        this._actors = new Map();
    }

    set(actor, part, value) {
        let entry = this._actors.get(actor);
        if (!entry) {
            if (value === 1)
                return;
            const [x, y] = actor.get_pivot_point();
            entry = {parts: new Map(), pivot: [x, y]};
            entry.destroyed = actor.connect('destroy', () => this._actors.delete(actor));
            this._actors.set(actor, entry);
            actor.set_pivot_point(0.5, 0.5);
        }
        if (value === 1)
            entry.parts.delete(part);
        else
            entry.parts.set(part, value);
        const scale = [...entry.parts.values()].reduce((a, b) => a * b, 1);
        actor.set_scale(scale, scale);
        if (!entry.parts.size) {
            actor.set_pivot_point(...entry.pivot);
            actor.disconnect(entry.destroyed);
            this._actors.delete(actor);
        }
    }

    destroy() {
        for (const [actor, entry] of this._actors) {
            actor.disconnect(entry.destroyed);
            actor.set_scale(1, 1);
            actor.set_pivot_point(...entry.pivot);
        }
        this._actors.clear();
    }
}

// Buttons give way under the finger, a slider's handle grows. press(actor) names what an
// actor does: {scale, bounce, pop} or null.
export class Presses {
    constructor(motion = new Motion(), scales = new Scales()) {
        this._motion = motion;
        this._scales = scales;
        this._own = [];
        this._springs = new Map();
        this._sliders = new Map();
        this._press = null;
    }

    // container: reactive, only such actors see the events on their way.
    watch(container, what) {
        const id = container.connect('captured-event', (_actor, event) => {
            try {
                this.event(container, what, event);
            } catch (e) {
                console.warn(`Spacewar Touch: a motion failed: ${e.message}\n${e.stack}`);
            }
            return Clutter.EVENT_PROPAGATE;
        });
        const gone = container.connect('destroy', () => this._own.splice(this._own.indexOf(entry), 1));
        const entry = [container, id, gone];
        this._own.push(entry);
    }

    event(container, what, event) {
        const type = event.type();
        if (BEGINS.includes(type)) {
            const target = global.stage.get_event_actor(event);
            for (const actor of upTo(target, container)) {
                if (actor.startDragging && actor._handleRadius !== undefined) {
                    this._slider(actor);
                    break;
                }
                const kind = what(actor);
                if (!kind)
                    continue;
                this.cancel();
                this._press = {...pressOf(event, actor), kind};
                this._spring(actor).to(kind.scale);
                break;
            }
        } else if (MOVES.includes(type) && same(this._press, event)) {
            const [x, y] = event.get_coords();
            if (Math.hypot(x - this._press.x, y - this._press.y) > SLOP)
                this.cancel();
        } else if (ENDS.includes(type) && same(this._press, event)) {
            const {target, kind} = this._press;
            this._press = null;
            this._spring(target).to(1, kind.bounce ?? 3);
            const icon = type !== Clutter.EventType.TOUCH_CANCEL && kind.pop?.(target);
            if (icon) {
                const spring = this._spring(icon);
                spring.set(0.72);
                spring.to(1, 2);
            }
        }
    }

    cancel() {
        const press = this._press;
        this._press = null;
        if (press)
            this._spring(press.target).to(1);
    }

    _spring(actor) {
        let spring = this._springs.get(actor);
        if (!spring) {
            spring = this._motion.spring(1, x => this._scales.set(actor, 'press', x));
            this._springs.set(actor, spring);
            const id = actor.connect('destroy', () => {
                spring.stop();
                this._springs.delete(actor);
            });
            spring.destroyed = id;
        }
        return spring;
    }

    // Only the handle is painted again, nothing is laid out.
    _slider(slider) {
        if (this._sliders.has(slider))
            return;
        let radius = 0;
        const spring = this._motion.spring(1, x => {
            if (radius) {
                slider._handleRadius = radius * x;
                slider.queue_repaint();
            }
        });
        const ids = [
            slider.connect('drag-begin', () => {
                radius ||= slider.get_theme_node().get_length('-slider-handle-radius');
                spring.to(1.35);
            }),
            slider.connect('drag-end', () => spring.to(1)),
            slider.connect('destroy', () => {
                spring.stop();
                this._sliders.delete(slider);
            }),
        ];
        this._sliders.set(slider, {spring, ids});
    }

    destroy() {
        for (const [container, ...ids] of this._own)
            ids.forEach(id => container.disconnect(id));
        this._own = [];
        for (const [actor, spring] of this._springs) {
            spring.stop();
            actor.disconnect(spring.destroyed);
        }
        this._springs.clear();
        for (const [slider, {spring, ids}] of this._sliders) {
            spring.stop();
            ids.forEach(id => slider.disconnect(id));
            slider._handleRadius = slider.get_theme_node().get_length('-slider-handle-radius');
            slider.queue_repaint();
        }
        this._sliders.clear();
        this._press = null;
        this._motion.destroy();
        this._scales.destroy();
    }
}

// The window of a panel button. It follows the finger down from the button and up again,
// its rows come one by one. GNOME's box pointer keeps the grab, the focus and the signals,
// only its own slide and fade are replaced.
class Drop {
    // rows() gives the actors of the rows, side() the camera side the panel stands at.
    constructor(motion, scales, button, rows, side) {
        this._scales = scales;
        this._button = button;
        this._menu = button.menu;
        // The window that moves, and the actor that has the grab: the quick settings keep
        // their submenus beside the window, under one actor.
        this._pointer = this._menu._boxPointer;
        this._grabber = this._menu.actor;
        this._rows = rows;
        this._side = side;
        this._moved = new Map();
        this._effect = null;
        this._held = false;
        this._closing = null;
        this._velocity = undefined;
        this._spring = motion.spring(0, p => this._draw(p));

        const pointer = this._pointer;
        pointer.open = (animate, onComplete) => this._open(animate, onComplete);
        pointer.close = (animate, onComplete) => this._close(animate, onComplete);
        this._buttonId = button.connect('captured-event', (_actor, event) => this._guard(() => this._onButton(event)));
        this._menuId = this._grabber.connect('captured-event', (_actor, event) => this._guard(() => this._onMenu(event)));
        this._from = this._drag = this._back = null;
    }

    _guard(run) {
        try {
            return run();
        } catch (e) {
            console.warn(`Spacewar Touch: a motion failed: ${e.message}\n${e.stack}`);
            this._from = this._drag = null;
            this._held = false;
            return Clutter.EVENT_PROPAGATE;
        }
    }

    _open(animate, onComplete) {
        const pointer = this._pointer;
        const shown = pointer.visible;
        this._closing = null;
        pointer._muteKeys = pointer._muteInput = false;
        pointer.remove_all_transitions();
        pointer.show();
        pointer.translation_x = 0;
        if (!shown)
            this._spring.x = 0;
        if (this._held) {
            this._spring.set(this._spring.x);
        } else if (!animate) {
            this._spring.set(1);
            onComplete?.();
        } else {
            this._draw(this._spring.x);
            this._spring.to(1, undefined, onComplete);
        }
    }

    _close(animate, onComplete) {
        const pointer = this._pointer;
        const velocity = this._velocity;
        this._velocity = undefined;
        this._held = false;
        this._from = this._drag = null;
        if (!pointer.visible || this._closing) {
            // Already on its way: at once if asked so.
            if (!animate)
                this._closing?.();
            return;
        }
        pointer._muteInput = pointer._muteKeys = true;
        pointer.remove_all_transitions();
        this._closing = () => {
            this._closing = null;
            this._spring.stop();
            this._spring.x = this._spring.target = this._spring.v = 0;
            this._rest();
            pointer.hide();
            pointer.opacity = 0;
            onComplete?.();
        };
        if (!animate)
            this._closing();
        else
            this._spring.to(0, velocity, () => this._closing?.());
    }

    _draw(p) {
        if (this._closing && p <= 0.002) {
            this._closing();
            return;
        }
        if (Math.abs(p - 1) < 0.0005) {
            this._rest();
            this._pointer.opacity = 255;
            return;
        }
        const f = menuFrame(p);
        const pointer = this._pointer;
        pointer.opacity = f.opacity;
        pointer.set_pivot_point(0.85, 0);
        pointer.set_scale(f.sx, f.sy);
        pointer.translation_y = f.dy;
        this._reveal(f.shown);
        this._drawRows(p);
    }

    _reveal(share) {
        const {box} = this._menu;
        const [width, height] = box.allocation.get_size();
        if (!width || !height)
            return;
        if (!this._effect) {
            this._effect = new RevealEffect();
            box.add_effect_with_name('spacewar-reveal', this._effect);
        }
        // The rows move beyond the window: they must not widen the picture of the shader.
        box.set_clip(0, 0, width, height);
        const radius = box.get_theme_node().get_border_radius(St.Corner.BOTTOMLEFT);
        this._effect.show(width, height, share * height, radius);
    }

    // Rows of one height move together, from the top.
    _drawRows(p) {
        const {box} = this._menu;
        const lines = new Map();
        for (const actor of this._rows()) {
            if (!actor.visible || !actor.allocation.get_height())
                continue;
            let y = 0;
            for (const a of upTo(actor, box))
                y += a.allocation.y1;
            const line = [...lines.keys()].find(other => Math.abs(other - y) < 8) ?? y;
            lines.set(line, [...lines.get(line) ?? [], actor]);
        }
        const order = [...lines.keys()].sort((a, b) => a - b);
        order.forEach((line, i) => {
            const row = menuRow(p, i, order.length);
            for (const actor of lines.get(line)) {
                if (!this._moved.has(actor)) {
                    const id = actor.connect('destroy', () => this._moved.delete(actor));
                    this._moved.set(actor, {id, opacity: actor.opacity, y: actor.translation_y});
                }
                const stock = this._moved.get(actor);
                actor.translation_y = stock.y + row.dy;
                actor.opacity = Math.round(stock.opacity * row.alpha);
                this._scales.set(actor, 'row', row.scale);
            }
        });
    }

    // Everything back as GNOME has it.
    _rest() {
        const pointer = this._pointer;
        pointer.set_scale(1, 1);
        pointer.set_pivot_point(0, 0);
        pointer.translation_y = 0;
        if (this._effect) {
            this._menu.box.remove_effect(this._effect);
            this._menu.box.remove_clip();
            this._effect = null;
        }
        for (const [actor, stock] of this._moved) {
            actor.disconnect(stock.id);
            actor.translation_y = stock.y;
            actor.opacity = stock.opacity;
            this._scales.set(actor, 'row', 1);
        }
        this._moved.clear();
    }

    // How far the finger is towards the screen from the button. With the panel at the side
    // the windows also come out sideways.
    _far(from, event) {
        const [x, y] = event.get_coords();
        const [dx, dy] = [x - from.x, y - from.y];
        const side = this._side();
        const inward = side === 'left' ? dx : side === 'right' ? -dx : -Infinity;
        return dy >= Math.abs(dx) || inward < dy ? dy : inward;
    }

    _length() {
        return Math.max(MENU_PULL.least, this._menu.box.allocation.get_height());
    }

    // The window is closed. A tap opens it as before, a finger on its way draws it out.
    _onButton(event) {
        const type = event.type();
        if (BEGINS.includes(type)) {
            if (type === Clutter.EventType.BUTTON_PRESS && event.get_button() !== 1)
                return Clutter.EVENT_PROPAGATE;
            this._from = {...pressOf(event), away: false};
            return Clutter.EVENT_STOP;
        }
        if (!same(this._from, event))
            return Clutter.EVENT_PROPAGATE;
        if (MOVES.includes(type))
            this._pulled(event);
        else if (ENDS.includes(type))
            this._release(event);
        return Clutter.EVENT_STOP;
    }

    _pulled(event) {
        const from = this._from;
        const far = this._far(from, event);
        const [x, y] = event.get_coords();
        from.away ||= Math.hypot(x - from.x, y - from.y) > 2 * SLOP;
        if (!this._drag) {
            if (far <= SLOP)
                return;
            // From here on the menu has the grab, and the moves of this finger go to it.
            this._held = true;
            this._spring.x = 0;
            this._drag = {p0: 0, far, speed: new Speed(0, event.get_time())};
            this._menu.open(BoxPointer.PopupAnimation.FULL);
            return;
        }
        const p = pullShare(this._drag.p0 + (far - this._drag.far) / this._length());
        this._drag.speed.add(p, event.get_time());
        this._spring.set(p);
    }

    _release(event) {
        const [from, drag] = [this._from, this._drag];
        this._from = this._drag = null;
        if (!drag) {
            if (!from.away && event.type() !== Clutter.EventType.TOUCH_CANCEL)
                this._menu.toggle();
            return;
        }
        this._held = false;
        const v = Math.max(-9, Math.min(9, drag.speed.v));
        if (releaseOpens(this._spring.x, v) && event.type() !== Clutter.EventType.TOUCH_CANCEL) {
            this._spring.to(1, v);
        } else {
            this._velocity = v;
            this._menu.close(BoxPointer.PopupAnimation.FULL);
        }
    }

    _scrolls(target) {
        for (const actor of upTo(target, this._menu.box)) {
            const adjustment = actor instanceof St.ScrollView ? actor.vadjustment : null;
            if (adjustment && adjustment.value < adjustment.upper - adjustment.page_size - 1)
                return true;
        }
        return false;
    }

    // The window is open: a finger that goes up draws it back, unless a list under it can
    // still scroll or a slider has it. A finger drawing it out stays here too.
    _onMenu(event) {
        const type = event.type();
        if (this._from && !BEGINS.includes(type)) {
            const result = this._onButton(event);
            if (result === Clutter.EVENT_STOP)
                return result;
        }
        if (BEGINS.includes(type)) {
            const target = global.stage.get_event_actor(event);
            const slider = [...upTo(target, this._pointer)].some(a => a.startDragging);
            // A frame that takes no touch of its own gives the box pointer.
            if (this._pointer.contains(target) && !slider)
                this._back = pressOf(event, target);
            return Clutter.EVENT_PROPAGATE;
        }
        if (!same(this._back, event))
            return Clutter.EVENT_PROPAGATE;
        const back = this._back;
        const [x, y] = event.get_coords();
        const [dx, dy] = [x - back.x, y - back.y];
        if (MOVES.includes(type)) {
            if (!back.drag) {
                if (dy < -SLOP && -dy > Math.abs(dx) && !this._scrolls(back.target)) {
                    letGo(back.target, this._grabber);
                    this.claimed?.();
                    this._held = true;
                    back.drag = {p0: this._spring.x, y, speed: new Speed(this._spring.x, event.get_time())};
                    return Clutter.EVENT_STOP;
                }
                if (Math.abs(dx) > SLOP || Math.abs(dy) > SLOP)
                    this._back = null;
                return Clutter.EVENT_PROPAGATE;
            }
            const p = pullShare(back.drag.p0 + (y - back.drag.y) / this._length());
            back.drag.speed.add(p, event.get_time());
            this._spring.set(p);
            return Clutter.EVENT_STOP;
        }
        if (!ENDS.includes(type))
            return Clutter.EVENT_PROPAGATE;
        this._back = null;
        if (!back.drag)
            return Clutter.EVENT_PROPAGATE;
        this._drag = back.drag;
        this._from = back;
        this._release(event);
        return Clutter.EVENT_STOP;
    }

    destroy() {
        this._button.disconnect(this._buttonId);
        this._grabber.disconnect(this._menuId);
        this._spring.stop();
        this._closing?.();
        delete this._pointer.open;
        delete this._pointer.close;
        this._rest();
        if (this._pointer.visible)
            this._pointer.opacity = 255;
        this._from = this._drag = this._back = null;
    }
}

// The month slides in from the side it is on.
class Month {
    constructor(motion, calendar) {
        this._calendar = calendar;
        this._month = this._current();
        this._spring = motion.spring(0, x => this._draw(x));
        const stock = calendar._rebuildCalendar;
        calendar._rebuildCalendar = (...args) => {
            stock.apply(calendar, args);
            const month = this._current();
            const step = Math.sign(month - this._month);
            this._month = month;
            if (step && calendar.mapped) {
                this._spring.x = step;
                this._spring.v = 0;
                this._draw(step);
                this._spring.to(0);
            }
        };
    }

    _current() {
        const date = this._calendar._selectedDate;
        return date.getFullYear() * 12 + date.getMonth();
    }

    _draw(x) {
        const calendar = this._calendar;
        // The days on their way stay inside the card of the calendar.
        if (x)
            calendar.set_clip(0, 0, calendar.width, calendar.height);
        else if (calendar.has_clip)
            calendar.remove_clip();
        const days = calendar.get_children().slice(calendar._firstDayIndex);
        for (const day of days) {
            day.translation_x = x * calendar.width * 0.8;
            day.opacity = Math.round(255 * Math.max(0, 1 - Math.abs(x)));
        }
    }

    destroy() {
        this._spring.stop();
        this._draw(0);
        delete this._calendar._rebuildCalendar;
    }
}

// Notifications leave sideways under the finger, and one after another on «Clear».
// Each one is closed by its own close(), as GNOME does.
class Swipes {
    constructor(motion, menu, view, presses) {
        this._motion = motion;
        this._menu = menu;
        this._view = view;
        this._presses = presses;
        this._flying = new Map();
        this._cascade = new Map();
        this._press = null;
        // Only reactive actors see the events on their way: the window itself does.
        this._boxId = menu.actor.connect('captured-event', (_actor, event) => {
            try {
                return this._event(event);
            } catch (e) {
                console.warn(`Spacewar Touch: a motion failed: ${e.message}\n${e.stack}`);
                this._press = null;
                return Clutter.EVENT_PROPAGATE;
            }
        });
        const stock = view.clear;
        this._stockClear = () => stock.call(view);
        view.clear = () => this._clear();
        // A window that goes away takes the rest of the cascade with it at once.
        this._openId = menu.connect('open-state-changed', (_menu, open) => {
            if (!open)
                this._flush();
        });
    }

    _message(target) {
        for (const actor of upTo(target, this._view)) {
            if (actor.notification && actor.canClose?.())
                return this._view.contains(actor) ? actor : null;
        }
        return null;
    }

    _event(event) {
        const type = event.type();
        if (BEGINS.includes(type)) {
            const target = global.stage.get_event_actor(event);
            const message = this._view.contains(target) ? this._message(target) : null;
            this._press = message && !this._flying.has(message) ? {...pressOf(event, target), message} : null;
            return Clutter.EVENT_PROPAGATE;
        }
        const press = this._press;
        if (!same(press, event))
            return Clutter.EVENT_PROPAGATE;
        const [x, y] = event.get_coords();
        const [dx, dy] = [x - press.x, y - press.y];
        if (MOVES.includes(type)) {
            if (!press.speed) {
                if (Math.abs(dy) > SLOP + 3) {
                    this._press = null;
                } else if (Math.abs(dx) > SLOP && Math.abs(dx) > Math.abs(dy)) {
                    letGo(press.target, this._menu.actor);
                    this._presses.cancel();
                    press.speed = new Speed(dx, event.get_time());
                } else {
                    return Clutter.EVENT_PROPAGATE;
                }
            }
            if (press.speed) {
                press.speed.add(dx, event.get_time());
                this._flight(press.message).set(dx);
                return Clutter.EVENT_STOP;
            }
            return Clutter.EVENT_PROPAGATE;
        }
        if (!ENDS.includes(type))
            return Clutter.EVENT_PROPAGATE;
        this._press = null;
        if (!press.speed)
            return Clutter.EVENT_PROPAGATE;
        const {message} = press;
        const {v} = press.speed;
        const spring = this._flight(message);
        if (type !== Clutter.EventType.TOUCH_CANCEL && swipeGoes(spring.x, message.width, v))
            this._leave(message, Math.sign(spring.x || v) * message.width * 1.4, v);
        else
            spring.to(0, v, () => this._land(message));
        return Clutter.EVENT_STOP;
    }

    _flight(message) {
        let flight = this._flying.get(message);
        if (!flight) {
            const [px, py] = message.get_pivot_point();
            const width = message.width || 1;
            const spring = this._motion.spring(0, x => {
                message.translation_x = x;
                message.rotation_angle_z = x / width * 3;
                message.opacity = Math.round(255 * Math.max(0, 1 - Math.abs(x) / width));
            }, undefined, 100);
            const id = message.connect('destroy', () => {
                spring.stop();
                this._flying.delete(message);
            });
            message.set_pivot_point(0.5, 0.5);
            flight = {spring, id, pivot: [px, py]};
            this._flying.set(message, flight);
        }
        return flight.spring;
    }

    _land(message) {
        const flight = this._flying.get(message);
        if (!flight)
            return;
        this._flying.delete(message);
        flight.spring.stop();
        message.disconnect(flight.id);
        message.set({translation_x: 0, rotation_angle_z: 0, opacity: 255});
        message.set_pivot_point(...flight.pivot);
    }

    _leave(message, to, v) {
        this._flight(message).to(to, v, () => message.close());
    }

    _clear() {
        const items = this._view.messages.filter(m => m.canClose());
        if (!this._menu.isOpen || !St.Settings.get().enable_animations || items.length < 2) {
            this._stockClear();
            return;
        }
        items.forEach((item, i) => {
            if (this._cascade.has(item))
                return;
            const gone = item.connect('destroy', () => this._drop(item));
            const timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, i * CASCADE, () => {
                this._cascade.get(item).timer = 0;
                this._leave(item, item.width * 1.4, 900);
                return GLib.SOURCE_REMOVE;
            });
            this._cascade.set(item, {timer, gone});
        });
    }

    _drop(item) {
        const entry = this._cascade.get(item);
        if (!entry)
            return;
        if (entry.timer)
            GLib.source_remove(entry.timer);
        this._cascade.delete(item);
    }

    // What was to be closed is closed now.
    _flush() {
        this._press = null;
        const closing = new Set(this._cascade.keys());
        for (const [message, flight] of this._flying) {
            if (Math.abs(flight.spring.target) > 0)
                closing.add(message);
            else
                this._land(message);
        }
        for (const item of closing) {
            const entry = this._cascade.get(item);
            if (entry) {
                item.disconnect(entry.gone);
                this._drop(item);
            }
            this._land(item);
            item.close();
        }
    }

    destroy() {
        this._flush();
        this._menu.actor.disconnect(this._boxId);
        this._menu.disconnect(this._openId);
        delete this._view.clear;
    }
}

const hasClass = (actor, name) => actor.has_style_class_name?.(name);

// Everything that moves in the two windows of the user's session.
export class Moves {
    constructor(side) {
        this._motion = new Motion();
        this._scales = new Scales();
        this._parts = [];
        const {quickSettings, dateMenu} = Main.panel.statusArea;
        const presses = new Presses(this._motion, this._scales);
        this._parts.push(presses);

        const grid = quickSettings.menu._grid;
        this._add(quickSettings, () => grid.get_children(), side, presses);
        presses.watch(quickSettings.menu.actor, actor => {
            if (hasClass(actor, 'spacewar-round'))
                return {scale: 0.84, bounce: 4};
            if (hasClass(actor, 'spacewar-wide-button'))
                return {scale: 0.95};
            if (hasClass(actor, 'spacewar-tile'))
                return {scale: 0.95, pop: tile => this._circle(tile)};
            return null;
        });

        const list = dateMenu._messageList;
        const column = list.get_parent().get_children().find(c => c !== list);
        const controls = () => list._dndButton.get_parent();
        this._add(dateMenu, () => [...column.get_children(), list._scrollView, controls()], side, presses);
        presses.watch(dateMenu.menu.actor, actor => {
            if (actor === list._dndButton)
                return {scale: 0.96};
            if (actor === list._clearButton)
                return {scale: 0.93};
            return null;
        });
        this._parts.push(new Month(this._motion, dateMenu._calendar));
        this._parts.push(new Swipes(this._motion, dateMenu.menu, list._messageView, presses));
    }

    _add(button, rows, side, presses) {
        const drop = new Drop(this._motion, this._scales, button, rows, side);
        drop.claimed = () => presses.cancel();
        this._parts.push(drop);
    }

    // The round icon of a tile.
    _circle(tile) {
        const find = actor => {
            if (actor instanceof St.Icon && actor.visible && hasClass(actor, 'quick-toggle-icon'))
                return actor;
            for (const child of actor.get_children()) {
                const found = find(child);
                if (found)
                    return found;
            }
            return null;
        };
        return find(tile);
    }

    destroy() {
        // The last added goes first: it was built on what came before.
        for (const part of this._parts.reverse()) {
            try {
                part.destroy();
            } catch (e) {
                console.warn(`Spacewar Touch: a motion was not fully removed: ${e.message}`);
            }
        }
        this._parts = [];
        this._motion.destroy();
        this._scales.destroy();
    }
}

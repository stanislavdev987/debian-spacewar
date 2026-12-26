// SPDX-License-Identifier: MIT
// The lock screen as in the sketch, made of GNOME's own unlock dialog: its actors are
// moved and restyled, and destroy() gives them back. The password is not touched here:
// GNOME's prompt checks it as before, and the arrow button does what Enter does.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as Layout from 'resource:///org/gnome/shell/ui/layout.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as MessageTray from 'resource:///org/gnome/shell/ui/messageTray.js';
import {lockFrame} from './logic.js';
import {barHeight} from './menu.js';
import {Presses} from './moves.js';
import {Motion} from './spring.js';

const {CENTER, FILL, START} = Clutter.ActorAlign;
const COLUMN = 400;
const MARGIN = 24;
// The wrong password: the field starts at rest with this speed, one unit is SHAKE pixels.
const KICK = 26;
const SHAKE = 34;
// Landscape, from LockWide.dc.html: the columns, their distance from the edges and the
// gap under the clock.
const EDGE = 56;
const RIGHT_COLUMN = 360;
const CLOCK_GAP = 26;
// GNOME's blur and dim behind the prompt, as in unlockDialog.js.
const BLUR_RADIUS = 90;
const BLUR_BRIGHTNESS = 0.65;

const lerp = (from, to, part) => Math.round(from + (to - from) * part);

// Places the parts of the dialog. Should our code fail here, GNOME's own layout places
// them until everything is given back.
const LockLayout = GObject.registerClass(class SpacewarLockLayout extends Clutter.LayoutManager {
    _init(owner, stock) {
        super._init();
        this.owner = owner;
        this.stock = stock;
    }

    vfunc_get_preferred_width() {
        return [0, 0];
    }

    vfunc_get_preferred_height() {
        return [0, 0];
    }

    vfunc_allocate(container, box) {
        try {
            this.owner.allocate(box);
        } catch (e) {
            this.owner.later(e);
            this.stock.vfunc_allocate(container, box);
        }
    }
});

export class LockScreen {
    // hooks: icon(name), screen() with the camera side, gone(), fail(error)
    constructor(dialog, hooks) {
        this.dialog = dialog;
        this._hooks = hooks;
        this._language = GLib.get_language_names()[0] ?? '';
        this._undo = [];
        this._outside = [];
        this._children = {};
        this._idle = 0;
        this._compact = false;
        const {_clock: clock, _stack: stack, _notificationsBox: notifications,
            _promptBox: prompt, _adjustment: adjustment} = dialog;
        // The buttons of the corner: Ubuntu keeps them in a box, GNOME and Debian have the
        // one button that switches users.
        const corner = dialog._menuButtons ?? dialog._otherUserButton;
        const main = stack?.get_parent();
        if (!main || !clock?._time || !clock._date || !clock._hint || !prompt || !adjustment ||
            !notifications?._notificationBox || !corner || !dialog._backgroundGroup ||
            !dialog._updateBackgroundEffects)
            throw new Error('GNOME unlock dialog has changed');
        this._main = main;
        this._clock = clock;
        this._stack = stack;
        this._notifications = notifications;
        this._corner = corner;
        this._prompt = prompt;
        this._adjustment = adjustment;
        try {
            this._build();
        } catch (e) {
            this.destroy();
            throw e;
        }
    }

    get _ru() {
        return this._language.startsWith('ru');
    }

    // A change that destroy() takes back.
    _change(apply, revert) {
        this._undo.push(revert);
        apply();
    }

    _class(actor, name) {
        this._change(() => actor.add_style_class_name(name), () => actor.remove_style_class_name(name));
    }

    _set(actor, values) {
        const stock = Object.fromEntries(Object.keys(values).map(key => [key, actor[key]]));
        this._change(() => actor.set(values), () => actor.set(stock));
    }

    // Signals of objects that outlive the dialog.
    _listen(object, signal, fn) {
        this._outside.push([object, object.connect(signal, () => this._guard(fn))]);
    }

    // Signals of the dialog's own actors.
    _follow(object, signal, fn) {
        const id = object.connect(signal, (...args) => this._guard(() => fn(...args)));
        this._undo.push(() => object.disconnect(id));
    }

    _guard(run) {
        try {
            run();
        } catch (e) {
            this._hooks.fail(e);
        }
    }

    // Actors must not be destroyed while they are being allocated.
    later(error) {
        this._error ??= error;
        this._idle ||= GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
            this._idle = 0;
            this._hooks.fail(this._error);
            return GLib.SOURCE_REMOVE;
        });
    }

    _build() {
        const {dialog, _main: main, _clock: clock, _stack: stack} = this;
        this._destroyId = dialog.connect('destroy', () => {
            this._destroyId = 0;
            this.destroy(false);
            this._hooks.gone(this);
        });
        this._class(dialog, 'spacewar-lock');
        this._moving();

        // The clock leaves the stack: it stays on the screen beside the prompt.
        const index = stack.get_children().indexOf(clock);
        this._change(() => {
            stack.remove_child(clock);
            main.add_child(clock);
        }, () => {
            // A new parent shows a hidden actor, GNOME hides the clock behind the prompt.
            const {visible} = clock;
            main.remove_child(clock);
            stack.insert_child_at_index(clock, index);
            clock.visible = visible;
        });
        this._change(() => clock.set_child_at_index(clock._date, 0),
            () => clock.set_child_at_index(clock._time, 0));
        this._change(() => clock._hint.hide(), () => clock._hint.show());
        const capital = () => {
            const {text} = clock._date;
            const upper = text.charAt(0).toUpperCase() + text.slice(1);
            if (text !== upper)
                clock._date.text = upper;
        };
        this._undo.push(() => clock._updateClock());
        this._follow(clock._date, 'notify::text', capital);
        capital();
        // Set by _restyle: to the left in landscape.
        this._set(clock._date, {x_align: clock._date.x_align});
        this._set(clock._time, {x_align: clock._time.x_align});
        this._background();
        // GNOME puts the box of the prompt into the whole height of the stack.
        this._set(this._prompt, {y_align: START});

        this._hint = new St.BoxLayout({style_class: 'spacewar-lock-hint', orientation: Clutter.Orientation.VERTICAL});
        this._hint.add_child(new St.Bin({
            style_class: 'spacewar-lock-circle', x_align: CENTER,
            child: new St.Icon({gicon: this._hooks.icon('spacewar-lock-symbolic')}),
        }));
        this._hint.add_child(new St.Label({
            text: this._ru ? 'Коснитесь, чтобы разблокировать' : 'Touch to unlock', x_align: CENTER,
        }));
        this._change(() => main.add_child(this._hint), () => this._hint.destroy());
        this._resting();

        this._cards();
        this._player();

        const layout = main.layout_manager;
        this._change(() => (main.layout_manager = new LockLayout(this, layout)),
            () => (main.layout_manager = layout));

        this._undo.push(() => {
            this._notifications.visible = true;
            this._notifications.set({translation_y: 0, scale_x: 1, scale_y: 1});
            this._notifications.set_pivot_point(0, 0);
            this._clock.set_pivot_point(0, 0);
        });
        // Runs after GNOME's own handler, which fades the clock away.
        this._undo.push(() => dialog._setTransitionProgress(this._adjustment.value));
        this._follow(this._adjustment, 'notify::value', () => this._progress());
        this._follow(this._prompt, 'child-added', (_box, child) => this._decorate(child));
        this._undo.push(() => this._strip());
        this._prompt.get_children().forEach(child => this._decorate(child));
        if (Main.keyboard)
            this._listen(Main.keyboard, 'visibility-changed', () => this._progress());
        this._progress();
    }

    // The motion of the sketch: only transforms and opacity. GNOME's swipe tracker moves
    // the value under the finger, the spring takes it from where the finger left it.
    _moving() {
        const {dialog, _adjustment: adjustment} = this;
        this._motion = new Motion();
        this._presses = new Presses();
        this._presses.watch(dialog, actor => actor.has_style_class_name?.('spacewar-go') ? {scale: 0.85} : null);
        this._offset = 0;
        this._heights = {};
        this._speed = {value: adjustment.value, time: 0, v: 0};

        const tracker = dialog._swipeTracker;
        if (!tracker)
            return;
        let written = 0;
        let goal = 0;
        const settle = this._motion.spring(adjustment.value, x => {
            // A new swipe, a tap or a key took the screen over.
            if (adjustment.get_transition('value') || Math.abs(adjustment.value - written) > 0.001) {
                settle.stop();
                return;
            }
            adjustment.value = Math.max(0, Math.min(1, x));
            written = adjustment.value;
        });
        const id = tracker.connect('end', (_tracker, _duration, end) => this._guard(() => {
            if (!St.Settings.get().enable_animations || dialog._adjustment !== adjustment)
                return;
            const rested = GLib.get_monotonic_time() / 1000 - this._speed.time > 100;
            goal = end;
            written = settle.x = adjustment.value;
            // GNOME's own ease gives way to the spring.
            adjustment.remove_transition('value');
            settle.to(goal, rested ? 0 : this._speed.v, () => {
                if (goal === 0 && dialog._activePage === dialog._clock)
                    dialog._maybeDestroyAuthPrompt();
            });
        }));
        this._undo.push(() => {
            tracker.disconnect(id);
            // Left on its way: the value goes where the finger sent it.
            if (settle.moving) {
                settle.stop();
                adjustment.value = goal;
            }
        });
    }

    _sample(value) {
        const time = GLib.get_monotonic_time() / 1000;
        const dt = Math.max(1, time - this._speed.time) / 1000;
        const v = dt > 0.1 ? 0 : this._speed.v * 0.4 + 0.6 * (value - this._speed.value) / dt;
        this._speed = {value, time, v};
    }

    // Everything at its place for the part of the way the screen has made.
    _move() {
        const part = Math.max(0, Math.min(1, this._adjustment.value));
        const f = lockFrame(part);
        const put = (actor, {dy, scale, alpha}, fade = true) => {
            if (!actor)
                return;
            actor.translation_y = dy;
            actor.set_scale(scale, scale);
            if (fade)
                actor.opacity = Math.round(255 * alpha);
        };
        put(this._hint, f.hint);
        if (this._preview)
            this._preview.opacity = this._hint.opacity;
        if (!this._wide) {
            this._notifications.set_pivot_point(0.5, 0);
            put(this._notifications, f.cards, false);
        } else {
            put(this._notifications, {dy: 0, scale: 1}, false);
        }
        this._moveClock(part);

        const auth = this._auth;
        if (!auth)
            return;
        // GNOME grows and lifts the whole prompt, its parts move on their own here.
        if (part > 0)
            this._prompt.set({opacity: 255, scale_x: 1, scale_y: 1, translation_y: 0});
        put(auth._userWell, f.face);
        put(auth._mainBox, f.field);
        put(this._cancel, f.cancel);
        if (auth._message)
            auth._message.translation_y = f.field.dy;
    }

    // The clock stands where it was allocated at rest and travels from there. In portrait
    // it shrinks with the finger into the small one that the prompt has beside it.
    _moveClock(part) {
        const clock = this._clock;
        clock.translation_y = Math.round(this._offset * part);
        const {big, small = big * 0.55} = this._heights;
        const [, height] = clock.get_preferred_height(-1);
        const scale = !this._wide && big && height ? (big + (small - big) * part) / height : 1;
        clock.set_pivot_point(this._wide ? 0 : 0.5, 0);
        clock.set_scale(scale, scale);
    }

    _shake(row) {
        this._shaking?.stop();
        this._shaking = this._motion.spring(0, x => (row.translation_x = x * SHAKE));
        this._shaking.to(0, KICK);
    }

    // A soft shade keeps the white text readable on a light wallpaper at rest. GNOME puts
    // its blur back after a change of monitors or scale, so ours follows each time.
    _background() {
        const {dialog} = this;
        this._shade = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL});
        this._shade.add_constraint(new Layout.MonitorConstraint({primary: true}));
        this._shade.add_child(new St.Widget({style_class: 'spacewar-shade-top', x_expand: true}));
        this._shade.add_child(new St.Widget({y_expand: true}));
        this._shade.add_child(new St.Widget({style_class: 'spacewar-shade-bottom', x_expand: true}));
        this._change(() => dialog.insert_child_above(this._shade, dialog._backgroundGroup),
            () => this._shade.destroy());
        const stock = dialog._updateBackgroundEffects;
        this._change(() => (dialog._updateBackgroundEffects = () => {
            stock.call(dialog);
            this._guard(() => this._blur());
        }), () => {
            delete dialog._updateBackgroundEffects;
            dialog._updateBackgroundEffects();
        });
    }

    // At rest the wallpaper is sharp, behind the prompt it is GNOME's.
    _blur() {
        const part = Math.max(0, Math.min(1, this._adjustment.value));
        const {scaleFactor} = St.ThemeContext.get_for_stage(global.stage);
        for (const widget of this.dialog._backgroundGroup) {
            widget.get_effect('blur')?.set({
                radius: Math.round(BLUR_RADIUS * scaleFactor * part),
                brightness: 1 - (1 - BLUR_BRIGHTNESS) * part,
            });
        }
        this._shade.opacity = Math.round(255 * (1 - part));
    }

    // In landscape the sketch shows the prompt already at rest. This is only its look: a
    // touch anywhere opens GNOME's own prompt, as everywhere on this screen.
    _resting() {
        const user = this.dialog._user;
        if (!user)
            return;
        const preview = new St.BoxLayout({
            style_class: 'spacewar-preview', orientation: Clutter.Orientation.VERTICAL, visible: false,
        });
        const avatar = new St.Bin({style_class: 'spacewar-preview-avatar', x_align: CENTER});
        const name = new St.Label({style_class: 'spacewar-preview-name', x_align: CENTER});
        const field = new St.BoxLayout({style_class: 'spacewar-preview-field', x_align: CENTER});
        field.add_child(new St.Label({
            text: this._ru ? 'Введите пароль' : 'Enter password', x_expand: true, y_align: CENTER,
        }));
        field.add_child(new St.Bin({
            style_class: 'spacewar-preview-go', y_align: CENTER,
            child: new St.Icon({gicon: this._hooks.icon('spacewar-right-symbolic')}),
        }));
        for (const part of [avatar, name, field])
            preview.add_child(part);
        const show = () => {
            const text = user.get_real_name() || user.get_user_name() || '';
            const file = user.get_icon_file();
            const photo = !!file && GLib.file_test(file, GLib.FileTest.EXISTS);
            name.text = text;
            avatar.style = photo ? `background-image: url("${file}"); background-size: cover;` : null;
            avatar.child?.destroy();
            if (!photo) {
                avatar.child = text
                    ? new St.Label({text: text.charAt(0).toUpperCase(), x_align: CENTER, y_align: CENTER})
                    : new St.Icon({icon_name: 'avatar-default-symbolic'});
            }
        };
        this._listen(user, 'changed', show);
        this._listen(user, 'notify::is-loaded', show);
        this._change(() => this._main.add_child(preview), () => preview.destroy());
        this._preview = preview;
        show();
    }

    // The side of the camera became known.
    relayout() {
        this._main.queue_relayout();
    }

    _progress() {
        this._sample(this._adjustment.value);
        this._clock.set({visible: true, opacity: 255});
        this._move();
        this._blur();
        this._showList();
        this._main.queue_relayout();
    }

    // Cards that are only transparent would still take the touches meant for the prompt.
    _showList() {
        this._notifications.visible = this._adjustment.value < 1 ||
            (!!this._wide && !Main.keyboard?.visible);
    }

    _mark(name, on) {
        if (on)
            this.dialog.add_style_class_name(name);
        else
            this.dialog.remove_style_class_name(name);
    }

    // Style classes and visibility change sizes, which may not happen during an allocation.
    // sideways: landscape with the keyboard, where the picture stands beside the name.
    _restyle(compact, wide, sideways) {
        if (compact === this._compact && wide === this._wide && sideways === this._sideways)
            return;
        this._compact = compact;
        this._wide = wide;
        this._sideways = sideways;
        this._restyleId ||= GLib.idle_add(GLib.PRIORITY_HIGH_IDLE, () => {
            this._restyleId = 0;
            this._guard(() => {
                this._mark('spacewar-compact', this._compact);
                this._mark('spacewar-wide', this._wide);
                this._mark('spacewar-side', this._sideways);
                this._clock._date.x_align = this._clock._time.x_align = this._wide ? START : CENTER;
                if (this._preview)
                    this._preview.visible = this._wide;
                this._hint.visible = !this._wide || !this._preview;
                this._showList();
                this._side();
                this._move();
            });
            return GLib.SOURCE_REMOVE;
        });
    }

    _side() {
        const widget = this._auth?._userWell.get_child();
        if (widget)
            this._turn(widget, this._sideways);
    }

    // The style class goes with the orientation: the theme's sizes depend on it.
    _turn(widget, sideways) {
        widget.orientation = sideways ? Clutter.Orientation.HORIZONTAL : Clutter.Orientation.VERTICAL;
        widget.remove_style_class_name(sideways ? 'vertical' : 'horizontal');
        widget.add_style_class_name(sideways ? 'horizontal' : 'vertical');
    }

    allocate(box) {
        const [width, height] = [box.x2 - box.x1, box.y2 - box.y1];
        const wide = width > height;
        const part = Math.max(0, Math.min(1, this._adjustment.value));
        const typing = !!Main.keyboard?.visible;
        const bottom = height - (typing && part > 0 ? Main.keyboard.keyboardActor.height : 0);
        const panel = barHeight();
        const {side, edge = 0} = this._hooks.screen() ?? {};
        const left = wide && side === 'left' ? edge : 0;
        const right = width - (wide && side === 'right' ? edge : 0);
        // In landscape the keyboard leaves no room for a large clock.
        this._restyle(part > 0.5 && (typing || !wide), wide, wide && typing);

        const place = (actor, x, y, w, h) => {
            if (actor.visible)
                actor.allocate(new Clutter.ActorBox({x1: x, y1: y, x2: x + Math.max(0, w), y2: y + Math.max(0, h)}));
        };
        const tall = (actor, w = -1) => actor.visible ? actor.get_preferred_height(w)[1] : 0;

        // Portrait has one column. Landscape has the clock and the cards at the left edge,
        // the prompt in a column at the right one.
        const half = Math.floor((right - left) / 2);
        const column = Math.min(COLUMN, (wide ? half : width) - 2 * MARGIN);
        const first = wide ? left + EDGE : left + Math.floor((right - left - column) / 2);
        const narrow = Math.min(RIGHT_COLUMN, half - MARGIN);
        const centre = wide ? right - EDGE - Math.floor(narrow / 2) : first + Math.floor(column / 2);
        const second = centre - Math.floor(column / 2);
        // The height the sketch centres both landscape columns in.
        const middle = Math.floor((panel + 16 + height - 36) / 2);

        const list = this._notifications;
        const clockHeight = tall(this._clock);
        if (clockHeight)
            this._heights[this.dialog.has_style_class_name('spacewar-compact') ? 'small' : 'big'] = clockHeight;
        // The cards are wider than the prompt in portrait: a card of 400 cuts its text.
        const cardsWidth = wide ? column : width - 2 * MARGIN;
        const cardsHeight = tall(list, cardsWidth);
        const block = clockHeight + (cardsHeight > 0 ? CLOCK_GAP + cardsHeight : 0);
        // Clock and cards grow up to the panel, the rest of the cards scrolls.
        const rest = wide ? Math.max(panel + 8, middle - Math.floor(block / 2))
            : Math.max(panel + 8, Math.round(height * 0.09));
        let raised = Math.max(panel + 4, Math.round(height * 0.075));
        if (wide)
            raised = typing ? panel + 8 : rest;
        const clockY = lerp(rest, raised, part);
        // The way up is a translation, not a new place on every frame.
        this._offset = raised - rest;
        place(this._clock, first, rest, column, clockHeight);
        this._clock.translation_y = Math.round(this._offset * part);

        const hintHeight = tall(this._hint);
        const hintY = height - hintHeight - Math.round(height * 0.053);
        place(this._hint, second, hintY, column, hintHeight);
        if (this._preview) {
            const shown = tall(this._preview);
            place(this._preview, centre - Math.floor(narrow / 2), middle - Math.floor(shown / 2), narrow, shown);
        }

        // Notifications give way to the keyboard and, in portrait, to the prompt.
        const listY = wide ? clockY + clockHeight + CLOCK_GAP : Math.round(height * 0.467);
        const listRoom = (wide ? height - 16 : hintY - 16) - listY;
        list.opacity = wide && !typing ? 255 : Math.round(255 * lockFrame(part).cards.alpha);
        place(list, wide ? first : MARGIN, listY, cardsWidth, Math.min(cardsHeight, listRoom));

        const prompt = this._prompt.visible ? this._prompt.get_preferred_height(column)[1] : 0;
        let promptY = wide
            ? panel + Math.max(0, Math.floor((bottom - panel - prompt) / 2))
            : Math.round(height * 0.275);
        // The field and the messages stay above the keyboard.
        promptY = Math.max(wide ? panel : clockY + clockHeight, Math.min(promptY, bottom - prompt));
        // At rest the height of the stack is the length of a swipe, as in GNOME.
        place(this._stack, second, promptY, column, part > 0 ? bottom - promptY : clockHeight);

        const [, , cornerWidth, cornerHeight] = this._corner.get_preferred_size();
        place(this._corner, right - cornerWidth - 8, bottom - cornerHeight - 8, cornerWidth, cornerHeight);
    }

    // GNOME makes its prompt anew each time, so it is decorated each time.
    _decorate(auth) {
        const row = auth?._mainBox;
        const well = auth?._defaultButtonWell;
        const user = auth?._userWell;
        if (!row || !well || !user || !auth.cancelButton || auth === this._auth)
            return;
        this._strip();
        this._auth = auth;
        const undo = this._authUndo = [];
        const change = (apply, revert) => {
            undo.push(revert);
            apply();
        };
        const destroyed = auth.connect('destroy', () => {
            this._auth = this._authUndo = null;
        });
        undo.push(() => auth.disconnect(destroyed));
        // Only listened to: GNOME checks the password as before.
        const verifier = auth._userVerifier;
        if (verifier) {
            const failed = verifier.connect('verification-failed', () => this._guard(() => this._shake(row)));
            undo.push(() => verifier.disconnect(failed));
        }
        undo.push(() => {
            this._shaking?.stop();
            this._cancel = null;
            for (const actor of [user, row]) {
                actor.set({translation_x: 0, translation_y: 0, scale_x: 1, scale_y: 1, opacity: 255});
                actor.set_pivot_point(0, 0);
            }
            if (auth._message)
                auth._message.translation_y = 0;
        });
        user.set_pivot_point(0.5, 0.5);

        change(() => row.add_style_class_name('spacewar-capsule'), () => row.remove_style_class_name('spacewar-capsule'));
        // The hidden cancel button only kept the room for the spinner on the other side.
        const {cancelButton: back} = auth;
        const {visible} = back;
        change(() => back.hide(), () => (back.visible = visible));
        const bind = well.get_constraints()[0];
        if (bind)
            change(() => well.remove_constraint(bind), () => well.add_constraint(bind));

        const go = new St.Button({
            style_class: 'spacewar-go', accessible_name: this._ru ? 'Разблокировать' : 'Unlock',
            can_focus: false, x_align: CENTER, y_align: CENTER,
            child: new St.Icon({gicon: this._hooks.icon('spacewar-right-symbolic')}),
        });
        go.connect('clicked', () => this._guard(() => {
            if (auth._entry.reactive)
                auth._entry.clutter_text.activate();
        }));
        change(() => well.add_child(go), () => go.destroy());
        // The spinner takes the place of the button while GNOME checks.
        const spinner = auth._spinner;
        if (spinner) {
            const sync = () => (go.opacity = 255 - spinner.opacity);
            const id = spinner.connect('notify::opacity', sync);
            undo.push(() => spinner.disconnect(id));
            sync();
        }

        const cancel = new St.Button({
            style_class: 'spacewar-cancel', label: this._ru ? 'Отмена' : 'Cancel',
            can_focus: false, x_align: CENTER,
        });
        // The same way back as a swipe down.
        cancel.connect('clicked', () => this._guard(() => this.dialog._showClock()));
        change(() => auth.insert_child_above(cancel, row), () => cancel.destroy());
        this._cancel = cancel;

        const childId = user.connect('notify::child', () => this._guard(() => {
            this._initial(user);
            this._side();
        }));
        undo.push(() => user.disconnect(childId));
        undo.push(() => {
            const widget = user.get_child();
            if (widget) {
                this._turn(widget, false);
                widget._avatar?.disconnectObject(this);
                widget._avatar?.update();
            }
        });
        this._initial(user);
        this._side();
        this._move();
    }

    // A user without a picture gets the first letter of the name, as in the sketch.
    _initial(well) {
        const widget = well.get_child();
        const user = widget?._user;
        const avatar = widget?._avatar;
        if (!user || !avatar)
            return;
        // The name may come later: the account is loaded on its own time.
        const letter = () => {
            const file = user.get_icon_file();
            const name = user.get_real_name() || user.get_user_name() || '';
            if (!name || (file && GLib.file_test(file, GLib.FileTest.EXISTS)) || avatar.child instanceof St.Label)
                return;
            avatar.child = new St.Label({
                text: name.charAt(0).toUpperCase(), style_class: 'spacewar-initial',
                x_align: CENTER, y_align: CENTER,
            });
        };
        // The avatar draws its stock icon again when the user or the scale changes.
        avatar.connectObject('notify::child', () => this._guard(letter), this);
        letter();
    }

    _strip() {
        const undo = this._authUndo;
        this._auth = this._authUndo = null;
        for (const revert of (undo ?? []).reverse()) {
            try {
                revert();
            } catch (e) {
                console.warn(`Spacewar Touch: the prompt was not fully restored: ${e.message}`);
            }
        }
    }

    // GNOME already follows show-in-lock-screen and details-in-lock-screen. The sketch
    // adds the time to a notification with details, and the number to one without.
    _cards() {
        const box = this._notifications._notificationBox;
        this._labels = new Set();
        this._counts = new Map();
        this._watched = new Map();
        const later = () => {
            this._cardsId ||= GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
                this._cardsId = 0;
                this._guard(() => this._dressCards());
                return GLib.SOURCE_REMOVE;
            });
        };
        this._later = later;
        this._follow(box, 'child-added', later);
        this._undo.push(() => {
            this._labels.forEach(label => label.destroy());
            this._labels.clear();
            for (const [label, {source, ids}] of this._counts) {
                ids.forEach(id => label.disconnect(id));
                label.visible = source.unseenCount > 1;
            }
            this._counts.clear();
            for (const [card, id] of this._watched)
                card.disconnect(id);
            this._watched.clear();
        });
        this._dressCards();
    }

    _dressCards() {
        for (const [source, {sourceBox: card, detailed, countLabel}] of this._notifications._sources) {
            if (!card)
                continue;
            // GNOME fills a card anew when its notifications change.
            if (!this._watched.has(card)) {
                this._watched.set(card, card.connect('child-added', () => this._later()));
                card.connect('destroy', () => this._watched.delete(card));
            }
            if (!detailed) {
                if (countLabel && !this._counts.has(countLabel))
                    this._showCount(source, countLabel);
                continue;
            }
            const latest = source.notifications.filter(n => !n.acknowledged && n.datetime).at(-1);
            if (!latest || card.get_children().some(c => this._labels.has(c)))
                continue;
            const time = new St.Label({
                text: latest.datetime.to_local().format('%H:%M'), style_class: 'spacewar-card-time',
                x_expand: true, x_align: Clutter.ActorAlign.END, y_align: START,
            });
            this._labels.add(time);
            time.connect('destroy', () => this._labels.delete(time));
            card.add_child(time);
        }
    }

    // GNOME hides the number of a single notification. Without details the card says the
    // application and the number.
    _showCount(source, label) {
        const keep = () => (label.visible = true);
        const ids = [label.connect('notify::visible', keep),
            label.connect('destroy', () => this._counts.delete(label))];
        this._counts.set(label, {source, ids});
        keep();
    }

    // Lock screen details of an application, as for its notifications.
    _detailed(app) {
        if (!app)
            return false;
        const policy = new MessageTray.NotificationApplicationPolicy(app.get_id().replace(/\.desktop$/, ''));
        try {
            return policy.showInLockScreen && policy.detailsInLockScreen;
        } finally {
            policy.destroy();
        }
    }

    // A card with play and pause, only while a player runs. The players are the ones the
    // window of the clock already knows.
    _player() {
        const media = Main.panel.statusArea.dateMenu?._messageList?._messageView?._mediaSource;
        if (!media)
            return;
        const box = this._notifications._notificationBox;
        const card = new St.BoxLayout({style_class: 'unlock-dialog-notification-source spacewar-player', x_expand: true});
        card.add_child(new St.Icon({icon_name: 'audio-x-generic-symbolic', style_class: 'unlock-dialog-notification-icon'}));
        const text = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL, x_expand: true, y_align: CENTER});
        const title = new St.Label({style_class: 'unlock-dialog-notification-label'});
        const state = new St.Label({style_class: 'unlock-dialog-notification-count-text'});
        text.add_child(title);
        text.add_child(state);
        card.add_child(text);
        const button = new St.Button({style_class: 'spacewar-play', y_align: CENTER, child: new St.Icon()});
        card.add_child(button);

        let player = null;
        let changed = 0;
        const show = () => {
            const playing = player?.status === 'Playing';
            card.visible = !!player;
            if (player) {
                title.text = player.app?.get_name() ?? player.source.title ?? '';
                const known = this._detailed(player.app) && player.trackTitle;
                state.text = known || (playing
                    ? this._ru ? 'Музыка играет' : 'Playing'
                    : this._ru ? 'Музыка на паузе' : 'Paused');
                button.child.icon_name = playing ? 'media-playback-pause-symbolic' : 'media-playback-start-symbolic';
                button.accessible_name = playing
                    ? this._ru ? 'Пауза' : 'Pause'
                    : this._ru ? 'Продолжить' : 'Play';
            }
            // The list is last among the cards, and the box is hidden while it is empty.
            if (box.get_last_child() !== card)
                box.set_child_above_sibling(card, null);
            this._notifications._updateVisibility();
        };
        const pick = () => {
            if (changed)
                player?.disconnect(changed);
            player = media.players.find(p => p.canPlay) ?? null;
            changed = player ? player.connect('changed', () => this._guard(show)) : 0;
            show();
        };
        button.connect('clicked', () => this._guard(() => player?.playPause()));
        this._change(() => box.add_child(card), () => {
            card.destroy();
            this._notifications._updateVisibility();
        });
        // Also when the dialog is destroyed: the player outlives it.
        this._leave = () => {
            if (changed)
                player?.disconnect(changed);
            changed = 0;
            player = null;
        };
        this._listen(media, 'player-added', pick);
        this._listen(media, 'player-removed', pick);
        pick();
    }

    // alive: the dialog still exists and has to become stock again. It may be only partly
    // changed.
    destroy(alive = true) {
        for (const id of [this._idle, this._restyleId, this._cardsId]) {
            if (id)
                GLib.source_remove(id);
        }
        this._idle = this._restyleId = this._cardsId = 0;
        this._shaking?.stop();
        this._presses?.destroy();
        this._presses = null;
        for (const [object, id] of this._outside)
            object.disconnect(id);
        this._outside = [];
        this._leave?.();
        this._leave = null;
        const undo = this._undo.reverse();
        this._undo = [];
        if (!alive) {
            this._motion?.destroy();
            return;
        }
        if (this._destroyId)
            this.dialog.disconnect(this._destroyId);
        this._destroyId = 0;
        for (const revert of undo) {
            try {
                revert();
            } catch (e) {
                console.warn(`Spacewar Touch: the lock screen was not fully restored: ${e.message}`);
            }
        }
        this._mark('spacewar-compact', false);
        this._mark('spacewar-wide', false);
        this._mark('spacewar-side', false);
        this._motion?.destroy();
    }
}

// SPDX-License-Identifier: MIT
// The approved look of GNOME's on-screen keyboard. The keys are Shell's own Key actors
// from its own _addRowKeys(), so typing, long presses and deleting stay stock. Only the
// rows, their sizes and the keys around them are ours. Everything goes back on destroy().
// The lock screen has no modifiers, arrows, side blocks or emoji. A fault of ours is
// reported to hooks.fail(), which gives the stock keyboard back.
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {HIDE, OWN_LAYOUTS, PAD, ROW, keyRows} from './logic.js';

const {CENTER, END, FILL, START} = Clutter.ActorAlign;
const Purpose = Clutter.InputContentPurpose;
// Shell has special layouts for these fields, they keep them.
const STOCK_FIELDS = [Purpose.DIGITS, Purpose.NUMBER, Purpose.PHONE, Purpose.EMAIL, Purpose.URL];
const ICONS = {
    'osk-shift-symbolic': 'shift', 'osk-caps-lock-symbolic': 'shift', 'osk-delete-symbolic': 'backspace',
    'osk-enter-symbolic': 'enter', 'osk-layout-symbolic': 'globe', 'osk-emoji-picker-symbolic': 'emoji',
    'osk-hide-symbolic': 'hide',
};
const HEIGHT = {portrait: 0.34, landscape: 0.42};

// Places children by their 'cell': row, start and width in units of the row. Rows have
// own heights and gaps. GNOME's grid has equal rows and whole columns only.
const Rows = GObject.registerClass(class SpacewarRows extends Clutter.LayoutManager {
    _init(rows, units, gap, fail) {
        super._init();
        this.fail = fail;
        this.rows = rows;
        this.units = units;
        this.gap = gap;
    }

    vfunc_get_preferred_width() {
        return [0, 0];
    }

    vfunc_get_preferred_height() {
        return [0, 0];
    }

    // A throw here would not reach anybody and would leave keys without a place.
    vfunc_allocate(container, box) {
        try {
            this.place(container, box);
        } catch (e) {
            this.fail(e);
        }
    }

    place(container, box) {
        const [width, height] = [box.x2 - box.x1, box.y2 - box.y1];
        const total = this.rows.reduce((sum, row) => sum + row.weight, 0);
        const free = height + this.gap;
        for (const child of container.get_children()) {
            const {cell} = child;
            if (!cell || !child.visible)
                continue;
            const {gap, weight} = this.rows[cell.row];
            const above = this.rows.slice(0, cell.row).reduce((sum, row) => sum + row.weight, 0);
            const at = (part, whole, size) => Math.round(part / whole * size);
            const place = new Clutter.ActorBox({
                x1: box.x1 + at(cell.x, this.units, width + gap),
                x2: box.x1 + at(cell.x + cell.width, this.units, width + gap) - gap,
                y1: box.y1 + at(above, total, free),
                y2: box.y1 + at(above + weight, total, free) - this.gap,
            });
            child.allocate(place);
        }
    }
});

export class Keys {
    // hooks: icon(name), press(keysym), modifier(name, on), latched(name), clear(),
    // screen() with the camera side, locked(), fail(error)
    constructor(actor, hooks) {
        this._actor = actor;
        this._hooks = hooks;
        this._aspect = actor._aspectContainer;
        this._stock = {};
        for (const [owner, names] of [[actor, ['_addRowKeys', '_updateLayout', '_updateKeys', '_relayout', '_setActiveLevel', 'close']],
            [this._aspect, ['setRatio']]]) {
            for (const name of names) {
                if (typeof owner?.[name] !== 'function')
                    throw new Error(`Keyboard.${name} not found`);
                this._stock[name] = owner[name];
            }
        }
        if (!actor._suggestions)
            throw new Error('Keyboard._suggestions not found');

        this.modifiers = [];
        this._page = 'keys';
        this._expanded = false;
        this._landscape = null;
        try {
            this._build();
            this._override = {
                _addRowKeys: (...args) => {
                    if (!this._error)
                        this._guard(() => this._addRowKeys(...args));
                },
                _updateLayout: (...args) => {
                    this._guard(() => this._updateLayout(...args));
                    // The stock part of the layout is complete by now.
                    if (this._error && this._ready)
                        this._hooks.fail(this._error);
                },
                _relayout: () => this.relayout(),
            };
            Object.assign(actor, this._override);
            this._ratio = (...ratio) => this._stock.setRatio.call(this._aspect, ...this._plan ? [100, 1] : ratio);
            this._aspect.setRatio = this._ratio;
            // Shell connected its own _relayout to this signal, it runs first.
            Main.layoutManager.connectObject('monitors-changed', () => this.relayout(), this._body);
            this.relayout();
            if (this._error)
                throw this._error;
        } catch (e) {
            this.destroy();
            throw e;
        }
        this._ready = true;
    }

    // Runs our code. After a fault the keyboard has to be stock again, so it is reported:
    // by the constructor's throw while it runs, to hooks.fail() later.
    _guard(run) {
        try {
            run();
        } catch (e) {
            const first = !this._error;
            this._error ??= e;
            // _updateLayout reports by itself, when Shell's own part has run.
            if (first && this._ready && !this._updating)
                this._hooks.fail(e);
        }
    }

    get shifted() {
        const {_currentPage: page, _layers: layers} = this._actor;
        return !!page && page === layers?.shift;
    }

    _build() {
        const actor = this._actor;
        actor.add_style_class_name('spacewar-keyboard');
        // Its keys expand, but the free height belongs to the letters.
        this._bar = new St.BoxLayout({style_class: 'spacewar-keyboard-bar', x_expand: true, y_expand: false});
        actor.insert_child_at_index(this._bar, 0);
        // The letters between two blocks. The blocks are shown only in landscape.
        this._body = new St.BoxLayout({style_class: 'spacewar-keyboard-body', x_expand: true, y_expand: true});
        const index = actor.get_children().indexOf(this._aspect);
        actor.insert_child_at_index(this._body, index);
        actor.remove_child(this._aspect);
        [this._left, this._right] = [0, 1].map(() => new St.Widget({
            layout_manager: new Rows([64, 64, 64, 64].map(weight => ({weight, gap: 6})), 2, 6), y_expand: true, visible: false,
        }));
        for (const child of [this._left, this._aspect, this._right])
            this._body.add_child(child);
        // Suggestions of input methods fit into the free middle of the first row.
        this._suggestions = actor._suggestions;
        actor.remove_child(this._suggestions);
        this._middle = new St.Bin({x_expand: true, child: this._suggestions});
        this._bar.add_child(this._middle);
    }

    // Size and side of the keyboard. In landscape it stays clear of the camera strip.
    // St sets the margins to those of the theme on every style change, so none are used.
    relayout() {
        this._guard(() => this._resize());
    }

    _resize() {
        const monitor = Main.layoutManager.keyboardMonitor;
        if (!monitor)
            return;
        const landscape = monitor.width > monitor.height;
        const {side, edge = 0} = this._hooks.screen() ?? {};
        const strip = landscape && ['left', 'right'].includes(side) ? edge : 0;
        this._actor.set({
            width: monitor.width - strip, x_align: START, translation_x: side === 'left' ? strip : 0,
            height: Math.round(monitor.height * HEIGHT[landscape ? 'landscape' : 'portrait']),
        });
        for (const block of [this._left, this._right])
            block.width = Math.round((monitor.width - strip) * 0.108);
        if (landscape === this._landscape)
            return;
        this._landscape = landscape;
        this._mark(this._actor, 'spacewar-landscape', landscape);
        this._actor._updateKeys();
        this._renewEmoji();
    }

    // Shell keeps the drawn emoji page although its number of columns has changed.
    _renewEmoji() {
        const pager = this._actor._emojiSelection?._emojiPager;
        if (!pager)
            return;
        pager._curPage = null;
        if (pager.mapped)
            pager.setCurrentPage(0);
    }

    // The first view again, for the next time the keyboard opens.
    reset() {
        if (this._page === 'keys' && !this._expanded)
            return;
        this._page = 'keys';
        this._expanded = false;
        this._guard(() => this._fill());
    }

    // The keys of the lock screen or of the session, after one became the other.
    refresh() {
        if (this._locked === this._hooks.locked())
            return;
        this._page = 'keys';
        this._expanded = false;
        this._guard(() => {
            this._actor._setEmojiActive?.(false);
            this._actor._updateKeys();
        });
    }

    _mark(actor, name, on) {
        if (on)
            actor.add_style_class_name(name);
        else
            actor.remove_style_class_name(name);
    }

    _updateLayout(group, purpose) {
        this._locked = this._hooks.locked();
        const own = OWN_LAYOUTS.includes(group) && !STOCK_FIELDS.includes(purpose);
        const terminal = purpose === Purpose.TERMINAL;
        this._plan = own ? {group, terminal, landscape: this._landscape, lock: this._locked} : null;
        // GNOME 48 lacks ru-extended.json and otherwise falls back to US in a terminal.
        const field = terminal && (own || /^ru(?:\+|$)/.test(group)) ? Purpose.NORMAL : purpose;
        this._updating = true;
        try {
            this._stock._updateLayout.call(this._actor, group, field);
        } finally {
            this._updating = false;
        }
        if (this._error)
            return;
        this._hooks.clear();
        this._fill();
    }

    // Shell calls this for each row of its model. Our pages are complete after the first
    // row, the others are left out.
    _addRowKeys(keys, layout, visible) {
        const emojiVisible = visible && !this._locked;
        const add = row => this._stock._addRowKeys.call(this._actor, row, layout, emojiVisible);
        const shift = layout.mode === 'latched';
        if (!this._plan || (layout.mode !== 'default' && !shift)) {
            const known = layout.get_n_children();
            const shown = keys.filter(key => key.action !== 'emoji' || emojiVisible);
            add(keys);
            layout.get_children().slice(known).forEach((key, i) => this._dress(key, shown[i]));
            return;
        }
        if (layout.spacewarRows) {
            layout._nRows--;
            return;
        }
        const rows = keyRows(this._plan.group, {...this._plan, shift});
        layout.spacewarRows = rows;
        // The emoji page takes its number of columns and rows from here.
        layout.getRatio = () => this._landscape ? [20, 4] : [10, 5];
        layout.add_style_class_name('spacewar-page');
        layout.layout_manager = new Rows(rows, ROW, this._landscape ? 6 : 8, e => this._later(e));
        rows.forEach((row, index) => {
            let x = 0;
            layout.appendKey = (key, width, _height, offset = 0) => {
                key.cell = {row: index, x: x + offset, width};
                x += offset + width;
                layout.add_child(key);
            };
            const known = layout.get_n_children();
            const shown = row.keys.filter(key => key.action !== 'emoji' || emojiVisible);
            add(row.keys.map(key => ({...key, strings: key.strings && [...key.strings]})));
            layout.get_children().slice(known).forEach((key, i) => this._dress(key, shown[i]));
        });
    }

    _dress(key, {iconName, hint, kind, action, keyval}) {
        const button = key.keyButton;
        const stock = keyval === '0xff0d' ? 'on' : action || keyval ? 'service' : 'letter';
        button.add_style_class_name(`spacewar-${kind ?? stock}`);
        if (ICONS[iconName]) {
            key._icon.gicon = this._hooks.icon(`spacewar-${ICONS[iconName]}-symbolic`);
            // Shell sets its own shift icon whenever the page changes.
            Object.defineProperty(key, 'iconName', {configurable: true, get: () => iconName, set() {}});
        }
        if (hint) {
            const face = new St.Widget({layout_manager: new Clutter.BinLayout(), x_expand: true, y_expand: true});
            face.add_child(new St.Label({text: button.label, x_expand: true, y_expand: true, x_align: CENTER, y_align: CENTER}));
            face.add_child(new St.Label({text: hint, style_class: 'spacewar-hint', x_expand: true, y_expand: true, x_align: END, y_align: START}));
            button.child = face;
        }
        const popup = key._ensureExtendedKeysPopup;
        key._ensureExtendedKeysPopup = () => {
            popup.call(key);
            key._boxPointer?.add_style_class_name('spacewar-subkeys');
        };
        if (this._locked)
            this._holdSubkeys(key);
    }

    // Under the grab of the lock screen Shell does not stop the finger's release after a
    // long press: it would type the letter and close the variants at once. The variants
    // stay until one of them or another key is pressed.
    _holdSubkeys(key) {
        const {_press: press, _release: release} = key;
        let held = false;
        key.connect('long-press', () => (held = true));
        key.connect('destroy', () => {
            if (this._pressed === key)
                this._pressed = null;
        });
        key._press = (button, ...rest) => {
            if (button === key.keyButton) {
                this._pressed?._hideSubkeys();
                this._pressed = key;
                held = false;
            }
            press.call(key, button, ...rest);
        };
        key._release = (button, ...rest) => {
            if (button === key.keyButton && held && key._boxPointer?.visible) {
                held = false;
                key._pressed = false;
            } else {
                release.call(key, button, ...rest);
            }
        };
    }

    // The keys around the letters for the current field, side and page.
    _fill() {
        for (const box of [this._bar, this._left, this._right]) {
            for (const child of box.get_children())
                if (child !== this._middle)
                    child.destroy();
        }
        this.modifiers = [];
        const side = !!this._plan && this._landscape && !this._locked;
        this._left.visible = this._right.visible = side;
        this._bar.visible = !this._landscape;
        const page = this._page === 'function' ? 'Function' : '';
        // The bar of the lock screen holds only the key that hides the keyboard.
        if (side) {
            for (const [block, keys] of [[this._left, PAD[`left${page}`]], [this._right, PAD[`right${page}`]]]) {
                keys.forEach((key, i) => {
                    const button = this._button(key);
                    button.cell = {row: i >> 1, x: i % 2, width: 1};
                    block.add_child(button);
                });
            }
        } else if (!this._landscape) {
            const first = this._locked || !this._plan?.terminal && !this._expanded;
            this._bar.layout_manager.homogeneous = !first;
            this._middle.visible = first;
            if (first) {
                const chip = key => {
                    const button = this._button(key);
                    button.add_style_class_name('spacewar-chip');
                    button.x_expand = false;
                    return button;
                };
                if (!this._locked)
                    this._bar.insert_child_at_index(chip(['Ctrl, Esc, стрелки', 'expand']), 0);
                this._bar.add_child(chip(HIDE));
            } else {
                // The bottom row of a terminal has its own key to hide the keyboard.
                const keys = page ? PAD.function : [...PAD.keys, ...this._plan?.terminal ? [] : [HIDE]];
                for (const key of keys)
                    this._bar.add_child(this._button(key));
            }
        }
    }

    _button([label, name, icon]) {
        const [kind, value] = name.split(':');
        const button = new St.Button({
            style_class: 'keyboard-key spacewar-service', accessible_name: name === 'expand' ? label : value ?? name,
            can_focus: false, reactive: true, track_hover: true,
            toggle_mode: kind === 'mod', checked: kind === 'mod' && this._hooks.latched(value),
            x_expand: true, y_expand: true,
        });
        if (icon)
            button.child = new St.Icon({gicon: this._hooks.icon(`spacewar-${icon}-symbolic`)});
        else
            button.label = label;
        if (kind === 'mod')
            this.modifiers.push(button);
        button.connect('clicked', () => this._guard(() => {
            if (kind === 'mod') {
                this._hooks.modifier(value, button.checked);
            } else if (kind === 'page') {
                this._page = value;
                this._fill();
            } else if (name === 'expand') {
                this._expanded = true;
                this._fill();
            } else if (name === 'hide') {
                this._actor.close(true);
            } else {
                this._hooks.press(name);
            }
        }));
        return button;
    }

    // Actors must not be destroyed while they are being allocated.
    _later(error) {
        this._error ??= error;
        this._idle ||= GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
            this._idle = 0;
            this._hooks.fail(this._error);
            return GLib.SOURCE_REMOVE;
        });
    }

    // alive: the keyboard still exists and has to become stock again. It may be only
    // partly built.
    destroy(alive = true) {
        if (this._idle)
            GLib.source_remove(this._idle);
        this._idle = 0;
        if (!alive)
            return;
        const actor = this._actor;
        for (const [name, wrapper] of Object.entries(this._override ?? {})) {
            if (actor[name] === wrapper)
                delete actor[name];
        }
        if (this._ratio && this._aspect.setRatio === this._ratio)
            delete this._aspect.setRatio;
        if (this._middle)
            this._middle.child = null;
        if (this._suggestions && !this._suggestions.get_parent())
            actor.insert_child_at_index(this._suggestions, 0);
        if (this._aspect.get_parent() !== actor) {
            this._aspect.get_parent()?.remove_child(this._aspect);
            actor.insert_child_at_index(this._aspect, 1);
        }
        this._bar?.destroy();
        this._body?.destroy();
        for (const name of ['spacewar-keyboard', 'spacewar-landscape'])
            actor.remove_style_class_name(name);
        actor.set({x_align: FILL, translation_x: 0});
        actor._updateKeys();
        actor._relayout();
        this._renewEmoji();
    }
}

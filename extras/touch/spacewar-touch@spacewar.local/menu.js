// SPDX-License-Identifier: MIT
// The quick settings menu of the approved sketch. Shell keeps its own toggles, sliders
// and submenus: they are reordered, restyled and, where the sketch has another control,
// driven from it. GNOME sets icons, labels and visibility of its toggles again on every
// change, so they are not patched: the menu shows its own icons and labels beside the
// hidden ones. destroy() gives the stock menu back.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Pango from 'gi://Pango';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as SystemActions from 'resource:///org/gnome/shell/misc/systemActions.js';
import {menuGap, menuText, wifiLevel} from './logic.js';

// Columns of the stock grid. The landscape grid has six: three tiles or two sliders.
const STOCK_COLUMNS = 2;
const WIDE_COLUMNS = 6;
// From the edge of the screen or of the camera strip.
const MARGIN = 12;
const {START, END, CENTER, FILL} = Clutter.ActorAlign;

function mark(actor, name, on) {
    if (on)
        actor.add_style_class_name(name);
    else
        actor.remove_style_class_name(name);
}

// Clutter shows a hidden actor when it gets a new parent.
function adopt(parent, actor, index) {
    const {visible} = actor;
    actor.get_parent()?.remove_child(actor);
    parent.insert_child_at_index(actor, Math.min(index, parent.get_n_children()));
    actor.visible = visible;
}

// Height of the panel at the top of the screen. A panel on its side takes none, but the
// menus and the lock screen keep the place they had below the landscape panel.
export function barHeight() {
    return Main.panel.has_style_class_name('spacewar-side') ? 44 : Main.panel.height;
}

// The window hangs at one distance below the panel, whatever the height of its button.
export function fitPointer(menu, button, landscape) {
    const monitor = Main.layoutManager.primaryMonitor;
    const [, y] = button.get_transformed_position();
    const [, height] = button.get_transformed_size();
    if (!monitor || !height)
        return false;
    const side = Main.panel.has_style_class_name('spacewar-side');
    const {gap, rise} = menuGap(landscape, barHeight(), side ? barHeight() : y - monitor.y + height, MARGIN);
    menu._boxPointer.style = `-boxpointer-gap: ${gap}px; -arrow-rise: ${rise}px;`;
    return true;
}

// The stock scroll views do not follow a finger, and a button under it takes the finger for
// itself. This one reads the events on their way to the button. Only a drag that is more
// up or down than sideways scrolls, so a tap and a slider work as before.
export function follow(actor, scroll) {
    let from = null, last = 0, dragging = false;
    return actor.connect('captured-event', (_actor, event) => {
        const type = event.type();
        if (type === Clutter.EventType.TOUCH_BEGIN) {
            from = event.get_coords();
            last = from[1];
            dragging = false;
        } else if (type === Clutter.EventType.TOUCH_UPDATE && from) {
            const [x, y] = event.get_coords();
            if (!dragging) {
                const [dx, dy] = [Math.abs(x - from[0]), Math.abs(y - from[1])];
                if (dy < 10 || dy < dx)
                    return Clutter.EVENT_PROPAGATE;
                dragging = true;
                // A button that was scrolled by is not clicked.
                for (let a = global.stage.get_event_actor(event); a && a !== actor; a = a.get_parent())
                    a.fake_release?.();
            }
            scroll.vadjustment.value -= y - last;
            last = y;
        } else if (type === Clutter.EventType.TOUCH_END || type === Clutter.EventType.TOUCH_CANCEL) {
            from = null;
        }
        return Clutter.EVENT_PROPAGATE;
    });
}

export class Menu {
    constructor(quickSettings, icon) {
        this._quick = quickSettings;
        this._menu = quickSettings.menu;
        this._grid = this._menu._grid;
        this._overlay = this._menu._overlay;
        this._icon = icon;
        this._t = menuText(GLib.get_language_names()[0] ?? '');
        // Owns the signals: they go away with it.
        this._tracker = new St.Widget();
        // How to give each changed actor back. An actor that dies takes its entries along.
        this._undo = new Map();
        // Grid items in the order of Shell, with the column span they came with.
        this._stock = [];
        this._spans = new Map();
        this._landscape = false;
        this._queued = 0;
        // Second lines of the tiles, refreshed on each opening.
        this._syncers = new Set();
        this._network = () => '';

        this._grid.connectObject('child-added', () => this._queue(), this._tracker);
        this._menu.connectObject('open-state-changed', (_menu, open) => {
            if (!open)
                return;
            this._fit();
            this._syncers.forEach(sync => sync());
        }, this._tracker);
        this._menu.actor.add_style_class_name('spacewar-menu');
        this._buildScroll();
        this._arrange();
    }

    // Called on each panel layout: side of the camera, orientation and size.
    setLayout(landscape) {
        this._landscape = landscape;
        mark(this._menu.actor, 'spacewar-menu-wide', landscape);
        this._arrange();
        this._fit();
    }

    _restore(actor, fn) {
        if (!this._undo.has(actor)) {
            this._undo.set(actor, []);
            actor.connectObject('destroy', () => this._undo.delete(actor), this._tracker);
        }
        this._undo.get(actor).push(fn);
    }

    _queue() {
        if (this._queued)
            return;
        this._queued = global.compositor.get_laters().add(Meta.LaterType.BEFORE_REDRAW, () => {
            this._queued = 0;
            this._arrange();
            return GLib.SOURCE_REMOVE;
        });
    }

    // The menu scrolls when it does not fit. The cards of the submenus lie in a layer
    // over the grid, which has to move and clip with it.
    _buildScroll() {
        const {box} = this._menu;
        const index = box.get_children().indexOf(this._grid);
        const stack = new St.Widget({layout_manager: new Clutter.BinLayout(), x_expand: true});
        const content = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL, x_expand: true});
        content.add_child(stack);
        this._scroll = new St.ScrollView({
            style_class: 'spacewar-menu-scroll', child: content, x_expand: true,
            overlay_scrollbars: true,
            hscrollbar_policy: St.PolicyType.NEVER, vscrollbar_policy: St.PolicyType.EXTERNAL,
        });
        this._follow(this._scroll);

        const constraints = this._overlay.get_constraints();
        const place = {y_align: this._overlay.y_align, x_expand: this._overlay.x_expand,
            y_expand: this._overlay.y_expand};
        const overlayParent = this._overlay.get_parent();
        const overlayIndex = overlayParent.get_children().indexOf(this._overlay);
        this._overlay.clear_constraints();
        overlayParent.remove_child(this._overlay);
        box.remove_child(this._grid);
        this._grid.x_expand = true;
        stack.add_child(this._grid);
        // A bin layout honours the alignment of an expanding child only.
        this._overlay.set({y_align: START, x_expand: true, y_expand: true});
        stack.add_child(this._overlay);
        box.insert_child_at_index(this._scroll, index);
        // Shell dims the whole box behind an open submenu, and the card is inside it now.
        this._menu._setDimmed = () => {};

        this._restoreScroll = () => {
            delete this._menu._setDimmed;
            stack.remove_child(this._grid);
            stack.remove_child(this._overlay);
            box.insert_child_at_index(this._grid, index);
            this._grid.x_expand = false;
            this._overlay.set(place);
            constraints.forEach(c => this._overlay.add_constraint(c));
            overlayParent.insert_child_at_index(this._overlay, overlayIndex);
            this._scroll.destroy();
        };
    }

    // St.ScrollView does not follow a finger by itself. The gesture is watched before the
    // rows and buttons under the finger take the touch.
    _follow(actor) {
        return follow(actor, this._scroll);
    }

    // Distance from the panel and the height the menu may take.
    _fit() {
        const monitor = Main.layoutManager.primaryMonitor;
        if (!fitPointer(this._menu, this._quick, this._landscape))
            return;
        const area = Main.layoutManager.getWorkAreaForMonitor(monitor.index);
        const node = this._menu.box.get_theme_node();
        const frame = [St.Side.TOP, St.Side.BOTTOM]
            .reduce((sum, side) => sum + node.get_padding(side) + node.get_border_width(side), 0);
        const room = area.y + area.height - monitor.y - barHeight() - (this._landscape ? 10 : MARGIN) -
            MARGIN - frame;
        this._scroll.style = `max-height: ${Math.floor(room)}px;`;
    }

    _items() {
        const {_network: network, _bluetooth: bluetooth, _volumeOutput: output, _volumeInput: input} = this._quick;
        const first = indicator => indicator?.quickSettingsItems[0];
        return {
            mobile: network?._modemToggle, wifi: network?._wirelessToggle, bluetooth: first(bluetooth),
            vpn: network?._vpnToggle, rotation: first(this._quick._autoRotate), mode: first(this._quick._powerProfiles),
            tether: network?._btToggle,
            airplane: first(this._quick._rfkill), night: first(this._quick._nightLight),
            dark: first(this._quick._darkMode), system: first(this._quick._system),
            brightness: first(this._quick._brightness), volume: output?._output, microphone: input?._input,
            background: this._quick._backgroundApps?.quickSettingsItems.at(-1),
        };
    }

    // Keeps the order of Shell for items that come later, for example of another extension.
    _track() {
        const children = this._grid.get_children();
        const placeholder = this._grid.layout_manager._overlay;
        const own = [this._round, this._bottom];
        children.forEach((item, i) => {
            if (own.includes(item) || this._spans.has(item))
                return;
            this._spans.set(item, item === placeholder ? 0
                : this._grid.layout_manager.get_child_meta(this._grid, item).column_span);
            const next = children.slice(i + 1).find(c => this._stock.includes(c));
            this._stock.splice(next ? this._stock.indexOf(next) : this._stock.length, 0, item);
            item.connectObject('destroy', () => {
                this._spans.delete(item);
                this._stock = this._stock.filter(c => c !== item);
                this._queue();
            }, this._tracker);
        });
    }

    _put(item, index) {
        if (item.get_parent() !== this._grid)
            adopt(this._grid, item, index);
        else if (this._grid.get_child_at_index(index) !== item)
            this._grid.set_child_at_index(item, index);
    }

    _span(item, columns) {
        this._grid.layout_manager.child_set_property(this._grid, item, 'column-span', columns);
    }

    _arrange() {
        const items = this._items();
        // Shell adds its items asynchronously, all at once.
        if (!items.system?.get_parent() && !this._round)
            return;
        if (!this._round)
            this._build(items);
        this._track();
        const placeholder = this._grid.layout_manager._overlay;
        const stock = this._stock.filter(c => c !== placeholder);
        for (const item of stock)
            this._style(item, items);

        const hidden = [items.airplane, items.night, items.dark, items.system].filter(Boolean);
        for (const item of hidden) {
            if (item.get_parent() === this._grid)
                this._grid.remove_child(item);
        }
        const rest = stock.filter(c => !hidden.includes(c));
        const six = [items.mobile, items.wifi, items.bluetooth, items.vpn, items.rotation, items.mode]
            .filter(c => rest.includes(c));
        const sliders = [items.brightness, items.volume].filter(c => rest.includes(c));
        const wide = c => this._spans.get(c) >= STOCK_COLUMNS;
        const tiles = [...six, ...rest.filter(c => !six.includes(c) && !wide(c))];
        const full = rest.filter(c => wide(c) && !sliders.includes(c) && c !== items.background);
        const order = [...tiles, this._round, ...sliders, ...full, this._bottom,
            ...[items.background].filter(c => rest.includes(c))];

        const columns = this._landscape ? WIDE_COLUMNS : STOCK_COLUMNS;
        this._grid.layout_manager.n_columns = columns;
        order.forEach((item, i) => this._put(item, i));
        const shown = sliders.filter(s => s.visible).length;
        for (const item of order) {
            if (tiles.includes(item))
                this._span(item, this._landscape ? 2 : 1);
            else if (sliders.includes(item))
                this._span(item, this._landscape && shown > 1 ? columns / 2 : columns);
            else
                this._span(item, columns);
        }
    }

    _build(items) {
        this._buildRound(items);
        this._buildBottom(items.system);
        items.brightness?.connectObject('notify::visible', () => this._queue(), this._tracker);
        items.volume?.connectObject('notify::visible', () => this._queue(), this._tracker);
    }

    // The round buttons have the state and the action of the toggles they stand for.
    _buildRound(items) {
        this._round = new St.BoxLayout({style_class: 'spacewar-round-row', x_expand: true, visible: true});
        const add = (name, label) => {
            const button = new St.Button({
                style_class: 'spacewar-round', accessible_name: label,
                can_focus: true, reactive: true, track_hover: true, y_align: CENTER,
                child: new St.Icon({gicon: this._icon(`spacewar-${name}-symbolic`)}),
            });
            if (this._round.get_n_children()) {
                const space = new St.Widget({x_expand: true});
                button.bind_property('visible', space, 'visible', 2 /* SYNC_CREATE */);
                this._round.add_child(space);
            }
            this._round.add_child(button);
            return button;
        };
        const follow = (name, label, toggle, press) => {
            if (!toggle)
                return;
            const button = add(name, label);
            const sync = () => {
                button.visible = toggle.visible;
                button.checked = toggle.checked;
                button.reactive = toggle.reactive;
            };
            toggle.connectObject('notify::visible', sync, 'notify::checked', sync, 'notify::reactive', sync,
                this._tracker);
            sync();
            button.connect('clicked', press);
        };
        follow('airplane', this._t.airplane, items.airplane, () => items.airplane.emit('clicked', 1));
        const notifications = new Gio.Settings({schema_id: 'org.gnome.desktop.notifications'});
        const dnd = add('dnd', this._t.dnd);
        const sync = () => (dnd.checked = !notifications.get_boolean('show-banners'));
        notifications.connectObject('changed::show-banners', sync, this._tracker);
        sync();
        dnd.connect('clicked', () => notifications.set_boolean('show-banners', dnd.checked));
        // A toggle-mode button changes itself on a real press only.
        follow('night-light', this._t.night, items.night, () => (items.night.checked = !items.night.checked));
        follow('dark-style', this._t.dark, items.dark, () => items.dark.emit('clicked', 1));
        const shot = this._systemChild(items.system, 'ScreenshotItem');
        if (shot) {
            const button = add('screenshot', this._t.screenshot);
            shot.bind_property('visible', button, 'visible', 2 /* SYNC_CREATE */);
            button.connect('clicked', () => shot.emit('clicked', 1));
        }
    }

    _systemChild(system, type) {
        return system.child.get_children().find(c => c.constructor.name === type);
    }

    // Settings and power, with the actions and the menu of the stock system item.
    _buildBottom(system) {
        this._bottom = new St.BoxLayout({style_class: 'spacewar-bottom-row', x_expand: true, visible: true});
        const add = (label, item) => {
            const button = new St.Button({
                style_class: 'spacewar-wide-button', label, accessible_name: label,
                can_focus: true, reactive: true, track_hover: true, x_expand: true,
            });
            this._bottom.add_child(button);
            item.bind_property('visible', button, 'visible', 2 /* SYNC_CREATE */);
            return button;
        };
        const settings = this._systemChild(system, 'SettingsItem');
        if (settings)
            add(this._t.settings, settings).connect('clicked', () => settings.emit('clicked', 1));
        const shutdown = this._systemChild(system, 'ShutdownItem');
        if (!shutdown)
            return;
        add(this._t.powerOff, shutdown).connect('clicked', () => {
            SystemActions.getDefault().forceUpdate();
            shutdown.menu.open();
        });
        // Its menu opens below the row. The grid leaves room below a row with an open menu.
        this._bottom.menu = shutdown.menu;
        const [constraint] = shutdown.menu.actor.get_constraints();
        constraint.source = this._bottom;
        this._bottom.connect('notify::height', () => (constraint.offset = this._bottom.height));
        // Only when the system item is back in the grid: it has no height outside it.
        this._restoreMenu = () => {
            constraint.source = shutdown;
            constraint.offset = shutdown.height;
        };
    }

    // Looks of one stock item, once.
    _style(item, items) {
        if (this._undo.has(item))
            return;
        const addClass = (actor, name) => {
            actor.add_style_class_name(name);
            this._restore(item, () => actor.remove_style_class_name(name));
        };
        if (item === items.background)
            return;
        if (item.slider) {
            this._styleSlider(item, items, addClass);
        } else if (item.has_style_class_name('quick-toggle') || item.has_style_class_name('quick-toggle-has-menu')) {
            addClass(item, 'spacewar-tile');
            this._styleTile(item, items);
        }
        if (item.menu)
            this._styleCard(item, items);
        if (!this._undo.has(item))
            this._restore(item, () => {});
    }

    _styleTile(toggle, items) {
        const split = toggle.has_style_class_name('quick-toggle-has-menu');
        const contents = split ? toggle._box.get_first_child() : toggle;
        if (split)
            this._overlayArrow(toggle, contents);

        const file = {mobile: 'signal', wifi: 'wifi', bluetooth: 'bluetooth', vpn: 'vpn', rotation: 'rotation',
            mode: 'power-mode', tether: 'hotspot'};
        const key = Object.keys(file).find(k => items[k] === toggle);
        if (!key)
            return;
        const row = contents._box;
        const [stockIcon, stockText] = [contents._icon, contents._title.get_parent()];
        const icon = new St.Icon({
            style_class: 'quick-toggle-icon', gicon: this._icon(`spacewar-${file[key]}-symbolic`),
        });
        const label = style => {
            const l = new St.Label({style_class: style, x_align: START});
            l.clutter_text.ellipsize = Pango.EllipsizeMode.END;
            return l;
        };
        const text = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL, x_expand: true, y_align: CENTER,
        });
        const title = label('quick-toggle-title');
        const subtitle = label('quick-toggle-subtitle');
        text.add_child(title);
        text.add_child(subtitle);
        stockIcon.hide();
        stockText.hide();
        row.add_child(icon);
        row.add_child(text);
        const actor = contents.label_actor;
        contents.label_actor = title;
        if (key === 'rotation') {
            // The sketch lights the circle while the rotation is locked.
            contents.add_style_class_name('spacewar-invert');
        }
        const sync = () => {
            title.text = this._t[key] ?? toggle.title ?? '';
            const value = this._subtitle(key, toggle);
            subtitle.text = value ?? '';
            subtitle.visible = !!value;
        };
        for (const property of ['title', 'subtitle', 'checked', 'icon-name'])
            toggle.connectObject(`notify::${property}`, sync, this._tracker);
        this._syncers.add(sync);
        sync();
        this._restore(toggle, () => {
            this._syncers.delete(sync);
            contents.label_actor = actor;
            contents.remove_style_class_name('spacewar-invert');
            icon.destroy();
            text.destroy();
            stockIcon.show();
            stockText.show();
        });
    }

    // The arrow lies over the tile, so that the title may run up to its picture.
    _overlayArrow(toggle, contents) {
        const box = toggle._box;
        const arrow = toggle._menuButton;
        const places = [contents, arrow].map(actor => [actor, box.get_children().indexOf(actor),
            {x_align: actor.x_align, x_expand: actor.x_expand}]);
        const picture = arrow.child.icon_name;
        const stack = new St.Widget({layout_manager: new Clutter.BinLayout(), x_expand: true});
        toggle.set_child(stack);
        adopt(stack, contents, 0);
        adopt(stack, arrow, 1);
        contents.set({x_align: FILL, x_expand: true});
        arrow.set({x_align: END, x_expand: true});
        arrow.child.gicon = this._icon('spacewar-chevron-right-symbolic');
        this._restore(toggle, () => {
            places.forEach(([actor, index, place]) => {
                actor.set(place);
                adopt(box, actor, index);
            });
            toggle.set_child(box);
            stack.destroy();
            arrow.child.icon_name = picture;
        });
    }

    // The second line of the six tiles of the sketch.
    _subtitle(key, toggle) {
        const t = this._t;
        const {checked, subtitle} = toggle;
        switch (key) {
        case 'mobile': {
            if (!checked)
                return t.offFeminine;
            const network = this._network();
            return [subtitle, network].filter(Boolean).join(', ') || t.on;
        }
        case 'wifi':
        case 'bluetooth':
        case 'vpn':
            return checked ? subtitle || t.on : t.off;
        case 'rotation':
            return checked ? t.auto : t.locked;
        case 'mode': {
            const profile = /^power-profile-(.+)-symbolic$/.exec(toggle.icon_name ?? '')?.[1];
            return t.profiles[profile] ?? subtitle;
        }
        default:
            return subtitle;
        }
    }

    // LTE, 5G and so on, as the panel shows it.
    setNetwork(network) {
        this._network = network;
        this._syncers.forEach(sync => sync());
    }

    // A card with a title above the slider instead of the icons beside it.
    _styleSlider(item, items, addClass) {
        addClass(item, 'spacewar-slider');
        const titles = new Map([[items.brightness, this._t.brightness], [items.volume, this._t.volume],
            [items.microphone, this._t.microphone]]);
        if (!titles.has(item))
            return;
        const row = item.child;
        const sides = [item._iconButton, item._menuButton].map(actor => [actor, row.get_children().indexOf(actor)]);
        sides.forEach(([actor]) => row.remove_child(actor));
        const card = new St.Widget({
            style_class: 'spacewar-card', layout_manager: new Clutter.BinLayout(), x_expand: true,
        });
        const title = new St.Label({
            style_class: 'spacewar-card-title', text: titles.get(item),
            x_align: START, y_align: START, x_expand: true, y_expand: true,
        });
        item.child = card;
        card.add_child(title);
        const rowPlace = {y_align: row.y_align, y_expand: row.y_expand};
        row.set({y_align: END, y_expand: true});
        row.add_style_class_name('spacewar-slider-row');
        card.add_child(row);
        item.slider.accessible_name ||= titles.get(item);

        if (item !== items.brightness)
            this._addDevice(item, card);
        this._restore(item, () => {
            card.remove_child(row);
            row.remove_style_class_name('spacewar-slider-row');
            row.set(rowPlace);
            item.child = row;
            sides.forEach(([actor, index]) => row.insert_child_at_index(actor, index));
            card.destroy();
        });
    }

    // The name of the sound device and the arrow to the stock list of devices.
    _addDevice(item, card) {
        const name = new St.Label({y_align: CENTER});
        name.clutter_text.ellipsize = Pango.EllipsizeMode.END;
        const arrow = new St.Icon({gicon: this._icon('spacewar-chevron-right-symbolic')});
        const box = new St.BoxLayout();
        box.add_child(name);
        box.add_child(arrow);
        const button = new St.Button({
            style_class: 'spacewar-device', child: box, can_focus: true,
            x_align: END, y_align: START, x_expand: true, y_expand: true,
        });
        card.add_child(button);
        button.connect('clicked', () => item.menu.open());
        const sync = () => {
            const stream = item.stream;
            const device = stream ? item._control.lookup_device_from_stream(stream) : null;
            name.text = device?.get_description() ?? stream?.get_description() ?? '';
            arrow.visible = button.reactive = item.menuEnabled;
            button.accessible_name = name.text;
        };
        item.connectObject('stream-updated', sync, 'notify::menu-enabled', sync, this._tracker);
        item._control.connectObject('active-output-update', sync, 'active-input-update', sync, this._tracker);
        sync();
    }

    // The card of an open submenu: the list of networks, devices or profiles.
    _styleCard(item, items) {
        const {menu} = item;
        const file = {wifi: 'wifi', bluetooth: 'bluetooth', vpn: 'vpn', mode: 'power-mode', mobile: 'signal',
            tether: 'hotspot'};
        const key = Object.keys(file).find(k => items[k] === item);
        if (key && menu._headerIcon) {
            const {icon_name: picture} = menu._headerIcon;
            menu._headerIcon.gicon = this._icon(`spacewar-${file[key]}-symbolic`);
            if (menu._headerTitle && this._t[key])
                this._retitle(item, menu._headerTitle, this._t[key]);
            this._restore(item, () => (menu._headerIcon.icon_name = picture));
        }
        if (key === 'wifi' || key === 'bluetooth')
            this._addSwitch(item);
        this._watchRows(menu.box);
        // «All Networks» and the like lead further, the sketch marks them with an arrow.
        for (const action of Object.values(menu._settingsActions ?? {})) {
            const arrow = new St.Icon({
                gicon: this._icon('spacewar-chevron-right-symbolic'), x_align: END, x_expand: true,
            });
            action.add_child(arrow);
            this._restore(item, () => arrow.destroy());
        }
        // An open card grabs the input, the finger on it never reaches the scroll view.
        const pan = this._follow(menu.actor);
        this._restore(item, () => menu.actor.disconnect(pan));
        // Scrolls a card that opened below the edge into view.
        menu.connectObject('open-state-changed', (_menu, open) => {
            if (open)
                this._reveal(item);
        }, this._tracker);
    }

    _retitle(item, label, text) {
        const stock = label.text;
        label.text = text;
        this._restore(item, () => (label.text = stock));
    }

    _reveal(item) {
        global.compositor.get_laters().add(Meta.LaterType.BEFORE_REDRAW, () => {
            const adjustment = this._scroll?.vadjustment;
            const row = item.get_parent() === this._grid ? item : this._bottom;
            if (adjustment && item.menu.isOpen)
                adjustment.ease(Math.min(row.allocation.y1, adjustment.upper - adjustment.page_size), {duration: 200});
            return GLib.SOURCE_REMOVE;
        });
    }

    // On and off in the header of the card, as in the sketch.
    _addSwitch(toggle) {
        const header = toggle.menu._header;
        if (!header)
            return;
        const state = new PopupMenu.Switch(toggle.checked);
        const button = new St.Button({
            style_class: 'spacewar-switch', child: state, can_focus: true,
            y_align: CENTER, accessible_name: this._t[toggle === this._items().wifi ? 'wifi' : 'bluetooth'],
        });
        // The column after the title, the spinner and the spacer.
        header.layout_manager.attach(button, 8, 0, 1, 2);
        toggle.connectObject('notify::checked', () => (state.state = toggle.checked), this._tracker);
        button.connect('clicked', () => toggle.emit('clicked', 1));
        this._restore(toggle, () => button.destroy());
    }

    // Network rows: signal, name, lock and check, with the lock at the right. They come
    // and go with the scans, a few boxes deep inside the menu.
    _watchRows(box) {
        const row = child => {
            if (child.has_style_class_name?.('nm-network-item'))
                this._styleNetwork(child);
            else if (child instanceof St.BoxLayout)
                this._watchRows(child);
        };
        box.connectObject('child-added', (_box, child) => row(child), this._tracker);
        box.get_children().forEach(row);
    }

    _styleNetwork(item) {
        if (this._undo.has(item))
            return;
        const {_signalIcon: signal, _secureIcon: secure, _selectedIcon: selected, _label: label} = item;
        const icons = secure.get_parent();
        const places = [label, secure, selected].map(a => [a, {x_expand: a.x_expand, y_align: a.y_align}]);
        label.set({x_expand: true, y_align: CENTER});
        secure.y_align = CENTER;
        selected.y_align = CENTER;
        icons.remove_child(secure);
        item.insert_child_above(secure, label);
        const stockSecure = secure.icon_name;
        const stockSelected = selected.icon_name;
        const sync = () => {
            const name = signal.icon_name;
            if (name?.startsWith('network-wireless-signal-'))
                signal.gicon = this._icon(`spacewar-wifi-${wifiLevel(name)}-symbolic`);
            if (secure.icon_name === 'network-wireless-encrypted-symbolic')
                secure.gicon = this._icon('spacewar-secure-symbolic');
        };
        signal.connectObject('notify::icon-name', sync, this._tracker);
        secure.connectObject('notify::icon-name', sync, this._tracker);
        selected.gicon = this._icon('spacewar-check-symbolic');
        sync();
        this._restore(item, () => {
            signal.disconnectObject(this._tracker);
            secure.disconnectObject(this._tracker);
            item.remove_child(secure);
            icons.add_child(secure);
            places.forEach(([actor, place]) => actor.set(place));
            secure.icon_name = stockSecure;
            selected.icon_name = stockSelected;
            const {icon_name: name} = item.network;
            signal.icon_name = name;
        });
    }

    destroy() {
        if (this._queued)
            global.compositor.get_laters().remove(this._queued);
        this._queued = 0;
        // No signal may restyle what is being given back.
        this._tracker.destroy();
        for (const fns of this._undo.values())
            [...fns].reverse().forEach(fn => fn());
        this._undo.clear();

        // The stock order and spans, with the items that were taken out.
        for (const item of [this._round, this._bottom])
            item?.destroy();
        this._grid.layout_manager.n_columns = STOCK_COLUMNS;
        this._stock.forEach((item, i) => {
            this._put(item, i);
            // The placeholder of the submenu layer has no span.
            if (this._spans.get(item))
                this._span(item, this._spans.get(item));
        });
        this._restoreMenu?.();
        this._restoreScroll();
        this._menu.actor.remove_style_class_name('spacewar-menu');
        this._menu.actor.remove_style_class_name('spacewar-menu-wide');
        this._menu._boxPointer.style = null;
        this._round = this._bottom = this._scroll = this._quick = null;
    }
}

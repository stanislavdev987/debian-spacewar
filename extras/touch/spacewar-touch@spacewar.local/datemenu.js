import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {ageText} from './logic.js';
import {barHeight, fitPointer, follow} from './menu.js';

const {VERTICAL, HORIZONTAL} = Clutter.Orientation;
const {START, END, FILL} = Clutter.ActorAlign;
const CLASSES = ['spacewar-datemenu', 'spacewar-datemenu-wide'];

// The window of the clock as in the sketch: the date, the calendar, the notifications and
// a bottom row. In landscape the notifications are on the left. The stock actors stay and
// keep their behaviour, they are only reordered and restyled, destroy() gives them back.
export class DateMenu {
    constructor(dateMenu, icon) {
        this._button = dateMenu;
        this._menu = dateMenu.menu;
        this._icon = icon;
        this._list = dateMenu._messageList;
        this._area = this._list.get_parent();
        this._column = this._area.get_children().find(c => c !== this._list);
        this._landscape = false;
        this._tracker = {};
        this._undo = [];
        this._styled = new Map();

        const {orientation} = this._area;
        const index = this._area.get_children().indexOf(this._list);
        const aligns = [this._list, this._column].map(a => [a, a.x_align]);
        this._undo.push(() => {
            this._area.orientation = orientation;
            this._area.set_child_at_index(this._list, index);
            aligns.forEach(([actor, align]) => (actor.x_align = align));
            this._list.natural_height_set = false;
        });

        this._buildControls();
        const scroll = this._list._scrollView;
        const pan = follow(scroll, scroll);
        this._undo.push(() => scroll.disconnect(pan));
        // The list scrolls under a finger, a bar beside the cards only sticks out.
        const {vscrollbar_policy: bar} = scroll;
        scroll.vscrollbar_policy = St.PolicyType.EXTERNAL;
        this._undo.push(() => (scroll.vscrollbar_policy = bar));
        this._icons(this._list._placeholder._icon, 'spacewar-bell-symbolic');
        this._watch(this._list._messageView);
        this._plainDays();
        this._cards();
        this._menu.connectObject('open-state-changed', (_menu, open) => {
            if (!open)
                return;
            // The calendar builds its header anew when week numbers are switched.
            this._pagers();
            this._fit();
        }, this._tracker);
        this._pagers();
    }

    setLayout(landscape) {
        this._landscape = landscape;
        const [normal, wide] = CLASSES;
        this._menu._boxPointer.add_style_class_name(normal);
        this._menu._boxPointer[landscape ? 'add_style_class_name' : 'remove_style_class_name'](wide);
        this._area.orientation = landscape ? HORIZONTAL : VERTICAL;
        this._area.set_child_at_index(this._list, landscape ? 0 : 1);
        this._list.x_align = FILL;
        this._column.x_align = FILL;
        // Beside the calendar the list adds nothing to the height, it scrolls instead.
        if (landscape)
            this._list.natural_height = 0;
        else
            this._list.natural_height_set = false;
        if (this._menu.isOpen)
            this._fit();
    }

    // The style replaces the height limit of the panel menu, so it has to set its own:
    // the list of notifications shrinks and scrolls inside it.
    _fit() {
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor || !fitPointer(this._menu, this._button, this._landscape))
            return;
        const area = Main.layoutManager.getWorkAreaForMonitor(monitor.index);
        const room = area.y + area.height - monitor.y - barHeight();
        this._menu._boxPointer.style += ` max-height: ${Math.floor(room)}px;`;
    }

    destroy() {
        this._menu.disconnectObject(this._tracker);
        for (const [message, restore] of this._styled) {
            message.disconnectObject(this._tracker);
            restore();
        }
        this._styled.clear();
        this._unwatch(this._list._messageView);
        this._undo.reverse().forEach(undo => undo());
        CLASSES.forEach(name => this._menu._boxPointer.remove_style_class_name(name));
        this._menu._boxPointer.style = null;
    }

    // A stock icon gets one of ours until destroy().
    _icons(actor, name) {
        const stock = actor.icon_name;
        actor.gicon = this._icon(name);
        this._undo.push(() => (actor.icon_name = stock));
    }

    _pagers() {
        const {_backButton: back, _forwardButton: forward} = this._button._calendar;
        for (const [button, name] of [[back, 'left'], [forward, 'right']]) {
            const {child} = button;
            if (this._pager?.has(child))
                continue;
            (this._pager ??= new Set()).add(child);
            const stock = child.icon_name;
            child.gicon = this._icon(`spacewar-chevron-${name}-symbolic`);
            child.connectObject('destroy', () => this._pager.delete(child), this._tracker);
            this._undo.push(() => {
                if (this._pager.has(child))
                    child.icon_name = stock;
            });
        }
    }

    // A card under the calendar with nothing to tell is hidden. Shell shows the cards on
    // its own, so each change is followed, and its _sync() gives them back on destroy().
    _cards() {
        const {_eventsItem: events, _clocksItem: clocks, _weatherItem: weather} = this._button;
        const cards = [events, clocks, weather];
        const sync = () => {
            const {_eventSource: source, _eventsList: list} = events;
            const {_weatherClient: client} = weather;
            events.visible = !!source?.hasCalendars &&
                list.get_children().some(c => !c.has_style_class_name('event-placeholder'));
            clocks.visible = !!clocks._clocksApp && clocks._locations.length > 0;
            weather.visible = !!(client.available && client.hasLocation);
        };
        const sources = [events._eventsList, clocks._grid];
        for (const card of cards)
            card.connectObject('notify::visible', sync, this._tracker);
        for (const actor of sources)
            actor.connectObject('child-added', sync, 'child-removed', sync, this._tracker);
        weather._weatherClient.connectObject('changed', sync, this._tracker);
        sync();
        this._undo.push(() => {
            [...cards, ...sources, weather._weatherClient].forEach(o => o.disconnectObject(this._tracker));
            cards.forEach(card => card._sync());
        });
    }

    // Days are 1, 2, 3 as in the sketch, the stock ones are 01, 02, 03.
    _plainDays() {
        const {_calendar: calendar} = this._button;
        const plain = child => {
            if (/^0\d$/.test(child.label ?? ''))
                child.label = child.label.slice(1);
        };
        calendar.connectObject('child-added', (_calendar, child) => plain(child), this._tracker);
        calendar.get_children().forEach(plain);
        this._undo.push(() => {
            calendar.disconnectObject(this._tracker);
            calendar.get_children().forEach(child => {
                if (/^\d$/.test(child.label ?? ''))
                    child.label = `0${child.label}`;
            });
        });
    }

    // Two buttons of one height: «Do Not Disturb» with its switch, and «Clear», which
    // keeps its place while there is nothing to clear.
    _buildControls() {
        const {_dndButton: dnd, _clearButton: clear, _dndSwitch: toggle} = this._list;
        const controls = dnd.get_parent();
        const label = controls.get_child_at_index(0);
        const expand = [label, dnd, clear].map(a => [a, a.x_expand, a.x_align]);

        const box = new St.BoxLayout();
        controls.remove_child(label);
        dnd.child = box;
        box.add_child(label);
        box.add_child(toggle);
        label.set({x_expand: true, x_align: Clutter.ActorAlign.CENTER});
        dnd.x_expand = true;
        dnd.add_style_class_name('spacewar-switch');

        const slot = new St.Bin({style_class: 'spacewar-clear-slot'});
        controls.replace_child(clear, slot);
        slot.child = clear;
        clear.set({x_expand: true, x_align: FILL});
        const sync = () => {
            clear.visible = true;
            clear.opacity = clear.reactive ? 255 : 0;
        };
        clear.connectObject('notify::reactive', sync, 'notify::visible', sync, this._tracker);
        sync();

        this._undo.push(() => {
            clear.disconnectObject(this._tracker);
            clear.opacity = 255;
            clear.visible = !this._list._placeholder.visible;
            slot.child = null;
            controls.replace_child(slot, clear);
            slot.destroy();
            box.remove_child(label);
            box.remove_child(toggle);
            dnd.child = toggle;
            box.destroy();
            controls.insert_child_at_index(label, 0);
            dnd.remove_style_class_name('spacewar-switch');
            expand.forEach(([actor, x_expand, x_align]) => actor.set({x_expand, x_align}));
        });
    }

    // Notifications come and go, in groups or alone.
    _watch(actor) {
        const child = c => {
            if (c.has_style_class_name?.('message'))
                this._styleMessage(c);
            else
                this._watch(c);
        };
        actor.disconnectObject(this._tracker);
        actor.connectObject('child-added', (_actor, c) => child(c), this._tracker);
        actor.get_children().forEach(child);
    }

    _unwatch(actor) {
        actor.disconnectObject(this._tracker);
        actor.get_children().forEach(c => this._unwatch(c));
    }

    // As in the sketch: the icon in a circle, the time beside the title, no line with the
    // name of the application. The player keeps the stock line.
    _styleMessage(message) {
        const {_header: header, _icon: picture, titleLabel: title, child: column} = message;
        if (this._styled.has(message) || message.has_style_class_name('media-message') ||
            !header || header.get_parent() !== column)
            return;
        const [source, content] = header.get_children();
        const [sourceTitle] = content.get_children();
        const time = header.timeLabel;

        // The time and the buttons take their own room in the line of the title.
        const text = title.get_parent();
        const line = new St.BoxLayout({style_class: 'spacewar-title-line'});
        const place = {x_expand: header.x_expand, y_align: header.y_align};
        const titlePlace = {x_expand: title.x_expand, y_align: title.y_align};
        column.remove_child(header);
        text.replace_child(title, line);
        line.add_child(title);
        line.add_child(header);
        title.set({x_expand: true, y_align: Clutter.ActorAlign.CENTER});
        header.set({x_expand: false, y_align: Clutter.ActorAlign.CENTER});
        source.visible = sourceTitle.visible = false;

        const buttons = [[header.closeButton, 'close'], [header.expandButton, 'chevron-down']].map(([button, name]) => {
            const {child} = button;
            const stock = child.icon_name;
            child.gicon = this._icon(`spacewar-${name}-symbolic`);
            return () => (child.icon_name = stock);
        });
        const shorten = () => {
            if (!time.datetime)
                return;
            const minutes = GLib.DateTime.new_now_local().difference(time.datetime) / GLib.TIME_SPAN_MINUTE;
            const short = ageText(minutes, GLib.get_language_names()[0] ?? '');
            if (time.text !== short)
                time.text = short;
        };
        time.connectObject('notify::text', shorten, this._tracker);
        shorten();
        // A notification without a picture of its own shows the one of its application.
        const fill = () => {
            if (!picture.gicon && !picture.icon_name)
                picture.gicon = source.gicon ?? this._icon('spacewar-bell-symbolic');
            picture.visible = true;
        };
        const stockVisible = picture.visible;
        picture.connectObject('notify::visible', fill, this._tracker);
        fill();

        this._styled.set(message, () => {
            time.disconnectObject(this._tracker);
            time._updateText();
            picture.disconnectObject(this._tracker);
            picture.visible = stockVisible;
            buttons.forEach(undo => undo());
            source.visible = sourceTitle.visible = true;
            line.remove_child(title);
            line.remove_child(header);
            text.replace_child(line, title);
            line.destroy();
            title.set(titlePlace);
            header.set(place);
            column.insert_child_at_index(header, 0);
        });
        message.connectObject('destroy', () => this._styled.delete(message), this._tracker);
    }
}

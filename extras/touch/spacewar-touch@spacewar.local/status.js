// SPDX-License-Identifier: MIT
// Network, sound and battery in the panel, drawn like the approved sketch. The stock
// indicators are only taken out of the panel: they keep working, feed this view and go
// back on destroy(). Their menu is not touched.
import Cairo from 'cairo';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import St from 'gi://St';
import {batteryFill, networkText, wifiLevel} from './logic.js';

const MM = 'org.freedesktop.ModemManager1';
const REGISTERED = 8;   // MMModemState
const CHARGING = 1;     // UPower.DeviceState
const BATTERY = 20;     // width of the full battery
const {CENTER} = Clutter.ActorAlign;

function drawing(width, height, draw) {
    const area = new St.DrawingArea({width, height, x_align: CENTER, y_align: CENTER, visible: false});
    area.connect('repaint', () => {
        const cr = area.get_context();
        cr.setSourceColor(area.get_theme_node().get_foreground_color());
        cr.setLineWidth(2);
        cr.setLineCap(Cairo.LineCap.ROUND);
        cr.setLineJoin(Cairo.LineJoin.ROUND);
        draw(cr);
        cr.$dispose();
    });
    return area;
}

function box(cr, x, y, w, h, r) {
    cr.newSubPath();
    cr.arc(x + w - r, y + r, r, -Math.PI / 2, 0);
    cr.arc(x + w - r, y + h - r, r, 0, Math.PI / 2);
    cr.arc(x + r, y + h - r, r, Math.PI / 2, Math.PI);
    cr.arc(x + r, y + r, r, Math.PI, Math.PI * 1.5);
    cr.closePath();
}

function line(cr, points, close = false) {
    points.forEach(([x, y], i) => i ? cr.lineTo(x, y) : cr.moveTo(x, y));
    if (close)
        cr.closePath();
}

export class Status {
    constructor(quickSettings) {
        this._quick = quickSettings;
        this._taken = new Map();
        this._level = this._percent = 0;
        this._charging = false;

        this.actor = new St.BoxLayout({style_class: 'spacewar-status', y_align: CENTER});
        this._vpn = drawing(16, 19, cr => {
            line(cr, [[8, 1], [15, 3.5], [15, 9]]);
            cr.curveTo(15, 13.5, 12, 16.5, 8, 18);
            cr.curveTo(4, 16.5, 1, 13.5, 1, 9);
            cr.lineTo(1, 3.5);
            cr.closePath();
            cr.stroke();
        });
        this._muted = drawing(22, 18, cr => {
            line(cr, [[10, 2], [5.5, 6], [2, 6], [2, 12], [5.5, 12], [10, 16]], true);
            line(cr, [[15, 6.5], [20, 11.5]]);
            line(cr, [[20, 6.5], [15, 11.5]]);
            cr.stroke();
        });
        this._wifi = drawing(22, 16, cr => this._drawWifi(cr));
        this._text = new St.Label({style_class: 'spacewar-status-text', x_align: CENTER, y_align: CENTER, visible: false});
        this._other = new St.Icon({style_class: 'spacewar-panel-icon', visible: false});
        // One place of constant width: LTE, 5G and Wi-Fi must not move the neighbours.
        this._network = new St.Widget({layout_manager: new Clutter.BinLayout(), width: 26, y_align: CENTER});
        for (const child of [this._wifi, this._text, this._other])
            this._network.add_child(child);
        this._battery = drawing(32, 18, cr => this._drawBattery(cr));
        this._label = new St.Label({style_class: 'spacewar-status-text', y_align: CENTER, visible: false});
        for (const child of [this._vpn, this._muted, this._network, this._battery, this._label])
            this.actor.add_child(child);

        // Shell creates its indicators asynchronously.
        quickSettings._indicators.connectObject('child-added', () => this._connect(), this.actor);
        this._connect();
        this._watchModem();
    }

    _connect() {
        const {_network: network, _volumeOutput: volume, _system: system} = this._quick;
        if (this._connected || !system?.get_parent())
            return;
        this._connected = true;
        this._quick._indicators.add_child(this.actor);
        const sync = () => this._sync();
        this._power = system._systemItem?.powerToggle?._proxy;
        this._power?.connectObject('g-properties-changed', sync, this.actor);
        system._systemItem?.powerToggle?.connectObject('notify::visible', sync, this.actor);
        network?.connectObject('notify::visible', sync, this.actor);
        network?._primaryIndicator?.connectObject('notify::visible', sync, 'notify::icon-name', sync, this.actor);
        network?._vpnIndicator?.connectObject('notify::visible', sync, this.actor);
        volume?._indicator?.connectObject('notify::visible', sync, 'notify::icon-name', sync, this.actor);
        this._sync();
    }

    _watchModem() {
        this._cancel = new Gio.Cancellable();
        Gio.DBusObjectManagerClient.new_for_bus(Gio.BusType.SYSTEM,
            Gio.DBusObjectManagerClientFlags.DO_NOT_AUTO_START, MM, '/org/freedesktop/ModemManager1',
            null, this._cancel, (_source, result) => {
                try {
                    this._modems = Gio.DBusObjectManagerClient.new_for_bus_finish(result);
                } catch (e) {
                    if (!e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                        console.warn('Spacewar status: no ModemManager:', e.message);
                    return;
                }
                const sync = () => this._sync();
                for (const signal of ['object-added', 'object-removed', 'interface-added', 'interface-removed',
                    'interface-proxy-properties-changed'])
                    this._modems.connectObject(signal, sync, this.actor);
                this._sync();
            });
    }

    // Text for the best registered modem, even while Wi-Fi carries the data.
    _cellular() {
        let [best, text] = [0, ''];
        for (const object of this._modems?.get_objects() ?? []) {
            const modem = object.get_interface(`${MM}.Modem`);
            const read = name => modem?.get_cached_property(name)?.unpack() ?? 0;
            if (read('State') >= REGISTERED && read('State') > best)
                [best, text] = [read('State'), networkText(read('AccessTechnologies'))];
        }
        return text;
    }

    // Takes a stock indicator out of the panel or puts it back to its place.
    _take(actor, take) {
        const parent = this._quick._indicators;
        if (take && actor?.get_parent() === parent) {
            this._taken.set(actor, parent.get_children().indexOf(actor));
            parent.remove_child(actor);
        } else if (!take && this._taken.has(actor)) {
            // Clutter shows a hidden actor when it gets a new parent.
            const {visible} = actor;
            parent.insert_child_at_index(actor, Math.min(this._taken.get(actor), parent.get_n_children()));
            actor.visible = visible;
            this._taken.delete(actor);
        }
    }

    _sync() {
        if (!this._connected)
            return;
        const {_network: network, _volumeOutput: volume, _system: system} = this._quick;
        const present = this._power?.IsPresent ?? false;
        this._take(network, true);
        this._take(volume, true);
        this._take(system, present);   // without a battery it is the power button

        const primary = network?.visible && network._primaryIndicator.visible
            ? network._primaryIndicator.icon_name ?? '' : '';
        const wifi = primary.startsWith('network-wireless-');
        const text = wifi ? '' : this._cellular();
        const other = !wifi && !text && primary !== '';
        this._level = wifiLevel(primary);
        this._wifi.visible = wifi;
        this._wifi.queue_repaint();
        this._text.set({text, visible: text !== ''});
        this._other.set({icon_name: other ? primary : '', visible: other});
        this._network.visible = wifi || other || text !== '';
        this._vpn.visible = network?._vpnIndicator?.visible ?? false;
        this._muted.visible = volume?._indicator?.visible === true &&
            (volume._indicator.icon_name ?? '').startsWith('audio-volume-muted');

        this._percent = present ? this._power.Percentage : 0;
        this._charging = present && this._power.State === CHARGING;
        this._battery.visible = present;
        this._battery.queue_repaint();
        this._label.set({text: `${Math.round(this._percent)}%`, visible: present});
    }

    _drawWifi(cr) {
        const color = this._wifi.get_theme_node().get_foreground_color();
        const shade = on => cr.setSourceRGBA(color.red / 255, color.green / 255, color.blue / 255, on ? 1 : 0.35);
        shade(true);
        cr.arc(11, 14, 1.5, 0, 2 * Math.PI);
        cr.fill();
        for (const [i, radius] of [5, 9.5, 14].entries()) {
            shade(this._level > i);
            cr.arc(11, 15, radius, -0.75 * Math.PI, -0.25 * Math.PI);
            cr.stroke();
        }
    }

    _drawBattery(cr) {
        box(cr, 1, 1, 26, 16, 5);
        cr.stroke();
        box(cr, 29, 5.25, 2.5, 7.5, 1.25);
        cr.fill();
        const fill = batteryFill(this._percent, BATTERY);
        if (fill) {
            box(cr, 4, 4, fill, 10, Math.min(2.5, fill / 2));
            cr.fill();
        }
        if (this._charging) {
            const bolt = [[15.6, 3], [9.6, 9.9], [13.4, 9.9], [12.4, 15], [18.4, 8.1], [14.6, 8.1]];
            cr.setOperator(Cairo.Operator.DEST_OUT);
            cr.setLineWidth(3);
            line(cr, bolt, true);
            cr.stroke();
            cr.setOperator(Cairo.Operator.OVER);
            line(cr, bolt, true);
            cr.fill();
        }
    }

    destroy() {
        this._cancel.cancel();
        const back = [...this._taken].sort((a, b) => a[1] - b[1]);
        this.actor.destroy();
        back.forEach(([actor]) => this._take(actor, false));
        this._modems = this._power = this._quick = null;
    }
}

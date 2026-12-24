// SPDX-License-Identifier: MIT
// Network, sound and battery in the panel with the icons of the approved sketch. Shell
// sets the icons of its own indicators again on every change, so they are not patched.
// They are only taken out of the panel: they keep working, feed this view in the same
// frame and go back on destroy(). Their menu is not touched.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import St from 'gi://St';
import {batteryIcon, networkText, wifiLevel} from './logic.js';

const MM = 'org.freedesktop.ModemManager1';
const REGISTERED = 8;   // MMModemState
const CHARGING = 1;     // UPower.DeviceState
const LOW = 15;         // percent
const WEAK = 40;        // percent, below it Shell also calls the signal weak
const {CENTER} = Clutter.ActorAlign;

function mark(actor, name, on) {
    if (on)
        actor.add_style_class_name(name);
    else
        actor.remove_style_class_name(name);
}

export class Status {
    constructor(quickSettings, icon) {
        this._quick = quickSettings;
        this._icon = icon;
        this._taken = new Map();

        const image = size => new St.Icon({
            style_class: 'spacewar-status-icon', icon_size: size, y_align: CENTER, x_align: CENTER, visible: false,
        });
        const label = () => new St.Label({style_class: 'spacewar-status-text', x_align: CENTER, y_align: CENTER, visible: false});
        this.actor = new St.BoxLayout({style_class: 'spacewar-status', y_align: CENTER});
        this._vpn = image(20);
        this._muted = image(22);
        this._muted.gicon = icon('spacewar-muted-symbolic');
        this._wifi = image(24);
        this._other = image(20);
        this._text = label();
        // One place of constant width: LTE, 5G and Wi-Fi must not move the neighbours.
        this._network = new St.Widget({layout_manager: new Clutter.BinLayout(), width: 26, y_align: CENTER});
        for (const child of [this._wifi, this._other, this._text])
            this._network.add_child(child);
        this._battery = image(32);
        this._label = label();
        for (const child of [this._vpn, this._muted, this._network, this._battery, this._label])
            this.actor.add_child(child);

        quickSettings.add_style_class_name('spacewar-quick');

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

    // The best registered modem, even while Wi-Fi carries the data.
    _cellular() {
        let best = {state: 0, text: '', weak: false};
        for (const object of this._modems?.get_objects() ?? []) {
            const modem = object.get_interface(`${MM}.Modem`);
            const read = name => modem?.get_cached_property(name)?.recursiveUnpack();
            const state = read('State') ?? 0;
            if (state >= REGISTERED && state > best.state) {
                const [quality] = read('SignalQuality') ?? [100];
                best = {state, text: networkText(read('AccessTechnologies') ?? 0), weak: quality < WEAK};
            }
        }
        return best;
    }

    // The network type of the mobile connection, for the tile in the menu.
    get network() {
        return this._cellular().text;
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
        const {text, weak} = this._cellular();
        // Wired and other connections have no picture in the sketch, keep the stock one.
        const other = !wifi && !text && primary !== '' && !primary.startsWith('network-cellular-');
        this._wifi.visible = wifi;
        if (wifi)
            this._wifi.gicon = this._icon(`spacewar-wifi-${wifiLevel(primary)}-symbolic`);
        this._other.visible = other;
        if (other)
            this._other.icon_name = primary;
        this._text.set({text: text || '—', visible: !wifi && !other});
        mark(this._text, 'spacewar-weak', weak || !text);

        const vpn = network?._vpnIndicator;
        this._vpn.visible = vpn?.visible ?? false;
        if (this._vpn.visible)
            this._vpn.icon_name = vpn.icon_name;
        this._muted.visible = volume?._indicator?.visible === true &&
            (volume._indicator.icon_name ?? '').startsWith('audio-volume-muted');

        const percent = present ? this._power.Percentage : 0;
        const charging = present && this._power.State === CHARGING;
        this._battery.set({gicon: this._icon(batteryIcon(percent, charging)), visible: present});
        this._label.set({text: `${Math.round(percent)}%`, visible: present});
        for (const actor of [this._battery, this._label])
            mark(actor, 'spacewar-low', present && percent <= LOW && !charging);
    }

    destroy() {
        this._cancel.cancel();
        // Each place was counted without the ones taken earlier.
        const back = [...this._taken.keys()].reverse();
        this.actor.destroy();
        this._quick.remove_style_class_name('spacewar-quick');
        back.forEach(actor => this._take(actor, false));
        this._modems = this._power = this._quick = null;
    }
}

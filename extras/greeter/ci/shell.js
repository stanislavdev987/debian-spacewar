// SPDX-License-Identifier: MIT
// Only in the throw-away, headless Shell. Exercise the real LoginDialog actors,
// native session menu and OSK against an inert user list. No PAM or credentials.
import AccountsService from 'gi://AccountsService';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Shell from 'gi://Shell';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {sleep, disableHelperAutoExit} from 'resource:///org/gnome/shell/ui/scripting.js';
import {getInputSourceManager} from 'resource:///org/gnome/shell/ui/status/keyboard.js';
import {Component as PolkitAgent} from 'resource:///org/gnome/shell/ui/components/polkitAgent.js';
import {LoginDialog} from 'resource:///org/gnome/shell/gdm/loginDialog.js';
import {MessageType} from 'resource:///org/gnome/shell/gdm/util.js';
import {AuthPrompt, AuthPromptStatus} from 'resource:///org/gnome/shell/gdm/authPrompt.js';

const UUID = 'spacewar-greeter@spacewar.local';
const Demo = GObject.registerClass({Signals: {changed: {}}}, class DemoAccount extends GObject.Object {
    _init(login, name, last, locked = false) {
        super._init();
        Object.assign(this, {login, name, last, locked});
    }
    get is_loaded() { return true; }
    is_system_account() { return false; }
    is_logged_in() { return false; }
    get_locked() { return this.locked; }
    get_real_name() { return this.name; }
    get_user_name() { return this.login; }
    get_login_time() { return this.last; }
    get_password_mode() { return AccountsService.UserPasswordMode.REGULAR; }
    get_icon_file() { return null; }
});

let selection;
export function init() {
    if (GLib.getenv('GDM_GREETER_TEST') !== '1' || Main.sessionMode.currentMode !== 'gdm')
        throw new Error('test greeter required');
    LoginDialog.prototype._ensureUserListLoaded = function () {
        if (this._userListLoaded)
            return;
        this._userListLoaded = true;
        this._greeter = {call_select_session_sync(id) { selection = id; }};
        this._userList.addUser(new Demo('anna', 'Анна', 3));
        this._userList.addUser(new Demo('spacewar', 'Spacewar', 7));
        this._userList.addUser(new Demo('locked', 'Hidden', 12, true));
    };
    AuthPrompt.prototype.begin = function () {
        this.verificationStatus = AuthPromptStatus.VERIFYING;
        this._updateEntry(true);
        this.setQuestion('Пароль');
        this.updateSensitivity(true);
        this.emit('prompted');
    };
}
export function finish() {}
export const METRICS = {};
const must = (v, message) => { if (!v) throw new Error(message); };
const dest = 'org.gnome.Mutter.DisplayConfig';
function call(method, args = null) {
    return new Promise((resolve, reject) => Gio.DBus.session.call(dest, '/org/gnome/Mutter/DisplayConfig',
        dest, method, args, null, Gio.DBusCallFlags.NONE, 8000, null, (bus, result) => {
            try { resolve(bus.call_finish(result).recursiveUnpack()); } catch (e) { reject(e); }
        }));
}
async function display(scale, rotation) {
    const [serial, [[spec, modes]]] = await call('GetCurrentState');
    const mode = modes.find(m => m[6]['is-current']);
    const exact = mode[5].find(s => Math.abs(s - scale) < 0.02);
    must(exact, 'scale ' + scale + ' unavailable ' + mode[5]);
    await call('ApplyMonitorsConfig', new GLib.Variant('(uua(iiduba(ssa{sv}))a{sv})',
        [serial, 1, [[0, 0, exact, rotation, true, [[spec[0], mode[0], {}]]]], {}]));
    await sleep(900);
}
// On Mutter 48, 1080 / float32(1080 / 477) is 477.0000305. The
// compositor advertises the scale and rejects the same value on apply.
// Exercise the rounded logical area on that version, and use the real
// actors automatically as soon as the compositor accepts it.
async function rejectedFraction(angle, error) {
    const scale = Math.fround(1080 / 477);
    if (!error.message.includes('Scaled logical monitor size is fractional') ||
        Number.isInteger(Math.fround(1080 / scale)))
        throw error;
    const uri = 'file:///usr/share/gnome-shell/extensions/' + UUID + '/geometry.js';
    const {safeArea, place} = await import(uri);
    const [w, h] = angle ? [1060, 477] : [477, 1060];
    const screen = {scale, edge: Math.ceil(135.65 / scale), side: angle ? 'right' : 'top'};
    for (const kb of [0, Math.round(h * (angle ? 0.42 : 0.34))]) {
        const area = safeArea(screen, w, h, kb);
        const prompt = {w: 420, h: area.compact ? 190 : 318};
        const {box, clock} = place(area, h, kb, prompt, angle ? 170 : 182);
        must(clock && box.x >= area.left && box.x + box.w <= area.right &&
            box.y >= area.top && box.y + box.h <= h - kb, 'fractional prompt bounds');
    }
    print('OK geometry only ' + w + 'x' + h + ' (Mutter rejected its own scale)');
}

async function until(label, fn) {
    for (let i = 0; i < 80; i++) {
        if (fn())
            return;
        await sleep(100);
    }
    throw new Error('timeout ' + label);
}
async function shot(name) {
    const stream = Gio.File.new_for_path('/shots/' + name + '.png').replace(null, false, Gio.FileCreateFlags.NONE, null);
    await new Shell.Screenshot().screenshot_area(0, 0, global.screen_width, global.screen_height, stream);
    stream.close(null);
}
function rect(actor) {
    const r = actor.get_transformed_extents();
    return [r.get_x(), r.get_y(), r.get_width(), r.get_height()].map(Math.round);
}
const overlaps = ([x, y, w, h], [a, b, c, d]) => x + w > a && x < a + c && y + h > b && y < b + d;
function touchTarget(actor, what) {
    const [x, y, w, h] = rect(actor);
    const picked = global.stage.get_actor_at_pos(Clutter.PickMode.REACTIVE,
        Math.floor(x + w / 2), Math.floor(y + h / 2));
    must(actor.mapped && actor.reactive && picked && (picked === actor || actor.contains(picked)),
        what + ' blocked at ' + [x, y, w, h] + ' by ' + picked?.constructor.name);
}
function check(ui, kb) {
    const {width: w, height: h} = Main.layoutManager.primaryMonitor;
    const {side, scale} = ui._screen;
    const [i, j] = [Math.ceil(187.83 / scale), Math.ceil(135.65 / scale)];
    const camera = {top: [0, 0, i, j], left: [0, h - i, j, i],
        bottom: [w - i, h - j, i, j], right: [w - j, 0, j, i]}[side];
    const actors = [ui.who, ui.p._mainBox, ui.actions, ui.clock];
    const bottom = h - (kb ? Main.layoutManager.keyboardBox.height : 0);
    print('OK size ' + [w, h, side, bottom] + ' ' + JSON.stringify(actors.map(rect)));
    for (const [index, actor] of actors.entries()) {
        const [x, y, width, height] = rect(actor);
        must(actor.mapped && width > 0 && height > 0, 'hidden control ' + index);
        must(x >= 0 && x + width <= w && y >= 0 && y + height <= bottom + 1,
            'control outside available area ' + index);
        must(!overlaps(rect(actor), camera), 'cutout ' + index);
        for (const other of actors.slice(index + 1))
            must(!overlaps(rect(actor), rect(other)), 'overlapping controls ' + index);
    }
    const checkButtons = actor => {
        if (!actor.mapped)
            return;
        if (actor.reactive && (actor.has_style_class_name?.('keyboard-key') ||
            actor.has_style_class_name?.('panel-button')))
            must(!overlaps(rect(actor), camera), 'cutout ' + rect(actor) + ' ' + camera);
        for (const child of actor.get_children())
            checkButtons(child);
    };
    // An actor may have valid coordinates and still be covered by an
    // invisible sibling or a panel. Check Clutter's actual input target.
    touchTarget(ui.go, 'sign in');
    touchTarget(ui.who, 'choose user');
    touchTarget(ui.p._entry, 'prompt');
    for (const button of ui.actions.get_children())
        touchTarget(button, 'action');
    checkButtons(Main.panel);
    if (kb)
        checkButtons(Main.keyboard.keyboardActor);
}

// Ask Shell to lay out its real administrator prompt with an inert identity.
// No agent registration and no polkit or PAM session in the headless test.
async function confirmation(ui, failures) {
    const manager = AccountsService.UserManager.get_default();
    const admin = new Demo('tester', 'Spacewar', 7);
    Object.defineProperty(admin, 'is_loaded', {value: false});
    const agent = {_onDialogDone() {}};
    ui._accounts._pending = true;
    manager.get_user = () => admin;
    try {
        PolkitAgent.prototype._onInitiate.call(agent, null,
            'org.freedesktop.accounts.user-administration',
            'Для изменения пользовательских данных требуется аутентификация',
            '', '', ['tester']);
    } finally {
        delete manager.get_user;
    }
    const modal = agent._currentDialog;
    must(!modal._session, 'active session in a layout-only test');
    modal._userLabel.set_text(admin.get_real_name());
    modal._userAvatar.update();
    modal._onSessionRequest(null, 'Password:', false);
    await until('confirmation dialog', () => modal.mapped);
    Main.keyboard.open(Main.layoutManager.primaryIndex);
    await until('confirmation keyboard', () => Main.keyboard.visible);
    for (const [scale, angle] of [[2, 0], [2, 1], [2, 3], [2.5, 0], [2.5, 1]]) {
        if (angle || scale !== 2)
            await display(scale, angle);
        await sleep(900);
        must(Main.keyboard.visible, 'confirmation keyboard lost on rotation');
        const edge = global.screen_height - Main.layoutManager.keyboardBox.height;
        try {
            touchTarget(modal.buttonLayout.get_first_child(), 'cancel confirmation');
        } catch (e) {
            failures.push(e.message);
        }
        const box = rect(modal.contentLayout.get_parent());
        const buttons = rect(modal.buttonLayout);
        print('OK administrator dialog ' + angle + ': ' + box + ' buttons ' + buttons + ' edge ' + edge);
        await shot(['confirm', 'confirm-wide', '', 'confirm-wide-left'][angle] +
            (scale === 2 ? '' : '-' + scale));
        for (const [x, y, w, h] of [box, buttons]) {
            if (x < 0 || y < 0 || x + w > global.screen_width || y + h > edge + 1)
                failures.push('administrator dialog under keyboard ' + [angle, x, y, w, h, edge]);
        }
    }
    modal.close();
    ui._accounts._pending = false;
    Main.keyboard.close();
    await sleep(600);
    await display(2, 0);
}

async function test() {
    await disableHelperAutoExit();
    await display(2, 0);
    const info = Main.extensionManager.lookup(UUID);
    must(info, 'missing extension');
    await until('GDM startup', () => Main.screenShield?._dialog);
    const d0 = Main.screenShield._dialog;
    const [, [[spec]], monitors, props] = await call('GetCurrentState');
    print('OK display ' + JSON.stringify([spec, monitors, props['layout-mode']]));
    print('OK greeter ' + JSON.stringify({
        state: info.state, enabled: info.enabled, error: info.error, mode: Main.sessionMode.currentMode,
        active: info.stateObj?._active, attached: !!info.stateObj?._ui,
        list: d0?._userList.numItems(), loaded: d0?._userListLoaded,
        disabled: d0?._disableUserList, picker: d0?._userSelectionBox.visible,
        prompt: d0?._authPrompt.visible, selected: !!d0?._user,
        first: info.stateObj?._ui?._first, screen: info.stateObj?._ui?._screen,
        logo: d0?._settings.get_string('logo'),
    }));
    must(d0._disableUserList !== undefined, 'LoginDialog missed startup-complete');
    if (!info.stateObj?._ui?.who.visible)
        await shot('initial');
    await until('first account', () => info.stateObj?._ui?.who.visible);
    const ext = info.stateObj;
    const ui = ext._ui;
    const {d, p} = ui;
    must(d._user.get_user_name() === 'spacewar' && d._userList.numItems() === 2, 'recent filtered account');
    await shot('first-account');
    const menu = d._sessionMenuButton;
    const multi = GLib.getenv('CASE') === 'multi';
    must(multi === (menu._items.size > 1), 'session discovery ' + [...menu._items.keys()]);
    must(multi === (ui.actions.get_n_children() === 2), 'session button');
    menu.setActiveSession('gnome');
    if (multi) {
        menu._items.get('plasma').activate(null);
        must(selection === 'plasma', 'GDM session activation');
        menu.updateSensitivity(false);
        must(!menu._button.visible, 'disabled session selector');
        menu.updateSensitivity(true);
        must(menu._button.visible, 'restored session selector');
        menu.setActiveSession('gnome');
    }
    const sources = Object.values(getInputSourceManager().inputSources);
    const group = id => sources.find(source => source.id === id);
    must(group('us') && group('ru'), 'missing GDM keyboard layout');
    const failures = [];
    function measure(typing) {
        try {
            check(ui, typing);
        } catch (e) {
            print('FAIL geometry ' + e.message);
            failures.push(e.message);
        }
    }
    // The DSI panel offers 621x1380 and 477x1060 between the common
    // integer and half scales. Exercise both, plus the 250% fallback.
    const modesToCheck = [[2, 0]];
    if (multi) {
        modesToCheck.push([2, 1], [2, 2], [2, 3]);
        for (const scale of [1, 1.25, 1.5, 1.739, 2.264, 2.5])
            modesToCheck.push([scale, 0], [scale, 1]);
    }
    for (const [scale, angle] of modesToCheck) {
        try {
            await display(scale, angle);
        } catch (e) {
            if (scale !== 2.264)
                throw e;
            await rejectedFraction(angle, e);
            continue;
        }
        const id = (multi ? 'multi-' : 'single-') + scale + '-' + angle;
        group(angle === 3 ? 'ru' : 'us').activate(false);
        Main.keyboard.close();
        await sleep(650);
        await shot(id + '-rest');
        measure(false);
        p._entry.grab_key_focus();
        Main.keyboard.open(Main.layoutManager.primaryIndex);
        await until('keyboard', () => Main.keyboard.visible && ui._keys);
        await sleep(900);
        await shot(id);
        measure(true);
        if (!multi || ![2, 2.5].includes(scale) || angle > 1)
            continue;
        // A direct activation alone won't catch a popup under the keyboard.
        menu._button.emit('clicked', 1);
        await until('GDM session popup', () => menu._menu.isOpen && menu._menu.actor.mapped);
        await sleep(500);
        const edge = global.screen_height - (Main.keyboard.visible ? Main.layoutManager.keyboardBox.height : 0);
        const [mx, my, mw, mh] = rect(menu._menu.actor);
        const [bx, by, bw, bh] = rect(menu._button);
        const gap = Math.min(Math.abs(my + mh - by), Math.abs(my - by - bh));
        print('OK session popup ' + [mx, my, mw, mh, edge] + ' button ' + [bx, by, bw, bh]);
        if (gap > 20 || mx + mw < bx || mx > bx + bw || overlaps(rect(menu._menu.actor), rect(menu._button)))
            failures.push('session popup did not follow its button ' + gap);
        const suffix = scale === 2 ? '' : '-' + scale;
        await shot((angle ? 'session-wide' : 'session') + suffix);
        if (mx < 0 || my < 0 || mx + mw > global.screen_width || my + mh > edge + 1)
            failures.push('session popup clipped ' + [mx, my, mw, mh, edge]);
        menu._items.get('plasma').activate(null);
        await until('GDM session choice', () => !menu._menu.isOpen && menu._activeSessionId === 'plasma');
        await sleep(400);
        must(selection === 'plasma', 'session callback');
        menu.setActiveSession('gnome');
        p._entry.grab_key_focus();
        Main.keyboard.open(Main.layoutManager.primaryIndex);
        p.setMessage('Неверный пароль. Попробуйте ещё раз.', MessageType.ERROR);
        await until('retry with keyboard', () => Main.keyboard.visible);
        await sleep(600);
        await shot((angle ? 'retry-wide' : 'retry') + suffix);
        measure(true);
        const [, y, width, tall] = rect(p._message);
        const textHeight = p._message.clutter_text.get_preferred_height(width)[1];
        print('OK error message ' + [y, width, tall, textHeight]);
        if (tall + 1 < textHeight || y + tall > global.screen_height - Main.layoutManager.keyboardBox.height + 1)
            failures.push('authentication error behind keyboard');
        p.setMessage(null, MessageType.INFO);
        p._message.hide();
    }
    await display(2, 0);
    group('us').activate(false);
    Main.keyboard.close();
    await sleep(500);
    ui.who.emit('clicked', 1);
    await until('chooser', () => d._userSelectionBox.visible);
    await sleep(500);
    await shot('chooser');
    d._notListedButton.emit('clicked', 1);
    await until('manual username', () => p.mapped && p.cancelButton.mapped && !ui.who.visible);
    must(!multi || !menu._button.mapped, 'unexpected session selector on username prompt');
    await sleep(400);
    await shot('manual');
    p.cancelButton.emit('clicked', 1);
    await until('return to chooser', () => d._userSelectionBox.visible);
    d._userList.getItemFromUserName('anna').emit('activate');
    await until('switch', () => ui._shown?.get_user_name() === 'anna');
    ui.actions.get_first_child().emit('clicked', 1);
    await until('new user dialog', () => ui._accounts._modal?.mapped);
    Main.keyboard.open(Main.layoutManager.primaryIndex);
    await sleep(800);
    await shot('create');
    const add = ui._accounts._modal;
    const [, name, first, repeat] = add.contentLayout.get_children();
    const submit = add.buttonLayout.get_last_child();
    for (const [login, password, confirm, focus] of [
        ['invalid name', '', '', name], ['guest', 'short', 'short', first],
        ['guest', 'example1', 'example2', repeat],
    ]) {
        name.set_text(login);
        first.set_text(password);
        repeat.set_text(confirm);
        submit.emit('clicked', 1);
        await sleep(150);
        must(!ui._accounts._pending && add.mapped && focus.contains(global.stage.get_key_focus()),
            'invalid account must remain in the form');
    }
    name.set_text('');
    first.set_text('');
    repeat.set_text('');
    name.grab_key_focus();
    if (multi) {
        for (const [scale, angle] of [[2, 1], [2.5, 0], [2.5, 1]]) {
            await display(scale, angle);
            await sleep(550);
            await shot((angle ? 'create-wide' : 'create') + (scale === 2 ? '' : '-' + scale));
            const [x, y, w, h] = rect(ui._accounts._modal.contentLayout.get_parent());
            const edge = global.screen_height - Main.layoutManager.keyboardBox.height;
            print('OK account dialog ' + [scale, angle, x, y, w, h, edge]);
            if (x < 0 || y < 0 || x + w > global.screen_width || y + h > edge + 1)
                failures.push('creation dialog behind keyboard ' + [x, y, w, h, edge]);
        }
        await display(2, 0);
        await sleep(550);
    }
    const form = ui._accounts._modal;
    const [, top, , tall] = rect(form.contentLayout.get_parent());
    must(top > 0 && top + tall <= global.screen_height - Main.layoutManager.keyboardBox.height,
        'creation dialog behind keyboard');
    form.close();
    Main.keyboard.close();
    await sleep(600);
    if (multi)
        await confirmation(ui, failures);
    // Only the inert user list is present. No verifier or credentials are
    // used here. Pressing the arrow twice must activate AuthPrompt once.
    await until('return from form', () => d._userSelectionBox.visible);
    d._userList.getItemFromUserName('spacewar').emit('activate');
    await until('submit ready', () => p.mapped && p._entry.reactive && ui.go.mapped);
    must(!p._queryingService && !d._nextSignalId, 'unexpected live query');
    let submits = 0;
    const signal = p.connect('next', () => { submits++; });
    ui.go.emit('clicked', 1);
    ui.go.emit('clicked', 1);
    p.disconnect(signal);
    must(submits === 1 && !p._entry.reactive, 'submit count ' + submits);
    print('OK native AuthPrompt submitted once');
    // Policy changes must remove all styling and return the session button.
    ext._settings.set_boolean('disable-user-list', true);
    await until('policy fallback', () => !ext._ui);
    must(menu._button.get_parent() === menu && !d.has_style_class_name('swg-login') &&
        !Object.hasOwn(d, '_getCenterActorAllocation'), 'stock restoration');
    ext._settings.reset('disable-user-list');
    must(!failures.length, failures.join(', '));
    print('SPACEWAR_GREETER_OK');
}

let started = false;
export async function run() {
    if (started)
        return new Promise(() => {});
    started = true;
    try {
        await test();
    } catch (e) {
        print('FAIL ' + e.message + '\n' + e.stack);
        throw e;
    }
}

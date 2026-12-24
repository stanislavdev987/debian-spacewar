// SPDX-License-Identifier: MIT
// Runs inside a headless GNOME Shell 48, see test-shell.sh. The extension under test
// is the shipped code; only the device check and the connector name are relaxed.
import Clutter from 'gi://Clutter';
import GdkPixbuf from 'gi://GdkPixbuf';
import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {_spawnPerfHelper, createTestWindow, destroyTestWindows, disableHelperAutoExit, sleep, waitTestWindows} from 'resource:///org/gnome/shell/ui/scripting.js';

const UUID = 'spacewar-touch@spacewar.local';
const DEST = 'org.gnome.Mutter.DisplayConfig';
const PATH = '/org/gnome/Mutter/DisplayConfig';
// For a slow machine: longer waits and slower animations, so that enough frames are painted.
const PATIENCE = Number(GLib.getenv('SPACEWAR_PATIENCE') ?? 1);
const CAMERA = {right: 187.83, bottom: 135.65, y: 68.5};
const {_leftBox: left, _centerBox: center, _rightBox: right} = Main.panel;

function must(ok, message) {
    if (!ok)
        throw new Error(message);
}

async function until(what, ready, state = () => '') {
    for (let i = 0; i < 100 * PATIENCE; i++) {
        if (ready())
            return;
        await sleep(100);
    }
    throw new Error(`timeout: ${what} ${state()}`);
}

function call(method, args) {
    return new Promise((resolve, reject) => Gio.DBus.session.call(DEST, PATH, DEST, method, args, null,
        Gio.DBusCallFlags.NONE, 8000, null, (bus, result) => {
            try { resolve(bus.call_finish(result)); } catch (e) { reject(e); }
        }));
}

async function display(scale, rotation) {
    const [serial, [[spec, modes]], [logical]] = (await call('GetCurrentState', null)).recursiveUnpack();
    const mode = modes.find(m => m[6]['is-current']);
    const exact = mode[5].find(s => Math.abs(s - scale) < 0.02);
    must(exact, `scale ${scale} is not offered: ${mode[5]}`);
    if (Math.abs(logical[2] - exact) > 0.001 || logical[3] !== rotation) {
        await call('ApplyMonitorsConfig', new GLib.Variant('(uua(iiduba(ssa{sv}))a{sv})',
            [serial, 1, [[0, 0, exact, rotation, true, [[spec[0], mode[0], {}]]]], {}]));
    }
    await sleep(700);
    return exact;
}

const box = a => {
    const [x, y] = a.get_transformed_position();
    const [w, h] = a.get_transformed_size();
    return [x, y, w, h].map(v => Math.round(v * 100) / 100);
};
// Every visible panel item, by order, position and size. The boxes around them are
// transparent, and Shell may keep an older natural width for them.
const blocks = () => JSON.stringify([left, center, right].map(b =>
    b.get_children().filter(c => c.visible).map(c => box(c))));
const count = actor => 1 + actor.get_children().reduce((n, c) => n + count(c), 0);

function footprint(ext) {
    return {
        panel: count(Main.panel), tracked: Main.layoutManager._trackedActors.length,
        ui: Main.layoutManager.uiGroup.get_n_children(),
        signals: ext._signals.length, session: ext._sessionSignals.length, idle: ext._idle?.size ?? 0,
    };
}

function checkPortrait(ext, scale, rtl = false) {
    const edge = Math.ceil(CAMERA.bottom / scale);
    must(Main.panel.height === edge, `panel height ${Main.panel.height}, expected ${edge} at ${scale}`);
    const limit = CAMERA.right / scale;
    for (const b of [left, center, right]) {
        for (const c of b.get_children()) {
            if (!c.visible || [ext._inset, ext._buttonsGap, ext._clockGap, ...ext._edges].includes(c) || c.width === 0 || c.translation_x)
                continue;
            const [x, y, w, h] = box(c);
            must(x >= limit - 0.01, `item under the camera at ${scale}, rtl ${rtl}: ${x} < ${limit}`);
            must(Math.abs((y + h / 2) * scale - CAMERA.y) <= 1.5, `item is ${(y + h / 2) * scale} px, camera ${CAMERA.y}`);
        }
    }
    must(box(ext._inset)[0] === 0, 'the inset does not start at the physical left edge');
}

function workArea() {
    const {x, y, width, height} = Main.layoutManager.getWorkAreaForMonitor(Main.layoutManager.primaryIndex);
    return [x, y, width, height];
}

// The parts of the calendar window and their direction.
const calendar = () => {
    const area = Main.panel.statusArea.dateMenu._messageList.get_parent();
    return [area.orientation, area.style_class, area.get_children().map(c => [c.constructor.name, c.x_align, c.natural_height_set])];
};
// Everything disable() has to give back.
const stock = () => JSON.stringify([left, center, right].map(b => b.get_children().map(c => {
    const item = c.child ?? c;
    return [item.constructor.name, c.visible, c.translation_x, item.y_align, item.natural_height_set, box(c)];
})).concat([box(Main.panel), Main.panel.style_class, workArea(), calendar(),
    ...[Main.panel.statusArea.quickSettings._indicators, Main.panel.statusArea.dateMenu._indicator.get_parent()]
        .map(b => b.get_children().map(c => [c.constructor.name, c.visible]))]));

async function test() {
    const before0 = stock();

    // desktop/monitors.xml with this monitor's identity must give 200% from the start.
    const [, , [logical]] = (await call('GetCurrentState', null)).recursiveUnpack();
    must(logical[2] === 2, `monitors.xml was not applied: scale ${logical[2]}`);
    print('OK 1: system monitors.xml gives 200% without a user configuration');

    must(Main.extensionManager.enableExtension(UUID), 'cannot enable the extension');
    await until('extension', () => Main.extensionManager.lookup(UUID)?.stateObj?._layoutKey);
    const ext = Main.extensionManager.lookup(UUID).stateObj;
    await sleep(500);
    const {_strut: strut, _inset: inset} = ext;
    const activities = Main.panel.statusArea.activities.container;
    must(!activities.visible && ext._recent.width === 44, 'Activities was not replaced');

    const reference = {};
    for (const wanted of [1.5, 1.74, 2]) {
        const scale = await display(wanted, 0);
        checkPortrait(ext, scale);
        must(workArea()[1] === Math.ceil(CAMERA.bottom / scale), `work area ${workArea()}`);
        reference[wanted] = blocks();
    }
    print('OK 2: portrait 150, 174 and 200%: height, camera inset and centering');

    for (const rotation of [1, 2, 3, 0]) {
        await display(1.5, rotation);
        const {width, height} = Main.layoutManager.primaryMonitor;
        const edge = Math.ceil(CAMERA.bottom / 1.5);
        const [x, , w, h] = workArea();
        if (rotation === 1) {
            must(x === 0 && w === width - edge, `right strut ${workArea()}`);
            must(right.get_last_child() === inset && inset.width === edge, 'right inset');
        } else if (rotation === 2) {
            must(!inset.visible && workArea()[1] + h === height - edge, `bottom strut ${workArea()}`);
        } else if (rotation === 3) {
            must(x === edge && w === width - edge, `left strut ${workArea()}`);
            must(left.get_children().find(c => c.visible) === inset && inset.width === edge, 'left inset');
        }
        if (rotation)
            must(Main.panel.height === 44, `landscape panel height ${Main.panel.height}`);
        must(ext._strut.has_style_class_name('spacewar-camera-strip') === (rotation !== 0), 'camera strip');
    }
    must(blocks() === reference[1.5], `panel moved after a full turn ${reference[1.5]} -> ${blocks()}`);
    await display(2, 0);
    must(blocks() === reference[2], `panel moved after rotations and scale changes ${reference[2]} -> ${blocks()}`);
    must(ext._strut === strut && ext._inset === inset, 'the strut or the inset was recreated');
    print('OK 3: all rotations, same actors, positions restored');

    // The same layout again: nothing may be touched.
    let touched = 0;
    const watched = [Main.panel, left, right, strut, inset];
    const ids = watched.flatMap(a => ['notify::height', 'notify::width', 'notify::visible', 'child-added', 'child-removed']
        .map(s => [a, a.connect(s, () => touched++)]));
    for (let i = 0; i < 5; i++) {
        Main.layoutManager.emit('monitors-changed');
        await sleep(150);
    }
    ids.forEach(([a, id]) => a.disconnect(id));
    must(touched === 0, `unchanged layout caused ${touched} changes`);
    print('OK 4: an unchanged layout changes nothing');

    must(Main.screenShield, 'no screen shield');
    must(global.settings.get_strv('enabled-extensions').includes(UUID), 'the test settings were lost');
    let locked, before, after;
    for (let i = 0; i < 20; i++) {
        Main.screenShield.lock(false);
        await until('lock', () => Main.sessionMode.isLocked);
        await sleep(150);
        const info = Main.extensionManager.lookup(UUID);
        must(info.stateObj === ext && ext._active, `lock ${i + 1}: the extension was reloaded: state ${info.state}, ` +
            `same ${info.stateObj === ext}, active ${ext._active}, modes ${info.sessionModes}, ` +
            `mode ${Main.sessionMode.currentMode}, error ${info.error}`);
        must(ext._strut === strut && ext._inset === inset, 'the lock rebuilt the panel');
        must(!ext._recent.visible && !ext._app.container.visible && !ext._panel.container.visible && !ext._lock.visible && !ext._panel.menu.isOpen,
            'buttons on the lock screen');
        must(!activities.visible, 'Activities on the lock screen');
        must(ext._signals.length === 0 && !ext._actor && !ext._handle, 'user hooks on the lock screen');
        checkPortrait(ext, 2);
        locked ??= blocks();
        must(blocks() === locked, `lock ${i + 1}: lock screen panel moved\n${locked}\n${blocks()}`);
        Main.screenShield.deactivate(false);
        await until('unlock', () => !Main.sessionMode.isLocked && !Main.screenShield.active);
        await sleep(150);
        must(!activities.visible && ext._recent.visible, 'Activities came back after unlocking');
        must(blocks() === reference[2], `lock ${i + 1}: panel moved\n${reference[2]}\n${blocks()}`);
        after = JSON.stringify(footprint(ext));
        before ??= after;
        must(before === after, `lock ${i + 1}: ${before} became ${after}`);
    }
    print(`OK 5: 20 locks, no movement, footprint ${after}`);

    Main.panel.set_text_direction(Clutter.TextDirection.RTL);
    await sleep(300);
    checkPortrait(ext, 2, true);
    must(right.get_last_child() === inset, 'RTL inset');
    Main.panel.set_text_direction(Clutter.TextDirection.LTR);
    await sleep(300);
    must(blocks() === reference[2], `panel moved after RTL ${reference[2]} -> ${blocks()}`);
    print('OK 6: RTL keeps the physical left edge free');

    const clock = Main.panel.statusArea.dateMenu._clockDisplay;
    for (const label of [clock, ext._status._label]) {
        label.ensure_style();
        must(/tnum/.test(label.get_theme_node().get_font_features() ?? ''), `no tnum: ${label}`);
    }
    print('OK 7: tabular digits for the clock and the battery');

    Main.extensionManager.disableExtension(UUID);
    await until('disable', () => !ext._active);
    await sleep(300);
    await display(2, 0);
    must(stock() === before0, `the stock panel was not restored\n${before0}\n${stock()}`);
    print('OK 8: disabling restores the stock panel');
}

// The panel must not move in any painted frame, with animations on.
async function transitions() {
    must(St.Settings.get().enable_animations, 'animations are off');
    St.Settings.get().slow_down_factor = PATIENCE;
    must(Main.extensionManager.enableExtension(UUID), 'cannot enable the extension');
    await until('extension', () => Main.extensionManager.lookup(UUID)?.stateObj?._layoutKey);
    // GNOME starts in the overview.
    Main.overview.hide();
    await until('desktop', () => !Main.overview.visible);
    // The application name has its full place here.
    await display(1.5, 0);
    await sleep(1500);

    const place = actor => {
        const {allocation: a} = actor;
        let [x, y] = [a.x1, a.y1];
        for (let p = actor.get_parent(); p && p !== Main.panel; p = p.get_parent())
            [x, y] = [x + p.allocation.x1, y + p.allocation.y1];
        return [x, y, a.x2 - a.x1, a.y2 - a.y1].map(v => Math.round(v * 100) / 100).join(' ');
    };
    const icons = actor => actor.get_children().filter(c => c.visible)
        .flatMap(c => c instanceof St.Icon ? [c] : icons(c));
    const items = [left, center, right].flatMap(b => b.get_children()).filter(c => c.visible && c.width > 0);
    must(items.length >= 9, `only ${items.length} items`);
    const tracked = new Map([...items, ...items.flatMap(icons)].map(a => [a, place(a)]));
    const background = () => Main.panel.get_theme_node().get_background_color().to_string();
    const usual = background();

    // No broken pictures: every own icon must resolve to a real file.
    const theme = new St.IconTheme();
    const own = [...icons(left), ...icons(right)].filter(i => i.gicon instanceof Gio.FileIcon);
    for (const icon of own) {
        const name = icon.gicon.to_string();
        const info = theme.lookup_by_gicon(icon.gicon, 22, 0);
        if (!info || info.get_filename()?.includes('image-missing')) {
            problems.add(`icon ${name} is missing`);
            continue;
        }
        try {
            must(info.load_icon().get_width() > 0, 'empty');
        } catch (e) {
            problems.add(`icon ${name} cannot be loaded: ${e.message}`);
        }
    }
    must(own.length === 4, `expected four own icons, found ${own.length}`);

    let step = 'idle', frames = 0, seen = 0;
    const id = global.stage.connect('after-paint', () => {
        frames++;
        seen = [...tracked.keys()].filter(a => a.mapped).length;
        for (const [actor, at] of tracked) {
            if (actor.mapped && place(actor) !== at)
                problems.add(`${step}: ${actor} moved: ${at} -> ${place(actor)}`);
        }
        if (!Main.sessionMode.isLocked && background() !== usual)
            problems.add(`${step}: panel background ${usual} -> ${background()}`);
    });
    const during = async (name, action) => {
        step = name;
        frames = 0;
        await action();
        await sleep(700 * PATIENCE);
        must(frames > 3, `${name}: only ${frames} frames`);
        print(`  ${name}: ${frames} frames, ${seen} of ${tracked.size} items shown`);
        return seen;
    };
    const idle = () => !Main.overview.animationInProgress;
    const {workspace_manager: spaces} = global;
    const windows = () => global.get_window_actors().map(a => a.meta_window)
        .filter(w => w.get_window_type() === Meta.WindowType.NORMAL);

    await shot('usual');
    await during('overview', async () => {
        Main.overview.show();
        await until('overview', () => Main.overview.visible && idle());
        await shot('overview');
        Main.overview.hide();
        await until('desktop', () => !Main.overview.visible);
    });
    await during('application menu', async () => {
        Main.overview.showApps();
        await until('application menu', () => Main.overview.visible && idle());
        Main.overview.hide();
        await until('desktop', () => !Main.overview.visible);
    });
    for (const total of [1, 2]) {
        await during(`window ${total} opened`, async () => {
            await createTestWindow({width: 400, height: 500});
            await waitTestWindows();
            // The actor exists before its first frame.
            await until('painted window', () => windows().length === total && frames > 3);
        });
    }
    // GNOME keeps one empty workspace at the end and removes the others, so only a
    // second window can fill a second workspace and add a third one.
    const [, window] = windows();
    for (const [index, total] of [[1, 3], [0, 2]]) {
        await during(`window moved to workspace ${index + 1}`, async () => {
            window.change_workspace_by_index(index, true);
            spaces.get_workspace_by_index(index).activate_with_focus(window, global.get_current_time());
            await until(`${total} workspaces`, () => spaces.get_active_workspace_index() === index &&
                spaces.n_workspaces === total, () => `${spaces.get_active_workspace_index() + 1} of ${spaces.n_workspaces}`);
        });
    }
    await during('windows closed', async () => {
        await destroyTestWindows();
        await until('no windows', () => windows().length === 0);
    });
    const status = ['keyboard', 'a11y', 'quickSettings'].map(role => Main.panel.statusArea[role].container)
        .filter(c => tracked.has(c)).reduce((n, c) => n + 1 + icons(c).length, 0);
    const locked = await during('locked', async () => {
        Main.screenShield.lock(true);
        await until('lock', () => Main.sessionMode.isLocked);
        await sleep(800 * PATIENCE);
        // GNOME fades to black until the screen is touched.
        Main.screenShield._wakeUpScreen();
        await sleep(800 * PATIENCE);
        await shot('locked');
    });
    must(locked >= status, `only ${locked} of ${status} status items were shown on the lock screen`);
    await during('unlocked', async () => {
        Main.screenShield.deactivate(true);
        await until('unlock', () => !Main.sessionMode.isLocked && !Main.screenShield.active);
    });
    global.stage.disconnect(id);
    await sleep(1000);
    print('  the frames are checked');
    must(problems.size === 0, `${problems.size} problems\n${[...problems].slice(0, 12).join('\n')}`);
    print(`OK: ${tracked.size} panel items and the background never changed, the icons are real`);
}
const problems = new Set();

async function shot(name, height = Main.panel.height + 8) {
    const dir = GLib.getenv('SPACEWAR_SHOTS');
    if (!dir)
        return;
    const stream = Gio.File.new_for_path(`${dir}/${name}.png`).replace(null, false, Gio.FileCreateFlags.NONE, null);
    await new Shell.Screenshot().screenshot_area(0, 0, global.screen_width, height, stream);
    stream.close(null);
}

// The look: every size and side from the specification, nothing cut off or overlapping.
async function look() {
    const {statusArea} = Main.panel;
    await until('indicators', () => statusArea.quickSettings._system);
    global.context.unsafe_mode = false;
    Main.overview.hide();
    await until('desktop', () => !Main.overview.visible);
    // The settings remember the extension from the previous case.
    Main.extensionManager.disableExtension(UUID);
    await until('disable', () => !Main.extensionManager.lookup(UUID).stateObj?._active);
    await sleep(500);
    must(center.get_n_children() === 1 && left.get_n_children() === 1, 'the panel is not stock at the start');
    const before = stock();

    must(Main.extensionManager.enableExtension(UUID), 'cannot enable the extension');
    await until('extension', () => Main.extensionManager.lookup(UUID)?.stateObj?._layoutKey);
    const ext = Main.extensionManager.lookup(UUID).stateObj;
    await createTestWindow({width: 300, height: 300});
    await waitTestWindows();
    await until('application name', () => ext._app.visible);
    must(ext._appName.text === ext._target.get_name(), 'wrong application name');

    const named = () => ({
        recent: ext._recent, name: ext._app.visible ? ext._app : null, touch: ext._panel, lock: ext._lock,
        recording: statusArea.screenRecording, layout: statusArea.keyboard, a11y: statusArea.a11y, status: statusArea.quickSettings, clock: statusArea.dateMenu,
    });
    // Visible items from left to right with their edges.
    const shown = () => Object.entries(named()).filter(([, a]) => a?.mapped && (a.container ?? a).translation_x === 0)
        .map(([name, a]) => [name, ...box(a)]).sort((a, b) => a[1] - b[1]);
    const fits = (what, from, to) => {
        const items = shown();
        let end = from;
        for (const [name, x, , w, h] of items) {
            must(x >= end - 0.01, `${what}: ${name} starts at ${x}, before ${end}`);
            must(h === 44, `${what}: ${name} is ${h} high`);
            must(!['recent', 'touch', 'lock'].includes(name) || w === 44, `${what}: ${name} is ${w} wide`);
            end = x + w;
        }
        must(end <= to + 0.01, `${what}: ends at ${end}, limit ${to}`);
        for (const [name, order] of [['recent', 0], ['clock', items.length - 1]])
            must(items[order][0] === name, `${what}: ${name} is not at its end`);
        print(`  ${what}: ${items.map(([n, x, , w]) => `${n} ${Math.round(x)}+${Math.round(w)}`).join(', ')}`);
    };
    const names = ['Файлы', 'Очень длинное имя приложения для проверки', ''];
    const setName = name => {
        ext._appName.text = name;
        ext._app.visible = name !== '';
    };
    const others = () => JSON.stringify(shown().filter(([n]) => n !== 'name'));

    for (const [what, scale, rotation] of [['540x1200', 2, 0], ['720x1600', 1.5, 0], ['1200x540-camera-right', 2, 1],
        ['1200x540-camera-left', 2, 3], ['1600x720-camera-right', 1.5, 1], ['1600x720-camera-left', 1.5, 3]]) {
        await display(scale, rotation);
        const {width, height} = Main.layoutManager.primaryMonitor;
        const edge = Math.ceil(CAMERA.bottom / scale);
        const [from, to] = {0: [CAMERA.right / scale, width], 1: [0, width - edge], 3: [edge, width]}[rotation];
        setName(names[0]);
        await sleep(300);
        fits(what, from, to);
        const [, name] = shown();
        must(name[0] === 'name' && name[1] === box(ext._recent)[0] + 44, `${what}: the name is not next to Recents`);
        const still = others();
        for (const name of [...names, names[0]]) {
            setName(name);
            await sleep(200);
            must(others() === still, `${what}: the name ${name} moved the others`);
        }
        await shot(what, height);
    }
    print('OK 1: every size and both camera sides');

    await display(2, 0);
    setName(names[1]);
    await sleep(400);
    must(ext._appName.clutter_text.get_layout().is_ellipsized(), 'a long name is not shortened');
    await shot('540x1200-long-name', 1200);
    // A running recording needs its stop button even on the narrow panel.
    statusArea.screenRecording.container.show();
    statusArea.screenRecording.show();
    await sleep(400);
    fits('540x1200 while recording', CAMERA.right / 2, 540);
    must(statusArea.screenRecording.container.translation_x === 0, 'the recording indicator is hidden');
    statusArea.screenRecording.hide();
    await sleep(400);

    await display(1.5, 0);
    setName(names[0]);
    for (const [name, button] of [['app-menu', ext._app], ['calendar', statusArea.dateMenu], ['quick-settings', statusArea.quickSettings]]) {
        button.menu.open(false);
        await sleep(500);
        const [x, , w] = box(button.menu.actor);
        must(x >= 0 && x + w <= 720.01, `${name} is cut off: ${x}+${w}`);
        const color = button.get_theme_node().get_background_color().to_string();
        must(color === '#4b4170ff', `${name}: open button is ${color}`);
        await shot(name, 1600);
        button.menu.close(false);
        await sleep(300);
    }
    // The states of network, sound and battery, like in the approved preview.
    const quick = statusArea.quickSettings;
    const set = (name, path, iface, values) => new Promise((resolve, reject) => Gio.DBus.system.call(name, path,
        'org.freedesktop.DBus.Mock', 'UpdateProperties', new GLib.Variant('(sa{sv})', [iface, values]),
        null, Gio.DBusCallFlags.NONE, 8000, null, (bus, result) => {
            try { resolve(bus.call_finish(result)); } catch (e) { reject(e); }
        }));
    const view = ext._status;
    const picture = actor => actor.gicon.get_file().get_basename().replace(/^spacewar-|-symbolic\.svg$/g, '');
    const modem = async (state, bits, quality, text, weak) => {
        await set('org.freedesktop.ModemManager1', '/org/freedesktop/ModemManager1/Modem/0', 'org.freedesktop.ModemManager1.Modem', {
            State: new GLib.Variant('i', state), AccessTechnologies: new GLib.Variant('u', bits),
            SignalQuality: new GLib.Variant('(ub)', [quality, true]),
        });
        await until(`network ${text}`, () => view._text.text === text && view._text.has_style_class_name('spacewar-weak') === weak);
        const color = view._text.get_theme_node().get_foreground_color().to_string();
        must(color === (weak ? '#a79fc6ff' : '#ffffffff'), `${text} is ${color}`);
    };
    const battery = async (percent, state, icon, low = false) => {
        await set('org.freedesktop.UPower', '/org/freedesktop/UPower/devices/DisplayDevice', 'org.freedesktop.UPower.Device',
            {Percentage: new GLib.Variant('d', percent), State: new GLib.Variant('u', state)});
        await until(`battery ${percent}`, () => view._label.text === `${percent}%`);
        // Shell has set its own icon for this change by now. Ours stays.
        must(picture(view._battery) === icon && view._battery.mapped, `battery ${percent}: ${picture(view._battery)}`);
        must(!quick._system.mapped, 'the stock battery is back');
        for (const actor of [view._battery, view._label]) {
            const color = actor.get_theme_node().get_foreground_color().to_string();
            must(color === (low ? '#ffb4abff' : '#ffffffff'), `battery ${percent} is ${color}`);
        }
    };
    const wifi = async level => {
        const icon = quick._network._primaryIndicator;
        quick._network.visible = level !== '';
        icon.set({icon_name: `network-wireless-signal-${level}-symbolic`, visible: level !== ''});
        must(view._wifi.visible === (level !== '') && view._text.visible === (level === ''), `Wi-Fi ${level}`);
    };
    const {icon_name, visible} = quick._volumeOutput._indicator;
    const mute = on => {
        quick._volumeOutput._indicator.set({icon_name: `audio-volume-${on ? 'muted' : 'high'}-symbolic`, visible: true});
        must(view._muted.visible === on && !quick._volumeOutput.mapped, `mute ${on}`);
    };
    const row = async name => {
        setName(names[0]);
        statusArea.dateMenu._clockDisplay.text = '22:14';
        await sleep(400);
        await shot(name, Main.panel.height);
    };
    const [LTE, NR, HSPA] = [1 << 14, 1 << 15, 1 << 9];
    must(quick._network && !quick._network.mapped, 'the stock network indicator is still shown');

    await display(2, 0);
    setName(names[0]);
    await sleep(300);
    const at74 = others();
    for (const [bits, text] of [[LTE | NR, '5G'], [HSPA, '3G'], [2, '2G'], [LTE, 'LTE']]) {
        await modem(11, bits, 80, text, false);
        must(others() === at74, `${text} moved the panel`);
    }
    await modem(3, 0, 0, '—', true);
    must(others() === at74, 'no network moved the panel');
    await modem(11, LTE, 80, 'LTE', false);
    const dot = statusArea.dateMenu._indicator;
    for (const visible of [true, false]) {
        dot.visible = visible;
        await sleep(200);
        must(others() === at74, `the notification dot ${visible} moved the panel`);
        if (visible)
            await row('row-notification');
    }

    await row('row-1-sketch');
    await wifi('good');
    await battery(42, 1, 'battery-charging');
    must(others() === at74, 'Wi-Fi or charging moved the panel');
    await row('row-2-wifi-charging');
    await wifi('');
    await battery(42, 2, 'battery-40');
    await modem(11, LTE, 20, 'LTE', true);
    await battery(100, 4, 'battery-100');
    mute(true);
    await row('row-3-muted-weak');
    must(!ext._appName.clutter_text.get_layout().is_ellipsized(), 'the short name of the sketch does not fit');
    // The widest state has to fit everywhere.
    for (const [scale, rotation] of [[2, 0], [1.5, 0], [2, 1], [1.5, 3]]) {
        const exact = await display(scale, rotation);
        const {width, height} = Main.layoutManager.primaryMonitor;
        const edge = Math.ceil(CAMERA.bottom / exact);
        setName(names[0]);
        await sleep(300);
        const [from, to] = {0: [CAMERA.right / exact, width], 1: [0, width - edge], 3: [edge, width]}[rotation];
        fits(`${width}x${height} widest status`, from, to);
        await row(`widest-${width}x${height}`);
    }
    await display(2, 0);
    mute(false);
    await modem(11, LTE, 80, 'LTE', false);
    await wifi('weak');
    await battery(9, 2, 'battery-10', true);
    await row('row-4-low');
    await battery(9, 1, 'battery-charging');
    await wifi('');
    await battery(74, 2, 'battery-70');
    await sleep(300);
    must(others() === at74, `the panel did not return to its place\n${at74}\n${others()}`);
    print('  status: LTE, 5G, 3G, 2G, none, weak, Wi-Fi, mute, 9, 42, 74, 100% and charging');

    // The widest window on every other size.
    for (const [scale, rotation] of [[2, 0], [2, 1], [2, 3], [1.5, 1], [1.5, 3]]) {
        await display(scale, rotation);
        statusArea.dateMenu.menu.open(false);
        await sleep(500);
        const {width, height} = Main.layoutManager.primaryMonitor;
        const [x, y, w, h] = box(statusArea.dateMenu.menu.actor);
        must(x >= 0 && x + w <= width + 0.01 && y + h <= height + 0.01,
            `calendar at ${width}x${height} is cut off: ${x}+${w}, ${y}+${h}`);
        await shot(`calendar-${width}x${height}-${rotation}`, height);
        statusArea.dateMenu.menu.close(false);
        await sleep(300);
    }
    await display(1.5, 0);
    const windows = () => global.get_window_actors().filter(a => a.meta_window.get_window_type() === Meta.WindowType.NORMAL);
    quick._volumeOutput._indicator.set({icon_name, visible});
    // GNOME's helper quits by itself after 30 seconds, together with its window.
    if (windows().length === 0) {
        _spawnPerfHelper();
        await until('test helper', () => Gio.DBus.session.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
            'org.freedesktop.DBus', 'NameHasOwner', new GLib.Variant('(s)', ['org.gnome.Shell.PerfHelper']),
            null, Gio.DBusCallFlags.NONE, 2000, null).deepUnpack()[0]);
        await createTestWindow({width: 300, height: 300});
        await waitTestWindows();
    }
    await until('application', () => ext._target);
    ext._app.menu.open(false);
    must(ext._newWindow.visible === ext._target.can_open_new_window(), 'wrong New window item');
    ext._app.menu._getMenuItems().at(-1).activate(Clutter.get_current_event());
    await until('quit', () => windows().length === 0);
    await until('empty name', () => !ext._app.visible);
    print('OK 2: names, menus and quitting an application');

    await display(2, 0);
    Main.extensionManager.disableExtension(UUID);
    await until('disable', () => !ext._active);
    await sleep(400);
    let size;
    for (let i = 0; i < 10; i++) {
        must(stock() === before, `cycle ${i}: the stock panel was not restored\n${before}\n${stock()}`);
        size ??= count(Main.layoutManager.uiGroup);
        must(count(Main.layoutManager.uiGroup) === size, `cycle ${i}: ${size} actors became ${count(Main.layoutManager.uiGroup)}`);
        Main.extensionManager.enableExtension(UUID);
        await until('enable', () => ext._active && ext._layoutKey);
        await sleep(200);
        fits(`enabled again ${i + 1}`, CAMERA.right / 2, 540);
        Main.extensionManager.disableExtension(UUID);
        await until('disable', () => !ext._active);
        await sleep(300);
    }
    print(`OK 3: 10 times off and on, the stock panel comes back, ${size} actors`);
}

// The on-screen keyboard: real touches on every size, compared with the specification.
async function keyboard() {
    const Purpose = Clutter.InputContentPurpose;
    Main.overview.hide();
    await until('desktop', () => !Main.overview.visible);
    const sources = new Gio.Settings({schema_id: 'org.gnome.desktop.input-sources'});
    sources.set_value('sources', new GLib.Variant('a(ss)', [['xkb', 'ru'], ['xkb', 'us']]));
    new Gio.Settings({schema_id: 'org.gnome.desktop.a11y.applications'}).set_boolean('screen-keyboard-enabled', true);
    await until('keyboard', () => Main.keyboard.keyboardActor);
    Main.extensionManager.disableExtension(UUID);
    await until('disable', () => !Main.extensionManager.lookup(UUID).stateObj?._active);
    await display(2, 0);
    const actor = Main.keyboard.keyboardActor;
    const controller = actor._keyboardController;
    const manager = controller._inputSourceManager;
    const language = async id => {
        const source = Object.values(manager.inputSources).find(i => i.xkbId === id);
        must(source, `no input source ${id}`);
        source.activate(false);
        await until(`language ${id}`, () => controller.getCurrentGroup() === id);
        await sleep(200);
    };
    const field = async purpose => {
        controller._purpose = purpose;
        controller.emit('purpose-changed', purpose);
        await sleep(200);
    };
    const open = async () => {
        Main.keyboard.open(Main.layoutManager.focusIndex);
        await until('open', () => Main.keyboard.visible && actor.translation_y === -actor.height && !actor.get_transition('translation-y'));
        await sleep(150);
    };
    const close = async () => {
        Main.keyboard.close();
        await until('close', () => !Main.keyboard.visible && !Main.layoutManager.keyboardBox.visible);
    };
    await language('ru');

    // Shell fills the emoji page and loads the icons when they are first needed.
    const lazy = a => a === actor._emojiSelection || a instanceof St.Icon;
    const tree = a => [a.constructor.name, a.style_class, a.visible, lazy(a) ? [] : a.get_children().map(tree)];
    const HOOKS = ['_addRowKeys', '_updateLayout', '_updateKeys', '_relayout', '_setActiveLevel', 'close', 'open', 'gestureActivate'];
    // Everything disable() has to give back, with the size of the keys.
    const stockKeyboard = async () => {
        await open();
        const state = JSON.stringify([tree(actor), box(actor), actor.x_align, actor.translation_x,
            HOOKS.filter(name => Object.hasOwn(actor, name)), Object.hasOwn(actor._aspectContainer, 'setRatio'),
            ['commit', 'keyvalPress', 'keyvalRelease'].map(name => controller[name].name),
            actor._currentPage.get_children().map(box)]);
        await close();
        return state;
    };
    await stockKeyboard();
    const before = await stockKeyboard();

    const enable = async () => {
        must(Main.extensionManager.enableExtension(UUID), 'cannot enable the extension');
        await until('extension', () => Main.extensionManager.lookup(UUID)?.stateObj?._layoutKey);
        await until('own keyboard', () => Main.extensionManager.lookup(UUID).stateObj._keys);
        await sleep(300);
    };
    await enable();
    const ext = Main.extensionManager.lookup(UUID).stateObj;
    await createTestWindow({width: 300, height: 300});
    await waitTestWindows();

    const under = (a, ok) => [...a.visible && ok(a) ? [a] : [], ...a.visible ? a.get_children().flatMap(c => under(c, ok)) : []];
    const buttons = () => under(actor, a => a instanceof St.Button && a.has_style_class_name('keyboard-key'));
    const texts = b => under(b, a => a instanceof St.Label || a instanceof Clutter.Text).map(a => a.text);
    const find = name => {
        const found = buttons().find(b => b.accessible_name === name || texts(b)[0] === name);
        must(found, `no key ${name} among ${buttons().map(b => texts(b)[0] ?? b.accessible_name)}`);
        return found;
    };
    const special = icon => {
        const found = buttons().find(b => b.child instanceof St.Icon &&
            b.child.gicon?.get_file?.().get_basename() === `spacewar-${icon}-symbolic.svg`);
        must(found, `no key with the icon ${icon}`);
        return found;
    };
    const touch = Clutter.get_default_backend().get_default_seat().create_virtual_device(Clutter.InputDeviceType.TOUCHSCREEN_DEVICE);
    const now = () => GLib.get_monotonic_time();
    const press = async (target, hold = 60) => {
        const [x, y, w, h] = box(target);
        touch.notify_touch_down(now(), 0, x + w / 2, y + h / 2);
        await sleep(hold);
        touch.notify_touch_up(now(), 0);
        await sleep(120);
    };

    // One run shows every fault.
    const faults = [];
    const note = (ok, message) => {
        if (!ok) {
            faults.push(message);
            print(`  fault: ${message}`);
        }
    };
    // The keyboard is inside the screen and clear of the camera, keys do not overlap.
    const check = (what, rotation, scale) => {
        const {width, height} = Main.layoutManager.primaryMonitor;
        const landscape = width > height;
        const edge = landscape ? Math.ceil(CAMERA.bottom / scale) : 0;
        const [from, to] = [rotation === 3 ? edge : 0, rotation === 1 ? width - edge : width];
        const [x, y, w, h] = box(actor);
        note(x === from && x + w === to, `${what}: keyboard ${x}+${w}, expected ${from}-${to}`);
        note(h === Math.round(height * (landscape ? 0.42 : 0.34)) && y + h === height, `${what}: keyboard at ${y}, ${h} high`);
        const all = buttons().map(b => [texts(b)[0] ?? b.accessible_name ?? 'icon', ...box(b)]);
        let low = Infinity;
        all.forEach(([name, kx, ky, kw, kh], i) => {
            note(kx >= from && kx + kw <= to && ky >= y && ky + kh <= height, `${what}: ${name} is outside: ${[kx, ky, kw, kh]}`);
            note(kw >= 24, `${what}: ${name} is ${kw} wide`);
            low = Math.min(low, kh);
            for (const [other, ox, oy, ow, oh] of all.slice(i + 1)) {
                note(kx + kw <= ox + 0.01 || ox + ow <= kx + 0.01 || ky + kh <= oy + 0.01 || oy + oh <= ky + 0.01,
                    `${what}: ${name} overlaps ${other}`);
            }
        });
        note(low >= 44, `${what}: a key is ${low} high`);
        for (const b of buttons()) {
            for (const t of under(b, a => a instanceof Clutter.Text))
                note(!t.get_layout().is_ellipsized(), `${what}: ${t.text} is cut off`);
        }
        print(`  ${what}: ${all.length} keys, ${Math.round(w)}x${Math.round(h)}, lowest ${low}`);
    };

    const SIZES = [['540x1200', 2, 0], ['720x1600', 1.5, 0], ['1200x540-camera-right', 2, 1], ['1200x540-camera-left', 2, 3],
        ['1600x720-camera-right', 1.5, 1], ['1600x720-camera-left', 1.5, 3]];
    for (const [what, scale, rotation] of SIZES) {
        const exact = await display(scale, rotation);
        const {height} = Main.layoutManager.primaryMonitor;
        const view = async name => {
            await shot(`keyboard-${what}-${name}`, height);
            check(`${what} ${name}`, rotation, exact);
        };
        await language('ru');
        await open();
        await view('ru');
        if (rotation === 0) {
            await press(find('Ctrl, Esc, стрелки'));
            await view('ru-keys');
        }
        await press(find('F1'));
        await view('function');
        await press(find('‹'));
        await field(Purpose.TERMINAL);
        await view('ru-terminal');
        await language('us');
        await view('us-terminal');
        await field(Purpose.NORMAL);
        await view('us');
        await press(special('shift'));
        must(texts(find('Q')).includes('Q'), 'no capitals');
        await press(find('?123'));
        await view('symbols');
        await close();
    }
    print('OK 1: every size, both camera sides, both languages, terminal and function keys');

    // What the keys send. The virtual device is the last step before the application.
    await display(2, 0);
    await language('ru');
    const device = controller._virtualDevice;
    let sent = [];
    controller._virtualDevice = {notify_keyval: (_time, keyval, state) => {
        sent.push((state === Clutter.KeyState.PRESSED ? '+' : '-') + Clutter.keyval_name(keyval));
    }};
    const typed = async (what, expected, ...actions) => {
        sent = [];
        for (const action of actions)
            await action();
        await sleep(200);
        note(sent.join(' ') === expected, `${what}: sent "${sent.join(' ')}", expected "${expected}"`);
    };
    const tap = name => () => press(find(name));
    const hold = (name, variant) => async () => {
        const key = find(name).get_parent();
        await press(key.keyButton, 700);
        await until(`variants of ${name}`, () => key._boxPointer?.visible);
        await sleep(400);
        if (variant === 'ё')
            await shot(`keyboard-popup-${Main.layoutManager.primaryMonitor.width}`, Main.layoutManager.primaryMonitor.height);
        await press(key._extendedKeyboard.get_children().find(c => c.extendedKey === variant));
        await sleep(300);
    };
    const one = name => `+${name} -${name}`;
    try {
        await open();
        await typed('ъ', one('Cyrillic_hardsign'), tap('ъ'));
        await typed('ё', one('Cyrillic_io'), hold('е', 'ё'));
        await typed('digits', `${one('1')} ${one('0')}`, tap('1'), tap('0'));
        await typed('Shift', `${one('Cyrillic_A')} ${one('Cyrillic_a')}`, () => press(special('shift')), tap('А'), tap('а'));
        await typed('Enter', one('Return'), () => press(special('enter')));
        await tap('Ctrl, Esc, стрелки')();
        await typed('arrows', ['Left', 'Down', 'Up', 'Right'].map(one).join(' '), ...['left', 'down', 'up', 'right'].map(n => () => press(special(n))));
        await typed('Ctrl+C', '+Control_L +c -c -Control_L', tap('Ctrl'), tap('с'));
        must(!find('Ctrl').checked, 'Ctrl stays latched');
        await typed('Ctrl+Shift+C', '+Control_L +Shift_L +c -c -Shift_L -Control_L', tap('Ctrl'), () => press(special('shift')), tap('С'));
        await typed('F5', one('F5'), tap('F1'), tap('F5'));
        await typed('Alt+F4', '+Alt_L +F4 -F4 -Alt_L', tap('‹'), tap('Alt'), tap('F1'), tap('F4'));
        await close();
        await display(2, 1);
        await open();
        await typed('ё in landscape', one('Cyrillic_io'), hold('е', 'ё'));
        await typed('ъ in landscape', one('Cyrillic_hardsign'), tap('ъ'));
        await typed('digits in landscape', `${one('5')} ${one('equal')}`, hold('е', '5'), hold('ъ', '='));
        await typed('navigation', ['Escape', 'Delete', 'Page_Up', 'End'].map(one).join(' '), tap('Esc'), tap('Del'), tap('PgUp'), tap('End'));
        await typed('Ctrl+C in landscape', '+Control_L +c -c -Control_L', tap('Ctrl'), tap('с'));
        await press(special('hide'));
        await until('hide key', () => !Main.keyboard.visible);
    } finally {
        controller._virtualDevice = device;
    }
    print('OK 2: ё, ъ, digits, Shift, Ctrl+C, arrows, F5 and Alt+F4 in both orientations');

    // Rotation with the open keyboard.
    await open();
    for (const [what, scale, rotation] of [SIZES[0], SIZES[3], SIZES[1], SIZES[2]]) {
        const exact = await display(scale, rotation);
        check(`turned to ${what}`, rotation, exact);
    }
    // The first row of emoji: how many, how wide, and only on the background of the keyboard.
    const emoji = (what, columns) => {
        const keys = actor._emojiSelection._emojiPager._panel.get_children().filter(c => c.keyButton);
        const row = keys.filter(k => box(k)[1] === box(keys[0])[1]);
        note(row.length === columns && box(row[0].keyButton)[2] >= 32, `${what}: ${row.length} emoji, ${box(row[0].keyButton)[2]} wide`);
        const color = row[1].keyButton.get_theme_node().get_background_color();
        note(color.alpha === 0, `${what}: emoji on ${color.to_string()}`);
    };
    await press(special('emoji'));
    await sleep(300);
    emoji('landscape', 20);
    await shot('keyboard-emoji-landscape', Main.layoutManager.primaryMonitor.height);
    await display(2, 0);
    emoji('turned to portrait', 10);
    await display(1.5, 1);
    must(actor._emojiSelection.visible && actor._emojiSelection.width > 400, `emoji page is ${actor._emojiSelection.width} wide`);
    await close();
    await display(2, 0);
    await open();
    await press(special('emoji'));
    await sleep(300);
    emoji('portrait', 10);
    await shot('keyboard-emoji-portrait', 1200);
    await close();
    await field(Purpose.DIGITS);
    await open();
    await shot('keyboard-digits', 1200);
    must(!actor._currentPage.spacewarRows, 'the digits layout was replaced');
    await close();
    await field(Purpose.NORMAL);
    print('OK 3: rotation with the open keyboard, emoji and digits');

    await open();
    await close();
    const size = () => [count(Main.layoutManager.uiGroup), Main.layoutManager._trackedActors.length];
    const [actors, tracked] = size();
    for (let i = 0; i < 20; i++) {
        await open();
        await close();
    }
    must(`${size()}` === `${[actors, tracked]}`, `20 openings: ${[actors, tracked]} became ${size()}`);
    print(`OK 4: 20 openings, ${actors} actors`);

    for (let i = 0; i < 10; i++) {
        Main.extensionManager.disableExtension(UUID);
        await until('disable', () => !ext._active);
        await sleep(300);
        const state = await stockKeyboard();
        must(state === before, `cycle ${i}: the stock keyboard was not restored\n${before}\n${state}`);
        await enable();
        await open();
        check(`enabled again ${i + 1}`, 0, 2);
        await close();
    }
    print('OK 5: 10 times off and on, the stock keyboard comes back');

    // The lock screen has the stock keyboard, the user gets ours back.
    await enable();
    const styled = () => Main.keyboard.keyboardActor?.has_style_class_name('spacewar-keyboard') ?? false;
    for (let i = 0; i < 6; i++) {
        Main.screenShield.lock(i % 2 === 0);
        await until('lock', () => Main.sessionMode.isLocked);
        await sleep(500);
        note(!ext._keys && !styled(), `lock ${i + 1}: our keyboard on the lock screen`);
        Main.screenShield.deactivate(i % 2 === 0);
        await until('unlock', () => !Main.sessionMode.isLocked && !Main.screenShield.active);
        await sleep(500);
        note(ext._keys && ext._actor === Main.keyboard.keyboardActor && styled(), `unlock ${i + 1}: the keyboard is stock`);
    }
    Main.keyboard.open(Main.layoutManager.focusIndex);
    await until('open after unlocking', () => Main.keyboard.visible);
    await sleep(500);
    note(ext._keys?._plan && Main.keyboard.keyboardActor._currentPage.spacewarRows?.length === 5, 'other rows after unlocking');
    Main.keyboard.close();
    print('OK 6: 6 locks, stock keyboard on the lock screen, ours after it');
    must(faults.length === 0, `${faults.length} faults`);
    Main.extensionManager.disableExtension(UUID);
    destroyTestWindows();
}

// An old copy in the home directory hides the packaged extension. The packaged
// check must say so although the old code is running.
async function oldCopy() {
    const file = `${GLib.get_user_data_dir()}/gnome-shell/extensions/${UUID}`;
    must(Main.extensionManager.lookup(UUID).path === file, 'the old copy is not the loaded one');
    Gio.Subprocess.new(['/usr/bin/spacewar-touch-copy'], Gio.SubprocessFlags.NONE);
    const found = () => Main.messageTray.getSources().flatMap(s => s.notifications)
        .find(n => n.title === 'Spacewar Touch: старая копия');
    await until('warning', found);
    must(found().body.includes(file), `no path in: ${found().body}`);
    must(GLib.file_test(file, GLib.FileTest.IS_DIR), 'the old copy was deleted');
    print('OK: the old copy is reported with its path and kept');
}

// At 174% the panel ends inside a physical pixel and a maximized window starts at the
// next one. No pixel of the wallpaper may show at that seam, in portrait and both
// landscape orientations.
async function seam() {
    const background = new Gio.Settings({schema_id: 'org.gnome.desktop.background'});
    background.set_string('picture-options', 'none');
    background.set_string('color-shading-type', 'solid');
    background.set_string('primary-color', '#00ff00');
    Main.overview.hide();
    await until('desktop', () => !Main.overview.visible);
    must(Main.extensionManager.enableExtension(UUID), 'cannot enable the extension');
    await until('extension', () => Main.extensionManager.lookup(UUID)?.stateObj?._layoutKey);
    const faults = [];
    for (const [what, rotation] of [['portrait', 0], ['camera-right', 1], ['camera-left', 3]]) {
        const scale = await display(1.74, rotation);
        if (global.get_window_actors().length === 0) {
            _spawnPerfHelper();
            await sleep(1000);
        }
        await createTestWindow({width: 300, height: 300, maximized: true});
        await waitTestWindows();
        await sleep(1500 * PATIENCE);
        const file = `${GLib.getenv('SPACEWAR_SHOTS') || '/tmp'}/seam-${what}.png`;
        const stream = Gio.File.new_for_path(file).replace(null, false, Gio.FileCreateFlags.NONE, null);
        await new Shell.Screenshot().screenshot_area(0, 0, global.screen_width, global.screen_height, stream);
        stream.close(null);
        const image = GdkPixbuf.Pixbuf.new_from_file(file);
        const [width, height, row, channels] = [image.width, image.height, image.rowstride, image.n_channels];
        must(width > global.screen_width, `the screenshot is not in physical pixels: ${width}`);
        const pixels = image.get_pixels();
        // The wallpaper is pure green. A blend with it at the edge counts too.
        const wallpaper = (x, y) => {
            const at = y * row + x * channels;
            return pixels[at + 1] > 90 && pixels[at + 1] > 1.6 * Math.max(pixels[at], pixels[at + 2]);
        };
        const count = (x1, x2, y1, y2) => {
            let found = 0;
            for (let y = Math.max(0, y1); y < Math.min(height, y2); y++) {
                for (let x = Math.max(0, x1); x < Math.min(width, x2); x++)
                    found += wallpaper(x, y) ? 1 : 0;
            }
            return found;
        };
        const edge = Math.ceil(CAMERA.bottom / scale);
        const panel = Math.floor(Main.panel.height * scale);
        const under = count(0, width, panel - 2, panel + 4);
        let side = 0;
        if (rotation) {
            const x = Math.floor((rotation === 1 ? global.screen_width - edge : edge) * scale);
            side = count(x - 3, x + 4, panel + 4, height);
        }
        print(`  ${what}: ${width}x${height}, wallpaper pixels under the panel ${under}, beside the camera ${side}`);
        if (under || side)
            faults.push(`${what}: ${under} under the panel, ${side} beside the camera`);
        await destroyTestWindows();
        await sleep(500);
    }
    must(faults.length === 0, `the wallpaper shows at the seam: ${faults.join('; ')}`);
    Main.extensionManager.disableExtension(UUID);
    await until('disable', () => !Main.extensionManager.lookup(UUID).stateObj?._active);
    must(!global.window_group.get_children().some(c => c.style_class === 'spacewar-seam'),
        'the strip stays after disable');
    print('OK: no wallpaper at the seam in portrait and both landscapes');
}

export const METRICS = {};

export function init() {}

export function finish() {}

// GNOME Shell calls this after its startup and exits when it returns.
let started = false;
export async function run() {
    // It also calls this each time the test helper appears on the bus again.
    if (started)
        await new Promise(() => {});
    started = true;
    await disableHelperAutoExit();
    await sleep(1000);
    const dump = GLib.getenv('SPACEWAR_DUMP');
    if (dump) {
        const [, [[spec, modes]]] = (await call('GetCurrentState', null)).recursiveUnpack();
        GLib.file_set_contents(dump, [...spec, modes.find(m => m[6]['is-current'])[3]].join('\n'));
        return;
    }
    try {
        await ({transitions, look, keyboard, oldCopy, seam}[GLib.getenv('SPACEWAR_CASE')] ?? test)();
        print('SPACEWAR_SHELL_FIT_OK');
    } catch (e) {
        print(`FAIL: ${e.message}\n${e.stack}`);
        throw e;
    }
}

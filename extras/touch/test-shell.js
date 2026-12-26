// SPDX-License-Identifier: MIT
// Runs inside a headless GNOME Shell 48, see test-shell.sh. The extension under test
// is the shipped code; only the device check and the connector name are relaxed.
import Clutter from 'gi://Clutter';
import GdkPixbuf from 'gi://GdkPixbuf';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import GWeather from 'gi://GWeather';
import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as Calendar from 'resource:///org/gnome/shell/ui/calendar.js';
import * as DND from 'resource:///org/gnome/shell/ui/dnd.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as MessageTray from 'resource:///org/gnome/shell/ui/messageTray.js';
import {_spawnPerfHelper, createTestWindow, destroyTestWindows, disableHelperAutoExit, sleep, waitTestWindows} from 'resource:///org/gnome/shell/ui/scripting.js';

const UUID = 'spacewar-touch@spacewar.local';
const DEST = 'org.gnome.Mutter.DisplayConfig';
const PATH = '/org/gnome/Mutter/DisplayConfig';
// For a slow machine: longer waits and slower animations, so that enough frames are painted.
const PATIENCE = Number(GLib.getenv('SPACEWAR_PATIENCE') ?? 1);
const CAMERA = {right: 187.83, bottom: 135.65, y: 68.5};
// Radius of the screen corners in physical pixels.
const CORNER = 107;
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
    // The panel slides into its new place after a rotation: measured once it is there.
    await until('the panel in its place', () => Main.panel.translation_y === 0);
    return exact;
}

// The bounding box on the screen, also of a turned actor.
const box = a => {
    const r = a.get_transformed_extents();
    const [x, y, w, h] = [r.get_x(), r.get_y(), r.get_width(), r.get_height()];
    return [x, y, w, h].map(v => Math.round(v * 100) / 100);
};
// Height the panel takes at the top: on its side in landscape it takes none, menus and
// the lock screen keep the place below the 44 high landscape panel.
const onSide = () => Main.panel.has_style_class_name('spacewar-side');
const barHeight = () => onSide() ? 44 : Main.panel.height;
// Icons and texts of the panel with their centres on the screen. The application name is
// left out: beside the camera its icon takes its place.
const marks = ext => {
    const found = [];
    const walk = actor => {
        if (!actor.visible || actor === ext._app || actor.translation_x)
            return;
        if (actor instanceof St.Icon || actor instanceof St.Label) {
            const [x, y, w, h] = box(actor);
            if (actor.width > 0 && actor.height > 0)
                found.push({x: x + w / 2, y: y + h / 2, box: [x, y, w, h], actor});
        } else {
            actor.get_children().forEach(walk);
        }
    };
    walk(Main.panel);
    return found;
};
// The same place of the phone as in portrait, upright, inside the camera strip.
function checkSide(ext, portrait, rotation, edge) {
    const {width, height} = Main.layoutManager.primaryMonitor;
    const found = marks(ext);
    must(found.length === portrait.length && found.length >= 5, `${found.length} marks on the side, ${portrait.length} in portrait`);
    found.forEach((m, i) => {
        const [x, y] = rotation === 1 ? [width - portrait[i].y, portrait[i].x] : [portrait[i].y, height - portrait[i].x];
        must(Math.abs(m.x - x) <= 2 && Math.abs(m.y - y) <= 2, `turned ${rotation}: mark ${i} at ${[m.x, m.y]}, expected ${[x, y]}`);
        let angle = 0;
        for (let a = m.actor; a; a = a.get_parent())
            angle += a.rotation_angle_z;
        must(angle === 0, `turned ${rotation}: mark ${i} is turned by ${angle}`);
        const [bx, by, bw, bh] = m.box;
        const from = rotation === 1 ? width - edge : 0;
        must(bx >= from - 0.5 && bx + bw <= from + edge + 0.5 && by >= -0.5 && by + bh <= height + 0.5,
            `turned ${rotation}: mark ${i} at ${m.box} leaves the strip`);
        // Actors are as high as the panel was across, what is drawn is about as high as
        // wide and at most 20: these squares around the centres must not touch.
        const tall = k => Math.min(k.box[2], k.box[3], 20);
        for (const other of found.slice(i + 1)) {
            must(Math.abs(m.y - other.y) >= (tall(m) + tall(other)) / 2 || Math.abs(m.x - other.x) >= (m.box[2] + other.box[2]) / 2,
                `turned ${rotation}: ${m.box} overlaps ${other.box}`);
        }
    });
}
// A box on the screen in the coordinates of the panel: along it from its camera end.
const alongBar = ([x, y, w, h]) => {
    if (!onSide())
        return [x, y, w, h];
    const {width, height} = Main.layoutManager.primaryMonitor;
    return Main.layoutManager.panelBox.rotation_angle_z > 0 ? [y, width - x - w, h, w] : [height - y - h, x, h, w];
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

    await display(1.5, 0);
    await sleep(300);
    const portrait = marks(ext).map(({x, y}) => ({x, y}));
    for (const rotation of [1, 2, 3, 0]) {
        await display(1.5, rotation);
        await sleep(300);
        const {width, height} = Main.layoutManager.primaryMonitor;
        const edge = Math.ceil(CAMERA.bottom / 1.5);
        const [x, y, w, h] = workArea();
        const camera = Math.ceil(CAMERA.right / 1.5);
        if (rotation === 1) {
            must(x === 0 && y === 0 && w === width - edge && h === height, `right strut ${workArea()}`);
            must(left.get_children().find(c => c.visible) === inset && inset.width === camera, 'camera end, right');
            must(box(inset)[1] === 0 && box(inset)[0] >= width - edge - 0.5, `inset not at the camera ${box(inset)}`);
            checkSide(ext, portrait, rotation, edge);
        } else if (rotation === 2) {
            must(!inset.visible && workArea()[1] + h === height - edge, `bottom strut ${workArea()}`);
        } else if (rotation === 3) {
            must(x === edge && y === 0 && w === width - edge && h === height, `left strut ${workArea()}`);
            must(left.get_children().find(c => c.visible) === inset && inset.width === camera, 'camera end, left');
            must(Math.abs(box(inset)[1] + box(inset)[3] - height) <= 0.5 && box(inset)[0] < edge, `inset not at the camera ${box(inset)}`);
            checkSide(ext, portrait, rotation, edge);
        }
        if (rotation)
            must(Main.panel.height === (rotation === 2 ? 44 : edge), `landscape panel height ${Main.panel.height}`);
        must(ext._strut.has_style_class_name('spacewar-camera-strip') === (rotation === 2), 'camera strip');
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
        must(ext._signals.length === 0 && !ext._commitWrapper && !ext._handle, 'user hooks on the lock screen');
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
        .map(([name, a]) => [name, ...alongBar(box(a))]).sort((a, b) => a[1] - b[1]);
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
        const [from, to] = {0: [CAMERA.right / scale, width], 1: [CAMERA.right / scale, Main.layoutManager.primaryMonitor.height],
            3: [CAMERA.right / scale, Main.layoutManager.primaryMonitor.height]}[rotation];
        setName(names[0]);
        await sleep(300);
        fits(what, from, to);
        const [, name] = shown();
        must(name[0] === 'name' && Math.abs(name[1] - alongBar(box(ext._recent))[0] - 44) < 0.05, `${what}: the name is not next to Recents`);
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
        must(color === '#4a2149ff', `${name}: open button is ${color}`);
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
        must(color === (weak ? '#bf98b6ff' : '#ffffffff'), `${text} is ${color}`);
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
        const [from, to] = {0: [CAMERA.right / exact, width], 1: [CAMERA.right / exact, Main.layoutManager.primaryMonitor.height],
            3: [CAMERA.right / exact, Main.layoutManager.primaryMonitor.height]}[rotation];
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

    // The widest window on every other size. The open clock is a rounded button, the
    // corner of the screen must not cut it.
    for (const [scale, rotation] of [[2, 0], [2, 1], [2, 3], [1.74, 0], [1.74, 1], [1.74, 3], [1.5, 1], [1.5, 3]]) {
        const exact = await display(scale, rotation);
        statusArea.dateMenu.menu.open(false);
        await sleep(500);
        const {width, height} = Main.layoutManager.primaryMonitor;
        const [bx, by, bw] = alongBar(box(statusArea.dateMenu));
        const length = onSide() ? height : width;
        const round = statusArea.dateMenu.get_theme_node().get_border_radius(St.Corner.TOPRIGHT);
        const radius = CORNER / exact;
        // From the center of the screen corner to the center of the button's corner.
        const [dx, dy] = [bx + bw - round - (length - radius), radius - by - round];
        must(round === 12 && (dx <= 0 || dy <= 0 || Math.hypot(dx, dy) <= radius - round + 0.01),
            `${scale} turned ${rotation}: the screen corner cuts the clock at ${bx},${by} ${bw} wide, ` +
            `${length - bx - bw} from the edge`);
        print(`  clock ${scale} turned ${rotation}: ${Math.round(length - bx - bw)} from the edge, ${by} from the top`);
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
    // GNOME's Dash drops the icon of the quit application when it is shown, or some 20 s
    // later: show it now, so that the actor count below does not depend on the timing.
    Main.overview.show();
    await until('overview', () => Main.overview.visible);
    await sleep(1000);
    Main.overview.hide();
    await until('desktop', () => !Main.overview.visible);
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
        await until(`language ${id}`, () => manager.currentSource.xkbId === id);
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

    // Our keyboard stays on the lock screen: the same object there and back, without the
    // keys of the session, and nothing of ours in the way of what is typed.
    await enable();
    const styled = () => Main.keyboard.keyboardActor?.has_style_class_name('spacewar-keyboard') ?? false;
    const wrapped = () => ['commit', 'keyvalPress', 'keyvalRelease']
        .filter(name => Object.hasOwn(Main.keyboard.keyboardActor._keyboardController, name));
    const lock = async () => {
        Main.screenShield.lock(false);
        await until('lock', () => Main.sessionMode.isLocked);
        await sleep(500);
    };
    const unlock = async () => {
        Main.screenShield.deactivate(false);
        await until('unlock', () => !Main.sessionMode.isLocked && !Main.screenShield.active);
        await sleep(500);
    };
    let locks;
    for (let i = 0; i < 20; i++) {
        await lock();
        note(ext._keys && ext._actor === Main.keyboard.keyboardActor && styled(), `lock ${i + 1}: the keyboard is stock`);
        note(wrapped().length === 0, `lock ${i + 1}: our ${wrapped()} on the lock screen`);
        await unlock();
        note(ext._keys && styled() && wrapped().length === 3, `unlock ${i + 1}: ${wrapped()}`);
        // GNOME's unlock dialog leaves a menu behind at each lock, with and without us.
        const now = `${[count(Main.layoutManager.keyboardBox), count(Main.panel),
            Main.layoutManager.uiGroup.get_children().filter(c => !c.style_class?.includes('popup-menu')).length,
            Main.layoutManager._trackedActors.length]}`;
        if (i === 1)
            locks = now;
        else if (i > 1)
            note(now === locks, `lock ${i + 1}: ${locks} actors became ${now}`);
    }
    await open();
    await sleep(500);
    note(ext._keys?._plan && Main.keyboard.keyboardActor._currentPage.spacewarRows?.length === 5, 'other rows after unlocking');
    note(find('Ctrl, Esc, стрелки') && buttons().length > 0, 'no row of the session after unlocking');
    await close();
    print('OK 6: 20 locks, our keyboard there and back, the same actors');

    // The password field of GNOME's unlock dialog. The mock checks no password: what
    // arrives in the field and that Enter activates it is all that can be seen here.
    const prompt = async () => {
        const dialog = Main.screenShield._dialog;
        // GNOME blanks a fresh lock screen until it is touched, the shots need it awake.
        Main.screenShield._wakeUpScreen();
        dialog._showPrompt();
        await until('password field', () => dialog._authPrompt?._entry?.mapped);
        // The mock GDM verifies nobody, so the prompt fails and resets itself over and over,
        // which takes the focus and closes the keyboard. The field is held still instead: it
        // is the keyboard that is tested here, not the check of the password.
        const prompted = dialog._authPrompt;
        prompted.updateSensitivity(true);
        for (const name of ['reset', 'clear', 'updateSensitivity'])
            prompted[name] = () => {};
        await sleep(1000 * PATIENCE);
        const entry = prompted._entry;
        // Focus anew, so that the input method follows.
        global.stage.set_key_focus(null);
        await sleep(200);
        entry.grab_key_focus();
        await until('focus', () => global.stage.key_focus === entry.clutter_text);
        await sleep(300);
        return entry;
    };
    // The keyboard of this moment: the faults below make new ones.
    const show = async () => {
        const a = Main.keyboard.keyboardActor;
        Main.keyboard.open(Main.layoutManager.focusIndex);
        await until('open on the lock screen', () => Main.keyboard.visible && a.translation_y === -a.height &&
            !a.get_transition('translation-y'), () => `${Main.keyboard.visible} ${a.translation_y} ${a.height}`);
        await sleep(300);
    };
    const types = async (what, entry, expected, ...actions) => {
        entry.text = '';
        for (const action of actions)
            await action();
        await sleep(400);
        note(entry.text === expected, `${what}: ${entry.text.length} characters "${entry.text}", expected "${expected}"`);
    };
    // A locked screen's field takes text only once with the mock GDM, with GNOME's own
    // keyboard too. So each check gets a new lock.
    const fresh = async () => {
        await unlock();
        await lock();
        return prompt();
    };
    // Every key of the lock screen is inside the screen, large enough, and none is of the session.
    const lockView = async (what, rotation, scale) => {
        const {width, height} = Main.layoutManager.primaryMonitor;
        check(what, rotation, scale);
        const all = under(actor, () => true);
        const names = buttons().map(b => b.accessible_name ?? texts(b)[0]);
        for (const name of ['Ctrl, Esc, стрелки', 'Control', 'Escape', 'Left', 'page:function'])
            note(!names.includes(name), `${what}: ${name} on the lock screen`);
        note(!all.some(a => a instanceof St.Icon && /emoji/.test(a.gicon?.get_file?.()?.get_basename() ?? a.icon_name ?? '')),
            `${what}: emoji on the lock screen`);
        special('hide');
        special('globe');
        note(names.includes('?123') !== names.includes('ABC'), `${what}: no key to the symbols or back`);
        const entry = Main.screenShield._dialog._authPrompt._entry;
        const [ex, ey, ew, eh] = box(entry);
        const [, ky] = box(actor);
        print(`  ${what}: password field ${Math.round(ey)}-${Math.round(ey + eh)}, keyboard from ${Math.round(ky)}`);
        // Sideways GNOME's own unlock dialog puts the field under any keyboard, the stock one
        // too. The dialog is rebuilt separately.
        note(ex >= 0 && ex + ew <= width && ey >= 0 && (rotation !== 0 || ey + eh <= ky),
            `${what}: the password field is covered`);
        await shot(`lock-keyboard-${what}`, height);
    };
    await display(2, 0);
    await language('us');
    await lock();
    let entry = await prompt();
    await show();
    await lockView('540x1200', 0, 2);
    await types('letters', entry, 'qa1', () => press(find('q')), () => press(find('a')), () => press(find('1')));
    await types('capital', entry, 'Zz', () => press(special('shift')), () => press(find('Z')), () => press(find('z')));
    // No preview of a letter: while a finger is on it, nothing grows and nothing appears.
    const chrome = () => Main.layoutManager.uiGroup.get_children().filter(c => c.visible).length;
    const q = find('q');
    const resting = [chrome(), `${box(q)}`];
    const [qx, qy, qw, qh] = box(q);
    touch.notify_touch_down(now(), 0, qx + qw / 2, qy + qh / 2);
    await sleep(150);
    note(`${[chrome(), `${box(q)}`]}` === `${resting}`, `a pressed letter pops up: ${resting} became ${[chrome(), `${box(q)}`]}`);
    touch.notify_touch_up(now(), 0);
    await sleep(200);
    await types('long press', entry, 'è', hold('e', 'è'));
    // The variants stay after the finger is up, another key closes them and types.
    await types('variants left', entry, 's', async () => {
        const key = find('e').get_parent();
        await press(key.keyButton, 700);
        await sleep(400);
        note(key._boxPointer?.visible, 'the variants closed with the finger up');
        await press(find('s'));
        await sleep(300);
        note(!key._boxPointer?.visible, 'another key left the variants open');
    });
    let activated = 0;
    const id = entry.clutter_text.connect('activate', () => activated++);
    await press(find('q'));
    await press(special('enter'));
    await sleep(300);
    note(activated === 1, `Enter activated the field ${activated} times`);
    entry.clutter_text.disconnect(id);
    print('OK 7: letters, digits, Shift, long press and Enter reach the password field');

    entry = await fresh();
    await show();
    await press(special('hide'));
    await until('hide key on the lock screen', () => !Main.keyboard.visible);
    await show();
    await press(find('?123'));
    await types('symbols', entry, '@', () => press(find('@')));
    await lockView('540x1200-symbols', 0, 2);
    await press(find('ABC'));
    // The globe key and its list work under the grab of the lock screen.
    await press(special('globe'));
    await sleep(500);
    const items = under(Main.layoutManager.uiGroup, a => a.constructor.name === 'PopupMenuItem' && a.mapped)
        .filter(a => under(a, l => l instanceof St.Label && /Russian|Русск/.test(l.text)).length);
    note(items.length === 1, `${items.length} rows for Russian in the list of languages`);
    if (items.length) {
        await press(items[0]);
        await until('Russian on the lock screen', () => controller.getCurrentGroup() === 'ru');
        await sleep(300);
        await types('Russian', entry, 'йё', () => press(find('й')), hold('е', 'ё'));
    }
    await language('us');
    for (const [what, scale, rotation] of SIZES) {
        const exact = await display(scale, rotation);
        entry = await fresh();
        await show();
        await lockView(what, rotation, exact);
        await types(what, entry, 'p', () => press(find('p')));
    }
    await display(2, 1);
    entry = await fresh();
    await show();
    await press(special('hide'));
    await until('hide key in landscape', () => !Main.keyboard.visible);
    await display(2, 0);
    print('OK 8: every size on the lock screen, the hide key, symbols and the other language');

    // A physical keyboard hides ours, as in the session.
    const isKeyboard = ext._isKeyboard;
    entry = await fresh();
    await show();
    ext._isKeyboard = () => true;
    ext._deviceChanged();
    await until('physical keyboard', () => !Main.keyboard.visible);
    Main.keyboard.open(Main.layoutManager.focusIndex);
    await sleep(600);
    note(!Main.keyboard.visible, 'the keyboard opened beside a physical one');
    ext._isKeyboard = isKeyboard;
    ext._deviceChanged();
    await show();
    print('OK 9: a physical keyboard hides ours on the lock screen');

    // A fault in making, laying out or showing our keyboard: the stock one takes over at
    // once and types the password.
    const settings = new Gio.Settings({schema_id: 'org.gnome.desktop.a11y.applications'});
    const renew = async () => {
        const old = Main.keyboard.keyboardActor;
        settings.set_boolean('screen-keyboard-enabled', false);
        // The touches of this test would keep a keyboard for a touch screen.
        Main.keyboard._lastDevice = null;
        Main.keyboard._syncEnabled();
        await until('no keyboard', () => !Main.keyboard.keyboardActor);
        await sleep(300);
        settings.set_boolean('screen-keyboard-enabled', true);
        await until('a new keyboard', () => Main.keyboard.keyboardActor && Main.keyboard.keyboardActor !== old);
        await sleep(500);
    };
    const proto = Object.getPrototypeOf(ext._keys);
    const stock = () => {
        const a = Main.keyboard.keyboardActor;
        const c = a._keyboardController;
        return !a.has_style_class_name('spacewar-keyboard') && !ext._keys && !ext._actor &&
            ['_addRowKeys', '_updateLayout', '_relayout', 'open', 'gestureActivate']
                .every(name => !Object.hasOwn(a, name)) &&
            !Object.hasOwn(a._aspectContainer, 'setRatio') &&
            ['commit', 'keyvalPress', 'keyvalRelease'].every(name => !Object.hasOwn(c, name));
    };
    // The stock keys of the keyboard that is there now.
    const stockKey = label => {
        const found = under(Main.keyboard.keyboardActor,
            a => a instanceof St.Button && a.has_style_class_name('keyboard-key') && a.label === label);
        must(found.length, `no stock key ${label}`);
        return found[0];
    };
    const faultIn = async (what, method, trigger) => {
        await unlock();
        await lock();
        await renew();
        note(ext._keys, `${what}: our keyboard did not come back`);
        const usual = proto[method];
        let thrown = 0;
        proto[method] = () => {
            thrown++;
            throw new Error(`SPACEWAR_INJECTED ${what}`);
        };
        try {
            await trigger();
            await sleep(500);
        } finally {
            proto[method] = usual;
        }
        note(thrown > 0, `${what}: the fault was not reached`);
        const field = await prompt();
        await show();
        note(stock(), `${what}: the keyboard is not stock`);
        const [, y, , h] = box(Main.keyboard.keyboardActor);
        note(y + h === Main.layoutManager.primaryMonitor.height, `${what}: the keyboard is at ${y}, ${h} high`);
        await shot(`lock-fallback-${what}`, Main.layoutManager.primaryMonitor.height);
        await types(what, field, 'qz', () => press(stockKey('q')), () => press(stockKey('z')));
        must(Main.extensionManager.lookup(UUID).stateObj === ext && ext._active, `${what}: the extension stopped`);
    };
    await faultIn('creation', '_build', renew);
    await faultIn('layout', '_addRowKeys', () => language('ru').then(() => language('us')));
    await faultIn('show', '_resize', async () => {
        await close();
        await show();
    });
    await renew();
    note(ext._keys && styled(), 'our keyboard did not come back after the faults');
    print('OK 10: faults in making, layout and showing leave the stock keyboard, which types');

    // Disabled and enabled on the locked screen.
    const before2 = settings.get_boolean('screen-keyboard-enabled');
    Main.extensionManager.disableExtension(UUID);
    await until('disable', () => !ext._active);
    await sleep(300);
    note(!styled() && wrapped().length === 0, 'something of ours stays on the lock screen after disable()');
    note(settings.get_boolean('screen-keyboard-enabled') === before2, 'disable() on the lock screen changed the setting');
    await enable();
    note(styled() && wrapped().length === 0, 'no keyboard of ours after enable() on the lock screen');
    await unlock();
    note(styled() && wrapped().length === 3, `after unlocking: ${wrapped()}`);
    print('OK 11: disable and enable on the lock screen');
    must(faults.length === 0, `${faults.length} faults`);
    Main.extensionManager.disableExtension(UUID);
    destroyTestWindows();
}

// The lock screen against the sketch: at rest and with the password, three orientations,
// 174 and 200 per cent. The mock GDM checks no password, so that is not verified here.
const PLAYER = `<node><interface name="org.mpris.MediaPlayer2">
  <method name="Raise"/><property name="CanRaise" type="b" access="read"/>
  <property name="Identity" type="s" access="read"/><property name="DesktopEntry" type="s" access="read"/>
</interface></node>`;
const PLAYBACK = `<node><interface name="org.mpris.MediaPlayer2.Player">
  <method name="PlayPause"/><property name="CanPlay" type="b" access="read"/>
  <property name="PlaybackStatus" type="s" access="read"/><property name="Metadata" type="a{sv}" access="read"/>
</interface></node>`;

function fakePlayer() {
    const player = {
        status: 'Paused', presses: 0,
        CanRaise: false, Identity: 'Cider', DesktopEntry: 'org.gnome.Settings', CanPlay: true,
        get PlaybackStatus() { return this.status; },
        get Metadata() { return {'xesam:title': new GLib.Variant('s', 'Secret song')}; },
        Raise() {},
        PlayPause() {
            this.presses++;
            this.status = this.status === 'Paused' ? 'Playing' : 'Paused';
            playback.emit_property_changed('PlaybackStatus', new GLib.Variant('s', this.status));
        },
    };
    const root = Gio.DBusExportedObject.wrapJSObject(PLAYER, player);
    const playback = Gio.DBusExportedObject.wrapJSObject(PLAYBACK, player);
    const bus = Gio.DBus.session;
    root.export(bus, '/org/mpris/MediaPlayer2');
    playback.export(bus, '/org/mpris/MediaPlayer2');
    const name = Gio.bus_own_name_on_connection(bus, 'org.mpris.MediaPlayer2.spacewar', Gio.BusNameOwnerFlags.NONE, null, null);
    player.stop = () => {
        Gio.bus_unown_name(name);
        root.unexport();
        playback.unexport();
    };
    return player;
}

async function lockLook() {
    Main.overview.hide();
    await until('desktop', () => !Main.overview.visible);
    const sources = new Gio.Settings({schema_id: 'org.gnome.desktop.input-sources'});
    sources.set_value('sources', new GLib.Variant('a(ss)', [['xkb', 'ru'], ['xkb', 'us']]));
    new Gio.Settings({schema_id: 'org.gnome.desktop.a11y.applications'}).set_boolean('screen-keyboard-enabled', true);
    await until('keyboard', () => Main.keyboard.keyboardActor);
    await display(2, 0);
    Main.extensionManager.enableExtension(UUID);
    await until('extension', () => Main.extensionManager.lookup(UUID)?.stateObj?._layoutKey);
    const ext = Main.extensionManager.lookup(UUID).stateObj;
    const faults = [];
    const note = (ok, message) => {
        if (!ok) {
            faults.push(message);
            print(`  fault: ${message}`);
        }
    };
    const touch = Clutter.get_default_backend().get_default_seat().create_virtual_device(Clutter.InputDeviceType.TOUCHSCREEN_DEVICE);
    const now = () => GLib.get_monotonic_time();
    const tapAt = async (x, y) => {
        touch.notify_touch_down(now(), 0, x, y);
        await sleep(60);
        touch.notify_touch_up(now(), 0);
        await sleep(800 * PATIENCE);
    };
    const tap = async actor => {
        const [x, y, w, h] = box(actor);
        await tapAt(x + w / 2, y + h / 2);
    };
    const under = (a, ok) => [...a.visible && ok(a) ? [a] : [], ...a.visible ? a.get_children().flatMap(c => under(c, ok)) : []];
    const styled = name => under(Main.screenShield._dialog, a => a.has_style_class_name?.(name));
    const lock = async () => {
        Main.screenShield.lock(false);
        await until('lock', () => Main.sessionMode.isLocked);
        Main.screenShield._wakeUpScreen();
        await sleep(800 * PATIENCE);
    };
    const unlock = async () => {
        Main.screenShield.deactivate(false);
        await until('unlock', () => !Main.sessionMode.isLocked && !Main.screenShield.active);
        await sleep(800 * PATIENCE);
    };
    // The mock GDM verifies nobody and its prompt resets itself over and over: it is held
    // still, the layout is what is tested here.
    const held = () => {
        const auth = Main.screenShield._dialog._authPrompt;
        auth.updateSensitivity(true);
        for (const name of ['reset', 'clear', 'updateSensitivity'])
            auth[name] = () => {};
        return auth;
    };
    // The mock has no account to load: the name arrives after the prompt, as it may.
    const named = () => {
        const user = Main.screenShield._dialog._user;
        Object.defineProperty(user, 'is_loaded', {get: () => true, configurable: true});
        user.get_real_name = () => 'Spacewar';
        user.emit('changed');
    };
    const password = async () => {
        const dialog = Main.screenShield._dialog;
        dialog._showPrompt();
        await until('prompt', () => dialog._authPrompt?._entry?.mapped);
        const auth = held();
        named();
        await sleep(1000 * PATIENCE);
        const entry = auth._entry;
        entry.reactive = true;
        entry.clutter_text.editable = true;
        global.stage.set_key_focus(null);
        await sleep(200);
        entry.grab_key_focus();
        Main.keyboard.open(Main.layoutManager.focusIndex);
        await until('keyboard on the lock screen', () => Main.keyboard.visible &&
            !Main.keyboard.keyboardActor.get_transition('translation-y'));
        await sleep(600 * PATIENCE);
        return auth;
    };

    // Three applications: with details, without them, and one more.
    const notify = (app, title, body, details) => {
        const policy = new MessageTray.NotificationApplicationPolicy(app);
        policy._settings.set_boolean('details-in-lock-screen', details);
        const source = new MessageTray.Source({title: app, iconName: 'software-update-available-symbolic', policy});
        Main.messageTray.add(source);
        source.addNotification(new MessageTray.Notification({source, title, body}));
        return source;
    };

    const inside = (what, parts, bottom) => {
        const {width} = Main.layoutManager.primaryMonitor;
        const landscape = width > Main.layoutManager.primaryMonitor.height;
        const scale = ext._layout.scale;
        const edge = landscape ? Math.ceil(CAMERA.bottom / scale) : 0;
        const [from, to] = [ext._layout.side === 'left' ? edge : 0, ext._layout.side === 'right' ? width - edge : width];
        const boxes = parts.map(([name, actor]) => {
            note(actor?.mapped, `${what}: no ${name}`);
            return [name, ...actor ? box(actor) : [0, 0, 0, 0]];
        });
        boxes.forEach(([name, x, y, w, h], i) => {
            note(x >= from && x + w <= to + 0.5 && y >= barHeight() - 0.5 && y + h <= bottom + 0.5,
                `${what}: ${name} at ${[x, y, w, h]} leaves ${from}-${to}, ${barHeight()}-${bottom}`);
            for (const [other, ox, oy, ow, oh] of boxes.slice(i + 1)) {
                note(x + w <= ox + 0.5 || ox + ow <= x + 0.5 || y + h <= oy + 0.5 || oy + oh <= y + 0.5,
                    `${what}: ${name} overlaps ${other}`);
            }
        });
    };
    const blurred = (what, part) => {
        const {scaleFactor} = St.ThemeContext.get_for_stage(global.stage);
        const radii = [...Main.screenShield._dialog._backgroundGroup].map(w => w.get_effect('blur').radius);
        note(radii.length > 0 && radii.every(r => r === 90 * scaleFactor * part), `${what}: blur ${radii}`);
    };
    const resting = what => {
        const dialog = Main.screenShield._dialog;
        const {_clock: clock} = dialog;
        note(dialog.has_style_class_name('spacewar-lock'), `${what}: the dialog is stock`);
        note(clock.visible && clock.opacity === 255 && !clock._hint.visible, `${what}: clock ${clock.visible} ${clock.opacity}`);
        note(box(clock._date)[1] < box(clock._time)[1], `${what}: the date is below the time`);
        const {width, height} = Main.layoutManager.primaryMonitor;
        const landscape = width > height;
        const [other] = styled(landscape ? 'spacewar-preview' : 'spacewar-lock-hint');
        note(styled(landscape ? 'spacewar-lock-hint' : 'spacewar-preview').length === 0,
            `${what}: the hint and the look of the prompt together`);
        const cards = styled('unlock-dialog-notification-source');
        inside(what, [['date', clock._date], ['time', clock._time], [landscape ? 'prompt look' : 'hint', other],
            ...cards.slice(0, 1).map(c => ['card', c])], height);
        if (landscape) {
            // One line for the date, the time and the cards, at the left edge.
            const edges = [clock._date, clock._time, ...cards.slice(0, 1)].map(a => Math.round(box(a)[0]));
            note(Math.max(...edges) - Math.min(...edges) <= 1, `${what}: left edges ${edges}`);
            note(box(clock._time)[0] < width / 4, `${what}: the clock is not at the left, ${edges}`);
        } else if (cards.length) {
            note(Math.round(box(cards[0])[2]) === width - 48, `${what}: a card ${box(cards[0])[2]} wide`);
        }
        blurred(what, 0);
    };
    const typing = what => {
        const dialog = Main.screenShield._dialog;
        const auth = dialog._authPrompt;
        const {_clock: clock} = dialog;
        const top = box(Main.keyboard.keyboardActor)[1];
        note(clock.visible && clock.opacity === 255, `${what}: the clock went away`);
        blurred(what, 1);
        note(!dialog._notificationsBox.visible, `${what}: notifications behind the prompt`);
        const [go] = styled('spacewar-go'), [cancel] = styled('spacewar-cancel');
        const user = auth._userWell.get_child();
        note(user?._avatar.child?.text === 'S', `${what}: no initial on the avatar`);
        note(user?._avatar.child?.mapped && box(user._avatar.child)[2] > 0, `${what}: the avatar is empty`);
        inside(what, [['date', clock._date], ['time', clock._time], ['avatar', user?._avatar], ['name', user?._label],
            ['field', auth._entry], ['arrow', go], ['cancel', cancel],
            ...auth._message.opacity > 0 ? [['message', auth._message]] : []], top);
        const capsule = box(auth._mainBox);
        const field = box(auth._entry);
        note(field[2] >= 200 && field[0] >= capsule[0] && field[0] + field[2] <= capsule[0] + capsule[2],
            `${what}: field ${field} in capsule ${capsule}`);
        print(`  ${what}: capsule ${capsule.map(Math.round)}, keyboard from ${Math.round(top)}, time ${box(clock._time).map(Math.round)}`);
    };

    const notifications = [
        notify('org.gnome.Software', 'Обновление системы', 'Новое ядро готово к установке', true),
    ];
    const SIZES = [['200-portrait', 2, 0], ['200-camera-right', 2, 1], ['200-camera-left', 2, 3],
        ['174-portrait', 1.74, 0], ['174-camera-right', 1.74, 1], ['174-camera-left', 1.74, 3]];
    const sweep = async (name, shots) => {
        for (const [what, scale, rotation] of SIZES) {
            await display(scale, rotation);
            const {height} = Main.layoutManager.primaryMonitor;
            await lock();
            unread();
            notifications.forEach(source => source.notify('count'));
            await sleep(600);
            resting(`${name} ${what} rest`);
            if (shots)
                await shot(`lock-${name}-rest-${what}`, height);
            const auth = await password();
            auth._entry.text = 'secret';
            await sleep(300);
            typing(`${name} ${what} password`);
            if (shots)
                await shot(`lock-${name}-password-${what}`, height);
            auth.setMessage('Извините, это не сработало. Повторите попытку.', 3);
            await sleep(600);
            typing(`${name} ${what} error`);
            if (shots)
                await shot(`lock-${name}-error-${what}`, height);
            await unlock();
        }
    };
    // A banner in the session would count as read.
    const unread = () => notifications.forEach(source => source.notifications.forEach(n => (n.acknowledged = false)));
    await sweep('one', true);
    print('OK 1: at rest, with the password and with an error, 174 and 200 %, three orientations');

    notifications.push(notify('org.gnome.Settings', 'Заряд', 'Осталось 20 %', false),
        notify('org.gnome.Nautilus', 'Копирование', 'Файлы скопированы', true));
    const player = fakePlayer();
    await sleep(1000);
    await display(2, 0);
    await lock();
    // The banner that was open at the lock counts as read, so after it.
    unread();
    notifications.forEach(source => source.notify('count'));
    await sleep(600);
    const card = () => styled('spacewar-player')[0];
    const texts = a => under(a, l => l instanceof St.Label).map(l => l.text);
    await until('player card', () => card());
    note(texts(card()).join('|') === 'Settings|Музыка на паузе' || /\|(Музыка на паузе|Paused)$/.test(texts(card()).join('|')),
        `player card: ${texts(card())}`);
    note(!texts(Main.screenShield._dialog).includes('Secret song'), 'the track is named although details are hidden');
    note(styled('unlock-dialog-notification-source').length === 4, `${styled('unlock-dialog-notification-source').length} cards`);
    note(!texts(Main.screenShield._dialog).some(t => t.includes('Осталось')), 'hidden details are shown');
    note(styled('unlock-dialog-notification-count-text').some(l => l.visible && l.text === '1'),
        'no number on a card without details');
    note(styled('spacewar-card-time').length === 2, `${styled('spacewar-card-time').length} times on two detailed cards`);
    await shot('lock-three-rest-200-portrait', 1200);
    await tap(styled('spacewar-play')[0]);
    note(player.presses === 1 && player.status === 'Playing', `play: ${player.presses} presses`);
    note(/(Музыка играет|Playing)$/.test(texts(card()).join('|')), `playing card: ${texts(card())}`);
    note(Main.screenShield._dialog._activePage === Main.screenShield._dialog._clock, 'the play button opened the prompt');
    await unlock();
    await sweep('three', true);
    await lock();
    for (const scale of [1.74, 2]) {
        await display(scale, 0);
        await sleep(1000);
        blurred(`scale ${scale} on the locked screen`, 0);
    }
    await unlock();
    player.stop();
    await lock();
    await sleep(1000);
    note(!card() || !card().visible, 'a card without a player');
    print('OK 2: three notifications and music, hidden details, play, the player leaves');

    // A tap and a swipe open the prompt, «Отмена» goes back, the arrow is Enter.
    const dialog = () => Main.screenShield._dialog;
    await display(2, 0);
    await sleep(800);
    await tapAt(270, 250);
    await until('tap opens the prompt', () => dialog()._activePage === dialog()._promptBox && dialog()._authPrompt);
    let auth = held();
    await sleep(1000 * PATIENCE);
    await tap(styled('spacewar-cancel')[0]);
    await until('cancel', () => dialog()._activePage === dialog()._clock && !dialog()._authPrompt);
    await sleep(600);
    resting('after Отмена');
    note(!Main.keyboard.visible, 'the keyboard stays after Отмена');
    note(!dialog().has_style_class_name('spacewar-compact'), 'the clock stays small after Отмена');
    // Below the cards: a finger on the list scrolls it, as in GNOME.
    touch.notify_touch_down(now(), 0, 270, 940);
    for (let y = 900; y >= 200; y -= 40) {
        await sleep(16);
        touch.notify_touch_motion(now(), 0, 270, y);
    }
    touch.notify_touch_up(now(), 0);
    await until('swipe opens the prompt', () => dialog()._activePage === dialog()._promptBox && dialog()._authPrompt);
    auth = await password();
    let activated = 0;
    auth._entry.clutter_text.connect('activate', () => activated++);
    auth._entry.text = 'abc';
    await tap(styled('spacewar-go')[0]);
    note(activated === 1, `the arrow activated the field ${activated} times`);
    // Nobody answers the mock, so the spinner would turn until the unlock. GNOME 48
    // itself can crash when its dialog goes with a turning spinner, also without us.
    auth.stopSpinning();
    await sleep(600);
    print('OK 3: tap, swipe, «Отмена» and the arrow');

    // Turning while typing keeps what is typed.
    auth._entry.text = 'typed';
    for (const [scale, rotation] of [[2, 1], [2, 0], [2, 3], [2, 0]]) {
        await display(scale, rotation);
        await sleep(600 * PATIENCE);
        note(dialog()._authPrompt === auth && auth._entry.text === 'typed', `turned to ${rotation}: the field lost its text`);
        if (!Main.keyboard.visible) {
            Main.keyboard.open(Main.layoutManager.focusIndex);
            await sleep(900 * PATIENCE);
        }
        typing(`turned to ${rotation}`);
    }
    await unlock();
    note(!ext._lockScreen, 'the look of the lock screen outlives the dialog');
    print('OK 4: rotation during input');

    // 20 locks with the prompt. GNOME's dialog leaves a menu behind each time, with us too.
    const size = () => `${[count(Main.panel), Main.layoutManager.uiGroup.get_children()
        .filter(c => !c.style_class?.includes('popup-menu')).length, Main.layoutManager._trackedActors.length]}`;
    let first;
    for (let i = 0; i < 20; i++) {
        await lock();
        dialog()._showPrompt();
        await sleep(500);
        note(dialog().has_style_class_name('spacewar-lock'), `lock ${i + 1}: stock dialog`);
        await unlock();
        note(!dialog() && !ext._lockScreen, `lock ${i + 1}: the dialog stays`);
        if (i === 1)
            first = size();
        else if (i > 1)
            note(size() === first, `lock ${i + 1}: ${first} actors became ${size()}`);
    }
    Main.panel.statusArea.quickSettings.menu.open();
    await sleep(800);
    await lock();
    note(!Main.panel.statusArea.quickSettings.menu.isOpen || Main.sessionMode.isLocked, 'locking with the menu open');
    Main.panel.statusArea.quickSettings.menu.close();
    await sleep(500);
    resting('locked with the menu open');
    await unlock();
    print('OK 5: 20 locks and a lock with the menu open');

    // Disabled on the locked screen the dialog is GNOME's again; a fault does the same.
    const tree = a => [a.constructor.name, a.style_class, a.visible,
        a instanceof St.Icon ? [] : a.get_children().map(tree)];
    const shape = () => JSON.stringify([tree(dialog()), dialog()._clock.get_parent() === dialog()._stack,
        dialog()._stack.get_parent().layout_manager.constructor.name]);
    Main.extensionManager.disableExtension(UUID);
    await sleep(800);
    await lock();
    const prompted = async () => {
        dialog()._showPrompt();
        await until('prompt', () => dialog()._authPrompt?._entry?.mapped);
        held();
        named();
    };
    await prompted();
    await sleep(1500);
    const stock = shape();
    Main.extensionManager.enableExtension(UUID);
    await until('extension', () => Main.extensionManager.lookup(UUID)?.stateObj?._lockScreen);
    await sleep(1500);
    note(shape() !== stock, 'enabled on the lock screen: nothing changed');
    Main.extensionManager.disableExtension(UUID);
    await sleep(1500);
    blurred('disable() on the lock screen', 1);
    note(shape() === stock, `disable() on the lock screen left\n${shape()}\ninstead of\n${stock}`);
    Main.extensionManager.enableExtension(UUID);
    await until('extension', () => Main.extensionManager.lookup(UUID)?.stateObj?._lockScreen);
    const current = Main.extensionManager.lookup(UUID).stateObj;
    const proto = Object.getPrototypeOf(current._lockScreen);
    await unlock();
    for (const method of ['_cards', '_player', '_resting', '_blur', 'allocate', '_decorate']) {
        const usual = proto[method];
        let thrown = 0;
        proto[method] = () => {
            thrown++;
            throw new Error(`SPACEWAR_INJECTED ${method}`);
        };
        try {
            await lock();
            dialog()._showPrompt();
            await sleep(1500);
        } finally {
            proto[method] = usual;
        }
        note(thrown > 0, `${method}: the fault was not reached`);
        note(!current._lockScreen && !dialog().has_style_class_name('spacewar-lock') &&
            dialog()._clock.get_parent() === dialog()._stack &&
            dialog()._stack.get_parent().layout_manager.constructor.name.includes('UnlockDialog'),
        `${method}: the dialog is not stock`);
        note(dialog()._authPrompt?._entry?.mapped, `${method}: no password field`);
        note(current._active && current._keys, `${method}: our keyboard is gone`);
        await unlock();
    }
    await lock();
    note(dialog().has_style_class_name('spacewar-lock'), 'the look did not come back after the faults');
    await unlock();
    print('OK 6: disable() and faults leave GNOME\'s dialog');
    must(faults.length === 0, `${faults.length} faults`);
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

// The quick settings menu against the sketch: order, sizes, every orientation and scale,
// an open list, missing hardware, the lock screen and the way back to the stock menu.
async function menu() {
    const russian = GLib.get_language_names()[0].startsWith('ru');
    const {statusArea} = Main.panel;
    const quick = statusArea.quickSettings;
    const qs = quick.menu;
    await until('indicators', () => quick._system && quick._network?._modemToggle && quick._backgroundApps);
    global.context.unsafe_mode = false;
    const background = new Gio.Settings({schema_id: 'org.gnome.desktop.background'});
    background.set_string('picture-options', 'none');
    background.set_string('color-shading-type', 'solid');
    background.set_string('primary-color', '#2b2145');
    Main.overview.hide();
    await until('desktop', () => !Main.overview.visible);
    const items = {
        mobile: quick._network._modemToggle, wifi: quick._network._wirelessToggle,
        bluetooth: quick._bluetooth.quickSettingsItems[0], vpn: quick._network._vpnToggle,
        rotation: quick._autoRotate.quickSettingsItems[0], mode: quick._powerProfiles.quickSettingsItems[0],
        airplane: quick._rfkill.quickSettingsItems[0], night: quick._nightLight.quickSettingsItems[0],
        dark: quick._darkMode.quickSettingsItems[0], system: quick._system.quickSettingsItems[0],
        brightness: quick._brightness.quickSettingsItems[0], volume: quick._volumeOutput._output,
    };
    await until('network', () => items.wifi.visible && items.mobile.visible && items.vpn.visible,
        () => [items.wifi.visible, items.mobile.visible, items.vpn.visible]);
    await until('sound', () => items.volume.visible && items.volume.menuEnabled);
    await until('bluetooth', () => items.bluetooth.visible);
    // A headless monitor has no sensor and no colour management, and there is no Settings app.
    const system = items.system.child.get_children();
    const settingsItem = system.find(c => c.constructor.name === 'SettingsItem');
    const force = () => {
        items.rotation.visible = true;
        items.night.visible = true;
        settingsItem.visible = true;
        statusArea.dateMenu._clockDisplay.text = '22:14';
    };
    force();
    new Gio.Settings({schema_id: 'org.gnome.settings-daemon.plugins.color'}).set_boolean('night-light-enabled', true);
    new Gio.Settings({schema_id: 'org.gnome.desktop.interface'}).set_string('color-scheme', 'prefer-dark');
    new Gio.Settings({schema_id: 'org.gnome.settings-daemon.peripherals.touchscreen'})
        .set_boolean('orientation-lock', true);

    const grid = qs._grid;
    const name = c => c.constructor.name.replace(/^Gjs_[^_]*_[^_]*_[^_]*_/, '');
    const shot = async what => {
        const dir = GLib.getenv('SPACEWAR_SHOTS');
        if (!dir)
            return;
        const stream = Gio.File.new_for_path(`${dir}/${what}.png`).replace(null, false, Gio.FileCreateFlags.NONE, null);
        await new Shell.Screenshot().screenshot_area(0, 0, global.screen_width, global.screen_height, stream);
        stream.close(null);
    };
    const open = async () => {
        qs.open(false);
        await sleep(600 * PATIENCE);
    };
    const close = async () => {
        qs.close(false);
        await sleep(300 * PATIENCE);
    };
    // Everything disable() has to give back, with the places in the open stock menu.
    const state = async () => {
        await display(2, 0);
        force();
        await open();
        const result = JSON.stringify([
            qs.box.get_children().map(name), qs.actor.style_class, qs._boxPointer.style_class, qs._boxPointer.style,
            grid.layout_manager.n_columns, qs._overlay.get_parent() === qs.actor, qs._overlay.get_constraints().length,
            Object.hasOwn(qs, '_setDimmed'),
            grid.get_children().map(c => [name(c), c.visible, c.style_class, box(c),
                c === grid.layout_manager._overlay ? 0 : grid.layout_manager.get_child_meta(grid, c).column_span]),
            items.volume.child.get_children().map(name), items.wifi._box.get_children().map(name),
            items.wifi.child === items.wifi._box, items.wifi._menuButton.child.icon_name,
            items.wifi.menu._headerIcon.icon_name, items.wifi.menu._headerTitle.text,
            system.find(c => c.constructor.name === 'ShutdownItem').menu.actor.get_constraints()[0].source
                === system.find(c => c.constructor.name === 'ShutdownItem'),
        ]);
        await close();
        return result;
    };
    await state();
    const before = await state();

    must(Main.extensionManager.enableExtension(UUID), 'cannot enable the extension');
    await until('extension', () => Main.extensionManager.lookup(UUID)?.stateObj?._layoutKey);
    const ext = Main.extensionManager.lookup(UUID).stateObj;
    await sleep(500);
    const faults = [];
    const note = (ok, message) => {
        if (!ok && !faults.includes(message)) {
            faults.push(message);
            print(`  fault: ${message}`);
        }
    };
    const ours = () => ext._quickMenu;
    const six = [items.mobile, items.wifi, items.bluetooth, items.vpn, items.rotation, items.mode];
    const shown = () => grid.get_children().filter(c => c.visible && c !== grid.layout_manager._overlay);
    note(shown().slice(0, 6).every((c, i) => c === six[i]), `first tiles: ${shown().slice(0, 6).map(name)}`);
    for (const hidden of ['airplane', 'night', 'dark', 'system'])
        note(items[hidden].get_parent() === null, `${hidden} is still in the grid`);
    note(items.night.visible && items.airplane.visible, 'a hidden toggle lost its visibility');

    const inside = (a, ok) => [...ok(a) ? [a] : [], ...a.get_children().flatMap(c => inside(c, ok))];
    const labels = () => inside(qs.box, a => a instanceof St.Label && a.mapped &&
        /title|subtitle|spacewar/.test(`${a.style_class} ${a.get_parent().style_class}`));
    const check = (what, scale, rotation) => {
        const {width} = Main.layoutManager.primaryMonitor;
        const landscape = rotation === 1 || rotation === 3;
        const edge = Math.ceil(CAMERA.bottom / scale);
        const near = (a, b) => Math.abs(a - b) <= 1.01;
        const [x, y, w, h] = box(qs.box);
        const right = rotation === 1 ? width - edge : width;
        note(near(w, landscape ? 640 : 420), `${what}: the menu is ${w} wide`);
        if (rotation === 3)
            note(near(x, edge + 12), `${what}: the menu starts at x ${x}, expected ${edge + 12}`);
        else
            note(near(x + w, right - 12), `${what}: the menu ends at ${x + w}, expected ${right - 12}`);
        note(near(y, barHeight() + (landscape ? 10 : 12)), `${what}: the menu starts at ${y}, panel ${barHeight()}`);
        note(y + h <= Main.layoutManager.primaryMonitor.height - 11, `${what}: the menu ends below the screen: ${y + h}`);
        const tiles = six.filter(t => t.visible);
        for (const tile of tiles) {
            const [, , tw, th] = box(tile);
            note(near(th, 76) && near(tw, landscape ? 196 : 189), `${what}: a tile is ${tw}x${th}`);
        }
        note(new Set(tiles.map(t => box(t)[0])).size === (landscape ? 3 : 2), `${what}: wrong number of columns`);
        for (const icon of inside(qs.box, a => a.mapped && a.style_class?.split(' ').includes('quick-toggle-icon')))
            note(near(box(icon)[2], 44) && near(box(icon)[3], 44), `${what}: a circle is ${box(icon).slice(2)}`);
        const round = inside(qs.box, a => a.style_class?.split(' ').includes('spacewar-round') && a.mapped);
        note(round.length === 5 && round.every(b => near(box(b)[2], 52) && near(box(b)[3], 52)),
            `${what}: round buttons ${round.map(b => box(b).slice(2))}`);
        for (const b of inside(qs.box, a => a.style_class?.includes('spacewar-wide-button')))
            note(near(box(b)[3], 52), `${what}: a button is ${box(b)[3]} high`);
        for (const b of inside(qs.box, a => a.style_class?.includes('quick-toggle-menu-button') && a.mapped))
            note(box(b)[2] >= 40 && near(box(b)[3], 76), `${what}: the arrow is ${box(b).slice(2)}`);
        const [brightness, volume] = [box(items.brightness), box(items.volume)];
        note(landscape ? near(brightness[1], volume[1]) && near(brightness[2], volume[2])
            : volume[1] > brightness[1] && near(brightness[2], volume[2]), `${what}: sliders ${brightness} ${volume}`);
        for (const l of labels())
            note(!l.clutter_text.get_layout().is_ellipsized(), `${what}: "${l.text}" is cut off`);
        print(`  ${what}: menu ${x},${y} ${w}x${h}, tiles ${box(items.mobile).slice(2)}`);
    };
    const SIZES = [];
    for (const [scale, percent] of [[1.5, 150], [1.74, 174], [2, 200]]) {
        for (const [rotation, side] of [[0, 'portrait'], [1, 'camera-right'], [3, 'camera-left']])
            SIZES.push([`${percent}-${side}`, scale, rotation]);
    }
    for (const [what, scale, rotation] of SIZES) {
        const exact = await display(scale, rotation);
        force();
        ext._appName.text = russian ? 'Файлы' : 'Files';
        ext._app.visible = true;
        await sleep(300);
        const panel = blocks();
        await open();
        check(what, exact, rotation);
        await shot(`control-${what}`);
        note(blocks() === panel, `${what}: the panel moved when the menu opened`);
        await close();
        note(blocks() === panel, `${what}: the panel moved when the menu closed`);
    }
    print('OK 1: every scale, portrait and both landscapes');

    // The list of networks, with ten of them: at most eight rows as in stock, all reachable.
    for (const [what, scale, rotation] of [['200-portrait', 2, 0], ['200-camera-right', 2, 1], ['150-portrait', 1.5, 0]]) {
        await display(scale, rotation);
        force();
        await open();
        const panel = blocks();
        items.wifi.menu.open(false);
        await sleep(900 * PATIENCE);
        const rows = inside(items.wifi.menu.box, a => a.style_class?.includes('nm-network-item') && a.visible);
        note(rows.length === 8, `${what}: ${rows.length} networks`);
        note(rows.every(r => Math.abs(box(r)[3] - 48) <= 1), `${what}: rows are ${rows.map(r => box(r)[3])}`);
        const file = icon => icon.gicon?.get_file?.()?.get_basename() ?? icon.icon_name;
        note(rows.every(r => /^spacewar-wifi-\d-symbolic/.test(file(r._signalIcon))),
            `${what}: signal icons ${rows.map(r => file(r._signalIcon))}`);
        const [home] = rows;
        note(home && file(home._secureIcon) === 'spacewar-secure-symbolic.svg' &&
            box(home._secureIcon)[0] > box(home._label)[0] + 100 &&
            file(home._selectedIcon) === 'spacewar-check-symbolic.svg', `${what}: the lock and the check are not at the right`);
        const middle = a => box(a)[1] + box(a)[3] / 2;
        for (const part of home ? [home._signalIcon, home._label, home._secureIcon, home._selectedIcon] : [])
            note(Math.abs(middle(part) - middle(home)) <= 1.5, `${what}: a part of a row is off its middle`);
        const card = box(items.wifi.menu.box);
        const [, tileY, , tileH] = box(items.wifi);
        note(Math.abs(card[1] - tileY - tileH - 12) <= 2 && items.wifi.menu.box.opacity === 255,
            `${what}: the card is at ${card[1]}, the tile ends at ${tileY + tileH}, opacity ${items.wifi.menu.box.opacity}`);
        note(Math.abs(card[0] - box(items.mobile)[0]) <= 1 && Math.abs(card[2] - box(qs.box)[2] + 30) <= 3,
            `${what}: the card is at ${card}`);
        const [, y, , h] = box(qs.box);
        note(y + h <= Main.layoutManager.primaryMonitor.height - 11, `${what}: the menu ends below the screen: ${y + h}`);
        const {vadjustment} = ours()._scroll;
        note(card[1] >= box(ours()._scroll)[1] - 1, `${what}: the card starts above the menu`);
        print(`  ${what}: card ${card}, scroll ${vadjustment.value} of ${vadjustment.upper - vadjustment.page_size}`);
        await shot(`control-wifi-${what}`);
        if (vadjustment.upper > vadjustment.page_size) {
            const top = box(items.wifi)[1];
            vadjustment.value = vadjustment.upper - vadjustment.page_size;
            await sleep(300);
            note(box(items.wifi.menu.box)[1] < card[1] + 1 && box(items.wifi)[1] <= top, `${what}: the card did not scroll`);
            await shot(`control-wifi-${what}-scrolled`);
            vadjustment.value = 0;
        }
        note(blocks() === panel, `${what}: the panel moved with the list`);
        items.wifi.menu.close(false);
        await sleep(400);
        await close();
    }
    print('OK 2: ten networks in a card under the tiles');

    // Fingers: a swipe scrolls the menu, a drag moves a slider and not the menu, a tap works.
    await display(2, 1);
    force();
    const touch = Clutter.get_default_backend().get_default_seat()
        .create_virtual_device(Clutter.InputDeviceType.TOUCHSCREEN_DEVICE);
    // The first events of a new device get lost.
    await sleep(500);
    touch.notify_touch_down(GLib.get_monotonic_time(), 0, 1, 500);
    touch.notify_touch_up(GLib.get_monotonic_time(), 0);
    await sleep(500);
    const now = () => GLib.get_monotonic_time();
    const drag = async (x, y, dx, dy) => {
        touch.notify_touch_down(now(), 0, x, y);
        await sleep(60);
        for (let i = 1; i <= 8; i++) {
            touch.notify_touch_motion(now(), 0, x + dx * i / 8, y + dy * i / 8);
            await sleep(30);
        }
        touch.notify_touch_up(now(), 0);
        await sleep(500);
    };
    // The open card grabs the input, so the swipe is made on it.
    await open();
    items.wifi.menu.open(false);
    await sleep(900);
    const {vadjustment: scrolled} = ours()._scroll;
    const [mx, my, mw, mh] = box(ours()._scroll);
    await drag(mx + mw / 2, my + mh - 30, 0, -250);
    note(scrolled.value > 150, `a swipe up scrolled to ${scrolled.value}`);
    note(items.wifi.menu.isOpen, 'the swipe closed the card');
    const down = scrolled.value;
    await drag(mx + mw / 2, my + 100, 0, 250);
    note(scrolled.value < down - 150, `a swipe down scrolled from ${down} to ${scrolled.value}`);
    scrolled.value = 0;
    await sleep(300);
    const [toggle] = inside(items.wifi.menu.box, a => a.style_class?.includes('spacewar-switch'));
    const [tx, ty, tw, th] = box(toggle);
    await drag(tx + tw / 2, ty + th / 2, 0, 0);
    note(!items.wifi.checked, 'a tap on the switch of the card did nothing');
    toggle.emit('clicked', 1);
    await sleep(600);
    items.wifi.menu.close(false);
    await sleep(600);
    const {slider} = items.volume;
    const [sx, sy, sw, sh] = box(slider);
    const level = slider.value;
    await drag(sx + sw * 0.4, sy + sh / 2, sw * 0.4, 6);
    note(slider.value > level + 0.2, `a drag moved the volume from ${level} to ${slider.value}`);
    slider.value = level;
    const [first] = inside(ours()._round, a => a instanceof St.Button);
    const [ax, ay, aw, ah] = box(first);
    const flying = items.airplane.checked;
    await drag(ax + aw / 2, ay + ah / 2, 0, 0);
    note(items.airplane.checked !== flying, 'a tap on a round button did nothing');
    first.emit('clicked', 1);
    await sleep(400);
    await close();
    print('OK: swipe, slider drag and tap with a finger');

    await display(2, 0);
    force();
    // The sound outputs and the power menu are the stock ones.
    await open();
    inside(items.volume, a => a.style_class?.includes('spacewar-device'))[0].emit('clicked', 1);
    await sleep(900);
    note(items.volume.menu.isOpen, 'the list of outputs did not open');
    const outputs = box(items.volume.menu.box);
    note(Math.abs(outputs[1] - box(items.volume)[1] - 85 - 12) <= 2 && items.volume.menu.box.opacity === 255,
        `the list of outputs is at ${outputs}, the slider at ${box(items.volume)}`);
    await shot('control-outputs');
    items.volume.menu.close(false);
    await sleep(400);
    const shutdown = system.find(c => c.constructor.name === 'ShutdownItem');
    const buttons = inside(ours()._bottom, a => a instanceof St.Button);
    must(buttons.length === 2, `${buttons.length} buttons at the bottom`);
    buttons[1].emit('clicked', 1);
    await sleep(900);
    note(shutdown.menu.isOpen, 'the power menu did not open');
    const power = box(shutdown.menu.box);
    note(power[1] >= box(ours()._bottom)[1] + 51, `the power menu is at ${power}, the row at ${box(ours()._bottom)}`);
    await shot('control-power');
    shutdown.menu.close(false);
    await sleep(400);

    // Each round button has the state and the action of its toggle.
    const round = inside(ours()._round, a => a instanceof St.Button);
    const [airplane, dnd, night, dark] = round;
    const notifications = new Gio.Settings({schema_id: 'org.gnome.desktop.notifications'});
    for (let i = 0; i < 2; i++) {
        for (const [button, toggle] of [[airplane, items.airplane], [night, items.night], [dark, items.dark]]) {
            const was = toggle.checked;
            button.emit('clicked', 1);
            await until('a round button', () => toggle.checked !== was && button.checked === toggle.checked);
        }
        const was = notifications.get_boolean('show-banners');
        dnd.emit('clicked', 1);
        await until('do not disturb', () => notifications.get_boolean('show-banners') !== was && dnd.checked === was);
        await sleep(300);
        await shot(`control-toggled-${i + 1}`);
    }
    // Every tile off and on.
    for (const on of [false, true]) {
        for (const tile of six)
            tile.checked = on;
        await sleep(300);
        force();
        await sleep(300);
        for (const l of labels())
            note(!l.clutter_text.get_layout().is_ellipsized(), `${on}: "${l.text}" is cut off`);
        await shot(`control-all-${on ? 'on' : 'off'}`);
    }
    print('OK 3: outputs, power menu, round buttons and tiles on and off');

    // Without SIM, Wi-Fi or Bluetooth the tile is gone and the next ones move up.
    const places = () => six.filter(t => t.visible).map(t => box(t).slice(0, 2).join());
    const full = places();
    for (const gone of [items.mobile, items.wifi, items.bluetooth]) {
        gone.visible = false;
        await sleep(300);
        note(places().join(' ') === full.slice(0, -1).join(' '), `${name(gone)} leaves a hole: ${six.filter(t => t.visible).map(name)} at ${places()}, before ${full}`);
        gone.visible = true;
        await sleep(300);
    }
    items.brightness.visible = false;
    await display(2, 1);
    force();
    await sleep(500);
    note(Math.abs(box(items.volume)[2] - 612) <= 1, `alone the volume is ${box(items.volume)[2]} wide`);
    items.brightness.visible = true;
    await display(2, 0);
    force();
    await close();

    // A tile of another extension follows the six, in the same look. Nothing is lost.
    const {QuickToggle, SystemIndicator} = await import('resource:///org/gnome/shell/ui/quickSettings.js');
    const foreign = new SystemIndicator();
    const tile = new QuickToggle({title: 'Caffeine', iconName: 'face-smile-symbolic', toggleMode: true});
    foreign.quickSettingsItems.push(tile);
    quick.addExternalIndicator(foreign);
    await open();
    note(shown().indexOf(tile) >= 6 && shown().indexOf(tile) < shown().indexOf(ours()._round),
        `the foreign tile is at ${shown().indexOf(tile)}`);
    note(Math.abs(box(tile)[3] - 76) <= 1 && tile.has_style_class_name('spacewar-tile'), 'the foreign tile looks stock');
    await shot('control-foreign');
    await close();
    print('OK 4: missing hardware and a tile of another extension');

    // The lock screen keeps the stock menu, the user gets ours back.
    let actors;
    for (let i = 0; i < 6; i++) {
        Main.screenShield.lock(false);
        await until('lock', () => Main.sessionMode.isLocked);
        await sleep(400);
        note(!ext._quickMenu && !qs.actor.has_style_class_name('spacewar-menu') &&
            items.system.get_parent() === grid, `lock ${i + 1}: the menu is not stock`);
        Main.screenShield.deactivate(false);
        await until('unlock', () => !Main.sessionMode.isLocked && !Main.screenShield.active);
        await sleep(600);
        force();
        note(ext._quickMenu && items.system.get_parent() === null, `lock ${i + 1}: our menu did not come back`);
        const now = inside(qs.actor, () => true).length;
        actors ??= now;
        note(actors === now, `lock ${i + 1}: ${actors} actors became ${now}`);
    }
    print(`OK 5: the lock screen and back, ${actors} actors in the menu`);

    tile.destroy();
    foreign.destroy();
    await sleep(400);
    for (let i = 0; i < 3; i++) {
        Main.extensionManager.disableExtension(UUID);
        await until('disable', () => !ext._active);
        await sleep(400);
        const after = await state();
        note(after === before, `cycle ${i + 1}: the stock menu was not restored\n${before}\n${after}`);
        Main.extensionManager.enableExtension(UUID);
        await until('enable', () => ext._active && ext._layoutKey);
        await sleep(400);
        force();
        await open();
        check(`enabled again ${i + 1}`, 2, 0);
        await close();
    }
    Main.extensionManager.disableExtension(UUID);
    must(faults.length === 0, `${faults.length} faults\n${faults.join('\n')}`);
    print('OK 6: disabling restores the stock menu');
}

// The window of the clock against the sketch: order, sizes, notifications, restoring.
async function dates() {
    const {statusArea} = Main.panel;
    const clock = statusArea.dateMenu;
    await until('indicators', () => statusArea.quickSettings._system);
    global.context.unsafe_mode = false;
    const background = new Gio.Settings({schema_id: 'org.gnome.desktop.background'});
    background.set_string('picture-options', 'none');
    background.set_string('color-shading-type', 'solid');
    background.set_string('primary-color', '#2b2145');
    Main.overview.hide();
    await until('desktop', () => !Main.overview.visible);
    const list = clock._messageList, area = list.get_parent();
    const column = area.get_children().find(c => c !== list);
    const {_dndButton: dnd, _clearButton: clear, _messageView: view, _scrollView: scroll} = list;
    // The stock «Clear» follows the list only after its first change.
    const tree = a => [a.constructor.name, a.style_class ?? '', a === clear || a.visible, a.get_children().map(tree)];
    const window = () => JSON.stringify([area.orientation, column.x_align, list.x_align, list.natural_height_set,
        tree(dnd.get_parent()), clock._calendar._backButton.child.icon_name]);
    const open = async () => {
        clock._clockDisplay.text = '22:14';
        clock.menu.open(false);
        await sleep(600);
    };
    const close = async () => {
        clock.menu.close(false);
        await sleep(300);
    };
    const enable = async on => {
        Main.extensionManager[on ? 'enableExtension' : 'disableExtension'](UUID);
        await until(`extension ${on}`, () => !!Main.extensionManager.lookup(UUID).stateObj?._active === on);
        await sleep(600);
    };
    const shot = async name => {
        const dir = GLib.getenv('SPACEWAR_SHOTS');
        if (dir)
            await (async () => {
                const stream = Gio.File.new_for_path(`${dir}/date-${name}.png`)
                    .replace(null, false, Gio.FileCreateFlags.NONE, null);
                await new Shell.Screenshot().screenshot_area(0, 0, global.screen_width, global.screen_height, stream);
                stream.close(null);
            })();
    };
    const fits = what => {
        const {width, height} = Main.layoutManager.primaryMonitor;
        const [mx, my, mw, mh] = box(clock.menu.box);
        must(mx >= 0 && my >= 0 && mx + mw <= width + 0.01 && my + mh <= height + 0.01,
            `${what}: the window is cut off: ${mx},${my} ${mw}x${mh} at ${width}x${height}`);
        for (const [name, actor] of [['date', clock._date], ['calendar', clock._calendar], ['bottom row', dnd]]) {
            const [x, y, w, h] = box(actor);
            must(w > 0 && h > 0 && x >= mx - 0.5 && y >= my - 0.5 && x + w <= mx + mw + 0.5 && y + h <= my + mh + 0.5,
                `${what}: ${name} is outside the window: ${x},${y} ${w}x${h} in ${mx},${my} ${mw}x${mh}`);
        }
    };

    // No label is cut short and nothing lies on top of anything else. A collapsed
    // notification shows one line of its text, that one may end in dots.
    const faults = [];
    const readable = what => {
        const found = [];
        const walk = (a, inList) => {
            if (!a.visible || a.opacity === 0)
                return;
            const button = a instanceof St.Button && (a === dnd || a === clear ||
                /message-(close|expand)-button/.test(a.style_class));
            if (a instanceof St.Label || button || a === list._placeholder._icon) {
                let [x, y, w, h] = box(a);
                if (inList) {
                    const [, sy, , sh] = box(scroll);
                    [y, h] = [Math.max(y, sy), Math.min(y + h, sy + sh) - Math.max(y, sy)];
                }
                if (h > 1)
                    found.push({a, x, y, w, h, name: a.text ?? a.label ?? a.style_class ?? 'icon'});
            }
            if (a instanceof St.Label && !a.style_class?.includes('message-body') &&
                (a.clutter_text.get_layout().is_ellipsized() ||
                    a.clutter_text.get_layout().get_pixel_size()[0] / a.clutter_text.get_resource_scale() >
                    a.clutter_text.width + 1))
                faults.push(`${what}: «${a.text}» is cut short`);
            // Nothing is squeezed flat either.
            if (a instanceof St.Label && a.mapped && a.height + 0.5 < a.get_preferred_height(-1)[1] &&
                a.clutter_text.get_layout().get_pixel_size()[1] / a.clutter_text.get_resource_scale() >
                    a.clutter_text.height + 1)
                faults.push(`${what}: «${a.text}» is cut at the top or bottom`);
            if (button && a !== dnd && a !== clear && a.height + 0.5 < a.width)
                faults.push(`${what}: ${a.style_class} is squeezed to ${a.width}x${a.height}`);
            a.get_children().forEach(c => walk(c, inList || a === scroll));
        };
        walk(clock.menu.box, false);
        for (const [i, p] of found.entries()) {
            for (const q of found.slice(i + 1)) {
                if (p.a.contains(q.a) || q.a.contains(p.a))
                    continue;
                const dx = Math.min(p.x + p.w, q.x + q.w) - Math.max(p.x, q.x);
                const dy = Math.min(p.y + p.h, q.y + q.h) - Math.max(p.y, q.y);
                if (dx > 1 && dy > 1)
                    faults.push(`${what}: «${p.name}» is covered by «${q.name}»`);
            }
        }
        if (scroll.get_children().some(c => c instanceof St.ScrollBar && c.visible && c.width > 0))
            faults.push(`${what}: the scroll bar shows`);
    };

    await enable(false);
    await open();
    await close();
    const stock = window();
    await enable(true);

    await display(2, 0);
    await open();
    fits('empty');
    must(list._placeholder.visible, 'no placeholder in an empty list');
    const dndPlace = JSON.stringify(box(dnd));
    must(!clear.visible || clear.opacity === 0, '«Clear» shows with nothing to clear');
    readable('empty, 2 turned 0');
    await shot('empty');
    await close();
    for (const [scale, rotation] of [[1.74, 0], [1.74, 1], [2, 1]]) {
        await display(scale, rotation);
        await open();
        readable(`empty, ${scale} turned ${rotation}`);
        if (rotation === 1 && scale === 1.74)
            await shot('empty-wide');
        await close();
    }
    await display(2, 0);

    const notify = (title, body, iconName) => {
        const source = new MessageTray.Source({title, iconName});
        Main.messageTray.add(source);
        const notification = new MessageTray.Notification({source, title, body});
        notification.acknowledged = true;
        source.addNotification(notification);
    };
    notify('T2', 'Пакет интернета: осталось 12 ГБ.', 'network-cellular-signal-excellent-symbolic');
    notify('Обновление', 'Новое ядро готово. Перезагрузите телефон.', 'preferences-system-notifications-symbolic');
    await sleep(1500);
    await open();
    fits('two');
    must(box(dnd).join() === JSON.parse(dndPlace).join() || box(dnd)[0] === JSON.parse(dndPlace)[0],
        `«Do Not Disturb» moved: ${box(dnd)} was ${dndPlace}`);
    must(clear.visible && clear.opacity === 255, '«Clear» is hidden with notifications');
    const [, ly] = box(list), [, cy, , ch] = box(clock._calendar);
    must(ly >= cy + ch, `notifications are not below the calendar in portrait: ${ly} < ${cy + ch}`);
    readable('two notifications');
    const times = [];
    const clocks = a => a.style_class === 'event-time' ? times.push(a.text) : a.get_children().forEach(clocks);
    clocks(view);
    must(times.length === 2 && times.every(t => t === 'сейчас' || t === 'now'), `the times are ${times}`);
    await shot('portrait');
    await close();

    for (let i = 0; i < 13; i++)
        notify(`Сообщение ${i + 1}`, 'Текст уведомления в две строки, чтобы список стал длинным.', 'mail-unread-symbolic');
    await sleep(2000);
    for (const [scale, rotation] of [[1.5, 0], [1.74, 0], [2, 0], [1.5, 1], [1.74, 1], [2, 1], [1.5, 3], [1.74, 3], [2, 3]]) {
        await display(scale, rotation);
        const panel = JSON.stringify(box(Main.panel));
        await open();
        const what = `${scale} turned ${rotation}`;
        fits(what);
        const {upper, page_size: page} = scroll.vadjustment;
        must(upper > page + 1, `${what}: 15 notifications do not scroll: ${upper} in ${page}`);
        const width = box(clock.menu.box)[2];
        must(Math.abs(width - (rotation ? 760 : 420)) < 2, `${what}: the window is ${width} wide`);
        if (rotation) {
            const [lx, , lw] = box(list), [kx] = box(clock._calendar);
            must(lx + lw <= kx, `${what}: notifications are not left of the calendar`);
        }
        readable(what);
        if (scale !== 1.5)
            await shot(`${scale}-${rotation}`);
        await close();
        must(JSON.stringify(box(Main.panel)) === panel, `${what}: the panel moved`);
        print(`  ${what}: fits`);
    }

    // A finger scrolls the list, the calendar stays.
    await display(2, 0);
    await open();
    const touch = Clutter.get_default_backend().get_default_seat().create_virtual_device(Clutter.InputDeviceType.TOUCHSCREEN_DEVICE);
    const [x, y, w, h] = box(scroll);
    const at = JSON.stringify(box(clock._calendar));
    // The first event of a new device is lost.
    const [hx, hy, hw, hh] = box(clock._date);
    touch.notify_touch_down(GLib.get_monotonic_time(), 0, hx + hw / 2, hy + hh / 2);
    touch.notify_touch_up(GLib.get_monotonic_time(), 0);
    await sleep(400);
    must(clock.menu.isOpen, 'a tap on the date closed the window');
    scroll.vadjustment.value = 0;
    touch.notify_touch_down(GLib.get_monotonic_time(), 0, x + w / 2, y + h - 30);
    for (let i = 1; i <= 8; i++) {
        await sleep(20);
        touch.notify_touch_motion(GLib.get_monotonic_time(), 0, x + w / 2, y + h - 30 - i * (h - 60) / 8);
    }
    touch.notify_touch_up(GLib.get_monotonic_time(), 0);
    await sleep(500);
    must(scroll.vadjustment.value > 20, `a finger does not scroll the list: ${scroll.vadjustment.value}`);
    must(JSON.stringify(box(clock._calendar)) === at, 'the calendar moved with the list');
    must(clock.menu.isOpen, 'a swipe over a notification opened it');
    await close();

    // Off with notifications in the list, then clear and on again.
    await enable(false);
    await open();
    const messages = [];
    const find = a => a.style_class?.split(' ').includes('message') ? messages.push(a) : a.get_children().forEach(find);
    find(view);
    must(messages.length && messages.every(m => m._header.get_parent() === m.child && m._header.get_child_at_index(0).visible),
        'the notifications are not restored');
    await close();
    view.clear();
    await sleep(2000);
    await open();
    await close();
    must(window() === stock, `the stock window was not restored\n${stock}\n${window()}`);
    for (let i = 0; i < 3; i++) {
        await enable(true);
        await enable(false);
        await open();
        await close();
        must(window() === stock, `cycle ${i}: the stock window was not restored\n${stock}\n${window()}`);
    }
    // The cards under the calendar. This system has no calendars, clocks or weather, so
    // stand-ins make GNOME show the three cards.
    const events = new (GObject.registerClass(class extends Calendar.EventSourceBase {
        get isLoading() {
            return false;
        }

        get hasCalendars() {
            return true;
        }

        requestRange() {}

        getEvents(begin, end) {
            return (this.list ?? []).filter(e => e.date >= begin && e.date < end);
        }

        hasEvents() {
            return false;
        }
    }))();
    const {_eventsItem, _clocksItem, _weatherItem} = clock;
    const cards = [_eventsItem, _clocksItem, _weatherItem];
    const app = {app_info: {has_key: () => false}, activate() {}};
    _eventsItem.setEventSource(events);
    _clocksItem._appSystem = _weatherItem._weatherClient._appSystem = {lookup_app: () => app};
    _clocksItem._sync();
    _weatherItem._weatherClient._onInstalledChanged();
    const places = ['org.gnome.shell.world-clocks', 'org.gnome.shell.weather']
        .map(id => new Gio.Settings({schema_id: id}));
    const city = GWeather.Location.get_world().find_nearest_city(55.75, 37.62).serialize();
    // Fills or empties the cards, in the order of the window.
    const fill = async (...which) => {
        const now = new Date();
        events.list = which[0] ? [{summary: 'Встреча', date: now, end: now}] : [];
        events.emit('changed');
        places.forEach((settings, i) => settings.set_value('locations', new GLib.Variant('av', which[i + 1] ? [city] : [])));
        await sleep(600);
    };
    const visible = () => cards.map(c => c.visible).join();
    await fill(false, false, false);
    must(visible() === 'true,true,true', `GNOME shows the empty cards as ${visible()}`);
    await enable(true);
    for (const [scale, rotation] of [[2, 0], [2, 1], [2, 3], [1.74, 0], [1.74, 1], [1.74, 3]]) {
        const what = `cards, ${scale} turned ${rotation}`;
        await display(scale, rotation);
        await open();
        must(visible() === 'false,false,false', `${what}: empty cards show: ${visible()}`);
        if (scale === 2 && rotation < 2)
            await shot(`no-cards-${rotation}`);
        for (const which of [[true, false, false], [false, true, false], [false, false, true], [true, true, true]]) {
            await fill(...which);
            must(visible() === which.join(), `${what}: the cards are ${visible()}, filled ${which}`);
        }
        fits(what);
        readable(what);
        if (scale === 2 && rotation < 2)
            await shot(`cards-${rotation}`);
        // Another day has no events.
        const tomorrow = new Date();
        tomorrow.setDate(tomorrow.getDate() + 1);
        clock._calendar.setDate(tomorrow);
        await sleep(300);
        must(visible() === 'false,true,true', `${what}: on another day the cards are ${visible()}`);
        await fill(false, false, false);
        must(visible() === 'false,false,false', `${what}: emptied cards show: ${visible()}`);
        await close();
        print(`  ${what}: hidden while empty`);
    }
    await display(2, 0);
    await enable(false);
    must(visible() === 'true,true,true', `disable() did not give the cards back: ${visible()}`);
    await fill(true, true, true);
    await fill(false, false, false);
    must(visible() === 'true,true,true', `the disabled extension still hides cards: ${visible()}`);
    for (let i = 0; i < 2; i++) {
        await enable(true);
        must(visible() === 'false,false,false', `enabled again: empty cards show: ${visible()}`);
        await enable(false);
        must(visible() === 'true,true,true', `cycle ${i}: the cards are not given back: ${visible()}`);
    }
    // The next case starts with the settings of this one.
    [...new Set(faults)].forEach(f => print(`  fault: ${f}`));
    must(!faults.length, `${new Set(faults).size} labels cut short or covered`);
    print('OK: the window of the clock');
}

// A long press starts its drag later, so the window preview can be gone by then. Such a
// drag must not take the input. A drag of a live preview works as before.
async function drag() {
    const native = () => {
        const probe = new Clutter.Actor();
        const proto = Object.getPrototypeOf(DND.makeDraggable(probe, {manualMode: true}));
        probe.destroy();
        return proto.startDrag;
    };
    Main.overview.hide();
    await until('desktop', () => !Main.overview.visible);
    // The settings remember the extension from the previous case.
    Main.extensionManager.disableExtension(UUID);
    await until('disable', () => !Main.extensionManager.lookup(UUID).stateObj?._active);
    const stockMethod = native();
    must(Main.extensionManager.enableExtension(UUID), 'cannot enable the extension');
    await until('extension', () => Main.extensionManager.lookup(UUID)?.stateObj?._layoutKey);
    for (let i = 0; i < 3; i++)
        await createTestWindow({width: 300, height: 300});
    await waitTestWindows();
    const windows = () => global.get_window_actors().map(a => a.meta_window)
        .filter(w => w.get_window_type() === Meta.WindowType.NORMAL);
    await until('windows', () => windows().length === 3);
    // A third workspace, so that the overview shows the thumbnails to drop on.
    windows()[0].change_workspace_by_index(1, true);
    await until('workspaces', () => global.workspace_manager.n_workspaces === 3);
    await sleep(500);

    const previews = () => {
        const found = [];
        const walk = actor => {
            if (actor.constructor.name.includes('WindowPreview') && actor.mapped)
                found.push(actor);
            else
                actor.get_children().forEach(walk);
        };
        walk(Main.layoutManager.overviewGroup);
        const active = global.workspace_manager.get_active_workspace();
        return found.filter(p => p.metaWindow.get_workspace() === active);
    };
    const open = async () => {
        Main.overview.show();
        await until('overview', () => Main.overview.visible && !Main.overview.animationInProgress &&
            previews().length > 0);
        await sleep(800 * PATIENCE);
    };
    const close = async () => {
        Main.overview.hide();
        await until('desktop', () => !Main.overview.visible);
        await sleep(300);
        must(Main.modalCount === 0, `modalCount is ${Main.modalCount} after the overview`);
        must(!global.stage.get_grab_actor(), `input is still grabbed by ${global.stage.get_grab_actor()}`);
    };

    // A real touch: a live preview goes to another workspace.
    const touch = Clutter.get_default_backend().get_default_seat()
        .create_virtual_device(Clutter.InputDeviceType.TOUCHSCREEN_DEVICE);
    const now = () => GLib.get_monotonic_time();
    const middle = actor => {
        const [x, y] = actor.get_transformed_position();
        const [w, h] = actor.get_transformed_size();
        return [x + w / 2, y + h / 2];
    };
    const move = async () => {
        await open();
        const [preview] = previews();
        const {metaWindow} = preview;
        const thumbnail = Main.overview._overview.controls._thumbnailsBox._thumbnails[1];
        const [fromX, fromY] = middle(preview);
        const [toX, toY] = middle(thumbnail);
        const modal = Main.modalCount;
        touch.notify_touch_down(now(), 0, fromX, fromY);
        await sleep(50);
        for (let i = 1; i <= 10; i++) {
            touch.notify_touch_motion(now(), 0, fromX + (toX - fromX) * i / 10, fromY + (toY - fromY) * i / 10);
            await sleep(30);
        }
        must(preview.inDrag && Main.modalCount === modal + 1, `no drag: ${preview.inDrag}, ${Main.modalCount}`);
        await sleep(300);
        touch.notify_touch_up(now(), 0);
        await until('drop', () => metaWindow.get_workspace().index() === 1 && Main.modalCount === modal,
            () => `workspace ${metaWindow.get_workspace().index()}, modalCount ${Main.modalCount}`);
        await close();
    };
    await move();
    print('OK 1: a live window preview is dragged to another workspace');

    await open();
    const [preview] = previews();
    const draggable = preview._draggable;
    const [x, y] = middle(preview);
    const modal = Main.modalCount;
    preview.destroy();
    let error = null;
    try {
        draggable.startDrag(x, y, global.get_current_time());
    } catch (e) {
        error = e;
    }
    const after = Main.modalCount;
    must(!error && after === modal, `removed preview: ${error}, modalCount ${modal} became ${after}`);
    await close();
    print('OK 2: a drag of a removed preview does not take the input');

    // The overview builds the previews again.
    await move();
    print('OK 3: the next drag still works');

    Main.extensionManager.disableExtension(UUID);
    await until('disable', () => !Main.extensionManager.lookup(UUID).stateObj?._active);
    must(native() === stockMethod, 'disable() did not give startDrag back');
    await destroyTestWindows();
    print('OK 4: disable() restores startDrag');
}

// The erase key in real clients. WebKitGTK ignores the request to delete the text before
// the cursor, so the key has to send BackSpace, and nothing may keep it pressed.
async function erase() {
    Main.overview.hide();
    await until('desktop', () => !Main.overview.visible);
    new Gio.Settings({schema_id: 'org.gnome.desktop.a11y.applications'}).set_boolean('screen-keyboard-enabled', true);
    await until('keyboard', () => Main.keyboard.keyboardActor);
    const actor = Main.keyboard.keyboardActor;
    const controller = actor._keyboardController;
    const enable = async () => {
        must(Main.extensionManager.enableExtension(UUID), 'cannot enable the extension');
        await until('own keyboard', () => Main.extensionManager.lookup(UUID).stateObj?._keys);
    };
    await enable();
    const ext = Main.extensionManager.lookup(UUID).stateObj;
    const touch = Clutter.get_default_backend().get_default_seat().create_virtual_device(Clutter.InputDeviceType.TOUCHSCREEN_DEVICE);

    const file = '/tmp/erase-value';
    const value = () => new TextDecoder().decode(GLib.file_get_contents(file)[1]);
    const expect = async (what, ready) => {
        await until(what, () => ready(value()), () => `value "${value()}"`);
        return value();
    };
    const type = async text => {
        const want = value() + text;
        for (const c of text) {
            await controller.commit(c, new Set());
            await sleep(60);
        }
        await expect(`typed "${text}"`, v => v === want);
    };
    const tap = () => {
        controller.toggleDelete(true);
        controller.toggleDelete(false);
    };
    // Once released, the field has to keep what is left in it.
    const stays = async what => {
        await sleep(200);
        const left = value();
        await sleep(1200);
        must(left && value() === left, `${what}: the erase goes on, "${left}" then "${value()}"`);
    };

    for (const kind of ['web-text', 'web-email', 'web-password', 'gtk3-text', 'gtk3-password', 'gtk4-text']) {
        GLib.file_set_contents(file, 'loading');
        const [, pid] = GLib.spawn_async(null, ['python3', '/home/tester/erase-client.py', kind],
            GLib.get_environ().concat(['GDK_BACKEND=wayland']), GLib.SpawnFlags.SEARCH_PATH, null);
        try {
            const find = () => global.get_window_actors().find(a => a.meta_window.title === `erase ${kind}`);
            await until(`window ${kind}`, () => find() && value() === '');
            await sleep(1000);
            find().meta_window.activate(global.get_current_time());
            await sleep(500);
            // WebKit needs a real tap on the field, the focus of the page is not enough.
            const r = find().meta_window.get_frame_rect();
            touch.notify_touch_down(GLib.get_monotonic_time(), 0, r.x + r.width / 2, r.y + r.height / 2);
            await sleep(80);
            touch.notify_touch_up(GLib.get_monotonic_time(), 0);
            await until(`input method in ${kind}`, () => Main.inputMethod.currentFocus);
            Main.keyboard.open(Main.layoutManager.focusIndex);
            await until(`keyboard in ${kind}`, () => Main.keyboard.visible);
            await sleep(500);

            await type('abcdef');
            tap();
            await expect(`${kind}: one tap`, v => v === 'abcde');
            tap();
            await expect(`${kind}: two taps`, v => v === 'abcd');
            await sleep(700);
            must(value() === 'abcd', `${kind}: a tap repeats, "${value()}"`);
            controller.toggleDelete(true);
            await expect(`${kind}: hold`, v => v === '');
            controller.toggleDelete(false);

            // A latched Ctrl erases a word, in a password field everything.
            await type('one two');
            ext._mods.add('Control');
            tap();
            // An email field also takes the space at the end off its value.
            const word = kind.endsWith('password') ? '' : kind === 'web-email' ? 'one' : 'one ';
            await expect(`${kind}: Ctrl and erase`, v => v === word);
            must(!ext._mods.size && !ext._erasing, `${kind}: Ctrl or erase stays pressed`);
            print(`  ${kind}: taps, hold, Ctrl`);

            if (kind === 'web-text') {
                await type('abcdefghij'.repeat(6));
                controller.toggleDelete(true);
                await sleep(600);
                Main.keyboard.close();
                await until('keyboard closed', () => !actor.visible);
                await stays('closed keyboard');
                must(!ext._erasing, 'closed keyboard: erase stays pressed');
                controller.toggleDelete(false);

                Main.keyboard.open(Main.layoutManager.focusIndex);
                await until('keyboard again', () => Main.keyboard.visible);
                await sleep(500);
                controller.toggleDelete(true);
                await sleep(600);
                Main.extensionManager.disableExtension(UUID);
                await until('disable', () => !ext._active);
                await stays('disabled extension');
                must(!Object.hasOwn(controller, 'toggleDelete'), 'disable() does not give toggleDelete back');
                print(`  ${kind}: closed keyboard and disable() release the key`);
                await enable();
            }
        } finally {
            GLib.spawn_command_line_sync(`kill ${pid}`);
            await sleep(1000);
        }
    }
    print('OK 1: erase');
}

// The dock and the genie, see dock.js and windows.js.
const DOCK_APPS = ['Files', 'Terminal', 'Camera', 'Browser', 'Music'].map(n => `org.spacewar.${n}.desktop`);
const PATH_OF_STAGE = () => [global.screen_width, global.screen_height];

async function dockRig() {
    Main.overview.hide();
    await until('desktop', () => !Main.overview.visible);
    Main.extensionManager.disableExtension(UUID);
    await until('disable', () => !Main.extensionManager.lookup(UUID).stateObj?._active);
    new Gio.Settings({schema_id: 'org.gnome.shell'}).set_strv('favorite-apps', DOCK_APPS);
    await sleep(500);
    const stockGesture = Main.keyboard._bottomDragAction;
    const before = stock();
    const system = Shell.AppSystem.get_default();
    const touch = Clutter.get_default_backend().get_default_seat()
        .create_virtual_device(Clutter.InputDeviceType.TOUCHSCREEN_DEVICE);
    const rig = {stockGesture, before};
    const now = () => GLib.get_monotonic_time();
    rig.ext = () => Main.extensionManager.lookup(UUID).stateObj;
    rig.dock = () => rig.ext()._dockArea?.dock;
    rig.genies = () => rig.ext()._dockArea?.genies;
    rig.enable = async () => {
        must(Main.extensionManager.enableExtension(UUID), 'cannot enable the extension');
        await until('dock', () => rig.ext()?._dockArea?.dock && rig.ext()._layoutKey);
        await sleep(800 * PATIENCE);
    };
    rig.app = i => system.lookup_app(DOCK_APPS[i]);
    rig.window = i => rig.app(i).get_windows()[0];
    rig.actor = i => rig.window(i)?.get_compositor_private();
    rig.layers = () => Main.uiGroup.get_children().filter(c => c.constructor.$gtype.name.includes('GenieLayer'));
    rig.shown = () => rig.dock()._shown.target === 1 && !rig.dock()._shown.moving;
    rig.hidden = () => !rig.dock().actor.visible;
    rig.still = () => rig.layers().length === 0 && rig.genies()?.running === 0;
    rig.down = (x, y) => touch.notify_touch_down(now(), 0, x, y);
    rig.move = (x, y) => touch.notify_touch_motion(now(), 0, x, y);
    rig.up = () => touch.notify_touch_up(now(), 0);
    rig.tap = async (x, y) => {
        rig.down(x, y);
        await sleep(80);
        rig.up();
        await sleep(100);
    };
    const middle = actor => {
        const [x, y, w, h] = box(actor);
        return [x + w / 2, y + h / 2];
    };
    rig.icon = i => middle(rig.dock()._items.at(i).actor);
    // The full wave on the first, a middle and the last icon: the plate is on the screen.
    rig.wholeWave = async (where, pictures = false) => {
        const d = rig.dock();
        for (const [tag, i, name] of [['first', 0, 'Файлы'], ['middle', 2, 'Камера'], ['last', -1, 'Все приложения']]) {
            const [x, y] = rig.icon(i);
            rig.down(x - 14, y);
            await sleep(60);
            rig.move(x, y);
            await until(`${where}: wave on the ${tag}`, () => d._wave.x === 1, () => `${d._wave.x}`);
            await sleep(300);
            const [px, , pw] = box(d._plate);
            const area = workArea();
            print(`  ${where}, ${tag}: plate from ${px} to ${px + pw}, fit ${d._fit.toFixed(3)}`);
            must(px >= area[0] && px + pw <= area[0] + area[2], `${where}, ${tag}: plate ${[px, pw]} leaves ${area}`);
            must(d._name.text === name, `${where}, ${tag}: ${d._name.text} under the finger`);
            if (pictures)
                await full(`dock-wave-${tag}`);
            rig.move(x, y - 250);
            rig.up();
            await until(`${where}: wave gone`, () => d._wave.x === 0);
        }
    };
    rig.tapIcon = i => rig.tap(...rig.icon(i));
    // Up from the bottom edge by far. rest: the finger stops before it leaves.
    rig.pull = async (far, {steps = 12, rest = true, release = true} = {}) => {
        const [width, height] = PATH_OF_STAGE();
        rig.down(width / 2, height - 4);
        await sleep(40);
        for (let i = 1; i <= steps; i++) {
            rig.move(width / 2, height - 4 - far * i / steps);
            await sleep(16);
        }
        if (rest)
            await sleep(250);
        if (release) {
            rig.up();
            await sleep(100);
        }
    };
    rig.open = async i => {
        rig.app(i).activate();
        await until(`window of ${DOCK_APPS[i]}`, () => rig.actor(i)?.width > 100 && rig.window(i).has_focus());
        await sleep(1200 * PATIENCE);
    };
    rig.closeAll = async () => {
        for (let i = 0; i < DOCK_APPS.length; i++)
            rig.app(i).get_windows().forEach(w => w.delete(global.get_current_time()));
        await until('no windows', () => global.get_window_actors().length === 0);
        await sleep(500);
    };
    rig.restored = i => {
        const actor = rig.actor(i);
        must(!rig.window(i).minimized && actor.visible && actor.opacity === 255 && actor.scale_x === 1,
            `window ${i}: minimized ${rig.window(i).minimized}, visible ${actor.visible}, opacity ${actor.opacity}`);
    };
    return rig;
}

const near = (a, b, d = 1.5) => Math.abs(a - b) <= d;
const full = name => shot(name, global.screen_height);

async function dock() {
    const rig = await dockRig();
    await rig.enable();
    const d = rig.dock();
    const items = d._items;
    await until('dock shown', rig.shown);
    const [width, height] = PATH_OF_STAGE();
    must(width === 540 && height === 1200, `the screen is ${width}x${height}`);

    // Sizes of the sketch: icons 64 at 80, plate 92, 34 above the lower edge, centred. The
    // whole dock shrinks so that its widest wave fits this narrow screen.
    must(items.map(i => i.kind).join() === 'app,app,app,app,app,separator,apps', `items ${items.map(i => i.kind)}`);
    const k = d._fit;
    const plate = box(d._plate);
    must(k > 0.88 && k < 0.95, `the dock shrinks by ${k}`);
    // The ends of the plate keep their 10 px.
    must(near(plate[2], 497 * k + 20) && near(plate[3], 92) && near(plate[1] + plate[3], height - 34) &&
        near(plate[0] + plate[2] / 2, width / 2), `plate ${plate}`);
    for (let i = 0; i < 5; i++) {
        const [x, y, w] = box(items[i].actor);
        must(near(w, 64 * k) && near(y, plate[1] + 46 - 32 * k) && (!i || near(x - box(items[i - 1].actor)[0], 80 * k)),
            `icon ${i}: ${box(items[i].actor)}`);
    }
    const tile = box(items.at(-1).actor.get_child());
    must(near(tile[2], 64 * k) && near(tile[3], 64 * k), `all applications: ${tile}, an icon is ${64 * k}`);
    must(rig.stockGesture.get_actor() === null, 'GNOME still opens the keyboard from the bottom edge');
    await full('dock-desktop');
    print('OK 1: sizes of the dock, the keyboard swipe gives way');

    // The wave: the icon under the finger grows, the place under it stays.
    const [x, y] = rig.icon(2);
    // A finger that moves does not ask for the menu.
    rig.down(x - 14, y);
    await sleep(60);
    rig.move(x, y);
    await sleep(900 * PATIENCE);
    let [ix, , iw] = box(items[2].actor);
    must(near(iw, 64 * 1.52 * k, 2) && ix < x && x < ix + iw, `waved icon ${box(items[2].actor)}, finger ${x}`);
    must(d._name.opacity === 255 && d._name.text === 'Камера', `name ${d._name.text} ${d._name.opacity}`);
    await full('dock-wave');
    rig.move(x + 57 * k + 6, y);
    await sleep(500);
    [ix, , iw] = box(items[3].actor);
    must(d._name.text === 'Браузер' && ix < x + 57 * k + 6 && x + 57 * k + 6 < ix + iw, `${d._name.text} ${box(items[3].actor)}`);
    rig.move(x, y - 250);
    await sleep(300);
    must(d._hot === -1, 'a finger far above the dock still aims');
    rig.up();
    await sleep(800);
    must(rig.app(2).state === Shell.AppState.STOPPED, 'a cancelled wave started an application');
    must(near(box(items[2].actor)[2], 64 * k), 'the wave stays');
    await rig.wholeWave('portrait', true);
    print('OK 2: wave, name, cancel upwards, the whole plate stays on the screen');

    // A tap starts with a hop. The maximized window takes the whole height.
    await rig.tapIcon(0);
    let hop = 0;
    for (let i = 0; i < 12; i++) {
        hop = Math.max(hop, Math.abs(items[0].hop.x));
        await sleep(40);
    }
    must(hop > 8, `no hop: ${hop}`);
    await until('window', () => rig.window(0)?.has_focus());
    await until('dock hidden', rig.hidden);
    await until('genie over', rig.still);
    await sleep(1200);
    rig.restored(0);
    // No frame is asked for at rest.
    await until('the dock rests', () => !d.motion._timeline,
        () => `${d.motion._live.size} springs, ${d.motion._tickers.size} tickers`);
    const area = workArea();
    must(near(area[1] + area[3], height), `the dock reserves space: ${area}`);
    await full('dock-window');
    print('OK 3: tap starts the application with a hop, the dock gives the window its place');

    // The gesture: 110 brings the dock, further the window follows the finger.
    await rig.pull(40);
    await until('dock hidden again', rig.hidden);
    await rig.pull(100);
    await until('dock called', rig.shown);
    rig.restored(0);
    await rig.tap(width / 2, 400);
    await until('a touch elsewhere puts it away', rig.hidden);
    await rig.pull(250, {release: false});
    await sleep(300);
    const [layer] = rig.layers();
    must(layer && near(layer.progress, (250 - 130) / 520 * 0.8, 0.02) && rig.actor(0).opacity === 0,
        `no window under the finger: ${layer?.progress}`);
    await full('genie-pull');
    rig.up();
    await until('window back', () => rig.still() && rig.shown());
    rig.restored(0);
    await rig.tap(width / 2, 400);
    await until('dock away', rig.hidden);
    await rig.pull(380);
    await until('minimized', () => rig.window(0).minimized && rig.still() && rig.shown());
    must(rig.actor(0).opacity === 255 && items[0].dot.visible, 'no dot or the window stays transparent');
    await full('dock-minimized');
    print('OK 4: pull: 40 nothing, 100 the dock, 250 the window follows and returns, 380 minimizes');

    // A tap restores out of the icon, a tap on the one in front minimizes.
    await rig.tapIcon(0);
    await until('genie out', () => rig.layers().length === 1);
    await until('restored', () => !rig.window(0).minimized && rig.still());
    rig.restored(0);
    await rig.pull(150, {rest: false});
    // A quick flick minimizes before 300.
    await until('flick', () => rig.window(0).minimized && rig.still());
    await rig.tapIcon(0);
    await until('restored again', () => !rig.window(0).minimized && rig.still() && rig.hidden());
    await rig.pull(100);
    await until('dock called', rig.shown);
    await rig.tapIcon(0);
    await until('minimized by its icon', () => rig.window(0).minimized && rig.still());
    print('OK 5: restore, a quick flick, a tap on the front application minimizes');

    // A second window, another workspace, two applications.
    await rig.open(1);
    await rig.pull(100);
    await until('dock called', rig.shown);
    await rig.tapIcon(0);
    await until('restored', () => !rig.window(0).minimized && rig.window(0).has_focus() && rig.still());
    await rig.pull(100);
    await until('dock called', rig.shown);
    await rig.tapIcon(1);
    await until('raised', () => rig.window(1).has_focus() && !rig.window(0).minimized);
    rig.app(1).open_new_window(-1);
    await until('second window', () => rig.app(1).get_windows().length === 2);
    await sleep(1500 * PATIENCE);
    const [last] = rig.app(1).get_windows();
    await rig.pull(100);
    await until('dock called', rig.shown);
    await rig.tapIcon(1);
    await until('the last window minimizes', () => last.minimized && rig.still());
    must(rig.app(1).get_windows().filter(w => w.minimized).length === 1, 'both windows are gone');
    const spaces = global.workspace_manager;
    rig.window(0).change_workspace_by_index(1, true);
    await sleep(800);
    await rig.pull(100);
    if (!rig.shown())
        await until('dock', rig.shown);
    await rig.tapIcon(0);
    await until('to its workspace', () => spaces.get_active_workspace_index() === rig.window(0).get_workspace().index() &&
        rig.window(0).has_focus());
    print('OK 6: second window, another workspace');

    await rig.closeAll();
    await until('desktop dock', rig.shown);
    await rig.pull(380);
    await sleep(500);
    must(rig.shown() && rig.still(), 'the gesture did something on the desktop');
    const [mx, my] = rig.icon(1);
    rig.down(mx, my);
    await sleep(1000);
    rig.up();
    await until('menu', () => d._menu?.isOpen);
    await sleep(700);
    must(rig.app(1).state === Shell.AppState.STOPPED, 'a long press started the application');
    await full('dock-menu');
    d._menu.close();
    await until('menu closed', () => !d._menu);
    await sleep(500);
    must(Main.modalCount === 0, `modalCount ${Main.modalCount}`);
    await rig.tapIcon(-1);
    await until('all applications', () => Main.overview.visible && !Main.overview.animationInProgress);
    await sleep(800);
    must(rig.hidden(), 'the dock stays over the overview');
    Main.overview.hide();
    await until('desktop', () => !Main.overview.visible);
    await until('dock back', rig.shown);
    print('OK 7: desktop gesture does nothing, long press menu, all applications');

    // Locking removes all of it and gives GNOME its swipe back.
    // Without the fade: it would blank the screen again after the unlock.
    Main.screenShield.lock(false);
    await until('lock', () => Main.sessionMode.isLocked);
    await sleep(500);
    must(!rig.dock() && rig.stockGesture.get_actor() === global.stage, 'the dock stays on the lock screen');
    Main.screenShield.deactivate(true);
    await until('unlock', () => !Main.sessionMode.isLocked && !Main.screenShield.active && rig.dock(),
        () => `locked ${Main.sessionMode.isLocked}, shield ${Main.screenShield.active}`);
    await sleep(800);

    // Turned: below, in the middle of what is left beside the camera.
    for (const [rotation, side] of [[1, 'right'], [3, 'left']]) {
        await display(2, rotation);
        await sleep(800);
        const d2 = rig.dock();
        await until('shown', rig.shown);
        const [sw, sh] = PATH_OF_STAGE();
        const area2 = workArea();
        const p = box(d2._plate);
        must(sw === 1200 && area2[2] < sw && near(p[0] + p[2] / 2, area2[0] + area2[2] / 2) &&
            near(p[1] + p[3], sh - 34) && p[0] >= area2[0] && p[0] + p[2] <= area2[0] + area2[2],
            `camera ${side}: plate ${p}, work area ${area2}`);
        must(d2._fit === 1, `camera ${side}: the dock shrinks by ${d2._fit}`);
        await rig.wholeWave(`camera ${side}`);
        await full(`dock-camera-${side}-desktop`);
        const [wx, wy] = rig.icon(2);
        rig.down(wx - 14, wy);
        await sleep(60);
        rig.move(wx, wy);
        await sleep(900);
        await full(`dock-camera-${side}-wave`);
        rig.move(wx, wy - 250);
        rig.up();
        await rig.open(0);
        await full(`dock-camera-${side}-window`);
        await rig.pull(300, {release: false});
        await sleep(300);
        await full(`dock-camera-${side}-pull`);
        rig.up();
        await until('back', rig.still);
        await sleep(500);
        await rig.pull(380);
        await until('minimized', () => rig.window(0).minimized && rig.still() && rig.shown());
        await full(`dock-camera-${side}-minimized`);
        await rig.closeAll();
    }
    await display(2, 0);
    await sleep(800);
    print('OK 8: camera right and left: the dock clears the camera strip');

    // More than fits: the dock scrolls under the finger near an end.
    const settings = new Gio.Settings({schema_id: 'org.gnome.shell'});
    settings.set_strv('favorite-apps', [...DOCK_APPS, ...[1, 2, 3, 4].map(n => `org.spacewar.Extra${n}.desktop`)]);
    await until('ten items', () => rig.dock()._items.length === 11);
    await sleep(500);
    const d3 = rig.dock();
    const p = box(d3._plate);
    must(near(p[2], width - 16) && d3._limit > 100 && d3._scroll === -d3._limit, `plate ${p}, limit ${d3._limit}`);
    rig.down(width - 44, p[1] + 46);
    await sleep(60);
    rig.move(width - 30, p[1] + 46);
    await until('scrolled to the end', () => d3._scroll === d3._limit);
    await sleep(800);
    must(d3._name.text === 'Все приложения', `under the finger at the end: ${d3._name.text}`);
    await full('dock-scroll');
    rig.move(width - 30, p[1] - 250);
    rig.up();
    settings.set_strv('favorite-apps', DOCK_APPS);
    await until('seven items', () => rig.dock()._items.length === 7);
    print('OK 9: a long dock scrolls');

    // The keyboard: from a text field and from the panel. The dock gets out of its way.
    // The last step with a window: a headless GNOME on llvmpipe may crash when it goes.
    await rig.open(0);
    const field = rig.window(0).get_frame_rect();
    await rig.tap(field.x + field.width / 2, field.y + 90);
    await until('keyboard from the field', () => Main.keyboard.visible);
    await sleep(800);
    must(rig.hidden() && !rig.dock()._gesture.enabled, 'the dock or its gesture is over the keyboard');
    Main.keyboard.close();
    await until('keyboard closed', () => !Main.keyboard.visible);
    await sleep(500);
    rig.ext()._toggle();
    await until('keyboard from the panel', () => Main.keyboard.visible);
    Main.keyboard.close();
    await until('keyboard closed', () => !Main.keyboard.visible);
    print('OK 10: the keyboard opens from a field and from the panel');

    Main.extensionManager.disableExtension(UUID);
    await until('disable', () => !rig.ext()?._active);
    await sleep(500);
    must(rig.stockGesture.get_actor() === global.stage, 'the keyboard swipe was not given back');
    print('OK 11: disable() gives the swipe back');
}

async function genie() {
    const rig = await dockRig();
    await rig.enable();
    const [width, height] = PATH_OF_STAGE();
    const cycle = async (i, name) => {
        rig.window(i).minimize();
        await until(`${name} goes in`, () => rig.layers().length === 1, () => `${rig.genies().running}`);
        must(rig.actor(i).opacity === 0, `${name}: the window is painted twice`);
        await until(`${name} is in`, () => rig.still() && rig.window(i).minimized);
        must(rig.actor(i).opacity === 255, `${name}: opacity ${rig.actor(i).opacity}`);
        rig.window(i).unminimize();
        await until(`${name} comes out`, () => rig.layers().length === 1);
        await until(`${name} is out`, () => rig.still() && !rig.window(i).minimized);
        await sleep(300);
        rig.restored(i);
    };

    // A maximized window, step by step.
    await rig.open(0);
    await cycle(0, 'maximized');
    const at = async (i, tag) => {
        rig.window(i).minimize();
        await until('layer', () => rig.layers().length === 1);
        const [session] = rig.genies()._sessions.values();
        for (const p of [0, 0.25, 0.5, 0.75]) {
            session._spring.set(p);
            await sleep(400 * PATIENCE);
            await full(`${tag}-${String(p * 100).padStart(2, '0')}`);
        }
        session.go(1);
        await until('in', () => rig.still());
        await sleep(400);
        await full(`${tag}-100`);
    };
    await at(0, 'genie');
    rig.window(0).unminimize();
    await sleep(300);
    await until('out', () => rig.still() && !rig.window(0).minimized);
    print('OK 1: a maximized window flows in and out');

    // Fifty times: nothing is left behind.
    await sleep(800);
    // GNOME makes some actors of its own when it first needs them. Nothing of ours may stay,
    // and nothing may grow with the number of rounds.
    const actors = () => [...Main.uiGroup.get_children(), ...global.window_group.get_children()];
    const kind = a => `${a.constructor.$gtype.name} ${a.name ?? ''} ${a.style_class ?? ''}`.trim();
    const before = actors();
    for (let n = 0; n < 50; n++) {
        rig.window(0).minimize();
        await until('layer', () => rig.layers().length === 1);
        // Some in the middle of the way, some at its end.
        if (n % 5 === 0)
            await until('in', () => rig.still());
        else
            await sleep(30 + n % 7 * 25);
        rig.window(0).unminimize();
        // Shell hears of it a moment later.
        await sleep(100);
        await until('out', () => rig.still() && !rig.window(0).minimized, () => `${n}: ${rig.genies().running}`);
    }
    await sleep(1000);
    rig.restored(0);
    const added = actors().filter(a => !before.includes(a)).map(kind);
    print(`  new actors after 50 rounds: ${added.length} ${added.join(', ')}`);
    must(added.length < 10 && !added.some(name => /Genie|spacewar/i.test(name)) &&
        rig.layers().length === 0 && rig.genies().running === 0, `left behind: ${added.join(', ')}`);
    print('OK 2: 50 times in and out, no actor left, the window is visible');

    // A window that is not maximized, with its shadow, and a second window.
    const [, pid] = GLib.spawn_async(null, ['python3', '/home/tester/dock-client.py', 'org.spacewar.Terminal', 'Терминал', 'small'],
        GLib.get_environ().concat(['GDK_BACKEND=wayland']), GLib.SpawnFlags.SEARCH_PATH, null);
    await until('small window', () => rig.actor(1)?.width > 100 && rig.window(1).has_focus());
    await sleep(1500 * PATIENCE);
    const small = rig.actor(1), frame = rig.window(1).get_frame_rect();
    must(!rig.window(1).get_maximized() && small.width > frame.width, `frame ${frame.width}, actor ${small.width}`);
    // rounded-window-corners keeps the shadow of a window in an actor of its own.
    const shadow = new St.Widget();
    global.window_group.insert_child_below(shadow, small);
    small.rwcCustomData = {shadow};
    rig.window(1).minimize();
    await until('layer', () => rig.layers().length === 1);
    must(shadow.opacity === 0, `the shadow stays on the way in: ${shadow.opacity}`);
    const clone = rig.layers()[0].get_first_child();
    must(near(clone.x, small.x) && near(clone.width, small.width), `copy ${clone.x} ${clone.width}, window ${small.x} ${small.width}`);
    // The maximized window behind hides the dock, the icon comes up to take this one.
    await until('dock for the genie', () => rig.dock()._shown.target === 1);
    await until('in', () => rig.still());
    must(shadow.opacity === 255, `the shadow after the way in: ${shadow.opacity}`);
    rig.window(1).unminimize();
    await until('layer', () => rig.layers().length === 1);
    must(shadow.opacity === 0, `the shadow stays on the way out: ${shadow.opacity}`);
    await until('out', () => rig.still() && !rig.window(1).minimized);
    must(shadow.opacity === 255, `the shadow after the way out: ${shadow.opacity}`);
    delete small.rwcCustomData;
    shadow.destroy();
    await sleep(500);
    await at(1, 'genie-small');
    rig.window(1).unminimize();
    await sleep(300);
    await until('out', () => rig.still() && !rig.window(1).minimized);
    print('OK 3: a small window with a shadow');

    // A dialog of an application goes to the same icon, and with its parent.
    GLib.spawn_async(null, ['python3', '/home/tester/dock-client.py', 'org.spacewar.Browser', 'Браузер', 'dialog'],
        GLib.get_environ().concat(['GDK_BACKEND=wayland']), GLib.SpawnFlags.SEARCH_PATH, null);
    const all = () => rig.app(3).get_windows();
    const dialog = () => all().find(w => w.title.endsWith('диалог'));
    const parent = () => all().find(w => w.title === 'Браузер');
    await until('dialog', () => dialog() && parent() && dialog().get_compositor_private()?.width > 100);
    await sleep(1500 * PATIENCE);
    for (const [name, window] of [['dialog', dialog()], ['parent of a dialog', parent()]]) {
        if (!window.can_minimize())
            continue;
        window.minimize();
        await until(`${name} goes in`, () => rig.layers().length === 1);
        await until(`${name} is in`, () => rig.still() && window.minimized);
        window.unminimize();
        await until(`${name} comes out`, () => rig.layers().length === 1);
        await until(`${name} is out`, () => rig.still() && !window.minimized);
        await sleep(800);
        for (const w of all()) {
            const actor = w.get_compositor_private();
            must(actor.visible && actor.opacity === 255, `${name}: ${w.title} opacity ${actor.opacity}`);
        }
        print(`  ${name}: in and out`);
    }
    all().forEach(w => w.delete(global.get_current_time()));
    await until('closed', () => all().length === 0);
    print('OK 4: a dialog and its parent');

    const interrupted = async (name, action) => {
        rig.window(0).unminimize();
        rig.window(0).activate(global.get_current_time());
        await until('front', () => rig.still() && rig.window(0).has_focus());
        await sleep(600);
        rig.window(0).minimize();
        await until('layer', () => rig.layers().length === 1);
        await sleep(80);
        await action();
        await until(`${name}: no layer`, () => rig.layers().length === 0);
        await sleep(500);
    };
    await interrupted('rotation', () => display(2, 1));
    must(rig.actor(0).opacity === 255, 'rotated: the window stays transparent');
    await display(2, 0);
    print('OK 5: rotation in the middle of the way');

    const left = new St.Widget();
    global.window_group.add_child(left);
    rig.actor(0).rwcCustomData = {shadow: left};
    await interrupted('disable', async () => {
        must(left.opacity === 0, `the shadow stays on the way: ${left.opacity}`);
        Main.extensionManager.disableExtension(UUID);
        await until('disable', () => !rig.ext()?._active);
    });
    must(rig.actor(0).opacity === 255 && rig.stockGesture.get_actor() === global.stage, 'disable: not restored');
    must(left.opacity === 255, `disable(): the shadow is ${left.opacity}`);
    delete rig.actor(0).rwcCustomData;
    left.destroy();
    rig.window(0).unminimize();
    await sleep(800);
    rig.restored(0);
    await rig.enable();
    print('OK 6: disable() in the middle of the way');

    await interrupted('close', () => rig.window(0).delete(global.get_current_time()));
    await until('closed', () => !rig.window(0));
    must(rig.genies().running === 0, 'a session of a closed window');
    print('OK 7: the application closes in the middle of the way');

    // Another dock or effect of the owner takes precedence.
    const manager = Main.extensionManager;
    const fake = async (uuid, on) => {
        must(on ? manager.enableExtension(uuid) : manager.disableExtension(uuid), `cannot switch ${uuid}`);
        await until(uuid, () => (manager.lookup(uuid).state === 1) === on && rig.ext()?._active);
        await sleep(1200);
    };
    await rig.open(0);
    await fake('compiz-alike-magic-lamp-effect@hermes83.github.com', true);
    must(rig.dock() && !rig.genies(), 'the genie does not give way to magic lamp');
    rig.window(0).minimize();
    await sleep(150);
    must(rig.layers().length === 0, 'two effects at once');
    await sleep(600);
    rig.window(0).unminimize();
    await sleep(800);
    rig.restored(0);
    await fake('compiz-alike-magic-lamp-effect@hermes83.github.com', false);
    must(rig.genies(), 'the genie did not come back');
    await fake('dash-to-dock@micxgx.gmail.com', true);
    must(!rig.dock() && !rig.genies() && rig.stockGesture.get_actor() === global.stage, 'we do not give way to dash-to-dock');
    await fake('dash-to-dock@micxgx.gmail.com', false);
    must(rig.dock() && rig.genies() && rig.stockGesture.get_actor() === null, 'the dock did not come back');
    print('OK 8: gives way to magic lamp and dash-to-dock and comes back');

    St.Settings.get().inhibit_animations();
    rig.window(0).activate(global.get_current_time());
    await sleep(500);
    rig.window(0).minimize();
    await sleep(100);
    must(rig.layers().length === 0, 'the genie runs with animations off');
    St.Settings.get().uninhibit_animations();
    GLib.spawn_command_line_sync(`kill ${pid}`);
    await rig.closeAll();
    print('OK 9: no motion with animations off');
}

// The motion of the sketch with a real finger: the windows of the battery and the clock,
// press feedback, the slider, the month, notifications, the rotation and the lock screen.
async function motion() {
    Main.overview.hide();
    await until('desktop', () => !Main.overview.visible);
    Main.extensionManager.disableExtension(UUID);
    await until('disable', () => !Main.extensionManager.lookup(UUID).stateObj?._active);
    new Gio.Settings({schema_id: 'org.gnome.shell'}).set_strv('favorite-apps', DOCK_APPS);
    await display(2, 0);
    const stockClear = Main.panel.statusArea.dateMenu._messageList._messageView.clear;
    const ext = () => Main.extensionManager.lookup(UUID).stateObj;
    const enable = async () => {
        must(Main.extensionManager.enableExtension(UUID), 'cannot enable the extension');
        await until('motion', () => ext()?._moves && ext()._layoutKey);
        await sleep(1000 * PATIENCE);
    };
    const disable = async () => {
        Main.extensionManager.disableExtension(UUID);
        await until('disable', () => !ext()?._active);
        await sleep(400);
    };
    await enable();
    const {quickSettings: qs, dateMenu: clock} = Main.panel.statusArea;
    const touch = Clutter.get_default_backend().get_default_seat()
        .create_virtual_device(Clutter.InputDeviceType.TOUCHSCREEN_DEVICE);
    const now = () => GLib.get_monotonic_time();
    const down = (x, y) => touch.notify_touch_down(now(), 0, x, y);
    const move = (x, y) => touch.notify_touch_motion(now(), 0, x, y);
    const up = () => touch.notify_touch_up(now(), 0);
    const middle = actor => {
        const [x, y, w, h] = box(actor);
        return [x + w / 2, y + h / 2];
    };
    const tap = async actor => {
        const [x, y] = middle(actor);
        down(x, y);
        await sleep(60);
        up();
        await sleep(100);
    };
    // A finger that stays down at the end.
    const drag = async (x, y, dx, dy, {steps = 10, pause = 16} = {}) => {
        down(x, y);
        await sleep(40);
        for (let i = 1; i <= steps; i++) {
            move(x + dx * i / steps, y + dy * i / steps);
            await sleep(pause);
        }
        await sleep(250);
    };
    const full = name => shot(name, global.screen_height);
    const all = (actor, ok) => [...actor.visible && ok(actor) ? [actor] : [],
        ...actor.visible ? actor.get_children().flatMap(c => all(c, ok)) : []];
    const rows = menu => menu === qs.menu ? menu._grid.get_children().filter(c => c.visible && c.height)
        : [clock._date, clock._calendar, clock._messageList._scrollView];
    const resting = menu => menu.isOpen && menu._boxPointer.visible && menu._boxPointer.opacity === 255 &&
        menu._boxPointer.scale_x === 1 && menu._boxPointer.scale_y === 1 && menu._boxPointer.translation_y === 0 &&
        !menu.box.get_effect('spacewar-reveal') && !menu.box.has_clip &&
        rows(menu).every(r => r.opacity === 255 && r.translation_y === 0 && r.scale_x === 1);
    const atRest = what => async menu => until(`${what}: the window at rest`, () => resting(menu),
        () => `open ${menu.isOpen}, opacity ${menu._boxPointer.opacity}, y ${menu._boxPointer.translation_y}, rows ${rows(menu).map(r => [r.opacity, r.translation_y])}`);
    const closed = async (what, menu) => {
        await until(`${what}: closed`, () => !menu._boxPointer.visible && !menu.isOpen && Main.modalCount === 0,
            () => `visible ${menu._boxPointer.visible}, open ${menu.isOpen}, modal ${Main.modalCount}`);
        must(!menu.box.get_effect("spacewar-reveal") && !menu.box.has_clip,
            `${what}: the shader stayed: ${menu.box.get_effect("spacewar-reveal")} ${menu.box.has_clip} ${menu._boxPointer.opacity} ${menu._boxPointer.translation_y}`);
    };

    // 1: the windows follow the finger from their buttons, and back.
    for (const [name, button] of [['quick', qs], ['date', clock]]) {
        const menu = button.menu;
        const [x, y] = middle(button);
        await drag(x, y, 0, 150);
        must(menu.isOpen && menu._boxPointer.visible, `${name}: a finger 150 down did not take the window out`);
        must(menu._boxPointer.translation_y < 0 && menu.box.get_effect('spacewar-reveal'), `${name}: not half out`);
        const out = rows(menu);
        must(out.some(r => r.opacity < 255 || r.translation_y < 0), `${name}: the rows came at once`);
        await full(`motion-${name}-half`);
        const at = menu._boxPointer.translation_y;
        move(x, y + 250);
        await sleep(200);
        must(menu._boxPointer.translation_y > at, `${name}: the window does not follow: ${at} to ${menu._boxPointer.translation_y}`);
        move(x, y + 800);
        await sleep(200);
        up();
        await atRest(`${name}: pulled out`)(menu);
        must(Main.modalCount === 1, `${name}: modal ${Main.modalCount}`);
        await full(`motion-${name}-open`);
        const [mx, my, mw, mh] = box(menu.box);
        // Up from the lower part of the window, on the frame at its side.
        await drag(mx + 6, my + mh - 6, 0, -mh * 0.5);
        must(menu.isOpen && menu._boxPointer.translation_y < 0, `${name}: a finger up did not draw the window back`);
        for (let i = 1; i <= 8; i++) {
            move(mx + 6, my + mh - 6 - mh * (0.5 + i * 0.06));
            await sleep(16);
        }
        up();
        await closed(`${name}: drawn back`, menu);
        // A short pull does not open it.
        await drag(x, y, 0, 40, {steps: 4, pause: 60});
        up();
        await closed(`${name}: a short pull`, menu);
        // A tap opens as before, and a press outside closes.
        await tap(button);
        await atRest(`${name}: tap`)(menu);
        down(mx + 2, global.screen_height - 3);
        await sleep(40);
        up();
        await closed(`${name}: a tap outside`, menu);
        // Taken back in the middle of the way.
        menu.open(1 << 2);
        await sleep(120);
        menu.close(1 << 2);
        await sleep(100);
        must(menu._boxPointer.visible && !menu.isOpen, `${name}: closed at once`);
        menu.open(1 << 2);
        await atRest(`${name}: reopened on its way`)(menu);
        menu.close(1 << 2);
        await closed(`${name}: close`, menu);
    }
    print('OK 1: the windows follow the finger from the battery and the clock and go back up');

    // 2: press feedback and the slider.
    await tap(qs);
    await atRest('presses')(qs.menu);
    const round = all(qs.menu.box, a => a.has_style_class_name?.('spacewar-round') && a.reactive)[0];
    const tile = all(qs.menu.box, a => a.has_style_class_name?.('spacewar-tile') && a.reactive)[0];
    for (const [name, actor, scale] of [['round button', round, 0.84], ['tile', tile, 0.95]]) {
        must(actor, `no ${name}`);
        const [x, y] = name === 'tile' ? [box(actor)[0] + 30, middle(actor)[1]] : middle(actor);
        down(x, y);
        await until(`${name} gives way`, () => near(actor.scale_x, scale, 0.005), () => `${actor.scale_x}`);
        up();
        await until(`${name} comes back`, () => actor.scale_x === 1, () => `${actor.scale_x}`);
        await sleep(300);
        if (name === 'round button')
            await tap(actor);
        if (!qs.menu.isOpen)
            await tap(qs);
        await atRest(name)(qs.menu);
    }
    const slider = all(qs.menu.box, a => a.startDragging && a._handleRadius !== undefined)[0];
    must(slider, 'no slider');
    const radius = slider._handleRadius;
    const [sx, sy] = middle(slider);
    down(sx, sy);
    await until('the handle grows', () => near(slider._handleRadius, radius * 1.35, 0.1),
        () => `${slider._handleRadius} of ${radius}`);
    await full('motion-slider');
    up();
    await until('the handle goes back', () => slider._handleRadius === radius, () => `${slider._handleRadius}`);
    must(qs.menu.isOpen, 'the slider closed the window');
    qs.menu.close(1 << 2);
    await closed('presses', qs.menu);
    print('OK 2: buttons and tiles give way under the finger, the handle grows');

    // 3: the month slides in.
    await tap(clock);
    await atRest('month')(clock.menu);
    const calendar = clock._calendar;
    const day = () => calendar.get_children()[calendar._firstDayIndex];
    const month = () => calendar._selectedDate.getMonth();
    const first = month();
    await tap(calendar._forwardButton);
    await until('month on its way', () => day().translation_x > 0 && day().opacity < 255,
        () => `${day().translation_x}`);
    await full('motion-month');
    must(calendar.has_clip, 'the days leave the card of the calendar');
    await until('month in place', () => day().translation_x === 0 && day().opacity === 255);
    must(!calendar.has_clip, 'the calendar stays clipped');
    must(month() === (first + 1) % 12, `month ${month()} after ${first}`);
    await tap(calendar._backButton);
    await until('month from the left', () => day().translation_x < 0, () => `${day().translation_x}`);
    await until('month in place again', () => day().translation_x === 0);
    print('OK 3: the month slides in from its side');

    // 4: notifications.
    const view = clock._messageList._messageView;
    const notify = title => {
        const source = new MessageTray.Source({title, iconName: 'software-update-available-symbolic'});
        Main.messageTray.add(source);
        source.addNotification(new MessageTray.Notification({source, title, body: 'Проверка движения'}));
    };
    ['Обновление', 'Файлы', 'T2'].forEach(notify);
    const messages = () => all(view, a => !!a.notification);
    await until('three notifications', () => messages().length === 3 && view.messages.length === 3);
    await sleep(800 * PATIENCE);
    let message = messages()[0];
    let [x, y] = middle(message);
    await drag(x, y, -60, 0, {steps: 6, pause: 60});
    must(near(message.translation_x, -60, 3) && message.opacity < 255, `dragged to ${message.translation_x}`);
    up();
    await until('a short swipe comes back', () => message.translation_x === 0 && message.opacity === 255,
        () => `${message.translation_x}`);
    must(messages().length === 3 && Main.modalCount === 1, `${messages().length} left after a short swipe`);
    await drag(x, y, -200, 0);
    await full('motion-swipe');
    up();
    await until('a long swipe closes', () => view.messages.length === 2, () => `${view.messages.length}`);
    await sleep(600);
    must(clock.menu.isOpen, 'the swipe closed the window');
    await tap(clock._messageList._clearButton);
    await until('the cascade', () => view.messages.some(m => m.translation_x > 0),
        () => `${view.messages.map(m => m.translation_x)}`);
    await until('all cleared', () => view.messages.length === 0, () => `${view.messages.length}`);
    clock.menu.close(1 << 2);
    await closed('notifications', clock.menu);
    // Closed in the middle of the cascade: the rest goes at once.
    ['Обновление', 'Файлы', 'T2'].forEach(notify);
    await until('three more', () => view.messages.length === 3);
    await tap(clock);
    await atRest('cascade')(clock.menu);
    view.clear();
    await sleep(40);
    clock.menu.close(1 << 2);
    await until('cleared with the window', () => view.messages.length === 0, () => `${view.messages.length}`);
    await closed('cascade', clock.menu);
    print('OK 4: notifications leave under the finger and one after another on «Clear»');

    // 5: the rotation, and the windows in landscape.
    let lowest = 0;
    const id = Main.panel.connect('notify::translation-y',
        () => (lowest = Math.min(lowest, Main.panel.translation_y)));
    for (const rotation of [1, 3]) {
        const side = rotation === 1 ? 'right' : 'left';
        lowest = 0;
        await display(2, rotation);
        must(lowest < -10, `${side}: the panel did not slide in: ${lowest}`);
        await until(`${side}: the panel in its place`, () => Main.panel.translation_y === 0 && Main.panel.opacity === 255);
        await sleep(600 * PATIENCE);
        for (const [name, button] of [['quick', qs], ['date', clock]]) {
            // Out of the strip towards the screen: the buttons there may be at its lower end.
            const [bx, by] = middle(button);
            const out = side === 'right' ? -1 : 1;
            await drag(bx, by, 90 * out, 0);
            must(button.menu.isOpen && button.menu._boxPointer.translation_y < 0, `${side} ${name}: not half out`);
            await full(`motion-${name}-half-${side}`);
            move(bx + 600 * out, by);
            await sleep(200);
            up();
            await atRest(`${side} ${name}`)(button.menu);
            await full(`motion-${name}-open-${side}`);
            button.menu.close(1 << 2);
            await closed(`${side} ${name}`, button.menu);
        }
    }
    Main.panel.disconnect(id);
    await display(2, 0);
    await sleep(600 * PATIENCE);
    print('OK 5: the panel slides into the camera strip, the windows follow the finger on both sides');

    // 6: off in the middle of a pull, and without animations.
    [x, y] = middle(qs);
    await drag(x, y, 0, 150);
    const pointer = qs.menu._boxPointer, content = qs.menu.box;
    await disable();
    up();
    must(!Object.hasOwn(pointer, 'open') && !Object.hasOwn(pointer, 'close'), 'the menu keeps our open');
    must(!content.get_effect('spacewar-reveal') && !content.has_clip, 'the shader stayed');
    must(pointer.translation_y === 0 && pointer.scale_x === 1, `left at ${pointer.translation_y}`);
    must(view.clear === stockClear && !Object.hasOwn(clock._calendar, '_rebuildCalendar'), 'not restored');
    qs.menu.close(false);
    await until('no grab', () => Main.modalCount === 0);
    const settings = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
    settings.set_boolean('enable-animations', false);
    await enable();
    await tap(qs);
    must(resting(qs.menu), 'without animations the window is not there at once');
    qs.menu.close(1 << 2);
    must(!qs.menu._boxPointer.visible && Main.modalCount === 0, 'without animations it did not go at once');
    settings.set_boolean('enable-animations', true);
    await sleep(500);
    print('OK 6: disable() in the middle of a pull gives all back, no motion with animations off');

    // 7: the lock screen.
    Main.screenShield.lock(false);
    await until('lock', () => Main.sessionMode.isLocked);
    Main.screenShield._wakeUpScreen();
    await until('lock screen', () => ext()._lockScreen);
    await sleep(1500 * PATIENCE);
    const dialog = Main.screenShield._dialog;
    const user = dialog._user;
    Object.defineProperty(user, 'is_loaded', {get: () => true, configurable: true});
    user.get_real_name = () => 'Spacewar';
    user.emit('changed');
    // The mock GDM verifies nobody and its prompt resets itself: it is held still.
    dialog._ensureAuthPrompt();
    const auth = dialog._authPrompt;
    auth.updateSensitivity(true);
    for (const method of ['reset', 'clear', 'updateSensitivity'])
        auth[method] = () => {};
    await sleep(800 * PATIENCE);
    // The held prompt has the focus and with it the keyboard, which covers the swipe.
    const hideKeyboard = async () => {
        global.stage.set_key_focus(null);
        Main.keyboard.close();
        await until('no keyboard', () => !Main.keyboard.visible && !Main.layoutManager.keyboardBox.visible);
        await sleep(400);
    };
    await hideKeyboard();
    const time = dialog._clock;
    const row = () => auth._mainBox;
    const adjustment = dialog._adjustment;
    const settled = value => adjustment.value === value && !adjustment.get_transition('value');
    const [, , , high] = box(time);
    await drag(270, 940, 0, -dialog._stack.height * 0.6);
    await sleep(300);
    must(adjustment.value > 0.3 && adjustment.value < 0.9,
        `half way: ${adjustment.value}, stack ${dialog._stack.height}, tracker ${dialog._swipeTracker.enabled}`);
    must(time.translation_y < 0 && box(time)[3] < high * 0.9, `clock at ${time.translation_y}, ${box(time)[3]} of ${high}`);
    must(row().translation_y > 0 && row().opacity < 255, `field at ${row().translation_y}`);
    await full('motion-lock-half');
    for (let i = 1; i <= 6; i++) {
        move(270, 940 - dialog._stack.height * (0.6 + i * 0.07));
        await sleep(16);
    }
    up();
    await until('the prompt', () => settled(1), () => `${adjustment.value}`);
    await sleep(800 * PATIENCE);
    must(row().translation_y === 0 && row().opacity === 255 && auth._userWell.scale_x === 1,
        `field at ${row().translation_y}, ${row().opacity}`);
    await full('motion-lock-typing');
    let shaken = 0;
    const shakes = row().connect('notify::translation-x', () => (shaken = Math.max(shaken, Math.abs(row().translation_x))));
    auth._userVerifier.emit('verification-failed', 'gdm-password', true);
    await until('the field shakes', () => shaken > 10, () => `${shaken}`);
    await until('the field rests', () => row().translation_x === 0, () => `${row().translation_x}`);
    row().disconnect(shakes);
    must(ext()._lockScreen && settled(1), 'the shake moved the prompt away');
    // Back to the clock as the tracker would send it after a finger going down. A finger
    // itself cannot do it here: GNOME's tap on the same screen fires at its release.
    await hideKeyboard();
    adjustment.value = 0.6;
    dialog._swipeTracker.emit('end', 300, 0);
    await sleep(60);
    must(adjustment.value > 0 && adjustment.value < 0.6 && !adjustment.get_transition('value'),
        `the spring did not take over: ${adjustment.value}`);
    await until('back to the clock', () => settled(0) && !dialog._authPrompt,
        () => `${adjustment.value}, prompt ${!!dialog._authPrompt}`);
    await sleep(500);
    must(time.translation_y === 0 && time.scale_x === 1, `clock left at ${time.translation_y}, ${time.scale_x}`);
    // Landscape, both camera sides: the same way up.
    const backToClock = async () => {
        await hideKeyboard();
        adjustment.value = 0.6;
        dialog._swipeTracker.emit('end', 300, 0);
        await until('back to the clock', () => settled(0) && !dialog._authPrompt, () => `${adjustment.value}`);
        await sleep(500);
    };
    const hold = () => {
        dialog._ensureAuthPrompt();
        const held = dialog._authPrompt;
        held.updateSensitivity(true);
        for (const method of ['reset', 'clear', 'updateSensitivity'])
            held[method] = () => {};
    };
    for (const rotation of [1, 3]) {
        const side = rotation === 1 ? 'right' : 'left';
        await display(2, rotation);
        await sleep(800 * PATIENCE);
        hold();
        await sleep(500);
        await hideKeyboard();
        const x = rotation === 1 ? 420 : 470;
        await drag(x, global.screen_height - 30, 0, -dialog._stack.height * 0.6);
        must(adjustment.value > 0.2 && adjustment.value < 0.95, `${side}: half way ${adjustment.value}`);
        await full(`motion-lock-half-${side}`);
        up();
        await until(`${side}: the prompt`, () => settled(1), () => `${adjustment.value}`);
        await sleep(800 * PATIENCE);
        await full(`motion-lock-typing-${side}`);
        await backToClock();
    }
    await display(2, 0);
    await sleep(800 * PATIENCE);
    hold();
    await sleep(500);
    await hideKeyboard();
    // Unlocking while the prompt is on its way.
    await drag(270, 940, 0, -dialog._stack.height * 0.6);
    Main.screenShield.deactivate(false);
    await until('unlock', () => !Main.sessionMode.isLocked && !Main.screenShield.active);
    up();
    await sleep(800 * PATIENCE);
    must(Main.modalCount === 0, `modal ${Main.modalCount} after unlocking`);
    print('OK 7: the lock screen follows the finger, the field comes from below and shakes');
    await disable();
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
        await ({transitions, look, keyboard, oldCopy, seam, menu, dates, drag, lock: lockLook, erase, dock, genie, motion}[GLib.getenv('SPACEWAR_CASE')] ?? test)();
        print('SPACEWAR_SHELL_FIT_OK');
    } catch (e) {
        print(`FAIL: ${e.message}\n${e.stack}`);
        throw e;
    }
}

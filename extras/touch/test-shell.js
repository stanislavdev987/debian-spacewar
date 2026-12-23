// SPDX-License-Identifier: MIT
// Runs inside a headless GNOME Shell 48, see test-shell.sh. The extension under test
// is the shipped code; only the device check and the connector name are relaxed.
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {createTestWindow, destroyTestWindows, disableHelperAutoExit, sleep, waitTestWindows} from 'resource:///org/gnome/shell/ui/scripting.js';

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
            if (!c.visible || c === ext._inset || c.width === 0)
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

async function test() {
    const stockChildren = left.get_children();
    const stockHeight = Main.panel.height;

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
            must(left.get_first_child() === inset && inset.width === edge, 'left inset');
        }
        if (rotation)
            must(Main.panel.height === stockHeight, `landscape panel height ${Main.panel.height}, stock ${stockHeight}`);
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
        must(!ext._recent.visible && !ext._panel.container.visible && !ext._lock.visible && !ext._panel.menu.isOpen,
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
    for (const label of [clock, Main.panel.statusArea.quickSettings._system._percentageLabel]) {
        label.ensure_style();
        must(/tnum/.test(label.get_theme_node().get_font_features() ?? ''), `no tnum: ${label}`);
    }
    print('OK 7: tabular digits for the clock and the battery');

    Main.extensionManager.disableExtension(UUID);
    await until('disable', () => !ext._active);
    await sleep(300);
    must(JSON.stringify(left.get_children().map(String)) === JSON.stringify(stockChildren.map(String)) &&
        Main.panel.height === stockHeight, 'the stock panel was not restored');
    must(workArea()[1] === stockHeight, 'the strut stayed');
    must(activities.visible, 'Activities was not restored');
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
    const tracked = new Map([...items, ...items.flatMap(icons)].map(a => [a, place(a)]));
    const background = () => Main.panel.get_theme_node().get_background_color().to_string();
    const usual = background();

    // No broken pictures: every icon on the left must resolve to a real file.
    const theme = new St.IconTheme();
    for (const icon of icons(left)) {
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
    must(icons(left).length === 2, `expected two own icons, found ${icons(left).length}`);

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
    const status = icons(right).length + right.get_children().filter(c => tracked.has(c)).length;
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
    must(problems.size === 0, `${problems.size} problems\n${[...problems].slice(0, 12).join('\n')}`);
    print(`OK: ${tracked.size} panel items and the background never changed, the icons are real`);
}
const problems = new Set();

async function shot(name) {
    const dir = GLib.getenv('SPACEWAR_SHOTS');
    if (!dir)
        return;
    const stream = Gio.File.new_for_path(`${dir}/${name}.png`).replace(null, false, Gio.FileCreateFlags.NONE, null);
    await new Shell.Screenshot().screenshot_area(0, 0, Main.panel.width, Main.panel.height + 8, stream);
    stream.close(null);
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

export const METRICS = {};

export function init() {}

export function finish() {}

// GNOME Shell calls this after its startup and exits when it returns.
export async function run() {
    await disableHelperAutoExit();
    await sleep(1000);
    const dump = GLib.getenv('SPACEWAR_DUMP');
    if (dump) {
        const [, [[spec, modes]]] = (await call('GetCurrentState', null)).recursiveUnpack();
        GLib.file_set_contents(dump, [...spec, modes.find(m => m[6]['is-current'])[3]].join('\n'));
        return;
    }
    try {
        await ({transitions, oldCopy}[GLib.getenv('SPACEWAR_CASE')] ?? test)();
        print('SPACEWAR_SHELL_FIT_OK');
    } catch (e) {
        print(`FAIL: ${e.message}\n${e.stack}`);
        throw e;
    }
}

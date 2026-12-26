// SPDX-License-Identifier: MIT
// A063 cutout bounds in physical pixels. Mutter's input matrix maps the
// top-left corner to top-right at 90 degrees and bottom-left at 270.
export function panelLayout([, monitors, logical, config]) {
    if (monitors.length !== 1 || logical.length !== 1 || config['layout-mode'] !== 1)
        return null;
    const [[connector], modes] = monitors[0];
    const [x, y, scale, rotation, primary, connected] = logical[0];
    const mode = modes.find(m => m[6]['is-current']);
    if (!connector.startsWith('DSI-') || connected.length !== 1 || connected[0][0] !== connector ||
        x || y || !primary || mode?.[1] !== 1080 || mode[2] !== 2400 ||
        !(scale >= 1 && scale <= 4) || ![0, 1, 2, 3].includes(rotation))
        return null;
    const edge = Math.ceil(135.65 / scale);
    const portrait = rotation % 2 === 0;
    return {
        scale, portrait,
        // In landscape the bar stands in the camera strip and keeps the portrait arrangement.
        inset: rotation === 2 ? 0 : Math.ceil(187.83 / scale),
        edge, side: ['top', 'right', 'bottom', 'left'][rotation],
        // 200% landscape clipped the unlock keyboard on A063.
        scales: mode[5].filter(s => s >= 1 && s <= (portrait ? 2 : 1.5)),
    };
}

// The panel stands on its side in the camera strip when the camera is left or right.
export const onSide = layout => layout?.side === 'left' || layout?.side === 'right';

// Radius of the screen corners in physical pixels: rounded_corner_radius in the phone's
// screen description, LineageOS android_device_nothing_Spacewar.
const CORNER = 107;

// Free space between a rounded button and the right edge of the screen that keeps the
// button clear of the screen corner. 'top' is the space above the button, 'round' is its
// own corner radius, both in logical pixels.
export function cornerGap(scale, top, round) {
    const reach = CORNER / scale - round;
    const rise = reach - top;
    return rise > 0 ? Math.ceil(reach - Math.sqrt(reach * reach - rise * rise)) : 0;
}

// Space the panel keeps free, and the box it belongs to. Children run from right
// to left in RTL, so the left box holds the right end of the panel there.
export function panelInset({side, edge, inset}, rtl) {
    const right = side === 'right';
    return {
        width: {top: inset, bottom: 0}[side] ?? edge,
        box: right === rtl ? 'left' : 'right',
    };
}

// Shares the panel between both sides. The soft indicators, from left to right, make
// room for a readable application name. A name that still has no place is hidden, and
// then the indicators go only as far as the panel needs. Returns the width of the name
// and the number of hidden indicators.
const APP_READABLE = 90;
const APP_MIN = 56;
export function panelFit(width, {fixed, app, right, soft, hard}) {
    const free = hidden => Math.floor(width - fixed - right +
        [...soft, ...hard].slice(0, hidden).reduce((a, b) => a + b, 0));
    let hidden = 0;
    while (hidden < soft.length && free(hidden) < Math.min(app, APP_READABLE))
        hidden++;
    if (free(hidden) >= Math.min(app, APP_MIN))
        return {app: Math.min(app, free(hidden)), hidden};
    hidden = 0;
    while (hidden < soft.length + hard.length && free(hidden) < 0)
        hidden++;
    return {app: 0, hidden};
}

// Text for MMModemAccessTechnology bits, the fastest one first.
export function networkText(bits) {
    for (const [mask, text] of [[0x8000, '5G'], [0x34000, 'LTE'], [0x3be0, '3G'], [0x41e, '2G']]) {
        if (bits & mask)
            return text;
    }
    return '';
}

// Number of the Wi-Fi icon, 1 to 3, for the name of the stock icon.
export function wifiLevel(icon) {
    const [, level] = /-signal-(\w+)/.exec(icon) ?? [];
    return {excellent: 3, good: 3, ok: 2}[level] ?? 1;
}

export function batteryIcon(percent, charging) {
    const step = Math.round(Math.max(0, Math.min(100, percent)) / 10) * 10;
    return `spacewar-battery-${charging ? 'charging' : step}-symbolic`;
}

export const MODS = ['Control', 'Alt', 'Shift', 'Super'];
export const MOD_KEYS = {
    Control: 'Control_L', Alt: 'Alt_L', Shift: 'Shift_L', Super: 'Super_L',
};
// Keys around the letters as [label, name, icon]. Capitalised names are Clutter keysyms,
// 'mod:' toggles a modifier, 'page:' switches the function keys, 'hide' closes.
const f = (from, to) => Array.from({length: to - from + 1}, (_, i) => [`F${from + i}`, `F${from + i}`]);
const HIDE = ['Скрыть', 'hide', 'hide'];
const ARROWS = [['←', 'Left', 'left'], ['↓', 'Down', 'down'], ['↑', 'Up', 'up'], ['→', 'Right', 'right']];
const [LEFT, DOWN, UP, RIGHT] = ARROWS;
const FUNCTION = ['F1', 'page:function'];
const BACK = ['‹', 'page:keys'];
const MOD = Object.fromEntries([['Ctrl', 'Control'], ['Alt', 'Alt'], ['Super', 'Super']].map(([l, n]) => [n, [l, `mod:${n}`]]));
export const PAD = {
    // Portrait: one row above the digits.
    keys: [['Esc', 'Escape'], ['Tab', 'Tab'], MOD.Control, MOD.Alt, MOD.Super, ...ARROWS, FUNCTION],
    function: [BACK, ...f(1, 12)],
    // Landscape: two columns on each side, row by row.
    left: [['Esc', 'Escape'], ['Tab', 'Tab'], MOD.Control, MOD.Alt, MOD.Super, FUNCTION, ['Home', 'Home'], ['End', 'End']],
    right: [HIDE, ['Del', 'Delete'], ['PgUp', 'Page_Up'], ['PgDn', 'Page_Down'], UP, DOWN, LEFT, RIGHT],
    // The way back takes the place of F1, hide stays where it was.
    leftFunction: [...f(1, 5), BACK, ...f(6, 7)],
    rightFunction: [HIDE, ...f(8, 12), LEFT, RIGHT],
};
export {HIDE};

// Letters of the own layouts. More characters come up on a long press.
const LETTERS = {
    ru: {name: 'Русская', rows: ['йцукенгшщзхъ', 'фывапролджэ', 'ячсмитьбю'], more: {е: 'ё', ь: 'ъ'}},
    us: {
        name: 'English', rows: ['qwertyuiop', 'asdfghjkl', 'zxcvbnm'],
        more: {e: 'èéê', u: 'ûüù', i: 'îïí', o: 'ôöò', a: 'àáâ', s: 'ß', c: 'ç', n: 'ñ'},
    },
};
export const OWN_LAYOUTS = Object.keys(LETTERS);
// Every row is this wide. Twelve letters or ten digits divide it evenly.
export const ROW = 60;
const DIGITS = '1234567890';

// Rows of the letter pages in the format of GNOME's keyboard models, plus 'kind', 'hint'
// and the row's 'gap' and 'weight' for our own layout manager.
export function keyRows(group, {shift = false, terminal = false, landscape = false, lock = false} = {}) {
    const {name, rows, more} = LETTERS[group];
    const upper = c => shift ? c.toUpperCase() : c;
    const unit = !landscape && group === 'us' ? 6 : 5;
    const gap = landscape || unit === 6 ? 6 : 4;
    const letter = (c, hint) => ({
        // The popup of the sketch offers the letter itself too.
        strings: [c, ...hint ?? '', ...more[c] ?? '', ...!hint && more[c] ? c : ''].map(upper), width: unit, kind: 'letter', hint,
    });
    const symbol = (text, width) => ({strings: [...text], width, kind: 'letter'});
    const row = (keys, options) => {
        const used = keys.reduce((sum, key) => sum + key.width, 0);
        keys[0].leftOffset = (ROW - used) / 2;
        return {keys, gap, weight: 64, ...options};
    };

    const top = [...rows[0]].map((c, i) => letter(c, landscape ? (DIGITS + (group === 'ru' ? '-=' : ''))[i] : undefined));
    if (landscape && group === 'us')
        top.push(symbol(shift ? '_-' : '-_', 5), symbol(shift ? '+=' : '=+', 5));
    const side = (ROW - rows[2].length * unit) / 2;
    const low = [
        {action: 'levelSwitch', level: shift ? 'default' : 'shift', iconName: 'osk-shift-symbolic', width: side,
            kind: shift ? 'on' : 'service'},
        ...[...rows[2]].map(c => letter(c)),
        {action: 'delete', iconName: 'osk-delete-symbolic', width: side, kind: 'service'},
    ];

    const more123 = width => ({action: 'levelSwitch', level: 'opt', label: '?123', width, kind: 'service'});
    const language = width => ({action: 'languageMenu', iconName: 'osk-layout-symbolic', width, kind: 'service'});
    const emoji = width => ({action: 'emoji', iconName: 'osk-emoji-picker-symbolic', width, kind: 'service'});
    const space = width => ({strings: [' '], label: name, width, kind: 'space'});
    const enter = width => ({keyval: '0xff0d', iconName: 'osk-enter-symbolic', width, kind: 'on'});
    const hide = width => ({action: 'hide', iconName: 'osk-hide-symbolic', width, kind: 'service'});
    let last;
    if (landscape) {
        // The lock screen has no emoji and no side block with the key that hides.
        last = [more123(7.5), lock ? hide(5) : emoji(5), language(5), symbol(',;', 5), space(23.5),
            symbol('.?!:', 5), enter(9)];
    } else if (lock) {
        last = [more123(8.5), language(6), symbol(',;', 5.5), space(24), symbol('.?!:', 5.5), enter(10.5)];
    } else if (terminal) {
        last = [more123(8.5), language(6), symbol('/\\|~', 6), symbol('-_+=', 6), space(14), hide(7), enter(12.5)];
    } else {
        last = [more123(8.5), emoji(5.5), language(5.5), symbol(',;', 5), space(20.5), symbol('.?!:', 5), enter(10)];
    }
    return [
        ...landscape ? [] : [row([...DIGITS].map(c => ({strings: [c], width: 6, kind: 'digit'})), {gap: 6, weight: 56})],
        row(top), row([...rows[1]].map(c => letter(c))), row(low), row(last),
    ];
}

const RU = 'ёйцукенгшщзхъфывапролджэячсмитьбю';
const US = '`qwertyuiop[]asdfghjkl;\'zxcvbnm,.';
export function shortcutCharacters(str, modifiers) {
    // Match positional shortcuts such as Ctrl+С/Сtrl+V under the Russian layout.
    // Never transliterate normal text or Shift-only choices.
    if (!MODS.some(m => m !== 'Shift' && modifiers.has(m)))
        return Array.from(str);
    return Array.from(str, c => {
        const i = RU.indexOf(c.toLowerCase());
        return i < 0 ? c : US[i];
    });
}

// Shell's terminal layer and Spacewar's toolbar can both toggle modifiers.
export function mergedKeys(names, native, keysyms) {
    const keys = new Set(native ?? []);
    for (const mod of MODS) {
        if (names.has(mod))
            keys.add(keysyms[`KEY_${MOD_KEYS[mod]}`]);
    }
    return [...keys];
}

export function chord(mods, key, emit) {
    const pressed = [];
    try {
        for (const k of mods) {
            emit(k, true);
            pressed.push(k);
        }
        emit(key, true);
        pressed.push(key);
    } finally {
        let saved;
        for (const k of pressed.reverse()) {
            try {
                emit(k, false);
            } catch (e) {
                saved ??= e;
            }
        }
        if (saved)
            throw saved;
    }
}

// The menu hangs below the panel, not below its button: the button is 44 high and the
// panel is higher in portrait. The arrow rise of the box keeps it off the screen edge.
export function menuGap(landscape, panelHeight, buttonBottom, margin) {
    const below = landscape ? 10 : 12;
    return {gap: Math.round(panelHeight + below - buttonBottom - margin), rise: margin};
}

// Words of the menu, Russian or English with the language of the session.
// The age of a notification, short enough to stand beside its title.
export function ageText(minutes, language) {
    const ru = language.startsWith('ru');
    const days = minutes / 1440;
    if (minutes < 5)
        return ru ? 'сейчас' : 'now';
    for (const [limit, size, russian, english] of [
        [60, 1, 'мин', 'min'], [1440, 60, 'ч', 'h'], [15 * 1440, 1440, 'дн', 'd'],
        [56 * 1440, 7 * 1440, 'нед', 'w'],
    ]) {
        if (minutes < limit)
            return `${Math.floor(minutes / size)} ${ru ? russian : english}`;
    }
    return days < 364 ? `${Math.floor(days / 30)} ${ru ? 'мес' : 'mo'}` : `${Math.floor(days / 364)} ${ru ? 'г' : 'y'}`;
}

export function menuText(language) {
    const ru = language.startsWith('ru');
    const pick = (russian, english) => ru ? russian : english;
    return {
        mobile: pick('Мобильная', 'Mobile'), wifi: 'Wi-Fi', bluetooth: 'Bluetooth', vpn: 'VPN',
        rotation: pick('Поворот', 'Rotation'), mode: pick('Режим', 'Mode'),
        on: pick('Включён', 'On'), off: pick('Выключен', 'Off'), offFeminine: pick('Выключена', 'Off'),
        auto: pick('Авто', 'Auto'), locked: pick('Закреплён', 'Locked'),
        profiles: {
            'power-saver': pick('Экономный', 'Saver'), balanced: pick('Обычный', 'Balanced'),
            performance: pick('Мощный', 'Performance'),
        },
        brightness: pick('Яркость', 'Brightness'), volume: pick('Громкость', 'Volume'),
        microphone: pick('Микрофон', 'Microphone'),
        settings: pick('Настройки', 'Settings'), powerOff: pick('Выключение', 'Power Off'),
        airplane: pick('В самолёте', 'Airplane Mode'), dnd: pick('Не беспокоить', 'Do Not Disturb'),
        night: pick('Ночной свет', 'Night Light'), dark: pick('Тёмный стиль', 'Dark Style'),
        screenshot: pick('Снимок экрана', 'Take Screenshot'),
    };
}

export function physicalKeyboard(info) {
    if (!info || info.keyboard !== '1' ||
        !/^\/dev\/input\/event[0-9]+$/.test(info.node ?? '') ||
        typeof info.path !== 'string' || !info.path.startsWith('/sys/devices/'))
        return false;
    if (!info.path.startsWith('/sys/devices/virtual/'))
        return true;
    // BlueZ's physical HID peripherals can be exposed through Linux UHID.
    // Other virtual nodes (our OSK/RDP/uinput/Power Button) are not keyboards here.
    return info.bus === 'bluetooth' &&
        /^\/sys\/devices\/virtual\/misc\/uhid\/0005:[0-9a-f]{4}:[0-9a-f]{4}\.[0-9a-f]+\/input\/input[0-9]+\/event[0-9]+$/i.test(info.path);
}

// Motion, as in the approved sketch. Every spring is a = -k·(x - target) - 2·z·√k·v.
export const SPRING = {k: 150, z: 0.74};
export const GENIE_SPRING = {k: 78, z: 0.86};
export const HOP_SPRING = {k: 230, z: 0.42};
// A late frame moves the spring by no more than this, seconds.
export const MAX_STEP = 0.034;

// One frame of a spring. Returns the new position and velocity.
export function springStep(x, v, target, dt, {k, z} = SPRING) {
    const h = Math.min(Math.max(dt, 0), MAX_STEP) / 4;
    const c = 2 * z * Math.sqrt(k);
    for (let i = 0; i < 4; i++) {
        v += (-k * (x - target) - c * v) * h;
        x += v * h;
    }
    return [x, v];
}

// size: what one unit of x stands for, so that pixels and shares come to rest alike.
export function springAtRest(x, v, target, size = 1) {
    return Math.abs(x - target) < 0.0008 * size && Math.abs(v) < 0.01 * size;
}

// The dock of the sketch, logical pixels.
export const DOCK = {
    icon: 64, gap: 16, plate: 92, pad: 10, radius: 28, bottom: 34, dot: 6,
    grow: 0.52, reach: 82,
    // Free space at each side of a plate as wide as the screen.
    margin: 8,
    // The icons shrink to no less than this share before a long dock scrolls.
    least: 0.8,
};

// The wave under the finger. items: [{width, zoom}] from left to right, finger: from the
// middle of the dock, strength: 0 to 1. The icons move apart, but the place under the
// finger does not move. All positions are from the middle of the dock.
export function dockWave(items, finger, strength, {gap, grow, reach} = DOCK) {
    const total = items.reduce((sum, item) => sum + item.width + gap, 0);
    const at = Math.max(-total / 2, Math.min(total / 2 - 1e-3, finger));
    let start = -total / 2;
    let under = 0;
    let part = 0;
    const scales = items.map((item, i) => {
        const slot = item.width + gap;
        if (at >= start && at < start + slot) {
            under = i;
            part = (at - start) / slot;
        }
        const centre = start + slot / 2;
        start += slot;
        return item.zoom ? 1 + grow * strength * Math.exp(-(((centre - at) / reach) ** 2)) : 1;
    });
    const edges = [0];
    items.forEach((item, i) => edges.push(edges[i] + item.width * scales[i] + gap));
    const shift = items.length ? at - (edges[under] + (edges[under + 1] - edges[under]) * part) : 0;
    const moved = edges.map(e => e + shift);
    return {
        scales, centres: items.map((_item, i) => (moved[i] + moved[i + 1]) / 2),
        left: moved[0], right: moved[items.length], under: items.length ? under : -1,
    };
}

// The gesture from the bottom edge, by how far the finger is up, logical pixels.
export const PULL = {dock: 110, window: 130, run: 520, most: 0.8, commit: 300, peek: 60, fling: 500};

export const pullDock = far => Math.max(0, Math.min(1, far / PULL.dock));
export const pullWindow = far => Math.max(0, Math.min(1, (far - PULL.window) / PULL.run)) * PULL.most;
// speed: upwards, pixels per second.
export const pullMinimizes = (far, speed) => far > PULL.commit || far > PULL.window && speed > PULL.fling;

// What a tap on a dock icon does. windows: the windows of the application, the last used
// one first, as {minimized, front}.
export function dockAction(running, windows) {
    if (!running || !windows.length)
        return 'launch';
    if (windows.some(w => w.front && !w.minimized))
        return 'minimize';
    return windows[0].minimized ? 'restore' : 'raise';
}

const clamp = x => Math.max(0, Math.min(1, x));
const mix = (a, b, p) => a + (b - a) * p;

// The window of the battery or the clock as it comes out, p: 0 closed, 1 open, above 1
// while its spring is past the end. Numbers of menu() in the sketch.
export const MENU_PULL = {
    // A finger draws the window out by its height, but by no less than this.
    least: 200,
    drop: 22, narrow: 0.94, stretch: 0.35, rows: 0.55, row: 0.45, rise: 46, spread: 14, small: 0.93,
};

export function menuFrame(p, m = MENU_PULL) {
    const c = clamp(p);
    return {
        shown: c, dy: -m.drop * (1 - c), sx: mix(m.narrow, 1, c), sy: 1 + Math.max(0, p - 1) * m.stretch,
        opacity: Math.round(255 * clamp(p * 5)),
    };
}

// Row i of n: each starts a little after the one above and comes down into its place.
export function menuRow(p, i, n, m = MENU_PULL) {
    const start = i / n * m.rows;
    const s = p <= start ? 0 : p >= 1 ? p : Math.min(1, (p - start) / m.row);
    return {
        dy: -m.rise * (1 - s) + Math.max(0, p - 1) * m.spread * i,
        scale: mix(m.small, 1, Math.min(s, 1.04)), alpha: clamp(s * 1.3),
    };
}

// The finger can draw a window a little past its ends.
export const pullShare = p => p > 1 ? 1 + (p - 1) * 0.22 : p < 0 ? p * 0.15 : p;

// Where a window goes when the finger leaves it. speed: shares per second.
export const releaseOpens = (p, speed) => p + speed * 0.16 > 0.5;

// A notification leaves when it is far enough or fast enough, unless it was thrown back.
// speed: pixels per second.
export const SWIPE = {far: 0.38, fast: 650};
export function swipeGoes(x, width, speed, s = SWIPE) {
    const fast = Math.abs(speed) > s.fast;
    if (fast && speed * x < 0)
        return false;
    return Math.abs(x) > width * s.far || fast;
}

// The parts of the lock screen as the prompt comes up, p: 0 at rest, 1 typing. Each gives
// {dy, scale, alpha}. Numbers of draw() in the sketch.
export function lockFrame(p) {
    const c = clamp(p);
    const part = (from, to) => clamp((c - from) / (to - from));
    const [face, field] = [part(0.2, 0.9), part(0.3, 1)];
    return {
        hint: {dy: -70 * c, scale: 1, alpha: clamp(1 - c * 3)},
        cards: {dy: -90 * c, scale: mix(1, 0.94, c), alpha: clamp(1 - c * 2.2)},
        face: {dy: 150 * (1 - face), scale: mix(0.8, 1, face), alpha: face},
        field: {dy: 190 * (1 - field), scale: 1, alpha: field},
        cancel: {dy: 200 * (1 - field), scale: 1, alpha: field},
    };
}

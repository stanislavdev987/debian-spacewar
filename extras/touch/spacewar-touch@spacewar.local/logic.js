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

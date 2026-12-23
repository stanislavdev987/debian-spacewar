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
        inset: rotation === 0 ? Math.ceil(187.83 / scale) : 0,
        edge, side: ['top', 'right', 'bottom', 'left'][rotation],
        // 200% landscape clipped the unlock keyboard on A063.
        scales: mode[5].filter(s => s >= 1 && s <= (portrait ? 2 : 1.5)),
    };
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
export const PAD = {
    nav: [
        [['Esc', 'Escape'], ['Tab', 'Tab'], ['↑', 'Up'], ['⌫', 'BackSpace'],
            ['Home', 'Home'], ['PgUp', 'Page_Up']],
        [['Del', 'Delete'], ['←', 'Left'], ['↓', 'Down'], ['→', 'Right'],
            ['End', 'End'], ['PgDn', 'Page_Down']],
    ],
    function: [0, 6].map(base => Array.from({length: 6}, (_, i) => {
        const name = `F${base + i + 1}`;
        return [name, name];
    })),
};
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

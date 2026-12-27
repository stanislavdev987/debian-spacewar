// SPDX-License-Identifier: MIT
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const code = readFileSync(new URL('./spacewar-touch@spacewar.local/logic.js', import.meta.url), 'utf8');
const {DOCK, GENIE_SPRING, MAX_STEP, dockAction, dockScroll, dockSize, dockWave, rubber, pullDock, pullMinimizes, pullWindow, springAtRest, springStep, PAD, OWN_LAYOUTS, ROW, keyRows, MODS, MOD_KEYS, batteryIcon, cornerGap, mergedKeys, chord, networkText, wifiLevel, panelFit, menuGap, menuText, ageText, panelInset, panelLayout, physicalKeyboard, shortcutCharacters} =
    await import('data:text/javascript;base64,' + Buffer.from(code).toString('base64'));

const spec = ['DSI-1', '', '', ''];
const scales = [1, 1.25, 1.5, 1.7391303777694702, 2, 2.264150857925415, 2.5];
const mode = ['120Hz', 1080, 2400, 120, 2.5, scales, {'is-current': true}];
const state = (rotation, scale) => [1, [[spec, [mode], {}]],
    [[0, 0, scale, rotation, true, [spec], {}]], {'layout-mode': 1}];

test('A063: безопасная область камеры при всех масштабах и поворотах', () => {
    for (const scale of scales) {
        for (const [rotation, side] of ['top', 'right', 'bottom', 'left'].entries()) {
            const p = panelLayout(state(rotation, scale));
            assert.equal(p.side, side);
            assert(p.edge * scale >= 135.65);
            assert.equal(p.inset, rotation === 2 ? 0 : Math.ceil(187.83 / scale));
            assert.deepEqual(p.scales, scales.slice(0, rotation % 2 ? 3 : 5));
        }
    }
    const current = panelLayout(state(0, 1.5));
    assert.equal(current.inset, 126);
    assert.equal(current.edge, 91);
});
test('отступ стоит со стороны камеры в LTR и RTL', () => {
    const at = (rotation, rtl) => panelInset(panelLayout(state(rotation, 2)), rtl);
    assert.deepEqual([0, 1, 2, 3].map(r => at(r, false)),
        [{width: 94, box: 'left'}, {width: 68, box: 'right'}, {width: 0, box: 'left'}, {width: 68, box: 'left'}]);
    assert.deepEqual([0, 1, 2, 3].map(r => at(r, true)),
        [{width: 94, box: 'right'}, {width: 68, box: 'left'}, {width: 0, box: 'right'}, {width: 68, box: 'right'}]);
});
test('место на панели: индикаторы уступают имени, имя сокращается, запись экрана остаётся', () => {
    const [soft, hard] = [[38, 44], [40]];
    const sum = list => list.reduce((a, b) => a + b, 0);
    const right = 300 + sum(soft) + sum(hard);
    const fit = width => panelFit(width, {fixed: 138, app: 166, right, soft, hard});
    assert.deepEqual(fit(1200), {app: 166, hidden: 0});
    assert.deepEqual(fit(650), {app: 90, hidden: 0});             // имя с многоточием
    assert.deepEqual(fit(640), {app: 118, hidden: 1});            // уступает раскладка
    assert.deepEqual(fit(540), {app: 62, hidden: 2});             // и специальные возможности
    assert.deepEqual(fit(530), {app: 0, hidden: 1});              // имени не хватает места
    assert.deepEqual(fit(470), {app: 0, hidden: 3});
    for (let width = 360; width <= 1300; width++) {
        const {app, hidden} = fit(width);
        const used = 138 + app + 300 + sum([...soft, ...hard].slice(hidden));
        assert(width < 438 || used <= width, `${width}: ${used}`);
        assert(!app || (app >= 56 && hidden <= soft.length));
    }
});
test('состояние системы: тип сети, уровень Wi-Fi и заливка батареи', () => {
    // MMModemAccessTechnology: LTE, LTE + 5G NSA, HSPA+, UMTS, EDGE, неизвестно.
    assert.deepEqual([1 << 14, 1 << 14 | 1 << 15, 1 << 9, 1 << 5, 1 << 4, 0].map(networkText),
        ['LTE', '5G', '3G', '3G', '2G', '']);
    assert.deepEqual(['excellent', 'good', 'ok', 'weak', 'none'].map(l => wifiLevel(`network-wireless-signal-${l}-symbolic`)),
        [3, 3, 2, 1, 1]);
    assert.equal(wifiLevel('network-wireless-acquiring-symbolic'), 1);
    assert.deepEqual([0, 4, 9, 42, 74, 95, 100, 120].map(p => batteryIcon(p, false).match(/\d+/)[0]),
        ['0', '0', '10', '40', '70', '100', '100', '100']);
    assert.equal(batteryIcon(42, true), 'spacewar-battery-charging-symbolic');
});
test('оставляем штатную геометрию для внешнего экрана и неподдерживаемых режимов', () => {
    for (const change of [
        s => s[1].push(s[1][0]), s => s[2].push(s[2][0]),
        s => s[1][0][0][0] = 'HDMI-1', s => s[1][0][1][0][1] = 720,
        s => s[1][0][1][0][6] = {}, s => s[3]['layout-mode'] = 2,
        s => s[2][0][3] = 4, s => s[2][0][2] = 0,
    ]) {
        const s = JSON.parse(JSON.stringify(state(0, 1.5)));
        change(s);
        assert.equal(panelLayout(s), null);
    }
});

test('ряды клавиш по эскизу: ширина ряда одинаковая, буквы и цифры на месте', () => {
    const text = keys => keys.filter(k => k.kind === 'letter' || k.kind === 'digit').map(k => k.strings[0]).join('');
    for (const group of OWN_LAYOUTS) {
        for (const options of Array.from({length: 16}, (_, n) =>
            ({shift: !!(n & 1), terminal: !!(n & 2), landscape: !!(n & 4), lock: !!(n & 8)}))) {
            const rows = keyRows(group, options);
            assert.equal(rows.length, options.landscape ? 4 : 5);
            for (const {keys} of rows) {
                const used = keys.reduce((sum, k) => sum + k.width, 0) + 2 * keys[0].leftOffset;
                assert.equal(used, ROW, JSON.stringify(keys));
                assert(keys.every(k => k.action || k.keyval || k.strings?.[0]));
            }
        }
    }
    assert.deepEqual(keyRows('ru').map(r => text(r.keys)), ['1234567890', 'йцукенгшщзхъ', 'фывапролджэ', 'ячсмитьбю', ',.']);
    assert.deepEqual(keyRows('us', {terminal: true}).map(r => text(r.keys)), ['1234567890', 'qwertyuiop', 'asdfghjkl', 'zxcvbnm', '/-']);
    assert.equal(text(keyRows('ru', {shift: true})[1].keys), 'ЙЦУКЕНГШЩЗХЪ');
});
test('на блокировке нет эмодзи, в альбомной на их месте «скрыть»', () => {
    for (const group of OWN_LAYOUTS) {
        for (const landscape of [false, true]) {
            const keys = keyRows(group, {lock: true, landscape}).flatMap(r => r.keys);
            const actions = keys.map(k => k.action);
            assert(!actions.includes('emoji'));
            assert.equal(actions.filter(a => a === 'hide').length, landscape ? 1 : 0);
            assert(actions.includes('languageMenu') && keys.some(k => k.label === '?123'));
        }
    }
});
test('ё и ъ долгим нажатием, цифры в альбомной на верхнем ряду', () => {
    const find = (rows, c) => rows.flatMap(r => r.keys).find(k => k.strings?.[0] === c);
    assert.deepEqual(find(keyRows('ru'), 'е').strings, ['е', 'ё', 'е']);
    assert.deepEqual(find(keyRows('ru', {shift: true}), 'Ь').strings, ['Ь', 'Ъ', 'Ь']);
    const [ru] = keyRows('ru', {landscape: true}), [us] = keyRows('us', {landscape: true});
    assert.equal(ru.keys.map(k => k.hint).join(''), '1234567890-=');
    assert.deepEqual(ru.keys[4].strings, ['е', '5', 'ё']);
    assert.equal(us.keys.map(k => k.strings[0]).join(''), 'qwertyuiop-=');
    assert.equal(us.keys.map(k => k.hint ?? '').join(''), '1234567890');
});
test('служебные клавиши: терминал, навигация и F1–F12 в обеих ориентациях', () => {
    const names = (...pages) => pages.flatMap(p => PAD[p].map(([, name]) => name));
    assert.deepEqual(names('keys'), ['Escape', 'Tab', 'mod:Control', 'mod:Alt', 'mod:Super', 'Left', 'Down', 'Up', 'Right', 'page:function']);
    assert.equal(PAD.left.length, 8);
    assert.equal(PAD.right.length, 8);
    for (const name of ['Escape', 'Tab', 'Home', 'End', 'Delete', 'Page_Up', 'Page_Down', 'Up', 'Down', 'Left', 'Right', 'hide'])
        assert(names('left', 'right').includes(name), name);
    const all = Array.from({length: 12}, (_, i) => `F${i + 1}`);
    assert.deepEqual(names('function').filter(n => /^F\d/.test(n)), all);
    assert.deepEqual(names('leftFunction', 'rightFunction').filter(n => /^F\d/.test(n)), all);
    assert.equal(PAD.leftFunction[5][1], 'page:keys');      // на месте F1
    assert.equal(PAD.left[5][1], 'page:function');
});
test('четыре модификатора', () => {
    assert.deepEqual(MODS.map(n => MOD_KEYS[n]), ['Control_L','Alt_L','Shift_L','Super_L']);
});
test('Ctrl+Shift+Tab: модификаторы нажимаются до клавиши и отпускаются в обратном порядке', () => {
    const keypress = [];
    chord(['Control', 'Shift'], 'Tab', (k,p) => keypress.push([k,p]));
    assert.deepEqual(keypress, [['Control',true],['Shift',true],['Tab',true],
        ['Tab',false],['Shift',false],['Control',false]]);
});
test('ошибка нажатия не оставляет модификатор нажатым', () => {
    const keypress = [];
    assert.throws(() => chord(['Alt','Shift'],'F4',(k,p) => {
        if (k === 'F4') throw new Error('device disappeared');
        keypress.push([k,p]);
    }), /device disappeared/);
    assert.deepEqual(keypress, [['Alt',true],['Shift',true],['Shift',false],['Alt',false]]);
});
test('ошибка отпускания не прекращает освобождение других клавиш', () => {
    const keypress = [];
    assert.throws(() => chord(['Alt','Shift'],'F4',(k,p) => {
        if (k === 'F4' && !p) throw new Error('key release failed');
        keypress.push([k,p]);
    }), /key release failed/);
    assert.deepEqual(keypress, [['Alt',true],['Shift',true],['F4',true],['Shift',false],['Alt',false]]);
});
test('копирование/вставка: буквы на тех же позициях при ru', () => {
    assert.deepEqual(shortcutCharacters('сМЯф', new Set(['Control','Shift'])), ['c','v','z','a']);
    assert.deepEqual(shortcutCharacters('сМЯф', new Set(['Alt'])), ['c','v','z','a']);
    assert.deepEqual(shortcutCharacters('ёъхэжюь', new Set(['Super'])), ['`',']','[',"'",';','.','m']);
});
test('обычный кириллический ввод, Shift и суррогатные пары не преобразуются', () => {
    assert.deepEqual(shortcutCharacters('Съёмка🙂', new Set(['Shift'])), Array.from('Съёмка🙂'));
    assert.deepEqual(shortcutCharacters('Съёмка🙂', new Set()), Array.from('Съёмка🙂'));
});
test('udev: две физические клавиатуры, но не кнопки телефона, touchscreen или виртуальный OSK', () => {
    const base = {node: '/dev/input/event12', keyboard: '1'};
    assert(physicalKeyboard({...base, path:'/sys/devices/platform/soc/xhci_hcd/usb1/1-1/input/input12/event12'}));
    assert(physicalKeyboard({...base, path:'/sys/devices/platform/soc/hci0/hci0:1/0005:2433:1111/input/input12/event12'}));
    assert(!physicalKeyboard(null));
    const uhid = '/sys/devices/virtual/misc/uhid/0005:2433:1111.000A/input/input12/event12';
    assert(physicalKeyboard({...base, bus:'bluetooth', path:uhid}));
    assert(!physicalKeyboard({...base, bus:'usb', path:uhid}));
    assert(!physicalKeyboard({...base, bus:'bluetooth', path:uhid.replace('/uhid/', '/other/')}));
    assert(!physicalKeyboard({...base, path:'/sys/devices/virtual/input/input12/event12'}));
    assert(!physicalKeyboard({...base, keyboard:'0', path:'/sys/devices/platform/gpio-keys/input/input12/event12'}));
    assert(!physicalKeyboard({...base, keyboard:undefined, path:'/sys/devices/platform/touchscreen/input/input12/event12'}));
    assert(!physicalKeyboard({...base, node:'/dev/input/by-id/event12', path:'/sys/devices/usb12'}));
});

test('Ctrl от GNOME и Shift с панели образуют одно нажатие с обратным отпусканием', () => {
    const keysyms = {KEY_Control_L: 1, KEY_Shift_L: 2};
    const native = new Set([1]);
    const keys = mergedKeys(new Set(['Control', 'Shift']), native, keysyms);
    assert.deepEqual(keys, [1, 2]);
    assert.deepEqual([...native], [1]);
    const log = [];
    chord(keys, 3, (v, down) => log.push(down ? v : -v));
    assert.deepEqual(log, [1,2,3,-3,-2,-1]);
});
test('без штатных модификаторов сохраняется порядок клавиш панели', () => {
    assert.deepEqual(mergedKeys(new Set(['Alt','Control']), undefined,
        {KEY_Control_L: 1, KEY_Alt_L: 2}), [1, 2]);
});
test('GNOME узнаёт иконки по первым байтам и перекрашивает только заливку', () => {
    const names = ['keyboard', 'lock', 'recent', 'muted', 'wifi-1', 'wifi-2', 'wifi-3', 'battery-charging',
        ...Array.from({length: 11}, (_, i) => `battery-${i * 10}`)].map(n => `spacewar-${n}-symbolic`);
    for (const name of names) {
        const svg = readFileSync(new URL(`./spacewar-touch@spacewar.local/icons/${name}.svg`, import.meta.url), 'utf8');
        assert(svg.startsWith('<svg '), name);
        assert(!/stroke[=-]|fill="none"/.test(svg), name);
    }
});
test('a panel button keeps clear of the screen corner', () => {
    // Portrait at 200%: the button is 12 px below the top edge.
    assert.equal(cornerGap(2, 12, 12), 13);
    // Landscape: the panel is as high as the button.
    assert.equal(cornerGap(2, 0, 12), 42);
    assert.equal(cornerGap(1.7391304347826086, 0, 12), 50);
    // Below the corner there is nothing to avoid.
    assert.equal(cornerGap(2, 42, 12), 0);
});

test('меню: отступ от панели, а не от кнопки, и слова на языке сеанса', () => {
    // Portrait at 200%: the panel is 68 high, the button of 44 is centred in it.
    assert.deepEqual([0, 4.9, 5, 59.9, 60, 1439, 1440, 15 * 1440, 60 * 1440, 400 * 1440].map(m => ageText(m, 'ru_RU')),
        ['сейчас', 'сейчас', '5 мин', '59 мин', '1 ч', '23 ч', '1 дн', '2 нед', '2 мес', '1 г']);
    assert.equal(ageText(120, 'C'), '2 h');
    assert.deepEqual(menuGap(false, 68, 56, 12), {gap: 12, rise: 12});
    assert.deepEqual(menuGap(true, 44, 44, 12), {gap: -2, rise: 12});
    assert.equal(menuText('ru_RU.UTF-8').mobile, 'Мобильная');
    assert.equal(menuText('C').mobile, 'Mobile');
    assert.deepEqual(Object.keys(menuText('ru')), Object.keys(menuText('en')));
});
test('пружина: приходит в цель, перелёт по затуханию, долгий кадр не больше 34 мс', () => {
    const run = params => {
        let [x, v, max, frames] = [0, 0, 0, 0];
        while (!springAtRest(x, v, 1) && frames < 600) {
            [x, v] = springStep(x, v, 1, 1 / 120, params);
            max = Math.max(max, x);
            frames++;
        }
        return {x, max, seconds: frames / 120};
    };
    const soft = run();
    assert(Math.abs(soft.x - 1) < 0.001 && soft.seconds < 1.2, `${soft.seconds}`);
    assert(soft.max > 1.01 && soft.max < 1.05, `${soft.max}`);      // z = 0.74
    assert(run(GENIE_SPRING).max < 1.01);                           // z = 0.86
    assert.deepEqual(springStep(0, 0, 1, 5), springStep(0, 0, 1, MAX_STEP));
    // Скорость пальца остаётся у пружины: перехват на середине не обрывает движение.
    assert(springStep(0.5, 3, 0, 1 / 120)[0] > 0.5);
});
test('волна дока: место под пальцем не уезжает, растут только значки', () => {
    const items = [1, 2, 3, 4, 5].map(() => ({width: DOCK.icon, zoom: true}));
    const rest = dockWave(items, 0, 0);
    assert.deepEqual(rest.centres, [-160, -80, 0, 80, 160]);
    assert.equal(rest.right - rest.left + 2 * DOCK.pad, 420);       // плашка из эскиза
    for (let finger = -199; finger <= 199; finger += 7) {
        const wave = dockWave(items, finger, 1);
        const i = wave.under;
        assert.equal(i, Math.floor((finger + 200) / 80));
        const slot = items[i].width * wave.scales[i] + DOCK.gap;
        const part = (finger - (wave.centres[i] - slot / 2)) / slot;
        assert(Math.abs(part - (finger + 200 - 80 * i) / 80) < 1e-9, `${finger}: ${part}`);
    }
    const middle = dockWave(items, 0, 1);
    assert.equal(middle.scales[2], 1.52);
    assert(middle.scales[1] > 1.1 && middle.scales[1] < middle.scales[2]);
    const line = dockWave([...items, {width: 1, zoom: false}], 250, 1);
    assert.equal(line.scales[5], 1);
});
test('длинный док: ряд кончается вместе с плашкой, значок под пальцем целый', () => {
    const half = 250;
    // Помещается: плашка идёт за волной и не уходит за край экрана.
    assert.deepEqual(dockScroll({scroll: 0, limit: 0, left: -200, right: 200, half}), {offset: 0, over: 0});
    assert.deepEqual(dockScroll({scroll: 0, limit: 0, left: -280, right: 200, half}), {offset: -30, over: 0});
    // Длинный: в начале, в середине и в конце край ряда не заходит внутрь плашки.
    for (const scroll of [-50, 0, 50])
        assert.deepEqual(dockScroll({scroll, limit: 50, left: -300, right: 300, half}), {offset: scroll, over: 0});
    // Волна на первом значке: он остаётся целым, пока растёт.
    const hot = {centre: -290, size: 90};
    const at = strength => dockScroll({scroll: -50, limit: 50, left: -335, right: 300, half, strength, hot}).offset;
    assert.equal(at(1), -85);                       // hot.centre - size / 2 + half
    assert.equal(at(0), -50);
    assert.equal(at(0.5), -67.5);
    // Оттянули за конец: идёт на треть пути, а плашка на месте.
    assert.equal(rubber(20, 50), 20);
    assert.equal(rubber(80, 50), 60);
    assert.equal(rubber(-80, 50), -60);
    assert.deepEqual(dockScroll({scroll: -70, limit: 50, left: -300, right: 300, half}), {offset: -50, over: -20});
});
test('семь избранных с плиткой клавиатуры на 174 % стоят без прокрутки', () => {
    const room = 621 - 2 * DOCK.margin;
    // Плитка, разделитель, семь значков, разделитель, все приложения: 754.
    const seven = dockSize(754, 830, room);
    assert(seven.long && seven.limit === 0 && seven.fit >= DOCK.squeeze && seven.fit < DOCK.least, `${seven.fit}`);
    assert(Math.abs(754 * seven.fit + 2 * DOCK.pad - room) < 1e-9);
    // Помещается в покое и при 0,8: размер 0,8.
    assert.deepEqual(dockSize(700, 800, room), {long: true, fit: DOCK.least, limit: 0});
    // Ещё один значок: снова 0,8 и ряд листается.
    const eight = dockSize(834, 910, room);
    assert(eight.fit === DOCK.least && Math.abs(eight.limit - (834 * 0.8 + 20 - room) / 2) < 1e-9);
    // Помещается и с волной: без прокрутки.
    assert.deepEqual(dockSize(497, 560, room), {long: false, fit: 1, limit: 0});
});
test('жест снизу: 110 док, со 130 окно, свернуть дальше 300 или быстрым движением', () => {
    assert.deepEqual([0, 55, 110, 400].map(pullDock), [0, 0.5, 1, 1]);
    assert.deepEqual([100, 130, 390, 900].map(pullWindow), [0, 0, 0.4, 0.8]);
    assert(!pullMinimizes(300, 0) && pullMinimizes(301, 0));
    assert(pullMinimizes(140, 600) && !pullMinimizes(120, 600) && !pullMinimizes(140, -600));
});
test('нажатие на значок: запуск, развернуть, вперёд, свернуть', () => {
    assert.equal(dockAction(false, []), 'launch');
    assert.equal(dockAction(true, [{minimized: true, front: false}]), 'restore');
    assert.equal(dockAction(true, [{minimized: false, front: false}]), 'raise');
    assert.equal(dockAction(true, [{minimized: false, front: false}, {minimized: false, front: true}]), 'minimize');
});

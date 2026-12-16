// SPDX-License-Identifier: MIT
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const code = readFileSync(new URL('./spacewar-touch@spacewar.local/logic.js', import.meta.url), 'utf8');
const {PAD, MODS, MOD_KEYS, mergedKeys, chord, physicalKeyboard, shortcutCharacters} =
    await import('data:text/javascript;base64,' + Buffer.from(code).toString('base64'));

test('полный блок навигации и терминала', () => {
    const keys = new Set(PAD.nav.flat().map(([,name]) => name));
    for (const n of ['Escape','Tab','Up','Down','Left','Right','Home','End','Page_Up','Page_Down','Delete','BackSpace'])
        assert(keys.has(n));
});
test('F1–F12 в отдельном блоке, не мультимедиа', () => {
    assert.deepEqual(PAD.function.flat().map(([,n]) => n), Array.from({length: 12}, (_,i) => 'F'+(i+1)));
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

// SPDX-License-Identifier: MIT
// This form has no reference to GDM's AuthPrompt. Only the two NEW-account
// fields belong to it. The administrator authenticates in Shell's polkit agent.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {ModalDialog} from 'resource:///org/gnome/shell/ui/modalDialog.js';

const ru = GLib.get_language_names()[0].startsWith('ru');
export const tr = (russian, english) => ru ? russian : english;
export const createLabel = tr('Создать пользователя', 'Create user');
const helper = '/usr/lib/spacewar/greeter-add-user';

function moveAboveKeyboard(layout, width, height, kb) {
    const remaining = height - kb;
    for (const [style, enabled] of [
        ['swg-short', width > height && remaining < 420],
        ['swg-tight', width > height && remaining < 280],
        ['swg-narrow', width < 510],
    ]) {
        if (enabled)
            layout.add_style_class_name(style);
        else
            layout.remove_style_class_name(style);
    }
    layout.translation_y = -Math.round(kb / 2);
}

function position(modal) {
    // Unlike a client window, a Shell dialog is not lifted with the keyboard.
    const adjust = () => {
        const {height, width} = Main.layoutManager.primaryMonitor;
        const kb = Main.keyboard.visible ? Main.layoutManager.keyboardBox.height : 0;
        moveAboveKeyboard(modal.contentLayout.get_parent(), width, height, kb);
    };
    Main.layoutManager.connectObject('monitors-changed', adjust, modal);
    Main.layoutManager.keyboardBox.connectObject('notify::height', adjust, modal);
    Main.keyboard.connectObject('visibility-changed', adjust, modal);
    adjust();
}

export class Accounts {
    open() {
        if (this._modal || this._pending || this._gone)
            return;
        const modal = this._modal = new ModalDialog({styleClass: 'swg-add'});
        const name = new St.Entry({hint_text: tr('Логин', 'Username'), can_focus: true});
        const first = new St.PasswordEntry({hint_text: tr('Новый пароль', 'New password'), can_focus: true});
        const repeat = new St.PasswordEntry({hint_text: tr('Повторите пароль', 'Confirm password'), can_focus: true});
        const note = new St.Label({style_class: 'swg-note',
            text: tr('Потребуется подтверждение администратора', 'An administrator must confirm')});
        note.clutter_text.line_wrap = true;
        name.clutter_text.set_max_length(32);
        for (const field of [first, repeat])
            field.clutter_text.set_max_length(128);
        const title = new St.Label({style_class: 'swg-title', text: createLabel});
        for (const actor of [title, name, first, repeat, note])
            modal.contentLayout.add_child(actor);
        const clear = () => {
            first.set_text('');
            repeat.set_text('');
        };
        const submit = () => {
            if (this._pending || this._gone)
                return;
            const login = name.get_text();
            if (!/^[a-z][a-z0-9_-]{0,31}$/.test(login)) {
                note.text = tr('Логин должен начинаться с a–z. Допустимы a–z, 0–9, «-» и «_».',
                    'Start with a–z. Use a–z, 0–9, hyphen or underscore.');
                name.grab_key_focus();
                return;
            }
            const secret = first.get_text();
            if ([...secret].length < 8 || !secret.trim() || login === secret ||
                new TextEncoder().encode(secret).length > 128) {
                note.text = tr('От 8 символов до 128 байт. Пароль должен отличаться от логина.',
                    'Use at least 8 characters, up to 128 bytes, different from the username.');
                first.grab_key_focus();
                return;
            }
            if (secret !== repeat.get_text()) {
                note.text = tr('Пароли не совпадают', 'Passwords do not match');
                repeat.grab_key_focus();
                return;
            }
            this._pending = true;
            clear();
            // Release the modal grab before polkit asks for authorization.
            modal.connect('closed', () => this._send(login, secret));
            modal.close();
        };
        name.clutter_text.connect('activate', () => first.grab_key_focus());
        first.clutter_text.connect('activate', () => repeat.grab_key_focus());
        repeat.clutter_text.connect('activate', submit);
        modal.setButtons([
            {label: tr('Отмена', 'Cancel'), key: Clutter.KEY_Escape, action: () => modal.close()},
            {label: tr('Создать', 'Create'), action: submit},
        ]);
        modal.setInitialKeyFocus(name);
        modal.connect('closed', clear);
        modal.connect('destroy', () => {
            if (this._modal === modal)
                this._modal = null;
        });
        position(modal);
        if (!modal.open())
            modal.destroy();
    }

    _send(login, secret) {
        if (this._gone)
            return;
        try {
            const flags = Gio.SubprocessFlags;
            const worker = Gio.Subprocess.new([helper],
                flags.STDIN_PIPE | flags.STDOUT_SILENCE | flags.STDERR_SILENCE);
            // No password in arguments, environment, paths, files or the journal.
            worker.communicate_utf8_async(login + '\n' + secret, null, (process, result) => {
                let code = 14;
                try {
                    process.communicate_utf8_finish(result);
                    if (process.get_if_exited())
                        code = process.get_exit_status();
                } catch {
                    // Report only a fixed message.
                }
                this._result(code);
            });
        } catch {
            this._result(14);
        }
    }

    // Only adjust the outer box for AccountsService during our own request.
    // The administrator prompt and all input handling stay with polkit.
    positionConfirmation(width, height, kb) {
        if (!this._pending)
            return;
        const group = Main.layoutManager.modalDialogGroup;
        const modal = group.get_children().find(actor => actor instanceof ModalDialog &&
            actor.actionId === 'org.freedesktop.accounts.user-administration');
        const layout = modal?.contentLayout?.get_parent();
        if (!layout)
            return;
        if (!layout.has_style_class_name('swg-confirm')) {
            this._restoreConfirmation?.();
            const saved = layout.translation_y;
            const id = layout.connect('destroy', () => { this._restoreConfirmation = null; });
            layout.add_style_class_name('swg-confirm');
            this._restoreConfirmation = () => {
                layout.disconnect(id);
                for (const style of ['swg-short', 'swg-tight', 'swg-narrow', 'swg-confirm'])
                    layout.remove_style_class_name(style);
                layout.translation_y = saved;
                this._restoreConfirmation = null;
            };
        }
        moveAboveKeyboard(layout, width, height, kb);
    }

    _result(code) {
        this._pending = false;
        this._restoreConfirmation?.();
        if (this._gone)
            return;
        const messages = {
            0: tr('Пользователь создан. Выберите его для входа.', 'Account created. Select it to sign in.'),
            10: tr('Проверьте логин и новый пароль.', 'Check the username and new password.'),
            11: tr('Этот логин уже занят.', 'This username is already in use.'),
            12: tr('Создание отменено или запрещено.', 'Account creation cancelled or denied.'),
            13: tr('Учётная запись создана. Проверьте пароль в настройках пользователей.',
                'Account created. Check its password in Users settings.'),
        };
        const modal = this._modal = new ModalDialog({styleClass: 'swg-add'});
        const message = new St.Label({text: messages[code] ??
            tr('Не удалось завершить операцию. Проверьте настройки пользователей.',
                'Operation failed. Check Users settings.')});
        message.clutter_text.line_wrap = true;
        modal.contentLayout.add_child(message);
        modal.setButtons([{label: tr('Закрыть', 'Close'), action: () => modal.close(),
            key: Clutter.KEY_Escape, default: true}]);
        modal.connect('destroy', () => {
            if (this._modal === modal)
                this._modal = null;
        });
        position(modal);
        if (!modal.open())
            modal.destroy();
    }

    destroy() {
        this._gone = true;
        this._restoreConfirmation?.();
        this._modal?.close();
    }
}

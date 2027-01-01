// SPDX-License-Identifier: MIT
// Only appended to the disposable QEMU guest's copy by guest.py. No API is
// exported and no credentials leave the VM. Never shipped with the greeter.
function exerciseGreeter(ui) {
    const {d, p} = ui;
    let phase = 'login';
    let tryCancel = true;
    const result = ui._accounts._result.bind(ui._accounts);
    ui._accounts._result = code => {
        console.log('SPACEWAR_GUEST_RESULT_' + code);
        result(code);
        if (tryCancel)
            phase = code === 12 ? 'denied' : 'error';
        else
            phase = code === 0 ? 'done' : 'error';
    };
    GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 1, () => {
        if (phase === 'login' && p.mapped && ui.who.mapped &&
            d._user?.get_user_name() === 'spacewar' && p._entry.reactive) {
            console.log('SPACEWAR_GUEST_AUTOMATIC_SELECTION');
            ui.actions.get_first_child().emit('clicked', 1);
            phase = 'form';
        } else if (phase === 'form' && ui._accounts._modal?.mapped) {
            const modal = ui._accounts._modal;
            const [, login, first, second] = modal.contentLayout.get_children();
            const oneUse = GLib.uuid_string_random();
            login.set_text(tryCancel ? 'swcancel' : 'swguest');
            first.set_text(oneUse);
            second.set_text(oneUse);
            phase = 'admin';
            modal.buttonLayout.get_last_child().emit('clicked', 1);
        } else if (phase === 'admin') {
            // The host sends the ephemeral administrator password via QMP
            // only after the actual system authentication dialog owns focus.
            const focus = global.stage.get_key_focus();
            const dialogs = Main.layoutManager.modalDialogGroup.get_children();
            const admin = dialogs.find(a => a.mapped && focus && a.contains(focus) &&
                a.actionId === 'org.freedesktop.accounts.user-administration' &&
                a.constructor.name.includes('AuthenticationDialog'));
            if (admin) {
                console.log(tryCancel ? 'SPACEWAR_GUEST_CANCEL_PROMPT' : 'SPACEWAR_GUEST_POLKIT_PROMPT');
                phase = 'pending';
            }
        } else if (phase === 'denied' && ui._accounts._modal?.mapped) {
            ui._accounts._modal.close();
            phase = 'retry';
        } else if (phase === 'retry' && d._userSelectionBox.visible && !ui._accounts._modal) {
            tryCancel = false;
            d._userSelectionBox.get_last_child().emit('clicked', 1);
            phase = 'form';
        } else if (phase === 'done' && ui._accounts._modal?.mapped &&
            d._userList.getItemFromUserName('swguest')) {
            ui._accounts._modal.close();
            phase = 'picker';
        } else if (phase === 'picker' && d._userSelectionBox.visible && !ui._accounts._modal) {
            d._userList.getItemFromUserName('spacewar').emit('activate');
            phase = 'return';
        } else if (phase === 'return' && p.mapped && p._entry.reactive &&
                   p._entry.contains(global.stage.get_key_focus())) {
            console.log('SPACEWAR_GUEST_PROMPT_RESTORED');
            return GLib.SOURCE_REMOVE;
        }
        return phase === 'error' ? GLib.SOURCE_REMOVE : GLib.SOURCE_CONTINUE;
    });
}

// SPDX-License-Identifier: GPL-3.0-or-later
//
// (и) After an automatic rollback, one notification (lib/rollbackNotice.js).
//
// Read once when the person's session starts: the note is written before
// the reboot into the working snapshot, so it is there by the login.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import * as MessageTray from 'resource:///org/gnome/shell/ui/messageTray.js';

import {NOTE_PATH, RETRY_NOTE_PATH, noticeText, parseNote, parseRetryNote, retryText, shouldShow} from './lib/rollbackNotice.js';

export class RollbackNotice {
    constructor(settings, path = NOTE_PATH, retryPath = RETRY_NOTE_PATH) {
        this._settings = settings;
        this._notes = [
            {path, parse: parseNote, field: 'failed', key: 'rollback-noticed', words: noticeText},
            {path: retryPath, parse: parseRetryNote, field: 'retried', key: 'retry-noticed', words: retryText},
        ];
        this._cancellable = null;
    }

    enable() {
        this._cancellable = new Gio.Cancellable();
        for (const note of this._notes)
            this._read(note);
    }

    _read({path, parse, field, key, words}) {
        const file = Gio.File.new_for_path(path);
        file.load_contents_async(this._cancellable, (_f, res) => {
            let text;
            try {
                const [, bytes] = file.load_contents_finish(res);
                text = new TextDecoder().decode(bytes);
            } catch (e) {
                // No note: nothing happened. Anything else is worth a line.
                if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND) &&
                    !e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                    console.warn(`Vilna: could not read ${path}: ${e.message}`);
                return;
            }
            const note = parse(text);
            const now = Math.floor(GLib.get_real_time() / 1e6);
            if (!shouldShow(note, this._settings.get_string(key), now))
                return;
            this._settings.set_string(key, note[field]);
            this._notify(words(GLib.get_language_names()));
        });
    }

    disable() {
        this._cancellable?.cancel();
        this._cancellable = null;
    }

    _notify(text) {
        const source = MessageTray.getSystemSource();
        const notification = new MessageTray.Notification({
            source,
            title: text.title,
            body: text.body,
            iconName: 'software-update-urgent-symbolic',
        });
        source.addNotification(notification);
    }
}

// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) Preferences of the Vilna extension: the desktop widgets, the
// place for the weather, the sounds (theme, and each sound on or off) and
// the icons (Vilna style, light and dark sets) and
// the dock (place, icon size, hiding, transparency, springy icons) and
// the fingerprint (tries before the password, and whether a
// key in the TPM unlocks the «Login» keyring after a fingerprint login).
// There is no weather, and nothing
// goes to the network, until the person chooses a place. To choose it the person either types a town (only that
// text goes to Open-Meteo's search) or, after agreeing in a dialog, lets
// the system find their approximate position, rounded to about 10 km.

import Adw from 'gi://Adw';
import GObject from 'gi://GObject';
import Gdk from 'gi://Gdk';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Gtk from 'gi://Gtk';
import Pango from 'gi://Pango';
import Soup from 'gi://Soup?version=3.0';

import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

import {
    CARD_KEYS, cardOrder, geocodeUrl, languageOf, parseGeocode, placeCard, roundForPrivacy, weatherPlace,
    widgetText,
} from './lib/widgets.js';
import {DISCLAIMER, SITE_URL, alertText} from './lib/alerts.js';
import {clockText} from './lib/clockInfo.js';
import {LAYOUTS, layoutName} from './lib/clockLayout.js';
import {INDICATORS} from './lib/hwStats.js';
import {hwText} from './lib/hwText.js';
import {SOUND_EVENTS, SOUND_THEMES, soundText} from './lib/soundTheme.js';
import {ICON_STYLES, VILNA_ICON_THEMES, iconText, iconThemeFor} from './lib/iconTheme.js';
import {
    HIDE_MODES, ICON_SIZE_MAX, ICON_SIZE_MIN, ICON_SIZE_STEP, POSITIONS, clampIconSize, dockText, hideKeys, hideMode,
} from './lib/dock.js';
import {
    CONF_PATH, HELPER_PATH, TRIES_DEFAULT, TRIES_MAX, TRIES_MIN, KEYRING_TOOL, fingerprintText, keyringCommand, keyringCredPath, keyringInput, keyringOutcome, parseConf,
    parseKeyringReply, saveCommand,
} from './lib/fingerprint.js';
import {prefsTitle} from './lib/prefsTitle.js';
import {MODES, panelMode} from './lib/widgetPanel.js';
import {FACES, faceName} from './lib/wallpaperFace.js';
import {SCENES, liveText, sceneName} from './lib/liveWallpaper.js';
import {BORDERS, CORNERS, SCALE_MAX, SCALE_MIN, SCALE_STEP, WIDTHS, cleanFamily} from './lib/widgetLook.js';

const DOCK_SCHEMA = 'org.gnome.shell.extensions.dash-to-dock';

// GNOME Shell promisifies Soup in its own process only; the preferences
// run in another one (org.gnome.Shell.Extensions), where without this the
// call returns nothing, the town search threw and showed «Nothing found»
// for every town (Denys, Sagunto, 2026-11-25).
Gio._promisify(Soup.Session.prototype, 'send_and_read_async');

const APP_ID = 'org.gnome.Shell.Extensions';

// org.gnome.system.location, or null when the schema is not installed.
function locationSettings() {
    const schema = Gio.SettingsSchemaSource.get_default()?.lookup('org.gnome.system.location', true);
    return schema ? new Gio.Settings({settings_schema: schema}) : null;
}

function readText(path) {
    try {
        const [ok, bytes] = GLib.file_get_contents(path);
        return ok ? new TextDecoder().decode(bytes) : null;
    } catch {
        return null;
    }
}

export default class VilnaPreferences extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        window.set_title(prefsTitle(GLib.get_language_names()));
        const settings = this.getSettings();
        const t = widgetText(GLib.get_language_names());
        const language = languageOf(GLib.get_language_names());
        const session = new Soup.Session({user_agent: 'Vilna desktop widgets', timeout: 20});
        const cancellable = new Gio.Cancellable();
        window.connect('close-request', () => {
            cancellable.cancel();
            session.abort();
            return false;
        });

        const page = new Adw.PreferencesPage({title: t.prefsTitle, icon_name: 'preferences-desktop-symbolic'});
        window.add(page);

        const shown = new Adw.PreferencesGroup({title: t.prefsTitle});
        const showRow = new Adw.SwitchRow({title: t.showWidgets});
        settings.bind('widgets', showRow, 'active', Gio.SettingsBindFlags.DEFAULT);
        shown.add(showRow);
        page.add(shown);
        page.add(this._liveGroup(settings, language));
        page.add(this._panelGroup(settings, t));
        page.add(this._cardsGroup(settings, t));
        page.add(this._hardwareGroup(settings));
        page.add(this._lookGroup(settings, t));

        const clock = clockText(GLib.get_language_names());
        const clockGroup = new Adw.PreferencesGroup({title: t.clock});
        settings.bind('widget-clock', clockGroup, 'sensitive', Gio.SettingsBindFlags.GET);
        for (const [key, title] of [['clock-alarm', clock.showAlarm], ['clock-zones', clock.showZones]]) {
            const row = new Adw.SwitchRow({title});
            settings.bind(key, row, 'active', Gio.SettingsBindFlags.DEFAULT);
            clockGroup.add(row);
        }
        const layout = new Adw.ComboRow({title: t.clockLayout, model: Gtk.StringList.new(t.clockLayouts)});
        const showLayout = () => {
            const i = LAYOUTS.indexOf(layoutName(settings.get_string('clock-layout')));
            if (layout.selected !== i)
                layout.selected = i;
        };
        layout.connect('notify::selected', () => {
            const value = LAYOUTS[layout.selected];
            if (value && value !== settings.get_string('clock-layout'))
                settings.set_string('clock-layout', value);
        });
        const layoutId = settings.connect('changed::clock-layout', showLayout);
        clockGroup.connect('destroy', () => settings.disconnect(layoutId));
        showLayout();
        clockGroup.add(layout);
        const seconds = new Adw.SwitchRow({title: t.clockSeconds});
        settings.bind('clock-seconds', seconds, 'active', Gio.SettingsBindFlags.DEFAULT);
        clockGroup.add(seconds);
        page.add(clockGroup);

        const where = new Adw.PreferencesGroup({title: t.place, description: t.searchHint});
        settings.bind('weather', where, 'sensitive', Gio.SettingsBindFlags.GET);
        const current = new Adw.ActionRow({title: '', subtitle: t.dataBy});
        current.add_css_class('property');
        // The licence asks for a link next to the data.
        const creditLink = new Gtk.LinkButton({uri: 'https://open-meteo.com/', label: 'open-meteo.com', valign: Gtk.Align.CENTER});
        current.add_suffix(creditLink);
        where.add(current);

        const clearButton = new Gtk.Button({label: t.clearPlace, valign: Gtk.Align.CENTER});
        clearButton.connect('clicked', () => settings.set_value('weather-location', new GLib.Variant('(sdd)', ['', 0, 0])));
        current.add_suffix(clearButton);

        const showCurrent = () => {
            const place = weatherPlace(settings.get_value('weather-location').deepUnpack());
            current.title = place ? place.name : t.chooseCity;
            clearButton.visible = Boolean(place);
        };
        settings.connect('changed::weather-location', showCurrent);
        showCurrent();

        const choose = (name, lat, lon) =>
            settings.set_value('weather-location', new GLib.Variant('(sdd)', [name, lat, lon]));

        // Search: the text typed goes to Open-Meteo's geocoding, nothing else.
        const search = new Gtk.SearchEntry({placeholder_text: t.search, margin_top: 12});
        where.add(search);
        const results = new Gtk.ListBox({selection_mode: Gtk.SelectionMode.NONE, css_classes: ['boxed-list'], margin_top: 6});
        results.visible = false;
        where.add(results);
        let token = 0;
        search.connect('activate', async () => {
            const query = search.text.trim();
            const mine = ++token;
            results.remove_all();
            if (!query) {
                results.visible = false;
                return;
            }
            let found = [];
            let failed = false;
            try {
                const message = Soup.Message.new('GET', geocodeUrl(query, language));
                const bytes = await session.send_and_read_async(message, GLib.PRIORITY_DEFAULT, cancellable);
                found = parseGeocode(new TextDecoder().decode(bytes.get_data()));
            } catch (e) {
                console.warn(`Vilna prefs: town search failed: ${e.message}`);
                failed = true;
            }
            if (mine !== token)
                return;
            if (!found.length)
                results.append(new Adw.ActionRow({title: failed ? t.searchFailed : t.notFound}));
            for (const r of found) {
                const row = new Adw.ActionRow({title: r.name, subtitle: r.detail, activatable: true});
                row.connect('activated', () => {
                    choose(r.name, r.lat, r.lon);
                    results.remove_all();
                    results.visible = false;
                    search.text = '';
                });
                results.append(row);
            }
            results.visible = true;
        });

        // My location: only after the person agrees, and rounded.
        const mineButton = new Gtk.Button({label: t.useMine, halign: Gtk.Align.START, margin_top: 12});
        mineButton.add_css_class('pill');
        where.add(mineButton);
        const status = new Gtk.Label({wrap: true, xalign: 0, margin_top: 6, visible: false, css_classes: ['dim-label']});
        where.add(status);
        mineButton.connect('clicked', () => {
            // GNOME's location services are off unless someone turns them
            // on: Vilna skips the privacy page of the first start
            // (vilna-branding vendor.conf), where GNOME asks. While they are
            // off GeoClue refuses every app, so the dialog says that
            // agreeing turns them on; other apps still have to ask.
            const location = locationSettings();
            const servicesOff = location !== null && !location.get_boolean('enabled');
            const body = servicesOff ? `${t.consentBody}\n\n${t.servicesOff}` : t.consentBody;
            const dialog = new Adw.AlertDialog({heading: t.consentTitle, body});
            dialog.add_response('cancel', t.cancel);
            dialog.add_response('send', t.send);
            dialog.set_response_appearance('send', Adw.ResponseAppearance.SUGGESTED);
            dialog.set_default_response('cancel');
            dialog.set_close_response('cancel');
            dialog.connect('response', async (_d, response) => {
                if (response !== 'send')
                    return;
                status.visible = false;
                if (servicesOff) {
                    // GNOME Shell tells GeoClue the new limit over D-Bus; give
                    // it a moment, or the first request may still be refused.
                    location.set_boolean('enabled', true);
                    Gio.Settings.sync();
                    await new Promise(resolve => GLib.timeout_add(GLib.PRIORITY_DEFAULT, 500, () => {
                        resolve();
                        return GLib.SOURCE_REMOVE;
                    }));
                }
                try {
                    const {default: Geoclue} = await import('gi://Geoclue');
                    const simple = await new Promise((resolve, reject) =>
                        Geoclue.Simple.new(APP_ID, Geoclue.AccuracyLevel.CITY, cancellable, (_o, res) => {
                            try {
                                resolve(Geoclue.Simple.new_finish(res));
                            } catch (e) {
                                reject(e);
                            }
                        }));
                    const found = simple.get_location();
                    const lat = roundForPrivacy(found.latitude);
                    const lon = roundForPrivacy(found.longitude);
                    if (lat === null || lon === null)
                        throw new Error('no coordinates');
                    choose(t.myPlace, lat, lon);
                } catch (e) {
                    console.warn(`Vilna prefs: no location: ${e.message}`);
                    status.label = t.locFailed;
                    status.visible = true;
                }
            });
            dialog.present(window);
        });

        page.add(where);

        // Weather warnings (weatherAlerts.js, lib/alerts.js). MeteoAlarm's
        // terms ask for the source, a link and their disclaimer, word for word.
        const a = alertText(GLib.get_language_names());
        const alerts = new Adw.PreferencesGroup({title: a.title, description: a.meteredHint});
        settings.bind('weather', alerts, 'sensitive', Gio.SettingsBindFlags.GET);
        const show = new Adw.SwitchRow({title: a.show});
        settings.bind('weather-alerts', show, 'active', Gio.SettingsBindFlags.DEFAULT);
        alerts.add(show);
        const metered = new Adw.SwitchRow({title: a.metered});
        settings.bind('alerts-metered', metered, 'active', Gio.SettingsBindFlags.DEFAULT);
        alerts.add(metered);
        const zone = new Adw.ActionRow({title: ''});
        zone.add_css_class('property');
        const showZone = () => {
            const [, , codes] = settings.get_value('alert-zones').deepUnpack();
            zone.title = codes.length ? a.zone.replace('%s', codes.join(', ')) : a.zoneNone;
        };
        const zoneId = settings.connect('changed::alert-zones', showZone);
        window.connect('close-request', () => {
            settings.disconnect(zoneId);
            return false;
        });
        showZone();
        alerts.add(zone);
        const source = new Adw.ActionRow({title: a.source, subtitle: DISCLAIMER, activatable: true});
        source.add_suffix(new Gtk.Image({icon_name: 'adw-external-link-symbolic'}));
        source.connect('activated', () => Gio.AppInfo.launch_default_for_uri(SITE_URL, null));
        alerts.add(source);
        page.add(alerts);

        window.add(this._soundsPage(settings));
        window.add(this._iconsPage(settings));
        window.add(this._dockPage(settings));
        window.add(this._fingerprintPage(window));
    }

    // The fingerprint (lib/fingerprint.js): how many tries pam_fprintd
    // gives before the password; it waits without a time limit. Read from the file anyone can
    // read; saved by the helper as root through pkexec, so the polkit dialog
    // asks for an administrator once per save, not at every click.
    _fingerprintPage(window) {
        const f = fingerprintText(GLib.get_language_names());
        const page = new Adw.PreferencesPage({title: f.page, icon_name: 'auth-fingerprint-symbolic'});
        const available = GLib.file_test(HELPER_PATH, GLib.FileTest.IS_EXECUTABLE);
        const group = new Adw.PreferencesGroup({title: f.group, description: available ? f.groupHint : f.missing});
        group.sensitive = available;

        const saved = parseConf(readText(CONF_PATH));
        const tries = Adw.SpinRow.new_with_range(TRIES_MIN, TRIES_MAX, 1);
        tries.set({title: f.tries, subtitle: f.triesHint, value: saved.tries});
        group.add(tries);

        const status = new Gtk.Label({wrap: true, xalign: 0, margin_top: 12, visible: false, css_classes: ['dim-label']});
        const defaults = new Gtk.Button({label: f.defaults, valign: Gtk.Align.CENTER});
        const save = new Gtk.Button({label: f.save, valign: Gtk.Align.CENTER, css_classes: ['suggested-action']});
        const buttons = new Gtk.Box({spacing: 12, halign: Gtk.Align.END, margin_top: 12});
        buttons.append(defaults);
        buttons.append(save);
        group.add(buttons);
        group.add(status);

        let current = saved;
        const showChanged = () => {
            save.sensitive = tries.value !== current.tries;
        };
        tries.connect('notify::value', showChanged);
        showChanged();
        defaults.connect('clicked', () => {
            tries.value = TRIES_DEFAULT;
        });

        const cancellable = new Gio.Cancellable();
        window.connect('close-request', () => {
            cancellable.cancel();
            return false;
        });
        save.connect('clicked', () => {
            save.sensitive = false;
            status.visible = false;
            let process;
            try {
                process = Gio.Subprocess.new(saveCommand(tries.value),
                    Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE);
            } catch (e) {
                console.warn(`Vilna prefs: cannot run the fingerprint helper: ${e.message}`);
                status.label = f.failed;
                status.visible = true;
                showChanged();
                return;
            }
            process.wait_check_async(cancellable, (_p, result) => {
                let ok = false;
                try {
                    ok = process.wait_check_finish(result);
                } catch (e) {
                    // pkexec: 126 when the person cancels, 127 when not allowed.
                    console.warn(`Vilna prefs: fingerprint settings not saved: ${e.message}`);
                }
                if (cancellable.is_cancelled())
                    return;
                current = parseConf(readText(CONF_PATH));
                status.label = ok ? f.saved : f.failed;
                status.visible = true;
                if (!ok) {
                    tries.value = current.tries;
                }
                showChanged();
            });
        });

        page.add(group);
        page.add(this._keyringGroup(window, f, cancellable));
        return page;
    }

    // The «Login» keyring (lib/fingerprint.js, vilna-keyring-tpm): after a
    // fingerprint login no password is typed, so it stayed locked. With the
    // switch on, a key sealed in the TPM for this person unlocks it after
    // every login. The switch asks for the login password once and gives it
    // to the program on stdin, never on the command line.
    _keyringGroup(window, f, cancellable) {
        const available = GLib.file_test(KEYRING_TOOL, GLib.FileTest.IS_EXECUTABLE);
        const group = new Adw.PreferencesGroup({title: f.keyring, description: available ? f.keyringHint : f.missing});
        group.sensitive = available;
        const credPath = keyringCredPath(GLib.get_user_data_dir());
        const isOn = () => GLib.file_test(credPath, GLib.FileTest.EXISTS);
        const row = new Adw.SwitchRow({title: f.keyringSwitch, subtitle: f.keyringSwitchHint, active: isOn()});
        group.add(row);
        const status = new Gtk.Label({wrap: true, xalign: 0, margin_top: 12, visible: false, css_classes: ['dim-label']});
        group.add(status);

        // Shows the real state again; the switch moves before the program has run.
        let settling = false;
        const settle = text => {
            settling = true;
            row.active = isOn();
            settling = false;
            row.sensitive = true;
            status.visible = Boolean(text);
            status.label = text ?? '';
        };

        const run = (wantOn, input) => {
            row.sensitive = false;
            let process;
            try {
                process = Gio.Subprocess.new(keyringCommand(wantOn),
                    Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE);
            } catch (e) {
                console.warn(`Vilna prefs: cannot run vilna-keyring-tpm: ${e.message}`);
                settle(f.keyringFailed);
                return;
            }
            process.communicate_utf8_async(input, cancellable, (_p, result) => {
                let stdout = '';
                try {
                    [, stdout] = process.communicate_utf8_finish(result);
                } catch (e) {
                    console.warn(`Vilna prefs: vilna-keyring-tpm did not finish: ${e.message}`);
                }
                if (cancellable.is_cancelled())
                    return;
                settle(f[keyringOutcome(wantOn, parseKeyringReply(stdout))]);
            });
        };

        row.connect('notify::active', () => {
            if (settling || row.active === isOn())
                return;
            const wantOn = row.active;
            status.visible = false;
            const entry = new Gtk.PasswordEntry({show_peek_icon: true, activates_default: true});
            const dialog = new Adw.AlertDialog({heading: f.keyringSwitch, body: f.keyringAsk, extra_child: entry});
            dialog.add_response('cancel', f.cancel);
            dialog.add_response('continue', f.confirm);
            dialog.set_response_appearance('continue', Adw.ResponseAppearance.SUGGESTED);
            dialog.set_default_response('continue');
            dialog.set_close_response('cancel');
            dialog.connect('response', (_d, response) => {
                const input = keyringInput(entry.text);
                entry.text = '';
                if (response !== 'continue')
                    settle(null);
                else if (input === null)
                    settle(f.keyringWrong);
                else
                    run(wantOn, input);
            });
            dialog.present(window);
        });
        return group;
    }

    // The dock (lib/dock.js): its place, icon size and hiding are Dash to
    // Dock's own keys; the transparency and the springy icons are Vilna's.
    // The cards of the widget column: each can be turned off, and the order
    // changes by dragging a row or with its arrows (widgets-order).
    _cardsGroup(settings, t) {
        const group = new Adw.PreferencesGroup({title: t.cards, description: t.cardsHint});
        settings.bind('widgets', group, 'sensitive', Gio.SettingsBindFlags.GET);
        const names = {
            clock: t.clock, gloxi: t.gloxi, calendar: t.today, weather: t.weather,
            backup: t.backupOk.split(/\s*:/)[0], hardware: hwText(GLib.get_language_names()).cardName,
        };
        const list = new Gtk.ListBox({selection_mode: Gtk.SelectionMode.NONE, css_classes: ['boxed-list']});
        group.add(list);
        const order = () => cardOrder(settings.get_strv('widgets-order'));
        const place = (id, index) => settings.set_strv('widgets-order', placeCard(order(), id, index));
        let focusId = null;

        const fill = () => {
            list.remove_all();
            const ids = order();
            ids.forEach((id, index) => {
                const row = new Adw.ActionRow({title: names[id]});
                const handle = new Gtk.Image({icon_name: 'list-drag-handle-symbolic', css_classes: ['dim-label']});
                row.add_prefix(handle);
                const arrow = (icon, tip, to, enabled) => {
                    const button = new Gtk.Button({
                        icon_name: icon, tooltip_text: tip, valign: Gtk.Align.CENTER, sensitive: enabled,
                        css_classes: ['flat'],
                    });
                    button.update_property([Gtk.AccessibleProperty.LABEL], [`${tip}: ${names[id]}`]);
                    button.connect('clicked', () => {
                        focusId = [id, icon];
                        place(id, to);
                    });
                    row.add_suffix(button);
                    return button;
                };
                const up = arrow('go-up-symbolic', t.moveUp, index - 1, index > 0);
                const down = arrow('go-down-symbolic', t.moveDown, index + 1, index < ids.length - 1);
                const toggle = new Gtk.Switch({valign: Gtk.Align.CENTER});
                settings.bind(CARD_KEYS[id], toggle, 'active', Gio.SettingsBindFlags.DEFAULT);
                row.add_suffix(toggle);
                row.activatable_widget = toggle;

                // Dragging: the row carries its card's id; a drop on another
                // row puts it in that row's place.
                const drag = new Gtk.DragSource({actions: Gdk.DragAction.MOVE});
                drag.connect('prepare', () => Gdk.ContentProvider.new_for_value(id));
                drag.connect('drag-begin', (_s, gdrag) => {
                    const icon = Gtk.DragIcon.get_for_drag(gdrag);
                    icon.child = new Gtk.Label({label: names[id], margin_start: 12, margin_end: 12, margin_top: 6, margin_bottom: 6});
                });
                row.add_controller(drag);
                const drop = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE);
                drop.connect('drop', (_t, value) => {
                    if (typeof value !== 'string' || value === id)
                        return false;
                    place(value, index);
                    return true;
                });
                row.add_controller(drop);
                list.append(row);

                // The arrow just used keeps the focus, on the moved card.
                if (focusId?.[0] === id)
                    (focusId[1] === 'go-up-symbolic' ? (up.sensitive ? up : down) : (down.sensitive ? down : up)).grab_focus();
            });
            focusId = null;
        };
        const changed = settings.connect('changed::widgets-order', fill);
        list.connect('destroy', () => settings.disconnect(changed));
        fill();
        return group;
    }

    // The Computer card: each indicator can be turned off, and then it is
    // not read at all (hwCard.js).
    _hardwareGroup(settings) {
        const h = hwText(GLib.get_language_names());
        const group = new Adw.PreferencesGroup({title: h.title, description: h.indicatorsHint});
        settings.bind('widget-hardware', group, 'sensitive', Gio.SettingsBindFlags.GET);
        for (const id of INDICATORS) {
            const row = new Adw.SwitchRow({title: h[id]});
            settings.bind(`hw-${id}`, row, 'active', Gio.SettingsBindFlags.DEFAULT);
            group.add(row);
        }
        return group;
    }

    // How the widgets look (lib/widgetLook.js, widgetLook.js): fonts, text
    // size, transparency of the cards and of the panel, border, corners,
    // width. Sliders write a moment after the last move.
    // The panel's mode (lib/widgetPanel.js): always visible, hidden behind
    // a tab, compact; open on hover; the key.
    _panelGroup(settings, t) {
        const group = new Adw.PreferencesGroup({title: t.panel});
        settings.bind('widgets', group, 'sensitive', Gio.SettingsBindFlags.GET);
        const mode = new Adw.ComboRow({title: t.panelMode, model: Gtk.StringList.new(t.modes)});
        const hover = new Adw.SwitchRow({title: t.revealOnHover, subtitle: t.hoverHint});
        settings.bind('widgets-reveal-on-hover', hover, 'active', Gio.SettingsBindFlags.DEFAULT);
        const show = () => {
            const value = panelMode(settings.get_string('widgets-mode'));
            const i = MODES.indexOf(value);
            if (mode.selected !== i)
                mode.selected = i;
            hover.sensitive = value !== 'always';
        };
        mode.connect('notify::selected', () => {
            const value = MODES[mode.selected];
            if (value && value !== settings.get_string('widgets-mode'))
                settings.set_string('widgets-mode', value);
        });
        const id = settings.connect('changed::widgets-mode', show);
        group.connect('destroy', () => settings.disconnect(id));
        show();
        // The key, as the Shell shows it (Super+W); changed with gsettings.
        const [key] = settings.get_strv('widgets-key');
        const [ok, keyval, mods] = Gtk.accelerator_parse(key ?? '');
        const shortcut = new Adw.ActionRow({title: t.shortcut});
        shortcut.add_suffix(new Gtk.ShortcutLabel({
            accelerator: ok ? Gtk.accelerator_name(keyval, mods) : '', valign: Gtk.Align.CENTER,
        }));
        // The wallpaper style (lib/wallpaperFace.js, wallpaperFace.js).
        const face = new Adw.ComboRow({title: t.face, subtitle: t.faceHint, model: Gtk.StringList.new(t.faces)});
        const faceWeather = new Adw.SwitchRow({title: t.faceWeather});
        settings.bind('desktop-face-weather', faceWeather, 'active', Gio.SettingsBindFlags.DEFAULT);
        const facePlayer = new Adw.SwitchRow({title: t.facePlayer});
        settings.bind('desktop-face-player', facePlayer, 'active', Gio.SettingsBindFlags.DEFAULT);
        const showFace = () => {
            const value = faceName(settings.get_string('desktop-face'));
            const i = FACES.indexOf(value);
            if (face.selected !== i)
                face.selected = i;
            faceWeather.sensitive = facePlayer.sensitive = value !== 'off';
        };
        face.connect('notify::selected', () => {
            const value = FACES[face.selected];
            if (value && value !== settings.get_string('desktop-face'))
                settings.set_string('desktop-face', value);
        });
        const faceId = settings.connect('changed::desktop-face', showFace);
        group.connect('destroy', () => settings.disconnect(faceId));
        showFace();
        group.add(face);
        group.add(faceWeather);
        group.add(facePlayer);
        group.add(mode);
        group.add(hover);
        group.add(shortcut);
        return group;
    }

    // The animated wallpaper (liveWallpaper.js); off until chosen.
    _liveGroup(settings, language) {
        const text = liveText(language);
        const group = new Adw.PreferencesGroup();
        const row = new Adw.ComboRow({title: text.title, subtitle: text.hint, model: Gtk.StringList.new(text.names)});
        const show = () => {
            const i = SCENES.indexOf(sceneName(settings.get_string('live-wallpaper')));
            if (row.selected !== i)
                row.selected = i;
        };
        row.connect('notify::selected', () => {
            const value = SCENES[row.selected];
            if (value && value !== settings.get_string('live-wallpaper'))
                settings.set_string('live-wallpaper', value);
        });
        const id = settings.connect('changed::live-wallpaper', show);
        group.connect('destroy', () => settings.disconnect(id));
        show();
        group.add(row);
        return group;
    }

    _lookGroup(settings, t) {
        const group = new Adw.PreferencesGroup({title: t.look});
        settings.bind('widgets', group, 'sensitive', Gio.SettingsBindFlags.GET);
        const ids = [];
        const timeouts = new Set();
        group.connect('destroy', () => {
            ids.forEach(id => settings.disconnect(id));
            timeouts.forEach(id => GLib.source_remove(id));
        });

        // A font family, or the system's font when the key is empty.
        const fontRow = (title, key) => {
            const row = new Adw.ActionRow({title});
            const button = new Gtk.FontDialogButton({
                dialog: new Gtk.FontDialog({title}), level: Gtk.FontLevel.FAMILY, valign: Gtk.Align.CENTER,
            });
            button.update_property([Gtk.AccessibleProperty.LABEL], [title]);
            const reset = new Gtk.Button({
                icon_name: 'edit-undo-symbolic', tooltip_text: t.systemFont, valign: Gtk.Align.CENTER, css_classes: ['flat'],
            });
            reset.update_property([Gtk.AccessibleProperty.LABEL], [`${title}: ${t.systemFont}`]);
            let syncing = false;
            const show = () => {
                const family = settings.get_string(key);
                syncing = true;
                button.font_desc = Pango.FontDescription.from_string(family || 'Sans');
                syncing = false;
                row.subtitle = family || t.systemFont;
                reset.sensitive = Boolean(family);
            };
            button.connect('notify::font-desc', () => {
                if (syncing)
                    return;
                const family = cleanFamily(button.font_desc?.get_family());
                if (family !== settings.get_string(key))
                    settings.set_string(key, family);
            });
            reset.connect('clicked', () => settings.set_string(key, ''));
            ids.push(settings.connect(`changed::${key}`, show));
            show();
            row.add_suffix(button);
            row.add_suffix(reset);
            return row;
        };
        group.add(fontRow(t.font, 'widgets-font'));
        group.add(fontRow(t.clockFont, 'widgets-clock-font'));

        const slider = (title, subtitle, key, min, max, step) => {
            const row = new Adw.ActionRow({title, subtitle});
            const scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, min, max, step);
            scale.set({hexpand: true, width_request: 220, valign: Gtk.Align.CENTER, draw_value: true, digits: 0});
            scale.set_format_value_func((_s, value) => `${Math.round(value)} %`);
            scale.update_property([Gtk.AccessibleProperty.LABEL], [title]);
            for (let v = min; v <= max; v += (max - min) / 2)
                scale.add_mark(Math.round(v), Gtk.PositionType.BOTTOM, null);
            scale.set_value(settings.get_int(key));
            let pending = 0;
            scale.connect('value-changed', () => {
                if (pending) {
                    GLib.source_remove(pending);
                    timeouts.delete(pending);
                }
                pending = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 150, () => {
                    timeouts.delete(pending);
                    pending = 0;
                    const value = Math.round(scale.get_value() / step) * step;
                    if (value !== settings.get_int(key))
                        settings.set_int(key, value);
                    return GLib.SOURCE_REMOVE;
                });
                timeouts.add(pending);
            });
            ids.push(settings.connect(`changed::${key}`, () => scale.set_value(settings.get_int(key))));
            row.add_suffix(scale);
            row.activatable_widget = scale;
            return row;
        };
        group.add(slider(t.textSize, '', 'widgets-text-scale', SCALE_MIN, SCALE_MAX, SCALE_STEP));
        group.add(slider(t.cardTransparency, t.haloHint, 'widgets-card-transparency', 0, 100, 1));
        group.add(slider(t.panelTransparency, '', 'widgets-panel-transparency', 0, 100, 1));

        const choice = (title, key, values, names) => {
            const row = new Adw.ComboRow({title, model: Gtk.StringList.new(names)});
            const show = () => {
                const i = values.indexOf(settings.get_string(key));
                if (i >= 0 && row.selected !== i)
                    row.selected = i;
            };
            row.connect('notify::selected', () => {
                const value = values[row.selected];
                if (value && value !== settings.get_string(key))
                    settings.set_string(key, value);
            });
            ids.push(settings.connect(`changed::${key}`, show));
            show();
            return row;
        };
        group.add(choice(t.border, 'widgets-border', BORDERS, t.borders));
        group.add(choice(t.corners, 'widgets-corners', CORNERS, t.cornerNames));
        group.add(choice(t.width, 'widgets-width', WIDTHS, t.widths));
        return group;
    }

    _dockPage(settings) {
        const d = dockText(GLib.get_language_names());
        const page = new Adw.PreferencesPage({title: d.page, icon_name: 'user-desktop-symbolic'});
        const source = Gio.SettingsSchemaSource.get_default();
        const dock = source?.lookup(DOCK_SCHEMA, true) ? new Gio.Settings({schema_id: DOCK_SCHEMA}) : null;
        const ids = [];
        const timeouts = new Set();
        page.connect('destroy', () => {
            ids.forEach(([object, id]) => object.disconnect(id));
            timeouts.forEach(id => GLib.source_remove(id));
        });

        // A slider in a row, named after the row for screen readers. The
        // value is written a moment after the last move, so that the Shell
        // does not rebuild the dock at every step.
        const sliderRow = (title, subtitle, min, max, step, get, set, unit) => {
            const row = new Adw.ActionRow({title, subtitle});
            const scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, min, max, step);
            scale.set({hexpand: true, width_request: 220, valign: Gtk.Align.CENTER, draw_value: true, digits: 0});
            scale.set_format_value_func((_s, value) => `${Math.round(value)}${unit}`);
            scale.update_property([Gtk.AccessibleProperty.LABEL], [title]);
            for (let v = min; v <= max; v += (max - min) / 4)
                scale.add_mark(Math.round(v), Gtk.PositionType.BOTTOM, null);
            scale.set_value(get());
            let pending = 0;
            scale.connect('value-changed', () => {
                if (pending)
                    GLib.source_remove(pending);
                timeouts.delete(pending);
                pending = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 150, () => {
                    timeouts.delete(pending);
                    pending = 0;
                    const value = Math.round(scale.get_value() / step) * step;
                    if (value !== get())
                        set(value);
                    return GLib.SOURCE_REMOVE;
                });
                timeouts.add(pending);
            });
            row.add_suffix(scale);
            row.activatable_widget = scale;
            return [row, scale];
        };

        const look = new Adw.PreferencesGroup({title: d.groupLook});
        const [transparencyRow, transparency] = sliderRow(d.transparency, d.transparencyHint, 0, 100, 1,
            () => settings.get_int('dock-transparency'), v => settings.set_int('dock-transparency', v), ' %');
        ids.push([settings, settings.connect('changed::dock-transparency',
            () => transparency.set_value(settings.get_int('dock-transparency')))]);
        look.add(transparencyRow);
        if (dock) {
            const [sizeRow, size] = sliderRow(d.size, d.sizeHint, ICON_SIZE_MIN, ICON_SIZE_MAX, ICON_SIZE_STEP,
                () => clampIconSize(dock.get_int('dash-max-icon-size')),
                v => dock.set_int('dash-max-icon-size', clampIconSize(v)), ' px');
            ids.push([dock, dock.connect('changed::dash-max-icon-size',
                () => size.set_value(clampIconSize(dock.get_int('dash-max-icon-size'))))]);
            look.add(sizeRow);
        }
        const motion = new Adw.SwitchRow({title: d.motion, subtitle: d.motionHint});
        motion.active = settings.get_string('dock-icon-motion') === 'spring';
        motion.connect('notify::active', () => {
            const value = motion.active ? 'spring' : 'off';
            if (settings.get_string('dock-icon-motion') !== value)
                settings.set_string('dock-icon-motion', value);
        });
        ids.push([settings, settings.connect('changed::dock-icon-motion',
            () => (motion.active = settings.get_string('dock-icon-motion') === 'spring'))]);
        look.add(motion);
        const contrast = new Adw.SwitchRow({title: d.autoContrast, subtitle: d.autoContrastHint});
        contrast.active = settings.get_boolean('dock-auto-contrast');
        contrast.connect('notify::active', () => {
            if (settings.get_boolean('dock-auto-contrast') !== contrast.active)
                settings.set_boolean('dock-auto-contrast', contrast.active);
        });
        ids.push([settings, settings.connect('changed::dock-auto-contrast',
            () => (contrast.active = settings.get_boolean('dock-auto-contrast')))]);
        look.add(contrast);
        page.add(look);

        const place = new Adw.PreferencesGroup({title: d.groupPlace, description: dock ? '' : d.missing});
        place.sensitive = Boolean(dock);
        const position = new Adw.ComboRow({title: d.position, model: Gtk.StringList.new(POSITIONS.map(p => d.positions[p]))});
        const hide = new Adw.ComboRow({title: d.hide, model: Gtk.StringList.new(HIDE_MODES.map(m => d.hides[m]))});
        if (dock) {
            const showPosition = () => {
                const i = POSITIONS.indexOf(dock.get_string('dock-position'));
                position.selected = i < 0 ? 0 : i;
            };
            const showHide = () => {
                hide.selected = HIDE_MODES.indexOf(hideMode({
                    dockFixed: dock.get_boolean('dock-fixed'), intellihide: dock.get_boolean('intellihide'),
                }));
            };
            showPosition();
            showHide();
            position.connect('notify::selected', () => {
                const value = POSITIONS[position.selected];
                if (value && value !== dock.get_string('dock-position'))
                    dock.set_string('dock-position', value);
            });
            hide.connect('notify::selected', () => {
                const mode = HIDE_MODES[hide.selected];
                if (!mode || mode === hideMode({
                    dockFixed: dock.get_boolean('dock-fixed'), intellihide: dock.get_boolean('intellihide'),
                }))
                    return;
                for (const [key, value] of Object.entries(hideKeys(mode)))
                    dock.set_boolean(key, value);
            });
            ids.push([dock, dock.connect('changed::dock-position', showPosition)]);
            for (const key of ['dock-fixed', 'intellihide'])
                ids.push([dock, dock.connect(`changed::${key}`, showHide)]);
        }
        place.add(position);
        place.add(hide);
        page.add(place);
        return page;
    }

    // Sounds (sounds.js, lib/soundTheme.js): the theme, all event sounds on
    // or off (GNOME's own switch), and each sound on or off.
    // The Vilna icon style (iconTheme.js sets the light or dark theme of it).
    _iconsPage(settings) {
        const t = iconText(GLib.get_language_names());
        const desktop = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
        const page = new Adw.PreferencesPage({title: t.page, icon_name: 'preferences-desktop-appearance-symbolic'});
        const group = new Adw.PreferencesGroup({title: t.group, description: t.groupHint});
        const styles = new Adw.ComboRow({
            title: t.style,
            model: Gtk.StringList.new(ICON_STYLES.map(style => t.styles[style])),
        });
        const showStyle = () => {
            const i = ICON_STYLES.indexOf(settings.get_string('icon-style'));
            styles.selected = i < 0 ? 0 : i;
        };
        showStyle();
        styles.connect('notify::selected', () => {
            const style = ICON_STYLES[styles.selected];
            if (style && style !== settings.get_string('icon-style'))
                settings.set_string('icon-style', style);
        });
        group.add(styles);
        const follow = new Adw.SwitchRow({title: t.follow, subtitle: t.followHint});
        settings.bind('icons-follow-high-contrast', follow, 'active', Gio.SettingsBindFlags.DEFAULT);
        group.add(follow);
        // Another icon theme (chosen with Tweaks or gsettings): say so, as
        // the switch to light or dark no longer changes the icons.
        // Activating the row (click, Enter or Space) brings the Vilna icons back.
        const foreign = new Adw.ActionRow({title: t.foreign, activatable: true});
        foreign.add_prefix(new Gtk.Image({icon_name: 'dialog-information-symbolic'}));
        foreign.connect('activated', () => {
            const a11y = Gio.SettingsSchemaSource.get_default()?.lookup('org.gnome.desktop.a11y.interface', true);
            desktop.set_string('icon-theme', iconThemeFor({
                style: settings.get_string('icon-style'),
                colorScheme: desktop.get_string('color-scheme'),
                highContrast: a11y?.has_key('high-contrast')
                    ? new Gio.Settings({settings_schema: a11y}).get_boolean('high-contrast') : false,
                followHighContrast: settings.get_boolean('icons-follow-high-contrast'),
            }));
        });
        const showForeign = () => {
            foreign.visible = !VILNA_ICON_THEMES.includes(desktop.get_string('icon-theme'));
        };
        showForeign();
        group.add(foreign);
        page.add(group);
        const ids = [
            [settings, settings.connect('changed::icon-style', showStyle)],
            [desktop, desktop.connect('changed::icon-theme', showForeign)],
        ];
        page.connect('destroy', () => ids.forEach(([object, id]) => object.disconnect(id)));
        return page;
    }

    _soundsPage(settings) {
        const s = soundText(GLib.get_language_names());
        const sound = new Gio.Settings({schema_id: 'org.gnome.desktop.sound'});
        const page = new Adw.PreferencesPage({title: s.page, icon_name: 'audio-speakers-symbolic'});

        const themeGroup = new Adw.PreferencesGroup({title: s.groupTheme});
        const all = new Adw.SwitchRow({title: s.all, subtitle: s.allHint});
        sound.bind('event-sounds', all, 'active', Gio.SettingsBindFlags.DEFAULT);
        themeGroup.add(all);
        const themes = new Adw.ComboRow({
            title: s.theme,
            model: Gtk.StringList.new(SOUND_THEMES.map(theme => s.themes[theme])),
        });
        const showTheme = () => {
            const i = SOUND_THEMES.indexOf(settings.get_string('sound-theme'));
            themes.selected = i < 0 ? 0 : i;
        };
        showTheme();
        themes.connect('notify::selected', () => {
            const theme = SOUND_THEMES[themes.selected];
            if (theme && theme !== settings.get_string('sound-theme'))
                settings.set_string('sound-theme', theme);
        });
        themeGroup.add(themes);
        page.add(themeGroup);

        const events = new Adw.PreferencesGroup({title: s.groupEvents, description: s.eventsHint});
        sound.bind('event-sounds', events, 'sensitive', Gio.SettingsBindFlags.GET);
        const rows = new Map();
        for (const event of SOUND_EVENTS) {
            const row = new Adw.SwitchRow({title: s.events[event]});
            const play = new Gtk.Button({
                icon_name: 'media-playback-start-symbolic', tooltip_text: s.play, valign: Gtk.Align.CENTER,
            });
            play.add_css_class('flat');
            play.connect('clicked', () => {
                // The sound as the person's theme plays it now.
                try {
                    Gio.Subprocess.new(['canberra-gtk-play', '-i', event], Gio.SubprocessFlags.NONE);
                } catch (e) {
                    logError(e, 'Vilna: cannot play the sound');
                }
            });
            row.add_prefix(play);
            row.connect('notify::active', () => {
                const off = new Set(settings.get_strv('disabled-sounds'));
                if (row.active)
                    off.delete(event);
                else
                    off.add(event);
                const next = SOUND_EVENTS.filter(e => off.has(e));
                if (next.join() !== settings.get_strv('disabled-sounds').join())
                    settings.set_strv('disabled-sounds', next);
            });
            rows.set(event, row);
            events.add(row);
        }
        const showEvents = () => {
            const off = new Set(settings.get_strv('disabled-sounds'));
            for (const [event, row] of rows)
                row.active = !off.has(event);
        };
        showEvents();
        const ids = [
            settings.connect('changed::sound-theme', showTheme),
            settings.connect('changed::disabled-sounds', showEvents),
        ];
        page.connect('destroy', () => ids.forEach(id => settings.disconnect(id)));
        page.add(events);
        return page;
    }
}

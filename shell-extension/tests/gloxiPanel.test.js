// SPDX-License-Identifier: GPL-3.0-or-later
import assert from 'node:assert/strict';
import {test} from 'node:test';

import {
    MAX_MESSAGES, PanelChat, checkTables, helloLanguage, isGloxiSource, owlFile, panelText, safeUri,
} from '../vilna@stdenis1980.github.io/lib/gloxiPanel.js';

const feed = (chat, ...events) => events.forEach(e => chat.apply(e));

test('an answer streams into one Gloxi line and the owl follows it', () => {
    const chat = new PanelChat();
    feed(chat, {event: 'busy', busy: true}, {event: 'user_message', text: 'привіт'},
        {event: 'start_answer', label: 'On this computer'});
    assert.equal(chat.state, 'thinking');
    feed(chat, {event: 'append_answer', piece: 'При'}, {event: 'append_answer', piece: 'віт'});
    assert.equal(chat.state, 'answering');
    feed(chat, {event: 'finish_answer'}, {event: 'busy', busy: false});
    assert.equal(chat.state, 'idle');
    assert.deepEqual(chat.lines.map(l => [l.kind, l.text]), [['user', 'привіт'], ['gloxi', 'Привіт']]);
});

test('an answer without words leaves no empty line', () => {
    const chat = new PanelChat();
    feed(chat, {event: 'start_answer', label: 'x'}, {event: 'finish_answer'});
    assert.equal(chat.lines.length, 0);
});

test('an error shows until the person writes again', () => {
    const chat = new PanelChat();
    feed(chat, {event: 'error', text: 'model gone'});
    assert.equal(chat.state, 'error');
    feed(chat, {event: 'user_message', text: 'ще раз'});
    assert.notEqual(chat.state, 'error');
});

test('history comes back, only what was said, and the panel keeps a bounded tail', () => {
    const chat = new PanelChat();
    const history = Array.from({length: MAX_MESSAGES + 50}, (_, i) => ({role: i % 2 ? 'assistant' : 'user', text: `m${i}`}));
    chat.loadHistory([{role: 'tool', text: 'secret'}, ...history]);
    assert.ok(chat.lines.length <= MAX_MESSAGES);
    assert.equal(chat.lines.at(-1).text, `m${MAX_MESSAGES + 49}`);
    assert.ok(!chat.lines.some(l => l.text === 'secret'));
    for (let i = 0; i < 10; i++)
        chat.apply({event: 'note', text: `n${i}`});
    assert.ok(chat.lines.length <= MAX_MESSAGES);
});

test('junk from the socket changes nothing and does not throw', () => {
    const chat = new PanelChat();
    for (const junk of [null, 5, 'x', [], {}, {event: 7}, {event: 'nothing'}, {event: 'append_answer'},
        {event: 'action', card: 'not a card'}, {event: 'user_message', text: {}}])
        chat.apply(junk);
    assert.ok(chat.lines.every(l => typeof l.text === 'string'));
    const card = chat.lines.find(l => l.kind === 'action');
    assert.equal(card?.status, 'error');
});

test('a card says what was done and whether Keros found something', () => {
    const chat = new PanelChat();
    chat.apply({event: 'action', card: {status: 'done', program: 'Files', operation: 'move', warnings: ['x']}});
    assert.deepEqual(chat.lines[0], {kind: 'action', text: 'Files: move', status: 'done', warned: true});
});

test('the owl picture follows the state and the style', () => {
    assert.notEqual(owlFile('thinking', false), owlFile('idle', false));
    assert.notEqual(owlFile('idle', true), owlFile('idle', false));
    assert.equal(owlFile('anything', false), owlFile('idle', false));
});

test('only https and mailto links open, as in the window', () => {
    assert.ok(safeUri('https://vilnaos.com/'));
    assert.ok(safeUri('mailto:hello@vilnaos.com'));
    for (const bad of ['http://x', 'file:///etc/passwd', 'javascript:alert(1)', 'https://x y', 5, null])
        assert.ok(!safeUri(bad), String(bad));
});

test('hello carries a real language, never C', () => {
    assert.equal(helloLanguage(['uk_UA.UTF-8', 'uk', 'C']), 'uk_UA.UTF-8');
    assert.equal(helloLanguage(['C']), null);
    assert.equal(helloLanguage(['uk; rm -rf /', 'pl']), 'pl');
});

test('every language has every word, and an unknown one gets English', () => {
    assert.deepEqual(checkTables(), []);
    assert.equal(panelText(['xx_XX', 'C']).send, panelText(['en']).send);
    assert.notEqual(panelText(['uk_UA.UTF-8']).send, panelText(['en']).send);
});

test('a Gloxi notification becomes one line in the panel; an empty one none', () => {
    const chat = new PanelChat();
    assert.ok(chat.notice('Нагадування', 'Зустріч о 15:00'));
    assert.ok(!chat.notice('', ''));
    assert.deepEqual(chat.lines, [{kind: 'notice', text: 'Нагадування: Зустріч о 15:00'}]);
});

test('only Gloxi\'s own notification source counts', () => {
    assert.ok(isGloxiSource('io.github.stdenis1980.Gloxi'));
    assert.ok(isGloxiSource('io.github.stdenis1980.Gloxi.desktop'));
    for (const other of ['io.github.stdenis1980.Gloxi.SandroDialog', 'org.gnome.Calendar', null, undefined, 5])
        assert.ok(!isGloxiSource(other), String(other));
});

const said = (chat, focused) => chat.takeNews(focused).map(n => [n.line.text, n.urgent]);

test('a screen reader hears a finished answer once, whole, when it was asked here', () => {
    const chat = new PanelChat();
    chat.asking();
    feed(chat, {event: 'user_message', text: 'привіт'}, {event: 'start_answer', label: 'x'},
        {event: 'append_answer', piece: 'При'});
    assert.deepEqual(said(chat, false), []);
    feed(chat, {event: 'append_answer', piece: 'віт'}, {event: 'finish_answer'});
    assert.deepEqual(said(chat, false), [['Привіт', false]]);
    assert.deepEqual(said(chat, false), []);
});

test('an answer to a question from the window is read only in the panel\'s focus', () => {
    const fromWindow = () => {
        const chat = new PanelChat();
        feed(chat, {event: 'user_message', text: 'q'}, {event: 'start_answer', label: 'x'},
            {event: 'append_answer', piece: 'a'}, {event: 'finish_answer'},
            {event: 'action', card: {status: 'done', program: 'Files', operation: 'move'}});
        return chat;
    };
    assert.deepEqual(said(fromWindow(), false), []);
    assert.equal(said(fromWindow(), true).length, 2);
});

test('errors and notifications are always read, errors at once', () => {
    const chat = new PanelChat();
    chat.notice('Нагадування', 'Зустріч');
    feed(chat, {event: 'error', text: 'model gone'});
    assert.deepEqual(said(chat, false), [['Нагадування: Зустріч', false], ['model gone', true]]);
});

test('a card Keros warned about or that failed interrupts; history is never read', () => {
    const chat = new PanelChat();
    chat.loadHistory([{role: 'assistant', text: 'old'}]);
    chat.apply({event: 'action', card: {status: 'done', program: 'Files', operation: 'move', warnings: ['x']}});
    chat.apply({event: 'action', card: {status: 'done', program: 'Files', operation: 'copy'}});
    assert.deepEqual(said(chat, true), [['Files: move', true], ['Files: copy', false]]);
});

test('a conversation shown again starts with Gloxi saying it is an AI (ADR 0033)', () => {
    const chat = new PanelChat();
    const notice = panelText(['uk_UA.UTF-8']).aiNotice;
    assert.match(notice, /ШІ/);
    chat.loadHistory([{role: 'user', text: 'привіт'}, {role: 'assistant', text: 'Так.'}], notice);
    assert.deepEqual(chat.lines.map(l => l.text), [notice, 'привіт', 'Так.']);
    chat.loadHistory([], notice);
    assert.deepEqual(chat.lines, []); // an empty panel says it in its welcome instead
});

test('the place an answer is thought is kept on its line, and only a known one', () => {
    const chat = new PanelChat();
    feed(chat, {event: 'user_message', text: 'q'}, {event: 'start_answer', label: 'Cloud: x, masked'},
        {event: 'answer_place', place: 'masked'}, {event: 'append_answer', piece: 'a'},
        {event: 'finish_answer'});
    assert.equal(chat.lines[1].place, 'masked');
    feed(chat, {event: 'start_answer', label: 'y'}, {event: 'answer_place', place: 'x; evil'},
        {event: 'append_answer', piece: 'b'}, {event: 'finish_answer'});
    assert.equal(chat.lines[2].place, undefined);
});

test('a weather card becomes a line of its own, a broken one is ignored', () => {
    const chat = new PanelChat();
    assert.equal(chat.apply({event: 'weather_card', card: {now: {temp: 'hot'}}}), false);
    assert.equal(chat.apply({event: 'weather_card', card: {
        place: 'Valencia', date: '2026-12-23', now: {temp: 16.4, code: 0},
        days: [{date: '2026-12-22', code: 0, high: 18, low: 9}, {date: '2026-12-23', code: 61, high: 17, low: 10},
            {date: 'soon'}],
    }}), true);
    const [line] = chat.lines;
    assert.equal(line.kind, 'weather');
    assert.deepEqual([line.card.now.temp, line.card.date, line.card.days.length], [16, '2026-12-23', 2]);
    assert.deepEqual(chat.takeNews(true), [], 'the answer\u2019s words are read, not the card');
});

test('the line about where an answer came from stays with it, also when shown again', () => {
    const chat = new PanelChat();
    feed(chat, {event: 'start_answer', label: 'x'}, {event: 'append_answer', piece: 'Так'},
        {event: 'answer_origin', text: 'model'}, {event: 'finish_answer'});
    assert.equal(chat.lines[0].origin, 'model');
    chat.loadHistory([{role: 'assistant', text: 'Так', origin: 'model'}]);
    assert.equal(chat.lines[0].origin, 'model');
});

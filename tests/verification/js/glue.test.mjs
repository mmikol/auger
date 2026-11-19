// The glue between the views and the server: which answers api.js asks for again, which words reach the user,
// and the Data view's last wording items (the Column tab of a "% of rows where" column, a type change that rounds).
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/glue.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { api, ApiError, isAbort } from '../../../app/static/js/api.js';
import { ErrorBox } from '../../../app/static/js/ui/feedback.js';
import { shareText } from '../../../app/static/js/views/data/panel-column.js';
import { roundingNotes } from '../../../app/static/js/views/data/step-form.js';

const answer = (body, status = 200) => ({ ok: status < 400, status, headers: { get: () => 'application/json' }, json: async () => body });
const refusal = (status, code, message, hint = null) => answer({ error: { code, message, hint } }, status);
const REPLACED = answer({ error: { code: 'cancelled' } }, 499);
const DAMAGED = refusal(503, 'damaged',
  'The working copy of this case on the disk was damaged, so Auger threw it away. Nothing is lost.',
  'Do that again: the tables are built again from your files, which takes a moment.');

/** Answer the calls in turn from a list (the last entry answers every later call); returns the calls made. */
function script(...answers) {
  const calls = [];
  api.setTransport(async (url, init) => {
    calls.push({ url, init });
    const next = answers[Math.min(calls.length, answers.length) - 1];
    return typeof next === 'function' ? next(url, init) : next;
  });
  return calls;
}

/** Every piece of text an element shows, in order (components inside it are not opened). */
function textOf(vnode) {
  if (vnode === null || vnode === undefined || typeof vnode === 'boolean') return [];
  if (typeof vnode === 'string' || typeof vnode === 'number') return String(vnode) ? [String(vnode)] : [];
  if (Array.isArray(vnode)) return vnode.flatMap(textOf);
  return typeof vnode.type === 'string' ? textOf(vnode.props.children) : [];
}

test.afterEach(() => api.setTransport(null));

// ---- a read another window replaced (the quiet 499) ---------------------------------------------------------

test('a lane read ended by another window is asked again and answered', async () => {
  const calls = script(REPLACED, answer({ slides: 5 }));
  assert.deepEqual(await api.get('/api/cases/c1/deck/view', { lane: 'explore' }), { slides: 5 });
  assert.equal(calls.length, 2);
  assert.equal(calls[1].init.headers['X-Lane'], 'explore');
});

test('a lane read that POSTs (the rows of the grid) is asked again with the same body', async () => {
  const calls = script(REPLACED, REPLACED, answer({ rows: [[1]] }));
  assert.deepEqual(await api.post('/api/cases/c1/nodes/n1/rows', { offset: 0 }, { lane: 'grid' }), { rows: [[1]] });
  assert.equal(calls.length, 3);
  assert.equal(calls[2].init.body, '{"offset":0}');
});

test('a read that keeps being replaced ends in plain words, not in a view that loads for ever', async () => {
  const calls = script(REPLACED);
  await assert.rejects(api.get('/api/cases/c1/deck/view', { lane: 'explore' }), (err) => {
    assert.ok(err instanceof ApiError && !isAbort(err));
    assert.equal(err.message, 'Another window read this EDA at the same time.');
    assert.equal(err.hint, 'Nothing changed. Try again.');
    return true;
  });
  assert.equal(calls.length, 3);
});

test('a read this window itself replaced stays dropped', async () => {
  let endFirst;
  const calls = script(() => new Promise((resolve) => { endFirst = resolve; }), answer({ n: 2 }));
  const first = api.get('/api/cases/c1/profile', { lane: 'profile' });
  const second = api.get('/api/cases/c1/profile', { lane: 'profile', query: { col: 'b' } });
  assert.deepEqual(await second, { n: 2 });
  endFirst(REPLACED);
  await assert.rejects(first, isAbort);
  assert.equal(calls.length, 2);
});

test('a newer read on another lane or in another case does not count as replacing it', async () => {
  let endFirst;
  const calls = script(() => new Promise((resolve) => { endFirst = resolve; }), answer({}), answer({}), answer({ n: 1 }));
  const first = api.get('/api/cases/c1/profile', { lane: 'profile' });
  await api.get('/api/cases/c1/rows', { lane: 'grid' });
  await api.get('/api/cases/c2/profile', { lane: 'profile' });
  endFirst(REPLACED);
  assert.deepEqual(await first, { n: 1 });
  assert.equal(calls.length, 4);
});

test('a read the caller stopped, or one without a lane, is not asked again', async () => {
  const stopped = new AbortController();
  stopped.abort();
  const calls = script(REPLACED);
  await assert.rejects(api.get('/api/cases/c1/profile', { lane: 'profile', signal: stopped.signal }), isAbort);
  await assert.rejects(api.get('/api/cases/c1/state'), isAbort);
  assert.equal(calls.length, 2);
});

test('a read stopped by the caller during the pause is not sent again', async () => {
  const ctrl = new AbortController();
  const calls = script(REPLACED, answer({}));
  const read = api.get('/api/cases/c1/profile', { lane: 'profile', signal: ctrl.signal });
  await new Promise((resolve) => { setTimeout(resolve, 20); });
  ctrl.abort();
  await assert.rejects(read, isAbort);
  assert.equal(calls.length, 1);
});

// ---- the answers that carry the server's own words ----------------------------------------------------------

test('a read told the working copy was damaged is asked again once, and then works', async () => {
  const calls = script(DAMAGED, answer({ rev: 7 }));
  assert.deepEqual(await api.get('/api/cases/c1/state'), { rev: 7 });
  assert.equal(calls.length, 2);
  const lane = script(DAMAGED, answer({ rows: [] }));
  assert.deepEqual(await api.post('/api/cases/c1/nodes/n1/rows', {}, { lane: 'grid' }), { rows: [] });
  assert.equal(lane.length, 2);
});

test('damaged twice in a row reaches the user in the server words', async () => {
  const calls = script(DAMAGED);
  await assert.rejects(api.get('/api/cases/c1/state'), (err) => err.status === 503 && err.code === 'damaged'
    && /was damaged, so Auger threw it away\. Nothing is lost\./.test(err.message) && /^Do that again/.test(err.hint));
  assert.equal(calls.length, 2);
});

test('a change told the working copy was damaged is not sent twice', async () => {
  const calls = script(DAMAGED);
  await assert.rejects(api.post('/api/cases/c1/steps', { op: 'filter' }), (err) => err.code === 'damaged' && /Nothing is lost/.test(err.message));
  assert.equal(calls.length, 1);
});

test('a full disk and a case held by another running Auger keep the server words', async () => {
  script(refusal(507, 'disk', 'The disk is full, so that could not be saved.', 'Free some space. Nothing saved before is lost.'));
  await assert.rejects(api.put('/api/cases/c1/docs/notes', {}), (err) => err.status === 507 && err.code === 'disk'
    && err.message === 'The disk is full, so that could not be saved.' && err.hint === 'Free some space. Nothing saved before is lost.');
  script(refusal(409, 'bad_request', 'This case is open in another running Auger.', 'Close the other one, then try again.'));
  await assert.rejects(api.get('/api/cases/c1/state'), (err) => err.status === 409
    && err.message === 'This case is open in another running Auger.' && err.hint === 'Close the other one, then try again.');
});

// ---- ErrorBox ---------------------------------------------------------------------------------------------

test('ErrorBox: a title of the view does not hide what the server said', () => {
  const error = new ApiError({ message: 'This case is open in another running Auger.', hint: 'Close the other one, then try again.', code: 'bad_request', status: 409 });
  const shown = textOf(ErrorBox({ error, title: 'This case could not be opened.', safe: 'Nothing was changed.' }));
  assert.deepEqual(shown, ['This case could not be opened.', 'This case is open in another running Auger.', 'Nothing was changed.', 'Close the other one, then try again.']);
});

test('ErrorBox: without a title the server words are the title, said once', () => {
  const error = new ApiError({ message: 'The disk is full, so that could not be saved.', hint: 'Free some space.', code: 'disk', status: 507 });
  const shown = textOf(ErrorBox({ error }));
  assert.deepEqual(shown.slice(0, 2), ['The disk is full, so that could not be saved.', 'Free some space.']);
  assert.equal(shown.filter((text) => text === error.message).length, 1);
});

test('ErrorBox: a refusal has no "Code" under Details; a fault of the app keeps its code and reference', () => {
  const refused = new ApiError({ message: 'There is no column called wieght.', code: 'bad_request', status: 400 });
  assert.deepEqual(textOf(ErrorBox({ error: refused })), ['There is no column called wieght.']);
  const held = new ApiError({ message: 'This case is open in another running Auger.', code: 'bad_request', status: 409 });
  assert.ok(!textOf(ErrorBox({ error: held })).join(' ').includes('Code'));
  const fault = new ApiError({ message: 'Something went wrong on our side. Your work is safe.', code: 'internal', status: 500, ref: 'ab12' });
  assert.deepEqual(textOf(ErrorBox({ error: fault })).slice(1), ['Details', 'Code: internal (500)\nReference: ab12']);
});

// ---- the Data view's wording --------------------------------------------------------------------------------

test('the Column tab reads a "% of rows where" value as the rows do', () => {
  assert.equal(shareText(0.0592), '5.9%');
  assert.equal(shareText('0.25'), '25.0%');
  assert.equal(shareText(1), '100.0%');
});

test('a type change from Decimal to Whole number says the values are rounded', () => {
  const before = [{ name: 'weight', family: 'decimal' }, { name: 'units', family: 'int' }, { name: 'code', family: 'text' }];
  const after = [{ name: 'weight', family: 'int' }, { name: 'units', family: 'int' }, { name: 'code', family: 'int' }];
  assert.deepEqual(roundingNotes(before, after), ['weight: rounded to whole numbers']);
  assert.deepEqual(roundingNotes(before, before), []);
  assert.deepEqual(roundingNotes(before, undefined), []);
});

// ---- the shell's small parts: the address, the palette, the keys -------------------------------------------

test('two places: the list of cases and the workspace of a case, on a table or not', async () => {
  const { parseRoute, routeHash } = await import('../../../app/static/js/store.js');
  assert.deepEqual(parseRoute('#/'), { hash: '#/', view: 'home', caseId: null, node: null });
  assert.deepEqual(parseRoute(''), { hash: '#/', view: 'home', caseId: null, node: null });
  assert.deepEqual(parseRoute('#/c/c1'), { hash: '#/c/c1', view: 'data', caseId: 'c1', node: null });
  assert.deepEqual(parseRoute('#/c/c1/t/n4'), { hash: '#/c/c1/t/n4', view: 'data', caseId: 'c1', node: 'n4' });
  assert.equal(routeHash({ view: 'data', caseId: 'c 1', node: 'n4' }), '#/c/c%201/t/n4');
  assert.equal(parseRoute('#/c/c%201/t/n4').caseId, 'c 1');
  assert.equal(routeHash({ view: 'data', caseId: null, node: 'n4' }), '#/');
  assert.equal(parseRoute('#/nowhere/at/all').hash, '#/');
});

test('the addresses of earlier versions open the workspace', async () => {
  const { parseRoute } = await import('../../../app/static/js/store.js');
  assert.equal(parseRoute('#/c/c1/data').hash, '#/c/c1');
  assert.equal(parseRoute('#/c/c1/data/n4').hash, '#/c/c1/t/n4');
  for (const old of ['explore', 'explore?s=abc', 'charts', 'charts?table=n1&x=carrier', 'deck', 'deck/sl2', 'present/3']) {
    assert.deepEqual(parseRoute(`#/c/c1/${old}`), { hash: '#/c/c1', view: 'data', caseId: 'c1', node: null }, old);
  }
});

test('the palette: plain words and the words of other tools find an action; at most 8 rows, grouped', async () => {
  const { expandQuery, fuzzyScore, rankActions } = await import('../../../app/static/js/palette.js');
  assert.equal(fuzzyScore('join', 'Join'), 100);
  assert.ok(fuzzyScore('jo', 'Join') > fuzzyScore('oi', 'Join') && fuzzyScore('oi', 'Join') > 0);
  assert.equal(fuzzyScore('xyz', 'Join'), 0);
  assert.deepEqual(expandQuery('vlookup'), ['vlookup', 'join']);
  assert.deepEqual(expandQuery('melt'), ['melt', 'unpivot']);
  const actions = [
    { id: 'join', group: 'do', title: 'Join' },
    { id: 'sort', group: 'do', title: 'Sort', selection: true },
    { id: 'cases', group: 'goto', title: 'Cases', synonyms: ['home'] },
    ...Array.from({ length: 12 }, (_, i) => ({ id: `t${i}`, group: 'goto', title: `table ${i}` })),
  ];
  assert.deepEqual(rankActions('vlook', actions).map((row) => row.action.id), ['join']);
  assert.deepEqual(rankActions('home', actions).map((row) => row.action.id), ['cases']);
  const idle = rankActions('', actions, ['join']);
  assert.equal(idle.length, 8);
  assert.deepEqual(idle.slice(0, 3).map((row) => [row.group, row.action.id]), [['do', 'sort'], ['goto', 'cases'], ['goto', 't0']]);
  assert.deepEqual(idle.filter((row) => row.group === 'recent').map((row) => row.action.id), ['join']);
  assert.ok(rankActions('table', actions).length === 8);
});

test('keys are printed for the platform and listed once for the ? sheet', async () => {
  const { formatKeys, keysToAria, listShortcuts, register } = await import('../../../app/static/js/shortcuts.js');
  assert.equal(formatKeys('shift+mod+z', true), '⇧⌘Z');
  assert.equal(formatKeys('shift+mod+z', false), 'Ctrl+Shift+Z');
  assert.equal(keysToAria('mod+k', false), 'Control+K');
  const offs = [register('mod+z', () => {}, { label: 'Undo' }), register('mod+z', () => {}, { label: 'Undo' }), register('mod+s', () => {})];
  assert.deepEqual(listShortcuts().filter((item) => item.label === 'Undo'), [{ keys: 'mod+z', label: 'Undo', group: 'Everywhere' }]);
  offs.forEach((off) => off());
  assert.deepEqual(listShortcuts(), []);
});

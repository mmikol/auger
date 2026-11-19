// The filters of the table preview, the pure part (app/static/js/views/data/chip-logic.js): a pick in the data is a
// chip that narrows only the bottom table; "Save as step" turns the chips into ONE Filter step that keeps exactly the
// rows the chips showed. Made-up tables of other domains and languages; every expected value is written out by hand,
// and the rows a Filter keeps are worked out by a small evaluator of SPEC 2.1 written here, not taken from the page.
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/data-chips.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  activeColumns, chipState, chipTitle, chipWords, chipsOfPick, columnChip, composeFilter, conditionOf, filledGroups, makeChip,
  mergeBands, negate, plainSay, stepParams, withChip, withChips, without,
} from '../../../app/static/js/views/data/chip-logic.js';

// A harvest log in Portuguese: text, numbers, dates, yes / no, blanks.
const COLUMNS = [
  { name: 'fazenda', family: 'text' }, { name: 'quilos', family: 'decimal' }, { name: 'colheita', family: 'date' },
  { name: 'orgânico', family: 'bool' }, { name: 'lote', family: 'int' },
];
const ROWS = [
  { fazenda: 'Boa Vista', quilos: 12.5, colheita: '2026-03-02', orgânico: true, lote: 1 },
  { fazenda: 'Santa Luzia', quilos: 40, colheita: '2026-03-15', orgânico: false, lote: 2 },
  { fazenda: 'Boa Vista', quilos: 7, colheita: '2026-04-01', orgânico: null, lote: 3 },
  { fazenda: null, quilos: null, colheita: null, orgânico: true, lote: 4 },
  { fazenda: 'São João, Norte', quilos: 19.99, colheita: '2026-02-28', orgânico: false, lote: 5 },
  { fazenda: '  ', quilos: 20, colheita: '2026-03-31', orgânico: true, lote: 6 },
];

// ---- an evaluator of SPEC 2.1, written for this test (blank text is null; every condition is true or false) ----
const blank = (v) => v === null || v === undefined || (typeof v === 'string' && !v.trim());
function holds(f, row) {
  if (f === null) return true;
  if (f.all) return f.all.every((p) => holds(p, row));
  if (f.any) return f.any.some((p) => holds(p, row));
  if ('not' in f) return !holds(f.not, row);
  const v = row[f.col];
  switch (f.op) {
    case 'is_blank': return blank(v);
    case 'not_blank': return !blank(v);
    case '=': return blank(f.value) ? blank(v) : !blank(v) && v === f.value;
    case '!=': return !(blank(f.value) ? blank(v) : !blank(v) && v === f.value);
    case 'in': return f.value.some((x) => (blank(x) ? blank(v) : !blank(v) && v === x));
    case 'not_in': return !f.value.some((x) => (blank(x) ? blank(v) : !blank(v) && v === x));
    case '>=': return !blank(v) && v >= f.value;
    case '<': return !blank(v) && v < f.value;
    case '<=': return !blank(v) && v <= f.value;
    case '>': return !blank(v) && v > f.value;
    case 'between': return !blank(v) && (blank(f.value[0]) || v >= f.value[0]) && (blank(f.value[1]) || v <= f.value[1]);
    case 'contains': return !blank(v) && String(v).toLowerCase().includes(String(f.value).toLowerCase());
    case 'not_contains': return !(!blank(v) && String(v).toLowerCase().includes(String(f.value).toLowerCase()));
    default: throw new Error(`no ${f.op} here`);
  }
}
const lotes = (filter, mode = 'keep') => ROWS.filter((row) => (mode === 'remove' ? !holds(filter, row) : holds(filter, row))).map((row) => row.lote);

const inFarm = { col: 'fazenda', op: 'in', value: ['Boa Vista', null] };
const band = { all: [{ col: 'quilos', op: '>=', value: 10 }, { col: 'quilos', op: '<', value: 20 }] };
const march = { all: [{ col: 'colheita', op: '>=', value: '2026-03-01' }, { col: 'colheita', op: '<', value: '2026-04-01' }] };

test('a chip: the columns it reads and their kinds where it was made', () => {
  const chip = makeChip('c1', band, 'keep', COLUMNS);
  assert.deepEqual(chip, { id: 'c1', where: band, mode: 'keep', cols: ['quilos'], groups: { quilos: 'number' } });
  // made where the columns were not known (a view's pick): the kinds are filled in later
  const later = makeChip('c2', inFarm, 'remove');
  assert.deepEqual(later.groups, {});
  assert.deepEqual(filledGroups(later, COLUMNS).groups, { fazenda: 'text' });
  assert.equal(filledGroups(chip, COLUMNS), null);
  // SQL: the columns cannot be told
  assert.equal(makeChip('c3', { sql: 'quilos > 1' }, 'keep').cols, null);
  assert.equal(makeChip('c4', null, 'keep'), null);
});

test('Remove is the other rows, exactly, with the formal operator where there is one', () => {
  assert.deepEqual(negate(inFarm), { col: 'fazenda', op: 'not_in', value: ['Boa Vista', null] });
  assert.deepEqual(negate({ col: 'lote', op: '=', value: 3 }), { col: 'lote', op: '!=', value: 3 });
  assert.deepEqual(negate({ col: 'quilos', op: 'is_blank' }), { col: 'quilos', op: 'not_blank' });
  assert.deepEqual(negate({ col: 'fazenda', op: 'contains', value: 'vista' }), { col: 'fazenda', op: 'not_contains', value: 'vista' });
  assert.deepEqual(negate(band), { not: band });
  assert.deepEqual(negate({ not: band }), band);
  // every negation keeps exactly the rows the condition does not
  for (const where of [inFarm, band, march, { col: 'quilos', op: 'is_blank' }, { col: 'fazenda', op: 'contains', value: 'VISTA' }, { col: 'lote', op: '=', value: 3 }]) {
    assert.deepEqual(lotes(negate(where)), lotes(where, 'remove'), JSON.stringify(where));
  }
  assert.deepEqual(lotes(inFarm), [1, 3, 4, 6]);   // Boa Vista, and the two blanks (null and spaces)
  assert.deepEqual(lotes(negate(inFarm)), [2, 5]);
  assert.deepEqual(lotes(band), [1, 5]);            // 12.5 and 19.99; 20 is the next band; null is not in it
  assert.deepEqual(lotes(negate(band)), [2, 3, 4, 6]);
});

test('picked cells: Keep is one chip per column, Remove stays one chip', () => {
  const cells = { all: [{ col: 'fazenda', op: 'in', value: ['Boa Vista'] }, { col: 'lote', op: 'in', value: [1, 3] }] };
  const kept = chipsOfPick('p', cells, 'keep', COLUMNS);
  assert.deepEqual(kept.map((chip) => [chip.id, chip.cols, chip.mode]), [['p.1', ['fazenda'], 'keep'], ['p.2', ['lote'], 'keep']]);
  const removed = chipsOfPick('q', cells, 'remove', COLUMNS);
  assert.deepEqual(removed.map((chip) => [chip.id, chip.cols, chip.mode]), [['q', ['fazenda', 'lote'], 'remove']]);
  // a range of one column is one chip
  assert.equal(chipsOfPick('r', band, 'keep', COLUMNS).length, 1);
  // the rows: the two Keep chips together are the pick; the Remove chip is NOT (a AND b), not NOT a AND NOT b
  assert.deepEqual(lotes(composeFilter(kept, COLUMNS)), [1, 3]);
  assert.deepEqual(lotes(composeFilter(removed, COLUMNS)), [2, 4, 5, 6]);
});

test('a chip applies where its columns are there with the same kind; elsewhere it is greyed and left out', () => {
  const chip = makeChip('c', band, 'keep', COLUMNS);
  assert.deepEqual(chipState(chip, COLUMNS), { active: true, missing: [], changed: [], pending: false });
  const dropped = COLUMNS.filter((column) => column.name !== 'quilos');
  assert.deepEqual(chipState(chip, dropped), { active: false, missing: ['quilos'], changed: [], pending: false });
  const asText = COLUMNS.map((column) => (column.name === 'quilos' ? { ...column, family: 'text' } : column));
  assert.deepEqual(chipState(chip, asText), { active: false, missing: [], changed: ['quilos'], pending: false });
  // an int column cast to decimal is still a number: the chip applies
  const wider = makeChip('d', { col: 'lote', op: 'in', value: [1] }, 'keep', COLUMNS);
  assert.ok(chipState(wider, COLUMNS.map((column) => (column.name === 'lote' ? { ...column, family: 'decimal' } : column))).active);
  assert.equal(chipState(chip, undefined).pending, true);
  // only the chips that apply are sent
  const other = makeChip('e', inFarm, 'keep', COLUMNS);
  assert.deepEqual(composeFilter([chip, other], dropped), inFarm);
  assert.equal(composeFilter([chip], dropped), null);
  assert.deepEqual(activeColumns([chip, other], dropped), ['fazenda']);
});

test('the chips together: an AND of what each keeps, nested ANDs flattened', () => {
  const chips = [makeChip('a', inFarm, 'keep', COLUMNS), makeChip('b', band, 'keep', COLUMNS), makeChip('c', { col: 'orgânico', op: 'in', value: [true] }, 'remove', COLUMNS)];
  const filter = composeFilter(chips, COLUMNS);
  assert.deepEqual(filter, { all: [inFarm, band.all[0], band.all[1], { col: 'orgânico', op: 'not_in', value: [true] }] });
  // Boa Vista or blank (1, 3, 4, 6), 10 <= quilos < 20 (1, 5), not organic (2, 3, 5): none is all three
  assert.deepEqual(lotes(filter), []);
  assert.deepEqual(lotes(composeFilter(chips.slice(0, 2), COLUMNS)), [1]);
  assert.equal(composeFilter([], COLUMNS), null);
});

test('Save as step: one Filter with exactly the rows the chips showed', () => {
  const keep = [makeChip('a', inFarm, 'keep', COLUMNS), makeChip('b', march, 'keep', COLUMNS)];
  assert.deepEqual(stepParams(keep), { where: { all: [inFarm, march.all[0], march.all[1]] }, mode: 'keep' });
  assert.deepEqual(stepParams(keep.slice(0, 1)), { where: inFarm, mode: 'keep' });
  // every chip a Remove: the step removes any of them (NOT a AND NOT b = NOT (a OR b))
  const removes = [makeChip('c', inFarm, 'remove', COLUMNS), makeChip('d', band, 'remove', COLUMNS)];
  assert.deepEqual(stepParams(removes), { where: { any: [inFarm, band] }, mode: 'remove' });
  assert.deepEqual(stepParams(removes.slice(1)), { where: band, mode: 'remove' });
  // mixed: Keep and Remove in one AND, a Remove of a range as NOT
  const mixed = [keep[1], removes[1], makeChip('e', { col: 'fazenda', op: 'in', value: ['Santa Luzia'] }, 'remove', COLUMNS)];
  assert.deepEqual(stepParams(mixed), {
    where: { all: [march.all[0], march.all[1], { not: band }, { col: 'fazenda', op: 'not_in', value: ['Santa Luzia'] }] }, mode: 'keep',
  });
  assert.equal(stepParams([]), null);
  // the rows the step keeps are the rows the chips showed, for every set of these chips
  const pool = [...keep, ...removes, mixed[2], makeChip('f', { col: 'quilos', op: 'is_blank' }, 'remove', COLUMNS)];
  for (let mask = 1; mask < 1 << pool.length; mask += 1) {
    const chips = pool.filter((_, i) => mask & (1 << i));
    const step = stepParams(chips);
    assert.deepEqual(lotes(step.where, step.mode), lotes(composeFilter(chips, COLUMNS)), chips.map((chip) => chip.id).join(' '));
  }
});

test('words: the column once, the formal operator, the values; Remove says the other rows', () => {
  assert.deepEqual(chipWords(makeChip('a', inFarm, 'keep')), { col: 'fazenda', text: 'In (Boa Vista, Null)' });
  assert.deepEqual(chipWords(makeChip('a', inFarm, 'remove')), { col: 'fazenda', text: 'Not in (Boa Vista, Null)' });
  assert.deepEqual(chipWords(makeChip('b', band, 'keep')), { col: 'quilos', text: '≥ 10 AND < 20' });
  assert.deepEqual(chipWords(makeChip('b', band, 'remove')), { col: 'quilos', text: 'NOT (≥ 10 AND < 20)' });
  assert.deepEqual(chipWords(makeChip('c', { col: 'quilos', op: 'between', value: [5, 15] }, 'keep')), { col: 'quilos', text: 'Between 5 AND 15' });
  assert.deepEqual(chipWords(makeChip('c', { col: 'quilos', op: 'between', value: [5, null] }, 'keep')).text, '≥ 5');
  assert.deepEqual(chipWords(makeChip('c', { col: 'quilos', op: 'between', value: [null, 15] }, 'keep')).text, '≤ 15');
  assert.deepEqual(chipWords(makeChip('d', { col: 'quilos', op: 'is_blank' }, 'keep')).text, 'Is null');
  assert.deepEqual(chipWords(makeChip('d', { col: 'quilos', op: 'is_blank' }, 'remove')).text, 'Is not null');
  // two bars apart and the blank cells
  const bars = { any: [band, { all: [{ col: 'quilos', op: '>=', value: 30 }, { col: 'quilos', op: '<', value: 40 }] }, { col: 'quilos', op: 'is_blank' }] };
  assert.equal(chipWords(makeChip('e', bars, 'keep')).text, '(≥ 10 AND < 20) OR (≥ 30 AND < 40) OR Is null');
  // several columns (a cell of a pivot table): each condition names its column; a date bar names its grain
  const cell = { all: [{ col: 'fazenda', op: '=', value: 'Boa Vista' }, { col: 'colheita', grain: 'month', op: '=', value: '2026-03-01' }] };
  assert.deepEqual(chipWords(makeChip('f', cell, 'keep')), { col: null, text: 'fazenda = Boa Vista AND colheita (Month) = 2026-03-01' });
  // long lists: three values and the count of the rest; the tooltip holds every value
  const many = makeChip('g', { col: 'lote', op: 'in', value: [1, 2, 3, 4, 5, 6] }, 'keep');
  assert.equal(chipWords(many).text, 'In (1, 2, 3 +3)');
  assert.equal(chipTitle(many), 'lote In (1, 2, 3, 4, 5, 6)');
  // a value with a comma or a quote is quoted the way SQL writes text, so the list reads one way
  assert.equal(chipWords(makeChip('h', { col: 'fazenda', op: 'in', value: ['São João, Norte', 'O "Velho"', "D'Ajuda"] }, 'keep')).text,
    `In ('São João, Norte', 'O "Velho"', 'D''Ajuda')`);
  assert.equal(chipWords(makeChip('h', { col: 'fazenda', op: 'in', value: ['Boa Vista', ' Lagoa'] }, 'keep')).text, "In (Boa Vista, ' Lagoa')");
  assert.equal(plainSay(''), 'Null');
  assert.equal(plainSay(true), 'true');
  // a printer of the page's own (the locale's numbers)
  const say = (value) => (typeof value === 'number' ? value.toLocaleString('de-DE') : plainSay(value));
  assert.equal(chipWords(makeChip('i', { col: 'quilos', op: '>=', value: 12.5 }, 'keep'), say).text, '≥ 12,5');
});

test('lists of chips: an equal chip is not added twice; the column filter edits the last chip of its column', () => {
  const a = makeChip('a', inFarm, 'keep', COLUMNS);
  const b = makeChip('b', band, 'keep', COLUMNS);
  const again = makeChip('z', { col: 'fazenda', op: 'in', value: ['Boa Vista', null] }, 'keep', COLUMNS);
  assert.deepEqual(withChip([a], again).map((chip) => chip.id), ['a']);
  assert.deepEqual(withChip([a], makeChip('y', inFarm, 'remove')).map((chip) => chip.id), ['a', 'y']);
  assert.deepEqual(withChips([], [a, b, again]).map((chip) => chip.id), ['a', 'b']);
  assert.deepEqual(without([a, b], ['a']).map((chip) => chip.id), ['b']);
  // the popover of quilos starts from the band; of fazenda from the In list; a chip of two columns is not one column's
  assert.deepEqual(columnChip([a, b], 'quilos', 'decimal'), { chip: b, model: { how: 'range', ranges: [{ lo: 10, hi: 20, hiOpen: true }], nulls: null } });
  assert.deepEqual(columnChip([a, b], 'fazenda', 'text').model, { how: 'values', op: 'in', values: ['Boa Vista', null] });
  const cell = makeChip('c', { all: [{ col: 'fazenda', op: '=', value: 'Boa Vista' }, { col: 'lote', op: '=', value: 1 }] }, 'keep');
  assert.equal(columnChip([cell], 'fazenda', 'text'), null);
  assert.equal(columnChip([a, b], 'lote', 'int'), null);
  assert.deepEqual(conditionOf(a), inFarm);
});

test('neighbouring bars of one column are one band in the chip and the step: the same rows, fewer words', () => {
  const bar = (lo, hi, op = '<') => ({ all: [{ col: 'quilos', op: '>=', value: lo }, { col: 'quilos', op, value: hi }] });
  // bars [5, 10), [10, 15), [15, 20) and, apart, [30, 40]: two bands
  const picked = { any: [bar(10, 15), bar(5, 10), bar(15, 20), bar(30, 40, '<=')] };
  assert.deepEqual(mergeBands(picked), { any: [bar(5, 20), bar(30, 40, '<=')] });
  assert.deepEqual(lotes(mergeBands(picked)), lotes(picked));
  assert.deepEqual(lotes(picked), [1, 2, 3, 5]);   // 12.5, 40 (the top of [30, 40]), 7, 19.99; not 20 nor the blank
  // the last bar holds its top (<=): it joins the bar before it
  assert.deepEqual(mergeBands({ any: [bar(10, 20), bar(20, 40, '<=')] }), bar(10, 40, '<='));
  assert.deepEqual(chipWords(makeChip('m', { any: [bar(10, 20), bar(20, 40, '<=')] }, 'keep')).text, '≥ 10 AND ≤ 40');
  // weeks of dates as text keys
  const week = (lo, hi) => ({ all: [{ col: 'colheita', op: '>=', value: lo }, { col: 'colheita', op: '<', value: hi }] });
  assert.deepEqual(mergeBands({ any: [week('2026-03-02', '2026-03-09'), week('2026-03-09', '2026-03-16')] }), week('2026-03-02', '2026-03-16'));
  // bars that do not touch, other columns, other shapes: as they were
  const apart = { any: [bar(0, 5), bar(10, 15)] };
  assert.equal(mergeBands(apart), apart);
  const two = { any: [bar(0, 5), week('2026-01-01', '2026-02-01')] };
  assert.equal(mergeBands(two), two);
  assert.equal(mergeBands(inFarm), inFarm);
  const dated = { any: [{ col: 'colheita', grain: 'month', op: '=', value: '2026-03-01' }, { col: 'colheita', grain: 'month', op: '=', value: '2026-04-01' }] };
  assert.equal(mergeBands(dated), dated);
});

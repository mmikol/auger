// The page's locale and input (locale.js, views/data/locale-forms.js and the rules that use them): numbers typed
// the way a locale writes them, lists with quotes, Intl month names, CSV for a spreadsheet of that locale, Cast type
// defaults from the table's own inference, placeholders from the user's own columns. Seven locales and a few more;
// every expected value is written out by hand (the marks of each locale as its people write them).
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  csvSeparator, currencyText, dayNames, fileName, formatIsoDate, joinList, listSeparator, marks, monthNames, pageLocale, printNumber,
  readList, readNumber, readNumbers, setLocale, splitList, toCsvText,
} from '../../../app/static/js/locale.js';
import {
  castHints, castSpec, cellEdit, columnCurrency, dateSent, dateValue, formulaHint, localeDayFirst,
} from '../../../app/static/js/views/data/locale-forms.js';
import { fromBuilder, numberNote, readSet, writeSet } from '../../../app/static/js/views/data/panel-logic.js';
import { parseList, readResult, writeResult } from '../../../app/static/js/views/data/form-logic.js';
import { readArgs, readValue, valueShown } from '../../../app/static/js/views/data/tools-logic.js';
import { parseEdges } from '../../../app/static/js/views/data/sheets.js';
import { cutNote, toCsv, toTsv } from '../../../app/static/js/views/data/board-logic.js';
import { displayText, isLabelNumber } from '../../../app/static/js/grid.js';
import { formatCount, formatDate, formatMoney, formatNumber, formatPercent } from '../../../app/static/js/format.js';
import { formatters, labeler } from '../../../app/static/js/charts/render.js';
import { exact } from '../../../app/static/js/charts/plain.js';
import { toTsv as chartTsv } from '../../../app/static/js/views/chart/state.js';

const LOCALES = ['en-US', 'de-DE', 'fr-FR', 'en-IN', 'pt-BR', 'sv-SE', 'ja-JP'];
const NNBSP = ' ';
const NBSP = ' ';
const value = (text, locale) => readNumber(text, locale).value;
const error = (text, locale) => readNumber(text, locale).error;
/** Run `body` with the page's locale pinned, as a browser with that language would have it. */
function inLocale(locale, body) {
  setLocale(locale);
  try { return body(); } finally { setLocale(null); }
}

test('each locale has its own decimal and group marks, read from Intl', () => {
  const want = {
    'en-US': ['.', ','], 'de-DE': [',', '.'], 'fr-FR': [',', NNBSP], 'en-IN': ['.', ','], 'pt-BR': [',', '.'], 'sv-SE': [',', NBSP], 'ja-JP': ['.', ','],
  };
  for (const locale of LOCALES) assert.deepEqual([marks(locale).decimal, marks(locale).group], want[locale], locale);
  assert.equal(marks('sv-SE').minus, '−');
  assert.equal(listSeparator('en-US'), ', ');
  assert.equal(listSeparator('de-DE'), '; ');
  assert.deepEqual(LOCALES.map((locale) => csvSeparator(locale)), [',', ';', ';', ',', ';', ';', ',']);
});

test('the page follows the browser language unless a locale is pinned', () => {
  assert.equal(inLocale('de-DE', () => pageLocale()), 'de-DE');
  setLocale('not a locale at all');
  assert.notEqual(pageLocale(), 'not a locale at all');
  setLocale(null);
});

test('"2,5" is 2.5 in every locale, never 25; "2.5" too', () => {
  for (const locale of LOCALES) {
    assert.equal(value('2,5', locale), 2.5, locale);
    assert.equal(value('2.5', locale), 2.5, locale);
    assert.equal(value('-0,75', locale), -0.75, locale);
    assert.equal(value('0,123', locale), 0.123, locale);   // a lone 0 is never a group of thousands
    assert.equal(value('1234,567', locale), 1234.567, locale);   // four digits before the mark: no group
    assert.equal(value('1,2345', locale), 1.2345, locale);   // four after it: no group either
  }
});

test('both marks in one number can be read one way only, in any locale', () => {
  for (const locale of LOCALES) {
    assert.equal(value('1.234,5', locale), 1234.5, locale);
    assert.equal(value('1,234.5', locale), 1234.5, locale);
    assert.equal(value('1.234.567,89', locale), 1234567.89, locale);
    assert.equal(value('1,234,567', locale), 1234567, locale);   // two commas are groups
    assert.equal(value('1.234.567', locale), 1234567, locale);
    assert.equal(error('1,234.5.6', locale), 'Not a number', locale);
  }
});

test('a group of three after one mark follows the locale; a locale with neither mark refuses with both readings', () => {
  assert.equal(value('1,234', 'en-US'), 1234);
  assert.equal(value('1.234', 'en-US'), 1.234);
  assert.equal(value('1,234', 'de-DE'), 1.234);
  assert.equal(value('1.234', 'de-DE'), 1234);
  assert.equal(value('1.234', 'pt-BR'), 1234);
  assert.equal(value('1,234', 'ja-JP'), 1234);
  assert.equal(value('1,234', 'en-IN'), 1234);
  assert.equal(value('1,234', 'fr-FR'), 1.234);   // "," is the decimal mark there
  assert.equal(value('1,234', 'sv-SE'), 1.234);
  // a "." is neither mark in fr-FR and sv-SE (they group with spaces): refused, never guessed
  assert.deepEqual(readNumber('1.234', 'fr-FR'), { error: 'Ambiguous: 1234 or 1,234', ambiguous: [1234, 1.234] });
  assert.equal(error('1.234', 'sv-SE'), 'Ambiguous: 1234 or 1,234');
  assert.equal(error('1,234', 'de-CH'), 'Ambiguous: 1234 or 1.234');   // Swiss: "'" groups, "." is the decimal mark
  assert.equal(value('1.5', 'fr-FR'), 1.5);   // one or two digits after the mark: a decimal anywhere
});

test('spaces, apostrophes, Indian groups, signs, digits of other scripts', () => {
  assert.equal(value(`1${NNBSP}234,5`, 'fr-FR'), 1234.5);
  assert.equal(value(`−1${NBSP}234,5`, 'sv-SE'), -1234.5);
  assert.equal(value('1 234 567', 'en-US'), 1234567);
  assert.equal(value('12 345.5', 'de-DE'), 12345.5);   // spaces group, so the "." is the decimal mark
  assert.equal(value("1'234.5", 'de-CH'), 1234.5);
  assert.equal(value('1’234', 'en-US'), 1234);
  assert.equal(value('1,23,456.50', 'en-IN'), 123456.5);
  assert.equal(value('12,34,567', 'en-IN'), 1234567);
  assert.equal(value('+7', 'en-US'), 7);
  assert.equal(value('２，５', 'ja-JP'), 2.5);   // full-width digits and comma, as an IME types them
  assert.equal(value('１２３', 'ja-JP'), 123);
  assert.equal(value('٢٫٥', 'ar-EG'), 2.5);   // Arabic-Indic digits and decimal mark
  assert.equal(value('१२३', 'hi-IN'), 123);   // Devanagari digits
  assert.equal(value('1e3', 'en-US'), 1000);
  assert.equal(value('2,5e-2', 'de-DE'), 0.025);
  assert.equal(value('5.', 'de-DE'), 5);
  assert.equal(value(',5', 'de-DE'), 0.5);
  assert.deepEqual(readNumber('  ', 'en-US'), { value: null });
  for (const bad of ['abc', '-', '1,2,3', '1.2.3', '12 34', '1 2', '1,234,5', '2026-03-09', '5 kg']) assert.equal(error(bad, 'de-DE'), 'Not a number', bad);
});

test('a number printed for a box reads back as itself in every locale', () => {
  assert.equal(printNumber(2.5, 'en-US'), '2.5');
  assert.equal(printNumber(2.5, 'de-DE'), '2,5');
  assert.equal(printNumber(1234.5, 'fr-FR'), '1234,5');   // no groups in a box
  assert.equal(printNumber(null, 'de-DE'), '');
  for (const locale of [...LOCALES, 'de-CH']) {
    for (const n of [1.234, 1234, 0.5, -2.75, 1234567.891, 0.001, 1e-7, 12.345]) assert.equal(value(printNumber(n, locale), locale), n, `${locale} ${n}`);
  }
});

test('lists: commas or semicolons or lines, quotes keep a separator inside a value', () => {
  assert.deepEqual(splitList('a, b, c'), ['a', 'b', 'c']);
  assert.deepEqual(splitList(' a ,, b '), ['a', 'b']);
  assert.deepEqual(splitList('"Smith, John", Doe'), ['Smith, John', 'Doe']);
  assert.deepEqual(splitList('"say ""hi""", x'), ['say "hi"', 'x']);
  assert.deepEqual(splitList('a; b, c'), ['a', 'b, c']);   // a ";" anywhere: commas belong to the values
  assert.deepEqual(splitList('Zürich\nGenève\tSão Paulo'), ['Zürich', 'Genève', 'São Paulo']);
  assert.deepEqual(splitList('東京, 大阪'), ['東京', '大阪']);
  // numbers in a locale whose decimal mark is ",": a comma between two digits is that mark
  assert.deepEqual(splitList('2,5, 3,5', { numbers: true }, 'de-DE'), ['2,5', '3,5']);
  assert.deepEqual(splitList('2,5; 3,5', { numbers: true }, 'de-DE'), ['2,5', '3,5']);
  assert.deepEqual(splitList('2,5, 3', {}, 'de-DE'), ['2', '5', '3']);   // text: a comma separates
  assert.deepEqual(readNumbers('2,5; 3', 'de-DE'), { values: [2.5, 3] });
  assert.deepEqual(readNumbers('1, 2.5, 30', 'en-US'), { values: [1, 2.5, 30] });
  assert.deepEqual(readNumbers('1,234; 5', 'en-US'), { values: [1234, 5] });
  assert.deepEqual(readNumbers('1,2,3', 'de-DE'), { error: 'Not a number: 1,2,3' });
  assert.deepEqual(readNumbers('1.234; 2', 'fr-FR'), { error: 'Ambiguous: 1234 or 1,234' });
  assert.deepEqual(readList('1, two', 'en-US'), { values: ['1', 'two'] });
  assert.deepEqual(readList('0,5; 1,5', 'pt-BR'), { values: [0.5, 1.5] });
});

test('a list written back into its box reads back the same', () => {
  assert.equal(joinList([1, 2.5, 'x'], 'en-US'), '1, 2.5, x');
  assert.equal(joinList(['Smith, John', 'Doe'], 'en-US'), '"Smith, John", Doe');
  assert.equal(joinList([2.5, 3], 'de-DE'), '2,5; 3');
  assert.equal(joinList(['Smith, John'], 'de-DE'), '"Smith, John"');
  const items = ['Smith, John', 'O\'Brien', 'say "hi"', 'a;b', ' padded ', 'Größe', '東京'];
  for (const locale of LOCALES) {
    assert.deepEqual(splitList(joinList(items, locale), {}, locale), items, locale);
    assert.deepEqual(readNumbers(joinList([2.5, 1234.5, -0.125], locale), locale), { values: [2.5, 1234.5, -0.125] }, locale);
  }
});

test('month and weekday names come from Intl in the page locale', () => {
  assert.equal(monthNames('short', 'en-US')[2], 'Mar');
  assert.equal(monthNames('short', 'de-DE')[2], 'Mär');
  assert.equal(monthNames('long', 'fr-FR')[2], 'mars');
  assert.equal(monthNames('long', 'pt-BR')[0], 'janeiro');
  assert.equal(monthNames('long', 'sv-SE')[0], 'januari');
  assert.equal(monthNames('short', 'ja-JP')[2], '3月');
  assert.equal(dayNames('short', 'en-US')[0], 'Mon');
  assert.equal(dayNames('long', 'de-DE')[0], 'Montag');
  assert.equal(dayNames('long', 'fr-FR')[6], 'dimanche');
  assert.equal(monthNames('short', 'en-IN').length, 12);
});

test('dates from the server read in the locale, never shifted by a time zone, keeping seconds and their fraction', () => {
  assert.equal(formatIsoDate('2026-03-09', {}, 'en-US'), 'Mar 9, 2026');
  assert.equal(formatIsoDate('2026-03-09 14:05:30', {}, 'en-US'), 'Mar 9, 2026, 14:05:30');
  assert.equal(formatIsoDate('2026-03-09T14:05:30.123', {}, 'en-US'), 'Mar 9, 2026, 14:05:30.123');
  assert.equal(formatIsoDate('2026-03-09 00:00:00', {}, 'en-US'), 'Mar 9, 2026');
  assert.equal(formatIsoDate('2026-03-09 14:05:00', { seconds: false }, 'en-US'), 'Mar 9, 2026, 14:05');
  assert.equal(formatIsoDate('2026-03-09', {}, 'de-DE'), '9. März 2026');
  assert.equal(formatIsoDate('2026-03-09', {}, 'fr-FR'), '9 mars 2026');
  assert.equal(formatIsoDate('2026-03-09', {}, 'en-IN'), '9 Mar 2026');
  assert.equal(formatIsoDate('2026-03-09', {}, 'ja-JP'), '2026年3月9日');
  assert.equal(formatIsoDate('2026-03-09 14:05:30', {}, 'sv-SE'), '9 mars 2026 14:05:30');
  assert.equal(formatIsoDate('2026-01-01', {}, 'en-US'), 'Jan 1, 2026');   // midnight UTC is not the day before anywhere
  assert.equal(formatIsoDate('0099-12-31', {}, 'en-US'), 'Dec 31, 99');   // a year below 100 stays that year
  assert.equal(formatIsoDate('not a date', {}, 'en-US'), 'not a date');
});

test('money: the column own currency placed the locale way, no currency no sign', () => {
  assert.equal(currencyText(1234.5, '1,234.50', 'USD', 'en-US'), '$1,234.50');
  assert.equal(currencyText(1234.5, '1.234,50', 'EUR', 'de-DE'), `1.234,50${NBSP}€`);
  assert.equal(currencyText(1234.5, '1 234,50', 'EUR', 'fr-FR'), `1 234,50${NBSP}€`);
  assert.equal(currencyText(1234.5, '1 234,50', 'SEK', 'sv-SE'), `1 234,50${NBSP}kr`);
  assert.equal(currencyText(1234.5, '1.234,50', 'BRL', 'pt-BR'), `R$${NBSP}1.234,50`);
  assert.equal(currencyText(1234, '1,234', 'JPY', 'ja-JP'), '￥1,234');
  assert.equal(currencyText(1234, '1,234', 'INR', 'en-IN'), '₹1,234');
  assert.equal(currencyText(5, '5,00', 'zł', 'de-DE'), `5,00${NBSP}zł`);   // a sign as written in the data
  assert.equal(currencyText(-5, '5.00', 'EUR', 'en-US'), '-€5.00');
  assert.equal(currencyText(5, '5.00', null, 'en-US'), '5.00');
});

test('CSV for a spreadsheet of the locale: a byte-order mark, its separator, its decimal mark', () => {
  assert.equal(toCsvText([['a', 'b'], [1.5, 'x,y']], {}, 'en-US'), '﻿a,b\r\n1.5,"x,y"\r\n');
  assert.equal(toCsvText([['a', 'b'], [1.5, 'x;y']], {}, 'de-DE'), '﻿a;b\r\n1,5;"x;y"\r\n');
  assert.equal(toCsvText([['a', 'b'], [1.5, 'x,y']], {}, 'fr-FR'), '﻿a;b\r\n1,5;x,y\r\n');
  assert.equal(toCsvText([['Größe'], ['東京 "x"']], { bom: false }, 'ja-JP'), 'Größe\r\n"東京 ""x"""\r\n');
  assert.equal(inLocale('de-DE', () => toCsv(['a', 'b'], [[1.5, null]])), '﻿a;b\r\n1,5;\r\n');
  assert.equal(inLocale('de-DE', () => toTsv(['a'], [[2.5], ['x']])), 'a\n2,5\nx');
  assert.equal(inLocale('pt-BR', () => chartTsv({ columns: [{ name: 'v' }], rows: [[0.25]] })), 'v\n0,25');
  assert.equal(cutNote(1000, 12345), 'First 1,000 of 12,345 rows');
  assert.equal(cutNote(9, 9), '');
});

test('file names keep the letters of every script', () => {
  assert.equal(fileName('Größe / Umsatz: 東京?', 'x'), 'Größe _ Umsatz_ 東京_');
  assert.equal(fileName('Ventes été — 2026', 'chart'), 'Ventes été — 2026');
  assert.equal(fileName('Продажи по месяцам', 'chart'), 'Продажи по месяцам');
  assert.equal(fileName('...', 'chart'), 'chart');
  assert.equal(fileName(null, 'pivot'), 'pivot');
});

test('Cast type starts from the table own inference, then the locale', () => {
  const steps = [{ op: 'set_types', params: { columns: { Datum: { to: 'date', day_first: true }, Betrag: { to: 'decimal', clean: true, decimal_comma: true }, Menge: 'int' } } }];
  assert.deepEqual(castHints(steps, 'Notiz', 'en-US'), { day_first: true, decimal_comma: true, from: 'table' });
  // the column's own spec wins over the table's
  const own = [...steps, { op: 'set_types', params: { columns: { Lieferung: { to: 'date', day_first: false } } } }];
  assert.equal(castHints(own, 'Lieferung', 'de-DE').day_first, false);
  // columns that disagree say nothing about the order; a dot-decimal column says "."
  const mixed = [{ op: 'set_types', params: { columns: { a: { to: 'date', day_first: true }, b: { to: 'date', day_first: false }, c: { to: 'decimal', clean: true } } } }];
  assert.deepEqual(castHints(mixed, 'x', 'de-DE'), { day_first: undefined, decimal_comma: false, from: 'table' });
  // nothing in the table: the locale (day before month in its dates; its decimal mark)
  assert.deepEqual(castHints([], 'x', 'de-DE'), { day_first: true, decimal_comma: true, from: 'locale' });
  assert.deepEqual(castHints([], 'x', 'en-US'), { day_first: undefined, decimal_comma: false, from: 'locale' });
  assert.deepEqual(castHints([], 'x', 'en-IN'), { day_first: true, decimal_comma: false, from: 'locale' });
  assert.deepEqual(castHints([], 'x', 'sv-SE'), { day_first: undefined, decimal_comma: true, from: 'locale' });   // 2026-03-04
  assert.deepEqual(LOCALES.map((locale) => localeDayFirst(locale)), [false, true, true, true, true, false, false]);
  assert.deepEqual(castSpec('date', null, { day_first: true }), { to: 'date', day_first: true });
  assert.deepEqual(castSpec('datetime', null, { day_first: undefined }), { to: 'datetime' });
  assert.deepEqual(castSpec('decimal', null, { decimal_comma: true }), { to: 'decimal', clean: true, decimal_comma: true, scripts: true });
  assert.deepEqual(castSpec('int', null, { decimal_comma: false }), { to: 'int', clean: true, scripts: true });  // scripts: SPEC 48
  assert.deepEqual(castSpec('int', { to: 'int', percent: true }, { decimal_comma: true }), { to: 'int', percent: true });
  assert.deepEqual(castSpec('text', 'int'), { to: 'text' });
});

test('the currency of a column is its own, or none', () => {
  const steps = [{ op: 'set_types', params: { columns: { Kwota: { to: 'decimal', clean: true, currency: 'zł' } } } }];
  assert.equal(columnCurrency(steps, [], 'Kwota'), 'zł');
  assert.equal(columnCurrency([], [{ name: 'Preis', family: 'decimal', currency: 'CHF' }], 'Preis'), 'CHF');
  assert.equal(columnCurrency(steps, [], 'Menge'), null);
  assert.equal(columnCurrency([], [], null), null);
});

test('placeholders are made of the table own columns, or empty', () => {
  assert.equal(formulaHint([{ name: 'Menge', family: 'int' }, { name: 'Stückpreis', family: 'decimal' }]), 'Menge * "Stückpreis"');
  assert.equal(formulaHint([{ name: 'qty', family: 'int' }, { name: 'unit price', family: 'decimal' }]), 'qty * "unit price"');
  assert.equal(formulaHint([{ name: '数量', family: 'decimal' }]), '"数量" * 2');
  assert.equal(formulaHint([{ name: 'city', family: 'text' }]), 'city');
  assert.equal(formulaHint([{ name: 'a', family: 'int' }, { name: 'b', family: 'int' }], 'b'), 'b * a');
  assert.equal(formulaHint([]), '');
  const shown = formulaHint([{ name: 'x1', family: 'decimal' }, { name: 'x2', family: 'decimal' }]);
  for (const word of ['units', 'price', 'weight', 'margin', 'shipments', 'carrier']) assert.ok(!shown.includes(word), word);
});

test('a date-time condition keeps its time to the second', () => {
  assert.equal(dateValue('2026-03-09 14:05:30', 'datetime'), '2026-03-09T14:05:30');
  assert.equal(dateValue('2026-03-09 14:05:00', 'datetime'), '2026-03-09T14:05');
  assert.equal(dateValue('2026-03-09T14:05:30.250', 'datetime'), '2026-03-09T14:05:30.250');
  assert.equal(dateValue('2026-03-09 14:05:30', 'date'), '2026-03-09');
  assert.equal(dateValue('2026-03-09', 'datetime'), '2026-03-09T00:00');
  assert.equal(dateSent('2026-03-09T14:05', 'datetime'), '2026-03-09 14:05:00');
  assert.equal(dateSent('2026-03-09T14:05:30.5', 'datetime'), '2026-03-09 14:05:30.5');
  assert.equal(dateSent('2026-03-09', 'date'), '2026-03-09');
  assert.equal(dateSent('', 'datetime'), null);
});

test('a number typed into a cell of the grid is read the locale way before it is sent', () => {
  assert.deepEqual(cellEdit('2,5', 'decimal', 'de-DE'), { text: '2.5' });
  assert.deepEqual(cellEdit('2,5', 'decimal', 'en-US'), { text: '2.5' });
  assert.deepEqual(cellEdit('1,234', 'int', 'en-US'), { text: '1234' });
  assert.deepEqual(cellEdit('1.234', 'int', 'de-DE'), { text: '1234' });
  assert.deepEqual(cellEdit('1.234', 'decimal', 'fr-FR'), { error: 'Ambiguous: 1234 or 1,234' });
  assert.deepEqual(cellEdit('$12', 'decimal', 'en-US'), { text: '$12' });   // the server's own rules: signs, %, (5)
  assert.deepEqual(cellEdit('45%', 'decimal', 'de-DE'), { text: '45%' });
  assert.deepEqual(cellEdit('2,5', 'text', 'de-DE'), { text: '2,5' });
  assert.deepEqual(cellEdit(null, 'decimal', 'de-DE'), { text: null });   // an emptied cell
});

test('a condition on a number sends what the user meant, or nothing and says why', () => {
  const columns = [{ name: 'Betrag', family: 'decimal' }];
  const model = (text) => ({ join: 'all', items: [{ col: 'Betrag', op: '>', value: text, other: null }] });
  for (const locale of LOCALES) assert.deepEqual(inLocale(locale, () => fromBuilder(model('2,5'), columns)), { col: 'Betrag', op: '>', value: 2.5 }, locale);
  assert.deepEqual(inLocale('de-DE', () => fromBuilder(model('1.234,5'), columns)), { col: 'Betrag', op: '>', value: 1234.5 });
  assert.deepEqual(inLocale('en-US', () => fromBuilder(model('1.234,5'), columns)), { col: 'Betrag', op: '>', value: 1234.5 });
  assert.equal(inLocale('fr-FR', () => fromBuilder(model('1.234'), columns)), null);   // not filled in
  assert.equal(inLocale('fr-FR', () => numberNote('1.234')), 'Ambiguous: 1234 or 1,234');
  assert.equal(inLocale('fr-FR', () => numberNote('{seuil}')), null);   // a named value
  assert.deepEqual(inLocale('fr-FR', () => fromBuilder(model('{seuil}'), columns)), { col: 'Betrag', op: '>', value: '{seuil}' });
  const between = { join: 'all', items: [{ col: 'Betrag', op: 'between', value: ['0,5', '1.000,25'], other: null }] };
  assert.deepEqual(inLocale('pt-BR', () => fromBuilder(between, columns)), { col: 'Betrag', op: 'between', value: [0.5, 1000.25] });
});

test('typed values of other fields follow the locale too', () => {
  assert.equal(inLocale('de-DE', () => writeSet('value', '2,5', 'decimal')), '2.5');
  assert.equal(inLocale('fr-FR', () => writeSet('value', '1.234', 'decimal')), '');   // refused: the field is not filled
  assert.equal(inLocale('de-DE', () => writeSet('value', 'Nord', 'text')), "'Nord'");
  assert.deepEqual(inLocale('de-DE', () => readSet('1.234')), { mode: 'value', text: '1,234' });
  assert.equal(inLocale('de-DE', () => writeResult('value', '2,5')), 2.5);
  assert.equal(inLocale('fr-FR', () => writeResult('value', '1.234')), '1.234');   // stays text: not guessed
  assert.equal(writeResult('value', '12E4'), '12E4');
  assert.deepEqual(inLocale('de-DE', () => readResult(12.5)), { mode: 'value', text: '12,5' });
  assert.deepEqual(parseList('"Smith, John", Doe'), ['Smith, John', 'Doe']);
  assert.deepEqual(inLocale('de-DE', () => readValue('number', '2,5')), { value: 2.5 });
  assert.deepEqual(inLocale('sv-SE', () => readValue('number', '1.234')), { error: 'Ambiguous: 1234 or 1,234' });
  assert.deepEqual(inLocale('de-DE', () => readValue('list', '2,5; 3,5')), { value: [2.5, 3.5] });
  assert.deepEqual(readValue('list', '"Smith, John", Doe'), { value: ['Smith, John', 'Doe'] });
  assert.equal(inLocale('de-DE', () => valueShown({ kind: 'number', value: 0.2 })), '0,2');
  assert.equal(inLocale('de-DE', () => valueShown({ kind: 'list', value: [2.5, 3] })), '2,5; 3');
  assert.deepEqual(readArgs('a; b'), ['a', 'b']);
  assert.deepEqual(inLocale('de-DE', () => parseEdges('2,5; 7,5')), [2.5, 7.5]);
  assert.deepEqual(inLocale('de-DE', () => parseEdges('10 5 20')), [5, 10, 20]);
  assert.equal(inLocale('de-DE', () => parseEdges('5,10,20')), null);
  assert.deepEqual(inLocale('en-US', () => parseEdges('5,10,20')), [5, 10, 20]);
});

test('the grid writes numbers and dates the locale way; years are decided by values, not by the name', () => {
  assert.equal(inLocale('de-DE', () => displayText(24070, 'int')), '24.070');
  assert.equal(inLocale('fr-FR', () => displayText(24070, 'int')), `24${NNBSP}070`);
  assert.equal(inLocale('en-IN', () => displayText(1234567, 'int')), '12,34,567');
  assert.equal(inLocale('de-DE', () => displayText(0.0592, 'decimal', false, 'percent')), '5,9%');
  assert.equal(inLocale('de-DE', () => displayText(2.5, 'decimal')), '2,5');
  assert.equal(inLocale('de-DE', () => displayText('2026-03-09', 'date')), '9. März 2026');
  assert.equal(inLocale('ja-JP', () => displayText('2026-03-09 14:05:30', 'datetime')), '2026年3月9日 14:05:30');
  assert.equal(inLocale('en-US', () => displayText('2026-03-09 14:05:30.123', 'datetime')), 'Mar 9, 2026, 14:05:30.123');
  const years = { min: 2019, max: 2026 };
  for (const name of ['Jahr', 'année', 'año', '年', 'fiscal', 'x']) assert.equal(isLabelNumber({ name, family: 'int' }, years), true, name);
  assert.equal(isLabelNumber({ name: 'year', family: 'int' }, { min: 1200, max: 2800 }), false);   // an amount spread wide
  assert.equal(isLabelNumber({ name: 'Rows', family: 'int' }, { min: 1334, max: 1334 }), false);   // a count of one group
  assert.equal(isLabelNumber({ name: 'n', family: 'int' }, { min: 1950, max: 2200 }), false);   // past 2100
  assert.equal(isLabelNumber({ name: 'year', family: 'int' }, { min: 3, max: 2026 }), false);
  assert.equal(isLabelNumber({ name: 'Kunde', family: 'int', role: 'id' }, null), true);
  assert.equal(isLabelNumber({ name: 'Jahr', family: 'decimal' }, years), false);
});

test('format.js and the charts write the locale digits, months and the column currency', () => {
  assert.equal(inLocale('de-DE', () => formatNumber(1234567.891)), '1,2M');
  assert.equal(inLocale('de-DE', () => formatNumber(6.3123)), '6,31');
  assert.equal(inLocale('fr-FR', () => formatPercent(0.0623)), '6,2%');
  assert.equal(inLocale('de-DE', () => formatCount(24070)), '24.070');
  assert.equal(inLocale('en-US', () => formatCount('12345678901234567890')), '12,345,678,901,234,567,890');
  assert.equal(inLocale('de-DE', () => formatDate('2026-03-09')), '9. März 2026');
  assert.equal(inLocale('en-US', () => formatMoney(12.4)), '12.40');   // no currency: no sign
  assert.equal(inLocale('en-US', () => formatMoney(12.4, { currency: 'USD' })), '$12.40');
  assert.equal(inLocale('de-DE', () => formatMoney(1234.5, { currency: 'EUR' })), `1,2k${NBSP}€`);
  assert.equal(inLocale('en-US', () => formatters('currency').fmt(1234)), '1,234');
  assert.equal(inLocale('en-US', () => formatters('currency', 'GBP').fmt(-1234)), '-£1,234');
  assert.equal(inLocale('de-DE', () => formatters('number').fmt(24100)), '24,1k');
  assert.equal(inLocale('de-DE', () => exact(-1204.5, 'currency', 'EUR')), `-1.204,50${NBSP}€`);
  const months = ['2026-01-01', '2026-02-01', '2026-03-01'];
  assert.deepEqual(inLocale('de-DE', () => months.map(labeler({ grain: 'month' }, months))), ['Jan', 'Feb', 'Mär']);   // CLDR stand-alone short months
  assert.deepEqual(inLocale('en-US', () => months.map(labeler({ grain: 'month' }, months))), ['Jan', 'Feb', 'Mar']);
  const days = ['2025-12-29', '2026-01-05'];
  assert.deepEqual(inLocale('en-US', () => days.map(labeler({ grain: 'week' }, days))), ['Dec 29, 2025', 'Jan 5, 2026']);
  assert.deepEqual(inLocale('fr-FR', () => days.map(labeler({ grain: 'week' }, days))), ['29 déc. 2025', '5 janv. 2026']);
});

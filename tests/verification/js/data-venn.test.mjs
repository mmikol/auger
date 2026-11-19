// The join type picker's pure logic (app/static/js/views/data/venn-logic.js) and the look's colour tokens.
// Expected values are worked out here by hand or with formulas of this file, not read back from the module.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import {
  AS_OF, VENN_KEYS, VENN_PATHS, asOfLabel, canAsOf, formalName, isAsOf, joinTypes, vennOf, vennParts, withAsOf,
} from '../../../app/static/js/views/data/venn-logic.js';
import { LIGHT } from '../../../app/static/js/charts/tokens.js';

const root = fileURLToPath(new URL('../../../', import.meta.url));
const read = (path) => readFileSync(root + path, 'utf8');

test('each way of joining has its picture: the catalog key wins, else the how value tells', () => {
  assert.deepEqual(VENN_KEYS, ['inner', 'left', 'right', 'full', 'left_anti', 'left_semi', 'cross']);
  assert.equal(vennOf({ value: 'left_only' }), 'left_anti');
  assert.equal(vennOf({ value: 'left_match' }), 'left_semi');
  for (const how of ['inner', 'left', 'right', 'full', 'cross']) assert.equal(vennOf({ value: how }), how);
  assert.equal(vennOf({ value: 'left_only', venn: 'left_anti' }), 'left_anti');
  assert.equal(vennOf({ value: 'anything', venn: 'inner' }), 'inner');
  assert.equal(vennOf({ value: 'left', venn: 'not a picture' }), 'left');
  assert.equal(vennOf({ value: 'sideways' }), null);
  assert.equal(vennOf(null), null);
});

test('the filled regions are the rows the join keeps', () => {
  const filled = (venn) => ['left', 'lens', 'right'].filter((part) => vennParts(venn)[part]).join(' ');
  assert.equal(filled('inner'), 'lens');
  assert.equal(filled('left'), 'left lens');
  assert.equal(filled('right'), 'lens right');
  assert.equal(filled('full'), 'left lens right');
  assert.equal(filled('left_anti'), 'left');
  assert.equal(filled('left_semi'), 'lens');
  assert.equal(filled('cross'), '');
  assert.equal(vennParts('cross').grid, true);
  // anti and semi bring nothing of the right table along: its circle is dashed; that is what tells semi from inner
  assert.deepEqual(VENN_KEYS.filter((venn) => vennParts(venn).dashed), ['left_anti', 'left_semi']);
  assert.equal(vennParts('nothing'), null);
  // no two pictures are alike
  const seen = new Set(VENN_KEYS.map((venn) => JSON.stringify(vennParts(venn))));
  assert.equal(seen.size, 7);
});

test('the three regions are cut where the two circles cross', () => {
  // circles of radius 6.5 around (10.5, 9) and (17.5, 9): they cross on x = 14 at y = 9 -+ sqrt(42.25 - 12.25) = 9 -+ 5.477
  assert.deepEqual(VENN_PATHS.circles, [{ cx: 10.5, cy: 9, r: 6.5 }, { cx: 17.5, cy: 9, r: 6.5 }]);
  for (const part of ['left', 'lens', 'right']) {
    assert.match(VENN_PATHS[part], /^M14 3\.523A6\.5 6\.5 0 [01] [01] 14 14\.477A6\.5 6\.5 0 0 [01] 14 3\.523Z$/);
  }
  // the lens is two short arcs, each crescent a long arc of its own circle and a short arc of the other
  assert.match(VENN_PATHS.lens, /0 0 1 14 14\.477.*0 0 1 14 3\.523/);
  assert.match(VENN_PATHS.left, /0 1 0 14 14\.477.*0 0 1 14 3\.523/);
  assert.match(VENN_PATHS.right, /0 1 1 14 14\.477.*0 0 0 14 3\.523/);
  // everything stays inside the 28 x 18 box: 10.5 - 6.5 = 4, 17.5 + 6.5 = 24, 9 -+ 6.5 = 2.5 .. 15.5
  for (const circle of VENN_PATHS.circles) {
    assert.ok(circle.cx - circle.r >= 0 && circle.cx + circle.r <= 28 && circle.cy - circle.r >= 0 && circle.cy + circle.r <= 18);
  }
});

test('the row is in one fixed order and carries the formal names', () => {
  const catalog = [
    { value: 'left', label: 'Left join' }, { value: 'inner', label: 'Inner join' }, { value: 'full', label: 'Full outer join' },
    { value: 'left_only', label: 'Left anti join', venn: 'left_anti' }, { value: 'right', label: 'Right join' },
    { value: 'left_match', label: 'Left semi join', venn: 'left_semi' }, { value: 'cross', label: 'Cross join' },
  ];
  assert.deepEqual(joinTypes(catalog).map((type) => `${type.value}:${type.venn}:${type.label}`), [
    'inner:inner:Inner join', 'left:left:Left join', 'right:right:Right join', 'full:full:Full outer join',
    'left_only:left_anti:Left anti join', 'left_match:left_semi:Left semi join', 'cross:cross:Cross join',
  ]);
  // without labels (the catalog has not answered) the formal names are still there; an unknown way is left out
  assert.deepEqual(joinTypes([{ value: 'left_match' }, { value: 'zigzag' }, { value: 'full' }]).map((type) => type.label), ['Full outer join', 'Left semi join']);
  assert.equal(formalName({ value: 'left_only' }), 'Left anti join');
  assert.equal(formalName({ value: 'left_only', label: 'Anti' }), 'Anti');
  assert.deepEqual(joinTypes(null), []);
});

test('as-of is an operator of the last key, one at most, and only where a join can take it', () => {
  assert.equal(AS_OF, 'nearest_before');
  const pairs = [{ left: 'dc', right: 'dc' }, { left: 'day', right: 'date', op: '=' }];
  assert.equal(isAsOf(pairs), false);
  const on = withAsOf(pairs, true);
  assert.deepEqual(on, [{ left: 'dc', right: 'dc' }, { left: 'day', right: 'date', op: 'nearest_before' }]);
  assert.equal(isAsOf(on), true);
  assert.deepEqual(pairs[1], { left: 'day', right: 'date', op: '=' });   // the given list is not changed
  // switched on again after a key was added: the as-of moves to the new last key
  const moved = withAsOf([...on, { left: 'hour', right: 'hour', op: '=' }], true);
  assert.deepEqual(moved.map((pair) => pair.op || '='), ['=', '=', 'nearest_before']);
  assert.deepEqual(withAsOf(moved, false).map((pair) => pair.op || '='), ['=', '=', '=']);
  assert.deepEqual(withAsOf([], true), [{ left: null, right: null, op: 'nearest_before' }]);
  assert.deepEqual(withAsOf(null, false), []);
  assert.deepEqual(['inner', 'left', 'right', 'full', 'left_only', 'left_match', 'cross'].filter(canAsOf), ['inner', 'left', 'right', 'full']);
  assert.equal(asOfLabel([{ value: '=', label: '=' }, { value: 'nearest_before', label: 'As-of' }]), 'As-of');
  assert.equal(asOfLabel([{ value: 'nearest_before', label: 'closest earlier value of the other table' }]), 'As-of');
  assert.equal(asOfLabel(undefined), 'As-of');
});

// ---- the look: colours ---------------------------------------------------------------------------------------

const channel = (c) => (c / 255 <= 0.04045 ? c / 255 / 12.92 : ((c / 255 + 0.055) / 1.055) ** 2.4);
const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const luminance = (hex) => { const [r, g, b] = rgb(hex).map(channel); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const contrast = (a, b) => { const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05); };
const hue = (hex) => {
  const [r, g, b] = rgb(hex).map((c) => c / 255);
  const max = Math.max(r, g, b), d = max - Math.min(r, g, b);
  const h = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return (h * 60 + 360) % 360;
};

function tokens() {
  const css = read('app/static/css/tokens.css');
  const [light, darkOs, darkPicked] = css.split(/\n(?=@media|:root\[data-theme="dark"\])/);
  const of = (block) => Object.fromEntries([...block.matchAll(/(--[a-z0-9-]+):\s*(#[0-9a-f]{6})\b/g)].map((m) => [m[1], m[2]]));
  return { css, light: of(light), dark: of(darkPicked), darkOs: of(darkOs) };
}

test('the accent is not a blue: its hue is teal, far from Blueprint blue, and the old blues are gone', () => {
  const { css, light, dark } = tokens();
  assert.ok(!/#2a78d6|#3987e5|#2d72d2|#6da7ec/i.test(css));
  assert.ok(!/#2a78d6|#3987e5/i.test(read('app/static/js/charts/tokens.js')));
  // Blueprint's blue (#2d72d2) has HSL hue 215; a hue between 170 and 195 is teal / cyan, 20 degrees or more away from any blue
  assert.ok(Math.abs(hue('#2d72d2') - 215) < 1);
  for (const theme of [light, dark]) {
    for (const name of ['--accent', '--focus', '--series-1', '--div-pos']) {
      const h = hue(theme[name]);
      assert.ok(h >= 170 && h <= 195, `${name} ${theme[name]} has hue ${h.toFixed(0)}`);
    }
  }
  for (const [name, value] of Object.entries(light)) {
    if (name.startsWith('--seq-')) assert.ok(hue(value) >= 170 && hue(value) <= 195, `${name} ${value}`);
  }
});

test('the accent passes contrast in light and dark', () => {
  const { light, dark, darkOs } = tokens();
  assert.deepEqual(darkOs, dark);   // the OS-dark block and the picked-dark block say the same
  // text on a primary button (--ui-primary = --seq-500, white ink) and accent-coloured text (--seq-600 light, --seq-250 dark): 4.5 at least
  assert.ok(contrast(light['--seq-500'], light['--accent-ink']) >= 4.5);
  assert.ok(contrast(light['--seq-600'], light['--surface']) >= 4.5);
  assert.ok(contrast(light['--seq-600'], light['--accent-soft']) >= 4.5);
  assert.ok(contrast(light['--seq-250'], dark['--surface']) >= 4.5);
  assert.ok(contrast(light['--seq-250'], dark['--accent-soft']) >= 4.5);
  // the accent itself colours a few words (a table name, a link-like button): 4.5 at least on the page and on a surface
  for (const theme of [light, dark]) {
    for (const ground of ['--page', '--surface']) {
      assert.ok(contrast(theme['--accent'], theme[ground]) >= 4.5, `accent on ${ground} ${contrast(theme['--accent'], theme[ground]).toFixed(2)}`);
    }
  }
  assert.ok(contrast('#067a84', '#ffffff') > 5 && contrast('#067a84', '#f9f9f7') > 4.8);  // worked out by hand: 5.09 and 4.83
  // marks that are not text (focus ring, selection border, chart series, the tick in a ticked box): 3 at least
  for (const theme of [light, dark]) {
    assert.ok(contrast(theme['--accent'], theme['--surface']) >= 3, `accent on surface ${contrast(theme['--accent'], theme['--surface'])}`);
    assert.ok(contrast(theme['--focus'], theme['--surface']) >= 3);
    assert.ok(contrast(theme['--accent'], theme['--accent-ink']) >= 3);
    assert.ok(contrast(theme['--series-1'], theme['--surface']) >= 3);
  }
  // the ramp gets darker step by step
  const ramp = Object.keys(light).filter((name) => name.startsWith('--seq-')).map((name) => luminance(light[name]));
  assert.equal(ramp.length, 13);
  assert.ok(ramp.every((value, i) => i === 0 || value < ramp[i - 1]));
});

test('charts drawn off screen use the same colours as the light theme', () => {
  const { light } = tokens();
  assert.equal(LIGHT.accent, light['--accent']);
  assert.deepEqual([...LIGHT.series], [1, 2, 3, 4, 5, 6, 7, 8].map((n) => light[`--series-${n}`]));
  assert.deepEqual([...LIGHT.seq], Array.from({ length: 13 }, (_, i) => light[`--seq-${100 + i * 50}`]));
  assert.equal(LIGHT.divPos, light['--div-pos']);
});

test('the page says Auger and EDA: no old name, no banned word in what the shell shows', () => {
  const index = read('app/static/index.html');
  assert.match(index, /<title>Auger<\/title>/);
  assert.ok(!/crossdock/i.test(index.replace(/'crossdock\.theme'|crossdock\.theme:/g, '')));  // the old name only as the old theme key
  assert.ok(index.trimEnd().includes('css/look.css'));
  assert.ok(index.lastIndexOf('rel="stylesheet"') === index.indexOf('<link rel="stylesheet" href="css/look.css">') + '<link '.length);
  const banned = /\b(Palantir|Foundry|Contour|Blueprint|Pipeline Builder|Code Workbook)\b/i;
  for (const file of ['js/main.js', 'js/views/home.js', 'js/ui/brand.js', 'js/views/data/venn.js', 'js/views/data/sheet-join.js', 'css/look.css', 'css/tokens.css']) {
    const text = read(`app/static/${file}`);
    assert.ok(!banned.test(text), file);
  }
  // strings of the shell and the home view (comments and identifiers aside)
  const shown = (file) => read(`app/static/${file}`).split('\n').filter((line) => !/^\s*(\/\/|\*|\/\*)/.test(line)).join('\n')
    .match(/(?<=>)[^<>{}$`]*[A-Za-z][^<>{}$`]*(?=<)|(?<=(label|title|placeholder|data-tip)=")[^"]+(?=")/g) || [];
  for (const file of ['js/main.js', 'js/views/home.js']) {
    for (const text of shown(file)) assert.ok(!/\b(cases?|crossdock|boards?|paths?)\b/i.test(text), `${file}: ${text}`);
  }
});

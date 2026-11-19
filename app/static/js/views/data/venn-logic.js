// Pure helpers of the join type picker (no DOM, no requests; tests/verification/js/data-venn.test.mjs).
//
//   VENN_KEYS                 inner, left, right, full, left_anti, left_semi, cross: the pictures there are
//   vennOf(option)            the picture of a `how` option of the catalog: its key "venn", else told from its value
//   vennParts(venn)           {left, lens, right, dashed, grid}: which regions of two circles are filled, whether
//                             the right circle is dashed (nothing of the right table comes along), or the grid (cross)
//   VENN_PATHS                the three regions as SVG paths in a 28 x 18 box, and the two circles
//   joinTypes(options)        the options in the order of the row: [{value, label, venn}]
//   formalName(option)        the option's label, else the formal name of its picture
//   AS_OF, isAsOf(pairs), withAsOf(pairs, on), canAsOf(how), asOfLabel(ops)
//                             as-of is a pair operator (nearest_before on the last key), not a way of joining

export const VENN_KEYS = ['inner', 'left', 'right', 'full', 'left_anti', 'left_semi', 'cross'];

const BY_VALUE = { inner: 'inner', left: 'left', right: 'right', full: 'full', left_only: 'left_anti', left_match: 'left_semi', cross: 'cross' };
const NAMES = {
  inner: 'Inner join', left: 'Left join', right: 'Right join', full: 'Full outer join', left_anti: 'Left anti join', left_semi: 'Left semi join',
  cross: 'Cross join',
};
const ORDER = Object.fromEntries(VENN_KEYS.map((key, i) => [key, i]));

export function vennOf(option) {
  if (!option) return null;
  if (VENN_KEYS.includes(option.venn)) return option.venn;
  return BY_VALUE[option.value] || null;
}

const PARTS = {
  inner: { left: false, lens: true, right: false, dashed: false, grid: false },
  left: { left: true, lens: true, right: false, dashed: false, grid: false },
  right: { left: false, lens: true, right: true, dashed: false, grid: false },
  full: { left: true, lens: true, right: true, dashed: false, grid: false },
  left_anti: { left: true, lens: false, right: false, dashed: true, grid: false },
  left_semi: { left: false, lens: true, right: false, dashed: true, grid: false },
  cross: { left: false, lens: false, right: false, dashed: false, grid: true },
};

export function vennParts(venn) {
  return PARTS[venn] || null;
}

// Two circles of radius 6.5 around (10.5, 9) and (17.5, 9): they cross at x = 14, y = 9 -+ sqrt(6.5^2 - 3.5^2).
const R = 6.5;
const TOP = (9 - Math.sqrt(R * R - 3.5 * 3.5)).toFixed(3);
const BOTTOM = (9 + Math.sqrt(R * R - 3.5 * 3.5)).toFixed(3);
export const VENN_PATHS = {
  circles: [{ cx: 10.5, cy: 9, r: R }, { cx: 17.5, cy: 9, r: R }],
  left: `M14 ${TOP}A${R} ${R} 0 1 0 14 ${BOTTOM}A${R} ${R} 0 0 1 14 ${TOP}Z`,
  lens: `M14 ${TOP}A${R} ${R} 0 0 1 14 ${BOTTOM}A${R} ${R} 0 0 1 14 ${TOP}Z`,
  right: `M14 ${TOP}A${R} ${R} 0 1 1 14 ${BOTTOM}A${R} ${R} 0 0 0 14 ${TOP}Z`,
};

export const formalName = (option) => (option && option.label) || NAMES[vennOf(option)] || '';

export function joinTypes(options) {
  return (options || [])
    .map((option) => ({ value: option.value, label: formalName(option), venn: vennOf(option) }))
    .filter((type) => type.venn)
    .sort((a, b) => ORDER[a.venn] - ORDER[b.venn]);
}

export const AS_OF = 'nearest_before';
const NO_AS_OF = ['cross', 'left_only', 'left_match'];

export const isAsOf = (pairs) => (pairs || []).some((pair) => pair && pair.op === AS_OF);
export const canAsOf = (how) => !NO_AS_OF.includes(how);

/** The pairs with as-of switched on (the last key is matched as-of) or off (every as-of key is matched by equality again). */
export function withAsOf(pairs, on) {
  const list = pairs || [];
  if (!on) return list.map((pair) => (pair && pair.op === AS_OF ? { ...pair, op: '=' } : pair));
  if (!list.length) return [{ left: null, right: null, op: AS_OF }];
  return list.map((pair, i) => (i === list.length - 1 ? { ...pair, op: AS_OF } : pair && pair.op === AS_OF ? { ...pair, op: '=' } : pair));
}

export function asOfLabel(ops) {
  const found = (ops || []).find((op) => op.value === AS_OF);
  return found && found.label && found.label.length <= 12 ? found.label : 'As-of';
}

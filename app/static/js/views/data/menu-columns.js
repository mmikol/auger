// The columns of the add menu (add-menu.js), pure; tests tests/verification/js/data-menu-columns.test.mjs.
//
//   columnCount(width, {least = 150, gap = 8, most = 5}) -> n   how many columns of at least `least` px fit
//   splitGroups(sizes, n) -> [[first, end], ...]   consecutive groups per column (min(n, groups) columns, none
//                          empty), so that the tallest column is as short as it can be; a group is never split
//   splitItems(count, n) -> [[first, end], ...]      a flat list (what a search found) in n columns of equal length
//
// Groups stay whole and in order, top to bottom and column after column, so the list scrolls down as one and every
// group, the last one too, sits whole in one column (CSS columns cut a group across two columns: .build/defects-units.md).

export function columnCount(width, { least = 150, gap = 8, most = 5 } = {}) {
  if (!(width > 0)) return 1;
  return Math.max(1, Math.min(most, Math.floor((width + gap) / (least + gap))));
}

export function splitGroups(sizes, n) {
  const count = sizes.length;
  if (!count) return [];
  const cols = Math.max(1, Math.min(n, count));
  const prefix = [0];
  for (const size of sizes) prefix.push(prefix[prefix.length - 1] + size);
  const sum = (i, j) => prefix[j] - prefix[i];
  // best[k][j]: the tallest column when the first j groups go into k columns; cut[k][j]: where the last column starts
  const best = Array.from({ length: cols + 1 }, () => new Array(count + 1).fill(Infinity));
  const cut = Array.from({ length: cols + 1 }, () => new Array(count + 1).fill(0));
  best[0][0] = 0;
  for (let k = 1; k <= cols; k++) {
    for (let j = k; j <= count; j++) {
      for (let i = k - 1; i < j; i++) {
        const tallest = Math.max(best[k - 1][i], sum(i, j));
        if (tallest < best[k][j]) { best[k][j] = tallest; cut[k][j] = i; }
      }
    }
  }
  const out = [];
  for (let j = count, k = cols; k > 0; k--) {
    const i = cut[k][j];
    out.unshift([i, j]);
    j = i;
  }
  return out;
}

export function splitItems(count, n) {
  if (!count) return [];
  const cols = Math.max(1, Math.min(n, count));
  const per = Math.ceil(count / cols);
  const out = [];
  for (let i = 0; i < count; i += per) out.push([i, Math.min(count, i + per)]);
  return out;
}

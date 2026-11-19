// The graph of one table's pipeline, as pure data: what its nodes and links are, and where they go. No DOM and
// no Preact, so it runs under `node --test`. The Flow view (flow.js) and the Map view draw the same graph.
//
//   pipeline(table, tables, {draft}) -> {nodes, links}
//       table    the selected table: {id, kind, inputs: [ids], steps: [{id, ...}]}
//       tables   every table of the EDA: [{id, inputs, at: [step id | 'start' | null per input]}]
//       draft    an index among the steps where a node that is being added is drawn; -1 = none
//     nodes  [{id, type, col, row, ...}]   left to right, in reading order
//       type 'input'   a table this one reads            id 'in:<n>'    {table: its id, slot: n}
//            'start'   where the rows come from          id 'start'     (a file, a join, a group by ...)
//            'step'    one step                          id = step id   {step, index}
//            'draft'   the node that is being added      id 'new'
//            'end'     the table as it stands            id 'end'
//            'output'  a table made from this one        id 'out:<table id>:<n>'   {table: its id, from: node id}
//     links  [{key, from, to, slot, count, add}]   add: where "+" on that link puts a node (an index among the
//            steps, or 'end'); null on links that are not part of the chain
//   The chain (start, steps, end) runs along row 0. Inputs stand in column 0, one per row. A table made from a
//   step hangs one column to the right of that step, from row 1 down; one made from the whole table stands
//   after the end.
//   chips: true (the Vertical layout, layout.js): the chain only, in column order; the tables read and made are
//     not nodes but lists on the chain node they belong to: start.inputs [{id: 'in:<n>', table, slot}] and
//     node.outputs [{id: 'out:<table id>:<n>', table, from}] (on start, a step or end). No links but the chain's.
//
//   place(graph, {dir, w, h, gapX, gapY, port, sizeOf}) -> {nodes: [{...node, x, y, w, h}], edges: [{...link, d, at}], bounds, positions}
//       Every node is w x h unless sizeOf(node) -> {w, h} says otherwise.
//       dir 'right' (default, the Horizontal layout): a column is as wide as its widest node, a row as tall as its
//       tallest, `gapX` between columns and `gapY` between rows. A link leaves the right side and enters the left
//       side `port` px under the top of a node (several inputs spread around it).
//       dir 'down' (the Vertical layout): the same graph turned: a node's column is its place along the links, top
//       to bottom, its row its lane, left to right. A rank (column) is as tall as its tallest node and `gapY` under
//       the one before; a lane (row) as wide as its widest node and `gapX` beside the one before; a node stands in
//       the middle of its lane. A link leaves the middle of the bottom and enters the middle of the top (several
//       inputs spread around it); `port` is not used.
//       `at` is the middle of a chain link: {x, y}. positions: {id: {x, y}} for arrow keys (canvas-layout.js
//       nearestInDirection).
//   chainOf(graph) -> [ids]   start, the steps (and the draft) and end, in order
//   SIZE                      the Flow view's node: {w, h, gapX, gapY, port}

export const SIZE = { w: 208, h: 60, gapX: 56, gapY: 20, port: 30 };

const SPREAD = 14;   // px between two links entering one node

export function pipeline(table, tables = [], { draft = -1, chips = false } = {}) {
  const nodes = [];
  const links = [];
  if (!table) return { nodes, links };
  const steps = table.steps || [];
  const inputs = table.inputs || [];
  const taken = new Map();   // column -> the next free row under the chain
  const free = (col, from = 1) => {
    const row = Math.max(from, taken.get(col) || 0);
    taken.set(col, row + 1);
    return row;
  };

  if (!chips) {
    inputs.forEach((id, slot) => {
      nodes.push({ id: `in:${slot}`, type: 'input', table: id, slot, col: 0, row: slot });
      links.push({ key: `in:${slot}`, from: `in:${slot}`, to: 'start', slot, count: inputs.length, add: null });
    });
  }

  let col = inputs.length && !chips ? 1 : 0;
  const chain = [{ id: 'start', type: 'start', col, row: 0 }];
  if (chips) chain[0].inputs = inputs.map((id, slot) => ({ id: `in:${slot}`, table: id, slot }));
  const at = draft >= 0 ? Math.min(draft, steps.length) : -1;
  steps.forEach((step, index) => {
    if (index === at) chain.push({ id: 'new', type: 'draft', col: ++col, row: 0 });
    chain.push({ id: step.id, type: 'step', step, index, col: ++col, row: 0 });
  });
  if (at === steps.length) chain.push({ id: 'new', type: 'draft', col: ++col, row: 0 });
  chain.push({ id: 'end', type: 'end', col: ++col, row: 0 });
  nodes.push(...chain);
  for (let i = 1; i < chain.length; i++) {
    const [a, b] = [chain[i - 1], chain[i]];
    const drafting = a.type === 'draft' || b.type === 'draft';
    links.push({ key: `chain:${b.id}`, from: a.id, to: b.id, slot: 0, count: 1, add: drafting ? null : b.type === 'end' ? 'end' : b.index });
  }

  // the tables made from this one: at a step, at the start, or from the whole table
  const colOf = new Map(chain.map((node) => [node.id, node.col]));
  const byChain = new Map(chain.map((node) => [node.id, node]));
  const last = colOf.get('end');
  let n = 0;
  for (const other of tables) {
    (other.inputs || []).forEach((input, i) => {
      if (input !== table.id || other.id === table.id) return;
      const anchor = other.at && other.at[i];
      const from = anchor && colOf.has(anchor) ? anchor : 'end';
      const id = `out:${other.id}:${n++}`;
      if (chips) {
        const holder = byChain.get(from);
        (holder.outputs || (holder.outputs = [])).push({ id, table: other.id, from });
        return;
      }
      const column = (from === 'end' ? last : colOf.get(from)) + 1;
      nodes.push({ id, type: 'output', table: other.id, from, col: column, row: free(column, from === 'end' ? 0 : 1) });
      links.push({ key: id, from, to: id, slot: 0, count: 1, add: null });
    });
  }
  return { nodes, links };
}

export const chainOf = (graph) => graph.nodes.filter((node) => ['start', 'step', 'draft', 'end'].includes(node.type)).map((node) => node.id);

const round = (v) => Math.round(v * 100) / 100;

export function place(graph, { dir = 'right', w = SIZE.w, h = SIZE.h, gapX = SIZE.gapX, gapY = SIZE.gapY, port = SIZE.port, sizeOf = null } = {}) {
  if (dir === 'down') return placeDown(graph, { w, h, gapX, gapY, sizeOf });
  const sized = graph.nodes.map((node) => ({ node, size: (sizeOf && sizeOf(node)) || { w, h } }));
  const widths = [];
  const heights = [];
  for (const { node, size } of sized) {
    widths[node.col] = Math.max(widths[node.col] || 0, size.w);
    heights[node.row] = Math.max(heights[node.row] || 0, size.h);
  }
  const xs = starts(widths, gapX, w);
  const ys = starts(heights, gapY, h);
  const nodes = sized.map(({ node, size }) => ({ ...node, x: xs[node.col], y: ys[node.row], w: size.w, h: size.h }));
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const edges = graph.links.filter((link) => byId.has(link.from) && byId.has(link.to))
    .map((link) => ({ ...link, ...linkRight(byId.get(link.from), byId.get(link.to), link, port) }));
  return finish(nodes, edges);
}

/** The curve of one link of the Horizontal layout between two placed nodes a -> b: {d, at} (at: the middle, where its
 *  "+" stands; null on a link that is no part of the chain). Also used while a node is dragged (arrange.js). */
export function linkRight(a, b, link, port = SIZE.port) {
  const hang = (node) => Math.min(port, node.h / 2);
  const x1 = a.x + a.w;
  const y1 = a.y + hang(a);
  const x2 = b.x;
  const y2 = b.y + hang(b) + (link.slot - (link.count - 1) / 2) * SPREAD;
  const bend = Math.max(24, Math.abs(x2 - x1) / 2);
  const d = y1 === y2
    ? `M ${round(x1)},${round(y1)} H ${round(x2)}`
    : `M ${round(x1)},${round(y1)} C ${round(x1 + bend)},${round(y1)} ${round(x2 - bend)},${round(y2)} ${round(x2)},${round(y2)}`;
  return { d, at: link.add === null ? null : { x: round((x1 + x2) / 2), y: round((y1 + y2) / 2) } };
}

/** {nodes, edges} -> the same with bounds and positions, as place() returns them. */
export const finished = (nodes, edges) => finish(nodes, edges);

/** Where each of `sizes` starts when they follow one another with `gap` between them (`least` for a gap in the list). */
function starts(sizes, gap, least) {
  const out = [];
  let at = 0;
  for (let i = 0; i < sizes.length; i++) {
    out.push(at);
    at += (sizes[i] || least) + gap;
  }
  return out;
}

function finish(nodes, edges) {
  const bounds = nodes.length ? {
    x: Math.min(...nodes.map((node) => node.x)), y: Math.min(...nodes.map((node) => node.y)),
    w: Math.max(...nodes.map((node) => node.x + node.w)) - Math.min(...nodes.map((node) => node.x)),
    h: Math.max(...nodes.map((node) => node.y + node.h)) - Math.min(...nodes.map((node) => node.y)),
  } : null;
  const positions = Object.fromEntries(nodes.map((node) => [node.id, { x: node.x, y: node.y }]));
  return { nodes, edges, bounds, positions };
}

/** place() with dir 'down': ranks (a node's col) top to bottom, lanes (its row) left to right, nodes in the middle of
 *  their lane, links from the middle of the bottom to the middle of the top. */
function placeDown(graph, { w, h, gapX, gapY, sizeOf }) {
  const sized = graph.nodes.map((node) => ({ node, size: (sizeOf && sizeOf(node)) || { w, h } }));
  const lanes = [];
  const ranks = [];
  for (const { node, size } of sized) {
    lanes[node.row] = Math.max(lanes[node.row] || 0, size.w);
    ranks[node.col] = Math.max(ranks[node.col] || 0, size.h);
  }
  const xs = starts(lanes, gapX, w);
  const ys = starts(ranks, gapY, h);
  const nodes = sized.map(({ node, size }) => ({ ...node, x: xs[node.row] + ((lanes[node.row] || size.w) - size.w) / 2, y: ys[node.col], w: size.w, h: size.h }));
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const edges = graph.links.filter((link) => byId.has(link.from) && byId.has(link.to)).map((link) => {
    const a = byId.get(link.from);
    const b = byId.get(link.to);
    const x1 = a.x + a.w / 2;
    const y1 = a.y + a.h;
    const x2 = b.x + b.w / 2 + (link.slot - (link.count - 1) / 2) * SPREAD;
    const y2 = b.y;
    const bend = Math.max(24, Math.abs(y2 - y1) / 2);
    const d = x1 === x2
      ? `M ${round(x1)},${round(y1)} V ${round(y2)}`
      : `M ${round(x1)},${round(y1)} C ${round(x1)},${round(y1 + bend)} ${round(x2)},${round(y2 - bend)} ${round(x2)},${round(y2)}`;
    return { ...link, d, at: link.add === null ? null : { x: round((x1 + x2) / 2), y: round((y1 + y2) / 2) } };
  });
  return finish(nodes, edges);
}

/** The rows leaving every node of the chain, from GET steps/effects.
 *    flowRows(table, effects) -> {start, after: {step id: rows | null}, dim: [step ids]}
 *  start: the rows before the first step. A step that is off passes the rows on; the step that fails and every
 *  step after it have no count; the steps after the failing one, and the ones the server skipped, are `dim`. */
export function flowRows(table, effects = null) {
  const steps = (table && table.steps) || [];
  const told = (effects && effects.effects) || {};
  const failing = table && table.error ? table.error.step_id : null;
  const skipped = (table && table.skipped_steps) || [];
  let rows = steps.length ? (told[steps[0].id] || {}).rows_before : table ? table.rows : null;
  if (rows === undefined) rows = null;
  const out = { start: rows, after: {}, dim: [] };
  let broken = false;
  for (const step of steps) {
    const effect = told[step.id];
    if (effect && step.enabled !== false && Number.isFinite(effect.rows_after)) rows = effect.rows_after;
    out.after[step.id] = broken || step.id === failing || step.op === 'view' ? null : rows;
    if (broken || skipped.includes(step.id)) out.dim.push(step.id);
    if (step.id === failing) broken = true;
  }
  return out;
}

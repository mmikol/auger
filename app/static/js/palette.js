// Command palette (SPEC 12.5): Cmd/Ctrl+K, at most 8 rows, grouped Do / Go to / Find value / Recent.
// This module is the shell: it owns the dialog, the matching and the ranking. What can be done comes from
// providers that the shell and the views register.
//
//   registerProvider({id, actions, search}) -> off
//       actions() -> Action[]                    everything this provider can do right now (called when the
//                                                palette opens and on every keystroke; keep it cheap)
//       search(query, signal) -> Promise<Action[]>   optional: things found in the data for this text
//   Action = {id, title, group: 'do' | 'goto' | 'find', run, hint, icon, keys, synonyms: [text], selection}
//       selection: true marks an action about the current selection; those lead when nothing is typed.
//   openPalette(query = '') / closePalette()
//   <Palette />                                   mounted once by the shell
//
// Matching understands the words of other tools: merge / vlookup find "Join", append / stack find "Union",
// summarize / aggregate find "Group by", melt finds "Unpivot", distinct finds "Deduplicate". An action's own
// `synonyms` are matched too. Pure parts (unit-tested): fuzzyScore, expandQuery, rankActions.

import { html, cx, uid, useEffect, useLayoutEffect, useMemo, useRef, useState } from './lib.js';
import { createStore, useStore } from './store.js';
import { Icon, Kbd } from './ui/index.js';

const MAX_ROWS = 8;
const GROUPS = [['do', 'Do'], ['goto', 'Go to'], ['find', 'Find value'], ['recent', 'Recent']];
const EMPTY_QUOTA = { do: 4, goto: 2, recent: 2 };
const JARGON = {
  merge: ['join'], vlookup: ['join'], lookup: ['join'], xlookup: ['join'],
  append: ['union'], stack: ['union'], 'union all': ['union'],
  summarize: ['group by'], groupby: ['group by'], aggregate: ['group by'], subtotal: ['group by'],
  melt: ['unpivot'], 'wide to long': ['unpivot'], crosstab: ['pivot'],
  dedupe: ['deduplicate'], distinct: ['deduplicate'], where: ['filter'], 'order by': ['sort'], null: ['fill nulls'], blank: ['fill nulls'],
};

const providers = new Set();
const recent = [];
const palette = createStore({ open: false, query: '' });

export function registerProvider(provider) {
  providers.add(provider);
  return () => providers.delete(provider);
}
export const openPalette = (query = '') => palette.set({ open: true, query });
export const closePalette = () => palette.set({ open: false, query: '' });

/** 0 = no match; otherwise higher is better: whole text, start of text, start of a word, inside, letters in order. */
export function fuzzyScore(query, text) {
  const q = String(query || '').trim().toLowerCase();
  const t = String(text || '').toLowerCase();
  if (!q || !t) return 0;
  const at = t.indexOf(q);
  if (at === 0) return q.length === t.length ? 100 : 90;
  if (at > 0) return /[\s\-_/.(]/.test(t[at - 1]) ? 80 : 60;
  const words = q.split(/\s+/);
  if (words.length > 1) {
    const scores = words.map((word) => fuzzyScore(word, t));
    return scores.every((score) => score > 0) ? Math.min(...scores) * 0.9 : 0;
  }
  if (q.length < 2) return 0;
  let from = 0;
  let first = -1;
  for (const ch of q) {
    const found = t.indexOf(ch, from);
    if (found < 0) return 0;
    if (first < 0) first = found;
    from = found + 1;
  }
  const spread = from - first - q.length;
  return spread > q.length * 2 ? 0 : Math.max(10, 40 - spread * 3);
}

/** The query plus what its jargon means here: 'vlook' -> ['vlook', 'join']. */
export function expandQuery(query) {
  const q = String(query || '').trim().toLowerCase();
  const out = [q];
  for (const [term, meanings] of Object.entries(JARGON)) {
    if (q === term || (q.length >= 3 && term.startsWith(q))) out.push(...meanings);
    else if (q.startsWith(`${term} `)) out.push(...meanings.map((meaning) => meaning + q.slice(term.length)));
  }
  return [...new Set(out)].filter(Boolean);
}

function scoreAction(action, queries) {
  let best = 0;
  queries.forEach((q, i) => {
    const weight = i === 0 ? 1 : 0.95;
    best = Math.max(best, fuzzyScore(q, action.title) * weight);
    for (const synonym of action.synonyms || []) best = Math.max(best, fuzzyScore(q, synonym) * weight * 0.9);
  });
  return best;
}

/** The rows to show, at most 8, in display order. Each row is {action, group}. */
export function rankActions(query, actions, recentIds = [], found = []) {
  const q = String(query || '').trim();
  const order = (rows) => GROUPS.flatMap(([group]) => rows.filter((row) => row.group === group));
  if (!q) {
    const lists = {
      do: actions.filter((a) => a.group === 'do' && a.selection),
      goto: actions.filter((a) => a.group === 'goto'),
      recent: recentIds.map((id) => actions.find((a) => a.id === id)).filter(Boolean),
    };
    if (!lists.do.length) lists.do = actions.filter((a) => a.group === 'do');
    const rows = [];
    const take = (group, limit) => {
      for (const action of lists[group]) {
        if (rows.length >= MAX_ROWS || limit <= 0) break;
        if (rows.some((row) => row.action.id === action.id)) continue;
        rows.push({ action, group });
        limit -= 1;
      }
    };
    for (const group of ['do', 'recent', 'goto']) take(group, EMPTY_QUOTA[group]);
    for (const group of ['do', 'goto', 'recent']) take(group, MAX_ROWS);
    return order(rows);
  }
  const queries = expandQuery(q);
  const scored = actions
    .map((action, index) => ({ action, group: action.group, index, score: scoreAction(action, queries) * (recentIds.includes(action.id) ? 1.1 : 1) }))
    .filter((row) => row.score > 0);
  found.forEach((action, index) => scored.push({ action, group: 'find', index, score: 55 - index }));
  scored.sort((a, b) => b.score - a.score || a.index - b.index);
  // a word match is never drowned by letters that merely appear in order
  const worded = scored.length && scored[0].score >= 80 ? scored.filter((row) => row.score > 40 * 1.1) : scored;
  return order(worded.slice(0, MAX_ROWS));
}

function collect() {
  const all = [];
  for (const provider of providers) if (provider.actions) all.push(...provider.actions());
  return all;
}

function run(action) {
  closePalette();
  const at = recent.indexOf(action.id);
  if (at >= 0) recent.splice(at, 1);
  recent.unshift(action.id);
  recent.length = Math.min(recent.length, 6);
  action.run();
}

export function Palette() {
  const { open, query } = useStore((s) => s, palette);
  const ref = useRef(null);
  const listId = useMemo(() => uid('pal'), []);
  const [active, setActive] = useState(0);
  const [found, setFound] = useState({ query: '', rows: [] });

  useLayoutEffect(() => {
    const el = ref.current;
    if (open && !el.open) el.showModal();
    else if (!open && el.open) el.close();
  }, [open]);

  useEffect(() => {
    const text = query.trim();
    if (!open || text.length < 2) return undefined;
    const ctrl = new AbortController();
    const timer = setTimeout(async () => {
      const searching = [...providers].filter((p) => p.search);
      const results = await Promise.allSettled(searching.map((p) => Promise.resolve().then(() => p.search(text, ctrl.signal))));
      if (!ctrl.signal.aborted) setFound({ query: text, rows: results.flatMap((r) => (r.status === 'fulfilled' ? r.value || [] : [])) });
    }, 200);
    return () => { clearTimeout(timer); ctrl.abort(); };
  }, [open, query]);

  const rows = useMemo(
    () => (open ? rankActions(query, collect(), recent, found.query === query.trim() ? found.rows : []) : []),
    [open, query, found],
  );
  useEffect(() => setActive(0), [query, open]);

  const keyDown = (event) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      if (rows.length) setActive((active + (event.key === 'ArrowDown' ? 1 : rows.length - 1)) % rows.length);
    } else if (event.key === 'Enter' && rows[active]) {
      event.preventDefault();
      run(rows[active].action);
    }
  };

  let lastGroup = null;
  // The browser tells of a close a moment after it happened. By then the palette may be open again (Escape,
  // then Cmd/Ctrl+K at once): only a dialog that is really closed closes the palette.
  return html`<dialog ref=${ref} class="palette" aria-label="Command palette"
    onCancel=${(event) => { event.preventDefault(); closePalette(); }} onClose=${() => { if (open && !ref.current.open) closePalette(); }}
    onClick=${(event) => { if (event.target === event.currentTarget) closePalette(); }}>
    ${open && html`
      <div class="palette-input">
        <${Icon} name="search" />
        <input type="text" role="combobox" aria-expanded="true" aria-controls=${listId} aria-autocomplete="list" autofocus
          aria-activedescendant=${rows[active] ? `${listId}-${active}` : undefined} aria-label="Command, table or value"
          placeholder="Search" autocomplete="off" spellcheck=${false} value=${query}
          onInput=${(event) => palette.set({ query: event.target.value })} onKeyDown=${keyDown} />
        <${Kbd} keys="escape" />
      </div>
      <div class="palette-list" role="listbox" id=${listId} aria-label="Results">
        ${rows.map(({ action, group }, i) => {
          const heading = group !== lastGroup ? GROUPS.find(([id]) => id === group)[1] : null;
          lastGroup = group;
          return html`
            ${heading && html`<div class="palette-group section-title" role="presentation">${heading}</div>`}
            <div id=${`${listId}-${i}`} role="option" aria-selected=${i === active ? 'true' : 'false'} class=${cx('palette-row', i === active && 'is-active')}
              onPointerMove=${() => setActive(i)} onClick=${() => run(action)}>
              <${Icon} name=${action.icon || (group === 'find' ? 'search' : group === 'goto' ? 'arrow-right' : 'bolt')} />
              <span class="palette-title">${action.title}</span>
              <span class="palette-hint">${action.hint}</span>
              ${action.keys && html`<${Kbd} keys=${action.keys} />`}
            </div>`;
        })}
        ${!rows.length && html`<div class="palette-empty">${query.trim() ? 'No match' : 'Nothing yet'}</div>`}
      </div>`}
  </dialog>`;
}

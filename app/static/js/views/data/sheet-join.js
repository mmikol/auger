// The Join sheet (SPEC 12.2, 7, 14). Owner: builder "sheets".
//
//   <JoinSheet tableId left right on editId onClose />      openSheet('join', {left, right?, on?, editId?})
//     left     the table to start from (the selected table when missing)
//     right    the table to add columns from (asked in the sheet when missing)
//     on       [{left, right}] column pairs to start with; otherwise the first answer of POST C/join/suggest
//              is filled in
//     editId   an existing join table to change instead of adding one (its settings fill the sheet)
//
// The two tables with Swap between them, the pairs of key columns ([column] = [column]), the join type (a row
// of Venn buttons with the rows each gives, venn.js; as-of is the switch at its end), exact or loose matching, the columns to bring in, and the numbers of POST C/join/preview (lane
// join, 250 ms after the last change): rows, matched, not matched, blank keys and keys that repeat on each
// side, the size of the result, and the keys that found no match.
// Apply: addTable('join', [left, right], {on, how, match, take}) or changeTable(editId, ...).

import { html, cx, useEffect, useRef, useState } from '../../lib.js';
import { formatCount, plural } from '../../format.js';
import { Button, Checkbox, Combobox, EmptyState, IconButton, ProgressLine, Segmented, Select, TextField } from '../../ui/index.js';
import { addTable, changeTable } from './actions.js';
import { useColumns, useJoinPairs, useJoinPreview, useTable, useTables } from './queries.js';
import {
  PreviewTable, SheetDialog, SheetError, SheetFooter, columnOptions, fieldOf, joinBody, joinFacts, joinResult, pairsOf, swapJoin, takeFor,
  useApply, useDebounced, useKind,
} from './sheets.js';
import { JoinTypePicker } from './venn.js';
import { asOfLabel, canAsOf, isAsOf, withAsOf } from './venn-logic.js';

// The join types when the catalog has not answered yet (venn-logic.js names them).
const HOWS = ['inner', 'left', 'right', 'full', 'left_only', 'left_match', 'cross'].map((value) => ({ value }));
const NO_ADDED = ['left_only', 'left_match'];
const ONE_ROW = ['cross', 'left_only', 'left_match'];
const opOf = (pair) => pair.op || '=';
const MATCHES = [{ value: 'exact', label: 'Exact' }, { value: 'loose', label: 'Normalized' }];
const EMPTY_PAIR = { left: null, right: null };
const keyText = (key) => key.map((part) => (part === null || part === '' ? 'blank' : part)).join(' + ');

function start({ tableId, left, right, on, editing }) {
  if (editing) {
    const p = editing.params;
    return {
      left: editing.inputs[0], right: editing.inputs[1], pairs: p.on || [], how: p.how || 'left', match: p.match || 'exact', take: p.take || null,
      one: p.one === true ? 'first' : p.one || 'all', prefix: p.prefix || '',
    };
  }
  return { left: left || tableId, right: right || null, pairs: on && on.length ? on : [], how: 'left', match: 'exact', take: null, one: 'all', prefix: '' };
}

export function JoinSheet({ tableId, left, right, on, editId, onClose }) {
  const tables = useTables();
  const editing = useTable(editId);
  const [form, setForm] = useState(() => start({ tableId, left, right, on, editing }));
  const [own, setOwn] = useState(() => form.pairs.length > 0);
  const { busy, error, run } = useApply(onClose);
  const leftColumns = useColumns(form.left);
  const rightColumns = useColumns(form.right);
  const set = (patch) => setForm((now) => ({ ...now, ...patch }));

  // Until the user picks key columns, the first pair the server finds for these two tables fills them in.
  const found = useJoinPairs(own ? null : form.left, own ? null : form.right);
  const suggested = found.data && !found.stale && !own ? found.data.pairs : null;
  const filled = useRef(null);
  useEffect(() => {
    const pair = `${form.left} ${form.right}`;
    if (!suggested || filled.current === pair) return;
    filled.current = pair;
    const pairs = pairsOf(suggested[0]);
    set({ pairs: pairs.length ? pairs : [EMPTY_PAIR] });
  }, [suggested, form.left, form.right]);

  const setPairs = (pairs) => { setOwn(true); set({ pairs }); };
  const setTable = (side, id) => { setOwn(false); filled.current = null; set({ [side]: id, pairs: [], take: null }); };
  const swap = () => { setOwn(true); setForm(swapJoin); };

  const kind = useKind('join');
  const ops = fieldOf(kind, 'on').ops || [];
  const oneField = fieldOf(kind, 'one');
  const prefixField = fieldOf(kind, 'prefix');
  const body = joinBody(form);
  const asked = useDebounced(body);
  const report = useJoinPreview(asked);
  const preview = asked && report.data ? report.data : null;
  const waiting = !!body && (report.loading || JSON.stringify(asked) !== JSON.stringify(body));

  const keys = form.pairs.map((pair) => pair.right);
  const offered = (rightColumns || []).map((column) => column.name).filter((name) => !keys.includes(name));
  const ticked = form.take === null ? offered : form.take;
  const tick = (name, on_) => set({ take: takeFor(offered, on_ ? [...ticked, name] : ticked.filter((item) => item !== name)) });

  const apply = () => {
    if (!body || busy) return;
    const params = { on: body.on, how: body.how, match: body.match, take: body.take, one: body.one || 'all', prefix: body.prefix || null };
    run(() => (editId
      ? changeTable(editId, { inputs: [body.left, body.right], params }, { inline: true })
      : addTable('join', [body.left, body.right], params, { inline: true })));
  };
  const others = (skip) => tables.filter((table) => table.id !== skip && table.id !== editId).map((table) => ({ value: table.id, label: table.name }));

  return html`<${SheetDialog} size="xl" title=${editId && editing ? `Join: ${editing.name}` : 'Join'}
      onClose=${onClose} onConfirm=${apply}
      footer=${html`<${SheetFooter} onClose=${onClose} onApply=${apply} busy=${busy} disabled=${!body} label=${editId ? 'Apply' : 'Join'} />`}>
    <div class="ds-join">
      <section class="ds-setup" aria-label="Join">
        <div class="ds-sentence">
          <${Select} options=${others(form.right)} value=${form.left} label="Left table" onChange=${(id) => setTable('left', id)} />
          <${IconButton} size="sm" icon="swap" label="Swap" disabled=${!form.right} onClick=${swap} />
          <${Select} options=${others(form.left)} value=${form.right} placeholder="Table" label="Right table"
            onChange=${(id) => setTable('right', id)} />
        </div>
        ${form.right && form.how !== 'cross' && html`<div class="ds-pairs">
          ${form.pairs.map((pair, i) => html`<div class="ds-pair" key=${i}>
            <${Combobox} options=${columnOptions(leftColumns)} value=${pair.left} placeholder="Column"
              label=${`Key ${i + 1} left`} onChange=${(name) => setPairs(form.pairs.map((item, at) => (at === i ? { ...item, left: name } : item)))} />
            ${ops.length > 1
              ? html`<${Select} size="sm" class="ds-pair-op" options=${ops} value=${opOf(pair)} label=${`Key ${i + 1} operator`}
                  onChange=${(op) => setPairs(form.pairs.map((item, at) => (at === i ? { ...item, op } : item)))} />`
              : html`<span aria-hidden="true">=</span>`}
            <${Combobox} options=${columnOptions(rightColumns)} value=${pair.right} placeholder="Column"
              label=${`Key ${i + 1} right`} onChange=${(name) => setPairs(form.pairs.map((item, at) => (at === i ? { ...item, right: name } : item)))} />
            ${form.pairs.length > 1 && html`<${IconButton} size="sm" icon="close" label=${`Remove key ${i + 1}`} onClick=${() => setPairs(form.pairs.filter((_, at) => at !== i))} />`}
          </div>`)}
          <div class="ds-pair-more">
            <${Button} size="sm" variant="ghost" icon="plus" onClick=${() => setPairs([...form.pairs, EMPTY_PAIR])}>Key<//>
          </div>
        </div>`}

        <div class="ds-line">
          <span class="ds-label">${fieldOf(kind, 'how').label || 'Join type'}</span>
          <${JoinTypePicker} options=${fieldOf(kind, 'how').options || HOWS} value=${form.how} label=${fieldOf(kind, 'how').label || 'Join type'}
            onChange=${(how) => set({ how, pairs: canAsOf(how) ? form.pairs : withAsOf(form.pairs, false) })}
            counts=${preview ? preview.result_rows_by_how : null} asOf=${isAsOf(form.pairs)} asOfLabel=${asOfLabel(ops)}
            onAsOf=${form.right && ops.length > 1 ? (on_) => setPairs(withAsOf(form.pairs, on_)) : null} />
        </div>

        <div class="ds-line">
          <span class="ds-label">${fieldOf(kind, 'match').label || 'Key match'}</span>
          <${Segmented} size="sm" label=${fieldOf(kind, 'match').label || 'Key match'} value=${form.match} onChange=${(match) => set({ match })}
            options=${fieldOf(kind, 'match').options || MATCHES} />
        </div>

        ${!ONE_ROW.includes(form.how) && !isAsOf(form.pairs) && oneField.options && html`<div class="ds-line">
          <span class="ds-label">${oneField.label}</span>
          <${Segmented} size="sm" label=${oneField.label} value=${form.one} onChange=${(one) => set({ one })} options=${oneField.options} />
        </div>`}
        ${!NO_ADDED.includes(form.how) && prefixField.label && html`<div class="ds-line">
          <span class="ds-label">${prefixField.label}</span>
          <${TextField} size="sm" value=${form.prefix} onChange=${(prefix) => set({ prefix })} label=${prefixField.label} />
        </div>`}

        ${form.right && !NO_ADDED.includes(form.how) && offered.length > 0 && html`<fieldset class="ds-take">
          <legend class="ds-label">${fieldOf(kind, 'take').label || 'Right columns'}
            <button type="button" class="ui-link" onClick=${() => set({ take: null })}>All</button>
            <button type="button" class="ui-link" onClick=${() => set({ take: [] })}>None</button>
          </legend>
          <div class="ds-take-list">
            ${offered.map((name) => html`<${Checkbox} key=${name} checked=${ticked.includes(name)} onChange=${(on_) => tick(name, on_)}>${name}<//>`)}
          </div>
        </fieldset>`}
      </section>

      <section class="ds-report" aria-label="Match">
        <${ProgressLine} active=${waiting} />
        ${!body && html`<${EmptyState} compact icon="join" title=${form.right ? 'Keys' : 'Right table'} />`}
        ${body && report.error && !waiting && html`<${SheetError} error=${report.error} />`}
        ${body && preview && !(report.error && !waiting) && html`<${MatchReport} preview=${preview} stale=${waiting || report.stale} />`}
      </section>
    </div>
    <${SheetError} error=${error} />
    ${body && preview && preview.sample_columns && html`<section class="ds-sample" aria-label="Rows">
      <h3 class="section-title">Rows 1-${formatCount(preview.sample.length)}</h3>
      <${PreviewTable} columns=${preview.sample_columns} rows=${preview.sample} stale=${waiting || report.stale} />
    </section>`}
  <//>`;
}

function MatchReport({ preview, stale }) {
  const result = joinResult(preview);
  return html`<div class=${cx('ds-report-body', stale && 'is-stale')}>
    <table class="ds-table ds-facts" aria-label="Rows matched">
      <thead><tr><th scope="col"></th><th scope="col" class="num">${preview.left.name}</th><th scope="col" class="num">${preview.right.name}</th></tr></thead>
      <tbody>${joinFacts(preview).slice(0, preview.plain ? 3 : 5).map((fact) => html`<tr key=${fact.label}>
        <th scope="row">${fact.label}</th><td class="num">${formatCount(fact.left)}</td><td class="num">${formatCount(fact.right)}</td>
      </tr>`)}</tbody>
    </table>
    <p class="ds-result">Result <b>${plural(result.rows, 'row')} × ${plural(result.columns, 'column')}</b>
      ${result.change !== 0 && html` <span class="num">${result.change > 0 ? '+' : '−'}${formatCount(Math.abs(result.change))}</span>`}</p>
    <${Unmatched} side=${preview.left} />
    <${Unmatched} side=${preview.right} />
  </div>`;
}

function Unmatched({ side }) {
  if (!side.unmatched || !side.unmatched.length) return null;
  const more = side.unmatched_keys > side.unmatched.length;
  return html`<details class="ds-unmatched">
    <summary>${side.name}: ${plural(side.unmatched_keys, 'key')} unmatched${more ? ` (top ${side.unmatched.length})` : ''}</summary>
    <table class="ds-table">
      <thead><tr><th scope="col">${side.key.join(' + ')}</th><th scope="col" class="num">Rows</th></tr></thead>
      <tbody>${side.unmatched.map((entry, i) => html`<tr key=${i}>
        <td>${keyText(entry.key)}</td>
        <td class="num">${formatCount(entry.rows)}</td>
      </tr>`)}</tbody>
    </table>
  </details>`;
}

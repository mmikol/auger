// The Metric display board (SPEC 45, view type "metric"): one or more numbers worked out over the rows that flow into
// the node, each a card of a grid as wide as the room: its name small, its value large, nothing else. The values
// come from POST C/nodes/{id}/metric at the board's step, one query for every card; a card that cannot be worked out
// shows its one-line error in place of the value, the others their values. Formats follow metric-logic.js (the
// browser's digits and separators); a card's menu copies its value.
//
// Edit (the bar) opens the list of metrics under the cards: per metric its name, Aggregation | Formula, the
// aggregation (the list a Group by offers: the catalog's "numbers" of the Metric view) and its column and what it
// needs besides, a condition (Where…, a formula that holds for the rows counted), or the formula over aggregates,
// and the format. Rows are reordered by dragging
// their grip (or Alt+Up / Alt+Down on it), duplicated and removed from their menu; Add puts a new one at the end.
// Formula and condition boxes are the app's formula editor (functions.js FormulaBox).
//
// Selectors: .bd-metric[data-ready]; .mt-grid; article.mt-card[data-id][data-name] (.is-error .is-blank); .mt-label;
// .mt-value[data-value]; .mt-error; .mt-card-menu ([data-act=copy-value] in its menu); [data-act=edit-metrics];
// [data-act=metric-add | metric-add-formula]; .mt-editor; li.mt-row[data-id] (.is-dragging .is-over); .mt-grip;
// .mt-row-menu ([data-act=metric-duplicate | metric-remove | metric-up | metric-down]); .mt-name; .mt-kind; .mt-agg;
// .mt-col; .mt-where; .mt-formula; .mt-style; .mt-decimals; .mt-currency.

import { html, cx, useEffect, useMemo, useRef, useState } from '../../lib.js';
import { useStore } from '../../store.js';
import { LIMITS, limitSaid } from '../../limits.js';
import {
  Button, Combobox, Field, IconButton, Menu, MenuItem, NumberField, ProgressLine, Segmented, Select, TextField, toast,
} from '../../ui/index.js';
import { useCatalog, useColumns } from './queries.js';
import { registerBoard } from './boards.js';
import { BoardNote, columnChoices, isNumber, useBoardRead, useSpec } from './board-parts.js';
import { aggNeeds } from './form-logic.js';
import { Extra } from './table-form.js';
import { FormulaBox } from './functions.js';
import { columnCurrency } from './locale-forms.js';
import {
  STYLES, copyText, duplicateMetric, fillSpec, metricSummary, metricText, moveMetric, names, newMetric, setKind, startSpec,
} from './metric-logic.js';

const KINDS = [{ value: 'agg', label: 'Aggregation' }, { value: 'formula', label: 'Formula' }];
const EXTRA_KEYS = ['p', 'weight', 'by', 'with', 'sep'];
const READ_AFTER = 300;   // ms: the cards are read again this long after the last change of the list
const EDIT_HEIGHT = 440;  // px: the least height of a node while its list of metrics is open (the cards and two rows)

const kindOf = (metric) => (metric && typeof metric.formula === 'string' ? 'formula' : 'agg');

/** The spec as it is read: the same object for 300 ms after the last change, so typing does not ask on every key. */
function useSettled(spec) {
  const [settled, setSettled] = useState(spec);
  const key = JSON.stringify(spec);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(spec), READ_AFTER);
    return () => clearTimeout(timer);
  }, [key]);
  return settled;
}

function useNumbers() {
  const catalog = useCatalog().data;
  const entry = catalog && (catalog.views || []).find((view) => view.params && view.params.type === 'metric');
  return (entry && entry.numbers) || [];
}

/** The currency a card's money format shows: the one typed, else the column's own, else none (never a "$"). */
function useCurrency(tableId) {
  const steps = useStore((s) => ((s.recipe && s.recipe.nodes[tableId]) || { steps: [] }).steps);
  return (metric, columns) => (metric.format && metric.format.currency) || columnCurrency(steps, columns, metric.col) || null;
}

function Card({ metric, answer, pending, columns, currencyOf }) {
  const name = answer ? answer.name : '';
  const error = answer ? answer.error : null;
  const value = answer ? answer.value : null;
  const blank = !pending && !error && (value === null || value === undefined);
  const text = pending ? '' : blank ? 'Null' : error ? '' : metricText(value, answer && answer.family, metric.format, { currency: currencyOf(metric, columns) });
  const copy = () => navigator.clipboard.writeText(copyText(value, answer && answer.family))
    .then(() => toast('Copied'), () => toast('Not copied', { kind: 'warn' }));
  return html`<article class=${cx('mt-card', error && 'is-error', blank && 'is-blank')} data-id=${metric.id} data-name=${name}
      aria-label=${error ? `${name}: ${error}` : `${name}: ${text}`}>
    <div class="mt-label" title=${name}>${name}</div>
    ${error
      ? html`<div class="mt-error" role="alert" title=${error}>${error}</div>`
      : html`<div class="mt-value" data-value=${blank ? '' : String(value)} title=${text}>${text}</div>`}
    ${!pending && !error && !blank && html`<${Menu} class="mt-menu" label=${`${name}: menu`}
        trigger=${(props) => html`<${IconButton} size="sm" icon="more" label="Menu" class="mt-card-menu" tip=${false} ...${props} />`}>
      <${MenuItem} icon="copy" data-act="copy-value" onSelect=${copy}>Copy value<//>
    <//>`}
  </article>`;
}

/** A metric's aggregation, its column and what it needs besides, or its formula; its condition; its format. */
function MetricRow({ metric, n, count, numbers, columns, tableId, placeholder, onChange, onMove, onDuplicate, onRemove, drag }) {
  const kind = kindOf(metric);
  const needs = kind === 'agg' ? aggNeeds(metric.agg, numbers) : null;
  const [where, setWhere] = useState(false);   // the condition box, open before anything is typed in it
  const label = `Metric ${n}`;
  const set = (patch) => {
    const next = { ...metric, ...patch };
    for (const key of Object.keys(patch)) if (patch[key] === undefined || patch[key] === null || patch[key] === '') delete next[key];
    onChange(next);
  };
  const pick = (agg) => {
    const now = aggNeeds(agg, numbers);
    const column = columns.find((item) => item.name === metric.col);
    const next = { ...metric, agg };
    if (!now.column || (now.numbers && column && !isNumber(column))) delete next.col;
    for (const key of EXTRA_KEYS) if (!now.fields.some((field) => field.name === key)) delete next[key];
    for (const field of now.fields) if (next[field.name] === undefined && field.default !== undefined) next[field.name] = field.default;
    onChange(next);
  };
  const format = metric.format || {};
  const setFormat = (patch) => {
    const next = { ...format, ...patch };
    for (const key of Object.keys(next)) if (next[key] === null || next[key] === undefined || next[key] === '') delete next[key];
    if (!next.style) next.style = 'number';
    set({ format: next.style === 'number' && Object.keys(next).length === 1 ? undefined : next });
  };
  const gripKey = (event) => {
    const by = { ArrowUp: -1, ArrowDown: 1 }[event.key];
    if (!by || !event.altKey) return;
    event.preventDefault();
    onMove(n - 1 + by);
  };
  return html`<li class=${cx('mt-row', drag.from === n - 1 && 'is-dragging', drag.over === n - 1 && drag.from !== n - 1 && 'is-over')} data-id=${metric.id}
      role="group" aria-label=${label}>
    <div class="mt-line">
      <span class="mt-grip" tabIndex=${0} role="button" aria-label=${`${label}: move (Alt+Up, Alt+Down)`} data-tip="Drag"
        onPointerDown=${(event) => drag.grip(event, n - 1)} onKeyDown=${gripKey}>⠿</span>
      <${TextField} size="sm" class="mt-name" value=${metric.name || ''} placeholder=${placeholder} label=${`${label}: name`}
        maxlength=${LIMITS.NAME_TABLE_CHARS} onChange=${(name) => set({ name })} />
      <${Segmented} size="sm" class="mt-kind" label=${`${label}: kind`} options=${KINDS} value=${kind} onChange=${(next) => onChange(setKind(metric, next))} />
      <${Menu} class="mt-row-pop" label=${`${label}: menu`}
          trigger=${(props) => html`<${IconButton} size="sm" icon="more" label=${`${label}: menu`} class="mt-row-menu" tip=${false} ...${props} />`}>
        <${MenuItem} icon="copy" data-act="metric-duplicate" disabled=${count >= LIMITS.METRIC_CARDS} onSelect=${onDuplicate}>Duplicate<//>
        <${MenuItem} icon="arrow-up" data-act="metric-up" keys="alt+up" disabled=${n === 1} onSelect=${() => onMove(n - 2)}>Move up<//>
        <${MenuItem} icon="arrow-down" data-act="metric-down" keys="alt+down" disabled=${n === count} onSelect=${() => onMove(n)}>Move down<//>
        <${MenuItem} icon="trash" danger data-act="metric-remove" onSelect=${onRemove}>Remove<//>
      <//>
    </div>
    ${kind === 'agg'
      ? html`<div class="mt-line">
          <${Select} size="sm" class="mt-agg" options=${numbers} value=${metric.agg} label=${`${label}: aggregation`} onChange=${pick} />
          ${needs.column && html`<${Combobox} size="sm" class="mt-col" options=${columnChoices(columns, needs.numbers ? isNumber : null)} value=${metric.col || null}
            placeholder="Column" label=${`${label}: column`} onChange=${(col) => set({ col })} />`}
          ${needs.fields.map((field) => html`<${Extra} key=${field.name} field=${field} value=${metric[field.name]} columns=${columns} n=${n} what="Metric"
            onChange=${(value) => set({ [field.name]: value })} />`)}
        </div>
        ${where || metric.where
          ? html`<div class="mt-line mt-where">
              <${Field} label="Where">
                <${FormulaBox} value=${metric.where || ''} onChange=${(text) => set({ where: text })} columns=${columns} label=${`${label}: where`} rows=${1}
                  placeholder="Condition" />
              <//>
              <button type="button" class="ui-link" data-act="metric-every-row" onClick=${() => { setWhere(false); set({ where: null }); }}>Every row</button>
            </div>`
          : html`<div class="mt-line"><button type="button" class="ui-link" data-act="metric-where" onClick=${() => setWhere(true)}>Where…</button></div>`}`
      : html`<div class="mt-line mt-formula">
          <${Field} label="Formula">
            <${FormulaBox} value=${metric.formula || ''} onChange=${(formula) => onChange({ ...metric, formula })} columns=${columns}
              label=${`${label}: formula`} rows=${2} placeholder="sum(x) / count(DISTINCT y)" />
          <//>
        </div>`}
    <div class="mt-line">
      <${Select} size="sm" class="mt-style" options=${STYLES} value=${format.style || 'number'} label=${`${label}: format`}
        onChange=${(style) => setFormat({ style })} />
      <${NumberField} size="sm" class="mt-decimals" value=${Number.isInteger(format.decimals) ? format.decimals : null} min=${0} max=${LIMITS.PLACES_MAX}
        placeholder="Decimals" label=${`${label}: decimals`} onChange=${(decimals) => setFormat({ decimals: Number.isInteger(decimals) ? decimals : null })} />
      ${format.style === 'currency' && html`<${TextField} size="sm" class="mt-currency" value=${format.currency || ''} placeholder="Currency"
        label=${`${label}: currency`} onChange=${(currency) => setFormat({ currency: currency.trim() || null })} />`}
    </div>
  </li>`;
}

/** Drag a row by its grip (pointer events: the canvas around a node takes no part) onto another row: it moves to
 *  that place when the pointer is let go there. */
function useRowDrag(onMove, listRef) {
  const [state, setState] = useState({ from: -1, over: -1 });
  const latest = useRef(onMove);
  latest.current = onMove;
  return {
    ...state,
    grip(event, index) {
      if (event.button !== 0) return;
      event.preventDefault();   // no text selection; the canvas (graph.js) does not pan for a press it did not get first
      const el = event.currentTarget;
      el.setPointerCapture(event.pointerId);
      let over = index;
      setState({ from: index, over: index });
      const rowAt = (y) => [...listRef.current.querySelectorAll(':scope > li.mt-row')]
        .findIndex((row) => { const box = row.getBoundingClientRect(); return y >= box.top && y < box.bottom; });
      const move = (e) => {
        const at = rowAt(e.clientY);
        if (at >= 0 && at !== over) { over = at; setState({ from: index, over: at }); }
      };
      const end = (e) => {
        el.removeEventListener('pointermove', move);
        el.removeEventListener('pointerup', end);
        el.removeEventListener('pointercancel', end);
        setState({ from: -1, over: -1 });
        if (e.type === 'pointerup' && over !== index) latest.current(index, over);
      };
      el.addEventListener('pointermove', move);
      el.addEventListener('pointerup', end);
      el.addEventListener('pointercancel', end);
    },
  };
}

function Editor({ spec, change, numbers, columns, tableId, shown }) {
  const list = spec.metrics;
  const put = (next) => change({ metrics: next });
  const move = (from, to) => put(moveMetric(list, from, to));
  const listRef = useRef(null);
  const drag = useRowDrag(move, listRef);
  return html`<ol class="mt-editor" aria-label="Metrics" ref=${listRef}>
    ${list.map((metric, i) => html`<${MetricRow} key=${metric.id} metric=${metric} n=${i + 1} count=${list.length} numbers=${numbers}
      columns=${columns || []} tableId=${tableId} placeholder=${shown[i] || ''} drag=${drag}
      onChange=${(next) => put(list.map((item, j) => (j === i ? next : item)))}
      onMove=${(to) => move(i, to)} onDuplicate=${() => put(duplicateMetric(list, i))}
      onRemove=${() => put(list.filter((_, j) => j !== i))} />`)}
  </ol>`;
}

function MetricBody({ caseId, tableId, at, flow, spec: saved, height, onChange }) {
  const [spec, change] = useSpec(saved, onChange, fillSpec);
  const [editing, setEditing] = useState(false);
  const columns = useColumns(tableId, at);
  const numbers = useNumbers();
  const currencyOf = useCurrency(tableId);
  const asked = useSettled(spec);
  const read = useBoardRead('metric', { caseId, tableId, flow, at }, 'metric', { spec: asked });
  const data = read.data || null;
  const byId = useMemo(() => new Map(((data && data.metrics) || []).map((answer) => [answer.id, answer])), [data]);
  const shown = data && data.metrics.length === spec.metrics.length ? data.metrics.map((answer) => answer.name) : names(spec.metrics);
  const full = spec.metrics.length >= LIMITS.METRIC_CARDS;
  const add = (kind) => change({ metrics: [...spec.metrics, newMetric(spec.metrics, kind)] });
  // Edit in a node shorter than the list needs makes the node taller, as dragging its grip would (no undo step)
  const toggle = () => {
    setEditing(!editing);
    if (!editing && height < EDIT_HEIGHT) onChange({ height: EDIT_HEIGHT });
  };
  return html`<section class="bd bd-metric" aria-label="Metric" data-ready=${data && !read.loading ? 'true' : 'false'} style=${{ height: `${height}px` }}>
    <${ProgressLine} active=${read.loading} onCancel=${read.cancel} />
    <header class="bd-bar">
      <${Button} size="sm" variant="ghost" icon="edit" pressed=${editing} data-act="edit-metrics" onClick=${toggle}>Edit<//>
      ${editing && html`<${Button} size="sm" variant="ghost" icon="plus" data-act="metric-add" disabled=${full} onClick=${() => add('agg')}>Aggregation<//>
        <${Button} size="sm" variant="ghost" icon="plus" data-act="metric-add-formula" disabled=${full} onClick=${() => add('formula')}>Formula<//>
        ${full && html`<span class="mt-full" data-tip=${limitSaid('METRIC_CARDS', 'metrics')}>${limitSaid('METRIC_CARDS', 'metrics')}</span>`}`}
    </header>
    <div class=${cx('bd-stage mt-stage', read.loading && 'is-stale')} tabindex="0" role="region" aria-label="Metrics">
      ${read.error ? html`<${BoardNote} error=${read.error} />` : html`<div class="mt-grid">
        ${spec.metrics.map((metric, i) => {
          const answer = byId.get(metric.id) || null;
          return html`<${Card} key=${metric.id} metric=${metric} columns=${columns || []} currencyOf=${currencyOf} pending=${!answer}
            answer=${answer || { name: shown[i], value: null, error: null, family: null }} />`;
        })}
      </div>`}
      ${editing && html`<${Editor} spec=${spec} change=${change} numbers=${numbers} columns=${columns} tableId=${tableId} shown=${shown} />`}
    </div>
  </section>`;
}

registerBoard('metric', {
  label: 'Metric',
  icon: 'hash',
  height: 132,
  minHeight: 88,
  start: () => startSpec(),
  summary: (params) => metricSummary(params),
  Body: MetricBody,
});

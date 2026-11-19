// The Checks display board (SPEC 19.1): the checks the user set on the table, each read now on the table as it
// stands after its last step (GET C/nodes/{id}/user-checks). The checks live on the table, not in the board:
// two Checks boards of one table show the same lines.
//
// One line per check: pass, or the number of rows that fail it. "+ Check" opens a compact form (the kind, then
// its fields from GET /api/catalog "checks"); the pencil changes a check in the same form. A click on a line
// that fails selects it: Keep / Remove put a filter board with those rows right below.
//
// Selectors: .bd-checks[data-ready], .ck-count, [data-act="check-add"], form.ck-form, li.ck-row[data-id]
// [data-kind][data-status="pass|fail|error"] (.is-picked), .ck-label, .ck-n, [data-act="check-edit" | "check-duplicate" | "check-delete"],
// .bd-mark [data-act=keep|remove|unpick].

import { html, cx, useEffect, useState, useRef, useLayoutEffect } from '../../lib.js';
import { api, casePath } from '../../api.js';
import { useQuery } from '../../query.js';
import { useStore } from '../../store.js';
import { formatCount } from '../../format.js';
import { Button, ErrorBox, Icon, IconButton, ProgressLine, Select } from '../../ui/index.js';
import { useCatalog, useColumns } from './queries.js';
import { briefField, missingField, sendParams, shownFields, startParams } from './panel-logic.js';
import { registerBoard } from './boards.js';
import { BoardNote, Mark } from './board-parts.js';
import { CatalogField } from './step-form.js';
import { checkLine, checkParams } from './tools-logic.js';
import { addCheck, changeCheck, removeCheck } from './tools-actions.js';
import { duplicateChecks } from './tool-ticks.js';

const NONE = [];

export function useUserChecks(caseId, tableId) {
  const hash = useStore((s) => (s.nodes[tableId] || {}).hash || null);
  const checks = useStore((s) => (s.recipe && s.recipe.nodes[tableId] && s.recipe.nodes[tableId].checks) || NONE);
  const key = caseId && tableId && hash && checks.length ? ['user-checks', caseId, tableId, hash, checks] : null;
  const read = useQuery(key, (signal) => api.get(casePath(caseId, `/nodes/${encodeURIComponent(tableId)}/user-checks`), { signal }));
  return { read, checks };
}

function CheckForm({ tableId, kinds, check, columns, onClose }) {
  const [kind, setKind] = useState(check ? check.kind : kinds[0].kind);
  const entry = kinds.find((item) => item.kind === kind) || kinds[0];
  const [params, setParams] = useState(() => startParams(entry, check ? checkParams(entry, check) : {}));
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState(null);
  const pickKind = (next) => {
    const to = kinds.find((item) => item.kind === next);
    setRefused(null);
    setKind(next);
    // What the two kinds share (the columns, say) is kept.
    setParams(startParams(to, checkParams(to, params)));
  };
  const apply = async () => {
    if (busy) return;
    const missing = missingField(entry, params);
    if (missing) { setRefused({ message: `Required: ${missing.label}` }); return; }
    setBusy(true);
    setRefused(null);
    try {
      const body = { kind, ...sendParams(entry, params) };
      if (check) await changeCheck(tableId, check.id, body, { inline: true });
      else await addCheck(tableId, body, { inline: true });
      onClose();
    } catch (error) {
      setBusy(false);
      setRefused(error);
    }
  };
  const keyDown = (event) => {
    if (event.key !== 'Escape' || event.defaultPrevented) return;
    event.preventDefault();
    event.stopPropagation();
    onClose();
  };
  return html`<form class="ck-form dp-form" aria-label=${check ? 'Change the check' : 'New check'} onSubmit=${(event) => { event.preventDefault(); apply(); }} onKeyDown=${keyDown}>
    <div class="dp-form-fields">
      <${Select} size="sm" options=${kinds.map((item) => ({ value: item.kind, label: item.label }))} value=${kind} onChange=${pickKind} label="Check" />
      ${shownFields(entry, params).map(briefField).map((field) => html`<${CatalogField} key=${`${kind}:${field.name}`} field=${field} entry=${entry} params=${params}
        value=${params[field.name]} onChange=${(value) => { setRefused(null); setParams((old) => ({ ...old, [field.name]: value })); }}
        columns=${columns} tableId=${tableId} at=${null} />`)}
    </div>
    ${refused && html`<${ErrorBox} compact title=${refused.message} next=${refused.hint} />`}
    <footer class="dp-form-foot">
      <${Button} type="submit" size="sm" variant="primary" busy=${busy} data-act="check-save">${check ? 'Save' : 'Add'}<//>
      <${Button} size="sm" variant="ghost" onClick=${onClose}>Cancel<//>
    </footer>
  </form>`;
}

function ChecksBody({ caseId, tableId, height, onKeep, onRemove }) {
  const { read, checks } = useUserChecks(caseId, tableId);
  const catalog = useCatalog().data;
  const columns = useColumns(tableId) || NONE;
  const kinds = (catalog && catalog.checks) || NONE;
  const [form, setForm] = useState(() => (checks.length ? null : { check: null, n: 0 }));
  const [picked, setPicked] = useState(null);
  const data = checks.length ? read.data || null : null;
  const results = data ? data.checks : NONE;
  const resultOf = (id) => results.find((result) => result.id === id) || null;
  const chosen = picked ? resultOf(picked) : null;
  // A line that no longer fails (or is gone) lets go of the selection.
  useEffect(() => { if (picked && data && !(chosen && chosen.filter)) setPicked(null); }, [data]);

  // How many lines are under the fold of the list: said in a small button that scrolls to them.
  const stage = useRef(null);
  const [below, setBelow] = useState(0);
  const count = () => {
    const el = stage.current;
    if (!el) return;
    const edge = el.getBoundingClientRect().bottom + 1;
    setBelow([...el.querySelectorAll('.ck-row')].filter((row) => row.getBoundingClientRect().bottom > edge).length);
  };
  useLayoutEffect(count);
  useEffect(() => {
    if (!stage.current || typeof ResizeObserver === 'undefined') return undefined;
    const seen = new ResizeObserver(count);
    seen.observe(stage.current);
    return () => seen.disconnect();
  }, []);

  const open = (check) => setForm({ check, n: (form ? form.n : 0) + 1 });
  const remove = (check) => {
    if (form && form.check && form.check.id === check.id) setForm(null);
    removeCheck(tableId, check.id).catch(() => {});
  };
  return html`<section class="bd bd-checks" aria-label="Checks" data-ready=${(!checks.length || data) && !read.loading ? 'true' : 'false'} style=${{ height: `${height}px` }}>
    <${ProgressLine} active=${read.loading} onCancel=${read.cancel} />
    <header class="bd-bar">
      <${Button} size="sm" icon="plus" data-act="check-add" disabled=${!kinds.length} pressed=${!!form && !form.check} onClick=${() => (form && !form.check ? setForm(null) : open(null))}>Check<//>
      ${data && html`<span class="bd-count ck-count">
        <span class="ck-pass">${formatCount(data.passed)} pass</span>${data.failed > 0 && html`<span class="ck-fail">${formatCount(data.failed)} fail</span>`}
      </span>`}
    </header>
    <div ref=${stage} onScroll=${count} class=${cx('bd-stage', read.loading && 'is-stale')}>
      ${form && kinds.length > 0 && html`<${CheckForm} key=${form.n} tableId=${tableId} kinds=${kinds} check=${form.check} columns=${columns} onClose=${() => setForm(null)} />`}
      ${read.error && html`<${BoardNote} error=${read.error} />`}
      ${checks.length > 0 && html`<ul class="ck-list">
        ${checks.map((check) => {
          const result = resultOf(check.id);
          const line = result ? checkLine(result) : null;
          const can = !!(result && result.filter);
          return html`<li key=${check.id} class=${cx('ck-row', line && `is-${line.tone}`, picked === check.id && 'is-picked', can && 'is-open')}
              data-id=${check.id} data-kind=${check.kind} data-status=${result ? result.status : ''}
              onClick=${can ? () => setPicked(picked === check.id ? null : check.id) : undefined}>
            <${Icon} name=${!line ? 'clock' : line.tone === 'pass' ? 'check' : 'error'} size=${14} class="ck-mark" />
            ${can
              ? html`<button type="button" class="ck-label" aria-pressed=${picked === check.id ? 'true' : 'false'}>${result.label}</button>`
              : html`<span class="ck-label">${result ? result.label : (kinds.find((item) => item.kind === check.kind) || { label: '' }).label}</span>`}
            <span class="ck-n" title=${result && result.filter_cut ? 'The first 200 values' : null}>${line ? line.text : ''}</span>
            <span class="ck-tools" onClick=${(event) => event.stopPropagation()}>
              <${IconButton} size="sm" icon="edit" label="Edit" data-act="check-edit" pressed=${!!form && !!form.check && form.check.id === check.id} onClick=${() => open(check)} />
              <${IconButton} size="sm" icon="copy" label="Duplicate" data-act="check-duplicate" onClick=${() => duplicateChecks(tableId, [check.id]).catch(() => {})} />
              <${IconButton} size="sm" icon="trash" label="Delete" data-act="check-delete" onClick=${() => remove(check)} />
            </span>
          </li>`;
        })}
      </ul>`}
    </div>
    ${below > 0 && html`<button type="button" class="ck-more" data-act="check-more"
      onClick=${() => stage.current.scrollBy({ top: Math.max(30, stage.current.clientHeight - 30) })}>${formatCount(below)} more</button>`}
    ${chosen && chosen.filter && html`<${Mark} label=${`${chosen.label} · ${checkLine(chosen).text}`} onClear=${() => setPicked(null)}
      onKeep=${() => onKeep(chosen.filter)} onRemove=${() => onRemove(chosen.filter)} />`}
  </section>`;
}

registerBoard('checks', {
  label: 'Checks',
  icon: 'check',
  height: 224,
  minHeight: 96,
  start: () => ({}),
  summary: () => '',
  Body: ChecksBody,
});

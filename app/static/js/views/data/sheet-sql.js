// The SQL sheet (SPEC 12.2). Owner: builder "sheets".
//
//   <SqlSheet tableId sql editId onClose />      openSheet('sql', {sql?, editId?})
//     sql      text to start with (otherwise a SELECT over the selected table)
//     editId   an existing SQL table to change (its query fills the box)
//
// A code editor (code-editor.js, Monaco: DuckDB's colours, the tables and their columns completed; agent editor) and
// the names of the tables that can be used (a click writes the name into the query).
// Cmd/Ctrl+Enter or Run sends it to POST C/sql on lane 'explore' and shows the first 200 rows or the server's
// plain message. Nothing is saved until "Save as table": addTable('sql', [], {sql}, {name}) or
// changeTable(editId, {params: {sql}}).

import { html, useRef, useState } from '../../lib.js';
import { api, casePath } from '../../api.js';
import { formatCount, plural } from '../../format.js';
import { useQuery } from '../../query.js';
import { useStore } from '../../store.js';
import { LIMITS } from '../../limits.js';
import { Button, Chip, ProgressLine, TextField } from '../../ui/index.js';
import { CodeEditor } from './code-editor.js';
import { sheetColumns } from './code-columns.js';
import { lineCount } from './code-logic.js';
import { addTable, changeTable } from './actions.js';
import { useTable, useTables } from './queries.js';
import { PreviewTable, SheetDialog, SheetError, sqlName, useApply } from './sheets.js';


export function SqlSheet({ tableId, sql, editId, onClose }) {
  const tables = useTables();
  const editing = useTable(editId);
  const selected = useTable(tableId);
  const caseId = useStore((s) => s.caseId);
  const rev = useStore((s) => s.rev);
  const [text, setText] = useState(() => (editing ? editing.params.sql : sql || (selected ? `SELECT *\nFROM ${sqlName(selected.name)}\n` : '')));
  const [name, setName] = useState('');
  const [ran, setRan] = useState(null);
  const box = useRef(null);
  const { busy, error, run } = useApply(onClose);

  const result = useQuery(ran ? ['sql-console', caseId, rev, ran.sql, ran.n] : null,
    (signal) => api.post(casePath(caseId, '/sql'), { sql: ran.sql, limit: LIMITS.SQL_ROWS }, { signal, lane: 'explore' }));
  const answer = ran && !result.error && result.data ? result.data : null;
  const query = text.trim();

  const runQuery = () => { if (query) setRan({ sql: query, n: ran ? ran.n + 1 : 1 }); };
  const save = () => {
    if (!query || busy) return;
    run(() => (editId ? changeTable(editId, { params: { sql: query } }, { inline: true })
      : addTable('sql', [], { sql: query }, { name: name.trim() || undefined, inline: true })));
  };
  const write = (name) => {
    const el = box.current;
    const from = el ? el.selectionStart : text.length, to = el ? el.selectionEnd : text.length;
    const word = from > 0 && !/\s/.test(text[from - 1]) ? ` ${name}` : name;
    setText(`${text.slice(0, from)}${word}${text.slice(to)}`);
    if (el) requestAnimationFrame(() => { el.focus(); el.setSelectionRange(from + word.length, from + word.length); });
  };

  return html`<${SheetDialog} size="xl" title=${editId && editing ? `SQL: ${editing.name}` : 'SQL'}
      onClose=${onClose} onConfirm=${runQuery}
      footer=${html`
        <${Button} onClick=${() => onClose('button')}>Close<//>
        <${Button} variant="primary" icon="table" busy=${busy} disabled=${!query} onClick=${save}>${editId ? 'Save' : 'Save as table'}<//>`}>
    <div class="ds-sql-names" role="group" aria-label="Tables">
      ${tables.filter((table) => table.id !== editId).map((table) => html`<${Chip} key=${table.id} icon="table" data-tip="Insert"
        onClick=${() => write(sqlName(table.name))}>${sqlName(table.name)}<//>`)}
    </div>
    <div class="ds-sql-box">
      <${CodeEditor} lang="sql" lazy="now" rows=${Math.min(Math.max(lineCount(text) + 1, 6), 14)} value=${text} onChange=${setText} innerRef=${box} autoFocus label="SQL"
        placeholder=${tables && tables.length ? `SELECT * FROM ${sqlName(tables[0].name)}` : 'SELECT'} onRun=${runQuery}
        columns=${() => sheetColumns(tables.filter((table) => table.id !== editId))}
        tables=${() => tables.filter((table) => table.id !== editId).map((table) => table.name)} />
    </div>
    <div class="ds-sql-bar">
      <${Button} icon="play" keys="mod+enter" disabled=${!query} onClick=${runQuery}>Run<//>
      ${!editId && html`<${TextField} value=${name} onChange=${setName} placeholder="Table name" label="Table name" />`}
      ${answer && html`<span class="muted num">${[
        `${plural(answer.total, 'row')}${answer.total > answer.rows.length ? `, first ${formatCount(answer.rows.length)} shown` : ''}`,
        plural(answer.columns.length, 'column'), `${formatCount(answer.ms)} ms`].join(' · ')}</span>`}
    </div>
    <${SheetError} error=${error} />
    <section class="ds-sql-result" aria-label="Result" aria-live="polite">
      <${ProgressLine} active=${result.loading} onCancel=${result.cancel} />
      ${ran && result.error && !result.loading && html`<${SheetError} error=${result.error} />`}
      ${answer && html`<${PreviewTable} columns=${answer.columns} rows=${answer.rows} stale=${result.stale || result.loading} label="Rows" />`}
    </section>
  <//>`;
}

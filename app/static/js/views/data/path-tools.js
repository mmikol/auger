// The "Tools" menu of the path bar: what goes around the boards.
//
//   <PathTools tableId />     Values · Saved formulas · Copy (the picked boards) · Paste · Save steps · Apply
//                             saved steps; it owns their dialogs, the copy / paste keys (clipboard.js) and the
//                             same commands in the command palette.
//
// Selectors: [data-act="tools"], .ui-menu-item[data-tool="values" | "formulas" | "copy" | "paste" | "save-steps" |
// "apply-steps"].

import { html, useEffect, useRef, useState } from '../../lib.js';
import { store } from '../../store.js';
import { registerProvider } from '../../palette.js';
import { Button, Menu, MenuItem, MenuSeparator } from '../../ui/index.js';
import { useData } from './state.js';
import { useTable } from './queries.js';
import { ValuesPanel } from './values.js';
import { FormulasPanel } from './formulas.js';
import { ApplyStepsDialog, SaveStepsDialog } from './saved-steps.js';
import { copyBoards, pasteBoards, useClipKeys, useCopied, usePicks } from './clipboard.js';

export function PathTools({ tableId }) {
  const table = useTable(tableId);
  const board = useData((s) => s.board);
  const picks = usePicks(tableId);
  const copied = useCopied();
  const [open, setOpen] = useState(null);   // 'values' | 'formulas' | 'save' | 'apply'
  useClipKeys(tableId);
  // Another table: an open dialog was about the one before.
  useEffect(() => { setOpen(null); }, [tableId]);

  const count = picks.length || (board ? 1 : 0);
  const canPaste = !!copied && copied.caseId === store.get().caseId;
  const hasSteps = !!table && table.steps.length > 0;
  const run = {
    values: () => setOpen('values'), formulas: () => setOpen('formulas'), save: () => setOpen('save'), apply: () => setOpen('apply'),
    copy: () => { copyBoards(tableId); }, paste: () => { pasteBoards(tableId); },
  };
  const live = useRef(null);
  live.current = { run, count, canPaste, hasSteps, table };
  useEffect(() => registerProvider({
    id: 'data.tools',
    actions: () => {
      const now = live.current;
      if (!now.table) return [];
      return [
        { id: 'tools.values', title: 'Values', icon: 'hash', synonyms: ['named values', 'parameters', 'constants', 'variables'], run: now.run.values },
        { id: 'tools.formulas', title: 'Saved formulas', icon: 'bolt', synonyms: ['custom functions', 'custom expressions', 'macros', 'udf'], run: now.run.formulas },
        ...(now.count ? [{ id: 'tools.copy', title: 'Copy nodes', icon: 'copy', keys: 'mod+c', synonyms: ['copy steps'], selection: true, run: now.run.copy }] : []),
        ...(now.canPaste ? [{ id: 'tools.paste', title: 'Paste nodes', icon: 'copy', keys: 'mod+v', synonyms: ['paste steps'], run: now.run.paste }] : []),
        ...(now.hasSteps ? [{ id: 'tools.save', title: 'Save steps', icon: 'download', synonyms: ['custom transform', 'reuse steps', 'template', 'subgraph'], run: now.run.save }] : []),
        { id: 'tools.apply', title: 'Apply saved steps', icon: 'play', synonyms: ['custom transform', 'reuse steps', 'template'], run: now.run.apply },
      ].map((action) => ({ group: 'do', ...action }));
    },
  }), []);

  const close = () => setOpen(null);
  return html`
    <${Menu} label="Tools" trigger=${(props) => html`<${Button} size="sm" variant="ghost" icon="bolt" data-act="tools" ...${props}>Tools<//>`}>
      <${MenuItem} icon="hash" data-tool="values" onSelect=${run.values}>Values<//>
      <${MenuItem} icon="bolt" data-tool="formulas" onSelect=${run.formulas}>Saved formulas<//>
      <${MenuSeparator} />
      <${MenuItem} icon="copy" keys="mod+c" data-tool="copy" disabled=${!count} hint=${count > 1 ? String(count) : null} onSelect=${run.copy}>Copy<//>
      <${MenuItem} keys="mod+v" data-tool="paste" disabled=${!canPaste} hint=${canPaste && copied.steps.length > 1 ? String(copied.steps.length) : null} onSelect=${run.paste}>Paste<//>
      <${MenuSeparator} />
      <${MenuItem} icon="download" data-tool="save-steps" disabled=${!hasSteps} onSelect=${run.save}>Save steps<//>
      <${MenuItem} icon="play" data-tool="apply-steps" onSelect=${run.apply}>Apply saved steps<//>
    <//>
    ${open === 'values' && html`<${ValuesPanel} open onClose=${close} tableId=${tableId} />`}
    ${open === 'formulas' && html`<${FormulasPanel} open onClose=${close} />`}
    ${open === 'save' && html`<${SaveStepsDialog} open onClose=${close} tableId=${tableId} />`}
    ${open === 'apply' && html`<${ApplyStepsDialog} open onClose=${close} tableId=${tableId} />`}`;
}

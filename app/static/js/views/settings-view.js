// Settings (agent settings, SPEC 44): the gear in the start page's header opens a read-only table of every setting
// the server runs with, from GET /api/settings "table": name, value, source, default. Nothing here changes a setting
// (they live in auger.env; ./auger settings prints the same table in the terminal).
//   SettingsButton()      the gear and its dialog (the rows: js/settings-rows.js)

import { html, useEffect, useState } from '../lib.js';
import { api, isAbort } from '../api.js';
import { settingRows } from '../settings-rows.js';
import { Dialog, ErrorBox, IconButton } from '../ui/index.js';

function SettingsTable({ rows }) {
  return html`<div class="settings-scroll">
    <table class="settings-table">
      <thead><tr><th scope="col">Setting</th><th scope="col">Value</th><th scope="col">Source</th><th scope="col">Default</th></tr></thead>
      <tbody>
        ${rows.map((row) => html`<tr key=${row.name} class=${row.set ? 'settings-set' : ''}>
          <th scope="row">${row.name}</th><td class="settings-value">${row.value}</td><td>${row.source}</td><td>${row.default}</td>
        </tr>`)}
      </tbody>
    </table>
  </div>`;
}

function SettingsDialog({ open, onClose }) {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    if (!open) return undefined;
    const ask = new AbortController();
    setError(null);
    api.get('/api/settings', { signal: ask.signal }).then(
      (answer) => setRows(settingRows(answer.table)),
      (err) => { if (!isAbort(err)) setError(err); },
    );
    return () => ask.abort();
  }, [open]);
  return html`<${Dialog} open=${open} onClose=${onClose} title="Settings" size="lg" class="settings-dialog">
    ${error ? html`<${ErrorBox} error=${error} compact />` : rows ? html`<${SettingsTable} rows=${rows} />` : null}
  <//>`;
}

export function SettingsButton() {
  const [open, setOpen] = useState(false);
  return html`<${IconButton} class="home-settings" icon="gear" label="Settings" onClick=${() => setOpen(true)} />
    <${SettingsDialog} open=${open} onClose=${() => setOpen(false)} />`;
}

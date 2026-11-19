// The Chart display board: the chart panel as the body of a board of the path (../data/boards.js says what a
// display board is and what its Body gets).

import { html } from '../../lib.js';
import { registerBoard } from '../data/boards.js';
import { ChartPanel } from './panel.js';
import { EMPTY, defaultTitle, firstChart } from './state.js';

function ChartBody({ caseId, tableId, at, flow, spec, height, names, onChange, onKeep, onRemove }) {
  return html`<${ChartPanel} caseId=${caseId} tableId=${tableId} at=${at} flow=${flow} form=${spec} names=${names} height=${height}
    onChange=${(form) => onChange({ spec: form })} onKeep=${onKeep} onRemove=${onRemove} />`;
}

const isForm = (spec) => !!spec && Array.isArray(spec.ys);

registerBoard('chart', {
  label: 'Chart',
  icon: 'chart-column',
  height: 340,
  minHeight: 220,
  start: ({ columns, names }) => firstChart(names, columns) || EMPTY,
  summary: (params) => (isForm(params.spec) ? (params.spec.title === null ? defaultTitle(params.spec) : params.spec.title) || '' : ''),
  Body: ChartBody,
});

// The limits the server runs with (app/config.py, docs/SETTINGS.md), for the page.
//
//   LIMITS.NAME            today's default until loadLimits() has read the server's value (GET /api/settings "values");
//                          read it where it is used, never copied into a constant at import
//   setting(NAME)          'AUGER_NAME', for a note that names the setting
//   limitSaid(NAME, unit)  '200 rows (AUGER_PAGE_ROWS)'
//   cutNote(NAME, shown, total, unit)   'First 200 of 1,340 rows (AUGER_...)', or '' when nothing was cut
//   loadLimits(get)        asks once: get() -> Promise<{values}>; the shell calls it with api.get at boot
//
// Pure (no DOM, no request of its own), so node tests import it as it is.

import { numberFormat } from './locale.js';

export const LIMITS = {
  PREVIEW_ROWS: 20,
  PAGE_ROWS: 200,
  PAGE_MAX: 1000,
  SEARCH_MIN_CHARS: 2,
  SEARCH_HITS: 8,
  VALUES_LISTED: 200,
  CHART_TOP_MAX: 200,
  CHART_SERIES: 8,
  CHART_MEASURES: 6,
  HIST_BINS: 20,
  HIST_BINS_MAX: 200,
  TABLE_VIEW_ROWS: 20,
  TABLE_VIEW_ROWS_MAX: 200,
  PIVOT_ROWS_MAX: 1000,
  HEADER_BARS: 12,
  HEADER_TOP: 5,
  PICKER_OPTIONS: 200,
  PASTE_CELLS: 5000,
  PICK_CELLS: 10000,
  SQL_ROWS: 200,
  CODE_RUN_ROWS_MAX: 500,
  NAME_EDA_CHARS: 80,
  NAME_TABLE_CHARS: 60,
  NAME_VALUE_CHARS: 40,
  MAX_UPLOAD_MB: 200,
  TRASH_DAYS: 30,
  CANVAS_PX: 100000,
  METRIC_CARDS: 20,
};

export const setting = (name) => `AUGER_${name}`;

const count = (n) => numberFormat().format(Number(n));   // the page's locale (locale.js, H34)

export function limitSaid(name, unit = '') {
  return `${count(LIMITS[name])}${unit ? ` ${unit}` : ''} (${setting(name)})`;
}

export function cutNote(name, shown, total, unit = 'rows') {
  if (!(total > shown)) return '';
  return `First ${count(shown)} of ${count(total)} ${unit} (${setting(name)})`;
}

let asked = null;

/** Read the server's limits once; the defaults above stay when the request fails. */
export function loadLimits(get) {
  if (!asked) {
    asked = Promise.resolve()
      .then(get)
      .then((answer) => {
        const values = (answer && answer.values) || {};
        for (const name of Object.keys(values)) if (typeof values[name] === 'number') LIMITS[name] = values[name];
        return LIMITS;
      })
      .catch(() => LIMITS);
  }
  return asked;
}

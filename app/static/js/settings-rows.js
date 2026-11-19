// The rows of the Settings view (agent settings, SPEC 44), from GET /api/settings "table". Pure (no DOM, no request),
// so node tests import it as it is; views/settings-view.js draws them.
//   settingRows(table) -> [{name, value, source, default, set}]   set: the value did not come from the default
//   shownValue(value) -> text        as auger.env would hold it (8321, 1990, 0.4, 12500000); a missing value as a dash

export const NONE = '–';

export function shownValue(value) {
  if (value === null || value === undefined || value === '') return NONE;
  return String(value);
}

export function settingRows(table) {
  return (table || []).map((row) => ({
    name: row.setting,
    value: shownValue(row.value),
    source: row.source,
    default: shownValue(row.default),
    set: row.source !== 'default',
  }));
}

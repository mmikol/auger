// Browser storage keys from before the rename (agent rename, 2026-11-18). The app was called Crossdock and kept its
// choices in this browser under crossdock.* (theme, pane sizes, layouts, the dock's tab, drafts of Map cells, the
// table's filter chips); they are auger.* now. migrateKeys(storage) moves each old key once: its value is copied
// when the new key is missing (a value kept under the new name wins), then the old key is removed. A value that
// cannot be copied (a full store) stays under its old key and is tried again on the next load.
// In the page it runs for localStorage and sessionStorage as this module loads; main.js imports it first, so every
// module that reads a kept choice finds it under the new name. index.html's theme script runs before any module and
// reads the old theme key as well.
//
// Exports: OLD_PREFIX, PREFIX, migrateKeys(storage) -> [the old keys removed]

export const OLD_PREFIX = 'crossdock.';
export const PREFIX = 'auger.';

export function migrateKeys(storage) {
  if (!storage) return [];
  const old = [];
  for (let i = 0; i < storage.length; i += 1) {
    const key = storage.key(i);
    if (typeof key === 'string' && key.startsWith(OLD_PREFIX)) old.push(key);
  }
  const removed = [];
  for (const key of old) {
    const next = PREFIX + key.slice(OLD_PREFIX.length);
    try {
      if (storage.getItem(next) === null) storage.setItem(next, storage.getItem(key));
      storage.removeItem(key);
      removed.push(key);
    } catch { /* not copied: the old key stays for the next load */ }
  }
  return removed;
}

if (typeof window !== 'undefined') {
  for (const name of ['localStorage', 'sessionStorage']) {
    try { migrateKeys(window[name]); } catch { /* storage blocked: nothing kept to move */ }
  }
}

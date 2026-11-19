// The lists of the start page (agent crud, SPEC 38): the EDAs and, under them, the Deleted ones. Drawn from
// props only; views/home.js loads them and owns what the buttons do.
//
//   <EdaList cases selected sort query renaming onPick(id, event) onAll() onSort(key) onOpenRow? onRename(item, name)
//            onRenaming(id | null) onDuplicate([items]) onDelete([items], {ask}) onExport(item) onClear() />
//       one row per EDA: a box, the name (a link that opens it, or the box to type a new name in), tables, rows,
//       when it changed, and a menu (Open, Rename, Duplicate, Export as zip, Delete). The head's box ticks every
//       row shown, its names sort. Keys while the list has the keyboard: Space ticks the row, Cmd/Ctrl+A ticks
//       every row shown, Delete / Backspace deletes the ticked rows (asked first) or the row, Cmd/Ctrl+D duplicates
//       them, F2 renames the row, Escape lets go.
//   <DeletedList cases selected days open onToggle onPick onAll onRestore([items]) onForever([items]) onClear />
//       "Deleted" with its count; open, the same kind of list with Restore and Delete permanently on every row and
//       for the ticked rows.
//
// Selectors: .home-list[aria-label=EDAs] li.home-row[data-id] (.is-picked) .home-check input, .home-cols .crud-all,
// button.home-sort[data-sort=name|tables|rows|updated][aria-sort], .home-tools .crud-bar, .home-search input,
// section.home-deleted > button.home-deleted-head[aria-expanded] .home-deleted-n, .home-trash li.home-row[data-id]
// [data-act=restore | forever], .home-deleted .crud-bar [data-act=restore | forever].

import { html, cx } from '../lib.js';
import { LIMITS } from '../limits.js';
import { formatCount, formatWhen } from '../format.js';
import { allState } from '../crud-logic.js';
import { Checkbox, Icon, IconButton, Menu, MenuItem, MenuSeparator, TextField } from '../ui/index.js';
import { BulkBar, SelectAll, listKeys } from '../ui/bulk.js';

export const KINDS = { name: 'text', tables: 'number', rows: 'number', updated: 'when', deleted: 'when' };
const caseHash = (item) => `#/c/${encodeURIComponent(item.id)}`;

function SortHead({ id, label, sort, onSort, cls }) {
  const on = sort && sort.key === id;
  return html`<span class=${cls} aria-sort=${on ? (sort.dir === 'asc' ? 'ascending' : 'descending') : null}>
    <button type="button" class=${cx('home-sort', on && 'is-on')} data-sort=${id} onClick=${() => onSort(id)}>
      <span>${label}</span>${on && html`<${Icon} name=${sort.dir === 'asc' ? 'arrow-up' : 'arrow-down'} size=${12} />`}
    </button>
  </span>`;
}

const rowOf = (event) => {
  const li = event.target.closest('li[data-id]');
  return li ? li.dataset.id : null;
};

function EdaRow({ item, picked, renaming, onPick, onRename, onRenaming, onDuplicate, onDelete, onExport }) {
  const save = (next) => {
    onRenaming(null);
    const clean = next.trim();
    if (clean && clean !== item.name) onRename(item, clean);
  };
  return html`<li class=${cx('home-row', picked && 'is-picked')} data-id=${item.id}>
    <${Checkbox} class="home-check" checked=${picked} aria-label=${`Select ${item.name}`} onClick=${(event) => onPick(item.id, event)} />
    ${renaming
      ? html`<${TextField} value=${item.name} onCommit=${save} onCancel=${() => onRenaming(null)} autoFocus selectOnFocus
          label="EDA name" maxlength=${LIMITS.NAME_EDA_CHARS} />`
      : html`<a class="home-name truncate" href=${caseHash(item)} title=${item.name}>${item.name}</a>`}
    <span class="home-num">${formatCount(item.tables || 0)}</span>
    <span class="home-num">${formatCount(item.rows || 0)}</span>
    <span class="home-when">${formatWhen(item.updated)}</span>
    <${Menu} label=${`Actions for ${item.name}`} placement="bottom-end"
      trigger=${(p) => html`<${IconButton} class="home-more" icon="more" label=${`Actions for ${item.name}`} tip=${false} ...${p} />`}>
      <${MenuItem} icon="arrow-right" href=${caseHash(item)}>Open<//>
      <${MenuItem} icon="edit" keys="f2" onSelect=${() => onRenaming(item.id)}>Rename<//>
      <${MenuItem} icon="copy" keys="mod+d" onSelect=${() => onDuplicate([item])}>Duplicate<//>
      <${MenuItem} icon="download" onSelect=${() => onExport(item)}>Export as zip<//>
      <${MenuSeparator} />
      <${MenuItem} icon="trash" danger keys="delete" onSelect=${() => onDelete([item], { ask: false })}>Delete<//>
    <//>
  </li>`;
}

export function EdaList({ cases, shown, selected, sort, query, renaming, onQuery, onPick, onAll, onSort, onRename, onRenaming, onDuplicate, onDelete, onExport, onClear }) {
  const ids = shown.map((item) => item.id);
  const byId = new Map(cases.map((item) => [item.id, item]));
  const items = (list) => list.map((id) => byId.get(id)).filter(Boolean);
  const chosen = items(ids.filter((id) => selected.has(id)));
  const keys = (event) => listKeys(event, {
    ids, selected, row: rowOf(event),
    onAll: () => onAll(true), onClear,
    onDelete: (list, ask) => onDelete(items(list), { ask }),
    onDuplicate: (list) => onDuplicate(items(list)),
    onRename: (id) => onRenaming(id),
    onPick,
  });
  return html`
    <div class="home-tools">
      <${TextField} class="home-search" size="sm" icon="search" value=${query} onChange=${onQuery} onCancel=${() => onQuery('')}
        clearable placeholder="Search" label="Search EDAs" />
      <${BulkBar} count=${chosen.length} onClear=${onClear} actions=${[
        { id: 'duplicate', label: 'Duplicate', icon: 'copy', keys: 'mod+d', onClick: () => onDuplicate(chosen) },
        { id: 'delete', label: 'Delete', icon: 'trash', danger: true, keys: 'delete', onClick: () => onDelete(chosen, { ask: true }) },
      ]} />
    </div>
    <ul class="home-list" aria-label="EDAs" onKeyDown=${keys}>
      <li class="home-row home-cols">
        <${SelectAll} state=${allState(selected, ids)} onChange=${() => onAll()} disabled=${!ids.length} />
        <${SortHead} id="name" label="Name" sort=${sort} onSort=${onSort} />
        <${SortHead} id="tables" label="Tables" sort=${sort} onSort=${onSort} cls="home-num" />
        <${SortHead} id="rows" label="Rows" sort=${sort} onSort=${onSort} cls="home-num" />
        <${SortHead} id="updated" label="Changed" sort=${sort} onSort=${onSort} cls="home-when" />
        <span></span>
      </li>
      ${shown.map((item) => html`<${EdaRow} key=${item.id} item=${item} picked=${selected.has(item.id)} renaming=${renaming === item.id}
          onPick=${onPick} onRename=${onRename} onRenaming=${onRenaming} onDuplicate=${onDuplicate} onDelete=${onDelete} onExport=${onExport} />`)}
      ${!shown.length && html`<li class="home-row home-nomatch muted">No match</li>`}
    </ul>`;
}

function DeletedRow({ item, picked, days, onPick, onRestore, onForever }) {
  return html`<li class=${cx('home-row', picked && 'is-picked')} data-id=${item.id}>
    <${Checkbox} class="home-check" checked=${picked} aria-label=${`Select ${item.name}`} onClick=${(event) => onPick(item.id, event)} />
    <span class="home-name truncate" title=${item.name}>${item.name}</span>
    <span class="home-num">${formatCount(item.tables || 0)}</span>
    <span class="home-num">${formatCount(item.rows || 0)}</span>
    <span class="home-when" data-tip=${`Until ${formatWhen(item.until)} (AUGER_TRASH_DAYS ${formatCount(days)})`}>${formatWhen(item.deleted)}</span>
    <span class="home-acts">
      <${IconButton} size="sm" icon="undo" label=${`Restore ${item.name}`} data-act="restore" onClick=${() => onRestore([item])} />
      <${IconButton} size="sm" icon="trash" label=${`Delete ${item.name} permanently`} data-act="forever" onClick=${() => onForever([item])} />
    </span>
  </li>`;
}

export function DeletedList({ cases, shown, selected, sort, days, open, onToggle, onPick, onAll, onSort, onRestore, onForever, onClear }) {
  if (!cases.length) return null;
  const ids = shown.map((item) => item.id);
  const byId = new Map(cases.map((item) => [item.id, item]));
  const items = (list) => list.map((id) => byId.get(id)).filter(Boolean);
  const chosen = items(ids.filter((id) => selected.has(id)));
  const keys = (event) => listKeys(event, {
    ids, selected, row: rowOf(event), onAll: () => onAll(true), onClear, onPick,
    onDelete: (list) => onForever(items(list)),
  });
  return html`<section class="home-deleted" aria-label="Deleted">
    <div class="home-deleted-top">
      <button type="button" class="home-deleted-head" aria-expanded=${open ? 'true' : 'false'} onClick=${onToggle}>
        <${Icon} name=${open ? 'chevron-down' : 'chevron-right'} size=${14} />
        <span>Deleted</span><span class="home-deleted-n">${formatCount(cases.length)}</span>
      </button>
      ${open && html`<${BulkBar} count=${chosen.length} onClear=${onClear} actions=${[
        { id: 'restore', label: 'Restore', icon: 'undo', onClick: () => onRestore(chosen) },
        { id: 'forever', label: 'Delete permanently', icon: 'trash', danger: true, keys: 'delete', onClick: () => onForever(chosen) },
      ]} />`}
    </div>
    ${open && html`<ul class="home-list home-trash" aria-label="Deleted EDAs" onKeyDown=${keys}>
      <li class="home-row home-cols">
        <${SelectAll} state=${allState(selected, ids)} onChange=${() => onAll()} disabled=${!ids.length} />
        <${SortHead} id="name" label="Name" sort=${sort} onSort=${onSort} />
        <${SortHead} id="tables" label="Tables" sort=${sort} onSort=${onSort} cls="home-num" />
        <${SortHead} id="rows" label="Rows" sort=${sort} onSort=${onSort} cls="home-num" />
        <${SortHead} id="deleted" label="Deleted" sort=${sort} onSort=${onSort} cls="home-when" />
        <span></span>
      </li>
      ${shown.map((item) => html`<${DeletedRow} key=${item.id} item=${item} picked=${selected.has(item.id)} days=${days}
          onPick=${onPick} onRestore=${onRestore} onForever=${onForever} />`)}
      ${!shown.length && html`<li class="home-row home-nomatch muted">No match</li>`}
    </ul>`}
  </section>`;
}

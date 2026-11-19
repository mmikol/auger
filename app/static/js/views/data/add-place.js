// Where the add menu (add-menu.js) opens: under or over the row of nodes its "+" sits on, so that it covers neither
// that row nor the view's bar, and the table docked at the bottom of the page only when the whole menu would not fit
// otherwise. Used by Flow and Map alike (both draw their "+" on graph.js).
//
//   bandOf(plus, boxes, from, to) -> {top, bottom}   the row of nodes on the +'s line: the + itself and every box
//                                  that holds the middle of the + in its height and lies (partly) between x = from and
//                                  x = to (where the menu will stand)
//   placeMenu({band, x, w, h, limits, gap, least}) -> {side, left, top, height} | null
//                                  pure: `h` is the height the menu wants, `limits` {top, bottom, left, right} the part
//                                  of the window it may use. Under the band when the whole menu fits there, else over it
//                                  when it fits there, else on the side with more room when that has `least` px or more
//                                  (the list in the menu scrolls); null when neither side has `least`.
//   spotFor({band, x, w, h, rooms, cover}) -> spot | null   pure: the whole menu (no scrolling) beside the band in the
//                                  first room that holds it; with `cover` anywhere in the last room (side 'over')
//   placeAddMenu(el, plus) -> true   reads the page and places the shown menu `el` (left, top, max-height,
//                                  data-side). Rooms (agent page): the window less EDGE px under the view's bar
//                                  (.dv-bar: never covered), first only above the table at the bottom (.dv-preview)
//                                  when that table is under the +, then down to the window's edge. The whole menu
//                                  beside the row in the first room that holds it; in the Vertical column (nothing but
//                                  the + on its line) anywhere under the bar when beside does not fit; else beside the
//                                  row on the roomier side with the list scrolling, as before.

import { clamp } from '../../lib.js';

const EDGE = 8;
const GAP = 4;
export const LEAST = 160;   // the least height worth opening the menu in beside the row: the search box and ~4 lines

export function bandOf(plus, boxes, from = -Infinity, to = Infinity) {
  const mid = (plus.top + plus.bottom) / 2;
  let top = plus.top;
  let bottom = plus.bottom;
  for (const box of boxes) {
    if (box.top > mid || box.bottom < mid || box.right < from || box.left > to) continue;
    top = Math.min(top, box.top);
    bottom = Math.max(bottom, box.bottom);
  }
  return { top, bottom };
}

export function placeMenu({ band, x, w, h, limits, gap = GAP, least = LEAST }) {
  const below = limits.bottom - (band.bottom + gap);
  const above = band.top - gap - limits.top;
  let side;
  if (h <= below) side = 'bottom';
  else if (h <= above) side = 'top';
  else if (Math.max(below, above) >= least) side = below >= above ? 'bottom' : 'top';
  else return null;
  const height = Math.min(h, side === 'bottom' ? below : above);
  const top = side === 'bottom' ? band.bottom + gap : band.top - gap - height;
  const left = clamp(x, limits.left, Math.max(limits.left, limits.right - w));
  return { side, left, top, height };
}

/** Where the WHOLE menu stands (no scrolling), else null (agent page): under or over the band in each room in turn - the
 *  room above the table at the bottom, then the room down to the window's edge (over that table) - and, with `cover`
 *  (nothing but the + on its line: the Vertical column), anywhere in the last room, as near under the + as it fits
 *  (side 'over'). Pure; rooms are {top, bottom, left, right}. */
export function spotFor({ band, x, w, h, rooms, cover = false, gap = GAP }) {
  for (const limits of rooms) {
    const spot = placeMenu({ band, x, w, h, limits, gap, least: Infinity });
    if (spot) return spot;
  }
  const last = rooms[rooms.length - 1];
  if (!cover || !last || h > last.bottom - last.top) return null;
  const top = clamp(band.bottom + gap, last.top, last.bottom - h);
  return { side: 'over', left: clamp(x, last.left, Math.max(last.left, last.right - w)), top, height: h };
}

export function placeAddMenu(el, plus) {
  const vw = document.documentElement.clientWidth;
  const vh = document.documentElement.clientHeight;
  el.style.maxHeight = '';
  const w = el.offsetWidth;
  const h = el.offsetHeight;
  const at = plus.getBoundingClientRect();
  const whole = { top: EDGE, bottom: vh - EDGE, left: EDGE, right: vw - EDGE };
  // never over the view's bar (the table's name, Map | Flow, the layout switch) standing above the + (agent page)
  const bar = document.querySelector('.dv-bar');
  if (bar) {
    const b = bar.getBoundingClientRect();
    if (b.height > 0 && b.bottom <= at.top) whole.top = Math.max(whole.top, b.bottom + GAP);
  }
  const limits = { ...whole };
  const table = document.querySelector('.dv-preview');
  if (table) {
    const t = table.getBoundingClientRect();
    if (t.height > 0 && t.top > (at.top + at.bottom) / 2) limits.bottom = Math.min(limits.bottom, t.top - EDGE);
  }
  const x = clamp(at.left, limits.left, Math.max(limits.left, limits.right - w));
  const world = plus.closest('.fg-world');
  const view = plus.closest('.fg-view');
  const seen = view ? view.getBoundingClientRect() : null;
  const boxes = world ? [...world.querySelectorAll('.fg-node')].map((node) => {
    const r = node.getBoundingClientRect();
    // only the part of a node that is in sight counts: a tall cell running out of the view does not push the menu away
    return seen ? { left: r.left, right: r.right, top: Math.max(r.top, seen.top), bottom: Math.min(r.bottom, seen.bottom) } : r;
  }).filter((r) => r.bottom > r.top) : [];
  const band = bandOf(at, boxes, x, x + w);
  const alone = band.top === at.top && band.bottom === at.bottom;   // no node on the +'s line (the Vertical column)
  // whole beside the band, first above the table at the bottom, then over it; else the list scrolls (as before)
  const spot = spotFor({ band, x, w, h, rooms: [limits, whole], cover: alone })
    || placeMenu({ band, x, w, h, limits: whole })
    || placeMenu({ band: { top: at.top, bottom: at.bottom }, x, w, h, limits: whole, least: 0 });
  el.style.maxHeight = `${Math.max(0, Math.round(spot.height))}px`;
  el.style.left = `${Math.round(spot.left)}px`;
  el.style.top = `${Math.round(spot.top)}px`;
  el.dataset.side = spot.side;
  return true;
}

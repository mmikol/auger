// The measures of the Vertical layout (layout.js, flow-column.js, map.js), as pure rules: no DOM, no Preact, so
// they run under `node --test` (tests/verification/js/data-layout.test.mjs).
//
//   PAD                          px left free on either side of a column: the canvas' padding (24, css/flow.css
//                                .fg-size) and, on the left, the zoom tools standing upright there (css/layout.css,
//                                40 px wide, 8 px from the edge); the right is as wide, so the column stays in the
//                                middle and never runs under the tools
//   COLUMN                       flow {max, min}: a Flow card's width; map {max, min}: a Map cell's; gapY: px
//                                between two cards (the "+" stands in it)
//   CHIP_ROW                     px of one row of chips (css/layout.css .fv-chips: 24 px and 6 px above)
//   CARD                         px of a Flow card's head and line (css/layout.css .fv-card); a card is measured
//                                once drawn, this is what it is expected to take before
//   VIEW                         {least, most, step, room}: a view's body is dragged from its kind's minHeight (else
//                                least) to most (app/steps.py VIEW_HEIGHT); the grip moves it by step px per key
//                                (four times with Shift); room is the px above and under the body (margin, grip)
//   columnWidth(room, {max, min})   a card's or a cell's width: the room less PAD on each side, at most max, at
//                                least min; max while the room is not known (0)
//   chipsHeight(n)               px the chip rows of a chain node take: one for its tables read (n.inputs), one for
//                                its tables made (n.outputs), each only when it has some
//   viewHeight(params, kind, dragged)   px of a view's body: `dragged` (while the grip moves), else params.height
//                                (a whole number), else kind.height, else 240; never under the kind's least (its
//                                minHeight, else VIEW.least), never over VIEW.most; rounded
//   cardHeight(n, kindOf)        what a Flow card is expected to take: CARD, its chips, and the body of a view
//                                that is on (kindOf(type) -> the registered kind)

export const PAD = 56;
export const COLUMN = {
  flow: { max: 880, min: 320 },
  map: { max: 960, min: 360 },
  gapY: 36,
};
export const CHIP_ROW = 30;
export const CARD = 62;
export const VIEW = { least: 120, most: 4000, step: 16, room: 22 };

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

export function columnWidth(room, { max, min }) {
  if (!(room > 0)) return max;
  return Math.round(clamp(room - 2 * PAD, min, max));
}

export const chipsHeight = (n) => ((n.inputs && n.inputs.length ? CHIP_ROW : 0) + (n.outputs && n.outputs.length ? CHIP_ROW : 0));

export function viewHeight(params, kind, dragged = null) {
  const least = (kind && kind.minHeight) || VIEW.least;
  const want = dragged != null ? dragged : params && Number.isInteger(params.height) ? params.height : (kind && kind.height) || 240;
  return Math.round(clamp(want, least, VIEW.most));
}

export function cardHeight(n, kindOf) {
  let h = CARD + chipsHeight(n);
  const step = n.type === 'step' ? n.step : null;
  if (step && step.op === 'view' && step.enabled !== false) h += viewHeight(step.params, kindOf(step.params.type)) + VIEW.room;
  return h;
}

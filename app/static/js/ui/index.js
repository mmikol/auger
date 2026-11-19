// Auger UI kit: the single import point.   import { Button, Dialog, toast } from './ui/index.js'
// Styles are in css/ui.css (classes are prefixed ui-). Every component is keyboard reachable, has a
// visible :focus-visible ring and renders text from data as text.
//
// CONVENTIONS (true for everything below)
//   value / onChange   controlled; onChange receives the VALUE (never the DOM event).
//   class              extra class names for the root element.
//   innerRef           ref object or callback for the main DOM element (Preact strips `ref` on components).
//   ...rest            every other prop (id, title, aria-*, data-*, onKeyDown ...) lands on the main element.
//   size               'sm' 24 px | 'md' 28 px (default) | 'lg' 32 px.
//   keys               a shortcut in registry syntax ('j', 'mod+enter', 'shift+mod+z'). It is only SHOWN;
//                      register the handler with shortcuts.register / useShortcut.
//   icon               an icon name from ICON_NAMES.
//   Tooltip on any element (also non-Preact DOM): data-tip="text", optional data-tip-keys="mod+k",
//   data-tip-place="top|bottom|left|right".
//
// ACTIONS
//   Button        {variant: 'default'|'primary'|'ghost'|'danger', size, icon, iconRight, keys, busy, disabled,
//                  pressed, block, href, type = 'button', onClick, children}
//                 pressed true/false makes it a toggle (aria-pressed); href renders an <a>; busy shows a
//                 spinner and ignores clicks.
//   IconButton    {icon, label, variant = 'ghost', size, keys, pressed, disabled, busy, href, onClick, tip = true}
//                 label is required: it is the accessible name and the tooltip.
//   Kbd           {keys} or children                    a key hint, printed for the platform (Cmd / Ctrl)
//   Icon          {name, size = 16, fill = false, label}   inline SVG, stroke 1.5, currentColor
//   ICON_NAMES    string[]
//   TypeGlyph     {family}                              glyph for a column family: text|int|decimal|bool|date|datetime|other
//   Spinner       {size = 14, label = 'Working'}        inline use only (inside a button or a line of text)
//
// FIELDS
//   Field         {label, hint, error, children}        label above one control; error replaces hint
//   TextField     {value, onChange, onCommit, onCancel, placeholder, size, icon, suffix, type = 'text', invalid,
//                  disabled, readOnly, clearable, selectOnFocus, autoFocus, label}
//                 onCommit(value) on Enter and on blur after a change; onCancel() on Escape.
//   NumberField   {value: number|null, onChange(number|null), min, max, step = 1, unit, placeholder, size,
//                  invalid, disabled, autoFocus, label}  reads "1,234.5"; Up/Down step (Shift x10); blank is null
//   TextArea      {value, onChange, onCommit, rows = 2, maxRows = 12, placeholder, mono, disabled, autoFocus, label}
//                 grows with its text; onCommit(value) on Cmd/Ctrl+Enter and on blur after a change
//   Select        {options: [{value, label, disabled?}], value, onChange, placeholder, size, disabled, label}
//                 a native select; values may be any type
//   Combobox      {options: [{value, label?, family?, hint?, disabled?}] | string[], value, onChange(value, option),
//                  placeholder, size, disabled, clearable, emptyText = 'No match', autoFocus, label}
//                 type-to-filter picker (columns); shows a TypeGlyph when the option has a family
//   MultiCombobox {options, value: any[], onChange(values), placeholder, size, disabled, max, emptyText, label}
//   Checkbox      {checked, indeterminate, onChange(checked), disabled, children}
//   Switch        {checked, onChange(checked), disabled, size, label, children}    label when there are no children
//   Segmented     {options: [{value, label, icon?, tip?, disabled?}], value, onChange, size, label}
//   Tabs          {tabs: [{id, label, count?, icon?, keys?, disabled?}], value, onChange(id), label}
//                 renders the tab strip only; give your panel role="tabpanel"
//
// OVERLAYS (native <dialog> and the popover attribute; focus trap, Escape and focus return are the browser's)
//   Dialog        {open, onClose(reason), title, description, size: 'sm'|'md'|'lg'|'xl', footer, onConfirm,
//                  dismissable = true, children}
//                 modal; Escape, the X and a click outside call onClose; Cmd/Ctrl+Enter calls onConfirm.
//                 It never closes itself: keep `open` true when an action fails. Children render only while open.
//   Sheet         {open, onClose, title, description, side: 'right'|'left'|'bottom', size (px), footer, onConfirm,
//                  modal = true, children}               a Dialog docked to an edge; modal = false leaves the page usable
//   Popover       {trigger, placement = 'bottom-start', open, onOpenChange(open), label, class, children}
//                 trigger: (props) => vnode; spread props on a <button> / Button / IconButton.
//                 children: vnodes or ({close}) => vnodes. Omit `open` for self-managed.
//   Menu          {trigger, placement = 'bottom-start', label, at: {x, y}, onClose, class, children}
//                 with `at` (no trigger) it opens at that point when mounted: the context-menu form.
//   MenuItem      {icon, keys, hint, checked, danger, disabled, href, keepOpen, onSelect(event), children}
//   MenuLabel     {children}        MenuSeparator {}
//   Tooltip       {text, keys, placement = 'top', children}     wrapper form of data-tip
//   toast(message, {kind: 'info'|'success'|'warn'|'error', hint, action: {label, run, keys?}, undo: fn,
//                   duration: ms (0 = stays), id}) -> id       undo adds an "Undo" button; a new toast replaces
//                 the previous one (errors stay until dismissed or 10 s). Works above open dialogs.
//   dismissToast(id?)                                    one toast, or all
//   placeNear(el, anchorRect, placement = 'bottom-start', gap = 4)   position a shown popover element
//
// STATUS AND FEEDBACK
//   Badge         {kind: 'neutral'|'accent'|'good'|'warn'|'critical', icon, children}   status kinds get an icon
//   Chip          {icon, count, selected, disabled, onClick, onRemove, removeLabel = 'Remove', children}
//   Banner        {kind: 'info'|'warn'|'critical', icon, action, onDismiss, children}
//   ProgressLine  {active, delay = 150, onCancel}        2 px line at the top of the nearest positioned
//                 ancestor after `delay` ms; "Still working..." (+ Cancel when onCancel) after 2 s
//   EmptyState    {icon, title, action, compact, children}
//   ErrorBox      {title, safe, next, actions, details, error, compact}
//                 what happened / what is safe / what next, with a folded Details. Pass `error` (ApiError or
//                 Error) to fill title, next and details from it.
//
// LAYOUT
//   usePane       (storageKey, {initial, min, max}) -> {size, collapsed, min, max, initial, set(px), reset(), toggle(), style(direction)}
//   PaneHandle    {pane, direction: 'row'|'column', edge: 'end'|'start', label, collapsible, onResize(px)}
//                 the divider of a pane a view lays out itself: drag, arrow keys, double click to reset, and
//                 a tab that hides the pane and brings it back. Size and hidden state are remembered under
//                 storageKey. The neighbour that takes the rest has the class ui-pane-fill.
//
// Skeleton placeholders do not exist on purpose: keep the previous content on screen and dim it.

export { Icon, ICON_NAMES, TypeGlyph } from './icon.js';
export { Button, IconButton, Kbd, Spinner } from './button.js';
export { Field, TextField, NumberField, TextArea, Select, Checkbox, Switch } from './fields.js';
export { Combobox, MultiCombobox } from './combobox.js';
export { Tabs, Segmented } from './tabs.js';
export { Dialog, Sheet } from './overlay.js';
export { Popover, Menu, MenuItem, MenuLabel, MenuSeparator, placeNear } from './popover.js';
export { Tooltip } from './tooltip.js';
export { toast, dismissToast } from './toast.js';
export { Badge, Chip, Banner, ProgressLine, EmptyState, ErrorBox } from './feedback.js';
export { PaneHandle, usePane } from './splitter.js';

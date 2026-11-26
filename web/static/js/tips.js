/**
 * The app's own tooltips, for anything marked data-tip. The browser's title tooltips can't be styled,
 * show late, and never appear on keyboard focus. One bubble is shared, fixed to the window so a
 * scrolling card or table can't cut it off, and filled as text, never markup.
 */
const GAP_PX = 8;
const EDGE_PX = 8;

let bubble = null;
let anchor = null;

function ensureBubble() {
  if (!bubble?.isConnected) {
    bubble = document.createElement('div');
    bubble.className = 'app-tip';
    bubble.id = 'app-tip';
    bubble.setAttribute('role', 'tooltip');
    bubble.hidden = true;
    document.body.append(bubble);
  }
  return bubble;
}

function place(target) {
  const rect = target.getBoundingClientRect();
  const tip = bubble.getBoundingClientRect();
  // Below by default, above when there's no room, and kept inside the window either way.
  const below = rect.bottom + GAP_PX;
  const top = below + tip.height > window.innerHeight - EDGE_PX ? rect.top - GAP_PX - tip.height : below;
  const left = Math.min(Math.max(EDGE_PX, rect.left + rect.width / 2 - tip.width / 2), window.innerWidth - EDGE_PX - tip.width);
  bubble.style.top = `${Math.max(EDGE_PX, top)}px`;
  bubble.style.left = `${left}px`;
}

function show(target) {
  const text = target.dataset.tip;
  if (!text) return;
  hide();
  ensureBubble();
  // A question window is in the browser's top layer, which a bubble on the page can't cover.
  const layer = target.closest('dialog') || document.body;
  if (bubble.parentElement !== layer) layer.append(bubble);
  bubble.textContent = text;
  bubble.hidden = false;
  anchor = target;
  anchor.setAttribute('aria-describedby', bubble.id);
  place(target);
}

function hide() {
  if (anchor) anchor.removeAttribute('aria-describedby');
  anchor = null;
  if (bubble) bubble.hidden = true;
}

function tipped(event) {
  return event.target instanceof Element ? event.target.closest('[data-tip]') : null;
}

document.addEventListener('pointerover', (event) => {
  const target = tipped(event);
  if (target && target !== anchor) show(target);
  else if (!target && anchor && document.activeElement !== anchor) hide();
});
document.addEventListener('focusin', (event) => {
  const target = tipped(event);
  if (target) show(target);
});
document.addEventListener('focusout', (event) => { if (tipped(event) === anchor) hide(); });
document.addEventListener('click', hide, true);
// Only the bubble closes, so Escape on a tooltip inside a window leaves the window open.
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && anchor) {
    hide();
    event.stopPropagation();
  }
}, true);
// The page scrolls to show a term as the pointer reaches it, so the bubble follows rather than closing.
const follow = () => {
  if (!anchor) return;
  if (anchor.isConnected) place(anchor);
  else hide();
};
window.addEventListener('scroll', follow, true);
window.addEventListener('resize', follow);

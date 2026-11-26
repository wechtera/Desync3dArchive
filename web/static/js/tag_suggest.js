/**
 * Existing tags listed under a tag box as you type: the exact tag first, then tags starting with the
 * text, then the rest, each most used first. It replaces the browser's datalist, which couldn't be
 * styled and sorted A to Z, so a typo used once came before the tag used 552 times.
 * Tag names go in as text, never as markup, as in dialogs.js.
 */
import { fetchTags } from './api.js';

const TYPING_DELAY_MS = 120;
// About six rows before the list scrolls.
const LIST_MAX_PX = 240;
const EDGE_GAP_PX = 8;
// With less room than this below the box, the list opens above it instead.
const MIN_ROOM_BELOW_PX = 140;

let listCount = 0;

// The server's clean_tag, so the part shown as matching is the part that matched.
function cleanTag(text) {
  return text.trim().toLowerCase().replace(/[\s-]+/g, '-').replace(/^-+|-+$/g, '');
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function wrap(input) {
  const box = element('div', 'tag-suggest-box');
  input.replaceWith(box);
  box.append(input);
  return box;
}

/**
 * Gives a tag box its list. Calling it again for the same box swaps the options only, because a
 * re-render can keep the box while the model it belongs to changes.
 *
 * options.onPick(name): a tag was chosen, by a click or by Enter on a highlighted row.
 * options.onEnter(text): Enter with no row highlighted. Without it, Enter does what it did before.
 * options.exclude(): names to leave out, such as the tags a model already has.
 * options.noMatch: { text, link, onLink(text) } for when nothing matches.
 */
export function attachTagSuggestions(input, options) {
  if (input.tagSuggest) {
    input.tagSuggest.options = options;
    return input.tagSuggest;
  }
  const box = input.parentElement?.classList.contains('tag-suggest-box') ? input.parentElement : wrap(input);
  const list = element('div', 'tag-suggest-list');
  list.id = `tag-suggest-${++listCount}`;
  list.setAttribute('role', 'listbox');
  list.hidden = true;
  box.append(list);
  input.setAttribute('role', 'combobox');
  input.setAttribute('aria-autocomplete', 'list');
  input.setAttribute('aria-controls', list.id);
  input.setAttribute('aria-expanded', 'false');
  input.autocomplete = 'off';

  const state = { options, items: [], active: -1, timer: null, asked: 0, open: false };
  input.tagSuggest = state;

  // Fixed, so the list isn't cut off by a scrolling window such as a model's details. A blurred or
  // transformed parent moves what fixed is measured from, so the first placing is measured and corrected.
  function place() {
    const rect = input.getBoundingClientRect();
    const below = window.innerHeight - rect.bottom - EDGE_GAP_PX;
    const above = rect.top - EDGE_GAP_PX;
    const up = below < MIN_ROOM_BELOW_PX && above > below;
    box.classList.toggle('above', up);
    list.style.maxHeight = `${Math.max(0, Math.min(LIST_MAX_PX, up ? above : below))}px`;
    list.style.width = `${rect.width}px`;
    list.style.left = `${rect.left}px`;
    list.style.top = `${rect.bottom}px`;
    const shown = list.getBoundingClientRect();
    const dx = shown.left - rect.left;
    const dy = shown.top - rect.bottom;
    list.style.left = `${rect.left - dx}px`;
    list.style.top = `${(up ? rect.top - shown.height : rect.bottom) - dy}px`;
  }

  function show(open) {
    if (state.open === open) return;
    state.open = open;
    list.hidden = !open;
    box.classList.toggle('open', open);
    input.setAttribute('aria-expanded', String(open));
    if (open) {
      window.addEventListener('scroll', place, true);
      window.addEventListener('resize', place);
    } else {
      window.removeEventListener('scroll', place, true);
      window.removeEventListener('resize', place);
      input.removeAttribute('aria-activedescendant');
      state.active = -1;
    }
  }

  function highlight(index) {
    state.active = index;
    [...list.querySelectorAll('[role="option"]')].forEach((row, i) => {
      row.setAttribute('aria-selected', String(i === index));
      if (i === index) {
        input.setAttribute('aria-activedescendant', row.id);
        row.scrollIntoView({ block: 'nearest' });
      }
    });
    if (index < 0) input.removeAttribute('aria-activedescendant');
  }

  function pick(index) {
    const chosen = state.items[index];
    show(false);
    if (chosen) state.options.onPick?.(chosen.name);
  }

  function nameWithMatch(name, query) {
    const holder = element('span', 'tag-suggest-name');
    const at = query ? name.indexOf(query) : -1;
    if (at < 0) {
      holder.textContent = name;
      return holder;
    }
    holder.append(name.slice(0, at), element('strong', '', name.slice(at, at + query.length)), name.slice(at + query.length));
    return holder;
  }

  function draw(text, tags) {
    const query = cleanTag(text);
    const skip = new Set(state.options.exclude?.() || []);
    state.items = tags.filter(tag => !skip.has(tag.name));
    state.active = -1;
    list.replaceChildren();
    state.items.forEach((tag, i) => {
      const row = element('div', 'tag-suggest-option');
      row.id = `${list.id}-${i}`;
      row.setAttribute('role', 'option');
      row.setAttribute('aria-selected', 'false');
      row.dataset.name = tag.name;
      row.append(nameWithMatch(tag.name, query), element('span', 'tag-suggest-uses', tag.uses.toLocaleString()));
      row.addEventListener('click', () => pick(i));
      list.append(row);
    });
    if (!state.items.length) {
      const empty = element('div', 'tag-suggest-empty');
      const { noMatch = {} } = state.options;
      if (skip.has(query)) {
        empty.textContent = 'Already added.';
      } else {
        empty.append(element('span', '', noMatch.text || 'No matches found.'));
        if (noMatch.link) {
          const link = element('button', 'link-btn tag-suggest-new', noMatch.link);
          link.type = 'button';
          link.addEventListener('click', () => {
            show(false);
            noMatch.onLink?.(query);
          });
          empty.append(' ', link);
        }
      }
      list.append(empty);
    }
    show(true);
    place();
  }

  async function refresh(first = false) {
    const text = input.value;
    if (!cleanTag(text)) {
      show(false);
      return;
    }
    const asked = ++state.asked;
    try {
      const { tags } = await fetchTags(text, true);
      // A slower answer to an earlier keystroke mustn't replace the list for what's typed now.
      if (asked === state.asked && document.activeElement === input) {
        draw(text, tags);
        // Down on a closed list opens it on its first tag, as a select box does.
        if (first && state.items.length) highlight(0);
      }
    } catch {
      show(false);
    }
  }

  input.addEventListener('input', () => {
    clearTimeout(state.timer);
    state.timer = setTimeout(refresh, TYPING_DELAY_MS);
  });
  input.addEventListener('focus', () => { if (cleanTag(input.value)) refresh(); });
  input.addEventListener('blur', () => show(false));
  // Keeps the focus in the box, so choosing a row or dragging the scrollbar doesn't close the list first.
  list.addEventListener('mousedown', (event) => event.preventDefault());
  input.addEventListener('keydown', (event) => {
    const count = state.items.length;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      if (!state.open) refresh(true);
      else if (count) highlight(Math.min(count - 1, state.active + 1));
    } else if (event.key === 'ArrowUp' && state.open) {
      event.preventDefault();
      highlight(Math.max(-1, state.active - 1));
    } else if (event.key === 'Enter') {
      if (state.open && state.active >= 0) {
        // Also stops a dialog's form from submitting the half-typed text.
        event.preventDefault();
        event.stopPropagation();
        pick(state.active);
      } else if (state.options.onEnter) {
        event.preventDefault();
        show(false);
        state.options.onEnter(input.value);
      }
    } else if (event.key === 'Escape' && state.open) {
      // Closes only the list. The window or question behind it stays open.
      event.preventDefault();
      event.stopPropagation();
      show(false);
    } else if (event.key === 'Tab') {
      show(false);
    }
  });
  return state;
}

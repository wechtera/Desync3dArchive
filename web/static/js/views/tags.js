/**
 * views/tags.js - The one place tags are managed. Elsewhere you can only choose an existing tag.
 */

import { actions, registerActions } from '../actions.js';
import { html, render } from '../template.js';
import { fetchTagDuplicates, fetchTags, postTag } from '../api.js';
import { showToast } from './settings.js';
import { confirmAction, notifyError, promptText } from '../dialogs.js';
import { attachTagSuggestions } from '../tag_suggest.js';
import { parseServerTime, plural } from '../utils.js';

const SEARCH_DELAY_MS = 250;
// About a screen of groups at a time. There were 681 on 2026-11-25.
const GROUPS_PER_PAGE = 30;
// Safe to tick for the owner: a plural, or the same letters. One letter off can be another word,
// such as soldier and holder, so those wait for a person to tick them.
const TICKED_REASONS = new Set(['plural', 'same letters']);

let searchTimer = null;
let mode = 'all';
let duplicates = null;
let checkedAt = null;
let checking = false;
let groupsShown = GROUPS_PER_PAGE;
const choices = new Map();

async function act(payload, done) {
  try {
    await postTag(payload);
    showToast(done);
    duplicates = null;
    await loadTagsPage();
  } catch (err) {
    notifyError(err.message);
  }
}

async function renameTag(name) {
  const next = await promptText(`Rename ${name}. Using an existing tag merges them.`, {
    title: 'Rename tag', value: name, confirmLabel: 'Rename',
    attach: (field) => attachTagSuggestions(field, {
      onPick: (picked) => { field.value = picked; },
      exclude: () => [name],
      noMatch: { text: 'No matches found. Rename gives it this new name.' },
    }),
  });
  if (next && next.trim() !== name) act({ action: 'rename', name, new_name: next }, `Renamed ${name}.`);
}

async function deleteTag(name, uses) {
  const remove = await confirmAction(`Delete ${name} from ${uses} items? Imports won't add it back.`, {
    title: 'Delete tag', confirmLabel: 'Delete', danger: true,
  });
  if (remove) act({ action: 'delete', name }, `Deleted ${name}.`);
}

function createTag() {
  const box = document.getElementById('tag-new');
  if (box.value.trim()) act({ action: 'create', name: box.value }, 'Tag created.');
}

function search(event) {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => loadTagsPage(event.target.value), SEARCH_DELAY_MS);
}

function showMode(next) {
  mode = next;
  groupsShown = GROUPS_PER_PAGE;
  // Opening the view always looks again, so it never shows an answer from before an ingestion.
  if (next === 'duplicates') duplicates = null;
  loadTagsPage();
}

// The owner asked for a way to look again on demand. The groups are worked out from today's tags
// each time, so this is only a fresh request; ticks on a group that hasn't changed are kept.
async function checkAgain() {
  checking = true;
  // The groups already shown stay while it looks, with the button saying so.
  await loadTagsPage();
  try {
    duplicates = await fetchTagDuplicates();
    checkedAt = new Date();
    showToast(`Checked again: ${plural(duplicates.groups.length, 'group')} of likely duplicates.`);
  } catch (err) {
    notifyError(`Couldn't check again: ${err.message}`);
  } finally {
    checking = false;
  }
  await loadTagsPage();
}

function linkBetween(group, a, b) {
  return group.links.find(l => (l.a === a && l.b === b) || (l.a === b && l.b === a));
}

function ticked(group, keep) {
  return new Set(group.tags.map(t => t.name).filter(n => n !== keep && TICKED_REASONS.has(linkBetween(group, keep, n)?.reason)));
}

function choiceFor(group) {
  if (!choices.has(group.signature)) {
    const keep = group.tags[0].name;
    choices.set(group.signature, { keep, merge: ticked(group, keep) });
  }
  return choices.get(group.signature);
}

function reasonFor(group, keep, name) {
  if (name === keep) return 'kept';
  const direct = linkBetween(group, keep, name);
  if (direct) return direct.reason;
  // Grouped through another tag, such as holder through solder to soldier.
  const via = group.links.find(l => l.a === name || l.b === name);
  return via ? `like ${via.a === name ? via.b : via.a}` : '';
}

function setKeep(group, keep) {
  choices.set(group.signature, { keep, merge: ticked(group, keep) });
  loadTagsPage();
}

function setMerge(group, name, on) {
  const choice = choiceFor(group);
  if (on) choice.merge.add(name);
  else choice.merge.delete(name);
  loadTagsPage();
}

async function mergeGroup(group) {
  const { keep, merge } = choiceFor(group);
  const names = [...merge];
  const sure = await confirmAction(
    `Merge ${names.join(', ')} into ${keep}? Every model and collection with them gets ${keep} instead. `
    + `The old spellings are remembered, so a scan that brings one in again gives ${keep}. `
    + 'The items can\'t be split back apart later.',
    { title: 'Merge tags', confirmLabel: `Merge ${plural(names.length, 'tag')}`, danger: true },
  );
  if (!sure) return;
  choices.delete(group.signature);
  act({ action: 'merge', name: keep, names }, `Merged ${plural(names.length, 'tag')} into ${keep}.`);
}

function setAside(group) {
  choices.delete(group.signature);
  act({ action: 'not_duplicates', names: group.tags.map(t => t.name) }, 'Set aside. It comes back if a tag joins the group.');
}

async function unmerge(spelling) {
  const sure = await confirmAction(
    `Make ${spelling.name} a tag of its own again? Scans from now on keep it as ${spelling.name}. `
    + `Items merged earlier keep ${spelling.merged_into}.`,
    { title: 'Stop merging', confirmLabel: 'Make it a tag again' },
  );
  if (sure) act({ action: 'unmerge', name: spelling.name }, `${spelling.name} is a tag of its own again.`);
}

function drawMerged(merged) {
  if (!merged.length) return '';
  return html`
    <details class="tag-merged" id="tag-merged">
      <summary class="font-sm">Merged spellings (${merged.length.toLocaleString()}): a scan that brings one in gives the tag it was merged into</summary>
      <table class="table-compact" id="tag-merged-table">
        <thead><tr><th>Spelling</th><th>Becomes</th><th>Merged</th><th></th></tr></thead>
        <tbody>
          ${merged.map(m => html`
            <tr>
              <td class="tag-dupe-name">${m.name}</td>
              <td class="tag-dupe-name">${openTag(m.merged_into)}</td>
              <td class="font-xs text-dim">${parseServerTime(m.merged_at)?.toLocaleString() || m.merged_at || ''}</td>
              <td class="tag-actions"><button type="button" class="btn-pill font-xs tag-unmerge" @click=${() => unmerge(m)}>Make It a Tag Again</button></td>
            </tr>
          `)}
        </tbody>
      </table>
    </details>
  `;
}

function bringBack() {
  act({ action: 'bring_back_duplicates' }, 'Every group set aside is listed again.');
}

// To see what a tag is on before deciding. The filter counts a model's collections' tags too, and the
// group's ticks are kept for when you come back.
const openTag = (name) => html`<button type="button" class="link-btn tag-open-page" data-tip=${`Show the models and collections tagged ${name}`}
  @click=${() => actions.showTag(name)}>${name}</button>`;

function drawGroup(group, index) {
  const choice = choiceFor(group);
  return html`
    <div class="tag-dupe-group" data-signature=${group.signature}>
      <table class="table-compact tag-dupe-table">
        <thead><tr><th>Keep</th><th>Merge</th><th>Tag</th><th>Used</th><th>Why it's here</th></tr></thead>
        <tbody>
          ${group.tags.map(t => html`
            <tr>
              <td><input type="radio" name=${`tag-keep-${index}`} aria-label=${`Keep ${t.name}`} .checked=${t.name === choice.keep} @change=${() => setKeep(group, t.name)}></td>
              <td><input type="checkbox" aria-label=${`Merge ${t.name}`} .checked=${choice.merge.has(t.name)} ?disabled=${t.name === choice.keep} @change=${(e) => setMerge(group, t.name, e.target.checked)}></td>
              <td class="tag-dupe-name">${openTag(t.name)}</td>
              <td class="font-mono font-xs">${t.uses.toLocaleString()}</td>
              <td class="text-dim font-xs">${reasonFor(group, choice.keep, t.name)}</td>
            </tr>
          `)}
        </tbody>
      </table>
      <div class="tag-dupe-actions">
        <button type="button" class="btn-pill btn-action-primary font-xs tag-dupe-merge" ?disabled=${!choice.merge.size} @click=${() => mergeGroup(group)}>
          ${choice.merge.size ? `Merge ${plural(choice.merge.size, 'tag')} into ${choice.keep}` : 'Tick tags to merge'}
        </button>
        <button type="button" class="btn-pill font-xs tag-dupe-aside" @click=${() => setAside(group)}>Not duplicates</button>
      </div>
    </div>
  `;
}

function drawDuplicates(query) {
  const text = query.trim().toLowerCase();
  const groups = duplicates.groups.filter(g => !text || g.tags.some(t => t.name.includes(text)));
  const shown = groups.slice(0, groupsShown);
  const tagCount = duplicates.groups.reduce((sum, g) => sum + g.tags.length, 0);
  return html`
    <div class="tag-dupes-check">
      <button type="button" class="btn-pill font-xs" id="tag-dupes-check" ?disabled=${checking} @click=${checkAgain}
        data-tip="Looks for likely duplicates again among today's tags, such as ones an ingestion added since this page opened. Merging or setting a group aside looks again by itself.">
        ${checking ? 'Checking...' : 'Check Again'}
      </button>
      <span class="text-dim font-xs" id="tag-dupes-checked">${checkedAt ? `Checked ${checkedAt.toLocaleString()}` : ''}</span>
    </div>
    <p class="text-dim font-sm" id="tag-dupes-summary">
      ${plural(duplicates.groups.length, 'group')} of tags that look alike, ${plural(tagCount, 'tag')} in all.
      Plurals and tags that differ only in punctuation or <code>&amp;</code> start ticked. One letter off can be another word,
      such as <code>battle</code> and <code>bottle</code>, so tick those yourself. Merging gives everything tagged with the
      ticked tags the one kept instead, and remembers the old spellings for later scans.
    </p>
    ${drawMerged(duplicates.merged || [])}
    ${duplicates.set_aside ? html`
      <p class="font-sm"><button type="button" class="link-btn" id="tag-dupes-bring-back" @click=${bringBack}>Show the ${plural(duplicates.set_aside, 'group')} set aside as not duplicates</button></p>
    ` : ''}
    ${text && !groups.length ? html`<p class="text-dim font-sm">No group has a tag containing ${text}.</p>` : ''}
    <div class="tag-dupe-grid" id="tag-dupes">${shown.map(drawGroup)}</div>
    ${groups.length > shown.length ? html`
      <button type="button" class="btn-pill" id="tag-dupes-more" @click=${() => { groupsShown += GROUPS_PER_PAGE; loadTagsPage(); }}>
        Show ${Math.min(GROUPS_PER_PAGE, groups.length - shown.length)} more of ${(groups.length - shown.length).toLocaleString()}
      </button>
    ` : ''}
  `;
}

function drawAll(listing, query) {
  const { tags, total } = listing;
  return html`
    ${tags.length < total ? html`<p class="text-dim font-sm" id="tags-capped">Showing ${tags.length} of ${total.toLocaleString()}. Search to narrow it down.</p>` : ''}
    <table class="table-compact" id="tags-table">
      <thead><tr><th>Tag</th><th>Used</th><th></th></tr></thead>
      <tbody>
        ${tags.map(t => html`
          <tr>
            <td><button type="button" class="link-btn tag-open-page" @click=${() => actions.showTag(t.name)}>${t.name}</button></td>
            <td class="font-mono font-xs">${t.uses.toLocaleString()}</td>
            <td class="tag-actions">
              <button type="button" class="btn-pill font-xs" @click=${() => renameTag(t.name)}>Rename</button>
              <button type="button" class="btn-pill font-xs btn-action-cancel" @click=${() => deleteTag(t.name, t.uses)}>Delete</button>
            </td>
          </tr>
        `)}
      </tbody>
    </table>
  `;
}

export async function loadTagsPage(query = document.getElementById('tag-search')?.value || '') {
  const page = document.getElementById('tags-page');
  if (!page) return;
  try {
    const listing = mode === 'all' ? await fetchTags(query) : null;
    if (mode === 'duplicates' && !duplicates) {
      duplicates = await fetchTagDuplicates();
      checkedAt = new Date();
    }
    const total = listing?.total;
    render(html`
      <div class="settings-panel">
        <div class="settings-panel-header">
          <div>
            <h2 class="settings-panel-title">Tags</h2>
            <div class="settings-panel-subtitle" id="tags-summary">${total !== undefined ? `${total.toLocaleString()} tags. ` : ''}Spaces become dashes, and a deleted tag stays deleted.</div>
          </div>
          <div class="segmented-control" role="group" aria-label="Which tags">
            <button type="button" class="segmented-btn ${mode === 'all' ? 'active' : ''}" id="tags-mode-all" @click=${() => showMode('all')}>All Tags</button>
            <button type="button" class="segmented-btn ${mode === 'duplicates' ? 'active' : ''}" id="tags-mode-duplicates" @click=${() => showMode('duplicates')}>Likely Duplicates</button>
          </div>
        </div>
        <div class="tag-toolbar">
          <input type="text" id="tag-search" placeholder=${mode === 'all' ? 'Search tags' : 'Find a group by tag'} aria-label="Search tags" spellcheck="false" .value=${query} @input=${search}>
          ${mode === 'all' ? html`
            <div class="tag-suggest-box"><input type="text" id="tag-new" placeholder="New tag" aria-label="New tag" spellcheck="false"></div>
            <button type="button" class="btn-pill" id="btn-tag-create" @click=${createTag}>Create</button>
          ` : ''}
        </div>
        ${mode === 'all' ? drawAll(listing, query) : drawDuplicates(query)}
      </div>
    `, page);
    const box = document.getElementById('tag-new');
    if (box) {
      // Shows what already exists before a near copy is made, such as dungeons beside dungeon.
      attachTagSuggestions(box, {
        onPick: (name) => {
          box.value = '';
          document.getElementById('tag-search').value = name;
          loadTagsPage(name);
        },
        onEnter: () => createTag(),
        noMatch: { text: 'No matches found. Create adds it.' },
      });
    }
  } catch (err) {
    render(html`<div class="table-msg text-alert">Failed loading tags: ${err.message}</div>`, page);
  }
}

function showTagsSection(showTags) {
  document.getElementById('tags-page').style.display = showTags ? 'block' : 'none';
  document.getElementById('stash-section').style.display = showTags ? 'none' : '';
  document.getElementById('stash-tab-tags').classList.toggle('active', showTags);
  document.getElementById('stash-tab-stashes').classList.toggle('active', !showTags);
}

export function switchStashSection(section) {
  showTagsSection(section === 'tags');
  if (section === 'tags') loadTagsPage();
}

/** Opens the Tags page with New tag filled in, from a tag box that found no match. */
export async function openNewTag(name = '') {
  actions.closeModal('model-view-modal');
  actions.switchTab('stashes');
  mode = 'all';
  showTagsSection(true);
  await loadTagsPage('');
  const box = document.getElementById('tag-new');
  if (box) {
    box.value = name;
    box.focus();
  }
}

registerActions({ switchStashSection, loadTagsPage, openNewTag });

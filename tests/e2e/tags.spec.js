// Tag boxes list existing tags under themselves as you type, and the Tags page finds likely duplicates.
const { test, expect } = require('@playwright/test');
const { watchPopups, answerQuestion } = require('./popups');

const HINTS = [
  ['dungeon', 237], ['dungeons', 552], ['dungeonsanddragons', 141], ['dungeonos', 1], ['dungeons&dragons', 1],
  ['dungeonsanddragoons', 1], ['dungeonsnaddragons', 1], ['dungeoncrawl', 12], ['dungeonmaster', 9], ['undead', 40],
];
const MODEL = {
  id: 7, name: 'Bloodstone Valley', category: 'Fantasy', state: 'proposed', cover_id: 3, image_url: null, designer_name: 'Mammoth Factory',
  groups: [{ id: 4, name: 'Gnolls' }], collections: [{ id: 3, name: 'Bloodstone Valley' }], tags: ['undead'], scales: [], artifacts: [],
};

async function mockTags(page) {
  const asked = [];
  await page.route('**/api/tags?*', (route) => {
    const url = new URL(route.request().url());
    const q = url.searchParams.get('q');
    asked.push(q);
    const tags = HINTS.filter(([name]) => name.includes(q)).map(([name, uses]) => ({ name, uses }));
    return route.fulfill({ json: { tags, total: 5168 } });
  });
  return asked;
}

async function openModel(page) {
  const posted = [];
  await page.route('**/api/catalog-models/7', (route) => route.fulfill({ json: MODEL }));
  await page.route('**/api/catalog-models/7/tags', (route) => {
    posted.push(route.request().postDataJSON());
    return route.fulfill({ json: { success: true } });
  });
  await page.goto('/');
  await page.evaluate(async () => (await import('/static/js/views/browse.js')).openBrowseModel(7));
  return posted;
}

test.describe('tag suggestions', () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize({ width: 1400, height: 900 });
  });

  test('the list hangs from the box, its width, and follows the typing', async ({ page }) => {
    await mockTags(page);
    await openModel(page);
    const box = page.locator('#tag-add');
    await box.fill('dungeon');
    const list = page.locator('#model-view-modal .tag-suggest-list');
    await expect(list.locator('.tag-suggest-option')).toHaveCount(9);
    const [boxAt, listAt] = [await box.boundingBox(), await list.boundingBox()];
    expect(Math.abs(listAt.x - boxAt.x)).toBeLessThanOrEqual(1);
    expect(Math.abs(listAt.width - boxAt.width)).toBeLessThanOrEqual(1);
    expect(Math.abs(listAt.y - (boxAt.y + boxAt.height))).toBeLessThanOrEqual(1);
    await expect(list.locator('.tag-suggest-option').nth(1)).toContainText('552');
    await expect(list.locator('.tag-suggest-option strong').first()).toHaveText('dungeon');
    await box.fill('dungeonm');
    await expect(list.locator('.tag-suggest-option')).toHaveCount(1);
    await expect(list).toContainText('dungeonmaster');
  });

  test('a long list scrolls and stays on screen', async ({ page }) => {
    await mockTags(page);
    await openModel(page);
    await page.locator('#tag-add').fill('dungeon');
    const list = page.locator('#model-view-modal .tag-suggest-list');
    await expect(list.locator('.tag-suggest-option')).toHaveCount(9);
    expect(await list.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true);
    const at = await list.boundingBox();
    expect(at.y + at.height).toBeLessThanOrEqual(900);
  });

  test('clicking a tag adds it to the model', async ({ page }) => {
    await mockTags(page);
    const posted = await openModel(page);
    await page.locator('#tag-add').fill('dungeon');
    await page.locator('.tag-suggest-option', { hasText: 'dungeons' }).first().click();
    await expect.poll(() => posted).toEqual([{ name: 'dungeons', action: 'add' }]);
    await expect(page.locator('#tag-add')).toHaveValue('');
  });

  test('arrow keys and Enter choose, and Escape closes only the list', async ({ page }) => {
    await mockTags(page);
    const posted = await openModel(page);
    const box = page.locator('#tag-add');
    await box.fill('dungeon');
    await expect(page.locator('.tag-suggest-option')).toHaveCount(9);
    await box.press('Escape');
    await expect(page.locator('#model-view-modal .tag-suggest-list')).toBeHidden();
    await expect(page.locator('#model-view-modal')).toBeVisible();
    await box.press('ArrowDown');
    const selected = page.locator('#model-view-modal .tag-suggest-option[aria-selected="true"]');
    await expect(selected).toContainText('dungeon237');
    await box.press('ArrowDown');
    await expect(selected).toContainText('dungeons552');
    await box.press('Enter');
    await expect.poll(() => posted).toEqual([{ name: 'dungeons', action: 'add' }]);
  });

  test('tags the model already has are left out', async ({ page }) => {
    await mockTags(page);
    await openModel(page);
    await page.locator('#tag-add').fill('undead');
    await expect(page.locator('.tag-suggest-empty')).toHaveText('Already added.');
  });

  test('no match says so and links to a new tag on the Tags page', async ({ page }) => {
    await mockTags(page);
    await openModel(page);
    await page.locator('#tag-add').fill('Gnoll King');
    const empty = page.locator('.tag-suggest-empty');
    await expect(empty).toContainText('No matches found.');
    await empty.locator('.tag-suggest-new').click();
    await expect(page.locator('#model-view-modal')).toBeHidden();
    await expect(page.locator('#tags-page')).toBeVisible();
    await expect(page.locator('#tag-new')).toHaveValue('gnoll-king');
    await expect(page.locator('#tag-new')).toBeFocused();
  });

  test('a model group adds the chosen tag to every model in it', async ({ page }) => {
    await mockTags(page);
    const posted = [];
    await page.route('**/api/model-groups/4', (route) => route.fulfill({ json: { id: 4, name: 'Gnolls', models: [MODEL] } }));
    await page.route('**/api/model-groups/4/tags', (route) => {
      posted.push(route.request().postDataJSON());
      return route.fulfill({ json: { success: true } });
    });
    await watchPopups(page, () => null);
    await page.goto('/');
    await page.evaluate(async () => (await import('/static/js/views/browse.js')).openBrowseGroup(4));
    await page.locator('#tag-add').fill('dungeon');
    await page.locator('.tag-suggest-option').first().click();
    await expect.poll(() => posted).toEqual([{ name: 'dungeon' }]);
  });

  test('the Models tag filter applies the chosen tag, and emptying it clears the filter', async ({ page }) => {
    await mockTags(page);
    const filtered = [];
    await page.route('**/api/models?*', (route) => {
      filtered.push(new URL(route.request().url()).searchParams.get('tag'));
      return route.fulfill({ json: { models: [], total: 0 } });
    });
    await page.goto('/#models');
    const box = page.locator('#model-tag-filter');
    await box.fill('dungeon');
    await page.locator('.tag-suggest-option', { hasText: 'dungeonsanddragons' }).click();
    await expect(box).toHaveValue('dungeonsanddragons');
    await expect.poll(() => filtered.at(-1)).toBe('dungeonsanddragons');
    await box.fill('');
    await expect.poll(() => filtered.at(-1)).toBeNull();
  });
});

test.describe('the Tags page', () => {
  test('Rename suggests a tag to merge into, and Escape leaves the question open', async ({ page }) => {
    await mockTags(page);
    let renamed = null;
    await page.route('**/api/tags', (route) => {
      if (route.request().method() === 'POST') renamed = route.request().postDataJSON();
      return route.fulfill({ json: { success: true } });
    });
    await watchPopups(page, () => null);
    await page.goto('/');
    await page.evaluate(async () => (await import('/static/js/actions.js')).actions.openNewTag(''));
    await page.locator('#tag-search').fill('dungeonos');
    await page.locator('#tags-table tr', { hasText: 'dungeonos' }).getByRole('button', { name: 'Rename' }).click();
    const field = page.locator('dialog.app-dialog[open] .app-dialog-input');
    await field.fill('dungeons');
    await expect(page.locator('dialog .tag-suggest-option').first()).toBeVisible();
    await field.press('Escape');
    await expect(page.locator('dialog .tag-suggest-list')).toBeHidden();
    await expect(page.locator('dialog.app-dialog[open]')).toBeVisible();
    await field.fill('dungeons');
    await page.locator('dialog .tag-suggest-option', { hasText: 'dungeonsanddragons' }).click();
    await expect(field).toHaveValue('dungeonsanddragons');
    await answerQuestion(page, 'confirm');
    await expect.poll(() => renamed).toEqual({ action: 'rename', name: 'dungeonos', new_name: 'dungeonsanddragons' });
  });

  test('New tag shows what already exists before a near copy is made', async ({ page }) => {
    await mockTags(page);
    await page.goto('/');
    await page.evaluate(async () => (await import('/static/js/actions.js')).actions.openNewTag(''));
    await page.locator('#tag-new').fill('dungeon');
    await expect(page.locator('#tags-page .tag-suggest-option')).toHaveCount(9);
    await page.locator('#tag-new').fill('gnoll-king');
    await expect(page.locator('#tags-page .tag-suggest-empty')).toHaveText('No matches found. Create adds it.');
  });

  const GROUPS = {
    groups: [
      {
        signature: 'fantasty\nfantasy\nfantasys', uses: 1918,
        tags: [{ name: 'fantasy', uses: 1914 }, { name: 'fantasty', uses: 2 }, { name: 'fantasys', uses: 2 }],
        links: [{ a: 'fantasty', b: 'fantasy', reason: 'one letter off' }, { a: 'fantasy', b: 'fantasys', reason: 'plural' }],
      },
      {
        signature: 'holder\nsoldier\nsolder', uses: 458,
        tags: [{ name: 'soldier', uses: 397 }, { name: 'solder', uses: 54 }, { name: 'holder', uses: 7 }],
        links: [{ a: 'solder', b: 'soldier', reason: 'one letter off' }, { a: 'holder', b: 'solder', reason: 'one letter off' }],
      },
    ],
    set_aside: 2,
    merged: [{ name: 'd&d', merged_into: 'dnd', merged_at: '2026-11-26 04:56:40' }],
  };

  async function openDuplicates(page) {
    const posted = [];
    await mockTags(page);
    await page.route('**/api/tags/duplicates', (route) => route.fulfill({ json: GROUPS }));
    await page.route('**/api/tags', (route) => {
      posted.push(route.request().postDataJSON());
      return route.fulfill({ json: { success: true } });
    });
    await page.goto('/');
    await page.evaluate(async () => (await import('/static/js/actions.js')).actions.openNewTag(''));
    await page.locator('#tags-mode-duplicates').click();
    await expect(page.locator('.tag-dupe-group')).toHaveCount(2);
    return posted;
  }

  const row = (page, group, name) => page.locator('.tag-dupe-group').nth(group).locator('tr', { hasText: name }).first();

  test('plurals start ticked, and one letter off waits for a person', async ({ page }) => {
    await openDuplicates(page);
    await expect(row(page, 0, 'fantasys').getByRole('checkbox')).toBeChecked();
    await expect(row(page, 0, 'fantasty').getByRole('checkbox')).not.toBeChecked();
    await expect(row(page, 1, 'holder')).toContainText('like solder');
    await expect(page.locator('.tag-dupe-group').nth(1).locator('.tag-dupe-merge')).toBeDisabled();
  });

  test('Merge sends the kept tag and the ticked ones after a question', async ({ page }) => {
    const posted = await openDuplicates(page);
    await watchPopups(page, () => null);
    await row(page, 0, 'fantasty').getByRole('checkbox').check();
    const merge = page.locator('.tag-dupe-group').first().locator('.tag-dupe-merge');
    await expect(merge).toHaveText('Merge 2 tags into fantasy');
    await merge.click();
    const question = await answerQuestion(page, 'confirm');
    expect(question).toContain('into fantasy');
    expect(question).toContain('remembered, so a scan that brings one in again gives fantasy');
    await expect.poll(() => posted).toEqual([{ action: 'merge', name: 'fantasy', names: ['fantasys', 'fantasty'] }]);
  });

  test('choosing another tag to keep resets the ticks to match it', async ({ page }) => {
    await openDuplicates(page);
    await row(page, 0, 'fantasty').getByRole('radio').check();
    await expect(row(page, 0, 'fantasty').getByRole('checkbox')).toBeDisabled();
    await expect(row(page, 0, 'fantasy')).toContainText('one letter off');
    await expect(row(page, 0, 'fantasys').getByRole('checkbox')).not.toBeChecked();
  });

  test('Not duplicates and bringing groups back', async ({ page }) => {
    const posted = await openDuplicates(page);
    await page.locator('.tag-dupe-group').nth(1).locator('.tag-dupe-aside').click();
    await expect.poll(() => posted[0]).toEqual({ action: 'not_duplicates', names: ['soldier', 'solder', 'holder'] });
    await page.locator('#tag-dupes-bring-back').click();
    await expect.poll(() => posted[1]).toEqual({ action: 'bring_back_duplicates' });
  });

  test('merged spellings are listed, and one can be made a tag again', async ({ page }) => {
    const posted = await openDuplicates(page);
    await watchPopups(page, () => null);
    const merged = page.locator('#tag-merged');
    await expect(merged.locator('summary')).toContainText('Merged spellings (1)');
    await merged.locator('summary').click();
    await expect(merged.locator('tbody tr')).toContainText('d&d');
    await expect(merged.locator('tbody tr')).toContainText('dnd');
    await merged.locator('.tag-unmerge').click();
    expect(await answerQuestion(page, 'confirm')).toContain('Items merged earlier keep dnd');
    await expect.poll(() => posted).toEqual([{ action: 'unmerge', name: 'd&d' }]);
  });

  test('clicking a tag in a group shows what has it, and the ticks wait for the way back', async ({ page }) => {
    await openDuplicates(page);
    const browsed = [];
    await page.route('**/api/catalog-models?*', (route) => {
      browsed.push(new URL(route.request().url()).searchParams.get('tag'));
      return route.fulfill({ json: { models: [], total: 0, page: 1, page_size: 48 } });
    });
    await row(page, 0, 'fantasty').getByRole('checkbox').check();
    await row(page, 0, 'fantasty').locator('.tag-open-page').click();
    await expect(page.locator('#view-browse')).toBeVisible();
    await expect(page.locator('#browse-tag-filter')).toContainText('fantasty');
    await expect.poll(() => browsed.at(-1)).toBe('fantasty');
    await page.locator('#nav-tab-stashes').click();
    await page.locator('#stash-tab-tags').click();
    await expect(row(page, 0, 'fantasty').getByRole('checkbox')).toBeChecked();
  });

  test('Check Again looks afresh, and so does opening the view', async ({ page }) => {
    let asked = 0;
    let answer = GROUPS;
    await mockTags(page);
    await page.route('**/api/tags/duplicates', (route) => {
      asked += 1;
      return route.fulfill({ json: answer });
    });
    await page.route('**/api/tags', (route) => route.fulfill({ json: { success: true } }));
    await page.goto('/');
    await page.evaluate(async () => (await import('/static/js/actions.js')).actions.openNewTag(''));
    await page.locator('#tags-mode-duplicates').click();
    await expect(page.locator('.tag-dupe-group')).toHaveCount(2);
    await expect(page.locator('#tag-dupes-checked')).toContainText('Checked');
    expect(asked).toBe(1);

    // As if an ingestion added tags since the page opened.
    answer = { ...GROUPS, groups: [...GROUPS.groups, {
      signature: 'dragon\ndravon', uses: 593, tags: [{ name: 'dragon', uses: 591 }, { name: 'dravon', uses: 2 }],
      links: [{ a: 'dragon', b: 'dravon', reason: 'one letter off' }],
    }] };
    await page.locator('#tag-dupes-check').click();
    await expect(page.locator('.tag-dupe-group')).toHaveCount(3);
    await expect(page.locator('.app-toast-text').last()).toContainText('Checked again: 3 groups');
    expect(asked).toBe(2);

    await page.locator('#tags-mode-all').click();
    await page.locator('#tags-mode-duplicates').click();
    await expect.poll(() => asked).toBe(3);
  });

  test('the search box finds a group by any of its tags', async ({ page }) => {
    await openDuplicates(page);
    await page.locator('#tag-search').fill('hold');
    await expect(page.locator('.tag-dupe-group')).toHaveCount(1);
    await expect(page.locator('.tag-dupe-group')).toContainText('soldier');
  });
});

test.describe('Help', () => {
  for (const width of [1737, 1280, 820]) {
    test(`every row of cards fills the page at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.goto('/');
      await page.evaluate(async () => (await import('/static/js/actions.js')).actions.switchTab('help'));
      const gaps = await page.evaluate(() => {
        const grid = document.querySelector('#view-help .help-grid').getBoundingClientRect();
        const rows = new Map();
        document.querySelectorAll('#view-help .help-card').forEach((card) => {
          const at = card.getBoundingClientRect();
          const top = Math.round(at.top);
          rows.set(top, Math.max(rows.get(top) || 0, at.right));
        });
        return [...rows.values()].filter((right) => grid.right - right > 2).length;
      });
      expect(gaps).toBe(0);
    });
  }

  test('Quick Start spans the page and names the Settings cards that exist', async ({ page }) => {
    await page.goto('/');
    await page.evaluate(async () => (await import('/static/js/actions.js')).actions.switchTab('help'));
    const quick = page.locator('#help-quick-start');
    for (const label of ['Connect Account', 'MyMiniFactory Native Authentication', 'Session Authentication & Cookies', 'Launch Library Scraper']) {
      await expect(quick).toContainText(label);
      expect(await page.locator('#view-settings, #view-downloads').getByText(label, { exact: false }).count(), label).toBeGreaterThan(0);
    }
    await expect(page.locator('#help-tags')).toContainText('Likely Duplicates');
  });
});

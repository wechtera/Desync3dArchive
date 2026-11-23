// The app's own pop-ups (E73): questions in an app-styled dialog, messages as toasts.
const { test, expect } = require('@playwright/test');

const HOSTILE = `Evil<img src=x onerror="window.xss=1">'"<b>`;

test.beforeEach(async ({ page }) => {
  page.pageErrors = [];
  page.on('pageerror', (error) => page.pageErrors.push(error.message));
  await page.route('**/*', (route) => {
    const { hostname } = new URL(route.request().url());
    return hostname === '127.0.0.1' ? route.continue() : route.abort();
  });
});

test.afterEach(async ({ page }) => {
  expect(page.pageErrors).toEqual([]);
});

// Starts a call in the page without waiting for it, since a question only settles once answered.
function ask(page, call, ...args) {
  return page.evaluate(async ([name, values]) => (await import('/static/js/dialogs.js'))[name](...values), [call, args]);
}

const dialog = (page) => page.getByRole('dialog');

test.describe('questions', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/#browse');
  });

  test('a question has its title, its message as text, and buttons named for the action', async ({ page }) => {
    const answer = ask(page, 'confirmAction', `Delete ${HOSTILE}?\n\nIt can't be undone.`, { title: 'Delete stash', confirmLabel: 'Delete stash', danger: true });
    await expect(dialog(page)).toBeVisible();
    await expect(dialog(page)).toHaveAccessibleName('Delete stash');
    await expect(dialog(page).locator('.app-dialog-message')).toHaveText(`Delete ${HOSTILE}?\n\nIt can't be undone.`);
    await expect(dialog(page).locator('img')).toHaveCount(0);
    await expect(dialog(page).getByRole('button', { name: 'Cancel' })).toBeVisible();
    await dialog(page).getByRole('button', { name: 'Delete stash' }).click();
    expect(await answer).toBe(true);
    await expect(dialog(page)).toHaveCount(0);
    expect(await page.evaluate(() => window.xss)).toBeUndefined();
  });

  for (const [how, act] of [
    ['Cancel', (page) => dialog(page).getByRole('button', { name: 'Cancel' }).click()],
    ['Escape', (page) => page.keyboard.press('Escape')],
    ['a click outside', (page) => page.mouse.click(5, 5)],
  ]) {
    test(`${how} answers no`, async ({ page }) => {
      const answer = ask(page, 'confirmAction', 'Clear 2 jobs?', { confirmLabel: 'Clear 2 jobs' });
      await expect(dialog(page)).toBeVisible();
      await act(page);
      expect(await answer).toBe(false);
    });
  }

  test('Enter answers yes to a plain question', async ({ page }) => {
    const answer = ask(page, 'confirmAction', 'Queue 3 models?', { confirmLabel: 'Queue 3 models' });
    await expect(dialog(page).getByRole('button', { name: 'Queue 3 models' })).toBeFocused();
    await page.keyboard.press('Enter');
    expect(await answer).toBe(true);
  });

  test('a destructive question starts on Cancel, so Enter alone deletes nothing', async ({ page }) => {
    const answer = ask(page, 'confirmAction', 'Delete 4 files?', { confirmLabel: 'Delete 4 files', danger: true });
    await expect(dialog(page).getByRole('button', { name: 'Cancel' })).toBeFocused();
    await page.keyboard.press('Enter');
    expect(await answer).toBe(false);
  });

  test('Escape closes the question, not the window it was asked from', async ({ page }) => {
    await page.evaluate(() => { document.getElementById('release-modal').style.display = 'flex'; });
    const answer = ask(page, 'confirmAction', 'Discard your changes?');
    await expect(dialog(page)).toBeVisible();
    await page.keyboard.press('Escape');
    expect(await answer).toBe(false);
    await expect(page.locator('#release-modal')).toBeVisible();
  });

  test('two questions at once come one at a time, in order', async ({ page }) => {
    const first = ask(page, 'confirmAction', 'First?', { confirmLabel: 'Yes to first' });
    const second = ask(page, 'confirmAction', 'Second?', { confirmLabel: 'Yes to second' });
    await expect(dialog(page)).toHaveCount(1);
    await expect(dialog(page).locator('.app-dialog-message')).toHaveText('First?');
    await dialog(page).getByRole('button', { name: 'Cancel' }).click();
    await expect(dialog(page).locator('.app-dialog-message')).toHaveText('Second?');
    await dialog(page).getByRole('button', { name: 'Yes to second' }).click();
    expect([await first, await second]).toEqual([false, true]);
  });

  test('a text question starts with the current value and returns what was typed', async ({ page }) => {
    const answer = ask(page, 'promptText', 'Rename Orcs.', { title: 'Rename tag', value: 'Orcs', confirmLabel: 'Rename' });
    const field = dialog(page).getByRole('textbox', { name: 'Rename tag' });
    await expect(field).toHaveValue('Orcs');
    await expect(field).toBeFocused();
    await field.fill('Orks');
    await page.keyboard.press('Enter');
    expect(await answer).toBe('Orks');
  });

  test('a cancelled text question returns nothing', async ({ page }) => {
    const answer = ask(page, 'promptText', 'Rename Orcs.', { value: 'Orcs' });
    await dialog(page).getByRole('button', { name: 'Cancel' }).click();
    expect(await answer).toBeNull();
  });
});

test.describe('toasts', () => {
  test.beforeEach(async ({ page }) => {
    await page.clock.install();
    await page.goto('/#browse');
  });

  const toasts = (page) => page.locator('.app-toast');

  test('a note fades on its own, and shows its message as text', async ({ page }) => {
    await ask(page, 'notify', `Queued ${HOSTILE}.`);
    await expect(toasts(page).locator('.app-toast-text')).toHaveText(`Queued ${HOSTILE}.`);
    await expect(toasts(page).locator('img')).toHaveCount(0);
    await page.clock.runFor(12_500);
    await expect(toasts(page)).toHaveCount(0);
  });

  test('an error stays until closed, and is announced', async ({ page }) => {
    await ask(page, 'notifyError', 'Clear queue failed: database is locked');
    await page.clock.runFor(60_000);
    const toast = page.getByRole('alert');
    await expect(toast).toHaveText(/Clear queue failed: database is locked/);
    await toast.getByRole('button', { name: 'Dismiss' }).click();
    await expect(toasts(page)).toHaveCount(0);
  });

  test('a note stays while the pointer rests on it', async ({ page }) => {
    await ask(page, 'notify', 'Schedules saved.');
    await toasts(page).hover();
    await page.clock.runFor(30_000);
    await expect(toasts(page)).toHaveCount(1);
  });

  test('the same message twice shows once', async ({ page }) => {
    await ask(page, 'notifyError', 'Purge failed: busy');
    await ask(page, 'notifyError', 'Purge failed: busy');
    await expect(toasts(page)).toHaveCount(1);
  });

  test('at most four show, and notes give way before errors', async ({ page }) => {
    await ask(page, 'notifyError', 'Error one');
    for (const n of [1, 2, 3, 4]) await ask(page, 'notify', `Note ${n}`);
    await expect(toasts(page)).toHaveCount(4);
    await expect(toasts(page).first()).toHaveText(/Error one/);
    await expect(page.locator('.app-toast', { hasText: 'Note 1' })).toHaveCount(0);
  });
});

test('the download queue keeps refreshing while a question waits for an answer', async ({ page }) => {
  // The browser's own confirm stopped every timer, so the queue banner froze behind it.
  let polls = 0;
  await page.route('**/api/downloads/status', (route) => {
    polls += 1;
    return route.fulfill({ json: { active_downloads: [], active_offloads: [], queued_jobs: [], counts: {}, is_running: true, is_paused: false, wait_until: null } });
  });
  await page.goto('/#browse');
  await expect.poll(() => polls).toBeGreaterThan(0);
  const answer = ask(page, 'confirmAction', 'Still there?');
  await expect(dialog(page)).toBeVisible();
  const before = polls;
  await expect.poll(() => polls, { timeout: 15_000 }).toBeGreaterThan(before);
  await dialog(page).getByRole('button', { name: 'Cancel' }).click();
  expect(await answer).toBe(false);
});

test('a question sits in the middle of the window', async ({ page }) => {
  await page.goto('/#browse');
  const answer = ask(page, 'confirmAction', 'Centered?');
  const box = await dialog(page).boundingBox();
  const { width, height } = page.viewportSize();
  expect(Math.abs(box.x + box.width / 2 - width / 2)).toBeLessThan(2);
  expect(Math.abs(box.y + box.height / 2 - height / 2)).toBeLessThan(2);
  await page.keyboard.press('Escape');
  expect(await answer).toBe(false);
});

// Why downloads aren't moving, on every screen (E68), and the Clear confirms that count Download
// Issues (E71). The Python half is tests/test_mmf_refusals.py.
const { test, expect } = require('@playwright/test');

const RUNNING = {
  active_downloads: [], active_offloads: [], queued_jobs: [], counts: {}, is_running: true, is_paused: false,
  reconnect_required: false, circuit_breaker_tripped: false, circuit_breaker_reason: '', wait_until: null, wait_reason: '',
  open_issues: 0,
};
const PAGES = 'MMF sent a web page instead of the file 3 times in a row, the last from www.myminifactory.com/login. '
  + 'Your session cookies have likely expired. Paste fresh cookies in Settings, then resume.';

test.beforeEach(async ({ page }) => {
  page.pageErrors = [];
  page.calls = [];
  page.status = RUNNING;
  page.on('pageerror', (error) => page.pageErrors.push(error.message));
  await page.route('**/*', (route) => {
    const { hostname } = new URL(route.request().url());
    return hostname === '127.0.0.1' ? route.continue() : route.abort();
  });
  await page.route('**/api/downloads/status', (route) => route.fulfill({ json: page.status }));
  await page.route('**/api/downloads/control', (route) => {
    const body = route.request().postDataJSON();
    page.calls.push(body);
    page.status = RUNNING;
    return route.fulfill({ json: { success: true, action: body.action } });
  });
});

test.afterEach(async ({ page }) => {
  expect(page.pageErrors).toEqual([]);
});

test('a hold shows on every screen with its reason, in the tab title, and on the Downloads tab', async ({ page }) => {
  page.status = { ...RUNNING, circuit_breaker_tripped: true, circuit_breaker_reason: PAGES };
  await page.goto('/#settings');
  await expect(page.locator('#banner-circuit')).toBeVisible();
  await expect(page.locator('#banner-circuit-msg')).toHaveText(PAGES);
  await expect(page).toHaveTitle('Held: DESYNC 3D Vault');
  await expect(page.locator('#nav-tab-downloads')).toHaveClass(/nav-attention/);
  await expect(page.locator('#banner-wait')).toBeHidden();
  await expect(page.locator('#banner-paused')).toBeHidden();
  await page.locator('#banner-circuit').getByRole('button', { name: 'Resume Downloads' }).click();
  await expect(page.locator('#banner-circuit')).toBeHidden();
  expect(page.calls).toEqual([{ action: 'reset_circuit_breaker' }]);
  await expect(page).toHaveTitle('DESYNC 3D Vault');
  await expect(page.locator('#nav-tab-downloads')).not.toHaveClass(/nav-attention/);
});

test('a hold leads to Settings for fresh cookies', async ({ page }) => {
  page.status = { ...RUNNING, circuit_breaker_tripped: true, circuit_breaker_reason: PAGES };
  await page.goto('/#browse');
  await page.locator('#banner-circuit').getByRole('button', { name: 'Open Settings' }).click();
  await expect(page).toHaveURL(/#settings$/);
});

test('a wait after a 429 says when downloads carry on, and Resume Now ends it', async ({ page }) => {
  const until = new Date(Date.now() + 15 * 60000 - 5000);
  page.status = { ...RUNNING, wait_until: until.toISOString(), wait_reason: 'MMF refused a download with HTTP 429.' };
  await page.goto('/#browse');
  const message = page.locator('#banner-wait-msg');
  await expect(page.locator('#banner-wait')).toBeVisible();
  await expect(message).toContainText('MMF refused a download with HTTP 429. Downloads carry on by themselves at');
  await expect(message).toContainText('in 15 minutes.');
  await expect(page).toHaveTitle('Waiting: DESYNC 3D Vault');
  await page.getByRole('button', { name: 'Resume Now' }).click();
  await expect(page.locator('#banner-wait')).toBeHidden();
  expect(page.calls).toEqual([{ action: 'resume' }]);
});

test('a pause by hand shows everywhere too', async ({ page }) => {
  page.status = { ...RUNNING, is_paused: true };
  await page.goto('/#settings');
  await expect(page.locator('#banner-paused')).toBeVisible();
  await expect(page.locator('#banner-paused-msg')).toHaveText('Nothing new starts until you resume. Transfers already running finish.');
  await expect(page).toHaveTitle('Paused: DESYNC 3D Vault');
});

test('while downloads run, no banner shows', async ({ page }) => {
  await page.goto('/#settings');
  await expect(page.locator('#nav-tab-downloads')).toBeVisible();
  for (const id of ['#banner-circuit', '#banner-wait', '#banner-paused']) await expect(page.locator(id)).toBeHidden();
  await expect(page).toHaveTitle('DESYNC 3D Vault');
});

test('the Downloads screen names the stop in its state line', async ({ page }) => {
  page.status = { ...RUNNING, wait_until: new Date(Date.now() + 60000).toISOString(), wait_reason: 'MMF refused a download with HTTP 429.' };
  await page.goto('/#downloads');
  await page.evaluate(async () => (await import('/static/js/actions.js')).actions.switchDownloadSubView('active'));
  await expect(page.locator('#active-queue-state')).toHaveText('WAITING');
});

test.describe('clearing jobs', () => {
  test.beforeEach(async ({ page }) => {
    page.preview = { success: true, dry_run: true, would_remove: 317, with_issues: 136 };
    await page.route('**/api/downloads/queue', (route) => {
      const body = route.request().postDataJSON();
      page.calls.push({ method: route.request().method(), body });
      if (route.request().method() !== 'DELETE') return route.continue();
      return route.fulfill({ json: body.confirm ? { success: true, dry_run: false, removed: 317, with_issues: 136 } : page.preview });
    });
    await page.goto('/#downloads');
  });

  const clear = (page, name, ...args) => page.evaluate(
    async ([action, values]) => (await import('/static/js/actions.js')).actions[action](...values), [name, args],
  );

  test('the confirm names the models that still have Download Issues', async ({ page }) => {
    page.once('dialog', (dialog) => { page.calls.push({ dialog: dialog.message() }); dialog.dismiss(); });
    await clear(page, 'confirmPurgeIncomplete');
    const asked = page.calls.find(c => c.dialog).dialog;
    expect(asked).toContain('Clear 317 pending and failed jobs from the queue?');
    expect(asked).toContain('136 of these models have files in Download Issues.');
    expect(asked).toContain('Download Again in Download Issues queues them later.');
    expect(page.calls.filter(c => c.method === 'DELETE').map(c => c.body)).toEqual([{ purge_incomplete: true }]);
  });

  test('a yes clears them', async ({ page }) => {
    page.once('dialog', (dialog) => dialog.accept());
    await clear(page, 'clearQueueStatus', 'failed');
    expect(page.calls.filter(c => c.method === 'DELETE').map(c => c.body)).toEqual([
      { clear_status: 'failed' }, { clear_status: 'failed', confirm: true },
    ]);
  });

  test('one model with issues among several reads right', async ({ page }) => {
    page.preview = { success: true, dry_run: true, would_remove: 2, with_issues: 1 };
    page.once('dialog', (dialog) => { page.calls.push({ dialog: dialog.message() }); dialog.dismiss(); });
    await clear(page, 'confirmPurgeIncomplete');
    expect(page.calls.find(c => c.dialog).dialog).toContain('1 of these models has files in Download Issues.');
  });

  test('a single job with issues reads right', async ({ page }) => {
    page.preview = { success: true, dry_run: true, would_remove: 1, with_issues: 1 };
    page.once('dialog', (dialog) => { page.calls.push({ dialog: dialog.message() }); dialog.dismiss(); });
    await clear(page, 'clearQueueStatus', 'failed');
    expect(page.calls.find(c => c.dialog).dialog).toContain('Clear 1 failed job from the queue?');
    expect(page.calls.find(c => c.dialog).dialog).toContain('Its model has files in Download Issues.');
  });

  test('with no issues the confirm says nothing about them', async ({ page }) => {
    page.preview = { success: true, dry_run: true, would_remove: 1, with_issues: 0 };
    page.once('dialog', (dialog) => { page.calls.push({ dialog: dialog.message() }); dialog.dismiss(); });
    await clear(page, 'clearQueueStatus', 'pending');
    expect(page.calls.find(c => c.dialog).dialog).toBe(
      'Clear 1 pending job from the queue? Downloads in progress and completed files stay.',
    );
  });

  test('nothing to clear says so instead of asking', async ({ page }) => {
    page.preview = { success: true, dry_run: true, would_remove: 0, with_issues: 0 };
    page.once('dialog', (dialog) => { page.calls.push({ dialog: dialog.message() }); dialog.accept(); });
    await clear(page, 'clearQueueStatus', 'pending');
    expect(page.calls.find(c => c.dialog).dialog).toBe('There are no pending jobs to clear.');
    expect(page.calls.filter(c => c.method === 'DELETE')).toHaveLength(1);
  });
});

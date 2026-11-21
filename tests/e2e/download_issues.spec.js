// Download Issues and History's "Completed with issues". The Python half is tests/test_download_issues.py.
const { test, expect } = require('@playwright/test');

const KEPT = {
  id: 11, file_id: 545058, model_id: 136138, kind: 'size_differs', listed_bytes: 197131215, received_bytes: 17192220,
  detail: 'MMF lists 197,131,215 bytes for ogre-butcher-pot.chitubox, and both tries delivered 17,192,220 bytes.',
  found_at: '2026-11-08 03:01:19', resolved_at: null, resolution: null, filename: 'ogre-butcher-pot.chitubox',
  download_url: 'https://www.myminifactory.com/download/136138?downloadfile=ogre-butcher-pot.chitubox',
  model_name: 'Ogre Butchers (presupported)', model_url: 'https://www.myminifactory.com/object/3d-print-ogre-butchers-presupported-136138',
  creator_name: 'Duncan Shadow', stored_bytes: 17192220, stored: true,
  vault_path: '/Volumes/Vault/Duncan_Shadow/2023-04/136138_Ogre_Butchers/files/ogre-butcher-pot.chitubox',
};
const MISSING = {
  ...KEPT, id: 12, file_id: 527246, model_id: 133303, kind: 'not_downloaded', received_bytes: null, stored: false,
  stored_bytes: null, filename: 'chickenbear-arm-left.chitubox', model_name: 'Chickenbear', detail: 'HTTP 500 downloading file 527246',
};
const SETTLED = { ...KEPT, id: 9, resolved_at: '2026-11-08 04:00:00', resolution: 'uploaded' };
const MOVING = { ...KEPT, id: 13, file_id: 545059, filename: 'pot.stl', stored: false, vault_path: null };
const OGRE = {
  model_id: 136138, model_name: 'Ogre Butchers (presupported)', creator_name: 'Duncan Shadow',
  open: 2, size_differs: 2, keepable: 1, waiting: 1, scrambled: true,
};

test.beforeEach(async ({ page }) => {
  page.pageErrors = [];
  page.calls = [];
  page.open = [KEPT, MISSING];
  page.on('pageerror', (error) => page.pageErrors.push(error.message));
  await page.route('**/*', (route) => {
    const { hostname } = new URL(route.request().url());
    return hostname === '127.0.0.1' ? route.continue() : route.abort();
  });
  // The real poll answers from an empty test database, so it has to agree with the issues here.
  await page.route('**/api/downloads/status', async (route) => {
    const response = await route.fetch();
    return route.fulfill({ response, json: { ...(await response.json()), open_issues: page.open.length } });
  });
  await page.route((url) => url.pathname === '/api/download-issues', (route) => {
    const resolved = new URL(route.request().url()).searchParams.get('state') === 'resolved';
    return route.fulfill({ json: { items: resolved ? [SETTLED] : page.open, open: page.open.length, models: resolved ? [] : (page.models || []) } });
  });
  await page.route('**/api/download-issues/download-again', (route) => {
    const body = route.request().postDataJSON();
    page.calls.push({ method: route.request().method(), url: route.request().url(), body });
    page.open = page.open.map((issue) => (issue.kind === 'not_downloaded' && (!body.model_ids || body.model_ids.includes(issue.model_id))
      ? { ...issue, job_status: 'pending' } : issue));
    page.models = (page.models || []).map((model) => ({ ...model, job_status: 'pending' }));
    return route.fulfill({ json: { success: true, queued: 1, already_queued: 0, files: 1, listed_bytes: 197131215 } });
  });
  await page.route('**/api/download-issues/models/*/keep', (route) => {
    page.calls.push({ method: route.request().method(), url: route.request().url() });
    page.models = [];
    page.open = page.open.filter((issue) => issue.id !== KEPT.id);
    return route.fulfill({ json: { success: true, model_id: 136138, kept: [KEPT.id], left: 1 } });
  });
  await page.route('**/api/download-issues/*/keep', (route) => {
    page.calls.push({ method: route.request().method(), url: route.request().url() });
    page.open = page.open.filter((issue) => issue.id !== KEPT.id);
    return route.fulfill({ json: { success: true } });
  });
  await page.route((url) => /\/api\/download-issues\/\d+\/file$/.test(url.pathname), (route) => {
    const request = route.request();
    page.calls.push({ method: request.method(), url: request.url(), type: request.headers()['content-type'], size: request.postDataBuffer()?.length });
    if (page.uploadFails) return route.fulfill({ status: 503, json: { error: 'The vault is offline, so nothing can be placed.' } });
    page.open = page.open.filter((issue) => !request.url().includes(`/${issue.id}/`));
    return route.fulfill({ json: { success: true } });
  });
  await page.goto('/#downloads');
  await page.evaluate(async () => {
    const { actions } = await import('/static/js/actions.js');
    actions.switchDownloadSubView('issues');
  });
  await expect(page.locator('.issue-card')).toHaveCount(2);
});

test.afterEach(async ({ page }) => {
  expect(page.pageErrors).toEqual([]);
});

const card = (page, issue) => page.locator(`.issue-card[data-issue-id="${issue.id}"]`);

test('each issue names the model and file, with both MMF links', async ({ page }) => {
  const kept = card(page, KEPT);
  await expect(kept.locator('.issue-path')).toContainText('Duncan Shadow');
  await expect(kept.locator('.issue-path')).toContainText('Ogre Butchers (presupported)');
  await expect(kept.locator('.issue-filename')).toHaveText('ogre-butcher-pot.chitubox');
  await expect(kept).toContainText('197,131,215 bytes');
  await expect(kept).toContainText('17,192,220 bytes');
  await expect(kept.getByRole('link', { name: 'Model page on MMF' })).toHaveAttribute('href', KEPT.model_url);
  await expect(kept.getByRole('link', { name: 'Download this file from MMF' })).toHaveAttribute('href', KEPT.download_url);
  await expect(kept.locator('.status-badge')).toHaveText('Kept, size differs');
  await expect(kept.locator('.issue-stored')).toContainText(KEPT.vault_path);
  await expect(card(page, MISSING).locator('.issue-stored')).toHaveCount(0);
  await expect(card(page, MISSING).locator('.status-badge')).toHaveText('Not downloaded');
});

test('the count shows on the Reconcile tab and the Download Issues tab', async ({ page }) => {
  await expect(page.locator('#group-reconcile [data-issue-count]')).toHaveText('2');
  await expect(page.locator('#sub-btn-issues [data-issue-count]')).toHaveText('2');
});

test('Keep is offered only for a kept file, and settles it', async ({ page }) => {
  await expect(card(page, MISSING).getByRole('button', { name: 'Keep as is' })).toHaveCount(0);
  page.once('dialog', (dialog) => dialog.accept());
  await card(page, KEPT).getByRole('button', { name: 'Keep as is' }).click();
  await expect(page.locator('.issues-banner')).toHaveText('Kept ogre-butcher-pot.chitubox.');
  await expect(page.locator('.issue-card')).toHaveCount(1);
  expect(page.calls).toEqual([{ method: 'POST', url: expect.stringContaining(`/api/download-issues/${KEPT.id}/keep`) }]);
  await expect(page.locator('#group-reconcile [data-issue-count]')).toHaveText('1');
});

test('an upload goes as raw bytes with its name', async ({ page }) => {
  await card(page, KEPT).locator('.issue-file-input').setInputFiles({
    name: 'ogre-butcher-pot.chitubox', mimeType: 'application/octet-stream', buffer: Buffer.alloc(4096, 1),
  });
  await expect(page.locator('.issues-banner')).toContainText('The copy it replaced is in Pending Deletion');
  const [call] = page.calls;
  expect(call.method).toBe('PUT');
  expect(call.type).toBe('application/octet-stream');
  expect(call.size).toBe(4096);
  expect(new URL(call.url).searchParams.get('name')).toBe('ogre-butcher-pot.chitubox');
  expect(new URL(call.url).searchParams.get('confirm')).toBeNull();
});

test('a browser copy of the name needs no confirm', async ({ page }) => {
  await card(page, KEPT).locator('.issue-file-input').setInputFiles({
    name: 'ogre-butcher-pot (1).chitubox', mimeType: 'application/octet-stream', buffer: Buffer.alloc(10, 1),
  });
  await expect(page.locator('.issues-banner')).toBeVisible();
  expect(new URL(page.calls[0].url).searchParams.get('confirm')).toBeNull();
});

test('another kind of file is refused before anything is sent', async ({ page }) => {
  await card(page, KEPT).locator('.issue-file-input').setInputFiles({
    name: 'ogre-butcher-pot.stl', mimeType: 'application/octet-stream', buffer: Buffer.alloc(10, 1),
  });
  await expect(card(page, KEPT)).toContainText("That's a .stl, and this entry needs a .chitubox file.");
  expect(page.calls).toEqual([]);
});

test('another name asks first, and a no sends nothing', async ({ page }) => {
  const input = card(page, KEPT).locator('.issue-file-input');
  page.once('dialog', (dialog) => dialog.dismiss());
  await input.setInputFiles({ name: 'pot.chitubox', mimeType: 'application/octet-stream', buffer: Buffer.alloc(10, 1) });
  await expect(page.locator('.issue-card')).toHaveCount(2);
  expect(page.calls).toEqual([]);

  page.once('dialog', (dialog) => dialog.accept());
  await input.setInputFiles({ name: 'pot.chitubox', mimeType: 'application/octet-stream', buffer: Buffer.alloc(10, 1) });
  await expect(page.locator('.issue-card')).toHaveCount(1);
  expect(new URL(page.calls[0].url).searchParams.get('confirm')).toBe('1');
});

test("a refused upload says why and leaves the issue open", async ({ page }) => {
  page.uploadFails = true;
  await card(page, MISSING).locator('.issue-file-input').setInputFiles({
    name: 'chickenbear-arm-left.chitubox', mimeType: 'application/octet-stream', buffer: Buffer.alloc(10, 1),
  });
  await expect(card(page, MISSING)).toContainText('The vault is offline, so nothing can be placed.');
  await expect(page.locator('.issue-card')).toHaveCount(2);
});

test('settled issues say how, and offer nothing to do', async ({ page }) => {
  await page.locator('#btn-issues-resolved').click();
  const settled = card(page, SETTLED);
  await expect(settled).toContainText('Replaced by an upload');
  await expect(settled.getByRole('button', { name: /Upload|Keep/ })).toHaveCount(0);
});

test('History shows a finished job with issues, and its window leads to them', async ({ page }) => {
  await page.route('**/api/downloads/history*', (route) => route.fulfill({ json: {
    total: 1, limit: 50, offset: 0, history: [
      { id: 3, model_id: 136138, model_name: 'Ogre Butchers', creator_name: 'Duncan Shadow', status: 'completed', error_message: null, open_issues: 1 },
    ],
  } }));
  await page.route('**/api/downloads/jobs/3', (route) => route.fulfill({ json: {
    job: { id: 3, model_id: 136138, model_name: 'Ogre Butchers', creator_name: 'Duncan Shadow', status: 'completed', error_message: null, retry_count: 0 },
    attempts: [], issues: [KEPT],
  } }));
  await page.evaluate(async () => {
    const { actions } = await import('/static/js/actions.js');
    actions.switchDownloadSubView('history');
  });
  await expect(page.locator('#group-download')).toHaveClass(/active/);
  await expect(page.locator('#group-reconcile')).not.toHaveClass(/active/);
  const row = page.locator('#history-table-body tr').first();
  await expect(row.locator('.status-badge')).toHaveText('Completed with issues');
  await row.getByRole('button', { name: '1 file needs attention' }).click();
  const window = page.locator('#job-detail');
  await expect(window.locator('.job-detail-facts .status-badge')).toHaveText('Completed with issues');
  await expect(window.locator('.job-detail-issues')).toContainText('ogre-butcher-pot.chitubox');
  await window.getByRole('button', { name: 'Open Download Issues' }).click();
  await expect(page.locator('#job-detail')).toHaveCount(0);
  await expect(page.locator('#sub-dl-issues')).toBeVisible();
});

test('a file still moving to the NAS says Keep comes once it is stored', async ({ page }) => {
  page.open = [MOVING];
  await page.evaluate(async () => (await import('/static/js/actions.js')).actions.showDownloadIssues('open'));
  const card = page.locator('.issue-card[data-issue-id="13"]');
  await expect(card.locator('.issue-moving')).toHaveText("Moving to the NAS. Keep as is appears once it's stored.");
  await expect(card.getByRole('button', { name: 'Keep as is' })).toHaveCount(0);
});

test('a model with a scrambled size list says so once and keeps all its stored files', async ({ page }) => {
  page.open = [KEPT, MOVING];
  page.models = [OGRE];
  await page.evaluate(async () => (await import('/static/js/actions.js')).actions.showDownloadIssues('open'));
  const model = page.locator('.issue-model[data-model-id="136138"]');
  await expect(model.locator('.issue-scrambled')).toContainText("MMF's size list for this model is out of order");
  await expect(model).toContainText('1 still moving to the NAS');
  page.once('dialog', (dialog) => { page.calls.push({ dialog: dialog.message() }); dialog.accept(); });
  await model.locator('.issue-keep-all').click();
  await expect(page.locator('.issues-banner')).toHaveText('Kept 1 file of Ogre Butchers (presupported). 1 still open.');
  expect(page.calls.find(c => c.dialog).dialog).toContain('ogre-butcher-pot.chitubox: 16.4 MB');
  expect(page.calls.some(c => c.url?.endsWith('/api/download-issues/models/136138/keep'))).toBe(true);
  await expect(page.locator('#issue-models')).toHaveCount(0);
});

test('Download Again for everything asks once, then queues and says what it did', async ({ page }) => {
  const bar = page.locator('#issue-download-all');
  await expect(bar).toContainText('1 file across 1 model was never downloaded, about 188 MB as MMF lists it.');
  page.once('dialog', (dialog) => { page.calls.push({ dialog: dialog.message() }); dialog.accept(); });
  await page.locator('#btn-download-again-all').click();
  await expect(page.locator('.issues-banner')).toHaveText(
    'Queued 1 model to download 1 missing file again. Each issue clears when its file downloads.',
  );
  expect(page.calls.find(c => c.dialog).dialog).toBe(
    "Queue 1 model to download 1 missing file again, about 188 MB? Files already stored aren't downloaded again.",
  );
  expect(page.calls.find(c => c.body).body).toEqual({});
  await expect(card(page, MISSING).locator('.issue-queued')).toHaveText('In the download queue');
  await expect(card(page, MISSING).getByRole('button', { name: 'Download Again' })).toHaveCount(0);
  await expect(card(page, MISSING).getByRole('button', { name: 'Upload file' })).toHaveCount(0);
  await expect(bar).toHaveCount(0);
});

test('a no to Download Again for everything sends nothing', async ({ page }) => {
  page.once('dialog', (dialog) => dialog.dismiss());
  await page.locator('#btn-download-again-all').click();
  await expect(page.locator('#issue-download-all')).toBeVisible();
  expect(page.calls).toEqual([]);
});

test('Download Again on one file queues its model at once', async ({ page }) => {
  await expect(card(page, KEPT).getByRole('button', { name: 'Download Again' })).toHaveCount(0);
  await card(page, MISSING).getByRole('button', { name: 'Download Again' }).click();
  await expect(page.locator('.issues-banner')).toHaveText(
    'Queued Chickenbear to download 1 missing file again. Each issue clears when its file downloads.',
  );
  expect(page.calls).toEqual([{ method: 'POST', url: expect.stringContaining('/api/download-issues/download-again'), body: { model_ids: [133303] } }]);
});

test('a model with several files never downloaded offers Download Again on its card', async ({ page }) => {
  page.open = [MISSING, { ...MISSING, id: 14, file_id: 527247, filename: 'chickenbear-arm-right.chitubox' }];
  page.models = [{
    model_id: 133303, model_name: 'Chickenbear', creator_name: 'Duncan Shadow', open: 2, size_differs: 0,
    keepable: 0, waiting: 0, scrambled: false, not_downloaded: 2, job_status: null,
  }];
  await page.evaluate(async () => (await import('/static/js/actions.js')).actions.showDownloadIssues('open'));
  const model = page.locator('.issue-model[data-model-id="133303"]');
  await model.getByRole('button', { name: 'Download Again 2' }).click();
  await expect(model.locator('.issue-queued')).toHaveText('In the download queue');
  expect(page.calls[0].body).toEqual({ model_ids: [133303] });
});

test('settled issues offer no Download Again', async ({ page }) => {
  await page.evaluate(async () => (await import('/static/js/actions.js')).actions.showDownloadIssues('resolved'));
  await expect(page.locator('#issue-download-all')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Download Again' })).toHaveCount(0);
});

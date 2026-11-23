// The app's own pop-ups (E73) take the place of page.on('dialog'). Every toast and question is
// passed to answer(text, kind) in the order shown, and a question is then pressed the way answer
// says: 'confirm', 'cancel', or nothing to leave it open for the test to handle itself.
const INSTALLED = new WeakSet();

function observe() {
  const textOf = (node, selector) => node.querySelector(selector)?.textContent ?? '';
  const seen = async (node) => {
    if (!(node instanceof Element)) return;
    if (node.matches('.app-toast')) {
      window.__popupSeen(textOf(node, '.app-toast-text'), 'toast');
    } else if (node.matches('dialog.app-dialog')) {
      // The app opens the dialog straight after adding it, so it's open by the time this runs.
      const choice = await window.__popupSeen(textOf(node, '.app-dialog-message'), 'question');
      if (choice) node.querySelector(`[data-answer="${choice}"]`)?.click();
    }
  };
  // document, not documentElement: an init script runs before the page has its root element.
  new MutationObserver((records) => records.forEach((record) => record.addedNodes.forEach(seen)))
    .observe(document, { childList: true, subtree: true });
}

async function watchPopups(page, answer = () => 'confirm') {
  page.answerPopup = answer;
  if (INSTALLED.has(page)) return;
  INSTALLED.add(page);
  await page.exposeFunction('__popupSeen', (text, kind) => page.answerPopup(text, kind) ?? null);
  await page.addInitScript(observe);
  // Covers a page that's already open. Before the first goto this lands on about:blank, harmlessly.
  await page.evaluate(observe);
}

// For tests that read the question before deciding.
async function answerQuestion(page, choice) {
  const dialog = page.locator('dialog.app-dialog[open]');
  const text = await dialog.locator('.app-dialog-message').textContent();
  await dialog.locator(`[data-answer="${choice}"]`).click();
  return text;
}

module.exports = { watchPopups, answerQuestion };

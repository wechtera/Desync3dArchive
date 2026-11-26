/**
 * The app's own pop-ups, in place of the browser's alert, confirm and prompt (E73). Those can't be
 * styled, and while one is open the page's polling stops, so the queue banner and counts freeze.
 * Messages carry server errors and names from MMF, so they always go in as text, never as markup.
 */
const TOAST_LIMIT = 4;
// Long enough to read: a short note gets the minimum, a long one about 60 ms a character.
const TOAST_MIN_MS = 5000;
const TOAST_MAX_MS = 12000;
const TOAST_MS_PER_CHAR = 60;

let toasts = null;
let dialogs = Promise.resolve();
let dialogCount = 0;

function toastStack() {
  if (!toasts?.isConnected) {
    toasts = document.createElement('div');
    toasts.className = 'app-toasts';
    toasts.setAttribute('aria-live', 'polite');
    document.body.append(toasts);
  }
  return toasts;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/**
 * A message that needs no answer, shown in the corner. An error stays until closed, because it
 * usually says what to fix; anything else fades on its own unless the pointer rests on it.
 */
export function notify(message, { tone = 'info' } = {}) {
  const text = String(message ?? '');
  const stack = toastStack();
  // The same message twice, as a retried button gives, shows once with its timer restarted.
  for (const shown of stack.children) {
    if (shown.dataset.text === text && shown.dataset.tone === tone) shown.remove();
  }
  const toast = element('div', `app-toast app-toast-${tone}`);
  toast.dataset.text = text;
  toast.dataset.tone = tone;
  if (tone === 'error') toast.setAttribute('role', 'alert');
  const close = element('button', 'app-toast-close', '×');
  close.type = 'button';
  close.setAttribute('aria-label', 'Dismiss');
  close.addEventListener('click', () => toast.remove());
  toast.append(element('div', 'app-toast-text', text), close);
  stack.append(toast);

  while (stack.children.length > TOAST_LIMIT) {
    const oldest = [...stack.children].find(t => t.dataset.tone !== 'error') || stack.firstElementChild;
    oldest.remove();
  }
  if (tone !== 'error') {
    const shownFor = Math.min(TOAST_MAX_MS, Math.max(TOAST_MIN_MS, text.length * TOAST_MS_PER_CHAR));
    let timer = setTimeout(() => toast.remove(), shownFor);
    toast.addEventListener('mouseenter', () => clearTimeout(timer));
    toast.addEventListener('mouseleave', () => { timer = setTimeout(() => toast.remove(), TOAST_MIN_MS); });
  }
  return toast;
}

export function notifyError(message) {
  return notify(message, { tone: 'error' });
}

function showDialog({ title, message, confirmLabel, cancelLabel, danger, input }) {
  const id = `app-dialog-${++dialogCount}`;
  const dialog = element('dialog', 'app-dialog');
  dialog.setAttribute('aria-describedby', `${id}-message`);
  const form = element('form', 'app-dialog-card');
  form.method = 'dialog';
  if (title) {
    const heading = element('h2', 'app-dialog-title', title);
    heading.id = `${id}-title`;
    dialog.setAttribute('aria-labelledby', heading.id);
    form.append(heading);
  } else {
    dialog.setAttribute('aria-label', confirmLabel);
  }
  const text = element('p', 'app-dialog-message', String(message ?? ''));
  text.id = `${id}-message`;
  form.append(text);

  let field = null;
  if (input) {
    field = element('input', 'app-dialog-input');
    field.type = 'text';
    field.value = input.value ?? '';
    field.setAttribute('aria-label', title || 'Value');
    form.append(field);
    // Such as a list of suggestions, which needs the field in place before it can wrap it.
    input.attach?.(field);
  }

  // Cancel isn't a submit button, so Enter in the text field always means the confirm button.
  const cancel = element('button', 'btn-pill', cancelLabel);
  cancel.type = 'button';
  cancel.dataset.answer = 'cancel';
  cancel.addEventListener('click', () => dialog.close('cancel'));
  const confirm = element('button', `btn-pill ${danger ? 'btn-action-danger' : 'btn-action-primary'}`, confirmLabel);
  confirm.type = 'submit';
  confirm.value = 'confirm';
  confirm.dataset.answer = 'confirm';
  const buttons = element('div', 'app-dialog-actions');
  buttons.append(cancel, confirm);
  form.append(buttons);
  dialog.append(form);

  return new Promise((resolve) => {
    dialog.addEventListener('close', () => {
      const yes = dialog.returnValue === 'confirm';
      dialog.remove();
      resolve(input ? (yes ? field.value : null) : yes);
    });
    // A click on the dimmed backdrop lands on the dialog itself, since the card fills it.
    dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close('cancel'); });
    // Escape still cancels this dialog, but the page's own Escape handlers would also close the
    // window it was asked from, such as a model's details.
    dialog.addEventListener('keydown', (event) => { if (event.key === 'Escape') event.stopPropagation(); });
    document.body.append(dialog);
    dialog.showModal();
    // A destructive question starts on Cancel, so Enter alone never deletes anything.
    if (field) {
      field.focus();
      field.select();
    } else {
      (danger ? cancel : confirm).focus();
    }
  });
}

// One at a time: a second question waits for the first answer rather than stacking on top of it.
function queued(options) {
  const shown = dialogs.then(() => showDialog(options));
  dialogs = shown.catch(() => {});
  return shown;
}

/** Resolves true for the confirm button, false for Cancel, Escape or a click outside. */
export function confirmAction(message, { title = '', confirmLabel = 'OK', cancelLabel = 'Cancel', danger = false } = {}) {
  return queued({ title, message, confirmLabel, cancelLabel, danger, input: null });
}

/** Resolves the text entered, or null when cancelled. */
export function promptText(message, { title = '', value = '', confirmLabel = 'OK', cancelLabel = 'Cancel', attach = null } = {}) {
  return queued({ title, message, confirmLabel, cancelLabel, danger: false, input: { value, attach } });
}

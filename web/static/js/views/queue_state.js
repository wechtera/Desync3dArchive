/**
 * Why downloads aren't moving, shown on every screen: held until the owner resumes, waiting after
 * MMF asked for a pause, or paused by hand. The tab title and the Downloads tab carry it too, so it
 * shows from another browser tab. Before 1.0.4 a pause showed only on the Downloads screen.
 */
const TITLE = 'DESYNC 3D Vault';
const BANNERS = { held: 'banner-circuit', waiting: 'banner-wait', paused: 'banner-paused' };

export function waitMessage(status, now = new Date()) {
  const until = new Date(status.wait_until);
  const minutes = Math.max(1, Math.ceil((until - now) / 60000));
  const time = until.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  const reason = status.wait_reason ? `${status.wait_reason} ` : '';
  return `${reason}Downloads carry on by themselves at ${time}, in ${minutes} minute${minutes === 1 ? '' : 's'}.`;
}

/** The one stop that matters most, or null while downloads run. A hold outranks a wait or a pause. */
export function queueStop(status, now = new Date()) {
  if (!status) return null;
  if (status.circuit_breaker_tripped) {
    return { kind: 'held', label: 'Held', message: status.circuit_breaker_reason || 'MMF refused a download.' };
  }
  if (status.is_paused) {
    return { kind: 'paused', label: 'Paused', message: 'Nothing new starts until you resume. Transfers already running finish.' };
  }
  if (status.wait_until) return { kind: 'waiting', label: 'Waiting', message: waitMessage(status, now) };
  return null;
}

export function showQueueState(status) {
  const stop = queueStop(status);
  for (const [kind, id] of Object.entries(BANNERS)) {
    const banner = document.getElementById(id);
    if (banner) banner.hidden = stop?.kind !== kind;
  }
  const message = stop && document.getElementById(`${BANNERS[stop.kind]}-msg`);
  if (message) message.textContent = stop.message;
  document.title = stop ? `${stop.label}: ${TITLE}` : TITLE;
  document.getElementById('nav-tab-downloads')?.classList.toggle('nav-attention', Boolean(stop));
  return stop;
}

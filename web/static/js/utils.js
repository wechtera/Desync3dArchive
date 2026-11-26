/**
 * web/static/js/utils.js - Shared UI formatting and sanitization utilities
 */

import { html } from './template.js';

/**
 * Parses a time from the server. SQLite's CURRENT_TIMESTAMP gives UTC with a space and no zone.
 * Python's isoformat() gives local time with a T, which the browser already reads as local.
 */
/** When a library's size and counts were last refreshed, and by which kind of run. */
export function libraryFigures(lib) {
  if (!lib.figures_at) return 'Never scanned';
  const when = parseServerTime(lib.figures_at)?.toLocaleString() || lib.figures_at;
  return `${when}, ${lib.figures_by === 'full' ? 'by a full rescan' : 'when folders were added'}`;
}

export function parseServerTime(val) {
  if (!val) return null;
  const text = String(val);
  // A space and no zone means SQLite's CURRENT_TIMESTAMP, which is UTC.
  const isSqliteUtc = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(\.\d+)?$/.test(text);
  const date = new Date(isSqliteUtc ? `${text.replace(' ', 'T')}Z` : text);
  return Number.isNaN(date.getTime()) ? null : date;
}

const pad = (n) => String(n).padStart(2, '0');

export function formatLocalDate(val) {
  const d = parseServerTime(val);
  if (!d) return val || '-';
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export function formatLocalDateTime(val) {
  const d = parseServerTime(val);
  if (!d) return val || '-';
  return `${formatLocalDate(val)} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function formatBytes(bytes, decimals = 1) {
  if (!bytes || bytes <= 0) return '0 B';
  const k = 1024;
  const dm = decimals < 0 ? 0 : decimals;
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB'];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return `${parseFloat((bytes / Math.pow(k, i)).toFixed(dm))} ${sizes[i]}`;
}

export function plural(count, word, many = `${word}s`) {
  return `${Number(count).toLocaleString()} ${count === 1 ? word : many}`;
}

export function getFileExtension(filename) {
  if (!filename) return 'FILE';
  const parts = filename.split('.');
  return parts.length > 1 ? parts.pop().toUpperCase() : 'FILE';
}

const STATUS_BADGES = {
  completed: ['status-completed', 'Archived'],
  // Not stored: a finished job whose model still has a file in Download Issues.
  completed_with_issues: ['status-issues', 'Completed with issues'],
  queued: ['status-queued', 'Queued'],
  partial: ['status-partial', 'Partial'],
  failed: ['status-failed', 'Failed'],
};

export function statusBadge(status) {
  const s = (status || 'not_downloaded').toLowerCase();
  if (['downloading', 'staging_complete', 'offloading'].includes(s)) {
    return html`<span class="status-badge status-queued">${s.replace('_', ' ')}</span>`;
  }
  const [css, label] = STATUS_BADGES[s] || ['status-not_downloaded', 'Not Downloaded'];
  return html`<span class="status-badge ${css}">${label}</span>`;
}

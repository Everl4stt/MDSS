/* main.js — общие утилиты для всей админки */

/**
 * Форматирует дату в локальный русский формат.
 * @param {string|null} iso
 */
function fmtDate(iso) {
  if (!iso) return '—';
  return new Date(iso).toLocaleString('ru-RU', {
    day: '2-digit', month: '2-digit', year: 'numeric',
    hour: '2-digit', minute: '2-digit',
  });
}

/**
 * Возвращает HTML бейджа статуса документа.
 * @param {string} status
 */
function statusBadge(status) {
  const map = {
    active:   ['active',   'Активен'],
    pending:  ['pending',  'Ожидает'],
    indexing: ['indexing', 'Индексация'],
    error:    ['error',    'Ошибка'],
    deleted:  ['deleted',  'Удалён'],
  };
  const [cls, label] = map[status] ?? ['deleted', status];
  return `<span class="badge badge-${cls}">${label}</span>`;
}

/**
 * Показывает временный toast-уведомление.
 * @param {string} message
 * @param {'success'|'error'} type
 */
function showToast(message, type = 'success') {
  const el = document.createElement('div');
  el.className = `toast toast-${type}`;
  el.textContent = message;
  el.style.cssText = `
    position:fixed; bottom:24px; right:24px; z-index:999;
    background:${type === 'error' ? 'var(--c-red-dim)' : 'var(--c-green-dim)'};
    color:${type === 'error' ? 'var(--c-red)' : 'var(--c-green)'};
    border:1px solid ${type === 'error' ? 'rgba(255,90,101,.3)' : 'rgba(62,207,122,.3)'};
    padding:12px 18px; border-radius:8px; font-size:13.5px; font-weight:500;
    box-shadow:0 4px 20px rgba(0,0,0,.4);
    animation: slide-up .2s ease;
  `;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 3500);
}

/**
 * Простой fetch с базовой обработкой ошибок.
 * @param {string} url
 * @param {RequestInit} options
 */
async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...options.headers },
    ...options,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      detail = body.detail ?? detail;
    } catch (_) {}
    throw new Error(detail);
  }
  return res.json();
}

/** Форматирует размер файла в читаемый вид. */
function fmtSize(bytes) {
  if (!bytes) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
}
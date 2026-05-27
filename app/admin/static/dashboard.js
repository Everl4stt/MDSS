/* dashboard.js */

async function loadStats() {
  try {
    const data = await apiFetch('/api/v1/documents/stats');
    document.getElementById('stat-docs').textContent    = data.total    ?? 0;
    document.getElementById('stat-active').textContent  = data.active   ?? 0;
    document.getElementById('stat-pending').textContent = (data.pending ?? 0) + (data.indexing ?? 0);
    document.getElementById('stat-chats').textContent   = data.chats_today ?? 0;
  } catch (e) {
    console.error('Ошибка загрузки статистики:', e);
    ['stat-docs','stat-active','stat-pending','stat-chats'].forEach(id => {
      document.getElementById(id).textContent = '—';
    });
  }
}

async function loadRecentDocs() {
  const tbody = document.getElementById('recent-docs');
  try {
    const data = await apiFetch('/api/v1/documents?page=1&page_size=5');
    const docs = data.items ?? [];
    if (docs.length === 0) {
      tbody.innerHTML = '<tr><td colspan="4" class="table-empty">Нет документов. Загрузите первую клиническую рекомендацию.</td></tr>';
      return;
    }
    tbody.innerHTML = docs.map(d => `
      <tr>
        <td style="max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"
            title="${escHtml(d.title)}">${escHtml(d.title)}</td>
        <td><code style="font-family:var(--font-mono);font-size:12px">${escHtml(d.mkb_codes ?? '—')}</code></td>
        <td>${statusBadge(d.status)}</td>
        <td style="color:var(--text-2);font-size:12.5px">${fmtDate(d.uploaded_at)}</td>
      </tr>
    `).join('');
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="4" class="table-empty" style="color:var(--c-red)">Ошибка загрузки</td></tr>`;
  }
}

function escHtml(str) {
  return String(str ?? '')
    .replace(/&/g,'&amp;').replace(/</g,'&lt;')
    .replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

loadStats();
loadRecentDocs();
/* documents.js — полный функционал страницы документов */

let allDocs = [];
let currentPage = 1;
const PAGE_SIZE = 15;
let deleteTargetId = null;
let statusPollers = {}; // doc_id → intervalId

// ── Загрузка и рендер ─────────────────────────────────────

async function loadDocs() {
  try {
    const data = await apiFetch('/api/v1/documents?page_size=50');
    allDocs = data.items;
    renderTable();
  } catch (e) {
    document.getElementById('docs-tbody').innerHTML =
      `<tr><td colspan="7" class="table-empty" style="color:var(--c-red)">
        Ошибка загрузки: ${e.message}
      </td></tr>`;
  }
}

function getFiltered() {
  const q      = document.getElementById('search-input').value.toLowerCase();
  const status = document.getElementById('status-filter').value;
  return allDocs.filter(d => {
    const matchQ = !q ||
      d.title.toLowerCase().includes(q) ||
      (d.mkb_codes ?? '').toLowerCase().includes(q);
    const matchS = !status || d.status === status;
    return matchQ && matchS;
  });
}

function filterDocs() { currentPage = 1; renderTable(); }

function renderTable() {
  const filtered = getFiltered();
  const total = filtered.length;
  const pages = Math.ceil(total / PAGE_SIZE) || 1;
  const slice = filtered.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE);

  document.getElementById('docs-count').textContent =
    `${total} документ${total === 1 ? '' : total < 5 ? 'а' : 'ов'}`;

  const tbody = document.getElementById('docs-tbody');
  if (slice.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" class="table-empty">
      Нет документов. Загрузите первую клиническую рекомендацию.
    </td></tr>`;
  } else {
    tbody.innerHTML = slice.map(d => `
      <tr id="doc-row-${d.id}">
        <td style="max-width:260px">
          <div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:500"
               title="${escHtml(d.title)}">${escHtml(d.title)}</div>
          ${d.source_url
            ? `<a href="${escHtml(d.source_url)}" target="_blank"
                  style="font-size:11.5px;color:var(--c-blue)">cr.minzdrav.gov.ru ↗</a>`
            : ''}
        </td>
        <td><code style="font-size:12px;font-family:var(--font-mono)">${d.mkb_codes ?? '—'}</code></td>
        <td style="color:var(--text-2)">${d.year ?? '—'}</td>
        <td style="font-family:var(--font-mono);font-size:12.5px" id="chunks-${d.id}">
          ${d.chunk_count ?? '—'}
        </td>
        <td id="status-${d.id}">${statusBadge(d.status)}</td>
        <td style="color:var(--text-2);font-size:12.5px">${fmtDate(d.uploaded_at)}</td>
        <td>
          <div style="display:flex;gap:4px">
            <button class="btn btn-ghost btn-sm" title="Переиндексировать"
                    onclick="reindexDoc(${d.id})" ${['indexing','pending'].includes(d.status) ? 'disabled' : ''}>↻</button>
            <button class="btn btn-ghost btn-sm" style="color:var(--c-red)" title="Удалить"
                    onclick="openDeleteModal(${d.id}, '${escHtml(d.title)}')">✕</button>
          </div>
        </td>
      </tr>
    `).join('');
  }

  // Запускаем polling для документов в процессе индексации
  slice.forEach(d => {
    if (d.status === 'indexing' || d.status === 'pending') {
      startPolling(d.id);
    }
  });

  // Пагинация
  const pg = document.getElementById('pagination');
  pg.innerHTML = '';
  for (let i = 1; i <= pages; i++) {
    const btn = document.createElement('button');
    btn.className = `page-btn${i === currentPage ? ' active' : ''}`;
    btn.textContent = i;
    btn.onclick = () => { currentPage = i; renderTable(); };
    pg.appendChild(btn);
  }
}

// ── Polling статуса ───────────────────────────────────────

function startPolling(docId) {
  if (statusPollers[docId]) return; // уже опрашиваем
  statusPollers[docId] = setInterval(() => pollDocStatus(docId), 3000);
}

async function pollDocStatus(docId) {
  try {
    const doc = await apiFetch(`/api/v1/documents/${docId}`);
    const statusEl = document.getElementById(`status-${docId}`);
    const chunksEl = document.getElementById(`chunks-${docId}`);

    if (statusEl) statusEl.innerHTML = statusBadge(doc.status);
    if (chunksEl && doc.chunk_count) chunksEl.textContent = doc.chunk_count;

    // Обновляем в allDocs
    const idx = allDocs.findIndex(d => d.id === docId);
    if (idx !== -1) allDocs[idx] = doc;

    // Если завершил — останавливаем polling
    if (doc.status !== 'indexing' && doc.status !== 'pending') {
      clearInterval(statusPollers[docId]);
      delete statusPollers[docId];

      if (doc.status === 'active') {
        showToast(`✓ «${doc.title}» проиндексирован (${doc.chunk_count} чанков)`);
      } else if (doc.status === 'error') {
        showToast(`Ошибка индексации: ${doc.error_message ?? 'неизвестная ошибка'}`, 'error');
      }
    }
  } catch (e) {
    // Если документ недоступен — останавливаем polling
    clearInterval(statusPollers[docId]);
    delete statusPollers[docId];
  }
}

// ── Переиндексация ────────────────────────────────────────

async function reindexDoc(id) {
  try {
    await apiFetch(`/api/v1/documents/${id}/reindex`, { method: 'POST' });
    showToast('Переиндексация запущена');
    // Обновляем статус локально и запускаем polling
    const idx = allDocs.findIndex(d => d.id === id);
    if (idx !== -1) allDocs[idx].status = 'pending';
    renderTable();
    startPolling(id);
  } catch (e) {
    showToast(`Ошибка: ${e.message}`, 'error');
  }
}

// ── Загрузка PDF ─────────────────────────────────────────

function openUploadModal() {
  document.getElementById('upload-modal').style.display = 'flex';
}

function closeUploadModal(e) {
  if (e && e.target !== document.getElementById('upload-modal')) return;
  document.getElementById('upload-modal').style.display = 'none';
  clearFile();
  document.getElementById('upload-error').style.display = 'none';
  document.getElementById('upload-progress').style.display = 'none';
}

// Drag & drop
const dropZone = document.getElementById('drop-zone');
dropZone.addEventListener('click', () => document.getElementById('file-input').click());
dropZone.addEventListener('dragover', e => { e.preventDefault(); dropZone.classList.add('drag-over'); });
dropZone.addEventListener('dragleave', () => dropZone.classList.remove('drag-over'));
dropZone.addEventListener('drop', e => {
  e.preventDefault(); dropZone.classList.remove('drag-over');
  const f = e.dataTransfer.files[0]; if (f) setFile(f);
});

function handleFileSelect(e) { if (e.target.files[0]) setFile(e.target.files[0]); }

function setFile(file) {
  if (!file.name.toLowerCase().endsWith('.pdf')) {
    showToast('Допускаются только PDF-файлы', 'error'); return;
  }
  document.getElementById('drop-zone').style.display = 'none';
  document.getElementById('file-preview').style.display = 'flex';
  document.getElementById('file-name').textContent = `${file.name} (${fmtSize(file.size)})`;
  document.getElementById('file-input')._file = file;
}

function clearFile() {
  document.getElementById('drop-zone').style.display = 'block';
  document.getElementById('file-preview').style.display = 'none';
  document.getElementById('file-name').textContent = '—';
  const inp = document.getElementById('file-input');
  inp.value = ''; inp._file = null;
}

async function submitUpload() {
  const file = document.getElementById('file-input')._file;
  if (!file) { showToast('Выберите PDF-файл', 'error'); return; }

  const errEl      = document.getElementById('upload-error');
  const progressWrap = document.getElementById('upload-progress');
  const progressFill = document.getElementById('progress-fill');
  const progressLabel = document.getElementById('progress-label');
  errEl.style.display = 'none';
  progressWrap.style.display = 'flex';
  progressLabel.textContent = 'Загрузка файла...';

  const formData = new FormData();
  formData.append('file', file);

  const title     = document.getElementById('doc-title').value;
  const mkb       = document.getElementById('doc-mkb').value;
  const year      = document.getElementById('doc-year').value;
  const sourceUrl = document.getElementById('doc-url').value;

  if (title)     formData.append('title', title);
  if (mkb)       formData.append('mkb_codes', mkb);
  if (year)      formData.append('year', year);
  if (sourceUrl) formData.append('source_url', sourceUrl);

  try {
    // XHR для отслеживания прогресса загрузки
    const result = await uploadWithProgress(formData, progressFill, progressLabel);

    progressLabel.textContent = 'Индексация запущена...';
    progressFill.style.width = '100%';

    // Добавляем в таблицу с pending-статусом
    allDocs.unshift({
      id: result.document_id,
      title: title || file.name.replace('.pdf', ''),
      mkb_codes: mkb || null,
      year: year ? parseInt(year) : null,
      source_url: sourceUrl || null,
      status: 'pending',
      chunk_count: 0,
      uploaded_at: new Date().toISOString(),
      indexed_at: null,
      file_hash: '',
      file_size_bytes: file.size,
      error_message: null,
      short_title: null,
    });

    renderTable();
    closeUploadModal();
    showToast(`Документ загружен (id=${result.document_id}). Индексация в фоне.`);

    // Сразу начинаем polling
    startPolling(result.document_id);

  } catch (e) {
    progressWrap.style.display = 'none';
    errEl.textContent = e.message;
    errEl.style.display = 'block';
  }
}

function uploadWithProgress(formData, progressFill, progressLabel) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();

    xhr.upload.addEventListener('progress', e => {
      if (e.lengthComputable) {
        const pct = Math.round((e.loaded / e.total) * 85);
        progressFill.style.width = pct + '%';
        progressLabel.textContent = `Загрузка: ${pct}%`;
      }
    });

    xhr.addEventListener('load', () => {
      if (xhr.status === 202) {
        try { resolve(JSON.parse(xhr.responseText)); }
        catch { reject(new Error('Некорректный ответ сервера')); }
      } else {
        let detail = `HTTP ${xhr.status}`;
        try { detail = JSON.parse(xhr.responseText).detail ?? detail; } catch {}
        reject(new Error(detail));
      }
    });

    xhr.addEventListener('error', () => reject(new Error('Ошибка сети')));

    // Передаём JWT-токен (если API-клиент его использует)
    xhr.open('POST', '/api/v1/documents');
    // Токен берём из localStorage если он там сохранён при входе
    const token = localStorage.getItem('access_token');
    if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`);
    xhr.send(formData);
  });
}

// ── Удаление ─────────────────────────────────────────────

function openDeleteModal(id, name) {
  deleteTargetId = id;
  document.getElementById('delete-doc-name').textContent = name;
  document.getElementById('delete-modal').style.display = 'flex';
}

function closeDeleteModal(e) {
  if (e && e.target !== document.getElementById('delete-modal')) return;
  document.getElementById('delete-modal').style.display = 'none';
  deleteTargetId = null;
}

async function confirmDelete() {
  if (!deleteTargetId) return;
  try {
    await apiFetch(`/api/v1/documents/${deleteTargetId}`, { method: 'DELETE' });
    allDocs = allDocs.filter(d => d.id !== deleteTargetId);
    renderTable();
    showToast('Документ удалён');
    closeDeleteModal();
  } catch (e) {
    showToast(`Ошибка: ${e.message}`, 'error');
  }
}

// ── Helpers ───────────────────────────────────────────────

function escHtml(str) {
  return String(str ?? '')
    .replace(/&/g,'&amp;').replace(/</g,'&lt;')
    .replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

// ── Init ─────────────────────────────────────────────────
loadDocs();
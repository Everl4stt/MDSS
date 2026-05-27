/* chat.js — тестовый чат с персистентной историей */

// ── Константы ─────────────────────────────────────────────
const SESSION_KEY_STORAGE = 'sppvr_chat_session_key';

// ── Состояние ─────────────────────────────────────────────
let sessionKey = null;
let isLoading  = false;

const messagesEl = document.getElementById('messages');
const inputEl    = document.getElementById('chat-input');
const sendBtn    = document.getElementById('send-btn');

// ── Инициализация: восстановление сессии при загрузке ─────

async function initChat() {
  // Пробуем подгрузить сохранённый ключ сессии
  const savedKey = localStorage.getItem(SESSION_KEY_STORAGE);

  if (savedKey) {
    try {
      await loadHistory(savedKey);
      // loadHistory ставит sessionKey если успешно
    } catch (e) {
      // Сессия не найдена на сервере (удалена) — начинаем заново
      localStorage.removeItem(SESSION_KEY_STORAGE);
      showWelcome();
    }
  } else {
    showWelcome();
  }

  inputEl.focus();
}

function showWelcome() {
  messagesEl.innerHTML = `
    <div class="message message-system">
      <div class="message-bubble">
        Добро пожаловать в тестовый чат СППВР. Задайте вопрос по клинической
        ситуации — система найдёт релевантные разделы из официальных клинических
        рекомендаций Минздрава РФ и сформирует ответ.
      </div>
    </div>`;
}

// ── Загрузка истории с сервера ────────────────────────────

async function loadHistory(key) {
  const data = await apiFetch(`/api/v1/chat/${key}/history?limit=100`);

  if (!data || !data.messages || data.messages.length === 0) {
    // Сессия есть, но пустая — используем её
    sessionKey = key;
    localStorage.setItem(SESSION_KEY_STORAGE, key);
    showWelcome();
    return;
  }

  sessionKey = key;
  localStorage.setItem(SESSION_KEY_STORAGE, key);

  // Рендерим все сообщения из истории
  messagesEl.innerHTML = '';
  let lastSources = [];

  for (const msg of data.messages) {
    if (msg.role === 'user') {
      appendUserMessage(msg.content, msg.created_at);
    } else {
      appendAssistantMessage(
        msg.content,
        msg.sources ?? [],
        msg.no_relevant_data,
        msg.llm_provider,
        msg.created_at,
      );
      lastSources = msg.sources ?? [];
    }
  }

  // Восстанавливаем панель источников последнего ответа
  if (lastSources.length > 0) {
    renderSources(lastSources);
  }

  // Добавляем разделитель "предыдущая сессия"
  const divider = document.createElement('div');
  divider.className = 'message message-system';
  divider.innerHTML = `<div class="message-bubble" style="font-size:11px;padding:6px 12px">
    История загружена · ${data.messages.length} сообщений
  </div>`;
  messagesEl.appendChild(divider);

  scrollToBottom();
}

// ── Рендер сообщений ──────────────────────────────────────

function appendUserMessage(text, isoTime) {
  const el = document.createElement('div');
  el.className = 'message message-user';
  el.innerHTML = `
    <div class="message-bubble">${escHtml(text)}</div>
    <div class="message-meta">${fmtMsgTime(isoTime)}</div>
  `;
  messagesEl.appendChild(el);
  scrollToBottom();
}

function appendTypingIndicator() {
  removeTypingIndicator();
  const el = document.createElement('div');
  el.className = 'message message-assistant';
  el.id = 'typing-indicator';
  el.innerHTML = `
    <div class="message-bubble" style="padding:14px 18px">
      <div class="typing-dots"><span></span><span></span><span></span></div>
    </div>`;
  messagesEl.appendChild(el);
  scrollToBottom();
}

function removeTypingIndicator() {
  document.getElementById('typing-indicator')?.remove();
}

function appendAssistantMessage(text, sources, noData, provider, isoTime) {
  const el = document.createElement('div');
  el.className = 'message message-assistant';

  const borderStyle = noData ? 'border-left:3px solid var(--c-amber)' : '';
  const colorStyle  = noData ? 'color:var(--text-2)' : '';

  let sourcesHtml = '';
  if (sources.length > 0) {
    const chips = sources.map((s, i) =>
      `<span class="source-chip" onclick="highlightSource(${i})"
             title="${escHtml(s.doc_title)}">
         <span class="source-chip-dot"></span>
         [${i + 1}] ${escHtml(truncate(s.doc_title, 30))}
       </span>`
    ).join('');
    sourcesHtml = `<div class="message-sources">${chips}</div>`;
  }

  const metaParts = [fmtMsgTime(isoTime)];
  if (sources.length) metaParts.push(`${sources.length} источн.`);
  if (provider)       metaParts.push(provider);

  el.innerHTML = `
    <div class="message-bubble" style="${borderStyle};${colorStyle}">${formatAnswer(text)}</div>
    ${sourcesHtml}
    <div class="message-meta">${metaParts.join(' · ')}</div>
  `;
  messagesEl.appendChild(el);
  scrollToBottom();
}

// ── Панель источников ─────────────────────────────────────

function renderSources(sources) {
  const list  = document.getElementById('sources-list');
  const badge = document.getElementById('sources-badge');
  badge.textContent = sources.length;

  if (!sources.length) {
    list.innerHTML = '<p class="sources-empty">Релевантных источников не найдено.</p>';
    return;
  }

  list.innerHTML = sources.map((s, i) => {
    const pct = Math.round((s.score ?? 0) * 100);
    const uddLabel = s.udd_level ? `УДД ${s.udd_level}` : '';
    const uurLabel = s.uur_level ? `УУР ${['A','B','C'][s.uur_level - 1] ?? s.uur_level}` : '';
    const evidence = [uddLabel, uurLabel].filter(Boolean).join(', ');
    const pageStr  = s.page_start ? `стр. ${s.page_start}${s.page_end && s.page_end !== s.page_start ? '–' + s.page_end : ''}` : '';

    return `
      <div class="source-card" id="source-card-${i}">
        <div style="display:flex;align-items:center;gap:6px">
          <span style="font-family:var(--font-mono);font-size:11px;color:var(--text-3);
                       background:var(--bg);border:1px solid var(--border);
                       padding:1px 7px;border-radius:20px">[${i + 1}]</span>
          <div class="source-card-doc" title="${escHtml(s.doc_title)}">${escHtml(truncate(s.doc_title, 45))}</div>
        </div>
        ${s.section_title ? `<div class="source-card-section">§ ${escHtml(s.section_title)}</div>` : ''}
        ${evidence ? `<div style="font-size:11px;color:var(--c-amber)">${evidence}</div>` : ''}
        <div class="source-card-text">${escHtml(s.chunk_text)}</div>
        <div class="source-card-score">
          <span>${pct}%</span>
          <div class="score-bar"><div class="score-fill" style="width:${pct}%"></div></div>
          ${pageStr ? `<span>${pageStr}</span>` : ''}
          ${s.source_url ? `<a href="${escHtml(s.source_url)}" target="_blank"
              style="color:var(--c-blue);font-size:11px;margin-left:auto">↗</a>` : ''}
        </div>
      </div>`;
  }).join('');
}

function highlightSource(i) {
  document.querySelectorAll('.source-card').forEach(el =>
    el.style.borderLeftColor = 'var(--c-blue)'
  );
  const card = document.getElementById(`source-card-${i}`);
  if (!card) return;
  card.style.borderLeftColor = 'var(--c-amber)';
  card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

// ── Отправка сообщения ────────────────────────────────────

async function sendMessage(e) {
  if (e) e.preventDefault();
  if (isLoading) return;

  const text = inputEl.value.trim();
  if (!text) return;

  inputEl.value = '';
  inputEl.style.height = 'auto';
  appendUserMessage(text, new Date().toISOString());
  setLoading(true);
  appendTypingIndicator();

  try {
    const data = await apiFetch('/api/v1/chat', {
      method: 'POST',
      body: JSON.stringify({ query: text, session_key: sessionKey }),
    });

    // Сохраняем session_key после первого ответа
    if (!sessionKey || sessionKey !== data.session_key) {
      sessionKey = data.session_key;
      localStorage.setItem(SESSION_KEY_STORAGE, sessionKey);
    }

    removeTypingIndicator();
    appendAssistantMessage(
      data.answer,
      data.sources ?? [],
      data.no_relevant_data,
      data.llm_provider,
      new Date().toISOString(),
    );
    renderSources(data.sources ?? []);

  } catch (err) {
    removeTypingIndicator();
    appendAssistantMessage(`Ошибка: ${err.message}`, [], false, null, new Date().toISOString());
    renderSources([]);
  } finally {
    setLoading(false);
    inputEl.focus();
  }
}

// ── Новый диалог ──────────────────────────────────────────

async function clearChat() {
  // Удаляем старую сессию на сервере если она есть
  if (sessionKey) {
    try {
      await apiFetch(`/api/v1/chat/${sessionKey}`, { method: 'DELETE' });
    } catch (_) { /* если уже удалена — не страшно */ }
  }

  sessionKey = null;
  localStorage.removeItem(SESSION_KEY_STORAGE);

  messagesEl.innerHTML = `
    <div class="message message-system">
      <div class="message-bubble">Новый диалог начат. Задайте вопрос.</div>
    </div>`;

  document.getElementById('sources-list').innerHTML =
    '<p class="sources-empty">После первого запроса здесь появятся источники.</p>';
  document.getElementById('sources-badge').textContent = '0';

  inputEl.focus();
}

// ── Вспомогательные ──────────────────────────────────────

function setLoading(val) {
  isLoading = val;
  sendBtn.disabled = val;
  inputEl.disabled = val;
}

function scrollToBottom() {
  messagesEl.scrollTo({ top: messagesEl.scrollHeight, behavior: 'smooth' });
}

function autoResize(el) {
  el.style.height = 'auto';
  el.style.height = Math.min(el.scrollHeight, 180) + 'px';
}

function handleKey(e) {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMessage(e); }
}

function escHtml(str) {
  return String(str ?? '')
    .replace(/&/g,'&amp;').replace(/</g,'&lt;')
    .replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function formatAnswer(text) {
  return escHtml(text)
    .replace(/\n/g, '<br>')
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/\[(\d+)\]/g,
      '<span style="font-family:var(--font-mono);font-size:11px;color:var(--c-blue);' +
      'cursor:pointer;font-weight:600" onclick="highlightSource($1 - 1)">[$1]</span>');
}

/** Время для метки сообщения. Если isoTime не передан — текущее время. */
function fmtMsgTime(isoTime) {
  const d = isoTime ? new Date(isoTime) : new Date();
  return d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
}

function truncate(str, n) {
  return str && str.length > n ? str.slice(0, n) + '…' : (str ?? '');
}

// ── Init ─────────────────────────────────────────────────
// main.js вызывает _initToken() синхронно, но сам fetch асинхронный.
// Ждём 350ms чтобы Bearer-токен успел подгрузиться, затем восстанавливаем историю.
// Это приемлемо: initChat() — не критический путь, история грузится фоном.
setTimeout(initChat, 350);
const $ = (id) => document.getElementById(id);
const state = { report: null, activeFlag: null, activeEst: 'A', loading: false };

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function money(n) {
  if (n === null || n === undefined) return '—';
  return Math.round(n).toLocaleString('ru-RU').replace(/,/g, ' ') + ' ₽';
}
function params() {
  return {
    floor_area: $('floor_area').value,
    ceiling_height: $('ceiling_height').value,
    rooms: $('rooms').value,
    bathrooms: $('bathrooms').value,
    perimeter: $('perimeter').value,
    wall_area: $('wall_area').value,
  };
}

/* ---------- загрузка файлов ---------- */
function bindZone(key) {
  const input = $('file' + key);
  const zone = $('zone' + key);
  const nameEl = $('name' + key);
  input.addEventListener('change', () => {
    if (input.files[0]) {
      nameEl.textContent = input.files[0].name;
      nameEl.title = input.files[0].name;
      zone.classList.add('loaded');
    }
  });
  zone.addEventListener('dragover', e => { e.preventDefault(); zone.classList.add('drag'); });
  zone.addEventListener('dragleave', () => zone.classList.remove('drag'));
  zone.addEventListener('drop', e => {
    e.preventDefault();
    zone.classList.remove('drag');
    if (e.dataTransfer.files[0]) {
      input.files = e.dataTransfer.files;
      input.dispatchEvent(new Event('change'));
    }
  });
}
bindZone('A');
bindZone('B');

/* ---------- статус AI ---------- */
fetch('/api/status').then(r => r.json()).then(s => {
  const pill = $('aiStatus');
  if (s.available) {
    pill.textContent = '● ИИ подключён';
    pill.title = s.message || '';
    pill.className = 'pill pill-ok';
  } else {
    pill.textContent = '● Проверка без ИИ — только арифметика';
    pill.title = s.message || '';
    pill.className = 'pill pill-muted';
  }
}).catch(() => {});

/* ---------- запуск проверки ---------- */
function setLoading(on) {
  state.loading = on;
  $('btnAnalyze').disabled = on;
  $('btnDemo').disabled = on;
  $('btnAnalyze').textContent = on ? 'Считаем…' : 'Проверить смету →';
  $('errorBox').hidden = true;
}

function showError(msg) {
  $('errorBox').textContent = msg;
  $('errorBox').hidden = false;
}

async function post(url, form) {
  const r = await fetch(url, { method: 'POST', body: form });
  let data;
  try { data = await r.json(); } catch (_) { throw new Error('Сервер вернул некорректный ответ'); }
  if (!r.ok) throw new Error(data.error || 'Ошибка сервера');
  return data;
}

$('btnAnalyze').addEventListener('click', async () => {
  const fa = $('fileA').files[0];
  const fb = $('fileB').files[0];
  if (!fa && !fb) { showError('Загрузите хотя бы одну смету.'); return; }
  const form = new FormData();
  Object.entries(params()).forEach(([k, v]) => form.append(k, v));
  if (fa) form.append('estimate_a', fa);
  if (fb) form.append('estimate_b', fb);
  setLoading(true);
  try {
    render(await post('/api/analyze', form));
  } catch (e) { showError(e.message); }
  finally { setLoading(false); }
});

$('btnDemo').addEventListener('click', async () => {
  // Для примера подставляем размеры, если пользователь ещё ничего не ввёл
  const demo = { floor_area: '50', ceiling_height: '2.7', rooms: '2', bathrooms: '1', perimeter: '28' };
  Object.entries(demo).forEach(([k, v]) => {
    if (!$(k).value) $(k).value = v;
  });
  const form = new FormData();
  Object.entries(params()).forEach(([k, v]) => form.append(k, v));
  setLoading(true);
  try {
    const report = await post('/api/demo', form);
    $('nameA').textContent = 'estimate_a.csv (демо)';
    $('nameB').textContent = 'estimate_b.csv (демо)';
    $('zoneA').classList.add('loaded');
    $('zoneB').classList.add('loaded');
    render(report);
  } catch (e) { showError(e.message); }
  finally { setLoading(false); }
});

/* ---------- отрисовка отчёта ---------- */
function render(report) {
  state.report = report;
  state.activeFlag = null;
  state.activeEst = 'A';
  $('emptyState').hidden = true;
  $('report').hidden = false;
  const s = report.summary;
  $('reportSubtitle').textContent = s.has_comparison
    ? 'Сравнили обе сметы. Ошибки в цифрах и просто отличия показаны отдельно, чтобы никого не обвинить зря.'
    : 'Проверили одну смету. Загрузите вторую, чтобы увидеть, что изменилось.';

  const c = report.confidence;
  $('confidence').innerHTML = `<div class="num">${c.score}%</div><div class="lbl">уверенность отчёта</div>`;
  $('confidence').title = c.factors.join('\n');

  $('summary').innerHTML = `
    <div class="card red"><div class="value">${money(s.proven_overpay)}</div><div class="label">ошибки в цифрах — можно требовать поправить</div></div>
    <div class="card blue"><div class="value">${money(s.discussion_delta)}</div><div class="label">отличия смет — повод задать вопрос</div></div>
    <div class="card"><div class="value">${s.counts.red + s.counts.fact + s.counts.yellow}</div><div class="label">найдено: ${s.counts.red} ошибок · ${s.counts.fact} отличий · ${s.counts.yellow} вопросов</div></div>
    ${s.hidden ? `<div class="card"><div class="value">+${s.hidden}</div><div class="label">ещё замечаний (показаны самые важные)</div></div>` : ''}`;

  $('warnings').innerHTML = [...(report.warnings || []),
    ...(report.ai && !report.ai.available ? ['ИИ сейчас недоступен, поэтому цифры проверены локально по формулам.'] : [])
  ].map(w => `<div class="warn">⚠ ${esc(w)}</div>`).join('');

  const groups = { red: [], fact: [], yellow: [] };
  report.flags.forEach(f => (groups[f.category] || []).push(f));
  $('redCount').textContent = `(${groups.red.length})`;
  $('factCount').textContent = `(${groups.fact.length})`;
  $('yellowCount').textContent = `(${groups.yellow.length})`;

  for (const [key, el] of [['red','redFlags'],['fact','factFlags'],['yellow','yellowFlags']]) {
    $(el).innerHTML = groups[key].map(f => flagHtml(f)).join('') || '<div class="hint">Пусто — это хорошо.</div>';
  }
  document.querySelectorAll('.flag').forEach(node => {
    node.addEventListener('click', () => selectFlag(node.dataset.id));
  });

  renderTabs();
  renderTable();
  if (report.flags.length) selectFlag(report.flags[0].id);
  else $('detail').innerHTML = '<div class="detail-empty">Подозрительных позиций не найдено. Это не гарантия честности сметы, но математических ошибок по вашим размерам не обнаружено.</div>';
  $('report').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function flagHtml(f) {
  const amt = f.category === 'yellow' ? '' : `<div class="flag-amount">${money(f.amount)}</div>`;
  return `<div class="flag ${f.category}" data-id="${f.id}">
    <div class="flag-top"><div class="flag-title">${esc(f.title)}</div>${amt}</div>
    <div class="flag-meta">${esc(f.estimate)} · строка ${esc(f.line)} · уверенность ${f.confidence}%</div>
  </div>`;
}

function renderTabs() {
  const keys = Object.keys(state.report.estimates || {});
  $('tabs').innerHTML = keys.map(k =>
    `<button class="tab ${k === state.activeEst ? 'active' : ''}" data-est="${esc(k)}">Смета ${esc(k)}</button>`
  ).join('');
  document.querySelectorAll('.tab').forEach(b => b.addEventListener('click', () => {
    state.activeEst = b.dataset.est;
    renderTabs(); renderTable();
  }));
}

function renderTable() {
  const est = state.report.estimates && state.report.estimates[state.activeEst];
  const thead = document.querySelector('#itemsTable thead');
  const tbody = document.querySelector('#itemsTable tbody');
  if (!est) { thead.innerHTML = ''; tbody.innerHTML = ''; return; }
  thead.innerHTML = '<tr><th>№</th><th>Работа (распознанная строка)</th><th class="num">Кол-во</th><th class="num">Цена</th><th class="num">Сумма</th></tr>';
  tbody.innerHTML = est.items.map(it => `<tr data-line="${esc(it.line)}" title="${esc(it.raw)}">
    <td>${esc(it.line)}</td><td>${esc(it.name)}</td>
    <td class="num">${esc(it.qty ?? '—')} ${esc(it.unit || '')}</td>
    <td class="num">${money(it.unit_price)}</td><td class="num">${money(it.amount)}</td>
  </tr>`).join('');
  tbody.querySelectorAll('tr').forEach(tr => tr.addEventListener('click', () => {
    const line = tr.dataset.line;
    const found = state.report.flags.find(f => String(f.line) === String(line) &&
      (f.estimate === state.activeEst || f.estimate === 'A vs Б'));
    if (found) selectFlag(found.id);
  }));
  highlight();
}

function selectFlag(id) {
  const f = state.report.flags.find(x => x.id === id);
  if (!f) return;
  state.activeFlag = f;
  if (f.estimate !== 'A vs Б' && state.report.estimates[f.estimate]) {
    state.activeEst = f.estimate;
    renderTabs(); renderTable();
  }
  document.querySelectorAll('.flag').forEach(n => n.classList.toggle('active', n.dataset.id === id));
  highlight();
  const label = {red:'ДОКАЗАННАЯ ОШИБКА', fact:'ОТЛИЧИЕ СМЕТ — УТОЧНИТЕ ПРИЧИНУ', yellow:'ВОПРОС ПРОРАБУ'}[f.category];
  $('detail').innerHTML = `<div class="detail">
    <span class="badge ${f.category}">${label}</span>
    <h3>${esc(f.title)}</h3>
    <div class="calc">${esc(f.calc)}</div>
    ${f.raw ? `<div class="raw-line">Исходная строка: ${esc(f.raw)}</div>` : ''}
    ${f.amount ? `<div class="conf-row">Сумма: <b>${money(f.amount)}</b>${f.category === 'red' ? ' — можно требовать исправить' : ' — пока просто вопрос, не доказательство'}</div>` : ''}
    <h4>Что спросить</h4>
    <div class="message">${esc(f.question)}</div>
    <h4>Сообщение, можно скопировать</h4>
    <div class="message" id="msgText">${esc(f.message)}</div>
    <button class="copy" id="btnCopy">Скопировать сообщение</button>
    <div class="conf-row">Насколько мы уверены: ${f.confidence}%</div>
  </div>`;
  $('btnCopy').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(f.message);
      $('btnCopy').textContent = 'Скопировано ✓';
    } catch (_) { $('btnCopy').textContent = 'Выделите текст вручную'; }
  });
}

function highlight() {
  document.querySelectorAll('#itemsTable tr').forEach(tr => {
    tr.classList.toggle('row-active', !!state.activeFlag &&
      String(tr.dataset.line) === String(state.activeFlag.line));
  });
}

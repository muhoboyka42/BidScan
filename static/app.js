const $ = (id) => document.getElementById(id);
const ALLOWED_EXTENSIONS = ['.csv', '.xlsx', '.png', '.jpg', '.jpeg', '.webp'];
const state = {
  report: null, entry: null, activeFlag: null, activeEst: 'A',
  loading: false, entries: [], rejectedFiles: { A: null, B: null },
};

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => (
    {'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]
  ));
}

function money(n, currency = 'RUB') {
  if (n === null || n === undefined) return '—';
  const cur = ['RUB', 'USD', 'EUR'].includes(currency) ? currency : 'RUB';
  const val = Number(n);
  if (Number.isNaN(val)) return '—';
  const formatted = Math.abs(val - Math.round(val)) < 0.01
    ? Math.round(val).toLocaleString('en-US')
    : val.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return formatted + ' ' + cur;
}

function newUserId() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  return 'user-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 8);
}

function initUser() {
  let id = localStorage.getItem('bidscan_user_id') || newUserId();
  $('user_id').value = id;
  localStorage.setItem('bidscan_user_id', id);
}

function userId() {
  let id = $('user_id').value.trim();
  if (!id) {
    id = newUserId();
    $('user_id').value = id;
  }
  if (id !== localStorage.getItem('bidscan_user_id')) {
    localStorage.setItem('bidscan_user_id', id);
  }
  return id;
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

function analysisForm() {
  const form = new FormData();
  form.append('user_id', userId());
  Object.entries(params()).forEach(([k, v]) => form.append(k, v));
  return form;
}

/* ---------- file upload ---------- */
function fileExt(filename) {
  const name = String(filename || '');
  const dot = name.lastIndexOf('.');
  return dot >= 0 ? name.slice(dot).toLowerCase() : '';
}

function unsupportedFormatMessage(filename) {
  const ext = fileExt(filename) || 'without extension';
  return `Unsupported file format (${ext}) for "${filename}". Supported formats: .xlsx, .csv, .png, .jpg, .jpeg, .webp.`;
}

function bindZone(key) {
  const input = $('file' + key);
  const zone = $('zone' + key);
  const nameEl = $('name' + key);
  input.addEventListener('change', () => {
    const file = input.files[0];
    if (!file) return;
    const ext = fileExt(file.name);
    if (!ALLOWED_EXTENSIONS.includes(ext)) {
      const msg = unsupportedFormatMessage(file.name);
      state.rejectedFiles[key] = msg;
      input.value = '';
      zone.classList.remove('loaded');
      zone.classList.add('invalid');
      nameEl.textContent = 'unsupported format';
      nameEl.title = file.name;
      showError(msg);
      return;
    }
    state.rejectedFiles[key] = null;
    zone.classList.remove('invalid');
    zone.classList.add('loaded');
    nameEl.textContent = file.name;
    nameEl.title = file.name;
    if (!state.rejectedFiles.A && !state.rejectedFiles.B) {
      $('errorBox').hidden = true;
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

/* ---------- AI status ---------- */
fetch('/api/status').then(r => r.json()).then(s => {
  const pill = $('aiStatus');
  if (s.available) {
    pill.textContent = '● AI checker connected';
    pill.title = s.message || '';
    pill.className = 'pill pill-ok';
  } else {
    pill.textContent = '● Local arithmetic check only';
    pill.title = s.message || '';
    pill.className = 'pill pill-muted';
  }
}).catch(() => {});

/* ---------- requests ---------- */
function setLoading(on) {
  state.loading = on;
  ['btnAnalyze', 'btnDemo', 'btnHistory'].forEach(id => { $(id).disabled = on; });
  $('btnAnalyze').textContent = on ? 'Checking…' : 'Check estimate →';
  if (on) $('errorBox').hidden = true;
}

function showError(msg) {
  $('errorBox').textContent = msg;
  $('errorBox').hidden = false;
}

async function post(url, form) {
  const r = await fetch(url, { method: 'POST', body: form });
  let data;
  try { data = await r.json(); } catch (_) { throw new Error('The server returned an invalid response.'); }
  if (!r.ok) throw new Error(data.error || 'Server error');
  return data;
}

async function getJSON(url) {
  const r = await fetch(url);
  let data;
  try { data = await r.json(); } catch (_) { throw new Error('The server returned an invalid response.'); }
  if (!r.ok) throw new Error(data.error || 'Server error');
  return data;
}

/* ---------- run a check ---------- */
$('btnAnalyze').addEventListener('click', async () => {
  const rejected = state.rejectedFiles.A || state.rejectedFiles.B;
  if (rejected) { showError(rejected); return; }
  const fa = $('fileA').files[0];
  const fb = $('fileB').files[0];
  if (!fa && !fb) { showError('Upload at least one estimate.'); return; }
  const form = analysisForm();
  if (fa) form.append('estimate_a', fa);
  if (fb) form.append('estimate_b', fb);
  setLoading(true);
  try {
    const report = await post('/api/analyze', form);
    render(report);
  } catch (e) { showError(e.message); }
  finally { setLoading(false); }
});

$('btnDemo').addEventListener('click', async () => {
  // Dimensions stay empty on purpose: the demo estimates contain them.
  state.rejectedFiles = { A: null, B: null };
  $('zoneA').classList.remove('invalid');
  $('zoneB').classList.remove('invalid');
  const form = analysisForm();
  setLoading(true);
  try {
    const report = await post('/api/demo', form);
    $('nameA').textContent = 'estimate_a.csv (demo)';
    $('nameB').textContent = 'estimate_b.csv (demo)';
    $('zoneA').classList.add('loaded');
    $('zoneB').classList.add('loaded');
    render(report);
  } catch (e) { showError(e.message); }
  finally { setLoading(false); }
});

/* ---------- report rendering ---------- */
function render(report, entry = null) {
  state.report = report;
  state.entry = entry;
  state.activeFlag = null;
  state.activeEst = 'A';
  $('emptyState').hidden = true;
  $('report').hidden = false;

  const s = report.summary;
  const stopped = Boolean(s.comparison_stopped || report.comparison?.status === 'not_comparable');
  const stopReason = s.comparison_reason || report.comparison?.reason ||
    'These estimates are incorrectly prepared or not suitable for comparison. Comparison was stopped.';
  $('reportSubtitle').textContent = stopped ? stopReason : (s.has_comparison
    ? 'Both estimates were compared, even if their tables were built differently. Calculation errors and plain differences are shown separately, so nobody is accused without reason.'
    : 'One estimate was checked. Upload a second one to see what changed.');

  let reasonCode = s.comparison_reason_code || report.comparison?.reason_code || '';
  if (!reasonCode && stopped && /incorrectly prepared|not suitable/i.test(stopReason)) {
    reasonCode = 'unrelated_tables';
  }
  const stopBox = $('comparisonStop');
  if (!stopped) {
    stopBox.hidden = true;
    stopBox.innerHTML = '';
  } else {
    const heading = reasonCode === 'currency_mismatch'
      ? 'The two tables use different currencies.'
      : 'These are two completely different tables.';
    const detail = reasonCode === 'currency_mismatch'
      ? stopReason
      : `No common work was found, so no price comparison was made. ${stopReason}`;
    stopBox.innerHTML = `<h3>${esc(heading)}</h3><p>${esc(detail)}</p>`;
    stopBox.hidden = false;
  }

  const identical = Boolean(!stopped && (s.files_identical || report.comparison?.identical));
  const okBox = $('identicalBanner');
  if (!identical) {
    okBox.hidden = true;
    okBox.innerHTML = '';
  } else {
    const hasErrors = (s.counts?.red || 0) > 0;
    const heading = hasErrors
      ? 'Both files are identical — no discrepancies between them.'
      : 'Both files passed the check — no discrepancies found.';
    const detail = hasErrors
      ? 'Both estimates match in every work item, quantity, unit price, and total (0 differences). Note: calculation errors were found inside the estimate itself — see details below.'
      : 'Both estimates are completely identical: all work items, quantities, unit prices, and totals match with zero discrepancies.';
    okBox.innerHTML = `<h3>${esc(heading)}</h3><p>${esc(detail)}</p>`;
    okBox.hidden = false;
  }

  const quality = s.counts.data_quality
    ? `<div class="card yellow"><div class="value">${s.counts.data_quality}</div><div class="label">incomplete line(s) found in the source</div></div>` : '';
  const legacyAmountKey = Object.keys(s).find(k => k.startsWith('pro') && k.endsWith('overpay'));
  const totalFlag = (state.report.flags || []).find(f => f.code === 'total_diff');
  const totalDelta = s.total_difference ?? (totalFlag ? totalFlag.amount : 0);
  $('summary').innerHTML = `
    <div class="card red"><div class="value">${money(s.calculation_errors ?? (legacyAmountKey ? s[legacyAmountKey] : 0), s.currency)}</div><div class="label">calculation errors — ask for a correction</div></div>
    ${stopped
      ? `<div class="card blue"><div class="value">—</div><div class="label">${esc(stopReason)}</div></div>`
      : `<div class="card blue"><div class="value">${money(totalDelta, s.currency)}</div><div class="label">difference between estimate totals (${esc(s.currency || 'RUB')}) — ask for the reason</div></div>`}
    <div class="card"><div class="value">${s.counts.red + s.counts.fact + s.counts.yellow}</div><div class="label">found: ${s.counts.red} errors · ${s.counts.fact} differences · ${s.counts.yellow} questions</div></div>
    ${quality}
    ${s.hidden ? `<div class="card"><div class="value">+${s.hidden}</div><div class="label">more findings (only the most important are shown)</div></div>` : ''}`;

  const notices = [...(report.warnings || [])];
  if (report.ai && !report.ai.available) {
    notices.push('AI is unavailable right now, so the figures were checked locally with formulas.');
  }
  $('warnings').innerHTML = notices.map(w => `<div class="warn">⚠ ${esc(w)}</div>`).join('');

  renderTableIssues(report.table_issues || []);
  renderRecovered(report.parameters || {});

  if (entry) {
    $('historyBanner').innerHTML = `Viewing saved report <b>#${esc(entry.id)}</b> from ${esc(entry.created_at)} under User ID <b>${esc(entry.user_id)}</b>. All source data is shown in the context panel below.`;
    $('historyBanner').hidden = false;
  } else if (report.history) {
    $('historyBanner').innerHTML = `This report was saved to history as <b>#${esc(report.history.id)}</b> under User ID <b>${esc(userId())}</b>.`;
    $('historyBanner').hidden = false;
  } else {
    $('historyBanner').hidden = true;
  }

  const groups = { red: [], fact: [], yellow: [] };
  report.flags.forEach(f => (groups[f.category] || []).push(f));
  $('redCount').textContent = `(${groups.red.length})`;
  $('factCount').textContent = `(${groups.fact.length})`;
  $('yellowCount').textContent = `(${groups.yellow.length})`;

  for (const [key, el] of [['red','redFlags'], ['fact','factFlags'], ['yellow','yellowFlags']]) {
    $(el).innerHTML = groups[key].map(f => flagHtml(f)).join('') || '<div class="hint">Nothing here — that is good.</div>';
  }
  document.querySelectorAll('.flag').forEach(node => {
    node.addEventListener('click', () => selectFlag(node.dataset.id));
  });

  mergeStoredRows(entry);
  renderTabs();
  renderTable();
  renderFullTables();
  if (report.flags.length) selectFlag(report.flags[0].id);
  else $('detail').innerHTML = '<div class="detail-empty">Nothing to flag: no arithmetic discrepancy was found in the data read from these estimates.</div>';

  if (entry) renderContext(entry);
  else { $('contextPanel').hidden = true; $('contextPanel').innerHTML = ''; }

  $('report').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function renderTableIssues(issues) {
  const box = $('tableIssues');
  if (!issues.length) { box.hidden = true; box.innerHTML = ''; return; }
  box.innerHTML = `<h3 class="split-title">Table deficiencies (${issues.length})</h3>` +
    issues.map(i => `<div class="issue">
      <b>${esc(i.estimate)} · line ${esc(i.line)}</b> — ${esc(i.title)}
      <div class="micro">${esc(i.calc)}</div>
      <div class="micro">Ask: ${esc(i.question)}</div>
    </div>`).join('');
  box.hidden = false;
}

function renderRecovered(parameters) {
  const recovered = Object.entries(parameters).filter(([key, value]) =>
    key !== 'geometry' && value && value.value !== null && value.value !== undefined &&
    value.source && value.source !== 'entered by user' && value.source !== 'not supplied'
  );
  const box = $('recoveryInfo');
  if (!recovered.length) { box.hidden = true; box.innerHTML = ''; return; }
  box.innerHTML = '<b>Taken from the estimates:</b> ' + recovered.map(([key, value]) =>
    `${esc(key)} = ${esc(value.value)} (${esc(value.source)})`
  ).join(' · ');
  box.hidden = false;
}

function flagHtml(f) {
  const amt = f.amount ? `<div class="flag-amount">${money(f.amount, state.report.summary?.currency)}</div>` : '';
  return `<div class="flag ${f.category}" data-id="${f.id}">
    <div class="flag-top"><div class="flag-title">${esc(f.title)}</div>${amt}</div>
    <div class="flag-meta">${esc(f.estimate)} · line ${esc(f.line)}</div>
  </div>`;
}

function renderTabs() {
  const keys = Object.keys(state.report.estimates || {});
  if (!keys.includes(state.activeEst)) state.activeEst = keys[0] || 'A';
  $('tabs').innerHTML = keys.map(k =>
    `<button class="tab ${k === state.activeEst ? 'active' : ''}" data-est="${esc(k)}">Estimate ${esc(k)}</button>`
  ).join('');
  document.querySelectorAll('.tab').forEach(b => b.addEventListener('click', () => {
    state.activeEst = b.dataset.est;
    renderTabs(); renderTable();
  }));
}

function renderTable() {
  const est = state.report.estimates && state.report.estimates[state.activeEst];
  const cur = est?.currency || state.report.summary?.currency || 'RUB';
  const thead = document.querySelector('#itemsTable thead');
  const tbody = document.querySelector('#itemsTable tbody');
  if (!est) { thead.innerHTML = ''; tbody.innerHTML = ''; return; }
  thead.innerHTML = `<tr><th>No.</th><th>Work item (recognised line)</th><th class="num">Qty</th><th class="num">Price (${esc(cur)})</th><th class="num">Amount (${esc(cur)})</th></tr>`;
  tbody.innerHTML = est.items.map(it => `<tr data-line="${esc(it.line)}" title="${esc(it.raw)}">
    <td>${esc(it.line)}</td><td>${esc(it.display_name || it.name)}</td>
    <td class="num ${it.qty === null ? 'missing-value' : ''}">${it.qty === null ? '—' : esc(it.qty)}${it.qty === null ? '' : ' ' + esc(it.unit || '')}</td>
    <td class="num ${it.unit_price === null ? 'missing-value' : ''}">${it.unit_price === null ? 'MISSING' : money(it.unit_price, cur)}</td>
    <td class="num ${it.amount === null ? 'missing-value' : ''}">${it.amount === null ? 'MISSING' : money(it.amount, cur)}</td>
  </tr>`).join('');
  tbody.querySelectorAll('tr').forEach(tr => tr.addEventListener('click', () => {
    const line = tr.dataset.line;
    const found = state.report.flags.find(f => String(f.line).split(',').map(x => x.trim()).includes(line) &&
      (f.estimate === state.activeEst || f.estimate === 'A vs B'));
    if (found) selectFlag(found.id);
  }));
  highlight();
}

function mergeStoredRows(entry) {
  if (!entry || !state.report || !state.report.estimates) return;
  Object.entries(entry.estimates || {}).forEach(([label, stored]) => {
    const target = state.report.estimates[label];
    if (!target || !stored) return;
    if (!Array.isArray(target.rows) || !target.rows.length) {
      target.raw_rows = stored.raw_rows || target.raw_rows || [];
      target.rows = stored.rows || rowsForEst(stored);
    }
  });
}

function rowsForEst(est) {
  const items = Array.isArray(est.items) ? est.items : [];
  const byLine = new Map();
  items.forEach(it => {
    const key = String(it.line);
    if (it.line !== null && it.line !== undefined && !byLine.has(key)) byLine.set(key, it);
  });

  let source;
  if (Array.isArray(est.rows) && est.rows.length) {
    source = est.rows;
  } else if (Array.isArray(est.raw_rows) && est.raw_rows.length) {
    source = est.raw_rows.map(r => ({ line: r.line, cells: r.cells || [], kind: 'context' }));
  } else {
    source = items.map(it => ({
      line: it.line,
      cells: String(it.raw || '').split('|').map(c => c.trim()),
      kind: 'work',
    }));
  }
  return source.map(r => {
    const recognised = r.parsed || byLine.get(String(r.line)) || null;
    return {
      line: r.line,
      cells: Array.isArray(r.cells) ? r.cells : [],
      kind: recognised ? 'work' : (r.kind || 'context'),
      parsed: recognised,
    };
  });
}

function displayValue(value, suffix = '') {
  if (value === null || value === undefined || value === '') return '—';
  return esc(value) + (suffix ? ' ' + esc(suffix) : '');
}

function fullTableHtml(label, est) {
  const rows = rowsForEst(est);
  const cur = est?.currency || state.report.summary?.currency || 'RUB';
  const body = rows.map(r => {
    const p = r.parsed;
    const cells = r.cells.map(c => c === '' ? '<span class="blank-cell">·</span>' : esc(c))
      .join('<span class="cell-sep"> | </span>');
    return `<tr class="${r.kind === 'work' ? 'row-work' : 'row-context'}">
      <td class="num">${esc(r.line ?? '—')}</td>
      <td class="orig-cells">${cells || '<span class="blank-cell">—</span>'}</td>
      <td>${p ? esc(p.display_name || p.name || '—') : '<span class="row-note">not a work line</span>'}</td>
      <td class="num">${p ? displayValue(p.qty, p.unit || '') : '—'}</td>
      <td class="num">${p && p.unit_price !== null && p.unit_price !== undefined ? money(p.unit_price, cur) : '—'}</td>
      <td class="num">${p && p.amount !== null && p.amount !== undefined ? money(p.amount, cur) : '—'}</td>
    </tr>`;
  }).join('');
  return `<div class="full-est">
    <h4>Estimate ${esc(label)} · ${rows.length} source row(s)</h4>
    <div class="table-wrap full-table-wrap"><table class="full-table">
      <thead><tr><th>Line</th><th>Original row, every cell</th><th>Recognised work</th><th class="num">Qty</th><th class="num">Unit price (${esc(cur)})</th><th class="num">Amount (${esc(cur)})</th></tr></thead>
      <tbody>${body}</tbody>
    </table></div>
  </div>`;
}

function renderFullTables() {
  const box = $('fullTables');
  const estimates = state.report.estimates || {};
  const keys = Object.keys(estimates).filter(k => estimates[k]);
  if (!keys.length) {
    box.innerHTML = '<div class="hint">No table data was returned for this check.</div>';
    return;
  }
  box.innerHTML = keys.map(k => fullTableHtml(k, estimates[k])).join('');
}

function selectFlag(id) {
  const f = state.report.flags.find(x => x.id === id);
  if (!f) return;
  state.activeFlag = f;
  if (f.estimate !== 'A vs B' && state.report.estimates[f.estimate]) {
    state.activeEst = f.estimate;
    renderTabs(); renderTable();
  }
  document.querySelectorAll('.flag').forEach(n => n.classList.toggle('active', n.dataset.id === id));
  highlight();
  const label = {
    red: 'CALCULATION ERROR',
    fact: 'ESTIMATE DIFFERENCE — ASK FOR THE REASON',
    yellow: 'NEEDS CLARIFICATION',
  }[f.category];
  $('detail').innerHTML = `<div class="detail">
    <span class="badge ${f.category}">${label}</span>
    <h3>${esc(f.title)}</h3>
    <div class="calc">${esc(f.calc)}</div>
    ${f.math ? `<div class="math-note"><b>Math:</b> ${esc(f.math)}</div>` : ''}
    ${f.raw ? `<div class="raw-line">Source line: ${esc(f.raw)}</div>` : ''}
    ${f.amount ? `<div class="conf-row">Amount: <b>${money(f.amount, state.report.summary?.currency)}</b>${f.category === 'red' ? ' — you can ask for a correction' : ' — a question, not an error claim'}</div>` : ''}
    <h4>What to ask</h4>
    <div class="message">${esc(f.question)}</div>
    <h4>Message draft for the contractor</h4>
    <div class="draft-note">This is only a draft for writing your message. Review it and adapt it before sending.</div>
    <div class="message" id="msgText">${esc(f.message)}</div>
    <button class="copy" id="btnCopy">Copy draft</button>
  </div>`;
  $('btnCopy').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(f.message);
      $('btnCopy').textContent = 'Copied ✓';
    } catch (_) { $('btnCopy').textContent = 'Please select the text manually'; }
  });
}

function highlight() {
  const lines = String(state.activeFlag?.line || '').split(',').map(x => x.trim());
  document.querySelectorAll('#itemsTable tr').forEach(tr => {
    tr.classList.toggle('row-active', lines.includes(tr.dataset.line));
  });
}

/* ---------- history ---------- */
$('btnCopyId').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(userId());
    $('btnCopyId').textContent = 'Copied ✓';
    setTimeout(() => { $('btnCopyId').textContent = 'Copy'; }, 1500);
  } catch (_) { $('btnCopyId').textContent = 'Select manually'; }
});

$('user_id').addEventListener('change', () => {
  userId();
  $('historyList').hidden = true;
});

$('btnHistory').addEventListener('click', async () => {
  setLoading(true);
  try {
    const data = await getJSON('/api/history?user_id=' + encodeURIComponent(userId()));
    state.entries = data.entries;
    renderHistoryList();
  } catch (e) { showError(e.message); }
  finally { setLoading(false); }
});

function renderHistoryList() {
  const list = $('historyList');
  if (!state.entries.length) {
    list.innerHTML = '<div class="hint">No saved reports for this User ID yet.</div>';
    list.hidden = false;
    return;
  }
  list.innerHTML = state.entries.map(e => {
    const files = Object.values(e.files || {}).join(' vs ') || 'one file';
    const counts = e.counts || {};
    return `<div class="history-item">
      <div><b>#${esc(e.id)} · ${esc(e.title)}</b><br>
        <small>${esc(e.created_at)} · ${esc(files)} · ${esc(counts.red ?? 0)} errors / ${esc(counts.fact ?? 0)} differences / ${esc(counts.yellow ?? 0)} questions</small></div>
      <div class="history-actions">
        <button class="btn btn-tiny" data-open="${e.id}">Open</button>
        <button class="btn btn-tiny btn-danger" data-delete="${e.id}">Delete</button>
      </div>
    </div>`;
  }).join('');
  list.hidden = false;
  list.querySelectorAll('[data-open]').forEach(b => b.addEventListener('click', () => openHistory(Number(b.dataset.open))));
  list.querySelectorAll('[data-delete]').forEach(b => b.addEventListener('click', () => deleteHistory(Number(b.dataset.delete))));
}

async function openHistory(id) {
  setLoading(true);
  try {
    const entry = await getJSON('/api/history/' + id + '?user_id=' + encodeURIComponent(userId()));
    render(entry.report, entry);
  } catch (e) { showError(e.message); }
  finally { setLoading(false); }
}

async function deleteHistory(id) {
  if (!confirm('Delete saved report #' + id + '?')) return;
  try {
    await fetch('/api/history/' + id + '?user_id=' + encodeURIComponent(userId()), { method: 'DELETE' });
    state.entries = state.entries.filter(e => e.id !== id);
    renderHistoryList();
  } catch (_) { showError('Could not delete the report.'); }
}

function renderContext(entry) {
  const panel = $('contextPanel');
  const params = Object.entries(entry.parameters || {}).filter(([k]) => k !== 'geometry');
  const paramRows = params.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v.value ?? '—')}</td><td>${esc(v.source || '—')}</td><td>${esc(v.evidence || '')}</td></tr>`).join('');

  const fileRows = (entry.stored_files || []).map(f =>
    `<li>${esc(f.label)}: <a href="/api/history/${entry.id}/file/${esc(f.label)}?user_id=${encodeURIComponent(userId())}">${esc(f.filename)}</a> (${f.size} bytes)</li>`
  ).join('') || '<li>No original files stored</li>';

  const parsedHtml = Object.entries(entry.estimates || {}).map(([label, est]) => {
    if (!est) return '';
    const info = Object.entries(est.object_info || {}).map(([k, v]) => `${k}: ${v.value}`).join(' · ') || 'none';
    return `<details class="context-details">
      <summary>Estimate ${esc(label)} — full source rows and recognised values</summary>
      <p class="micro">Source: ${esc(est.source)} · layout notes: ${esc((est.layout_notes || []).join('; ') || 'none')} · object data from file: ${esc(info)}</p>
      ${fullTableHtml(label, est)}
    </details>`;
  }).join('');

  panel.innerHTML = `<h3 class="split-title">Saved analysis context</h3>
    <p class="micro">Everything below was stored when this check was saved, including the original values entered by the user.</p>
    <details class="context-details" open><summary>Object parameters and their sources</summary>
      <div class="table-wrap"><table><thead><tr><th>Parameter</th><th>Value</th><th>Source</th><th>Evidence</th></tr></thead><tbody>${paramRows}</tbody></table></div>
      <pre>${esc(JSON.stringify(entry.parameters?.geometry || {}, null, 2))}</pre>
    </details>
    <details class="context-details"><summary>Uploaded files (download originals)</summary><ul>${fileRows}</ul></details>
    ${parsedHtml}
    <details class="context-details"><summary>Form values at the time of the check</summary><pre>${esc(JSON.stringify(entry.form_params || {}, null, 2))}</pre></details>
    <button class="btn btn-ghost" id="btnDownloadJson" type="button">Download full report JSON</button>`;
  panel.hidden = false;
  $('btnDownloadJson').addEventListener('click', () => {
    const blob = new Blob([JSON.stringify(entry, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'bidscan-report-' + entry.id + '.json';
    a.click();
    URL.revokeObjectURL(url);
  });
}

initUser();

const $ = (id) => document.getElementById(id);
const esc = (t) => String(t ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const fmt = (n) => (n == null ? '—' : Number(n).toLocaleString('ru-RU'));
const r2 = (n) => (n == null ? '—' : Number(n).toFixed(2));
// откуда цифра: BE/NL — свой рейтинг чайлда; страница страны — рейтинг всего листинга; отзывы — по письменным отзывам
function src(p) {
  const v = String(p.source || '').toUpperCase();
  if (v === 'BE' || v === 'NL') return ['exact', v, 'Свой рейтинг чайлда с витрины ' + v];
  if (v === 'REVIEWS-ONLY') return ['', 'отзывы', 'Посчитано по письменным отзывам — приблизительно'];
  if (!v || v === 'NONE') return ['', '—', 'Нет данных'];
  return ['page', 'стр. ' + v, 'Рейтинг со страницы ' + v + ' — на ней он общий на всё семейство'];
}
const DOM = { US: 'com', CA: 'ca', UK: 'co.uk', DE: 'de', FR: 'fr', IT: 'it', ES: 'es', BE: 'com.be', NL: 'nl' };
const dom = (m) => 'https://www.amazon.' + (DOM[m] || 'com');
let market = '';

async function api(url) {
  const r = await fetch(url, { headers: { Accept: 'application/json' } });
  if (r.status === 401) { location.reload(); throw new Error('вход'); }
  if (!r.ok) throw new Error('сервер ' + r.status);
  return r.json();
}

function skeleton() {
  $('tiles').innerHTML = Array.from({ length: 6 }, () => '<div class="tile"><div class="l skeleton">загрузка</div><div class="v skeleton">0000</div><div class="s skeleton">загрузка</div></div>').join('');
  $('rows').innerHTML = Array.from({ length: 6 }, () => '<tr><td colspan="8"><span class="skeleton">загрузка строки</span></td></tr>').join('');
}

function tile(cls, label, value, sub) {
  return `<div class="tile ${cls}"><div class="l">${esc(label)}</div><div class="v">${value}</div><div class="s">${sub}</div></div>`;
}

function render(d) {
  const t = d.tiles;
  const run = d.run;
  $('run').textContent = run
    ? `Сбор ${new Date(run.started_at).toLocaleString('ru-RU', { timeZone: 'Europe/Kyiv', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })} (Киев) · с рейтингом ${fmt(run.ok)} из ${fmt(run.asins)}`
    : 'Сборов пока нет';
  const all = t.markets.reduce((a, m) => a + m.n, 0);
  $('markets').innerHTML = [`<button class="chip ${market ? '' : 'on'}" data-m="">Все<small>${fmt(all)}</small></button>`]
    .concat(t.markets.map((m) => `<button class="chip ${market === m.m ? 'on' : ''}" data-m="${esc(m.m)}">${esc(m.m)}<small>${fmt(m.n)}</small></button>`)).join('');
  const pct = (n) => (t.total ? Math.round((n / t.total) * 100) + '% портфеля' : '');
  $('tiles').innerHTML = [
    tile('', 'Позиций', fmt(t.total), `без рейтинга ${fmt(t.na)}`),
    tile('', 'Средний рейтинг', r2(t.avg_rating), `с весом по оценкам ${r2(t.wavg)}`),
    tile('ok', 'ОК · 4.5 и выше', fmt(t.ok), pct(t.ok)),
    tile('warn', 'Внимание · 4.3–4.4', fmt(t.warn), pct(t.warn)),
    tile('risk', 'Риск · 4.2 и ниже', fmt(t.risk), pct(t.risk)),
    tile('', 'Оценок всего', fmt(t.reviews), `${t.reviews_delta >= 0 ? '+' : ''}${fmt(t.reviews_delta)} с прошлого сбора`),
  ].join('');
  $('rows').innerHTML = d.problems.length ? d.problems.map((p) => {
    const dc = p.d7 == null ? 'flat' : p.d7 < 0 ? 'down' : p.d7 > 0 ? 'up' : 'flat';
    const d7 = p.d7 == null ? '—' : (p.d7 > 0 ? '+' : '') + p.d7.toFixed(2);
    const img = p.img ? `<img class="pic" src="${esc(p.img)}" alt="" loading="lazy">` : '<span class="pic"></span>';
    return `<tr>
      <td><div class="who">${img}<div><a href="${dom(p.market)}/dp/${esc(p.asin)}" target="_blank" rel="noopener" class="mono">${esc(p.asin)}</a></div></div></td>
      <td>${esc(p.market)}</td><td class="mono">${esc(p.parent || '—')}</td>
      <td class="num"><span class="pill ${p.status}">${r2(p.rating)}</span></td>
      <td class="num ${dc}">${d7}</td><td class="num">${r2(p.forecast)}</td><td class="num">${fmt(p.reviews)}</td>
      <td>${(([c, t, h]) => `<span class="src ${c}" title="${esc(h)}">${esc(t)}</span>`)(src(p))}</td></tr>`;
  }).join('') : '<tr><td colspan="8" class="empty">Проблемных чайлдов нет</td></tr>';
}

async function loadOverview() {
  skeleton();
  try { render(await api('/api/overview' + (market ? '?market=' + encodeURIComponent(market) : ''))); }
  catch (e) { $('rows').innerHTML = `<tr><td colspan="8" class="empty">Не удалось загрузить: ${esc(e.message)}</td></tr>`; $('tiles').innerHTML = ''; }
}

$('markets').addEventListener('click', (e) => {
  const b = e.target.closest('button[data-m]');
  if (!b) return;
  market = b.dataset.m;
  loadOverview();
});
api('/api/me').then((m) => { $('me').textContent = `${m.email} · v${m.version}`; }).catch(() => {});

// ---------- Чайлды / Паренты ----------
const L = { kind: null, rows: [], q: '', market: '', st: '', sort: 'd7', dir: 1, page: 0, size: 50 };
const ST = [['', 'Все', ''], ['risk', 'Риск', 'var(--bad)'], ['warn', 'Внимание', 'var(--warn)'], ['ok', 'ОК', 'var(--ok)'], ['na', 'Нет данных', '#8A929C']];
const ago = (t) => (t ? new Date(t).toLocaleString('ru-RU', { timeZone: 'Europe/Kyiv', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—');
const signed = (v) => (v == null ? '—' : (v > 0 ? '+' : '') + v.toFixed(2));
const dcls = (v) => (v == null || v === 0 ? 'flat' : v < 0 ? 'down' : 'up');

function filtered() {
  const q = L.q.trim().toUpperCase();
  return L.rows.filter((r) => (!L.market || r.market === L.market) && (!L.st || r.status === L.st)
    && (!q || r.asin.includes(q) || String(r.parent || '').includes(q)));
}
function sorted(list) {
  const k = L.sort, dir = L.dir;
  return list.slice().sort((a, b) => {
    const x = a[k], y = b[k];
    if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1;
    return (typeof x === 'string' ? x.localeCompare(y) : x - y) * dir;
  });
}
function renderList() {
  const base = L.rows.filter((r) => !L.st || r.status === L.st);
  const byM = {}; for (const r of base) byM[r.market] = (byM[r.market] || 0) + 1;
  $('l-markets').innerHTML = [`<button class="chip ${L.market ? '' : 'on'}" data-m="">Все<small>${fmt(base.length)}</small></button>`]
    .concat(Object.entries(byM).sort((a, b) => b[1] - a[1]).map(([m, n]) => `<button class="chip ${L.market === m ? 'on' : ''}" data-m="${esc(m)}">${esc(m)}<small>${fmt(n)}</small></button>`)).join('');
  const inM = L.rows.filter((r) => !L.market || r.market === L.market);
  $('l-status').innerHTML = ST.map(([k, n, c]) => `<button class="chip ${L.st === k ? 'on' : ''}" data-s="${k}">${c ? `<i style="background:${c}"></i>` : ''}${n}<small>${fmt(k ? inM.filter((r) => r.status === k).length : inM.length)}</small></button>`).join('');
  const list = sorted(filtered());
  const pages = Math.max(1, Math.ceil(list.length / L.size));
  if (L.page >= pages) L.page = pages - 1;
  const part = list.slice(L.page * L.size, (L.page + 1) * L.size);
  $('l-count').textContent = `${fmt(list.length)} из ${fmt(L.rows.length)}`;
  document.querySelectorAll('#view-list th[data-k]').forEach((th) => { th.classList.toggle('asc', th.dataset.k === L.sort && L.dir > 0); th.classList.toggle('desc', th.dataset.k === L.sort && L.dir < 0); });
  $('l-rows').innerHTML = part.length ? part.map((p) => {
    const [sc, st, sh] = src(p);
    const img = p.img ? `<img class="pic" src="${esc(p.img)}" alt="" loading="lazy">` : '<span class="pic"></span>';
    return `<tr>
      <td><div class="who">${img}<div><a href="${dom(p.market)}/dp/${esc(p.asin)}" target="_blank" rel="noopener" class="mono">${esc(p.asin)}</a>${p.parent ? `<div class="mono">парент ${esc(p.parent)}</div>` : ''}</div></div></td>
      <td>${esc(p.market)}</td>
      <td class="num"><span class="pill ${p.status}">${r2(p.rating)}</span></td>
      <td class="num ${dcls(p.d7)}">${signed(p.d7)}</td><td class="num ${dcls(p.d30)}">${signed(p.d30)}</td>
      <td class="num">${p.new7 == null ? '—' : fmt(p.new7)}</td>
      <td class="num ${p.bad >= 10 ? 'down' : ''}">${p.bad == null ? '—' : p.bad + '%'}</td>
      <td class="num">${p.margin == null ? '—' : fmt(p.margin)}</td>
      <td class="num">${r2(p.forecast)}</td><td class="num">${fmt(p.reviews)}</td>
      <td><span class="src ${sc}" title="${esc(sh)}">${esc(st)}</span></td>
      <td class="sub">${ago(p.updated)}</td></tr>`;
  }).join('') : '<tr><td colspan="12" class="empty">Ничего не найдено</td></tr>';
  let pg = '';
  if (pages > 1) {
    const btn = (i) => `<button data-p="${i}" class="${i === L.page ? 'on' : ''}">${i + 1}</button>`;
    const idx = [...new Set([0, L.page - 1, L.page, L.page + 1, pages - 1])].filter((i) => i >= 0 && i < pages).sort((a, b) => a - b);
    let prev = -1; for (const i of idx) { if (i - prev > 1) pg += '<span>…</span>'; pg += btn(i); prev = i; }
  }
  $('l-pager').innerHTML = `<span>${fmt(L.page * L.size + (part.length ? 1 : 0))}–${fmt(L.page * L.size + part.length)} из ${fmt(list.length)}</span><span class="sp"></span>${pg}`;
}
async function loadList(kind) {
  if (L.kind !== kind) Object.assign(L, { kind, rows: [], page: 0 });
  $('l-title').textContent = kind === 'parent' ? 'Паренты' : 'Чайлды';
  $('l-rows').innerHTML = '<tr><td colspan="12"><span class="skeleton">загрузка</span></td></tr>';
  try { L.rows = (await api('/api/childs?kind=' + kind)).rows; renderList(); }
  catch (e) { $('l-rows').innerHTML = `<tr><td colspan="12" class="empty">Не удалось загрузить: ${esc(e.message)}</td></tr>`; }
}
$('l-markets').addEventListener('click', (e) => { const b = e.target.closest('[data-m]'); if (b) { L.market = b.dataset.m; L.page = 0; renderList(); } });
$('l-status').addEventListener('click', (e) => { const b = e.target.closest('[data-s]'); if (b) { L.st = b.dataset.s; L.page = 0; renderList(); } });
$('l-q').addEventListener('input', (e) => { L.q = e.target.value; L.page = 0; renderList(); });
$('l-size').addEventListener('change', (e) => { L.size = Number(e.target.value); L.page = 0; renderList(); });
$('l-pager').addEventListener('click', (e) => { const b = e.target.closest('[data-p]'); if (b) { L.page = Number(b.dataset.p); renderList(); } });
document.querySelector('#view-list thead').addEventListener('click', (e) => {
  const th = e.target.closest('th[data-k]'); if (!th) return;
  L.dir = L.sort === th.dataset.k ? -L.dir : 1; L.sort = th.dataset.k; renderList();
});
$('l-csv').addEventListener('click', () => {
  const cols = ['asin', 'market', 'parent', 'rating', 'd7', 'd30', 'new7', 'bad', 'margin', 'forecast', 'reviews', 'source', 'updated'];
  const q = (v) => (v == null ? '' : /[",;\n]/.test(String(v)) ? '"' + String(v).replace(/"/g, '""') + '"' : String(v));
  const csv = [cols.join(',')].concat(sorted(filtered()).map((r) => cols.map((c) => q(r[c])).join(','))).join('\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['\ufeff' + csv], { type: 'text/csv' }));
  a.download = `merino-ratings-${L.kind}-${new Date().toISOString().slice(0, 10)}.csv`; a.click();
});

// ---------- маршрут ----------
function route() {
  const view = (location.hash || '#overview').slice(1);
  const v = ['overview', 'childs', 'parents'].includes(view) ? view : 'overview';
  document.querySelectorAll('[data-nav]').forEach((a) => a.classList.toggle('on', a.dataset.nav === v));
  $('view-overview').hidden = v !== 'overview';
  $('view-list').hidden = v === 'overview';
  if (v === 'overview') loadOverview(); else loadList(v === 'parents' ? 'parent' : 'child');
}
window.addEventListener('hashchange', route);
route();

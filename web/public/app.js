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
    return `<tr class="click" data-asin="${esc(p.asin)}">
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
    return `<tr class="click" data-asin="${esc(p.asin)}" title="Открыть карточку">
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

// ---------- Карточка чайлда ----------
function chart(h, forecast) {
  const pts = h.filter((x) => x.rating != null);
  if (pts.length < 2) return '<div class="empty">История ещё короткая — график появится после нескольких сборов</div>';
  const W = 640, H = 220, L0 = 40, R0 = 630, T0 = 16, B0 = 180;
  const vals = pts.map((p) => p.rating).concat(forecast != null ? [forecast] : []);
  let lo = Math.min(...vals, 4.2) - 0.05, hi = Math.max(...vals, 4.6) + 0.05;
  const n = pts.length + (forecast != null ? 3 : 0);
  const x = (i) => L0 + (i * (R0 - L0)) / Math.max(1, n - 1);
  const y = (v) => T0 + ((hi - v) / (hi - lo)) * (B0 - T0);
  const line = pts.map((p, i) => `${x(i).toFixed(1)},${y(p.rating).toFixed(1)}`).join(' ');
  const grid = [4.5, 4.3, 4.0].filter((v) => v > lo && v < hi).map((v) => `<line x1="${L0}" x2="${R0}" y1="${y(v)}" y2="${y(v)}" stroke="${v === 4.5 ? '#CDE8D5' : v === 4.3 ? '#F5DDBF' : '#F2CACA'}" stroke-dasharray="4 4"/><text x="4" y="${y(v) + 4}" font-size="11" fill="#5C6570">${v.toFixed(1)}</text>`).join('');
  const last = pts.length - 1;
  const fc = forecast != null ? `<polyline points="${x(last)},${y(pts[last].rating)} ${x(n - 1)},${y(forecast)}" fill="none" stroke="#233A7A" stroke-width="2" stroke-dasharray="5 4"/><circle cx="${x(n - 1)}" cy="${y(forecast)}" r="3.5" fill="#233A7A"/>` : '';
  const lbl = (i) => `<text x="${x(i)}" y="${B0 + 22}" font-size="11" fill="#5C6570" text-anchor="middle">${pts[i].d.slice(8, 10)}.${pts[i].d.slice(5, 7)}</text>`;
  const ticks = [...new Set([0, Math.floor(last / 2), last])].map(lbl).join('');
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Рейтинг по дням">${grid}<polyline points="${line}" fill="none" stroke="#172552" stroke-width="2.2" stroke-linejoin="round"/>${fc}<circle cx="${x(last)}" cy="${y(pts[last].rating)}" r="4" fill="#172552" stroke="#fff" stroke-width="2"/>${ticks}</svg>`;
}
async function loadCard(asin) {
  $('c-title').textContent = asin; $('c-sub').textContent = 'загрузка…'; $('c-tiles').innerHTML = ''; $('c-svg').innerHTML = ''; $('c-hist').innerHTML = ''; $('c-sib').innerHTML = '';
  let c;
  try { c = await api('/api/childs/' + encodeURIComponent(asin)); } catch (e) { $('c-sub').textContent = 'Не удалось загрузить: ' + e.message; return; }
  const [sc, st, sh] = src(c);
  $('c-img').outerHTML = c.img ? `<img class="pic big" id="c-img" src="${esc(c.img)}" alt="">` : '<span class="pic big" id="c-img"></span>';
  $('c-title').textContent = c.asin;
  $('c-sub').innerHTML = [c.market, c.parent ? 'парент ' + esc(c.parent) : '', c.cat ? esc(c.cat) : '', `<span class="src ${sc}" title="${esc(sh)}">${esc(st)}</span>`, `<a href="${dom(c.market)}/dp/${esc(c.asin)}" target="_blank" rel="noopener">Открыть на Amazon ↗</a>`].filter(Boolean).join(' · ');
  const h = c.history.filter((x) => x.rating != null);
  const r7 = h.length > 7 ? h[h.length - 8].rating : null;
  const d7 = c.rating != null && r7 != null ? Math.round((c.rating - r7) * 100) / 100 : null;
  $('c-tiles').innerHTML = [
    tile(c.status === 'na' ? '' : c.status, 'Рейтинг', r2(c.rating), d7 == null ? 'изменение за 7 дней —' : `${signed(d7)} за 7 дней`),
    tile('', 'Оценок', fmt(c.reviews), c.margin != null ? `запас до 4.0: ${fmt(c.margin)} оценок 1★` : ''),
    tile('', 'Прогноз 14 дней', r2(c.forecast), c.days_to_risk != null ? `до риска ~${fmt(c.days_to_risk)} дн` : ''),
    tile('', 'BSR', c.bsr_num ? '#' + fmt(c.bsr_num) : '—', esc(c.bsr || '')),
    tile('', 'Цена', esc(c.price || '—'), [c.list_price ? 'было ' + esc(c.list_price) : '', c.coupon ? 'есть купон' : '', esc(c.deal || '')].filter(Boolean).join(' · ')),
  ].join('');
  $('c-legend').textContent = c.forecast != null ? 'пунктир — прогноз на 14 дней' : '';
  $('c-svg').innerHTML = chart(c.history, c.forecast);
  const hs = c.hist && typeof c.hist === 'object' ? c.hist : null;
  const tot = hs ? [1, 2, 3, 4, 5].reduce((a2, k) => a2 + Number(hs[k] || 0), 0) : 0;
  $('c-hist').innerHTML = tot ? [5, 4, 3, 2, 1].map((k) => { const p = Math.round((Number(hs[k] || 0) / tot) * 100); return `<div class="hrow ${k <= 2 ? 'low' : ''}"><b>${k}★</b><div class="bar"><i style="width:${p}%"></i></div><span>${p}%</span></div>`; }).join('') + (c.bad != null ? `<div class="sub">1–2★: <b>${c.bad}%</b></div>` : '')
    : '<div class="empty">Разбивки по звёздам нет</div>';
  $('c-sib').innerHTML = c.siblings.length ? c.siblings.map((s) => { const [a1, b1, h1] = src(s); return `<tr class="click" data-asin="${esc(s.asin)}"><td class="mono">${esc(s.asin)}</td><td class="num"><span class="pill ${s.status}">${r2(s.rating)}</span></td><td class="num">${fmt(s.reviews)}</td><td><span class="src ${a1}" title="${esc(h1)}">${esc(b1)}</span></td></tr>`; }).join('')
    : '<tr><td colspan="4" class="empty">Других вариантов в отслеживании нет</td></tr>';
}
$('rows').addEventListener('click', (e) => { if (e.target.closest('a')) return; const tr = e.target.closest('tr[data-asin]'); if (tr) location.hash = 'asin/' + tr.dataset.asin; });
$('c-sib').addEventListener('click', (e) => { const tr = e.target.closest('tr[data-asin]'); if (tr) location.hash = 'asin/' + tr.dataset.asin; });
$('l-rows').addEventListener('click', (e) => { if (e.target.closest('a')) return; const tr = e.target.closest('tr[data-asin]'); if (tr) location.hash = 'asin/' + tr.dataset.asin; });

// ---------- маршрут ----------
function route() {
  const view = (location.hash || '#overview').slice(1);
  if (view.startsWith('asin/')) {
    document.querySelectorAll('[data-nav]').forEach((x) => x.classList.toggle('on', x.dataset.nav === (L.kind === 'parent' ? 'parents' : 'childs')));
    $('view-overview').hidden = true; $('view-list').hidden = true; $('view-card').hidden = false;
    $('c-back').href = L.kind === 'parent' ? '#parents' : '#childs';
    window.scrollTo(0, 0); loadCard(view.slice(5)); return;
  }
  const v = ['overview', 'childs', 'parents'].includes(view) ? view : 'overview';
  document.querySelectorAll('[data-nav]').forEach((x) => x.classList.toggle('on', x.dataset.nav === v));
  $('view-overview').hidden = v !== 'overview';
  $('view-list').hidden = v === 'overview';
  $('view-card').hidden = true;
  if (v === 'overview') loadOverview(); else if (L.kind === (v === 'parents' ? 'parent' : 'child') && L.rows.length) renderList(); else loadList(v === 'parents' ? 'parent' : 'child');
}
window.addEventListener('hashchange', route);
route();

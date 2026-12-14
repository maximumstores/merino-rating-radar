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
  $('run').textContent = run && run.catalog
    ? `Все наши чайлды из DataDoe · сбор ${new Date(run.started_at).toLocaleString('ru-RU', { timeZone: 'Europe/Kyiv', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })} (Киев) · с рейтингом ${fmt(run.ok)} из ${fmt(run.asins)}`
    : run
    ? `Сбор ${new Date(run.started_at).toLocaleString('ru-RU', { timeZone: 'Europe/Kyiv', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })} (Киев) · с рейтингом ${fmt(run.ok)} из ${fmt(run.asins)}`
    : 'Сборов пока нет';
  const all = t.markets.reduce((a, m) => a + m.n, 0);
  $('markets').innerHTML = [`<button class="chip ${market ? '' : 'on'}" data-m="">Все<small>${fmt(all)}</small></button>`]
    .concat(t.markets.map((m) => `<button class="chip ${market === m.m ? 'on' : ''}" data-m="${esc(m.m)}">${esc(m.m)}<small>${fmt(m.n)}</small></button>`)).join('');
  const pct = (n) => (t.total ? Math.round((n / t.total) * 100) + '% портфеля' : '');
  $('tiles').innerHTML = [
    tile('', d.catalog ? 'Чайлдов' : 'Позиций', fmt(t.total), `без рейтинга ${fmt(t.na)}`),
    tile('', 'Средний рейтинг', r2(t.avg_rating), `с весом по оценкам ${r2(t.wavg)}`),
    tile('ok', 'ОК · 4.5 и выше', fmt(t.ok), pct(t.ok)),
    tile('warn', 'Внимание · 4.3–4.4', fmt(t.warn), pct(t.warn)),
    tile('risk', 'Риск · 4.2 и ниже', fmt(t.risk), pct(t.risk)),
    tile('', 'Оценок всего', fmt(t.reviews), `${t.reviews_delta >= 0 ? '+' : ''}${fmt(t.reviews_delta)} ${t.delta_days ? `за ${t.delta_days} дней` : 'с прошлого сбора'}`),
  ].join('');
  $('ov-head').innerHTML = d.catalog
    ? '<tr><th>Чайлд</th><th>Страна</th><th>Магазин</th><th>Парент · группа</th><th class="num">Рейтинг</th><th class="num">За 7 дней</th><th class="num" title="Новых оценок за 7 дней">Новых</th><th class="num">Оценок</th></tr>'
    : '<tr><th>Чайлд</th><th>Страна</th><th>Парент</th><th class="num">Рейтинг</th><th class="num">За 7 дней</th><th class="num">Прогноз</th><th class="num">Оценок</th><th>Источник</th></tr>';
  if (d.catalog) {
    $('rows').innerHTML = d.problems.length ? d.problems.map((p) => {
      const dc = p.d7 == null ? 'flat' : p.d7 < 0 ? 'down' : p.d7 > 0 ? 'up' : 'flat';
      const img = p.img ? `<img class="pic" src="${esc(p.img)}" alt="" loading="lazy">` : '<span class="pic"></span>';
      return `<tr class="click" data-rasin="${esc(p.asin)}" data-rmarket="${esc(p.market)}" title="Открыть в «Рейтингах» с историей по дням">
        <td><div class="who">${img}<div><a href="${dom(p.market)}/dp/${esc(p.asin)}" target="_blank" rel="noopener" class="mono">${esc(p.asin)}</a></div></div></td>
        <td>${esc(p.market)}</td><td class="sub">${(p.stores || []).map(esc).join('<br>') || '—'}</td>
        <td><span class="mono">${esc(p.parent || '—')}</span>${p.grp ? `<div class="sub">${esc(p.grp)}</div>` : ''}</td>
        <td class="num"><span class="pill ${p.status}">${r2(p.rating)}</span></td>
        <td class="num ${dc}">${p.d7 == null ? '—' : (p.d7 > 0 ? '+' : '') + p.d7.toFixed(2)}</td>
        <td class="num">${p.new7 == null ? '—' : fmt(p.new7)}</td><td class="num">${fmt(p.reviews)}</td></tr>`;
    }).join('') : '<tr><td colspan="8" class="empty">Проблемных чайлдов нет</td></tr>';
    return;
  }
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
$('rows').addEventListener('click', (e) => {
  if (e.target.closest('a')) return;
  const rc = e.target.closest('tr[data-rasin]');
  // строка каталога → «Рейтинги» с этой позицией и раскрытой историей
  if (rc) { Object.assign(RF, { market: rc.dataset.rmarket, store: '', kind: '', st: '', chg: '', flag: '', grp: '', q: rc.dataset.rasin, page: 0, open: `${rc.dataset.rmarket}|${rc.dataset.rasin}` }); location.hash = 'ratings'; return; }
  const tr = e.target.closest('tr[data-asin]'); if (tr) location.hash = 'asin/' + tr.dataset.asin;
});
$('c-sib').addEventListener('click', (e) => { const tr = e.target.closest('tr[data-asin]'); if (tr) location.hash = 'asin/' + tr.dataset.asin; });
$('l-rows').addEventListener('click', (e) => { if (e.target.closest('a')) return; const tr = e.target.closest('tr[data-asin]'); if (tr) location.hash = 'asin/' + tr.dataset.asin; });

// ---------- Остальные разделы ----------
const S = { cmode: 'groups', oursOpen: true, ours: null, country: 'US', track: null, tk: '', key: null, data: null, market: '', grp: '', q: '', onlyChg: true, page: 0, st: '', dir: '', sort: '', days: 14 };
const SEC = {
  ours: { title: 'Наши товары', how: 'Наши ASIN по странам и товарным группам — тот же состав, что в PPC Scorecard. Он сам подтягивается из Google-таблицы стока страны: чтобы добавить товар в группу, перенести или убрать — правьте таблицу (кнопка «Изменить в таблице»), сайт подхватит сам. Вариации парента показаны под ним. «В сборе» — Rating Radar собирает рейтинг этого ASIN; «+ в сбор» добавляет его в список сбора.' },
  competitors: { title: 'Конкуренты', how: 'Вкладка «По группам»: выберите страну и группу — сверху наши товары группы, ниже её конкуренты, плитки сравнивают нашего лучшего с сильнейшим конкурентом (у конкурентов — только с 20+ оценками). «＋ Наш ASIN» и «＋ Конкурент» — вставьте ссылку Amazon или ASIN; добавленное сразу встаёт в сбор, цифры появятся после следующего сбора. ↦ — перенести в другую группу, ⇄ — заменить конкурента, ✕ — убрать (из сбора тоже, история остаётся). «＋ Новая группа» и «Переименовать группу» — прямо здесь. Список конкурентов — свой у Merino Ratings (как в старом Радаре), со скоркардом не смешивается. Вкладка «Все конкуренты» — все конкуренты списком с фильтрами.' },
  daily: { title: 'Динамика по дням', how: 'Рейтинг каждой нашей позиции на последнем замере дня за выбранный период. Цвет — статус (как у Amazon), жирная клетка с подчёркиванием — рейтинг в этот день изменился. По умолчанию показаны только позиции, у которых рейтинг менялся.' },
  forecast: { title: 'Прогноз', how: 'Прогноз рейтинга на 14 дней по истории сборов (расчёт Rating Radar). «Тренд 30 дн» — на сколько рейтинг меняется за месяц при нынешнем темпе. «До риска» — через сколько дней рейтинг опустится до 4.2, если тренд сохранится. Сверху — те, кому до риска ближе всего. Чем меньше дней истории, тем грубее прогноз.' },
  silent: { title: 'Оценки без текста', how: 'Сравниваем все оценки на витрине с отзывами, у которых есть текст. Разница — оценки без текста: так часто приходят 1–2★ после возвратов. Сверху — у кого за неделю пришло больше всего новых оценок без текста. Если рейтинг падает, а отзывов с текстом не прибавилось — почти наверняка это оно.' },
  runs: { title: 'Сбор и управление', how: 'Что Rating Radar собирает по нашим товарам: чайлды и паренты по странам. «+ Добавить в сбор» — вставьте ссылку на наш товар (страна определится сама) или ASIN. ⇄ — заменить (новый встаёт с тем же типом и страной, старый перестаёт собираться), ✕ — убрать из сбора; история замеров при этом остаётся. Ниже — история сборов: сколько ASIN проверено и у скольких получен рейтинг (10 частей одного сбора сложены в строку). Время автосбора пока задаётся в старом дашборде.' },
  ratings: { title: 'Рейтинги', how: 'Все наши ASIN по странам и магазинам. Список товаров каждую ночь берётся из Amazon (через копию DataDoe в хабе): новый ASIN появляется здесь сам и сразу попадает в сбор, ничего добавлять вручную не нужно. Рейтинг, число оценок, BSR и цена снимаются раз в сутки ночью по каждой стране отдельно и сохраняются — так копится история по дням. Сверху — сводка по странам: нажмите страну, чтобы отфильтровать список. В списке сначала идут позиции, у которых рейтинг упал за 7 дней, потом самые низкие. «Δ 7 дн» и стрелка у BSR появятся, когда накопится неделя сборов. Плашки Amazon («часто возвращают», Amazon\'s Choice, купон) снимаются тем же сбором и видны по дням: по ним есть фильтр. Нажмите на строку — замеры по дням. Группа — из конфига PPC Scorecard.' },
  activity: { title: 'Активность', how: 'Кто заходил в Merino Ratings и старый дашборд Rating Radar, сколько раз и когда последний. Ниже — люди по дням за 30 дней и какие разделы открывают. Админы отмечены.' },
};
const by = (k, dir = 1) => (x, y) => { const a1 = x[k], b1 = y[k]; if (a1 == null && b1 == null) return 0; if (a1 == null) return 1; if (b1 == null) return -1; return (typeof a1 === 'string' ? a1.localeCompare(b1) : a1 - b1) * dir; };
function chips(list, cur, attr) { return list.map(([v, n, cnt]) => `<button class="chip ${cur === v ? 'on' : ''}" data-${attr}="${esc(v)}">${esc(n)}${cnt != null ? `<small>${fmt(cnt)}</small>` : ''}</button>`).join(''); }
function marketChips(rows) {
  const c = {}; for (const r of rows) c[r.market] = (c[r.market] || 0) + 1;
  return `<div class="frow"><span class="flabel">Страна</span><div class="chips">${chips([['', 'Все', rows.length]].concat(Object.entries(c).sort((x, y) => y[1] - x[1]).map(([m, n]) => [m, m, n])), S.market, 'm')}</div></div>`;
}
const asinCell = (p) => `<div class="who">${p.img ? `<img class="pic" src="${esc(p.img)}" alt="" loading="lazy">` : '<span class="pic"></span>'}<div><a href="${dom(p.market)}/dp/${esc(p.asin)}" target="_blank" rel="noopener" class="mono" title="Открыть на Amazon">${esc(p.asin)} ↗</a>${p.parent && p.parent !== p.asin ? `<div class="mono sub"><a href="#" data-q="${esc(p.parent)}" title="Показать все вариации парента">парент ${esc(p.parent)}</a></div>` : ''}${p.grp && S.key !== 'competitors' ? `<div class="sub">${esc(p.grp)}</div>` : ''}</div></div>`;
const isOurBrand = (p) => /merino\s*\.?\s*tech/i.test(`${p.brand || ''} ${p.title || ''}`);
const trA = (p) => `<tr data-asin="${esc(p.asin)}" title="Открыть карточку"${p.our ? ' class="ours"' : ''}>`;
const pill = (st, v) => `<span class="pill ${st}">${r2(v)}</span>`;
const qf = (rows) => { const q = S.q.trim().toUpperCase(); return q ? rows.filter((r) => [r.asin, r.parent, r.brand, r.title].some((x) => String(x || '').toUpperCase().includes(q))) : rows; };
const stf = (rows) => (S.st ? rows.filter((r) => r.status === S.st) : rows);
const searchBox = (ph, base) => `<div class="frow"><input type="search" id="s-q" placeholder="${ph}" value="${esc(S.q)}"><span class="sub">нажмите на строку — график рейтинга</span></div>` + (base ? grpChips(base) : '');
const stChips = (base) => { const c = (s) => base.filter((r) => r.status === s).length; return `<div class="frow"><span class="flabel">Сейчас</span><div class="chips">${chips([['', 'Все', base.length], ['risk', 'Риск ≤4.2', c('risk')], ['warn', 'Внимание 4.3–4.4', c('warn')], ['ok', 'Норма ≥4.5', c('ok')]], S.st || '', 'st')}</div></div>`; };
function bindQ(key) { const qi = $('s-q'); if (qi) qi.oninput = (e) => { S.q = e.target.value; S.page = 0; RENDER[key](S.data); const n = $('s-q'); n.focus(); n.setSelectionRange(n.value.length, n.value.length); }; }
const grf = (rows) => (S.grp ? rows.filter((r) => (r.grp || '— без группы') === S.grp) : rows);
const grpSelect = (base) => {
  const c = {}; for (const r of base) { const k = r.grp || '— без группы'; c[k] = (c[k] || 0) + 1; }
  const ks = Object.keys(c).sort((x, y) => (x[0] === '—') - (y[0] === '—') || x.localeCompare(y));
  if (ks.length < 2 && !S.grp) return '';
  return `<label class="sel">Группа <select id="s-grp"><option value="">все группы · ${base.length}</option>${ks.map((k) => `<option value="${esc(k)}" ${S.grp === k ? 'selected' : ''}>${esc(k)} · ${c[k]}</option>`).join('')}</select></label>`;
};
// Группы чипами: сколько позиций и сколько в риске; клик — провалиться в группу
const grpChips = (base) => {
  const c = {}; for (const r of base) { const k = r.grp || '— без группы'; const x = c[k] || (c[k] = { n: 0, risk: 0 }); x.n += 1; if (r.status === 'risk' || r.st === 'risk') x.risk += 1; }
  const ks = Object.keys(c).sort((x, y) => (x[0] === '—') - (y[0] === '—') || c[y].risk - c[x].risk || c[y].n - c[x].n);
  if (ks.length < 2 && !S.grp) return '';
  return `<div class="frow"><span class="flabel">Группа</span><div class="chips"><button class="chip ${S.grp ? '' : 'on'}" data-g="">Все<small>${fmt(base.length)}</small></button>${ks.map((k) => `<button class="chip ${S.grp === k ? 'on' : ''}" data-g="${esc(k)}" title="позиций ${c[k].n}, в риске ${c[k].risk}">${esc(k)}<small>${c[k].n}${c[k].risk ? ` · <b class="rk">${c[k].risk}</b>` : ''}</small></button>`).join('')}</div></div>`;
};
function bindGrp(key) { const g = $('s-grp'); if (g) g.onchange = (e) => { S.grp = e.target.value; S.page = 0; RENDER[key](S.data); }; }
const PAGE = 100;
function paged(rows) {
  const pages = Math.max(1, Math.ceil(rows.length / PAGE)); if (S.page >= pages) S.page = pages - 1;
  const pg = $('s-pager'); pg.hidden = pages < 2;
  pg.innerHTML = `<span>${fmt(S.page * PAGE + 1)}–${fmt(Math.min(rows.length, (S.page + 1) * PAGE))} из ${fmt(rows.length)}</span><span class="sp"></span>` + Array.from({ length: pages }, (_, i) => `<button data-p="${i}" class="${i === S.page ? 'on' : ''}">${i + 1}</button>`).join('');
  return rows.slice(S.page * PAGE, (S.page + 1) * PAGE);
}
function tbl(head, body, cls = '') { return `<table class="tbl ${cls}"><thead><tr>${head}</tr></thead><tbody>${body || '<tr><td colspan="20" class="empty">Нет данных</td></tr>'}</tbody></table>`; }

const RENDER = {
  ours(d) {
    const base = d.rows;
    let rows = stf(grf(qf(base)));
    if (S.dir === 'off') rows = rows.filter((r) => !r.tracked); else if (S.dir === 'nodata') rows = rows.filter((r) => r.rating == null);
    $('s-filters').hidden = false;
    const src = d.source?.url ? `<a class="btn" href="${esc(d.source.url)}" target="_blank" rel="noopener">Изменить в таблице ↗</a>` : '<span class="sub">таблица для страны не подключена (скоркард → «Загрузка»)</span>';
    $('s-filters').innerHTML = `<div class="frow"><input type="search" id="s-q" placeholder="ASIN или парент" value="${esc(S.q)}">${grpSelect(base)}${src}</div>`
      + `<div class="frow"><span class="flabel">Страна</span><div class="chips">${d.countries.map((x) => `<button class="chip ${x.c === d.country ? 'on' : ''}" data-oc="${x.c}">${x.c}<small>${fmt(x.n)}</small></button>`).join('')}</div></div>`
      + stChips(base)
      + `<div class="frow"><span class="flabel">Сбор</span><div class="chips">${chips([['', 'Все', base.length], ['off', 'Не в сборе', base.filter((r) => !r.tracked).length], ['nodata', 'Нет рейтинга', base.filter((r) => r.rating == null).length]], S.dir || '', 'dir')}</div></div>`;
    const ng = new Set(base.map((r) => r.grp)).size;
    $('s-sub').textContent = `${d.country} · ${fmt(rows.length)} ASIN · групп ${ng}` + (d.source?.last_change ? ` · таблица менялась ${ago(d.source.last_change)}` : '');
    $('s-body').innerHTML = tbl('<th>ASIN</th><th>Тип</th><th>Группа</th><th class="num">Рейтинг</th><th class="num">Оценок</th><th class="num">BSR</th><th>Сбор</th>',
      paged(rows).map((p) => `${trA(p)}<td>${asinCell({ ...p, grp: null })}</td><td>${p.kind === 'parent' ? 'парент' : p.explicit ? 'чайлд' : '<span class="sub">вариация</span>'}</td><td>${esc(p.grp || '—')}</td>
        <td class="num">${pill(p.status, p.rating)}</td><td class="num">${fmt(p.reviews)}</td><td class="num">${p.bsr ? '#' + fmt(p.bsr) : '—'}</td>
        <td>${p.tracked ? '<span class="tag">в сборе</span>' : `<a href="#" class="addtrack" data-ta="${esc(p.asin)}" data-tm="${esc(d.country)}" data-tk="${p.kind === 'parent' ? 'parent' : 'child'}">+ в сбор</a>`}</td></tr>`).join(''));
    bindQ('ours'); bindGrp('ours');
  },
  competitors(d) { if (S.cmode === 'list') RENDER.compList(d); else RENDER.byGroup(d); },
  byGroup(d) {
    const C = S.country || 'US';
    const ours = (S.ours && S.ours.country === C) ? S.ours.rows : null;
    if (!ours) { $('s-body').innerHTML = '<div class="empty"><span class="skeleton">загрузка наших товаров</span></div>'; api('/api/groups/ours?country=' + C).then((o) => { S.ours = o; RENDER.byGroup(S.data); }); }
    const comps = d.rows.filter((r) => r.market === C);
    const G = new Map(); // norm → {name, ours:[], comps:[]}
    const put = (r, side) => { if (!r.grp) return; const k = gnorm(r.grp); const g = G.get(k) || G.set(k, { name: r.grp, ours: [], comps: [] }).get(k); if (side === 'ours') g.name = r.grp; g[side].push(r); };
    // Наши в группах — только наш бренд из списка конкурентов и то, что добавили здесь; состав из конфига скоркарда пока не показываем
    for (const r of (ours || []).filter((x) => x.src === 'ratings')) put(r, 'ours');
    for (const r of comps) put(r, 'comps');
    // Наш бренд (Merino.tech) остаётся в общей таблице — сверху и подсвечен, как в старом Радаре
    for (const x of G.values()) { for (const r of x.comps) r.our = isOurBrand(r); x.nOur = x.ours.length + x.comps.filter((r) => r.our).length; x.nComp = x.comps.filter((r) => !r.our).length; }
    for (const k of [...G.keys()]) if (/^_+excluded_+$/i.test(G.get(k).name)) G.delete(k);
    const list = [...G.values()].sort((x, y) => (y.ours.length && y.comps.length) - (x.ours.length && x.comps.length) || x.name.localeCompare(y.name));
    const noComp = list.filter((x) => !x.comps.length);
    if (!S.grp || !G.has(gnorm(S.grp))) S.grp = list[0]?.name || '';
    const g = G.get(gnorm(S.grp)) || { name: S.grp, ours: [], comps: [] };
    const cc = {}; for (const r of d.rows) cc[r.market] = (cc[r.market] || 0) + 1;
    $('s-filters').hidden = false;
    $('s-filters').innerHTML = `<div class="frow">${tabsHtml()}<span class="sp"></span><button class="btn" id="g-new">＋ Новая группа</button></div>`
      + `<div class="frow"><span class="flabel">Страна</span><div class="chips">${['US', 'CA', 'UK', 'DE', 'FR', 'IT', 'ES'].map((c) => `<button class="chip ${c === C ? 'on' : ''}" data-gcn="${c}">${c}<small>${fmt(cc[c] || 0)}</small></button>`).join('')}</div></div>`
      + `<div class="frow"><span class="flabel">Вид</span><div class="seg"><button class="${S.gview !== 'dates' ? 'on' : ''}" data-gview="list">Список позиций</button><button class="${S.gview === 'dates' ? 'on' : ''}" data-gview="dates">По датам (как в шите)</button></div></div>`
      + `<div class="frow"><span class="flabel">Группа</span><div class="chips">${list.filter((x) => S.allGroups || x.comps.length || x === g).map((x) => `<button class="chip ${x === g ? 'on' : ''}" data-gsel="${esc(x.name)}" title="наших ${x.nOur} · конкурентов ${x.nComp}">${esc(x.name)}<small>${x.nOur}·${x.nComp}</small></button>`).join('') || '<span class="sub">в этой стране групп пока нет — заведите новую</span>'}${noComp.length ? `<button class="chip ghost" data-allg="1">${S.allGroups ? 'скрыть группы без конкурентов' : 'ещё ' + noComp.length + ' групп без конкурентов'}</button>` : ''}</div></div>`;
    $('s-pager').hidden = true;
    $('s-sub').textContent = `${C} · групп ${list.length} · цифры у группы: наших·конкурентов`;
    // Сравнение: наш лучший против сильнейшего (у конкурентов — с 20+ оценками)
    const own = g.ours.map((r) => ({ ...r, our: true, own: true, brand: r.brand || 'Merino.tech', collected: r.rating != null }));
    const oursAll = own.concat(g.comps.filter((r) => r.our));
    const solid = g.comps.filter((r) => !r.our && (r.reviews || 0) >= 20);
    const best = (xs, k, hi) => xs.filter((x) => x[k] != null).reduce((a, b) => (!a || (hi ? b[k] > a[k] : b[k] < a[k]) ? b : a), null);
    const cmp = (label, k, hi, f) => { const o = best(oursAll, k, hi); const c = best(solid, k, hi); const lag = o && c && (hi ? o[k] < c[k] : o[k] > c[k]);
      return `<div class="tile ${lag ? 'warn' : o && c ? 'ok' : ''}"><div class="l">${label}</div><div class="v">${o ? f(o[k]) : '—'} <span class="sub">против ${c ? f(c[k]) : '—'}</span></div><div class="s">${o ? 'наш ' + esc(o.asin) : 'наших с цифрами нет'}${c ? ' · против ' + esc(c.brand || c.asin) : ''}</div></div>`; };
    const ourRow = (p) => `${trA(p)}<td>${asinCell({ ...p, grp: null })}</td><td>${p.kind === 'parent' ? 'парент' : p.parent ? '<span class="sub">вариация</span>' : 'чайлд'}</td>
      <td class="num">${p.rating != null ? pill(p.status, p.rating) : '<span class="tag">' + (p.tracked || p.fromComp ? 'ждёт сбора' : 'не в сборе') + '</span>'}</td><td class="num ${dcls(p.d7)}">${signed(p.d7)}</td><td class="num">${p.new7 == null ? '—' : fmt(p.new7)}</td><td class="num">${fmt(p.reviews)}</td><td class="num">${p.bsr ? '#' + fmt(p.bsr) : '—'}</td>
      <td class="acts">${p.fromComp ? `<a href="#" class="ic" title="Сменить группу" data-ga="${esc(p.asin)}" data-gc="${esc(p.market)}" data-gg="${esc(p.grp || '')}">↦</a><a href="#" class="ic" title="Убрать" data-del="${esc(p.asin)}" data-cm="${esc(p.market)}">✕</a>` : `<a href="#" class="ic" title="Перенести в другую группу" data-omv="${esc(p.asin)}" data-ok="${esc(p.kind)}">↦</a><a href="#" class="ic" title="Убрать из группы и из сбора" data-odel="${esc(p.asin)}">✕</a>`}</td></tr>`;
    const price = (v) => { const m = String(v || '').match(/^[^\d]*[\d.,\s]+/); return m ? m[0].trim() : '—'; };
    const compRow = (p) => `${trA(p)}<td>${asinCell(p)}</td><td title="${esc(p.title || '')}">${esc(p.brand || '—')}</td>
      <td class="num">${p.collected ? pill(p.status, p.rating) : '<span class="tag">ждёт сбора</span>'}</td><td class="num ${dcls(p.d7)}">${signed(p.d7)}</td><td class="num">${p.new7 == null ? '—' : fmt(p.new7)}</td><td class="num">${fmt(p.reviews)}</td><td class="num">${p.bsr ? '#' + fmt(p.bsr) : '—'}</td><td title="${esc(p.price || '')}">${esc(price(p.price))}</td>
      <td class="acts">${p.own ? `<a href="#" class="ic" title="Перенести в другую группу" data-omv="${esc(p.asin)}" data-ok="${esc(p.kind)}">↦</a><a href="#" class="ic" title="Убрать из группы и из сбора" data-odel="${esc(p.asin)}">✕</a>` : `<a href="#" class="ic" title="Сменить группу" data-ga="${esc(p.asin)}" data-gc="${esc(p.market)}" data-gg="${esc(p.grp || '')}">↦</a><a href="#" class="ic" title="Заменить" data-rep="${esc(p.asin)}" data-cm="${esc(p.market)}" data-cg="${esc(p.grp || '')}">⇄</a><a href="#" class="ic" title="Убрать" data-del="${esc(p.asin)}" data-cm="${esc(p.market)}">✕</a>`}</td></tr>`;
    if (!list.length && !g.name) { $('s-body').innerHTML = ours ? '<div class="empty">В этой стране групп нет. Нажмите «＋ Новая группа».</div>' : $('s-body').innerHTML; bindGroupTop(C, g); return; }
    const so = [...oursAll].sort((x, y) => (x.bsr ?? 1e12) - (y.bsr ?? 1e12)); const sc = g.comps.filter((r) => !r.our).sort((x, y) => (x.bsr ?? 1e12) - (y.bsr ?? 1e12));
    if (S.gview === 'dates') { renderDates(C, g, so, sc); bindGroupTop(C, g); return; }
    $('s-body').innerHTML = `<div class="tiles">${cmp('Рейтинг', 'rating', true, (v) => r2(v))}${cmp('BSR', 'bsr', false, (v) => '#' + fmt(v))}${cmp('Оценок', 'reviews', true, (v) => fmt(v))}</div>
      <section class="card"><div class="card-head"><h2>${esc(g.name)} · наших ${so.length} · конкурентов ${sc.length}</h2>${viewRadio()}<span class="sp"></span><button class="btn" id="g-ren">Переименовать группу</button><button class="btn" id="o-add">＋ Наш ASIN</button><button class="btn primary" id="c-add2">＋ Конкурент</button></div><div id="o-form"></div>
        ${tbl('<th>ASIN</th><th>Бренд</th><th class="num">Рейтинг</th><th class="num">7 дн</th><th class="num">+ оценок</th><th class="num">Оценок</th><th class="num">BSR</th><th>Цена</th><th></th>', so.concat(sc).map(compRow).join(''))}</section>`;
    bindGroupTop(C, g);
  },
  compList(d) {
    let rows = d.rows.filter((r) => !S.market || r.market === S.market);
    const g = {}; for (const r of rows) g[r.grp || '—'] = (g[r.grp || '—'] || 0) + 1;
    $('s-filters').hidden = false;
    $('s-filters').innerHTML = `<div class="frow"><input type="search" id="s-q" placeholder="ASIN, бренд или название" value="${esc(S.q)}"><button class="btn primary" id="c-add">+ Добавить конкурента</button></div>`
      + marketChips(d.rows) + stChips(rows) + `<div class="frow"><span class="flabel">Группа</span><div class="chips">${chips([['', 'Все', rows.length]].concat(Object.entries(g).sort((x, y) => y[1] - x[1]).map(([k, n]) => [k, k, n])), S.grp, 'g')}</div></div>`;
    rows = stf(qf(rows.filter((r) => !S.grp || (r.grp || '—') === S.grp)));
    for (const r of rows) r.our = isOurBrand(r);
    rows.sort((x, y) => (y.our - x.our) || (x.market || '').localeCompare(y.market || '') || (x.grp || '').localeCompare(y.grp || '') || (x.bsr ?? 1e12) - (y.bsr ?? 1e12));
    if (S.grp && S.grp !== '—') $('s-filters').insertAdjacentHTML('beforeend', `<div class="frow"><span class="flabel"></span><button class="btn" id="g-move">Переименовать или перенести группу «${esc(S.grp)}» · ${rows.length}</button></div>`);
    const wait = rows.filter((r) => !r.collected).length;
    $('s-sub').textContent = `${fmt(rows.length)} из ${fmt(d.rows.length)}` + (wait ? ` · ждут первого сбора: ${wait}` : '');
    const price = (v) => { const m = String(v || '').match(/^[^\d]*[\d.,\s]+/); return m ? m[0].trim() : '—'; };
    $('s-body').innerHTML = tbl('<th>ASIN</th><th>Страна</th><th>Группа</th><th>Бренд</th><th class="num">Рейтинг</th><th class="num">7 дн</th><th class="num">+ оценок</th><th class="num">Оценок</th><th class="num">BSR</th><th class="num">BSR за 7 дн</th><th>Цена</th><th></th>',
      paged(rows).map((p) => `${trA(p)}<td>${asinCell(p)}</td><td>${esc(p.market)}</td><td><a href="#" class="grp-edit" title="Сменить группу${p.raw_grp && p.raw_grp !== p.grp ? ' (в списке Rating Radar: ' + esc(p.raw_grp) + ')' : ''}" data-ga="${esc(p.asin)}" data-gc="${esc(p.market)}" data-gg="${esc(p.grp || '')}">${esc(p.grp || '—')} <span class="pen">✎</span></a></td><td title="${esc(p.title || '')}">${esc(p.brand || '—')}</td>
        <td class="num">${p.collected ? pill(p.status, p.rating) : '<span class="tag">ждёт сбора</span>'}</td><td class="num ${dcls(p.d7)}">${signed(p.d7)}</td><td class="num">${p.new7 == null ? '—' : fmt(p.new7)}</td><td class="num">${fmt(p.reviews)}</td>
        <td class="num">${p.bsr ? '#' + fmt(p.bsr) : '—'}</td><td class="num ${p.bsr7 == null ? '' : p.bsr7 < 0 ? 'up' : p.bsr7 > 0 ? 'down' : ''}">${p.bsr7 == null ? '—' : (p.bsr7 > 0 ? '+' : '') + fmt(p.bsr7)}</td><td title="${esc(p.price || '')}">${esc(price(p.price))}</td>
        <td class="acts"><a href="#" class="ic" title="Заменить на другого конкурента" data-rep="${esc(p.asin)}" data-cm="${esc(p.market)}" data-cg="${esc(p.grp || '')}">⇄</a><a href="#" class="ic" title="Убрать из конкурентов" data-del="${esc(p.asin)}" data-cm="${esc(p.market)}">✕</a></td></tr>`).join(''));
    bindQ('competitors'); modeTabs();
    const gm = $('g-move'); if (gm) gm.onclick = () => groupForm({ items: rows.map((r) => ({ country: r.market, asin: r.asin })), current: S.grp, countries: [...new Set(rows.map((r) => r.market))] });
    $('c-add').onclick = () => compForm({ country: S.market || 'US', grp: S.grp && S.grp !== '—' ? S.grp : '' });
  },
  daily(d) {
    const ds = d.dates;
    const vals = (r) => ds.map((x) => r.v[x]).filter((x) => x != null);
    for (const r of d.rows) { const v = vals(r); r.now = v.length ? v[v.length - 1] : null; r.first = v.length ? v[0] : null; r.dlt = v.length > 1 ? Math.round((r.now - r.first) * 100) / 100 : 0; r.chg = v.some((x, i) => i && x !== v[i - 1]); r.st = status(r.now); }
    let rows = d.rows.filter((r) => !S.market || r.market === S.market);
    const base = rows;
    if (S.onlyChg) rows = rows.filter((r) => r.chg);
    if (S.st) rows = rows.filter((r) => r.st === S.st);
    if (S.dir === 'down') rows = rows.filter((r) => r.dlt < 0); else if (S.dir === 'up') rows = rows.filter((r) => r.dlt > 0);
    const q = S.q.trim().toUpperCase(); if (q) rows = rows.filter((r) => r.asin.includes(q) || String(r.parent || '').includes(q));
    rows = grf(rows);
    rows.sort(S.sort === 'asin' ? by('asin') : S.sort === 'now' ? by('now') : (x, y) => x.dlt - y.dlt || by('now')(x, y));
    const cnt = (f) => base.filter(f).length;
    const stc = [['', 'Все', base.length], ['risk', 'Риск ≤4.2', cnt((r) => r.st === 'risk')], ['warn', 'Внимание 4.3–4.4', cnt((r) => r.st === 'warn')], ['ok', 'Норма ≥4.5', cnt((r) => r.st === 'ok')]];
    const dirc = [['', 'Любое', base.length], ['down', 'Упал за период', cnt((r) => r.dlt < 0)], ['up', 'Вырос', cnt((r) => r.dlt > 0)]];
    $('s-filters').hidden = false;
    $('s-filters').innerHTML = `<div class="frow"><input type="search" id="s-q" placeholder="ASIN или парент" value="${esc(S.q)}">
        <label class="sel">Период <select id="s-days">${[7, 14, 30, 45].map((n) => `<option value="${n}" ${S.days === n ? 'selected' : ''}>${n} дн</option>`).join('')}</select></label>
        <label class="sel">Сортировка <select id="s-sort"><option value="dlt" ${!S.sort || S.sort === 'dlt' ? 'selected' : ''}>сильнее упал</option><option value="now" ${S.sort === 'now' ? 'selected' : ''}>ниже рейтинг</option><option value="asin" ${S.sort === 'asin' ? 'selected' : ''}>по ASIN</option></select></label>
        <label class="sel"><input type="checkbox" id="s-chg" ${S.onlyChg ? 'checked' : ''}> только с изменениями</label></div>`
      + marketChips(d.rows) + grpChips(base)
      + `<div class="frow"><span class="flabel">Сейчас</span><div class="chips">${chips(stc, S.st || '', 'st')}</div></div>`
      + `<div class="frow"><span class="flabel">Изменение</span><div class="chips">${chips(dirc, S.dir || '', 'dir')}</div></div>`;
    $('s-sub').textContent = `${fmt(rows.length)} позиций · ${ds.length} дн`;
    const dd = ds.map((x) => x.slice(8, 10) + '.' + x.slice(5, 7));
    $('s-body').innerHTML = tbl('<th>ASIN</th><th>Страна</th>' + dd.map((x) => `<th class="c">${x}</th>`).join('') + '<th class="num">За период</th>',
      paged(rows).map((r) => { let prev = null; return `${trA(r)}<td>${asinCell(r)}</td><td>${esc(r.market)}</td>` + ds.map((x) => { const v = r.v[x]; const chg = v != null && prev != null && v !== prev; if (v != null) prev = v; return `<td class="c ${v == null ? '' : status(v)} ${chg ? 'chg' : ''}">${v == null ? '' : v.toFixed(1)}</td>`; }).join('') + `<td class="num ${dcls(r.dlt)}">${r.dlt ? signed(r.dlt) : '0'}</td></tr>`; }).join(''), 'heat');
    const qi = $('s-q'); if (qi) { qi.oninput = (e) => { S.q = e.target.value; S.page = 0; RENDER.daily(S.data); const n = $('s-q'); n.focus(); n.setSelectionRange(n.value.length, n.value.length); }; }
    $('s-chg').onchange = (e) => { S.onlyChg = e.target.checked; S.page = 0; RENDER.daily(S.data); };
    $('s-sort').onchange = (e) => { S.sort = e.target.value; S.page = 0; RENDER.daily(S.data); };
    bindGrp('daily');
    $('s-days').onchange = async (e) => { S.days = Number(e.target.value); S.page = 0; $('s-sub').textContent = 'загрузка…'; S.data = await api('/api/s/daily?days=' + S.days); RENDER.daily(S.data); };
  },
  forecast(d) {
    const base = d.rows.filter((r) => !S.market || r.market === S.market);
    let rows = grf(stf(qf(base)));
    if (S.dir === 'soon') rows = rows.filter((r) => r.days_to_risk != null && r.days_to_risk <= 30 && r.status !== 'risk');
    else if (S.dir === 'down') rows = rows.filter((r) => r.slope30 != null && r.slope30 < 0);
    $('s-filters').hidden = false; $('s-filters').innerHTML = searchBox('ASIN или парент', null) + marketChips(d.rows) + grpChips(base) + stChips(base)
      + `<div class="frow"><span class="flabel">Тренд</span><div class="chips">${chips([['', 'Любой', base.length], ['down', 'Падает', base.filter((r) => r.slope30 < 0).length], ['soon', 'Уйдёт в риск за 30 дн', base.filter((r) => r.days_to_risk != null && r.days_to_risk <= 30 && r.status !== 'risk').length]], S.dir || '', 'dir')}</div></div>`;
    const soon = rows.filter((r) => r.days_to_risk != null && r.days_to_risk <= 30 && r.status !== 'risk').length;
    $('s-sub').textContent = `${fmt(rows.length)} позиций · уйдут в риск за 30 дней: ${fmt(soon)}`;
    $('s-body').innerHTML = tbl('<th>ASIN</th><th>Страна</th><th>Группа</th><th class="num">Сейчас</th><th class="num">Прогноз 14 дн</th><th class="num">Диапазон</th><th class="num">Тренд 30 дн</th><th class="num">До риска</th><th class="num">Дней истории</th>',
      paged(rows).map((p) => `${trA(p)}<td>${asinCell({ ...p, grp: null })}</td><td>${esc(p.market)}</td><td>${esc(p.grp || '—')}</td><td class="num">${pill(p.status, p.rating)}</td><td class="num">${pill(p.fstatus, p.forecast)}</td>
        <td class="num sub">${p.lo != null ? r2(p.lo) + '–' + r2(p.hi) : '—'}</td><td class="num ${dcls(p.slope30)}">${signed(p.slope30)}</td>
        <td class="num ${p.days_to_risk != null && p.days_to_risk <= 30 ? 'down' : ''}">${p.days_to_risk == null ? '—' : p.days_to_risk + ' дн'}</td><td class="num">${p.days ?? '—'}</td></tr>`).join(''));
    bindQ('forecast'); bindGrp('forecast');
  },
  silent(d) {
    const base = d.rows.filter((r) => !S.market || r.market === S.market);
    let rows = grf(stf(qf(base)));
    if (S.dir === 'new') rows = rows.filter((r) => r.new_silent7 > 0);
    $('s-filters').hidden = false; $('s-filters').innerHTML = searchBox('ASIN или парент', null) + marketChips(d.rows) + grpChips(base) + stChips(base)
      + `<div class="frow"><span class="flabel">За неделю</span><div class="chips">${chips([['', 'Все', base.length], ['new', 'Пришли оценки без текста', base.filter((r) => r.new_silent7 > 0).length]], S.dir || '', 'dir')}</div></div>`;
    const tot = rows.reduce((x, r) => x + (r.new_silent7 || 0), 0);
    $('s-sub').textContent = `${fmt(rows.length)} позиций · новых оценок без текста за неделю: ${fmt(tot)}`;
    $('s-body').innerHTML = tbl('<th>ASIN</th><th>Страна</th><th class="num">Рейтинг</th><th class="num">Оценок всего</th><th class="num">С текстом</th><th class="num">Без текста</th><th class="num">+ оценок 7 дн</th><th class="num">+ с текстом</th><th class="num">+ без текста</th>',
      paged(rows).map((p) => `${trA(p)}<td>${asinCell(p)}</td><td>${esc(p.market)}</td><td class="num">${pill(p.status, p.rating)}</td><td class="num">${fmt(p.total)}</td><td class="num">${fmt(p.text)}</td>
        <td class="num">${fmt(p.silent)}${p.silent_pct != null ? ` <span class="sub">${p.silent_pct}%</span>` : ''}</td><td class="num">${p.new7 == null ? '—' : fmt(p.new7)}</td><td class="num">${p.new_text7 == null ? '—' : fmt(p.new_text7)}</td>
        <td class="num ${p.new_silent7 > 0 ? 'down' : ''}">${p.new_silent7 == null ? '—' : fmt(p.new_silent7)}</td></tr>`).join(''));
    bindQ('silent'); bindGrp('silent');
  },
  runs(d) {
    $('s-filters').hidden = true; $('s-pager').hidden = true;
    const t = Object.fromEntries(d.tracked.map((x) => [x.kind, x.n]));
    const auto = d.settings.auto_enabled == null ? '—' : ['1', 'true', 'on', 'yes'].includes(String(d.settings.auto_enabled).toLowerCase()) ? `включён, ${esc(d.settings.auto_time || '')} (Киев)` : 'выключен';
    $('s-sub').textContent = '';
    $('s-top').innerHTML = `<div class="tiles">${tile('', 'Автосбор', auto, 'время задаётся в дашборде')}${tile('', 'В списке', fmt((t.child || 0) + (t.parent || 0)), `чайлды ${fmt(t.child || 0)} · паренты ${fmt(t.parent || 0)}`)}${d.runs[0] ? tile('', 'Последний сбор', ago(d.runs[0].started_at), `с рейтингом ${fmt(d.runs[0].ok)} из ${fmt(d.runs[0].asins)}`) : ''}</div>`;
    const T = (S.track?.rows || []);
    const tk = T.filter((r) => (!S.tk || r.kind === S.tk) && (!S.market || r.market === S.market) && (!S.q || r.asin.includes(S.q.trim().toUpperCase()) || String(r.parent || '').includes(S.q.trim().toUpperCase())));
    const mk = {}; for (const r of T) mk[r.market] = (mk[r.market] || 0) + 1;
    $('s-body').innerHTML = `<section class="card"><div class="card-head"><h2>Что собираем по нашим · ${fmt(T.length)}</h2></div>
      <div class="frow pad"><input type="search" id="s-q" placeholder="ASIN или парент" value="${esc(S.q)}"><button class="btn primary" id="t-add">+ Добавить в сбор</button></div>
      <div class="frow pad"><span class="flabel">Тип</span><div class="chips">${chips([['', 'Все', T.length], ['child', 'Чайлды', T.filter((r) => r.kind === 'child').length], ['parent', 'Паренты', T.filter((r) => r.kind === 'parent').length]], S.tk, 'tk')}</div></div>
      <div class="frow pad"><span class="flabel">Страна</span><div class="chips">${chips([['', 'Все', T.length]].concat(Object.entries(mk).sort((x, y) => y[1] - x[1]).map(([k, n]) => [k, k, n])), S.market, 'm')}</div></div>
      <div id="t-form"></div>
      ${tbl('<th>ASIN</th><th>Тип</th><th>Страна</th><th class="num">Рейтинг</th><th>Последний замер</th><th></th>',
        paged(tk).map((p) => `${trA(p)}<td>${asinCell(p)}</td><td>${p.kind === 'parent' ? 'парент' : 'чайлд'}</td><td>${esc(p.market)}</td><td class="num">${pill(p.status, p.rating)}</td><td class="sub">${ago(p.updated)}</td>
          <td class="acts"><a href="#" class="ic" title="Заменить на другой ASIN" data-trep="${esc(p.asin)}" data-tm="${esc(p.market)}">⇄</a><a href="#" class="ic" title="Убрать из сбора (история останется)" data-tdel="${esc(p.asin)}">✕</a></td></tr>`).join(''))}</section>
      <section class="card"><div class="card-head"><h2>История сборов</h2></div>` + tbl('<th>Начало (Киев)</th><th>Конец</th><th class="num">Проверено</th><th class="num">С рейтингом</th><th class="num">Доля</th><th class="num">Частей</th><th>Статус</th>',
      d.runs.map((r) => `<tr><td>${ago(r.started_at)}</td><td class="sub">${ago(r.finished_at)}</td><td class="num">${fmt(r.asins)}</td><td class="num">${fmt(r.ok)}</td><td class="num">${r.asins ? Math.round((r.ok / r.asins) * 100) + '%' : '—'}</td><td class="num">${r.shards}</td><td>${esc(r.status)}</td></tr>`).join('')) + '</section>';
    bindQ('runs'); $('t-add').onclick = () => trackForm({});
  },
  activity(d) {
    $('s-filters').hidden = true; $('s-pager').hidden = true;
    const real = d.users.filter((u) => !u.admin);
    $('s-sub').textContent = `${fmt(real.length)} человек · за 7 дней заходили ${fmt(real.filter((u) => u.logins7).length)}`;
    const mx = Math.max(1, ...d.days.map((x) => x.people));
    $('s-top').innerHTML = `<div class="grid2"><section class="card"><div class="card-head"><h2>Людей в день · 30 дней</h2></div><div class="bars">${d.days.map((x) => `<div title="${x.d}: ${x.people}"><span>${x.people}</span><i style="height:${Math.round((x.people / mx) * 80)}px"></i><span>${x.d.slice(8, 10)}</span></div>`).join('') || '<span class="sub">пока нет</span>'}</div></section>
      <section class="card"><div class="card-head"><h2>Разделы · 30 дней</h2></div>${tbl('<th>Раздел</th><th class="num">Открытий</th><th class="num">Людей</th>', d.sections.map((x) => `<tr><td>${esc(x.section)}</td><td class="num">${fmt(x.views)}</td><td class="num">${fmt(x.people)}</td></tr>`).join(''))}</section></div>`;
    $('s-body').innerHTML = tbl('<th>Почта</th><th>Последний вход (Киев)</th><th class="num">Входов за 7 дн</th><th class="num">Всего входов</th>',
      d.users.map((u) => `<tr><td>${esc(u.email)}${u.admin ? '<span class="tag">админ</span>' : ''}</td><td>${ago(u.last_at)}</td><td class="num">${fmt(u.logins7)}</td><td class="num">${fmt(u.logins)}</td></tr>`).join(''));
  },
};
function trackForm({ old, market }) {
  const f = $('t-form');
  f.innerHTML = `<div class="cform pad"><div class="frow"><b>${old ? 'Заменить ' + esc(old) : 'Добавить наш товар в сбор'}</b>
    ${old ? '' : `<label class="sel">Тип <select id="tf-k"><option value="child">чайлд</option><option value="parent">парент</option></select></label>`}
    <label class="sel">Страна <select id="tf-c">${['US', 'CA', 'UK', 'DE', 'FR', 'IT', 'ES', 'BE', 'NL'].map((c) => `<option ${c === (market || 'US') ? 'selected' : ''}>${c}</option>`).join('')}</select></label></div>
    <textarea id="tf-l" rows="2" placeholder="Ссылка на наш товар Amazon (страна определится сама) или ASIN — по одной на строку"></textarea>
    <div class="frow"><button class="btn primary" id="tf-ok">${old ? 'Заменить' : 'Добавить'}</button><button class="btn" id="tf-x">Отмена</button><span class="sub" id="tf-msg">${old ? 'старый перестанет собираться, история останется' : 'рейтинг появится после следующего сбора'}</span></div></div>`;
  $('tf-x').onclick = () => { f.innerHTML = ''; };
  const D2C = { 'com': 'US', 'ca': 'CA', 'co.uk': 'UK', 'de': 'DE', 'fr': 'FR', 'it': 'IT', 'es': 'ES', 'com.be': 'BE', 'nl': 'NL' };
  $('tf-l').oninput = () => {
    const found = [...new Set([...$('tf-l').value.matchAll(/amazon\.([a-z.]+?)\//gi)].map((m) => D2C[m[1].toLowerCase()]).filter(Boolean))];
    if (found.length === 1) { $('tf-c').value = found[0]; $('tf-msg').textContent = `страна по ссылке: ${found[0]}`; }
  };
  $('tf-ok').onclick = async () => {
    const body = { links: $('tf-l').value, market: $('tf-c').value, kind: $('tf-k')?.value, asin: old };
    const r = await fetch('/api/track/' + (old ? 'replace' : 'add'), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { $('tf-msg').innerHTML = `<span class="down">${esc(j.error || 'ошибка').replace(/\n/g, '<br>')}</span>`; return; }
    S.track = await api('/api/track'); RENDER.runs(S.data);
    $('s-top').insertAdjacentHTML('beforeend', `<div class="done-note ok">Готово: ${esc((j.added || []).join(', '))}. Рейтинг появится после следующего сбора.</div>`);
  };
  f.scrollIntoView({ block: 'center' });
}
async function groupForm({ items, current, countries }) {
  const top = $('s-top');
  const lists = await Promise.all(countries.map((c) => api('/api/comp/groups?country=' + c)));
  const all = [...new Set(lists.flatMap((l) => l.groups.concat(l.extra || [])))];
  top.innerHTML = `<section class="card cform"><div class="card-head"><h2>${items.length === 1 ? 'Группа для ' + esc(items[0].asin) : 'Группа «' + esc(current) + '» · ' + items.length + ' конкурентов'}</h2></div>
    <div class="frow"><label class="sel">Новая группа <select id="gf-s"><option value="">— выберите —</option>${all.map((g) => `<option ${g === current ? 'selected' : ''}>${esc(g)}</option>`).join('')}<option value="__new">＋ своё название…</option></select></label>
    <input id="gf-n" placeholder="Название группы" hidden maxlength="60"></div>
    <div class="frow"><button class="btn primary" id="gf-ok">Сохранить</button><button class="btn" id="gf-x">Отмена</button>
    <span class="sub" id="gf-msg">${items.length > 1 ? 'переименование = перенос всех конкурентов группы в новое название' : 'конкурент останется в сборе, поменяется только группа'}; скоркард увидит то же</span></div></section>`;
  $('gf-s').onchange = () => { $('gf-n').hidden = $('gf-s').value !== '__new'; if (!$('gf-n').hidden) $('gf-n').focus(); };
  $('gf-x').onclick = () => { top.innerHTML = ''; };
  $('gf-ok').onclick = async () => {
    const grp = $('gf-s').value === '__new' ? $('gf-n').value.trim() : $('gf-s').value;
    if (!grp) { $('gf-msg').innerHTML = '<span class="down">выберите или впишите группу</span>'; return; }
    const r = await fetch('/api/comp/group', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ items, grp }) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { $('gf-msg').innerHTML = `<span class="down">${esc(j.error || 'ошибка')}</span>`; return; }
    if (S.grp && items.length > 1) S.grp = grp;
    top.innerHTML = `<div class="done-note ok">Готово: группа «${esc(grp)}» у ${j.n} конкурентов.</div>`;
    S.data = await api(URL_OF.competitors); RENDER.competitors(S.data);
  };
  window.scrollTo(0, 0);
}
const GTOK = { womens: 'women', woman: 'women', w: 'women', wmn: 'women', mens: 'men', man: 'men', m: 'men', sets: 'set', socks: 'sock', pants: 'pant', gaiters: 'gaiter', zipper: 'zip' };
const gnorm = (s) => String(s || '').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean).map((t) => GTOK[t] || t).join(' ');
const viewRadio = () => `<div class="vradio"><label class="${S.gview !== 'dates' ? 'on' : ''}" data-gview="list"><i></i>Список позиций</label><label class="${S.gview === 'dates' ? 'on' : ''}" data-gview="dates"><i></i>По датам (как в шите)</label></div>`;
const tabsHtml = () => `<div class="seg"><button class="${S.cmode !== 'list' ? 'on' : ''}" data-cmode="groups">По группам</button><button class="${S.cmode === 'list' ? 'on' : ''}" data-cmode="list">Все конкуренты</button></div>`;
function modeTabs() { $('s-filters').insertAdjacentHTML('afterbegin', `<div class="frow">${tabsHtml()}</div>`); }
const post = async (url, body) => { const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }); const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || 'ошибка'); return j; };
async function reloadGroups() { S.data = await api(URL_OF.competitors); S.ours = await api('/api/groups/ours?country=' + (S.country || 'US')); RENDER.competitors(S.data); }
function bindGroupTop(C, g) {
  const nb = $('g-new'); if (nb) nb.onclick = () => ourForm({ C, grp: '', fresh: true });
  const oa = $('o-add'); if (oa) oa.onclick = () => ourForm({ C, grp: g.name });
  const ca = $('c-add2'); if (ca) ca.onclick = () => compForm({ country: C, grp: g.name });
  const rn = $('g-ren');
  if (rn) rn.onclick = () => {
    $('o-form').innerHTML = `<div class="cform pad"><div class="frow"><b>Новое название группы</b><input id="rn-n" value="${esc(g.name)}" maxlength="60"><button class="btn primary" id="rn-ok">Сохранить</button><button class="btn" id="rn-x">Отмена</button><span class="sub" id="rn-msg">переименуются и наши, и конкуренты группы; скоркард увидит конкурентов в новой группе</span></div></div>`;
    $('rn-x').onclick = () => { $('o-form').innerHTML = ''; };
    $('rn-ok').onclick = async () => {
      const name = $('rn-n').value.trim(); if (!name) return;
      try {
        const own = g.ours.filter((r) => !r.parent); const cl = g.comps;
        if (own.length) await post('/api/groups/ours/move', { country: C, grp: name, items: own.map((r) => ({ asin: r.asin, kind: r.kind })) });
        if (cl.length) await post('/api/comp/group', { grp: name, items: cl.map((r) => ({ country: r.market, asin: r.asin })) });
        S.grp = name; await reloadGroups();
      } catch (e) { $('rn-msg').innerHTML = `<span class="down">${esc(e.message)}</span>`; }
    };
  };
}
function ourForm({ C, grp, fresh }) {
  const box = $('o-form') || $('s-top');
  box.innerHTML = `<div class="cform pad"><div class="frow"><b>${fresh ? 'Новая группа' : 'Добавить наш товар в «' + esc(grp) + '»'}</b>
    ${fresh ? '<input id="of-g" placeholder="Название группы" maxlength="60">' : ''}
    <label class="sel">Тип <select id="of-k"><option value="child">чайлд</option><option value="parent">парент</option></select></label></div>
    <textarea id="of-l" rows="2" placeholder="${fresh ? 'Наши товары группы: ссылки Amazon или ASIN, по одной на строку. Конкурентов добавите следом.' : 'Ссылки на наши товары Amazon или ASIN — по одной на строку'}"></textarea>
    <div class="frow"><button class="btn primary" id="of-ok">${fresh ? 'Создать группу' : 'Добавить'}</button><button class="btn" id="of-x">Отмена</button><span class="sub" id="of-msg">страна ${C}; товары сразу встанут в сбор, рейтинг появится после следующего сбора</span></div></div>`;
  $('of-x').onclick = () => { box.innerHTML = ''; };
  $('of-ok').onclick = async () => {
    const g2 = fresh ? $('of-g').value.trim() : grp;
    try { await post('/api/groups/ours/add', { country: C, grp: g2, kind: $('of-k').value, links: $('of-l').value }); S.grp = g2; await reloadGroups(); }
    catch (e) { $('of-msg').innerHTML = `<span class="down">${esc(e.message).replace(/\n/g, '<br>')}</span>`; }
  };
  box.scrollIntoView({ block: 'center' });
}
// «По датам (как в шите)»: блоки BSR / Оценки / Рейтинг / Цена, наши сверху, конкуренты ниже, по дням
async function renderDates(C, g, ours, comps) {
  const all = ours.concat(comps);
  const key = `${C}|${S.gdays || 8}|${all.map((r) => r.asin).join(',')}`;
  if (!S.dd || S.dd.key !== key) {
    $('s-body').innerHTML = '<div class="empty"><span class="skeleton">загрузка замеров по дням</span></div>';
    if (!all.length) { $('s-body').innerHTML = '<div class="empty">В группе пока нет товаров.</div>'; return; }
    const d = await api(`/api/groups/dates?country=${C}&days=${S.gdays || 8}&asins=${all.map((r) => r.asin).join(',')}`);
    S.dd = { key, ...d };
    if (S.key !== 'competitors' || S.gview !== 'dates') return;
  }
  const { dates, rows } = S.dd;
  const dd = dates.map((x) => x.slice(8, 10) + '.' + x.slice(5, 7));
  const pnum = (v) => { const m = String(v ?? '').match(/\d[\d\s.,]*/); if (!m) return null; let t = m[0].replace(/\s/g, ''); if (/,\d{1,2}$/.test(t)) t = t.replace(/\./g, '').replace(',', '.'); else t = t.replace(/,/g, ''); const n = parseFloat(t); return Number.isFinite(n) ? n : null; };
  const cell = (metric, v, prev) => {
    if (v == null) return '<td class="c"></td>';
    let cls = '';
    if (metric === 'rating') cls = status(v);
    else if (prev != null && v !== prev) {
      const better = metric === 'bsr' ? v < prev : metric === 'reviews' ? v > prev : metric === 'price' ? v > prev : null;
      const big = (metric === 'bsr' && Math.abs(v - prev) / prev > 0.15) || (metric === 'price' && Math.abs(v - prev) / prev > 0.10);
      cls = better == null ? 'chg' : better ? (big ? 'up2' : 'up1') : (big ? 'dn2' : 'dn1');
    }
    const txt = metric === 'rating' ? Number(v).toFixed(1) : metric === 'price' ? Number(v).toFixed(2) : fmt(v);
    return `<td class="c ${cls}">${txt}</td>`;
  };
  const line = (r, metric) => {
    const s = rows[r.asin]?.[metric] || {};
    let prev = null;
    const tds = dates.map((x) => { let v = s[x]; if (metric === 'price') v = pnum(v); const h = cell(metric, v, prev); if (v != null) prev = v; return h; }).join('');
    const title = r.title || rows[r.asin]?.title || '';
    return `<tr data-asin="${esc(r.asin)}"${r.our || ours.includes(r) ? ' class="ours"' : ''}><td><a class="mono" href="${dom(C)}/dp/${esc(r.asin)}" target="_blank" rel="noopener">${esc(r.asin)}</a></td><td class="${ours.includes(r) ? 'ourb' : ''}">${esc(r.brand || (ours.includes(r) ? 'Merino.tech' : '—'))}</td><td>${C}</td><td class="sub ttl" title="${esc(title)}">${esc(title)}</td>${tds}</tr>`;
  };
  const head = `<tr><th>ASIN</th><th>Бренд</th><th>Стр.</th><th>Название</th>${dd.map((x) => `<th class="c">${x}</th>`).join('')}</tr>`;
  const block = (label, metric) => `<tr class="blk"><td colspan="${4 + dates.length}">${label}</td></tr>`
    + ours.map((r) => line(r, metric)).join('')
    + (comps.length ? `<tr class="sep"><td colspan="${4 + dates.length}">— конкуренты —</td></tr>` + comps.map((r) => line(r, metric)).join('') : '');
  $('s-body').innerHTML = `<section class="card"><div class="card-head"><h2>${esc(g.name)} · ${C} · ${all.length} ASIN</h2>${viewRadio()}<span class="sp"></span>
      <label class="sel">Дней <select id="gd-days">${[8, 14, 30].map((n) => `<option ${n === (S.gdays || 8) ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
      <button class="btn" id="g-ren">Переименовать группу</button><button class="btn" id="o-add">＋ Наш ASIN</button><button class="btn primary" id="c-add2">＋ Конкурент</button></div><div id="o-form"></div>
    <div class="tblwrap"><table class="tbl sheet"><thead>${head}</thead><tbody><tr class="ghead"><td colspan="${4 + dates.length}">▸ ${esc(g.name)} <span>· ${C} · ${all.length} ASIN</span></td></tr>${block('BSR', 'bsr')}${block('Оценки', 'reviews')}${block('Рейтинг', 'rating')}${block('Цена', 'price')}</tbody></table></div>
    <div class="sub pad legend">BSR: зелёный — позиция выросла (номер меньше), красный — просела, яркий — сдвиг больше 15%. Оценки: зелёный — прибавились. Рейтинг: по логике Amazon (≥4.5 зелёный, 4.3–4.4 жёлтый, ≤4.2 красный). Цена: красный — снизили цену (яркий — больше 10%), зелёный — подняли. Голубым — наши позиции, они наверху группы.</div></section>`;
  $('gd-days').onchange = (e) => { S.gdays = Number(e.target.value); S.dd = null; RENDER.competitors(S.data); };
  bindGroupTop(C, g);
}
async function compForm({ country, grp, old }) {
  const top = $('s-top');
  const countries = ['US', 'CA', 'UK', 'DE', 'FR', 'IT', 'ES'];
  top.innerHTML = `<section class="card cform"><div class="card-head"><h2>${old ? 'Заменить ' + esc(old) : 'Добавить конкурента'}</h2></div>
    <div class="frow"><label class="sel">Страна <select id="cf-c" ${old ? 'disabled' : ''}>${countries.map((c) => `<option ${c === country ? 'selected' : ''}>${c}</option>`).join('')}</select></label>
    <label class="sel">Группа <select id="cf-g"><option value="">загрузка…</option></select></label><input id="cf-n" placeholder="Название новой группы" hidden maxlength="60"></div>
    <textarea id="cf-l" rows="3" placeholder="Вставьте ссылку на товар Amazon — страна определится сама. Можно несколько, по одной на строку"></textarea>
    <div class="frow"><button class="btn primary" id="cf-ok">${old ? 'Заменить' : 'Добавить'}</button><button class="btn" id="cf-x">Отмена</button><span class="sub" id="cf-msg">${old ? 'новый встанет в ту же группу, старый перестанет собираться' : 'цифры появятся после следующего сбора'}</span></div></section>`;
  const loadG = async () => {
    const c = $('cf-c').value; const g = await api('/api/comp/groups?country=' + c); const groups = g.groups;
    $('cf-g').innerHTML = '<option value="">— выберите группу —</option>' + groups.concat(g.extra || []).map((x) => `<option ${x === grp ? 'selected' : ''}>${esc(x)}</option>`).join('') + '<option value="__new">＋ новая группа…</option>';
  };
  $('cf-c').onchange = loadG; await loadG();
  $('cf-g').onchange = () => { $('cf-n').hidden = $('cf-g').value !== '__new'; if (!$('cf-n').hidden) $('cf-n').focus(); };
  // Страна — по ссылке: amazon.co.uk → UK и т. д.
  const DOM2C = { 'com': 'US', 'ca': 'CA', 'co.uk': 'UK', 'de': 'DE', 'fr': 'FR', 'it': 'IT', 'es': 'ES' };
  $('cf-l').oninput = async () => {
    const found = [...new Set([...$('cf-l').value.matchAll(/amazon\.([a-z.]+?)\//gi)].map((m) => DOM2C[m[1].toLowerCase()]).filter(Boolean))];
    if (found.length === 1 && !old && $('cf-c').value !== found[0]) { grp = $('cf-g').value; $('cf-c').value = found[0]; await loadG(); $('cf-msg').textContent = `страна по ссылке: ${found[0]} — выберите группу`; }
    else if (found.length > 1) $('cf-msg').innerHTML = `<span class="down">ссылки на разные страны (${found.join(', ')}) — добавляйте по одной стране</span>`;
  };
  $('cf-x').onclick = () => { top.innerHTML = ''; };
  $('cf-ok').onclick = async () => {
    const body = { country: $('cf-c').value, grp: $('cf-g').value === '__new' ? $('cf-n').value.trim() : $('cf-g').value, links: $('cf-l').value, asin: old };
    $('cf-msg').textContent = 'сохраняю…';
    const r = await fetch('/api/comp/' + (old ? 'replace' : 'add'), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { $('cf-msg').innerHTML = `<span class="down">${esc(j.error || 'ошибка')}</span>`.replace(/\n/g, '<br>'); return; }
    top.innerHTML = `<div class="done-note ok">Готово: ${esc((j.added || []).join(', '))}. Цифры появятся после следующего сбора.</div>`;
    S.data = await api(URL_OF.competitors); RENDER.competitors(S.data);
  };
  window.scrollTo(0, 0);
}
// ---------- Рейтинги: каталог наших ASIN по странам и магазинам (фильтры считает сервер) ----------
const RF = { market: '', store: '', kind: '', st: '', chg: '', flag: '', grp: '', q: '', page: 0, open: '' };
const rBadges = (p) => (p.returned ? ' <span class="tag-new bad" title="Плашка Amazon «Frequently returned item»: товар возвращают чаще, чем похожие">часто возвращают</span>' : '')
  + (p.choice ? ' <span class="tag-new" title="Плашка Amazon\'s Choice">Amazon\'s Choice</span>' : '')
  + (p.coupon ? ' <span class="tag-new good" title="На листинге есть купон">купон</span>' : '');
const ratingsUrl = () => '/api/ratings?' + ['market', 'store', 'kind', 'st', 'chg', 'flag', 'grp', 'q', 'page'].filter((k) => RF[k] !== '' && RF[k] !== 0).map((k) => k + '=' + encodeURIComponent(RF[k])).join('&');
const rfChips = (list, cur, dim) => list.map(([v, n, cnt]) => `<button class="chip ${cur === v ? 'on' : ''}${cnt === 0 && cur !== v ? ' zero' : ''}" data-rf="${dim}" data-v="${esc(v)}">${esc(n)}${cnt != null ? `<small>${fmt(cnt)}</small>` : ''}</button>`).join('');
const dm = (d) => (d ? d.slice(8, 10) + '.' + d.slice(5, 7) : '—');
const KIND = { child: 'Чайлд', parent: 'Парент' };
async function reloadRatings(keepFocus) {
  try { S.data = await api(ratingsUrl()); RENDER.ratings(S.data); } catch (e) { $('s-body').innerHTML = `<div class="empty">Не удалось загрузить: ${esc(e.message)}</div>`; }
  if (keepFocus) { const n = $('rf-q'); if (n) { n.focus(); n.setSelectionRange(n.value.length, n.value.length); } }
}
RENDER.ratings = (d) => {
  const t = d.tiles; const pct = (n) => (t.n ? Math.round((n / t.n) * 100) + '% позиций' : '');
  $('s-sub').textContent = d.all
    ? `все наши ASIN по странам и магазинам · ${d.collected ? 'сбор ' + new Date(d.collected).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Kyiv' }) : 'сбора ещё не было'}`
    : 'каталог ещё не загружен';
  if (!d.all) { $('s-filters').hidden = true; $('s-top').innerHTML = ''; $('s-pager').hidden = true; $('s-body').innerHTML = '<div class="empty">Список товаров ещё не загружен из Amazon. Он подтягивается ночью, перед сбором рейтингов.</div>'; return; }
  $('s-top').innerHTML = `<div class="tiles">`
    + tile('', 'Позиций', fmt(t.n), `чайлдов ${fmt(t.childs)} · парентов ${fmt(t.parents)}`)
    + tile('', 'Средний рейтинг', t.avg == null ? '—' : r2(t.avg), 'по позициям с рейтингом')
    + tile('ok', 'ОК · 4.5 и выше', fmt(t.ok), pct(t.ok))
    + tile('warn', 'Внимание · 4.3–4.4', fmt(t.warn), pct(t.warn))
    + tile('risk', 'Риск · 4.2 и ниже', fmt(t.risk), pct(t.risk))
    + tile('', 'Нет рейтинга', fmt(t.na), 'новые, без оценок или ещё не собраны')
    + `</div><section class="card" style="margin:14px 0"><div class="card-head"><h2>По странам</h2><span class="sub">нажмите страну, чтобы отфильтровать список ниже</span></div><div class="scroll">`
    + tbl('<th>Страна</th><th class="num">ASIN</th><th class="num">Ср. рейтинг</th><th class="num">≥4.5</th><th class="num">4.3–4.4</th><th class="num">≤4.2</th><th class="num">нет рейтинга</th><th class="num" title="У скольких позиций Amazon показал место в BSR">с BSR</th><th class="num" title="Плашка Amazon «Frequently returned item»">часто возвращают</th><th>Последний замер</th>',
      d.summary.map((x) => `<tr data-rf="market" data-v="${esc(x.market)}" title="Показать только ${esc(x.market)}"${d.filter.market === x.market ? ' class="ours"' : ''}><td><b>${esc(x.market)}</b></td><td class="num">${fmt(x.n)}</td><td class="num">${x.avg == null ? '—' : r2(x.avg)}</td><td class="num"><span class="pill ok">${fmt(x.ok)}</span></td><td class="num"><span class="pill warn">${fmt(x.warn)}</span></td><td class="num"><span class="pill risk">${fmt(x.risk)}</span></td><td class="num"><span class="pill na">${fmt(x.na)}</span></td><td class="num">${fmt(x.bsr)}</td><td class="num ${x.returned ? 'down' : ''}">${fmt(x.returned)}</td><td>${dm(x.last)}</td></tr>`).join(''))
    + '</div></section>';
  const f = d.filter; const mAll = d.summary.reduce((a, x) => a + x.n, 0); const kAll = (d.kinds.child || 0) + (d.kinds.parent || 0);
  const sAll = d.st.risk + d.st.warn + d.st.ok + d.st.na;
  const gSel = d.groups.length > 1 || f.grp ? `<label class="sel">Группа <select id="rf-grp"><option value="">все группы</option>${d.groups.map(([g, n]) => `<option value="${esc(g)}" ${f.grp === g ? 'selected' : ''}>${esc(g)} · ${fmt(n)}</option>`).join('')}</select></label>` : '';
  $('s-filters').hidden = false;
  $('s-filters').innerHTML = `<div class="frow"><input type="search" id="rf-q" placeholder="ASIN, парент или название" value="${esc(RF.q)}" style="min-width:260px"><span class="flabel">Тип</span><div class="chips">${rfChips([['', 'Все', kAll], ['child', 'Чайлды', d.kinds.child || 0], ['parent', 'Паренты', d.kinds.parent || 0]], f.kind, 'kind')}</div>${gSel}</div>`
    + `<div class="frow"><span class="flabel">Страна</span><div class="chips">${rfChips([['', 'Все', mAll]].concat(d.summary.map((x) => [x.market, x.market, x.n])), f.market, 'market')}</div></div>`
    + `<div class="frow"><span class="flabel">Магазин</span><div class="chips">${rfChips([['', 'Все', null]].concat(d.stores.map(([n, c]) => [n, n, c])), f.store, 'store')}</div></div>`
    + `<div class="frow"><span class="flabel">Сейчас</span><div class="chips">${rfChips([['', 'Все', sAll], ['risk', 'Риск ≤4.2', d.st.risk], ['warn', 'Внимание 4.3–4.4', d.st.warn], ['ok', 'Норма ≥4.5', d.st.ok], ['na', 'Нет рейтинга', d.st.na]], f.st, 'st')}</div>`
    + `<span class="flabel">Изменение</span><div class="chips">${rfChips([['', 'Любое', null], ['down', 'Упал за 7 дн', d.chg.down], ['reviews', 'Пришли оценки', d.chg.reviews], ['new', 'Новые ASIN', d.chg.new]], f.chg, 'chg')}</div></div>`
    + `<div class="frow"><span class="flabel">Плашки</span><div class="chips">${rfChips([['', 'Все', null], ['returned', 'Часто возвращают', d.flags.returned], ['choice', 'Amazon\'s Choice', d.flags.choice], ['coupon', 'Купон', d.flags.coupon]], f.flag, 'flag')}</div></div>`;
  const row = (p) => `<tr data-rrow="${esc(p.market)}|${esc(p.asin)}" title="Показать замеры по дням"><td>${esc(p.market)}</td><td>${p.stores.map(esc).join('<br>') || '—'}</td>`
    + `<td><div class="who">${p.img ? `<img class="pic" src="${esc(p.img)}" alt="" loading="lazy">` : '<span class="pic"></span>'}<div><a href="${dom(p.market)}/dp/${esc(p.asin)}" target="_blank" rel="noopener" class="mono" title="Открыть на Amazon">${esc(p.asin)} ↗</a>${p.kind === 'parent' ? ' <span class="tag-new">парент</span>' : ''}${p.fresh ? ' <span class="tag-new">новый</span>' : ''}${rBadges(p) ? `<div class="badges">${rBadges(p)}</div>` : ''}${p.title ? `<div class="sub clip" title="${esc(p.title)}">${esc(p.title)}</div>` : ''}${p.parent || p.grp ? `<div class="sub clip">${p.parent ? `парент <a href="#" class="mono" data-rf="q" data-v="${esc(p.parent)}" title="Показать всё семейство">${esc(p.parent)}</a>` : ''}${p.parent && p.grp ? ' · ' : ''}${esc(p.grp || '')}</div>` : ''}</div></div></td>`
    + `<td class="num">${p.rating == null ? '<span class="pill na">—</span>' : pill(p.status, p.rating)}</td>`
    + `<td class="num ${p.d7 == null ? '' : p.d7 < 0 ? 'down' : p.d7 > 0 ? 'up' : ''}">${p.d7 == null ? '—' : (p.d7 > 0 ? '+' : '') + r2(p.d7)}</td>`
    + `<td class="num">${fmt(p.reviews)}${p.new7 ? ` <small class="${p.new7 > 0 ? 'up' : 'down'}" title="Новых оценок за 7 дней">${p.new7 > 0 ? '+' : ''}${fmt(p.new7)}</small>` : ''}</td>`
    + `<td class="num ${p.bad != null && p.bad >= 10 ? 'down' : ''}">${p.bad == null ? '—' : p.bad + '%'}</td>`
    + `<td class="num">${p.bsr == null ? '—' : '#' + fmt(p.bsr)}${p.bsr7 ? ` <small class="${p.bsr7 < 0 ? 'up' : 'down'}" title="Изменение места за 7 дней: ${p.bsr7 < 0 ? 'поднялись' : 'опустились'}">${p.bsr7 < 0 ? '▲' : '▼'}${fmt(Math.abs(p.bsr7))}</small>` : ''}</td>`
    + `<td class="num">${esc(p.price || '—')}${p.discount ? ` <small class="up">${esc(p.discount)}</small>` : ''}</td><td>${dm(p.d)}</td></tr>`
    + (RF.open === p.market + '|' + p.asin ? `<tr class="rhist"><td colspan="10" id="rhist-cell"><span class="skeleton">загрузка замеров</span></td></tr>` : '');
  const pager = d.pages > 1 ? `<div class="pager"><span>${fmt(d.page * 100 + 1)}–${fmt(Math.min(d.total, (d.page + 1) * 100))} из ${fmt(d.total)}</span><span class="sp"></span>${Array.from({ length: d.pages }, (_, i) => i).filter((i) => i < 3 || i > d.pages - 3 || Math.abs(i - d.page) < 3).map((i) => `<button data-rf="page" data-v="${i}" class="${i === d.page ? 'on' : ''}">${i + 1}</button>`).join('')}</div>` : '';
  $('s-pager').hidden = true;
  $('s-body').innerHTML = `<div class="card-head"><h2>Список</h2><span class="sub">${fmt(d.total)} позиций · сначала те, у кого рейтинг упал, потом самые низкие</span></div>`
    + tbl('<th>Страна</th><th>Магазин</th><th>ASIN</th><th class="num">Рейтинг</th><th class="num" title="Изменение рейтинга за 7 дней">Δ 7 дн</th><th class="num" title="Всего оценок; рядом — сколько пришло за 7 дней">Оценок</th><th class="num" title="Доля оценок 1–2★">1–2★</th><th class="num" title="Место в основной категории; рядом — изменение за 7 дней">BSR</th><th class="num">Цена</th><th>Замер</th>',
      d.rows.map(row).join(''), 'tight') + pager;
  const qi = $('rf-q'); let tm = null;
  if (qi) qi.oninput = (e) => { clearTimeout(tm); tm = setTimeout(() => { RF.q = e.target.value.trim(); RF.page = 0; reloadRatings(true); }, 350); };
  const gs = $('rf-grp'); if (gs) gs.onchange = (e) => { RF.grp = e.target.value; RF.page = 0; reloadRatings(); };
  if (RF.open) {
    const [m, a] = RF.open.split('|');
    api(`/api/ratings/history?market=${encodeURIComponent(m)}&asin=${encodeURIComponent(a)}`).then((h) => {
      const c = $('rhist-cell'); if (!c) return;
      c.innerHTML = h.rows.length ? `<div class="sub" style="margin-bottom:6px">Замеры ${esc(a)} на рынке ${esc(m)} по дням, последние сверху</div>` + tbl('<th>Дата</th><th class="num">Рейтинг</th><th class="num">Оценок</th><th class="num">BSR</th><th class="num">Цена</th><th>Плашки</th><th>Источник</th>',
        h.rows.map((x) => `<tr><td>${dm(x.d)}</td><td class="num">${x.rating == null ? '—' : pill(status(x.rating), x.rating)}</td><td class="num">${fmt(x.reviews)}</td><td class="num">${x.bsr == null ? '—' : '#' + fmt(x.bsr)}</td><td class="num">${esc(x.price || '—')}${x.discount ? ` <small class="up">${esc(x.discount)}</small>` : ''}</td><td>${rBadges(x) || '—'}</td><td>${esc(x.source || '—')}</td></tr>`).join(''), 'mini')
        : 'Замеров по этой позиции ещё нет — появятся после ночного сбора.';
    }).catch(() => {});
  }
};
document.getElementById('view-sec').addEventListener('click', (e) => {
  if (S.key !== 'ratings') return;
  const b = e.target.closest('[data-rf]');
  if (b) {
    e.preventDefault(); const k = b.dataset.rf; const v = b.dataset.v;
    if (k === 'page') RF.page = Number(v); else { RF[k] = RF[k] === v && k !== 'q' ? '' : v; RF.page = 0; }
    RF.open = ''; reloadRatings(); if (k === 'page') window.scrollTo(0, 0); return;
  }
  if (e.target.closest('a')) return;
  const tr = e.target.closest('tr[data-rrow]');
  if (tr) { RF.open = RF.open === tr.dataset.rrow ? '' : tr.dataset.rrow; RENDER.ratings(S.data); }
});
const URL_OF = {
  ratings: '/api/ratings', ours: '/api/ours', competitors: '/api/comp', daily: '/api/s/daily', forecast: '/api/s/forecast', silent: '/api/s/silent', runs: '/api/s/runs', activity: '/api/s/activity' };
async function loadSec(key) {
  if (S.key !== key) Object.assign(S, { key, data: null, market: '', grp: '', q: '', page: 0, st: '', dir: '', sort: '' });
  $('s-title').textContent = SEC[key].title; $('s-how').textContent = SEC[key].how; $('s-top').innerHTML = ''; $('s-sub').textContent = 'загрузка…';
  $('s-filters').hidden = true; $('s-pager').hidden = true; $('s-body').innerHTML = '<div class="empty"><span class="skeleton">загрузка данных</span></div>';
  try { S.data = await api(key === 'ratings' ? ratingsUrl() : URL_OF[key] + (key === 'daily' ? '?days=' + S.days : key === 'ours' ? '?country=' + S.country : '')); if (key === 'runs') S.track = await api('/api/track'); RENDER[key](S.data); } catch (e) { $('s-body').innerHTML = `<div class="empty">Не удалось загрузить: ${esc(e.message)}</div>`; $('s-sub').textContent = ''; }
}
$('s-filters').addEventListener('click', (e) => {
  const cm = e.target.closest('[data-cmode]'); if (cm) { S.cmode = cm.dataset.cmode; S.page = 0; RENDER.competitors(S.data); return; }
  const gcn = e.target.closest('[data-gcn]'); if (gcn) { S.country = gcn.dataset.gcn; S.grp = ''; RENDER.competitors(S.data); return; }
  const ag = e.target.closest('[data-allg]'); if (ag) { S.allGroups = !S.allGroups; RENDER.competitors(S.data); return; }
  const gv = e.target.closest('[data-gview]'); if (gv) { S.gview = gv.dataset.gview; RENDER.competitors(S.data); return; }
  const gs = e.target.closest('[data-gsel]'); if (gs) { S.grp = gs.dataset.gsel; RENDER.competitors(S.data); return; }
  const oc = e.target.closest('[data-oc]');
  if (oc) { S.country = oc.dataset.oc; S.grp = ''; S.page = 0; loadSec('ours'); return; }
  const m = e.target.closest('[data-m]'); const g = e.target.closest('[data-g]'); const st = e.target.closest('[data-st]'); const dr = e.target.closest('[data-dir]');
  if (m) { S.market = m.dataset.m; S.grp = ''; } else if (g) S.grp = g.dataset.g; else if (st) S.st = st.dataset.st; else if (dr) S.dir = dr.dataset.dir; else return;
  S.page = 0; RENDER[S.key](S.data);
});
$('s-body').addEventListener('click', (e) => {
  const tkc = e.target.closest('[data-tk]:not(a)'); if (tkc) { S.tk = tkc.dataset.tk; S.page = 0; RENDER.runs(S.data); return; }
  const mkc = S.key === 'runs' && e.target.closest('button[data-m]'); if (mkc) { S.market = mkc.dataset.m; S.page = 0; RENDER.runs(S.data); return; }
  const at = e.target.closest('[data-ta]');
  if (at) {
    e.preventDefault(); at.textContent = '…';
    fetch('/api/track/add', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ links: at.dataset.ta, market: at.dataset.tm, kind: at.dataset.tk }) })
      .then((r) => { at.outerHTML = r.ok ? '<span class="tag">в сборе</span>' : '<span class="down">ошибка</span>'; });
    return;
  }
  const trep = e.target.closest('[data-trep]'); if (trep) { e.preventDefault(); trackForm({ old: trep.dataset.trep, market: trep.dataset.tm }); return; }
  const tdel = e.target.closest('[data-tdel]');
  if (tdel) {
    e.preventDefault();
    if (tdel.dataset.sure !== '1') { tdel.dataset.sure = '1'; tdel.textContent = 'убрать?'; tdel.classList.add('down'); return; }
    fetch('/api/track/remove', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ asin: tdel.dataset.tdel }) })
      .then(async () => { S.track = await api('/api/track'); RENDER.runs(S.data); });
    return;
  }
  const gvb = e.target.closest('[data-gview]'); if (gvb) { S.gview = gvb.dataset.gview; RENDER.competitors(S.data); return; }
  const fo = e.target.closest('[data-fold]'); if (fo) { e.preventDefault(); S.oursOpen = !S.oursOpen; RENDER.competitors(S.data); return; }
  const om = e.target.closest('[data-omv]');
  if (om) {
    e.preventDefault(); const C = S.country || 'US';
    const names = [...new Set([...(S.ours?.rows || []).map((r) => r.grp), ...S.data.rows.filter((r) => r.market === C).map((r) => r.grp)].filter(Boolean))].sort();
    $('o-form').innerHTML = `<div class="cform pad"><div class="frow"><b>Перенести ${esc(om.dataset.omv)} в группу</b><select id="om-g">${names.map((n) => `<option ${n === S.grp ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select><button class="btn primary" id="om-ok">Перенести</button><button class="btn" id="om-x">Отмена</button></div></div>`;
    $('om-x').onclick = () => { $('o-form').innerHTML = ''; };
    $('om-ok').onclick = async () => { await post('/api/groups/ours/move', { country: C, grp: $('om-g').value, items: [{ asin: om.dataset.omv, kind: om.dataset.ok }] }); await reloadGroups(); };
    return;
  }
  const od = e.target.closest('[data-odel]');
  if (od) {
    e.preventDefault();
    if (od.dataset.sure !== '1') { od.dataset.sure = '1'; od.textContent = 'убрать?'; od.classList.add('down'); return; }
    post('/api/groups/ours/remove', { country: S.country || 'US', asin: od.dataset.odel }).then(reloadGroups);
    return;
  }
  const ge = e.target.closest('[data-ga]'); if (ge) { e.preventDefault(); groupForm({ items: [{ country: ge.dataset.gc, asin: ge.dataset.ga }], current: ge.dataset.gg, countries: [ge.dataset.gc] }); return; }
  const rep = e.target.closest('[data-rep]'); if (rep) { e.preventDefault(); compForm({ country: rep.dataset.cm, grp: rep.dataset.cg, old: rep.dataset.rep }); return; }
  const del = e.target.closest('[data-del]');
  if (del) {
    e.preventDefault();
    if (del.dataset.sure !== '1') { del.dataset.sure = '1'; del.textContent = 'убрать?'; del.classList.add('down'); return; }
    fetch('/api/comp/remove', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ country: del.dataset.cm, asin: del.dataset.del }) })
      .then(async () => { S.data = await api(URL_OF.competitors); RENDER.competitors(S.data); });
    return;
  }
  const pq = e.target.closest('[data-q]'); if (pq) { e.preventDefault(); S.q = pq.dataset.q; S.onlyChg = false; S.page = 0; RENDER[S.key](S.data); window.scrollTo(0, 0); return; }
  if (e.target.closest('a')) return; const tr = e.target.closest('tr[data-asin]'); if (tr) location.hash = 'asin/' + tr.dataset.asin;
});
$('s-pager').addEventListener('click', (e) => { const b = e.target.closest('[data-p]'); if (b) { S.page = Number(b.dataset.p); RENDER[S.key](S.data); window.scrollTo(0, 0); } });
const status = (r) => (r == null ? 'na' : r <= 4.24 ? 'risk' : r < 4.45 ? 'warn' : 'ok');

// ---------- маршрут ----------
function route() {
  const view = (location.hash || '#overview').slice(1);
  if (view.startsWith('asin/')) {
    document.querySelectorAll('[data-nav]').forEach((x) => x.classList.toggle('on', x.dataset.nav === (L.kind === 'parent' ? 'parents' : 'childs')));
    $('view-overview').hidden = true; $('view-list').hidden = true; $('view-sec').hidden = true; $('view-card').hidden = false;
    $('c-back').href = L.kind === 'parent' ? '#parents' : '#childs';
    window.scrollTo(0, 0); loadCard(view.slice(5)); return;
  }
  const v = ['overview', 'childs', 'parents'].concat(Object.keys(SEC)).includes(view) ? view : 'overview';
  document.querySelectorAll('[data-nav]').forEach((x) => x.classList.toggle('on', x.dataset.nav === v));
  fetch('/api/s/view', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ section: v }) }).catch(() => {});
  $('view-overview').hidden = v !== 'overview';
  $('view-list').hidden = !(v === 'childs' || v === 'parents');
  $('view-sec').hidden = !SEC[v];
  $('view-card').hidden = true;
  if (SEC[v]) { loadSec(v); return; }
  if (v === 'overview') loadOverview(); else if (L.kind === (v === 'parents' ? 'parent' : 'child') && L.rows.length) renderList(); else loadList(v === 'parents' ? 'parent' : 'child');
}
window.addEventListener('hashchange', route);
route();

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
let market = new URLSearchParams(location.search).get('market') || '';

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

async function load() {
  skeleton();
  try { render(await api('/api/overview' + (market ? '?market=' + encodeURIComponent(market) : ''))); }
  catch (e) { $('rows').innerHTML = `<tr><td colspan="8" class="empty">Не удалось загрузить: ${esc(e.message)}</td></tr>`; $('tiles').innerHTML = ''; }
}

$('markets').addEventListener('click', (e) => {
  const b = e.target.closest('button[data-m]');
  if (!b) return;
  market = b.dataset.m;
  history.replaceState(null, '', market ? '?market=' + encodeURIComponent(market) : '/');
  load();
});
api('/api/me').then((m) => { $('me').textContent = `${m.email} · v${m.version}`; }).catch(() => {});
load();

// Раздел «Рейтинги»: все наши ASIN по странам и магазинам. Список — каталог из витрины хаба (catalog_asins),
// рейтинг — ночной сбор по каждой стране отдельно (rating_daily: рынок × ASIN × день). Только чтение.
// Позиций тысячи, поэтому фильтры и страницы считает сервер; полный набор держится в памяти 5 минут.
const express = require('express');
const { query } = require('./db');
const { status } = require('./overview');
const { badShare } = require('./childs');

const TTL = 5 * 60 * 1000;
const PAGE = 100;
const r2 = (x) => (x == null ? null : Math.round(Number(x) * 100) / 100);
let CACHE = { at: 0, rows: [], collected: null };

async function groupsMap() {
  const map = new Map();
  try {
    const { rows } = await query(`SELECT DISTINCT ON (country, asin) country, asin, grp FROM scorecard.config_asins
      WHERE valid_from <= current_date AND (valid_to IS NULL OR valid_to >= current_date) ORDER BY country, asin, valid_from DESC`);
    for (const r of rows) map.set(`${r.country}|${r.asin}`, r.grp);
  } catch (e) { /* нет схемы scorecard — группы пустые */ }
  return map;
}

// Amazon иногда отдаёт цену как «£22.94 with 6 percent savings» — показываем цену, скидку отдельно
const PRICE_OFF = /^(.*?\d)\s+with\s+(\d+)\s*(?:percent|%).*$/i;
const cleanPrice = (p) => (p ? String(p).replace(PRICE_OFF, '$1') : p);
const offOf = (p) => { const m = p && String(p).match(PRICE_OFF); return m ? `-${m[2]}%` : null; };
const bool = (v) => (v == null ? null : v === true || v === 'true');

// строка базы → строка раздела
function shape(r, today, grp) {
  const rating = r.rating == null ? null : Number(r.rating);
  const fresh = r.first_seen ? (today - new Date(r.first_seen)) / 864e5 <= 7 : false;
  const d7 = rating != null && r.rating_7d != null ? r2(rating - Number(r.rating_7d)) : null;
  return {
    market: r.market, asin: r.asin, kind: r.kind, parent: r.parent_asin, title: r.title, img: r.image_url,
    stores: r.stores ? String(r.stores).split(' · ') : [],
    grp: grp.get(`${r.market}|${r.asin}`) || (r.parent_asin && grp.get(`${r.market}|${r.parent_asin}`)) || null,
    rating, status: status(rating), reviews: r.review_count,
    d7, new7: r.review_count != null && r.reviews_7d != null ? r.review_count - r.reviews_7d : null,
    bad: badShare(r.histogram_json), bsr: r.bsr_num, price: cleanPrice(r.price), source: r.source, d: r.d, fresh,
    // изменение места в BSR за 7 дней: минус — поднялись (место стало меньше)
    bsr7: r.bsr_num != null && r.bsr_7d != null ? r.bsr_num - r.bsr_7d : null,
    returned: r.often_returned === true, choice: r.amazon_choice === true, coupon: r.coupon === true,
    discount: r.discount || offOf(r.price), deal: r.deal_info && r.deal_info !== 'Coupon' ? r.deal_info : null,
  };
}

async function load(force = false) {
  if (!force && Date.now() - CACHE.at < TTL) return CACHE;
  let rows = [];
  try {
    rows = (await query(`
      SELECT c.market, c.asin, c.kind, c.parent_asin, c.title, COALESCE(c.image_url, l.image_url) AS image_url, c.stores, c.first_seen,
        l.rating, COALESCE(l.review_count, a.review_count) AS review_count, l.histogram_json,
        COALESCE(a.bsr_num, l.bsr_num) AS bsr_num, COALESCE(a.price, l.price) AS price, COALESCE(l.source, a.source) AS source,
        to_char(COALESCE(a.d, l.d), 'YYYY-MM-DD') AS d, a.created_at, w.rating AS rating_7d, w.review_count AS reviews_7d, w.bsr_num AS bsr_7d,
        a.j->>'often_returned' AS often_returned, a.j->>'amazon_choice' AS amazon_choice, a.j->>'coupon' AS coupon,
        a.j->>'discount' AS discount, a.j->>'deal_info' AS deal_info
      FROM catalog_asins c
      LEFT JOIN LATERAL (SELECT r.d, r.review_count, r.bsr_num, r.price, r.source, r.created_at, to_jsonb(r) AS j FROM rating_daily r
        WHERE r.market = c.market AND r.asin = c.asin ORDER BY r.d DESC LIMIT 1) a ON true
      LEFT JOIN LATERAL (SELECT r.d, r.rating, r.review_count, r.histogram_json, r.bsr_num, r.price, r.source, NULL::text AS image_url
        FROM rating_daily r WHERE r.market = c.market AND r.asin = c.asin AND r.rating IS NOT NULL ORDER BY r.d DESC LIMIT 1) l ON true
      LEFT JOIN LATERAL (SELECT r.rating, r.review_count, r.bsr_num FROM rating_daily r
        WHERE r.market = c.market AND r.asin = c.asin AND r.rating IS NOT NULL AND r.d <= current_date - 7 ORDER BY r.d DESC LIMIT 1) w ON true
      WHERE c.active`)).rows;
  } catch (e) {
    if (e.code !== '42P01') throw e; // таблиц каталога ещё нет — раздел пустой
  }
  const grp = rows.length ? await groupsMap() : new Map();
  const today = new Date();
  let collected = null;
  for (const r of rows) if (r.created_at && (!collected || r.created_at > collected)) collected = r.created_at;
  for (const r of rows) for (const k of ['often_returned', 'amazon_choice', 'coupon']) r[k] = bool(r[k]);
  CACHE = { at: Date.now(), rows: rows.map((r) => shape(r, today, grp)), collected };
  return CACHE;
}

const up = (v) => String(v || '').trim().toUpperCase();
// один фильтр; имя — какое измерение пропустить (для счётчиков на чипах этого же измерения)
function match(r, f, skip) {
  if (skip !== 'market' && f.market && r.market !== f.market) return false;
  if (skip !== 'store' && f.store && !r.stores.includes(f.store)) return false;
  if (skip !== 'kind' && f.kind && r.kind !== f.kind) return false;
  if (skip !== 'st' && f.st && r.status !== f.st) return false;
  if (skip !== 'grp' && f.grp && (r.grp || '— без группы') !== f.grp) return false;
  if (skip !== 'chg' && f.chg) {
    if (f.chg === 'down' && !(r.d7 != null && r.d7 < 0)) return false;
    if (f.chg === 'new' && !r.fresh) return false;
    if (f.chg === 'reviews' && !(r.new7 != null && r.new7 > 0)) return false;
  }
  if (skip !== 'flag' && f.flag && !r[f.flag]) return false;
  if (f.q) {
    const hay = `${r.asin} ${r.parent || ''} ${r.title || ''}`.toUpperCase();
    if (!hay.includes(f.q)) return false;
  }
  return true;
}

function count(rows, key) {
  const c = new Map();
  for (const r of rows) for (const k of [].concat(key(r))) c.set(k, (c.get(k) || 0) + 1);
  return c;
}

// сначала падающие, потом самые низкие; без рейтинга — в конце
function order(a, b) {
  const da = a.d7 != null && a.d7 < 0 ? a.d7 : 0; const db = b.d7 != null && b.d7 < 0 ? b.d7 : 0;
  if (da !== db) return da - db;
  if ((a.rating == null) !== (b.rating == null)) return a.rating == null ? 1 : -1;
  if (a.rating !== b.rating) return a.rating - b.rating;
  return a.market.localeCompare(b.market) || a.asin.localeCompare(b.asin);
}

function summary(rows) {
  const by = new Map();
  for (const r of rows) {
    const s = by.get(r.market) || { market: r.market, n: 0, sum: 0, rated: 0, ok: 0, warn: 0, risk: 0, na: 0, last: null, bsr: 0, returned: 0 };
    s.n += 1; s[r.status] += 1;
    if (r.rating != null) { s.sum += r.rating; s.rated += 1; }
    if (r.bsr != null) s.bsr += 1;
    if (r.returned) s.returned += 1;
    if (r.d && (!s.last || r.d > s.last)) s.last = r.d;
    by.set(r.market, s);
  }
  return [...by.values()].sort((a, b) => b.n - a.n).map((s) => ({
    market: s.market, n: s.n, avg: s.rated ? r2(s.sum / s.rated) : null, ok: s.ok, warn: s.warn, risk: s.risk, na: s.na, last: s.last, bsr: s.bsr, returned: s.returned }));
}

function view(all, q) {
  const f = { market: up(q.market), store: String(q.store || '').trim(), kind: ['child', 'parent'].includes(q.kind) ? q.kind : '',
    st: ['risk', 'warn', 'ok', 'na'].includes(q.st) ? q.st : '', chg: ['down', 'new', 'reviews'].includes(q.chg) ? q.chg : '',
    flag: ['returned', 'choice', 'coupon'].includes(q.flag) ? q.flag : '',
    grp: String(q.grp || '').trim(), q: up(q.q).slice(0, 60) };
  const sel = all.filter((r) => match(r, f));
  const facet = (skip) => all.filter((r) => match(r, f, skip));
  const stc = count(facet('st'), (r) => r.status);
  const chgBase = facet('chg'); const flagBase = facet('flag');
  const page = Math.max(0, Number(q.page) || 0);
  const pages = Math.max(1, Math.ceil(sel.length / PAGE));
  const p = Math.min(page, pages - 1);
  const rated = sel.filter((r) => r.rating != null);
  return {
    filter: f, total: sel.length, all: all.length, page: p, pages,
    tiles: { n: sel.length, childs: sel.filter((r) => r.kind === 'child').length, parents: sel.filter((r) => r.kind === 'parent').length,
      avg: rated.length ? r2(rated.reduce((a, r) => a + r.rating, 0) / rated.length) : null,
      ok: sel.filter((r) => r.status === 'ok').length, warn: sel.filter((r) => r.status === 'warn').length,
      risk: sel.filter((r) => r.status === 'risk').length, na: sel.filter((r) => r.status === 'na').length },
    summary: summary(facet('market')),
    stores: (() => { const cur = count(facet('store'), (r) => r.stores); return [...count(all, (r) => r.stores)].sort((a, b) => b[1] - a[1]).map(([n]) => [n, cur.get(n) || 0]); })(),
    kinds: Object.fromEntries(count(facet('kind'), (r) => r.kind)),
    st: { risk: stc.get('risk') || 0, warn: stc.get('warn') || 0, ok: stc.get('ok') || 0, na: stc.get('na') || 0 },
    chg: { down: chgBase.filter((r) => r.d7 != null && r.d7 < 0).length, new: chgBase.filter((r) => r.fresh).length,
      reviews: chgBase.filter((r) => r.new7 != null && r.new7 > 0).length },
    flags: { returned: flagBase.filter((r) => r.returned).length, choice: flagBase.filter((r) => r.choice).length, coupon: flagBase.filter((r) => r.coupon).length },
    groups: [...count(facet('grp'), (r) => r.grp || '— без группы')].sort((a, b) => (a[0][0] === '—') - (b[0][0] === '—') || b[1] - a[1]),
    rows: [...sel].sort(order).slice(p * PAGE, (p + 1) * PAGE),
  };
}

const router = express.Router();
// история позиции по дням — для строки, раскрытой в списке
router.get('/history', async (req, res, next) => {
  try {
    const m = up(req.query.market); const a = up(req.query.asin).slice(0, 10);
    let rows = [];
    try {
      rows = (await query(`SELECT to_char(d, 'YYYY-MM-DD') AS d, rating::float AS rating, review_count AS reviews, bsr_num AS bsr, price, source, to_jsonb(rating_daily) AS j
        FROM rating_daily WHERE market = $1 AND asin = $2 AND d >= current_date - 60 ORDER BY d DESC`, [m, a])).rows;
    } catch (e) { if (e.code !== '42P01') throw e; }
    rows = rows.map(({ j, ...x }) => ({ ...x, price: cleanPrice(x.price), returned: j.often_returned === true, choice: j.amazon_choice === true,
      coupon: j.coupon === true, discount: j.discount || offOf(x.price) }));
    res.json({ market: m, asin: a, rows });
  } catch (e) { next(e); }
});
router.get('/', async (req, res, next) => {
  try {
    const c = await load();
    res.json({ collected: c.collected, ...view(c.rows, req.query) });
  } catch (e) { next(e); }
});

module.exports = { router, view, shape, order, match, load };

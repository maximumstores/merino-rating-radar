// Раздел «Обзор»: плитки по портфелю и проблемные чайлды. Только чтение таблиц Rating Radar (схема public).
const express = require('express');
const { query } = require('./db');

// Пороги как у Amazon: ≥4.5 ОК · 4.3–4.4 внимание · ≤4.2 риск (рейтинг хранится с двумя знаками)
const status = (r) => (r == null ? 'na' : r <= 4.24 ? 'risk' : r < 4.45 ? 'warn' : 'ok');

// Наши позиции: без конкурентов; страна — из словаря, иначе из источника замера
const BASE = `
  FROM asin_latest l
  LEFT JOIN asin_dictionary d ON d.asin = l.asin
  WHERE length(l.asin) = 10 AND l.asin NOT IN (SELECT asin FROM competitors WHERE asin IS NOT NULL)`;
const MARKET = `upper(COALESCE(NULLIF(d.market, ''), NULLIF(NULLIF(l.source, ''), 'none'), '—'))`;

function filter(market) {
  if (!market) return { sql: '', params: [] };
  return { sql: ` AND ${MARKET} = $1`, params: [String(market).toUpperCase()] };
}

async function tiles(market) {
  const f = filter(market);
  const t = (await query(`
    SELECT count(*)::int AS total,
      round(avg(l.rating)::numeric, 2)::float AS avg_rating,
      round((sum(l.rating * l.review_count) / NULLIF(sum(l.review_count) FILTER (WHERE l.rating IS NOT NULL), 0))::numeric, 2)::float AS wavg,
      count(*) FILTER (WHERE l.rating >= 4.45)::int AS ok,
      count(*) FILTER (WHERE l.rating > 4.24 AND l.rating < 4.45)::int AS warn,
      count(*) FILTER (WHERE l.rating <= 4.24)::int AS risk,
      count(*) FILTER (WHERE l.rating IS NULL)::int AS na,
      COALESCE(sum(l.review_count), 0)::bigint AS reviews,
      COALESCE(sum(l.review_count - l.prev_review_count) FILTER (WHERE l.prev_review_count IS NOT NULL), 0)::bigint AS reviews_delta
    ${BASE}${f.sql}`, f.params)).rows[0];
  const markets = (await query(`SELECT ${MARKET} AS m, count(*)::int AS n ${BASE} GROUP BY 1 ORDER BY 2 DESC`)).rows;
  return { ...t, reviews: Number(t.reviews), reviews_delta: Number(t.reviews_delta), markets };
}

async function lastRun() {
  // сбор идёт шардами: берём все строки за последний час
  const r = (await query(`
    WITH last AS (SELECT max(started_at) AS t FROM collection_runs)
    SELECT min(started_at) AS started_at, max(finished_at) AS finished_at,
      sum(asin_count)::int AS asins, sum(ok_count)::int AS ok
    FROM collection_runs, last WHERE started_at >= last.t - interval '1 hour'`)).rows[0];
  return r && r.started_at ? r : null;
}

async function problems(market, limit = 15) {
  const f = filter(market);
  const rows = (await query(`
    SELECT l.asin, l.rating::float AS rating, l.review_count, l.source, l.image_url, ${MARKET} AS market,
      d.parent_asin, COALESCE(NULLIF(d.subcategory, ''), NULLIF(d.category, ''), d.product_type) AS cat,
      (SELECT m.rating::float FROM asin_metrics m WHERE m.asin = l.asin AND m.rating IS NOT NULL
         AND m.created_at <= now() - interval '7 days' ORDER BY m.created_at DESC LIMIT 1) AS rating_7d,
      f.forecast::float AS forecast
    ${BASE.replace('LEFT JOIN asin_dictionary d ON d.asin = l.asin', 'LEFT JOIN asin_dictionary d ON d.asin = l.asin LEFT JOIN asin_forecast f ON f.asin = l.asin')}
      AND l.rating IS NOT NULL AND l.rating < 4.45${f.sql}`, f.params)).rows;
  return rows.map((r) => ({
    asin: r.asin, rating: r.rating, status: status(r.rating), reviews: r.review_count, source: r.source, img: r.image_url,
    market: r.market, parent: r.parent_asin, cat: r.cat,
    d7: r.rating_7d != null ? Math.round((r.rating - r.rating_7d) * 100) / 100 : null,
    forecast: r.forecast != null ? Math.round(r.forecast * 100) / 100 : null,
  }))
    // сначала те, кто падает; среди равных — ниже рейтинг и больше отзывов
    .sort((a, b) => (a.d7 ?? 0) - (b.d7 ?? 0) || a.rating - b.rating || (b.reviews || 0) - (a.reviews || 0))
    .slice(0, limit);
}

// С 14.12 «Обзор» считается по каталогу — все наши чайлды из DataDoe, рейтинг ночного сбора по каждой стране
// (тот же набор, что в разделе «Рейтинги»). Старый список Radar — только если каталога ещё нет.
const ORDER_M = ['US', 'CA', 'UK', 'DE', 'FR', 'IT', 'ES'];
function fromCatalog(all, collected, market, limit = 15) {
  const kids = all.filter((r) => r.kind !== 'parent');
  const mk = market ? String(market).toUpperCase() : null;
  const rows = mk ? kids.filter((r) => r.market === mk) : kids;
  const rated = rows.filter((r) => r.rating != null);
  const revRated = rated.reduce((a, r) => a + (r.reviews || 0), 0);
  const n = {};
  for (const r of kids) n[r.market] = (n[r.market] || 0) + 1;
  const markets = Object.entries(n).map(([m, c]) => ({ m, n: c }))
    .sort((a, b) => (ORDER_M.indexOf(a.m) + 1 || 99) - (ORDER_M.indexOf(b.m) + 1 || 99));
  const tiles = {
    total: rows.length,
    avg_rating: rated.length ? Math.round((rated.reduce((a, r) => a + r.rating, 0) / rated.length) * 100) / 100 : null,
    wavg: revRated ? Math.round((rated.reduce((a, r) => a + r.rating * (r.reviews || 0), 0) / revRated) * 100) / 100 : null,
    ok: rows.filter((r) => r.status === 'ok').length, warn: rows.filter((r) => r.status === 'warn').length,
    risk: rows.filter((r) => r.status === 'risk').length, na: rows.filter((r) => r.status === 'na').length,
    reviews: rows.reduce((a, r) => a + (r.reviews || 0), 0),
    reviews_delta: rows.reduce((a, r) => a + (r.new7 > 0 ? r.new7 : 0), 0), delta_days: 7, markets,
  };
  const run = collected ? { started_at: collected, asins: rows.length, ok: rated.length, catalog: true } : null;
  const problems = rated.filter((r) => r.rating < 4.45)
    .sort((a, b) => (a.d7 ?? 0) - (b.d7 ?? 0) || a.rating - b.rating || (b.reviews || 0) - (a.reviews || 0))
    .slice(0, limit)
    .map((r) => ({ asin: r.asin, rating: r.rating, status: r.status, reviews: r.reviews, source: r.source, img: r.img,
      market: r.market, parent: r.parent, stores: r.stores, grp: r.grp, d7: r.d7, new7: r.new7 }));
  return { tiles, run, problems, catalog: true };
}

const router = express.Router();
router.get('/', async (req, res, next) => {
  try {
    const market = req.query.market ? String(req.query.market) : null;
    const c = await require('./ratings').load();
    if (c.rows.length) return res.json(fromCatalog(c.rows, c.collected, market));
    const [t, run, p] = await Promise.all([tiles(market), lastRun(), problems(market)]);
    res.json({ tiles: t, run, problems: p });
  } catch (e) { next(e); }
});

module.exports = { router, status, fromCatalog };

// Разделы «Чайлды» и «Паренты»: весь портфель с рейтингом, изменением за 7 и 30 дней, новыми оценками,
// долей 1–2★, прогнозом и источником цифры. Только чтение таблиц Rating Radar.
const express = require('express');
const { query } = require('./db');
const { status } = require('./overview');

const MARKET = `upper(COALESCE(NULLIF(d.market, ''), NULLIF(NULLIF(l.source, ''), 'none'), '—'))`;
// вид позиции задаётся в Rating Radar (tracked_asins.kind); код в списке может быть со страной «B0…:US»
const IS_PARENT = `EXISTS (SELECT 1 FROM tracked_asins t WHERE left(t.asin, 10) = l.asin AND t.kind = 'parent')`;

function badShare(h) {
  if (!h || typeof h !== 'object') return null;
  const v = (k) => Number(h[k] ?? 0);
  const total = ['1', '2', '3', '4', '5'].reduce((a, k) => a + v(k), 0);
  return total ? Math.round(((v('1') + v('2')) / total) * 1000) / 10 : null;
}
const round2 = (x) => (x == null ? null : Math.round(x * 100) / 100);

async function list(kind) {
  const rows = (await query(`
    SELECT l.asin, l.rating::float AS rating, l.review_count, l.histogram_json, l.source, l.image_url, l.bsr_num,
      l.coupon, l.price, l.created_at, ${MARKET} AS market, d.parent_asin,
      COALESCE(NULLIF(d.subcategory, ''), NULLIF(d.category, ''), d.product_type) AS cat,
      w7.rating AS rating_7d, w7.review_count AS reviews_7d, w30.rating AS rating_30d,
      f.forecast::float AS forecast, f.days_to_risk::float AS days_to_risk
    FROM asin_latest l
    LEFT JOIN asin_dictionary d ON d.asin = l.asin
    LEFT JOIN asin_forecast f ON f.asin = l.asin
    LEFT JOIN LATERAL (SELECT m.rating::float AS rating, m.review_count FROM asin_metrics m
      WHERE m.asin = l.asin AND m.rating IS NOT NULL AND m.created_at <= now() - interval '7 days'
      ORDER BY m.created_at DESC LIMIT 1) w7 ON true
    LEFT JOIN LATERAL (SELECT m.rating::float AS rating FROM asin_metrics m
      WHERE m.asin = l.asin AND m.rating IS NOT NULL AND m.created_at <= now() - interval '30 days'
      ORDER BY m.created_at DESC LIMIT 1) w30 ON true
    WHERE length(l.asin) = 10
      AND l.asin NOT IN (SELECT asin FROM competitors WHERE asin IS NOT NULL)
      AND ${kind === 'parent' ? '' : 'NOT '}${IS_PARENT}`)).rows;
  return rows.map((r) => ({
    asin: r.asin, market: r.market, parent: r.parent_asin, cat: r.cat, img: r.image_url,
    rating: r.rating, status: status(r.rating), reviews: r.review_count,
    d7: r.rating != null && r.rating_7d != null ? round2(r.rating - r.rating_7d) : null,
    d30: r.rating != null && r.rating_30d != null ? round2(r.rating - r.rating_30d) : null,
    new7: r.review_count != null && r.reviews_7d != null ? r.review_count - r.reviews_7d : null,
    bad: badShare(r.histogram_json),
    forecast: round2(r.forecast), days_to_risk: r.days_to_risk != null ? Math.round(r.days_to_risk) : null,
    // сколько оценок 1★ выдержит до 4.0
    margin: r.rating != null && r.review_count != null && r.rating > 4 ? Math.floor((r.review_count * (r.rating - 4)) / 3) : null,
    bsr: r.bsr_num, coupon: r.coupon, price: r.price, source: r.source, updated: r.created_at,
  }));
}

async function card(asin) {
  const a = String(asin || '').toUpperCase().slice(0, 10);
  const r = (await query(`
    SELECT l.asin, l.rating::float AS rating, l.review_count, l.histogram_json, l.source, l.image_url, l.bsr, l.bsr_num,
      l.price, l.list_price, l.coupon, l.discount, l.deal_info, l.note, l.created_at, ${MARKET} AS market,
      d.parent_asin, COALESCE(NULLIF(d.subcategory, ''), NULLIF(d.category, ''), d.product_type) AS cat, d.brand,
      f.forecast::float AS forecast, f.days_to_risk::float AS days_to_risk
    FROM asin_latest l LEFT JOIN asin_dictionary d ON d.asin = l.asin LEFT JOIN asin_forecast f ON f.asin = l.asin
    WHERE l.asin = $1`, [a])).rows[0];
  if (!r) return null;
  // история по дням (последний замер дня), 120 дней
  const hist = (await query(`
    SELECT DISTINCT ON (d) d, rating, reviews, bsr FROM (
      SELECT to_char(created_at AT TIME ZONE 'Europe/Kyiv', 'YYYY-MM-DD') AS d, rating::float AS rating, review_count AS reviews, bsr_num AS bsr, created_at
      FROM asin_metrics WHERE asin = $1 AND created_at >= now() - interval '120 days') x
    ORDER BY d, created_at DESC`, [a])).rows;
  const siblings = r.parent_asin ? (await query(`
    SELECT l.asin, l.rating::float AS rating, l.review_count, l.source FROM asin_latest l JOIN asin_dictionary d ON d.asin = l.asin
    WHERE d.parent_asin = $1 AND l.asin <> $2 ORDER BY l.rating NULLS LAST LIMIT 12`, [r.parent_asin, a])).rows : [];
  return {
    asin: r.asin, market: r.market, parent: r.parent_asin, cat: r.cat, brand: r.brand, img: r.image_url,
    rating: r.rating, status: status(r.rating), reviews: r.review_count, hist: r.histogram_json, bad: badShare(r.histogram_json),
    margin: r.rating != null && r.review_count != null && r.rating > 4 ? Math.floor((r.review_count * (r.rating - 4)) / 3) : null,
    bsr: r.bsr, bsr_num: r.bsr_num, price: r.price, list_price: r.list_price, coupon: r.coupon, discount: r.discount, deal: r.deal_info,
    note: r.note, source: r.source, updated: r.created_at,
    forecast: round2(r.forecast), days_to_risk: r.days_to_risk != null ? Math.round(r.days_to_risk) : null,
    history: hist, siblings: siblings.map((x) => ({ asin: x.asin, rating: x.rating, status: status(x.rating), reviews: x.review_count, source: x.source })),
  };
}

const router = express.Router();
router.get('/:asin', async (req, res, next) => {
  try { const c = await card(req.params.asin); return c ? res.json(c) : res.status(404).json({ error: 'нет такого ASIN' }); } catch (e) { next(e); }
});
router.get('/', async (req, res, next) => {
  try { res.json({ rows: await list(req.query.kind === 'parent' ? 'parent' : 'child') }); } catch (e) { next(e); }
});
module.exports = { router, badShare };

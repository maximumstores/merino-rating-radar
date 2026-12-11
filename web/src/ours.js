// Наши товары по странам и группам + список того, что собирает Rating Radar по нашим.
// Состав групп — конфиг PPC Scorecard (scorecard.config_asins), который сам подтягивается из Google-таблиц стока:
// здесь только показываем и даём ссылку на таблицу, правят в таблице.
// Список сбора — tracked_asins + страна в asin_dictionary (таблицы Rating Radar): правим здесь, как в старом дашборде.
const express = require('express');
const { query } = require('./db');
const { status } = require('./overview');
const { parseLinks } = require('./comp');

const router = express.Router();
const wrap = (fn) => (req, res, next) => fn(req, res).catch(next);
const has = async (name) => Boolean((await query('SELECT to_regclass($1) AS t', [name])).rows[0].t);
const bad = (msg) => Object.assign(new Error(msg), { status: 400, public: true });
const who = (req) => req.user?.email || 'ratings';
const log = (req, what) => query('INSERT INTO page_views (email, section) VALUES ($1, $2)', [who(req), 'web:' + what]).catch(() => {});
const COUNTRIES = ['US', 'CA', 'UK', 'DE', 'FR', 'IT', 'ES'];

// ── Наши товары: страна → группы → ASIN (чайлды из конфига и вариации парентов)
router.get('/ours', wrap(async (req, res) => {
  const country = String(req.query.country || 'US').toUpperCase();
  if (!(await has('scorecard.config_asins'))) return res.json({ country, countries: [], rows: [], source: null });
  const counts = (await query(
    `SELECT country, count(DISTINCT asin)::int AS n FROM scorecard.config_asins
     WHERE valid_from <= current_date AND (valid_to IS NULL OR valid_to >= current_date) GROUP BY 1`)).rows;
  const parents = await has('scorecard.asin_parents');
  const rows = (await query(`
    WITH cfg AS (
      SELECT DISTINCT ON (asin, kind) asin, kind, grp FROM scorecard.config_asins
      WHERE country = $1 AND valid_from <= current_date AND (valid_to IS NULL OR valid_to >= current_date)
      ORDER BY asin, kind, valid_from DESC),
    allr AS (
      SELECT asin, kind, grp, NULL::text AS parent, true AS explicit FROM cfg
      ${parents ? `UNION ALL
      SELECT p.asin, 'child', cfg.grp, p.parent_asin, false FROM scorecard.asin_parents p JOIN cfg ON cfg.kind = 'parent' AND cfg.asin = p.parent_asin
      WHERE p.country = $1 AND NOT EXISTS (SELECT 1 FROM cfg c2 WHERE c2.asin = p.asin)` : ''})
    SELECT a.*, m.rating::float AS rating, m.review_count, m.bsr_num, m.image_url, m.created_at,
      (t.asin IS NOT NULL) AS tracked, t.kind AS tracked_kind
    FROM allr a
    LEFT JOIN LATERAL (SELECT rating, review_count, bsr_num, image_url, created_at FROM asin_metrics x
      WHERE x.asin = a.asin AND upper(x.source) = $1 AND x.rating IS NOT NULL ORDER BY x.created_at DESC LIMIT 1) m ON true
    LEFT JOIN tracked_asins t ON t.asin = a.asin
    ORDER BY a.grp, a.parent NULLS FIRST, a.asin`, [country])).rows;
  let source = null;
  if (await has('scorecard.config_sources')) {
    source = (await query('SELECT url, last_check, last_change, last_status FROM scorecard.config_sources WHERE country = $1', [country])).rows[0] || null;
  }
  res.json({
    country, source,
    countries: COUNTRIES.map((c) => ({ c, n: counts.find((x) => x.country === c)?.n || 0 })),
    rows: rows.map((r) => ({ asin: r.asin, market: country, kind: r.kind, grp: r.grp, parent: r.parent, explicit: r.explicit,
      img: r.image_url, rating: r.rating, status: status(r.rating), reviews: r.review_count, bsr: r.bsr_num, updated: r.created_at,
      tracked: r.tracked, tracked_kind: r.tracked_kind })),
  });
}));

// ── Список сбора по нашим (tracked_asins)
router.get('/track', wrap(async (_req, res) => {
  const rows = (await query(`
    SELECT t.asin, COALESCE(t.kind, 'child') AS kind, upper(NULLIF(d.market, '')) AS market, d.parent_asin AS parent,
      l.rating::float AS rating, l.created_at, l.image_url
    FROM tracked_asins t LEFT JOIN asin_dictionary d ON d.asin = t.asin LEFT JOIN asin_latest l ON l.asin = t.asin
    WHERE COALESCE(t.kind, 'child') <> 'competitor' ORDER BY 2, 3 NULLS LAST, 1`)).rows;
  res.json({ rows: rows.map((r) => ({ asin: r.asin, kind: r.kind, market: r.market || '—', parent: r.parent, img: r.image_url,
    rating: r.rating, status: status(r.rating), updated: r.created_at })) });
}));

async function setMarket(asin, market) {
  await query(
    `INSERT INTO asin_dictionary (asin, market, updated_at) VALUES ($1, $2, now())
     ON CONFLICT (asin) DO UPDATE SET market = EXCLUDED.market, updated_at = now()`, [asin, market]);
}
async function track({ links, kind, market }) {
  kind = kind === 'parent' ? 'parent' : 'child';
  market = String(market || '').toUpperCase();
  const { items, errors } = parseLinks(links, market || null);
  if (errors.length) throw bad(errors.join('\n'));
  if (!items.length) throw bad('Вставьте ссылку на наш товар Amazon или ASIN');
  for (const x of items) if (!x.country) throw bad(`${x.asin}: выберите страну или вставьте полную ссылку`);
  for (const x of items) {
    await query(`INSERT INTO tracked_asins (asin, kind) VALUES ($1, $2) ON CONFLICT (asin) DO UPDATE SET kind = EXCLUDED.kind`, [x.asin, kind]);
    await setMarket(x.asin, x.country);
  }
  return items.map((x) => x.asin);
}
router.post('/track/add', express.json(), wrap(async (req, res) => {
  const added = await track(req.body); log(req, 'track:add'); res.json({ ok: true, added });
}));
// Убрать из сбора: история замеров остаётся
router.post('/track/remove', express.json(), wrap(async (req, res) => {
  const asin = String(req.body.asin || '').toUpperCase();
  await query('DELETE FROM tracked_asins WHERE asin = $1', [asin]);
  log(req, 'track:remove'); res.json({ ok: true });
}));
// Заменить: новый встаёт с тем же типом и страной, старый перестаёт собираться (история остаётся)
router.post('/track/replace', express.json(), wrap(async (req, res) => {
  const old = String(req.body.asin || '').toUpperCase();
  const prev = (await query(`SELECT COALESCE(t.kind, 'child') AS kind, d.market, d.parent_asin FROM tracked_asins t
    LEFT JOIN asin_dictionary d ON d.asin = t.asin WHERE t.asin = $1`, [old])).rows[0];
  if (!prev) throw bad(`${old} не в списке сбора`);
  const added = await track({ links: req.body.links, kind: prev.kind, market: req.body.market || prev.market });
  if (prev.parent_asin) await query('UPDATE asin_dictionary SET parent_asin = COALESCE(NULLIF(parent_asin, \'\'), $2) WHERE asin = ANY($1)', [added, prev.parent_asin]);
  if (!added.includes(old)) await query('DELETE FROM tracked_asins WHERE asin = $1', [old]);
  log(req, 'track:replace'); res.json({ ok: true, added });
}));

module.exports = { router, COUNTRIES };

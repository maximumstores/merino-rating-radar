// «По группам»: наши ASIN группы + её конкуренты на одном экране, правка состава на месте.
// Наши = конфиг скоркарда (scorecard.config_asins, вариации парентов из asin_parents) с поправками Merino Ratings
// в public.our_groups (одна строка на страну+ASIN: своя группа или «убран»). Добавленное ставится в сбор (tracked_asins),
// убранное из сбора выпадает; история замеров остаётся. Конкуренты — общий список (comp.js).
const express = require('express');
const { query } = require('./db');
const { status } = require('./overview');
const { parseLinks } = require('./comp');

const router = express.Router();
const wrap = (fn) => (req, res, next) => fn(req, res).catch(next);
const has = async (name) => Boolean((await query('SELECT to_regclass($1) AS t', [name])).rows[0].t);
const bad = (msg) => Object.assign(new Error(msg), { status: 400, public: true });
const who = (req) => req.user?.email || 'ratings';
const log = (req, what) => query('INSERT INTO page_views (email, section) VALUES ($1, $2)', [who(req), 'web:groups:' + what]).catch(() => {});

let ready = false;
async function ensure() {
  if (ready) return;
  await query(`CREATE TABLE IF NOT EXISTS public.our_groups (
    market     text NOT NULL,
    asin       text NOT NULL,
    grp        text,
    kind       text NOT NULL DEFAULT 'child',
    added_by   text,
    added_at   timestamptz NOT NULL DEFAULT now(),
    removed_at timestamptz,
    removed_by text,
    PRIMARY KEY (market, asin))`);
  ready = true;
}

router.get('/ours', wrap(async (req, res) => {
  await ensure();
  const country = String(req.query.country || 'US').toUpperCase();
  const cfg = await has('scorecard.config_asins');
  const par = cfg && await has('scorecard.asin_parents');
  const rows = (await query(`
    WITH cfg AS (${cfg ? `SELECT DISTINCT ON (asin) asin, kind, grp FROM scorecard.config_asins
        WHERE country = $1 AND valid_from <= current_date AND (valid_to IS NULL OR valid_to >= current_date)
        ORDER BY asin, (kind = 'child') DESC, valid_from DESC` : `SELECT NULL::text asin, NULL::text kind, NULL::text grp WHERE false`}),
    base AS (
      SELECT asin, kind, grp, NULL::text AS parent, 'config' AS src FROM cfg
      ${par ? `UNION ALL SELECT p.asin, 'child', cfg.grp, p.parent_asin, 'config' FROM scorecard.asin_parents p
        JOIN cfg ON cfg.kind = 'parent' AND cfg.asin = p.parent_asin
        WHERE p.country = $1 AND NOT EXISTS (SELECT 1 FROM cfg c2 WHERE c2.asin = p.asin)` : ''}),
    eff AS (
      SELECT b.asin, b.kind, COALESCE(o.grp, b.grp) AS grp, b.parent, CASE WHEN o.asin IS NULL THEN b.src ELSE 'ratings' END AS src
      FROM base b LEFT JOIN public.our_groups o ON o.market = $1 AND o.asin = b.asin
      WHERE o.removed_at IS NULL
      UNION ALL
      SELECT o.asin, o.kind, o.grp, NULL, 'ratings' FROM public.our_groups o
      WHERE o.market = $1 AND o.removed_at IS NULL AND NOT EXISTS (SELECT 1 FROM base b WHERE b.asin = o.asin))
    SELECT e.*, m.rating::float AS rating, m.review_count, m.bsr_num, m.price, m.image_url, m.created_at,
      w.rating AS rating_7d, w.review_count AS reviews_7d, (t.asin IS NOT NULL) AS tracked
    FROM eff e
    LEFT JOIN LATERAL (SELECT * FROM asin_metrics x WHERE x.asin = e.asin AND upper(x.source) = $1 AND x.rating IS NOT NULL
      ORDER BY x.created_at DESC LIMIT 1) m ON true
    LEFT JOIN LATERAL (SELECT x.rating::float AS rating, x.review_count FROM asin_metrics x WHERE x.asin = e.asin AND upper(x.source) = $1
      AND x.rating IS NOT NULL AND x.created_at <= now() - interval '7 days' ORDER BY x.created_at DESC LIMIT 1) w ON true
    LEFT JOIN tracked_asins t ON t.asin = e.asin
    ORDER BY e.grp, e.parent NULLS FIRST, e.asin`, [country])).rows;
  const r2 = (x) => (x == null ? null : Math.round(Number(x) * 100) / 100);
  res.json({ country, rows: rows.map((r) => ({
    asin: r.asin, market: country, kind: r.kind, grp: r.grp, parent: r.parent, src: r.src, img: r.image_url,
    rating: r.rating, status: status(r.rating), reviews: r.review_count, bsr: r.bsr_num, price: r.price, updated: r.created_at, tracked: r.tracked,
    d7: r.rating != null && r.rating_7d != null ? r2(r.rating - r.rating_7d) : null,
    new7: r.review_count != null && r.reviews_7d != null ? r.review_count - r.reviews_7d : null,
  })) });
}));

async function setOurs({ country, asin, grp, kind, user }) {
  await query(`INSERT INTO public.our_groups (market, asin, grp, kind, added_by) VALUES ($1,$2,$3,$4,$5)
    ON CONFLICT (market, asin) DO UPDATE SET grp = EXCLUDED.grp, kind = EXCLUDED.kind, removed_at = NULL, removed_by = NULL`,
  [country, asin, grp, kind, user]);
}
async function track(asin, kind, country) {
  await query(`INSERT INTO tracked_asins (asin, kind) VALUES ($1, $2) ON CONFLICT (asin) DO UPDATE SET kind = EXCLUDED.kind`, [asin, kind]);
  await query(`INSERT INTO asin_dictionary (asin, market, updated_at) VALUES ($1, $2, now())
    ON CONFLICT (asin) DO UPDATE SET market = COALESCE(NULLIF(asin_dictionary.market, ''), EXCLUDED.market), updated_at = now()`, [asin, country]);
}

// Добавить наши ASIN в группу (и в сбор)
router.post('/ours/add', express.json(), wrap(async (req, res) => {
  await ensure();
  const country = String(req.body.country || '').toUpperCase();
  const grp = String(req.body.grp || '').trim();
  const kind = req.body.kind === 'parent' ? 'parent' : 'child';
  if (!country) throw bad('Выберите страну');
  if (!grp) throw bad('Выберите или впишите группу');
  const { items, errors } = parseLinks(req.body.links, country);
  for (const x of items.filter((i) => i.country !== country)) errors.push(`${x.asin}: ссылка на ${x.country}, а выбрана страна ${country}`);
  if (await has('scorecard.competitors')) {
    const { rows } = await query(`SELECT asin FROM scorecard.competitors WHERE country=$1 AND asin = ANY($2) AND removed_at IS NULL`, [country, items.map((x) => x.asin)]);
    for (const r of rows) errors.push(`${r.asin}: он в конкурентах этой страны — сначала уберите его оттуда`);
  }
  if (errors.length) throw bad(errors.join('\n'));
  if (!items.length) throw bad('Вставьте ссылку на наш товар Amazon или ASIN');
  for (const x of items) { await setOurs({ country, asin: x.asin, grp, kind, user: who(req) }); await track(x.asin, kind, country); }
  log(req, 'add'); res.json({ ok: true, added: items.map((x) => x.asin) });
}));

// Перенести наши ASIN в другую группу (или переименовать группу — все её ASIN)
router.post('/ours/move', express.json(), wrap(async (req, res) => {
  await ensure();
  const country = String(req.body.country || '').toUpperCase();
  const grp = String(req.body.grp || '').trim();
  if (!grp || grp.length > 60) throw bad('Укажите группу (до 60 знаков)');
  const items = (req.body.items || []).slice(0, 2000).map((x) => ({ asin: String(x.asin || '').toUpperCase(), kind: x.kind === 'parent' ? 'parent' : 'child' }))
    .filter((x) => /^[A-Z0-9]{10}$/.test(x.asin));
  for (const x of items) await setOurs({ country, asin: x.asin, grp, kind: x.kind, user: who(req) });
  log(req, 'move'); res.json({ ok: true, n: items.length });
}));

// Убрать наш ASIN из группы и из сбора (история остаётся)
router.post('/ours/remove', express.json(), wrap(async (req, res) => {
  await ensure();
  const country = String(req.body.country || '').toUpperCase();
  const asin = String(req.body.asin || '').toUpperCase();
  await query(`INSERT INTO public.our_groups (market, asin, added_by, removed_at, removed_by) VALUES ($1,$2,$3,now(),$3)
    ON CONFLICT (market, asin) DO UPDATE SET removed_at = now(), removed_by = $3`, [country, asin, who(req)]);
  await query('DELETE FROM tracked_asins WHERE asin = $1', [asin]);
  log(req, 'remove'); res.json({ ok: true });
}));

// По датам (как в шите): последний замер дня по каждому ASIN страны — BSR, оценки, рейтинг, цена
router.get('/dates', wrap(async (req, res) => {
  const country = String(req.query.country || 'US').toUpperCase();
  const days = Math.min(Math.max(Number(req.query.days) || 8, 3), 31);
  const asins = String(req.query.asins || '').toUpperCase().split(',').filter((a) => /^[A-Z0-9]{10}$/.test(a)).slice(0, 300);
  if (!asins.length) return res.json({ dates: [], rows: {} });
  const rows = (await query(`
    SELECT DISTINCT ON (x.asin, x.d) x.asin, x.d, x.bsr_num, x.review_count, x.rating::float AS rating, x.price, NULLIF(dic.title, '') AS title FROM (
      SELECT asin, to_char(created_at AT TIME ZONE 'Europe/Kyiv', 'YYYY-MM-DD') AS d, created_at, bsr_num, review_count, rating, price
      FROM asin_metrics WHERE asin = ANY($1) AND upper(source) = $2 AND created_at >= now() - ($3 || ' days')::interval) x
    LEFT JOIN asin_dictionary dic ON dic.asin = x.asin
    ORDER BY x.asin, x.d, x.created_at DESC`, [asins, country, String(days)])).rows;
  const dates = [...new Set(rows.map((r) => r.d))].sort().slice(-days);
  const out = {};
  for (const r of rows) {
    const o = out[r.asin] || (out[r.asin] = { bsr: {}, reviews: {}, rating: {}, price: {}, title: null });
    o.bsr[r.d] = r.bsr_num; o.reviews[r.d] = r.review_count; o.rating[r.d] = r.rating; o.price[r.d] = r.price;
    if (r.title) o.title = r.title;
  }
  res.json({ dates, rows: out });
}));

module.exports = { router };

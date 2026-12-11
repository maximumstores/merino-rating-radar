// Конкуренты: один список с PPC Scorecard.
// Список = конкуренты Rating Radar (public.competitors) + добавленные в скоркарде/здесь (scorecard.competitors),
// минус убранные (scorecard.competitors.removed_at). Правка пишет только в scorecard.competitors —
// ту же таблицу и по тем же правилам, что кнопки в скоркарде, поэтому оба тула показывают одно и то же,
// а сбор Rating Radar берёт актуальный список (убранные не собирает, новые — со следующего сбора).
const express = require('express');
const { query } = require('./db');
const { status } = require('./overview');

const r2 = (x) => (x == null ? null : Math.round(Number(x) * 100) / 100);
const router = express.Router();
const wrap = (fn) => (req, res, next) => fn(req, res).catch(next);
const has = async (name) => Boolean((await query('SELECT to_regclass($1) AS t', [name])).rows[0].t);

const DOMAINS = { com: 'US', ca: 'CA', 'co.uk': 'UK', de: 'DE', fr: 'FR', it: 'IT', es: 'ES', 'com.be': 'BE', nl: 'NL', 'com.mx': 'MX', 'co.jp': 'JP' };

// Ссылки или ASIN (через пробел, запятую, перенос) → [{asin, country}] и ошибки
function parseLinks(text, fallbackCountry) {
  const items = []; const errors = [];
  for (const raw of String(text || '').split(/[\s,;]+/).filter(Boolean)) {
    const m = raw.match(/amazon\.([a-z.]+?)\/(?:.*?\/)?(?:dp|gp\/product|gp\/aw\/d)\/([A-Z0-9]{10})/i);
    if (m) {
      const country = DOMAINS[m[1].toLowerCase()];
      if (!country) { errors.push(`${raw}: незнакомый сайт amazon.${m[1]}`); continue; }
      items.push({ asin: m[2].toUpperCase(), country });
    } else if (/^[A-Z0-9]{10}$/i.test(raw)) {
      items.push({ asin: raw.toUpperCase(), country: fallbackCountry });
    } else errors.push(`${raw}: не похоже на ссылку Amazon или ASIN`);
  }
  const seen = new Set();
  return { items: items.filter((x) => { const k = `${x.country}|${x.asin}`; if (seen.has(k)) return false; seen.add(k); return true; }), errors };
}

async function ourGroup(country, asin) {
  if (!(await has('scorecard.config_asins'))) return null;
  const { rows } = await query(
    `SELECT c.grp FROM scorecard.config_asins c WHERE c.country=$1 AND c.valid_from <= current_date AND (c.valid_to IS NULL OR c.valid_to >= current_date)
       AND (c.asin=$2 OR c.asin IN (SELECT parent_asin FROM scorecard.asin_parents WHERE country=$1 AND asin=$2)) LIMIT 1`, [country, asin]).catch(() => ({ rows: [] }));
  return rows[0]?.grp || null;
}

// Группы скоркарда по стране — для выбора при добавлении
router.get('/groups', wrap(async (req, res) => {
  const country = String(req.query.country || '').toUpperCase();
  if (!(await has('scorecard.config_groups'))) return res.json({ groups: [] });
  const { rows } = await query(
    `SELECT grp FROM scorecard.config_groups WHERE country=$1 AND active ORDER BY sort_order, grp`, [country]).catch(() => ({ rows: [] }));
  res.json({ groups: rows.map((r) => r.grp) });
}));

// Список с последними цифрами (замер этой страны) и изменением за 7 дней
router.get('/', wrap(async (_req, res) => {
  const sc = await has('scorecard.competitors');
  const rows = (await query(`
    WITH sc AS (${sc ? 'SELECT country, asin, grp, brand, note, added_by, removed_at FROM scorecard.competitors' : 'SELECT NULL::text country, NULL::text asin, NULL::text grp, NULL::text brand, NULL::text note, NULL::text added_by, NULL::timestamptz removed_at WHERE false'}),
    lst AS (
      SELECT upper(c.market) AS market, c.asin, NULLIF(c.comp_group, '') AS grp, NULLIF(c.brand, '') AS brand, NULLIF(c.title, '') AS title, 'radar' AS src, NULL::text AS added_by
      FROM competitors c WHERE c.market <> '' AND NOT EXISTS (SELECT 1 FROM sc WHERE sc.country = upper(c.market) AND sc.asin = c.asin)
      UNION ALL
      SELECT sc.country, sc.asin, COALESCE(sc.grp, NULLIF(c.comp_group, '')), COALESCE(NULLIF(sc.brand, ''), NULLIF(c.brand, '')), COALESCE(NULLIF(sc.note, ''), NULLIF(c.title, '')),
        CASE WHEN c.asin IS NULL THEN 'scorecard' ELSE 'both' END, sc.added_by
      FROM sc LEFT JOIN competitors c ON upper(c.market) = sc.country AND c.asin = sc.asin WHERE sc.removed_at IS NULL)
    SELECT lst.*, m.rating::float AS rating, m.review_count, m.bsr_num, m.price, COALESCE(m.image_url, l.image_url) AS image_url, m.created_at,
      w.rating AS rating_7d, w.review_count AS reviews_7d, w.bsr_num AS bsr_7d
    FROM lst
    LEFT JOIN asin_latest l ON l.asin = lst.asin
    LEFT JOIN LATERAL (SELECT * FROM asin_metrics m WHERE m.asin = lst.asin AND upper(m.source) = lst.market ORDER BY m.created_at DESC LIMIT 1) m ON true
    LEFT JOIN LATERAL (SELECT x.rating::float AS rating, x.review_count, x.bsr_num FROM asin_metrics x
      WHERE x.asin = lst.asin AND upper(x.source) = lst.market AND x.created_at <= now() - interval '7 days' ORDER BY x.created_at DESC LIMIT 1) w ON true
    ORDER BY 1, 3 NULLS LAST, m.bsr_num NULLS LAST`)).rows;
  res.json({ rows: rows.map((r) => ({
    asin: r.asin, market: r.market, grp: r.grp, brand: r.brand, title: r.title, img: r.image_url, src: r.src, added_by: r.added_by,
    rating: r.rating, status: status(r.rating), reviews: r.review_count, bsr: r.bsr_num, price: r.price, updated: r.created_at,
    d7: r.rating != null && r.rating_7d != null ? r2(r.rating - r.rating_7d) : null,
    new7: r.review_count != null && r.reviews_7d != null ? r.review_count - r.reviews_7d : null,
    bsr7: r.bsr_num != null && r.bsr_7d != null ? r.bsr_num - r.bsr_7d : null,
    collected: r.created_at != null,
  })) });
}));

async function add({ country, links, grp, user }) {
  country = String(country || '').toUpperCase();
  if (!country) throw bad('Выберите страну');
  if (!grp) throw bad('Выберите группу');
  const { items, errors } = parseLinks(links, country);
  for (const x of items.filter((i) => i.country !== country)) errors.push(`${x.asin}: ссылка на ${x.country}, а выбрана страна ${country}`);
  for (const x of items.filter((i) => i.country === country)) {
    const g = await ourGroup(country, x.asin);
    if (g) errors.push(`${x.asin}: это наш товар (группа ${g}), его не нужно добавлять`);
  }
  if (errors.length) throw bad(errors.join('\n'));
  if (!items.length) throw bad('Вставьте ссылку на товар Amazon, например https://www.amazon.com/dp/B0XXXXXXXX');
  for (const x of items) {
    await query(
      `INSERT INTO scorecard.competitors (country, asin, grp, added_by) VALUES ($1,$2,$3,$4)
       ON CONFLICT (country, asin) DO UPDATE SET grp = EXCLUDED.grp, removed_at = NULL, removed_by = NULL`, [country, x.asin, grp, user]);
  }
  return items.map((x) => x.asin);
}
async function remove({ country, asin, user }) {
  await query(
    `INSERT INTO scorecard.competitors (country, asin, added_by, removed_at, removed_by) VALUES ($1,$2,$3,now(),$3)
     ON CONFLICT (country, asin) DO UPDATE SET removed_at = now(), removed_by = $3`, [String(country).toUpperCase(), asin, user]);
}
const bad = (msg) => Object.assign(new Error(msg), { status: 400, public: true });
const who = (req) => req.user?.email || 'ratings';
const log = (req, what) => query('INSERT INTO page_views (email, section) VALUES ($1, $2)', [who(req), 'web:competitors:' + what]).catch(() => {});

router.post('/add', express.json(), wrap(async (req, res) => {
  const added = await add({ country: req.body.country, links: req.body.links, grp: req.body.grp, user: who(req) });
  log(req, 'add'); res.json({ ok: true, added });
}));
router.post('/remove', express.json(), wrap(async (req, res) => {
  await remove({ country: req.body.country, asin: String(req.body.asin || '').toUpperCase(), user: who(req) });
  log(req, 'remove'); res.json({ ok: true });
}));
// Заменить: новый встаёт в ту же группу, старый убирается (и перестаёт собираться)
router.post('/replace', express.json(), wrap(async (req, res) => {
  const country = String(req.body.country || '').toUpperCase(); const old = String(req.body.asin || '').toUpperCase();
  const added = await add({ country, links: req.body.links, grp: req.body.grp, user: who(req) });
  if (!added.includes(old)) await remove({ country, asin: old, user: who(req) });
  log(req, 'replace'); res.json({ ok: true, added });
}));

module.exports = { router, parseLinks };

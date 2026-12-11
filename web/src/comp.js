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

// Группа Rating Radar («Men LS», «Women Sets», «Neck gaiters») → группа скоркарда страны («Mens LS», «Women set», «Neck gaiter»).
// Нет такой в скоркарде — варианты одного названия склеиваются в самое частое написание.
const TOK = { womens: 'women', woman: 'women', w: 'women', wmn: 'women', mens: 'men', man: 'men', m: 'men', sets: 'set', socks: 'sock', pants: 'pant', gaiters: 'gaiter', zipper: 'zip' };
const norm = (s) => String(s || '').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean).map((t) => TOK[t] || t).join(' ');
async function scGroups() {
  const by = new Map();
  if (await has('scorecard.config_groups')) {
    const { rows } = await query('SELECT country, grp FROM scorecard.config_groups WHERE active').catch(() => ({ rows: [] }));
    for (const r of rows) (by.get(r.country) || by.set(r.country, []).get(r.country)).push(r.grp);
  }
  return by;
}
function canonGroups(rows, by) {
  const votes = new Map(); // norm → Map(spelling → n)
  for (const r of rows) if (r.grp) { const k = norm(r.grp); const m = votes.get(k) || votes.set(k, new Map()).get(k); m.set(r.grp, (m.get(r.grp) || 0) + 1); }
  const best = new Map([...votes].map(([k, m]) => [k, [...m].sort((x, y) => y[1] - x[1] || x[0].localeCompare(y[0]))[0][0]]));
  for (const r of rows) {
    if (!r.grp) continue;
    const k = norm(r.grp);
    r.raw_grp = r.grp;
    r.grp = (by.get(r.market) || []).find((g) => norm(g) === k) || best.get(k) || r.grp;
  }
  return rows;
}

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
  const ours = rows.map((r) => r.grp);
  const extra = (await query(`SELECT DISTINCT grp FROM scorecard.competitors WHERE country=$1 AND removed_at IS NULL AND grp IS NOT NULL`, [country]).catch(() => ({ rows: [] }))).rows
    .map((r) => r.grp).filter((g) => !ours.some((o) => norm(o) === norm(g)));
  res.json({ groups: ours, extra: [...new Set(extra)].sort() });
}));

// Список с последними цифрами (замер этой страны) и изменением за 7 дней
router.get('/', wrap(async (_req, res) => {
  const sc = await has('scorecard.competitors');
  const ci = await has('scorecard.competitor_info');
  const rows = (await query(`
    WITH sc AS (${sc ? 'SELECT country, asin, grp, brand, note, added_by, removed_at FROM scorecard.competitors' : 'SELECT NULL::text country, NULL::text asin, NULL::text grp, NULL::text brand, NULL::text note, NULL::text added_by, NULL::timestamptz removed_at WHERE false'}),
    lst AS (
      SELECT upper(c.market) AS market, c.asin, NULLIF(c.comp_group, '') AS grp, NULLIF(c.brand, '') AS brand, NULLIF(c.title, '') AS title, 'radar' AS src, NULL::text AS added_by
      FROM competitors c WHERE c.market <> '' AND NOT EXISTS (SELECT 1 FROM sc WHERE sc.country = upper(c.market) AND sc.asin = c.asin)
      UNION ALL
      SELECT sc.country, sc.asin, COALESCE(sc.grp, NULLIF(c.comp_group, '')), COALESCE(NULLIF(sc.brand, ''), NULLIF(c.brand, '')), COALESCE(NULLIF(sc.note, ''), NULLIF(c.title, '')),
        CASE WHEN c.asin IS NULL THEN 'scorecard' ELSE 'both' END, sc.added_by
      FROM sc LEFT JOIN competitors c ON upper(c.market) = sc.country AND c.asin = sc.asin WHERE sc.removed_at IS NULL)
    SELECT lst.*, ${ci ? 'ci.brand AS page_brand, ci.title AS page_title, ci.parent_asin AS page_parent,' : ''} m.rating::float AS rating, m.review_count, m.bsr_num, m.price, COALESCE(m.image_url, l.image_url) AS image_url, m.created_at,
      w.rating AS rating_7d, w.review_count AS reviews_7d, w.bsr_num AS bsr_7d
    FROM lst
    ${ci ? 'LEFT JOIN scorecard.competitor_info ci ON ci.country = lst.market AND ci.asin = lst.asin' : ''}
    LEFT JOIN asin_latest l ON l.asin = lst.asin
    LEFT JOIN LATERAL (SELECT * FROM asin_metrics m WHERE m.asin = lst.asin AND upper(m.source) = lst.market ORDER BY m.created_at DESC LIMIT 1) m ON true
    LEFT JOIN LATERAL (SELECT x.rating::float AS rating, x.review_count, x.bsr_num FROM asin_metrics x
      WHERE x.asin = lst.asin AND upper(x.source) = lst.market AND x.created_at <= now() - interval '7 days' ORDER BY x.created_at DESC LIMIT 1) w ON true
    ORDER BY 1, 3 NULLS LAST, m.bsr_num NULLS LAST`)).rows;
  canonGroups(rows, await scGroups());
  res.json({ rows: rows.map((r) => ({
    asin: r.asin, market: r.market, grp: r.grp, raw_grp: r.raw_grp || null, brand: r.brand || r.page_brand || null, title: r.title || r.page_title || null, parent: r.page_parent && r.page_parent !== r.asin ? r.page_parent : null, img: r.image_url, src: r.src, added_by: r.added_by,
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

// Сменить группу у конкурентов (один или вся группа): пишем группу в общий список, состав и сбор не меняются
router.post('/group', express.json(), wrap(async (req, res) => {
  const grp = String(req.body.grp || '').trim();
  if (!grp) throw bad('Укажите группу');
  if (grp.length > 60) throw bad('Слишком длинное название группы');
  const items = (Array.isArray(req.body.items) ? req.body.items : []).slice(0, 2000)
    .map((x) => ({ country: String(x.country || '').toUpperCase(), asin: String(x.asin || '').toUpperCase() }))
    .filter((x) => /^[A-Z]{2}$/.test(x.country) && /^[A-Z0-9]{10}$/.test(x.asin));
  if (!items.length) throw bad('Нет конкурентов для переноса');
  for (const x of items) {
    await query(
      `INSERT INTO scorecard.competitors (country, asin, grp, added_by) VALUES ($1,$2,$3,$4)
       ON CONFLICT (country, asin) DO UPDATE SET grp = EXCLUDED.grp`, [x.country, x.asin, grp, who(req)]);
  }
  log(req, 'group'); res.json({ ok: true, n: items.length });
}));

module.exports = { router, parseLinks, norm, canonGroups };

// Остальные разделы Merino Ratings: конкуренты, динамика по дням, прогноз, оценки без текста, сбор, активность.
// Только чтение таблиц Rating Radar, кроме журнала входов и просмотров (login_log, page_views — как в старом дашборде).
const express = require('express');
const { query } = require('./db');
const { status } = require('./overview');

const r2 = (x) => (x == null ? null : Math.round(Number(x) * 100) / 100);
const OURS = `length(l.asin) = 10 AND l.asin NOT IN (SELECT asin FROM competitors WHERE asin IS NOT NULL)`;
const MARKET = `upper(COALESCE(NULLIF(d.market, ''), NULLIF(NULLIF(l.source, ''), 'none'), '—'))`;
const router = express.Router();
const wrap = (fn) => (req, res, next) => fn(req, res).catch(next);

// Конкуренты: список Rating Radar + их последние цифры и изменение за 7 дней
router.get('/competitors', wrap(async (_req, res) => {
  const rows = (await query(`
    SELECT c.asin, upper(c.market) AS market, NULLIF(c.comp_group, '') AS grp, NULLIF(c.brand, '') AS brand, NULLIF(c.title, '') AS title,
      l.rating::float AS rating, l.review_count, l.bsr_num, l.price, l.image_url, l.created_at,
      w.rating AS rating_7d, w.review_count AS reviews_7d, w.bsr_num AS bsr_7d
    FROM competitors c
    LEFT JOIN asin_latest l ON l.asin = c.asin
    LEFT JOIN LATERAL (SELECT m.rating::float AS rating, m.review_count, m.bsr_num FROM asin_metrics m
      WHERE m.asin = c.asin AND m.created_at <= now() - interval '7 days' ORDER BY m.created_at DESC LIMIT 1) w ON true
    ORDER BY 2, 3 NULLS LAST, l.bsr_num NULLS LAST`)).rows;
  res.json({ rows: rows.map((r) => ({
    asin: r.asin, market: r.market, grp: r.grp, brand: r.brand, title: r.title, img: r.image_url,
    rating: r.rating, status: status(r.rating), reviews: r.review_count, bsr: r.bsr_num, price: r.price, updated: r.created_at,
    d7: r.rating != null && r.rating_7d != null ? r2(r.rating - r.rating_7d) : null,
    new7: r.review_count != null && r.reviews_7d != null ? r.review_count - r.reviews_7d : null,
    bsr7: r.bsr_num != null && r.bsr_7d != null ? r.bsr_num - r.bsr_7d : null,
  })) });
}));


// Товарные группы — из конфига скоркарда (scorecard.config_asins): ASIN или его парент → группа по стране.
// Нет доступа или таблицы — группы пустые, разделы работают без них.
let GRP = { at: 0, map: new Map() };
async function groups() {
  if (Date.now() - GRP.at < 10 * 60 * 1000) return GRP.map;
  const map = new Map();
  try {
    const { rows } = await query(`SELECT DISTINCT ON (country, asin) country, asin, grp FROM scorecard.config_asins
      WHERE valid_from <= current_date AND (valid_to IS NULL OR valid_to >= current_date) ORDER BY country, asin, valid_from DESC`);
    for (const r of rows) map.set(`${r.country}|${r.asin}`, r.grp);
  } catch (e) { /* нет схемы scorecard */ }
  GRP = { at: Date.now(), map };
  return map;
}
const withGrp = async (rows) => { const g = await groups(); for (const r of rows) r.grp = g.get(`${r.market}|${r.asin}`) || (r.parent && g.get(`${r.market}|${r.parent}`)) || null; return rows; };

// Динамика по дням: рейтинг на последнем замере каждого дня за N дней, по нашим позициям
router.get('/daily', wrap(async (req, res) => {
  const days = Math.min(Math.max(Number(req.query.days) || 14, 7), 45);
  const rows = (await query(`
    SELECT x.asin, x.market, x.parent, x.img, x.d, x.rating FROM (
      SELECT DISTINCT ON (m.asin, to_char(m.created_at AT TIME ZONE 'Europe/Kyiv', 'YYYY-MM-DD'))
        m.asin, ${MARKET} AS market, d.parent_asin AS parent, l.image_url AS img,
        to_char(m.created_at AT TIME ZONE 'Europe/Kyiv', 'YYYY-MM-DD') AS d, m.rating::float AS rating
      FROM asin_metrics m JOIN asin_latest l ON l.asin = m.asin LEFT JOIN asin_dictionary d ON d.asin = m.asin
      WHERE ${OURS} AND m.rating IS NOT NULL AND m.created_at >= now() - ($1 || ' days')::interval
      ORDER BY m.asin, to_char(m.created_at AT TIME ZONE 'Europe/Kyiv', 'YYYY-MM-DD'), m.created_at DESC) x`, [String(days)])).rows;
  const dates = [...new Set(rows.map((r) => r.d))].sort();
  const by = new Map();
  for (const r of rows) {
    const a = by.get(r.asin) || { asin: r.asin, market: r.market, parent: r.parent, img: r.img, v: {} };
    a.v[r.d] = r.rating; by.set(r.asin, a);
  }
  res.json({ dates, rows: await withGrp([...by.values()]) });
}));

// Прогноз: расчёт Rating Radar (asin_forecast), сначала те, кому ближе всего до риска
router.get('/forecast', wrap(async (_req, res) => {
  const rows = (await query(`
    SELECT f.asin, to_jsonb(f) AS f, ${MARKET} AS market, d.parent_asin, l.image_url, l.source
    FROM asin_forecast f JOIN asin_latest l ON l.asin = f.asin LEFT JOIN asin_dictionary d ON d.asin = f.asin
    WHERE ${OURS}`)).rows;
  res.json({ rows: await withGrp(rows.map((r) => {
    const f = r.f || {};
    return { asin: r.asin, market: r.market, parent: r.parent_asin, img: r.image_url, source: r.source,
      rating: r2(f.rating_now), status: status(f.rating_now), forecast: r2(f.forecast), fstatus: status(f.forecast),
      lo: r2(f.forecast_lo), hi: r2(f.forecast_hi), slope30: f.slope_30d != null ? r2(f.slope_30d) : null,
      days_to_risk: f.days_to_risk != null ? Math.round(f.days_to_risk) : null, days: f.days_with_data ?? null, reviews: f.reviews ?? null,
      computed: f.computed_at || null };
  }).sort((a, b) => (a.days_to_risk ?? 1e9) - (b.days_to_risk ?? 1e9) || (a.forecast ?? 9) - (b.forecast ?? 9))) });
}));

// Оценки без текста: всего оценок против отзывов с текстом; рост за 7 дней
router.get('/silent', wrap(async (_req, res) => {
  const rows = (await query(`
    WITH last AS (SELECT DISTINCT ON (asin) asin, market, ratings_total, reviews_with_text, created_at FROM review_counts
                  WHERE ratings_total IS NOT NULL ORDER BY asin, created_at DESC),
         prev AS (SELECT DISTINCT ON (asin) asin, ratings_total, reviews_with_text FROM review_counts
                  WHERE ratings_total IS NOT NULL AND created_at <= now() - interval '7 days' ORDER BY asin, created_at DESC)
    SELECT last.*, prev.ratings_total AS rt7, prev.reviews_with_text AS rw7, l.rating::float AS rating, l.image_url, d.parent_asin
    FROM last LEFT JOIN prev USING (asin) LEFT JOIN asin_latest l ON l.asin = last.asin LEFT JOIN asin_dictionary d ON d.asin = last.asin
    WHERE last.asin NOT IN (SELECT asin FROM competitors WHERE asin IS NOT NULL)`)).rows;
  res.json({ rows: await withGrp(rows.map((r) => {
    const silent = r.ratings_total != null && r.reviews_with_text != null ? Math.max(0, r.ratings_total - r.reviews_with_text) : null;
    const newAll = r.rt7 != null ? r.ratings_total - r.rt7 : null;
    const newText = r.rw7 != null && r.reviews_with_text != null ? r.reviews_with_text - r.rw7 : null;
    return { asin: r.asin, market: (r.market || '—').toUpperCase(), parent: r.parent_asin, img: r.image_url, rating: r2(r.rating), status: status(r.rating),
      total: r.ratings_total, text: r.reviews_with_text, silent, silent_pct: silent != null && r.ratings_total ? Math.round((silent / r.ratings_total) * 100) : null,
      new7: newAll, new_text7: newText, new_silent7: newAll != null && newText != null ? Math.max(0, newAll - newText) : null, updated: r.created_at };
  }).sort((a, b) => (b.new_silent7 ?? -1) - (a.new_silent7 ?? -1))) });
}));

// Сбор: последние прогоны (шарды одного запуска складываются) и настройки автосбора
router.get('/runs', wrap(async (_req, res) => {
  const runs = (await query(`
    SELECT date_trunc('hour', started_at) AS h, min(started_at) AS started_at, max(finished_at) AS finished_at,
      sum(asin_count)::int AS asins, sum(ok_count)::int AS ok, count(*)::int AS shards,
      CASE WHEN bool_or(status = 'running') THEN 'идёт' WHEN bool_or(status = 'stopped') THEN 'остановлен' ELSE 'готов' END AS status
    FROM collection_runs WHERE started_at >= now() - interval '45 days' GROUP BY 1 ORDER BY 1 DESC LIMIT 60`)).rows;
  const settings = Object.fromEntries((await query(`SELECT key, value FROM radar_settings`).catch(() => ({ rows: [] }))).rows.map((r) => [r.key, r.value]));
  const tracked = (await query(`SELECT COALESCE(kind, 'child') AS kind, count(*)::int AS n FROM tracked_asins GROUP BY 1`)).rows;
  res.json({ runs, settings: { auto_enabled: settings.auto_enabled ?? null, auto_time: settings.auto_time ?? null }, tracked });
}));

// Активность: кто и когда заходил, какие разделы смотрят
router.get('/activity', wrap(async (_req, res) => {
  const admins = (process.env.ADMIN_EMAILS || '').split(',').map((s) => s.trim().toLowerCase()).filter(Boolean);
  const users = (await query(`
    SELECT email, max(logged_in_at) AS last_at, count(*)::int AS logins,
      count(*) FILTER (WHERE logged_in_at >= now() - interval '7 days')::int AS logins7
    FROM login_log GROUP BY email ORDER BY 2 DESC LIMIT 100`).catch(() => ({ rows: [] }))).rows;
  const days = (await query(`
    SELECT to_char(logged_in_at AT TIME ZONE 'Europe/Kyiv', 'YYYY-MM-DD') AS d, count(DISTINCT email)::int AS people
    FROM login_log WHERE logged_in_at >= now() - interval '30 days' GROUP BY 1 ORDER BY 1`).catch(() => ({ rows: [] }))).rows;
  const sections = (await query(`
    SELECT section, count(*)::int AS views, count(DISTINCT email)::int AS people FROM page_views
    WHERE viewed_at >= now() - interval '30 days' GROUP BY 1 ORDER BY 2 DESC LIMIT 20`).catch(() => ({ rows: [] }))).rows;
  res.json({ users: users.map((u) => ({ ...u, admin: admins.includes(u.email) })), days, sections });
}));

// просмотр раздела — для «Активности» (без IP и прочего)
router.post('/view', express.json(), wrap(async (req, res) => {
  const section = String((req.body && req.body.section) || '').slice(0, 40);
  if (section) await query('INSERT INTO page_views (email, section) VALUES ($1, $2)', [req.user.email, 'web:' + section]).catch(() => {});
  res.json({ ok: true });
}));

module.exports = { router };

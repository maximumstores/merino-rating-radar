const test = require('node:test');
const assert = require('node:assert');
const { view, shape } = require('../src/ratings');

const today = new Date('2026-12-14T10:00:00Z');
const grp = new Map([['UK|B0PPPPPPP1', 'Base layer W']]);
const raw = (o) => ({ market: 'UK', asin: 'B0AAAAAAA1', kind: 'child', parent_asin: 'B0PPPPPPP1', title: 'Top', image_url: null,
  stores: 'MR.EQUIPP (EU) · SIUFooty', first_seen: '2026-12-01', rating: '4.30', review_count: 120, histogram_json: { 1: 10, 2: 5, 5: 85 },
  bsr_num: 1500, price: '£59.99', source: 'UK', d: '2026-12-14', rating_7d: '4.50', reviews_7d: 110, ...o });
const rows = [
  raw({}),                                                                                   // упал на 0.2, группа по паренту
  raw({ asin: 'B0AAAAAAA2', rating: '4.60', rating_7d: '4.60', stores: 'SIUFooty', first_seen: '2026-12-12' }), // новый
  raw({ asin: 'B0AAAAAAA3', rating: null, review_count: 0, rating_7d: null, reviews_7d: null, histogram_json: null }),
  raw({ market: 'DE', asin: 'B0AAAAAAA1', parent_asin: null, rating: '4.10', rating_7d: null, stores: 'GearGuyz' }),
  raw({ asin: 'B0PPPPPPP1', kind: 'parent', parent_asin: null, rating: '4.40', rating_7d: null, stores: 'MR.EQUIPP (EU)' }),
].map((r) => shape(r, today, grp));

test('рейтинги: строка раздела', () => {
  const r = rows[0];
  assert.deepStrictEqual([r.status, r.d7, r.new7, r.bad, r.grp, r.fresh], ['warn', -0.2, 10, 15, 'Base layer W', false]);
  assert.deepStrictEqual(r.stores, ['MR.EQUIPP (EU)', 'SIUFooty']);
  assert.strictEqual(rows[1].fresh, true);
  assert.strictEqual(rows[2].status, 'na');
  assert.strictEqual(rows[3].grp, null);
});

test('рейтинги: без фильтров — плитки, сводка по странам, порядок', () => {
  const v = view(rows, {});
  assert.deepStrictEqual([v.total, v.all, v.pages], [5, 5, 1]);
  assert.deepStrictEqual(v.tiles, { n: 5, childs: 4, parents: 1, avg: 4.35, ok: 1, warn: 2, risk: 1, na: 1 });
  assert.deepStrictEqual(v.summary.map((s) => [s.market, s.n, s.risk, s.na]), [['UK', 4, 0, 1], ['DE', 1, 1, 0]]);
  // сначала упавший, потом по возрастанию рейтинга, без рейтинга — в конце
  assert.deepStrictEqual(v.rows.map((r) => r.market + r.asin.slice(-2)), ['UKA1', 'DEA1', 'UKP1', 'UKA2', 'UKA3']);
  assert.deepStrictEqual(v.stores, [['MR.EQUIPP (EU)', 3], ['SIUFooty', 3], ['GearGuyz', 1]]);
  assert.deepStrictEqual(v.chg, { down: 1, new: 1, reviews: 4 });
});

test('рейтинги: фильтры и счётчики на чипах', () => {
  let v = view(rows, { market: 'uk', store: 'SIUFooty' });
  assert.deepStrictEqual(v.rows.map((r) => r.asin), ['B0AAAAAAA1', 'B0AAAAAAA2', 'B0AAAAAAA3']);
  assert.deepStrictEqual(v.summary.map((s) => [s.market, s.n]), [['UK', 3]]);        // счётчик стран — без фильтра страны, с магазином
  assert.deepStrictEqual(v.stores.filter((s) => s[1]).map((s) => s[0]), ['MR.EQUIPP (EU)', 'SIUFooty']);
  assert.strictEqual(v.stores.length, 3); // список магазинов не сжимается — нулевые остаются  // счётчик магазинов — только UK
  v = view(rows, { st: 'na' }); assert.deepStrictEqual(v.rows.map((r) => r.asin), ['B0AAAAAAA3']);
  assert.deepStrictEqual(v.st, { risk: 1, warn: 2, ok: 1, na: 1 });                   // чипы статуса не зависят от выбранного статуса
  v = view(rows, { kind: 'parent' }); assert.strictEqual(v.total, 1);
  v = view(rows, { chg: 'down' }); assert.deepStrictEqual(v.rows.map((r) => r.asin), ['B0AAAAAAA1']);
  v = view(rows, { chg: 'new' }); assert.deepStrictEqual(v.rows.map((r) => r.asin), ['B0AAAAAAA2']);
  v = view(rows, { q: 'b0ppppppp1' }); assert.strictEqual(v.total, 4);                // семейство по паренту + сам парент
  v = view(rows, { grp: 'Base layer W' }); assert.strictEqual(v.total, 4);
  v = view(rows, { grp: '— без группы' }); assert.deepStrictEqual(v.rows.map((r) => r.market), ['DE']);
  v = view(rows, { st: 'мусор', kind: 'x', page: 99 }); assert.deepStrictEqual([v.total, v.page], [5, 0]);
});

test('рейтинги: плашки, цена и динамика BSR', () => {
  const rr = [
    raw({ often_returned: true, bsr_7d: 2000, price: '£22.94 with 6 percent savings' }),
    raw({ asin: 'B0AAAAAAA2', amazon_choice: true, coupon: true, bsr_7d: 1000 }),
    raw({ asin: 'B0AAAAAAA3', often_returned: null }),
  ].map((r) => shape(r, today, grp));
  assert.deepStrictEqual([rr[0].returned, rr[0].price, rr[0].discount, rr[0].bsr7], [true, '£22.94', '-6%', -500]);
  assert.deepStrictEqual([rr[1].choice, rr[1].coupon, rr[1].bsr7, rr[2].returned, rr[2].bsr7], [true, true, 500, false, null]);
  const v = view(rr, { flag: 'returned' });
  assert.deepStrictEqual([v.total, v.rows[0].asin], [1, 'B0AAAAAAA1']);
  assert.deepStrictEqual(v.flags, { returned: 1, choice: 1, coupon: 1 });
  const sm = view(rr, {}).summary[0]; assert.deepStrictEqual([sm.bsr, sm.returned], [3, 1]);
});

test('обзор по каталогу: только чайлды, страны по порядку, проблемные — сначала падающие', () => {
  const { fromCatalog } = require('../src/overview');
  const k = (o) => ({ kind: 'child', stores: [], reviews: 10, new7: null, d7: null, ...o });
  const rows = [
    k({ market: 'US', asin: 'A1', rating: 4.6, status: 'ok', reviews: 100, new7: 5 }),
    k({ market: 'US', asin: 'A2', rating: 4.1, status: 'risk', reviews: 50, d7: -0.3, new7: 2 }),
    k({ market: 'DE', asin: 'A3', rating: 4.3, status: 'warn', reviews: 20 }),
    k({ market: 'DE', asin: 'A4', rating: null, status: 'na', reviews: null }),
    { market: 'US', asin: 'P1', kind: 'parent', rating: 4.0, status: 'risk', stores: [] },
  ];
  const all = fromCatalog(rows, '2026-12-14T01:44:00Z', null);
  assert.deepStrictEqual([all.tiles.total, all.tiles.ok, all.tiles.warn, all.tiles.risk, all.tiles.na], [4, 1, 1, 1, 1]);
  assert.deepStrictEqual(all.tiles.markets.map((m) => m.m), ['US', 'DE']);
  assert.deepStrictEqual([all.tiles.reviews, all.tiles.reviews_delta, all.run.ok, all.run.asins], [170, 7, 3, 4]);
  assert.deepStrictEqual(all.problems.map((p) => p.asin), ['A2', 'A3']);
  const de = fromCatalog(rows, null, 'de');
  assert.deepStrictEqual([de.tiles.total, de.run, de.problems.length], [2, null, 1]);
});

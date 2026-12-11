const test = require('node:test');
const assert = require('node:assert');
const { pack, unpack, origin } = require('../src/auth');
const { status } = require('../src/overview');

test('сессия: подпись и срок', () => {
  const v = pack({ email: 'a@maximumstores.online', name: 'A' }, 's1', 0);
  assert.deepStrictEqual(unpack(v, 's1', 1), { email: 'a@maximumstores.online', name: 'A' });
  assert.strictEqual(unpack(v, 's2', 1), null); // чужой ключ
  assert.strictEqual(unpack(v.replace(/^./, 'x'), 's1', 1), null); // подделка
  assert.strictEqual(unpack(v, 's1', 31 * 864e5), null); // истекла
  assert.strictEqual(unpack('', 's1'), null);
});

test('адрес входа: временный хост только из списка', () => {
  const env = { BASE_URL: 'https://ratings.maximumstores.online/', APP_HOSTS: 'ratings-x.run.app' };
  assert.strictEqual(origin('ratings-x.run.app', env), 'https://ratings-x.run.app');
  assert.strictEqual(origin('evil.com', env), 'https://ratings.maximumstores.online');
});

test('пороги статусов как у Amazon', () => {
  assert.strictEqual(status(4.5), 'ok'); assert.strictEqual(status(4.45), 'ok');
  assert.strictEqual(status(4.4), 'warn'); assert.strictEqual(status(4.3), 'warn');
  assert.strictEqual(status(4.2), 'risk'); assert.strictEqual(status(null), 'na');
});

test('конкуренты: ссылки и ASIN разбираются, страна по сайту', () => {
  const { parseLinks } = require('../src/comp');
  const r = parseLinks('https://www.amazon.co.uk/Some-Name/dp/B0ABCDEF12?th=1, b0zzzzzzz9 https://www.amazon.de/gp/product/B0QQQQQQQ1 мусор', 'US');
  assert.deepStrictEqual(r.items, [{ asin: 'B0ABCDEF12', country: 'UK' }, { asin: 'B0ZZZZZZZ9', country: 'US' }, { asin: 'B0QQQQQQQ1', country: 'DE' }]);
  assert.strictEqual(r.errors.length, 1);
});

test('конкуренты: варианты названия группы склеиваются и встают на группу скоркарда', () => {
  const { canonGroups } = require('../src/comp');
  const rows = [{ market: 'US', grp: 'Women LS zip' }, { market: 'US', grp: 'Women LS Zip' }, { market: 'US', grp: 'Women LS Zip' },
    { market: 'US', grp: 'Neck gaiters' }, { market: 'US', grp: 'men sets' }, { market: 'DE', grp: 'men sets' }, { market: 'US', grp: null }];
  canonGroups(rows, new Map([['US', ['Neck gaiter', 'Men set']]]));
  assert.deepStrictEqual(rows.map((r) => r.grp), ['Women LS Zip', 'Women LS Zip', 'Women LS Zip', 'Neck gaiter', 'Men set', 'men sets', null]);
});

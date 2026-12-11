// База Rating Radar (Cloud SQL). Только чтение: экран ничего не пишет.
const { Pool } = require('pg');

let pool = null;
function getPool() {
  if (!pool) {
    pool = new Pool({ connectionString: process.env.DATABASE_URL, max: 5, idleTimeoutMillis: 30000, connectionTimeoutMillis: 8000 });
    pool.on('error', () => {});
  }
  return pool;
}
const query = (text, params) => getPool().query(text, params);
module.exports = { query };

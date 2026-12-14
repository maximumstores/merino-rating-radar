const path = require('path');
const express = require('express');
const auth = require('./auth');
const overview = require('./overview');
const childs = require('./childs');
const sections = require('./sections');
const { query } = require('./db');

const app = express();
app.set('trust proxy', 1);
const PUB = path.join(__dirname, '..', 'public');
const authReady = Boolean(process.env.GOOGLE_CLIENT_ID && process.env.GOOGLE_CLIENT_SECRET && process.env.COOKIE_SECRET);

app.get('/health', async (_req, res) => {
  let db = 'ok';
  try { await query('SELECT 1'); } catch (e) { db = e.code || 'ошибка'; }
  res.status(db === 'ok' ? 200 : 503).json({ ok: db === 'ok', app: 'merino-ratings', auth: authReady, db,
    version: require('../package.json').version, commit: process.env.APP_COMMIT || null });
});

app.get('/auth/google', (req, res) => (authReady ? auth.start(req, res) : res.status(503).send('Вход не настроен')));
app.get('/auth/callback', (req, res, next) => auth.callback(req, res).catch(next));
app.get('/logout', auth.logout);

// страница входа и её стили — без авторизации; до входа никаких данных
for (const f of ['style.css', 'favicon.svg', 'login.html']) app.get('/' + f, (_req, res) => res.sendFile(path.join(PUB, f), { headers: { 'Cache-Control': 'no-cache' } }));

app.use((req, res, next) => {
  const user = auth.currentUser(req);
  if (user) { req.user = user; return next(); }
  if (req.path.startsWith('/api/')) return res.status(401).json({ error: 'нужен вход' });
  res.sendFile(path.join(PUB, 'login.html'));
});

app.get('/api/me', (req, res) => res.json({ email: req.user.email, name: req.user.name, version: require('../package.json').version }));
app.use('/api/overview', overview.router);
app.use('/api/childs', childs.router);
app.use('/api/ratings', require('./ratings').router);
app.use('/api/comp', require('./comp').router);
app.use('/api', require('./ours').router);
app.use('/api/groups', require('./groups').router);
app.use('/api/s', sections.router);
app.use(express.static(PUB, { setHeaders: (res) => res.setHeader('Cache-Control', 'no-cache') }));
app.use((err, _req, res, _next) => {
  if (err.public) return res.status(err.status || 400).json({ error: err.message });
  console.error('[err]', err.code || '', String(err.message || err).replace(/:\/\/[^@\s]+@/g, '://***@').slice(0, 300));
  res.status(500).json({ error: 'ошибка на сервере' });
});

if (require.main === module) {
  const port = Number(process.env.PORT) || 8080;
  app.listen(port, () => console.log(`merino-ratings on ${port}`));
}
module.exports = app;

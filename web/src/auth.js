// Вход через Google только для корпоративной почты. Сессия — подписанная кука (HMAC), без записи в базу.
// Нужны: GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, COOKIE_SECRET, BASE_URL; APP_HOSTS — доп. адреса (временный Cloud Run).
const crypto = require('crypto');

const COOKIE = 'mr_sess';
const DAYS = 30;
const domains = () => (process.env.ALLOWED_DOMAINS || 'maximumstores.online').split(',').map((d) => d.trim().toLowerCase()).filter(Boolean);

function cookies(req) {
  const out = {};
  for (const part of String(req.headers.cookie || '').split(';')) {
    const i = part.indexOf('=');
    if (i > 0) out[part.slice(0, i).trim()] = decodeURIComponent(part.slice(i + 1).trim());
  }
  return out;
}
const cookieOpts = (sec) => `Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${sec}`;

const sign = (data, secret) => crypto.createHmac('sha256', secret).update(data).digest('base64url');
function pack(user, secret, now = Date.now()) {
  const body = Buffer.from(JSON.stringify({ e: user.email, n: user.name || null, x: now + DAYS * 864e5 })).toString('base64url');
  return `${body}.${sign(body, secret)}`;
}
function unpack(value, secret, now = Date.now()) {
  if (!value || !secret) return null;
  const [body, mac] = String(value).split('.');
  if (!body || !mac) return null;
  const want = sign(body, secret);
  if (mac.length !== want.length || !crypto.timingSafeEqual(Buffer.from(mac), Buffer.from(want))) return null;
  try {
    const p = JSON.parse(Buffer.from(body, 'base64url').toString());
    return p.x > now ? { email: p.e, name: p.n } : null;
  } catch { return null; }
}

function origin(host, env = process.env) {
  const base = String(env.BASE_URL || '').replace(/\/$/, '');
  const hosts = String(env.APP_HOSTS || '').split(',').map((h) => h.trim().toLowerCase()).filter(Boolean);
  const h = String(host || '').toLowerCase();
  return hosts.includes(h) ? `https://${h}` : base;
}
const redirectUri = (req) => `${origin(req.headers.host)}/auth/callback`;

function start(req, res) {
  const state = crypto.randomBytes(16).toString('hex');
  const url = new URL('https://accounts.google.com/o/oauth2/v2/auth');
  url.search = new URLSearchParams({
    client_id: process.env.GOOGLE_CLIENT_ID, redirect_uri: redirectUri(req), response_type: 'code',
    scope: 'openid email profile', state, prompt: 'select_account', hd: domains()[0],
  }).toString();
  res.setHeader('Set-Cookie', `mr_state=${state}; ${cookieOpts(600)}`);
  res.redirect(url.toString());
}

async function callback(req, res) {
  const { code, state } = req.query;
  if (!code || !state || state !== cookies(req).mr_state) return res.status(400).send('Вход не удался. Попробуйте ещё раз.');
  const r = await fetch('https://oauth2.googleapis.com/token', {
    method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ code, client_id: process.env.GOOGLE_CLIENT_ID, client_secret: process.env.GOOGLE_CLIENT_SECRET,
      redirect_uri: redirectUri(req), grant_type: 'authorization_code' }),
  });
  const tok = await r.json();
  if (!tok.id_token) return res.status(400).send('Вход не удался: Google не вернул токен.');
  // id_token получен напрямую от Google по TLS — достаточно прочитать payload
  const c = JSON.parse(Buffer.from(tok.id_token.split('.')[1], 'base64url').toString());
  const email = String(c.email || '').toLowerCase();
  if (!c.email_verified || !domains().includes(email.split('@')[1])) {
    return res.status(403).send(`Доступ только для корпоративной почты (${domains().join(', ')}).`);
  }
  // журнал входов — та же таблица, что у старого дашборда (раздел «Активность»)
  require('./db').query('INSERT INTO login_log (email) VALUES ($1)', [email]).catch(() => {});
  res.setHeader('Set-Cookie', [`${COOKIE}=${pack({ email, name: c.name }, process.env.COOKIE_SECRET)}; ${cookieOpts(DAYS * 86400)}`, `mr_state=; ${cookieOpts(0)}`]);
  res.redirect('/');
}

function logout(_req, res) {
  res.setHeader('Set-Cookie', `${COOKIE}=; ${cookieOpts(0)}`);
  res.redirect('/');
}
const currentUser = (req) => unpack(cookies(req)[COOKIE], process.env.COOKIE_SECRET);

module.exports = { start, callback, logout, currentUser, pack, unpack, origin };

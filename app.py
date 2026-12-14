import datetime
import json
import os
import re
import time
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import psycopg2
import warnings

import streamlit as st

# psycopg2-соединение вместо SQLAlchemy — предупреждение по делу, но в логе только шумит
warnings.filterwarnings("ignore", message="pandas only supports SQLAlchemy")
from dotenv import load_dotenv
from sklearn.linear_model import LinearRegression

# Секреты: .env локально, st.secrets в Streamlit Cloud. Прокидываем в os.environ
# ДО импорта collector/notifier — они читают переменные на уровне модуля.
load_dotenv()
# Cloud Run: токены ботов — тем же секретом rr-env, что у заданий (файл), без копии в secrets.toml
if os.path.exists(os.environ.get("RR_ENV_FILE", "/secrets/rr-env/env")):
    load_dotenv(os.environ.get("RR_ENV_FILE", "/secrets/rr-env/env"), override=False)
for _k in ("DATABASE_URL", "SCRAPINGDOG_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_BOT_TOKEN_CHILD",
           "TELEGRAM_BOT_TOKEN_COMP", "ANTHROPIC_API_KEY", "GITHUB_TOKEN", "GITHUB_REPO",
           "TELEGRAM_BOT_TOKEN_US", "TELEGRAM_BOT_TOKEN_CA", "TELEGRAM_BOT_TOKEN_DE",
           "TELEGRAM_BOT_TOKEN_UK", "TELEGRAM_BOT_TOKEN_FR", "TELEGRAM_BOT_TOKEN_IT",
           "TELEGRAM_BOT_TOKEN_ES"):
    if not os.environ.get(_k):
        try:
            _v = st.secrets.get(_k)
            if _v:
                os.environ[_k] = str(_v)
        except Exception:
            pass

from collector import ensure_schema as _collector_ensure_schema
from collector import (
    bsr_to_int,
    extract_brand,
    check_asin,
    check_asin_api,
    ensure_competitor_schema,
    clean_db_trash,
    delete_asin_completely,
    refresh_latest as _refresh_latest_snapshot,
    ensure_reviews_schema,
    extract_asin,
    extract_children,
    fetch_product_json,
    fetch_reviews,
    fetch_reviews_api,
    finish_run,
    get_tracked_asins,
    save_reviews,
    save_to_db,
    start_run,
)

try:
    import notifier
    NOTIFIER_OK = True
except Exception:
    notifier = None
    NOTIFIER_OK = False

try:
    import ai_insights
    AI_OK = True
except Exception:
    ai_insights = None
    AI_OK = False

DATABASE_URL = os.environ.get("DATABASE_URL", "")

st.set_page_config(
    page_title="Merino Ratings",
    page_icon="⭐",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# Старый адрес (rating-radar.streamlit.app) смотрит в прежнюю базу, она не обновляется с 12.12.2026.
# Вне Google показываем только табличку с новым адресом. Локальный запуск: RADAR_OLD_OK=1.
if os.environ.get("RUNNER") != "cloudrun" and os.environ.get("RADAR_OLD_OK") != "1":
    st.title("⭐ Merino Ratings переехал")
    st.markdown(
        "Новый адрес: **[ratings.maximumstores.online](https://ratings.maximumstores.online/)**\n\n"
        "Вход через Google, рабочей почтой. Здесь данные больше не обновляются."
    )
    st.link_button("Открыть Merino Ratings", "https://ratings.maximumstores.online/", type="primary")
    st.stop()

# ==================== ДОСТУП: вход через Google ====================
# Дашборд меняет список отслеживания и запускает сбор, поэтому открытая
# ссылка — плохая идея. Пускаем только почту компании.
ALLOWED_DOMAINS = [d.strip().lower() for d in
                   os.environ.get("ALLOWED_DOMAINS", "maximumstores.online").split(",") if d.strip()]
# одиночные исключения, через запятую: ALLOWED_EMAILS="ivan@gmail.com,petro@gmail.com"
ALLOWED_EMAILS = [e.strip().lower() for e in
                  os.environ.get("ALLOWED_EMAILS", "").split(",") if e.strip()]


def _auth_configured():
    """Без секции [auth] в secrets вход невозможен — тогда работаем как раньше,
    иначе локальный запуск и первый деплой упадут в наглухо закрытую дверь."""
    try:
        return bool(st.secrets.get("auth", {}).get("client_id"))
    except Exception:
        return False


def _user_email():
    u = getattr(st, "user", None) or getattr(st, "experimental_user", None)
    return str(getattr(u, "email", "") or "").lower()


# Экран входа — в одном стиле с Merino Listings и скоркардом: слева о чём тул и живой пример
# (вымышленные цифры, подписано «пример»), справа вход. До входа — ни одной настоящей цифры.
_LOGIN_CSS = """
<style>
header[data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stSidebar"],
[data-testid="collapsedControl"], footer { display: none !important; }
.stApp { background: #fff; }
.block-container, [data-testid="stMainBlockContainer"] { padding: 0 !important; max-width: 100% !important; }
[data-testid="stAppViewContainer"], [data-testid="stMain"] { padding-top: 0 !important; }
[data-testid="stVerticalBlock"] { gap: 0 !important; }
.element-container:has(> .stMarkdown style), [data-testid="stElementContainer"]:has(style) { display: none !important; }
.mr-hero, .mr-hero * { color: inherit; }
.mr-hero h1, .mr-hero p, .mr-hero li, .mr-hero span, .mr-hero div { font-family: Inter, system-ui, sans-serif !important; }
[data-testid="stHorizontalBlock"] { gap: 0 !important; align-items: stretch; }
[data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:last-child {
  display: flex; flex-direction: column; justify-content: center; padding: 40px 48px; min-height: 100vh; }
.mr-hero { min-height: 100vh; padding: 48px 56px; display: flex; flex-direction: column; justify-content: center; gap: 18px;
  color: #E5E7EB; font-family: Inter, system-ui, sans-serif;
  background: radial-gradient(rgba(255,255,255,.06) 1px, transparent 1px) 0 0 / 22px 22px,
              radial-gradient(120% 90% at 0% 0%, #2B3F7A 0%, #172552 45%, #0B1230 100%); }
.mr-eyebrow { display: flex; align-items: center; gap: 8px; font: 700 12px Inter, sans-serif; letter-spacing: .12em; color: #F5C451; }
.mr-eyebrow i { width: 8px; height: 8px; border-radius: 50%; background: #F5C451; box-shadow: 0 0 0 4px rgba(245,196,81,.18); }
.mr-hero h1 { margin: 0 !important; font: 800 clamp(32px, 4vw, 50px)/1.05 Inter, sans-serif !important; letter-spacing: -.02em; color: #F7F5EE !important; padding: 0 !important; }
.mr-hero h1 span { color: #F7F5EE !important; }
.mr-hero h1 span.acc { color: #F5C451 !important; }
.mr-sub { margin: 0 !important; max-width: 560px; font-size: 17px !important; line-height: 1.5; color: #C7CEE0 !important; }
.mr-points { margin: 4px 0 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 12px; max-width: 560px; }
.mr-points li { display: flex; gap: 12px; align-items: flex-start; font-size: 14px !important; line-height: 1.45; color: #C7CEE0 !important; margin: 0 !important; }
.mr-points li span { color: #C7CEE0 !important; }
.mr-points li b { flex: none; width: 22px; height: 22px; border-radius: 6px; display: grid; place-items: center; font-size: 12px;
  background: rgba(255,255,255,.1); color: #E5E7EB; }
.mr-points strong { color: #fff !important; }
.mr-card { margin-top: 10px; max-width: 460px; background: rgba(6,10,30,.55); border: 1px solid rgba(255,255,255,.12);
  border-radius: 14px; padding: 16px 18px; font-size: 13px; }
.mr-card-h { display: flex; justify-content: space-between; color: #9AA6C4; font-size: 12px; margin-bottom: 10px; }
.mr-card-h span { color: #9AA6C4 !important; }
.mr-card-h b { color: #fff; }
.mr-row { display: grid; grid-template-columns: minmax(0,1fr) 92px 44px; gap: 10px; align-items: center; padding: 6px 0; color: #E5E7EB;
  opacity: 0; animation: mr-in .5s cubic-bezier(.2,.7,.2,1) forwards; }
.mr-row:nth-child(2) { animation-delay: .15s } .mr-row:nth-child(3) { animation-delay: .3s } .mr-row:nth-child(4) { animation-delay: .45s }
.mr-row span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #E5E7EB !important; }
.mr-stars { position: relative; height: 14px; background: repeating-linear-gradient(90deg, rgba(255,255,255,.14) 0 16px, transparent 16px 19px); border-radius: 3px; }
.mr-stars i { position: absolute; inset: 0 auto 0 0; width: 0; border-radius: 3px;
  background: repeating-linear-gradient(90deg, #F5C451 0 16px, transparent 16px 19px); animation: mr-fill 1.1s .6s cubic-bezier(.2,.7,.2,1) forwards; }
.mr-row.bad .mr-stars i { background: repeating-linear-gradient(90deg, #F08A7E 0 16px, transparent 16px 19px); }
.mr-row em { font-style: normal; text-align: right; font-weight: 700; color: #F5C451; }
.mr-row.bad em { color: #F4A39B; }
.mr-line { margin-top: 10px; border-top: 1px solid rgba(255,255,255,.1); padding-top: 10px; }
.mr-line svg { width: 100%; height: 64px; display: block; }
.mr-line path.l { fill: none; stroke: #F5C451; stroke-width: 2.4; stroke-linecap: round; stroke-dasharray: 520; stroke-dashoffset: 520;
  animation: mr-draw 2.4s .9s ease-out forwards; }
.mr-line path.f { fill: url(#mrg); opacity: 0; animation: mr-fade 1s 2.4s forwards; }
.mr-line circle { fill: #F08A7E; opacity: 0; animation: mr-pulse 1.8s 3s ease-out infinite; }
.mr-line-l { display: flex; justify-content: space-between; font-size: 11px; color: #9AA6C4; margin-top: 4px; }
.mr-line-l span { color: #9AA6C4 !important; }
@keyframes mr-in { from { opacity: 0; transform: translateY(6px) } to { opacity: 1; transform: none } }
@keyframes mr-fill { to { width: var(--w) } }
@keyframes mr-draw { to { stroke-dashoffset: 0 } }
@keyframes mr-fade { to { opacity: .35 } }
@keyframes mr-pulse { 0% { opacity: 1; r: 3 } 80%, 100% { opacity: 0; r: 9 } }
@media (prefers-reduced-motion: reduce) { .mr-row, .mr-stars i, .mr-line path, .mr-line circle { animation-duration: 1ms !important; animation-delay: 0s !important } }
.mr-logo { display: flex; flex-direction: column; gap: 2px; margin-bottom: 32px; }
.mr-logo span { font: 700 9px Inter, sans-serif; letter-spacing: .28em; color: #111827; padding-left: 2px; }
.mr-box { max-width: 330px; font-family: Inter, system-ui, sans-serif; padding-top: 22vh; }
.mr-box h2 { margin: 0 0 8px; font: 800 26px Inter, sans-serif; color: #111827; padding: 0; }
.mr-box p { margin: 0 0 22px !important; color: #4B5563; line-height: 1.5; font-size: 14px; }
.mr-note { display: flex; align-items: center; gap: 8px; margin-top: 14px; font-size: 12px; color: #4B5563; max-width: 330px; }
.mr-foot { margin-top: 28px; padding-top: 16px; border-top: 1px solid #E5E7EB; font-size: 12px; color: #6B7280; max-width: 330px; }
[data-testid="stColumn"]:last-child .stButton { max-width: 330px; }
[data-testid="stColumn"]:last-child .stButton button { min-height: 48px; font-size: 15px; font-weight: 600; border-radius: 8px;
  background: #fff !important; color: #111827 !important; border: 1px solid #D1D5DB !important; }
[data-testid="stColumn"]:last-child .stButton button:hover { background: #F9FAFB !important; border-color: #9CA3AF !important; }
[data-testid="stColumn"]:last-child .stButton button p { font-size: 15px !important; font-weight: 600; color: #111827 !important; }
@media (max-width: 800px) {
  .mr-hero { min-height: auto; padding: 32px 16px; }
  .mr-box { padding-top: 0; }
  [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:last-child { min-height: auto; padding: 32px 16px 48px; }
}
</style>
"""

_LOGIN_HERO = """
<section class="mr-hero">
  <div class="mr-eyebrow"><i></i>MERINO RATINGS</div>
  <h1>Рейтинг каждого чайлда<br><span class="acc">под контролем</span></h1>
  <p class="mr-sub">Рейтинг, оценки и отзывы по каждому цвету и размеру — то, что Amazon прячет под общим рейтингом листинга.</p>
  <ol class="mr-points">
    <li><b>1</b><span><strong>Рейтинг по чайлду</strong> — видно, какой вариант тянет листинг вниз</span></li>
    <li><b>2</b><span><strong>Прогноз и оценки 1–2★ без текста</strong> — падение видно до того, как оно дошло до страницы</span></li>
    <li><b>3</b><span><strong>Конкуренты и алерты в Telegram</strong> — по странам и товарным группам</span></li>
  </ol>
  <div class="mr-card" aria-hidden="true">
    <div class="mr-card-h"><span>Half Zip 165 · <b>US</b></span><span>пример</span></div>
    <div>
      <div class="mr-row"><span>Black · M</span><div class="mr-stars"><i style="--w:92%"></i></div><em>4.6</em></div>
      <div class="mr-row"><span>Charcoal · L</span><div class="mr-stars"><i style="--w:88%"></i></div><em>4.4</em></div>
      <div class="mr-row bad"><span>Denim Blue · XXL</span><div class="mr-stars"><i style="--w:72%"></i></div><em>3.6</em></div>
      <div class="mr-row"><span>Deep Blue · S</span><div class="mr-stars"><i style="--w:90%"></i></div><em>4.5</em></div>
    </div>
    <div class="mr-line">
      <svg viewBox="0 0 400 64" preserveAspectRatio="none">
        <defs><linearGradient id="mrg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#F5C451"/><stop offset="1" stop-color="#F5C451" stop-opacity="0"/></linearGradient></defs>
        <path class="f" d="M0 18 L50 16 L100 20 L150 17 L200 22 L250 26 L300 34 L350 41 L400 46 L400 64 L0 64 Z"/>
        <path class="l" d="M0 18 L50 16 L100 20 L150 17 L200 22 L250 26 L300 34 L350 41 L400 46"/>
        <circle cx="400" cy="46" r="3"/>
      </svg>
      <div class="mr-line-l"><span>рейтинг Denim Blue · 8 недель</span><span>прогноз ↓</span></div>
    </div>
  </div>
</section>
"""


def _render_login():
    st.markdown(_LOGIN_CSS, unsafe_allow_html=True)
    hero, panel = st.columns([1.35, 1])
    with hero:
        st.markdown(_LOGIN_HERO, unsafe_allow_html=True)
    with panel:
        st.markdown(
            "<div class='mr-box'><div class='mr-logo'>"
            "<svg width='88' height='36' viewBox='0 0 88 36' aria-hidden='true'><path d='M4 30 L24 8 L34 19 L44 6 L58 21 L66 13 L84 30' "
            "fill='none' stroke='#111827' stroke-width='3.2' stroke-linejoin='round' stroke-linecap='round'/></svg>"
            "<span>MERINO·TECH</span></div><h2>Вход</h2>"
            "<p>Войди корпоративным Google-аккаунтом, чтобы открыть рейтинги.</p></div>",
            unsafe_allow_html=True)
        st.button("Войти через Google", icon=":material/login:", width="stretch", on_click=st.login)
        st.markdown(
            f"<div class='mr-note'>🔒 Только аккаунты @{', @'.join(ALLOWED_DOMAINS)}</div>"
            "<div class='mr-foot'>Maximum Stores · внутренний инструмент</div>",
            unsafe_allow_html=True)


def _login_gate():
    if not _auth_configured():
        st.session_state["auth_email"] = "local"
        return

    u = getattr(st, "user", None) or getattr(st, "experimental_user", None)
    if not getattr(u, "is_logged_in", False):
        _render_login()
        st.stop()

    email = _user_email()
    ok = (any(email.endswith("@" + d) for d in ALLOWED_DOMAINS) or email in ALLOWED_EMAILS)
    if not ok:
        st.error(f"Доступ только для сотрудников {', '.join(ALLOWED_DOMAINS)}. "
                 f"Вы вошли как {email or 'неизвестно'}.")
        st.button("Выйти", on_click=st.logout)
        st.stop()

    st.session_state["auth_email"] = email
    if not st.session_state.get("_login_logged"):
        st.session_state["_login_logged"] = True
        _log_login(email)


def _log_action(action, count=1, details=""):
    """Что человек сохраняет: правки списков, категорий, стран, запуски сбора.
    Просмотр без правок — «посмотрел», правка — «работает с данными»."""
    email = st.session_state.get("auth_email", "")
    if not email or email == "local" or not DATABASE_URL:
        return
    try:
        conn = _conn()
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS user_actions (
                    id BIGSERIAL PRIMARY KEY,
                    email TEXT NOT NULL,
                    action TEXT NOT NULL,
                    item_count INTEGER NOT NULL DEFAULT 1,
                    details TEXT DEFAULT '',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
            """)
            cur.execute("INSERT INTO user_actions (email, action, item_count, details) "
                        "VALUES (%s, %s, %s, %s)",
                        (email, action, int(count or 0), str(details or "")[:200]))
        conn.commit()
        conn.close()
    except Exception:
        pass


def _log_login(email):
    """Кто и когда заходил. Ошибку глушим: журнал не должен ронять вход."""
    if not DATABASE_URL:
        return
    try:
        conn = _conn()
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS login_log (
                    id BIGSERIAL PRIMARY KEY,
                    email TEXT NOT NULL,
                    logged_in_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
            """)
            cur.execute("INSERT INTO login_log (email) VALUES (%s)", (email,))
        conn.commit()
        conn.close()
    except Exception:
        pass

# ==================== ДИЗАЙН ====================
PALETTE = {
    "ok": "#1f8a4c",
    "warn": "#c77800",
    "risk": "#d13438",
    "none": "#8e8e93",
    "accent": "#0071e3",
    "ink": "#1d1d1f",
    "muted": "#6e6e73",
}
STATUS_COLOR = {"ОК": PALETTE["ok"], "Внимание": PALETTE["warn"],
                "Риск": PALETTE["risk"], "Нет данных": PALETTE["none"],
                "🟢 ОК": PALETTE["ok"], "🟡 Внимание": PALETTE["warn"],
                "🔴 Риск": PALETTE["risk"], "⚪ Нет данных": PALETTE["none"]}

st.markdown(
    """
<style>
    /* --- прячем служебный хром Streamlit --- */
    header[data-testid="stHeader"] { display: none !important; }
    [data-testid="stToolbar"], [data-testid="stDecoration"], [data-testid="stStatusWidget"],
    .stAppDeployButton, #MainMenu, footer { display: none !important; visibility: hidden !important; }
    .stApp > header { height: 0 !important; }
    .block-container { padding-top: 1rem !important; }

    .stApp { background: #f5f5f7;
        font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Helvetica Neue", sans-serif; }
    .block-container { padding-top: 1.6rem; padding-bottom: 3rem; max-width: 1480px; }
    h1, h2, h3 { font-weight: 650 !important; letter-spacing: -0.02em !important; color: #1d1d1f !important; }
    h3 { margin-top: 0.4rem !important; }

    /* --- чипы в multiselect (красный фон): белый текст и крестик --- */
    [data-baseweb="tag"] { background-color: #d13438 !important; }
    [data-baseweb="tag"], [data-baseweb="tag"] span, [data-baseweb="tag"] p,
    [data-baseweb="tag"] svg { color: #ffffff !important; fill: #ffffff !important; }
    div[data-testid="stForm"], div[data-testid="stExpander"] {
        border: 1px solid #e5e5ea !important; border-radius: 12px !important; background: #fff !important; }
    div[data-testid="stTabs"] button { font-weight: 600; font-size: 15px; }
    .kpi { background:#fff; border:1px solid #e5e5ea; border-radius:14px; padding:16px 18px;
           box-shadow: 0 1px 2px rgba(0,0,0,.03); }
    .kpi .lbl { font-size:12px; color:#6e6e73; text-transform:uppercase; letter-spacing:.06em; }
    .kpi .val { font-size:30px; font-weight:700; color:#1d1d1f; line-height:1.15; margin-top:4px; }
    .kpi .sub { font-size:12px; color:#6e6e73; margin-top:4px; }
    .badge { display:inline-block; padding:2px 10px; border-radius:999px; font-size:12px;
             font-weight:600; color:#fff; }
    .card-asin { font-family: ui-monospace, Menlo, monospace; font-weight:600; font-size:14px; }
    .muted { color:#6e6e73; font-size:13px; }

    /* --- страховка от тёмной темы: белые карточки => тёмный текст --- */
    :root { color-scheme: light; }
    .stApp, .stApp p, .stApp label, .stApp li, .stApp span,
    div[data-testid="stMarkdownContainer"], div[data-testid="stWidgetLabel"] * { color: #1d1d1f; }
    div[data-testid="stExpander"] summary, div[data-testid="stExpander"] summary * { color: #1d1d1f !important; }
    div[data-testid="stCaptionContainer"], div[data-testid="stCaptionContainer"] * { color: #6e6e73 !important; }
    .stApp .badge, .stApp button[kind="primary"], .stApp button[kind="primary"] * { color: #fff !important; }
</style>
""",
    unsafe_allow_html=True,
)

PLOTLY_LAYOUT = dict(
    template="plotly_white",
    font=dict(family="-apple-system, BlinkMacSystemFont, Helvetica Neue, sans-serif", size=12, color=PALETTE["ink"]),
    margin=dict(l=10, r=10, t=30, b=10),
    paper_bgcolor="rgba(0,0,0,0)",
    plot_bgcolor="rgba(0,0,0,0)",
    hoverlabel=dict(bgcolor="#fff", font_size=12),
)


def style_fig(fig, height=320, **kw):
    fig.update_layout(**PLOTLY_LAYOUT, height=height, **kw)
    fig.update_xaxes(showgrid=False, zeroline=False)
    fig.update_yaxes(gridcolor="#ececf0", zeroline=False)
    return fig


def kpi(col, label, value, sub="", color=None):
    v_style = f"color:{color}" if color else ""
    col.markdown(
        f"<div class='kpi'><div class='lbl'>{label}</div>"
        f"<div class='val' style='{v_style}'>{value}</div>"
        f"<div class='sub'>{sub}</div></div>",
        unsafe_allow_html=True,
    )


def status_key(text):
    return str(text).split(" ", 1)[-1] if str(text)[:1] in "🟢🟡🔴⚪" else str(text)


def badge(text):
    return f"<span class='badge' style='background:{STATUS_COLOR.get(status_key(text), PALETTE['none'])}'>{status_key(text)}</span>"


clean_db_trash()

TIMEZONES = {
    "Киев (EEST / EET)": "Europe/Kyiv",
    "UTC": "UTC",
    "Берлин / Париж (CET)": "Europe/Berlin",
    "Лондон (BST / GMT)": "Europe/London",
    "Нью-Йорк (EDT / EST)": "America/New_York",
}
MARKET_DOMAINS = {
    # Северная и Южная Америка
    "US": "amazon.com", "CA": "amazon.ca", "MX": "amazon.com.mx", "BR": "amazon.com.br",
    # Европа
    "UK": "amazon.co.uk", "DE": "amazon.de", "FR": "amazon.fr", "IT": "amazon.it",
    "ES": "amazon.es", "NL": "amazon.nl", "BE": "amazon.com.be", "SE": "amazon.se",
    "PL": "amazon.pl", "IE": "amazon.ie", "TR": "amazon.com.tr",
    # Ближний Восток, Азия, Океания
    "AE": "amazon.ae", "SA": "amazon.sa", "EG": "amazon.eg", "IN": "amazon.in",
    "SG": "amazon.sg", "AU": "amazon.com.au",
}


def asin_url(asin, market=None):
    """Ссылка на карточку для LinkColumn; витрина по коду страны (как в остальных таблицах)."""
    dom = MARKET_DOMAINS.get(str(market or "").upper(), "amazon.com.be")
    return f"https://www.{dom}/dp/{asin}"


def asin_link_config(label="ASIN"):
    """Колонка-ссылка: в ячейке виден сам ASIN, клик открывает Amazon в новой вкладке."""
    return st.column_config.LinkColumn(label, width="medium", display_text=r"/dp/([A-Z0-9]{10})")
VALID_SOURCES = tuple(MARKET_DOMAINS.keys())


# ==================== ДАННЫЕ ====================
# ---- пул соединений -------------------------------------------------------
# Раньше каждый _conn() открывал новое соединение: SSL-рукопожатие с удалённым
# Postgres — 200–500 мс, и таких за один показ страницы набиралось десятки.
# Пул живёт весь процесс Streamlit (cache_resource), соединения переиспользуются.
import time as _time
from psycopg2 import pool as _pgpool


def _log_db_error(where, e):
    """Ошибки базы не показываем на экране, но пишем в лог (Cloud Run / Streamlit),
    иначе «История сборов пуста» не отличить от сломанного подключения."""
    import sys
    msg = re.sub(r"://[^@\s]+@", "://***@", str(e))[:300]
    print(f"[db] {where}: {type(e).__name__}: {msg}", file=sys.stderr, flush=True)


@st.cache_resource(show_spinner=False)
def _pg_pool():
    return _pgpool.ThreadedConnectionPool(1, int(os.environ.get("DB_POOL_MAX", "8")),
                                          DATABASE_URL, connect_timeout=15)


@st.cache_resource(show_spinner=False)
def _seen_conns():
    return set()


def _db_stats():
    """Счётчики на текущий прогон страницы: сколько взято из пула, сколько
    открыто заново, сколько времени ушло на получение соединения."""
    return st.session_state.setdefault("_db_stats", {"taken": 0, "opened": 0, "ms": 0.0})


class _PooledConn:
    """Обёртка: код по-старому зовёт conn.close(), а соединение уходит обратно
    в пул. Ничего в 28 местах вызова переписывать не нужно."""

    def __init__(self, raw, pool_):
        self._raw, self._pool = raw, pool_

    def __getattr__(self, name):
        return getattr(self._raw, name)

    def __enter__(self):
        return self._raw.__enter__()

    def __exit__(self, *exc):
        return self._raw.__exit__(*exc)

    def close(self):
        if self._raw is None:
            return
        try:
            if not self._raw.closed:
                self._raw.rollback()        # не отдаём в пул незакрытую транзакцию
            self._pool.putconn(self._raw, close=bool(self._raw.closed))
        except Exception:
            pass
        self._raw = None


def _conn():
    stats = _db_stats()
    t0 = _time.perf_counter()
    try:
        p = _pg_pool()
        raw = p.getconn()
        # Heroku/RDS рубят простаивающие соединения — проверяем перед выдачей
        if raw.closed:
            p.putconn(raw, close=True)
            raw = p.getconn()
            stats["opened"] += 1
        else:
            try:
                with raw.cursor() as _c:
                    _c.execute("SELECT 1")
            except Exception:
                p.putconn(raw, close=True)
                raw = p.getconn()
                stats["opened"] += 1
        seen = _seen_conns()
        if id(raw) not in seen:
            seen.add(id(raw))
            stats["opened"] += 1
        stats["taken"] += 1
        stats["ms"] += (_time.perf_counter() - t0) * 1000
        return _PooledConn(raw, p)
    except Exception as e:
        # пул недоступен — работаем по-старому, но честно считаем
        _log_db_error("пул соединений", e)
        stats["opened"] += 1
        raw = psycopg2.connect(DATABASE_URL, connect_timeout=15)
        stats["ms"] += (_time.perf_counter() - t0) * 1000
        return raw


@st.cache_data(ttl=60, show_spinner=False)
def get_last_run():
    """Последний прогон целиком: сбор идёт 10 шардами, каждый пишет свою строку,
    поэтому берём все запуски за последний час и складываем."""
    try:
        conn = _conn()
        row = pd.read_sql(
            """
            WITH last AS (SELECT MAX(started_at) AS t FROM collection_runs)
            SELECT MIN(started_at) AS started_at, MAX(finished_at) AS finished_at,
                   SUM(asin_count) AS asin_count, SUM(ok_count) AS ok_count,
                   COUNT(*) AS shards,
                   CASE WHEN BOOL_OR(status = 'running') THEN 'running'
                        WHEN BOOL_OR(status = 'stopped') THEN 'stopped'
                        ELSE 'done' END AS status
            FROM collection_runs, last
            WHERE started_at >= last.t - interval '1 hour';
            """, conn)
        conn.close()
        return row.iloc[0] if not row.empty and pd.notnull(row.iloc[0]["started_at"]) else None
    except Exception as e:
        _log_db_error("последний сбор", e)
        return None


@st.cache_data(ttl=180, show_spinner=False)
def get_runs_history(limit=60):
    try:
        conn = _conn()
        df = pd.read_sql(
            "SELECT started_at, finished_at, asin_count, ok_count, status "
            f"FROM collection_runs ORDER BY started_at DESC LIMIT {int(limit)}", conn)
        conn.close()
        return df
    except Exception:
        return pd.DataFrame()


@st.cache_data(ttl=120, show_spinner=False)
def asin_label(asin, markets=None, meta=None, with_title=True):
    """«B0XXXXXXXX · DE · Merino Wool Socks» — без страны в списке непонятно,
    о какой витрине речь: один ASIN живёт в нескольких странах."""
    mk = (markets or {}).get(asin) or "—"
    out = f"{asin} · {mk}"
    if with_title and meta is not None:
        try:
            if asin in meta.index:
                row = meta.loc[asin]
                name = str(row.get("title") or row.get("brand") or "").strip()
                if name and name.lower() != "nan":
                    out += f" · {name[:38]}"
        except Exception:
            pass
    return out


@st.cache_data(ttl=180, show_spinner=False)
def get_asin_markets_map(all_tracked):
    if not DATABASE_URL:
        return {a: "—" for a in all_tracked}
    try:
        conn = _conn()
        df_src = pd.read_sql(
            "SELECT DISTINCT ON (asin) asin, source FROM asin_metrics ORDER BY asin, created_at DESC", conn)
        conn.close()
        db_map = dict(zip(df_src["asin"], df_src["source"]))
        # фактическая страна последнего сбора; "—" если ещё не собирали или не нашли
        return {a: (db_map.get(a) if db_map.get(a) in MARKET_DOMAINS else "—") for a in all_tracked}
    except Exception:
        return {a: "—" for a in all_tracked}


@st.cache_data(ttl=180, show_spinner=False)
def price_to_num(val):
    """Цена в число. Берём ПЕРВОЕ число из строки: в поле price у Amazon
    часто прилипает хвост («86.99 C$5% off»), и склейка всех цифр давала 86995.
    Разделители: последний — десятичный, предыдущие — разряды."""
    raw = str(val or "")
    m = re.search(r"\d{1,3}(?:[  .,]\d{3})*(?:[.,]\d{1,2})?(?![\d])|\d+(?:[.,]\d{1,2})?(?![\d])", raw)
    if not m:
        return None
    txt = m.group(0).replace(" ", "").replace("\u00a0", "")
    last_dot, last_com = txt.rfind("."), txt.rfind(",")
    if last_dot == -1 and last_com == -1:
        num = txt
    else:
        sep = "." if last_dot > last_com else ","
        head, _, tail = txt.rpartition(sep)
        if len(tail) == 3:      # три знака после разделителя — это разряды
            num = (head + tail).replace(".", "").replace(",", "")
        else:
            num = head.replace(".", "").replace(",", "") + "." + tail
    try:
        v = float(num)
    except ValueError:
        return None
    return round(v, 2) if v else None


@st.cache_data(ttl=300, show_spinner=False)
def get_forecast_df():
    """Готовый прогноз из asin_forecast (считается в GitHub Actions после сбора, см. forecast.py)."""
    try:
        import forecast as _fc
        conn = _conn()
        try:
            return _fc.load_forecast(conn)
        finally:
            conn.close()
    except Exception:
        return pd.DataFrame()


_HISTORY_COLS = """asin, source, rating, review_count, histogram_json, image_url,
                   bsr, bsr_num, price, note, COALESCE(coupon, FALSE) AS coupon,
                   COALESCE(prime_excl, FALSE) AS prime_excl,
                   COALESCE(list_price, '') AS list_price, COALESCE(discount, '') AS discount,
                   COALESCE(deal_info, '') AS deal_info, created_at"""


def _finish_history(df):
    df["created_at"] = pd.to_datetime(df["created_at"], utc=True)
    df["rating"] = pd.to_numeric(df["rating"], errors="coerce")
    df["review_count"] = pd.to_numeric(df["review_count"], errors="coerce")
    df["bsr_num"] = pd.to_numeric(df.get("bsr_num"), errors="coerce")
    df["price_num"] = df.get("price", pd.Series(dtype=str)).map(price_to_num)
    return df


def _load_history(days, competitors_only=False):
    """Вся история за период (нужна разделам с графиками и динамикой).
    competitors_only — только ASIN из таблицы конкурентов (вкладке «Конкуренты» остальное не нужно)."""
    if not DATABASE_URL:
        return pd.DataFrame()
    try:
        conn = _conn()
        df = pd.read_sql(
            f"""
            SELECT {_HISTORY_COLS}
            FROM asin_metrics
            WHERE asin NOT LIKE 'HTTP%%' AND LENGTH(asin) <= 10
              AND created_at >= NOW() - (%s || ' days')::interval
              {"AND asin IN (SELECT asin FROM competitors)" if competitors_only else ""}
            ORDER BY created_at ASC;
            """, conn, params=(str(int(days)),))
        conn.close()
        return _finish_history(df)
    except Exception as e:
        st.error(f"Не читается история метрик: {e}")
        return pd.DataFrame()


# колонки, которые groupby().last() в build_calc_df берёт как «последнее НЕпустое значение»
_SNAP_NULLABLE = ["source", "rating", "review_count", "histogram_json", "image_url",
                  "bsr", "bsr_num", "price", "note"]
_SNAP_ALWAYS = ["coupon", "prime_excl", "list_price", "discount", "deal_info"]   # уже без NULL (COALESCE)


def _snapshot_to_frame(raw):
    """Две строки на ASIN в форме, которую ждёт build_calc_df: предыдущий ряд (рейтинг/отзывы «как есть»)
    и последний (последние непустые значения)."""
    last = raw.drop(columns=["prev_rating", "prev_review_count"])
    prev = pd.DataFrame({
        "asin": raw["asin"], "rating": raw["prev_rating"], "review_count": raw["prev_review_count"],
        "created_at": pd.to_datetime(raw["created_at"], utc=True) - pd.Timedelta(seconds=1)})
    for c in last.columns:
        if c not in prev.columns:
            prev[c] = None
    df = pd.concat([prev[last.columns], last], ignore_index=True).sort_values("created_at", kind="stable")
    return _finish_history(df.reset_index(drop=True))


def _read_latest_table(days):
    """Готовая таблица asin_latest (обновляется при записи замеров). None — таблицы нет или ошибка.
    Значения старше выбранного периода обнуляем: расчёт по сырой истории видел только окно периода,
    поэтому рейтинг месячной давности при периоде 7 дней не должен попадать в таблицу."""
    try:
        cut = "NOW() - (%(d)s || ' days')::interval"
        cols = (["asin"]
                + [f"CASE WHEN ts_{c} >= {cut} THEN {c} END AS {c}" for c in _SNAP_NULLABLE]
                + _SNAP_ALWAYS + ["created_at"]
                + [f"CASE WHEN prev_created_at >= {cut} THEN prev_rating END AS prev_rating",
                   f"CASE WHEN prev_created_at >= {cut} THEN prev_review_count END AS prev_review_count"])
        conn = _conn()
        raw = pd.read_sql(f"SELECT {', '.join(cols)} FROM asin_latest WHERE created_at >= {cut} "
                          "ORDER BY created_at ASC;", conn, params={"d": str(int(days))})
        conn.close()
        return raw
    except Exception:
        return None


@st.cache_resource(show_spinner=False)
def _snapshot_backfill_state():
    return {"done": False}


def _load_latest_snapshot(days):
    """Срез «как для build_calc_df» без выкачки всей истории.
    1) читаем готовую asin_latest; если её нет/пуста — один раз за процесс заполняем целиком;
    2) если и это не вышло — считаем тем же агрегатом на лету по asin_metrics;
    None при любой ошибке — вызывающий откатится на полную историю."""
    if not DATABASE_URL:
        return pd.DataFrame()
    try:
        raw = _read_latest_table(days)
        if (raw is None or raw.empty):
            st_ = _snapshot_backfill_state()
            if not st_["done"]:
                st_["done"] = True
                _refresh_latest_snapshot()          # полный пересчёт (один раз, потом поддерживается записью)
                raw = _read_latest_table(days)
        if raw is not None and not raw.empty:
            return _snapshot_to_frame(raw)
        if raw is not None and raw.empty:
            return pd.DataFrame(columns=["asin", "created_at"] + _SNAP_NULLABLE + _SNAP_ALWAYS)
    except Exception:
        pass
    return _load_latest_live(days)


def _load_latest_live(days):
    """Тот же срез, но агрегатом по asin_metrics (запасной путь)."""
    try:
        agg = ",\n".join(
            [f"(array_agg({c} ORDER BY created_at DESC) FILTER (WHERE {c} IS NOT NULL))[1] AS {c}"
             for c in _SNAP_NULLABLE]
            + [f"(array_agg({c} ORDER BY created_at DESC))[1] AS {c}" for c in _SNAP_ALWAYS])
        sql = f"""
            WITH b AS (
                SELECT {_HISTORY_COLS},
                       ROW_NUMBER() OVER (PARTITION BY asin ORDER BY created_at DESC) AS rn
                FROM asin_metrics
                WHERE asin NOT LIKE 'HTTP%%' AND LENGTH(asin) <= 10
                  AND created_at >= NOW() - (%s || ' days')::interval
            )
            SELECT l.*, p.rating AS prev_rating, p.review_count AS prev_review_count
            FROM (SELECT asin, {agg}, MAX(created_at) AS created_at FROM b GROUP BY asin) l
            LEFT JOIN (SELECT asin, rating, review_count FROM b WHERE rn = 2) p USING (asin)
            ORDER BY l.created_at ASC;"""
        conn = _conn()
        raw = pd.read_sql(sql, conn, params=(str(int(days)),))
        conn.close()
        if raw.empty:
            return pd.DataFrame(columns=["asin", "created_at"] + _SNAP_NULLABLE + _SNAP_ALWAYS)
        return _snapshot_to_frame(raw)
    except Exception:
        return None


@st.cache_data(ttl=600, show_spinner="Загружаю историю замеров…", max_entries=8)
def get_full_history(days=120):
    """История метрик за период. Кэш обязателен: без него запрос на сотни тысяч
    строк повторялся при каждом клике — отсюда «экран думает» на переключении вкладок.
    Сбрасывается после сбора через st.cache_data.clear()."""
    return _load_history(days)


@st.cache_data(ttl=600, show_spinner="Загружаю историю конкурентов…", max_entries=4)
def get_competitors_history(days=90):
    """История только по конкурентам и позициям их групп: в разы меньше полной."""
    return _load_history(days, competitors_only=True)


@st.cache_data(ttl=600, show_spinner=False, max_entries=8)
def get_latest_two(days=120):
    """Лёгкая версия истории для разделов без графиков: по два ряда на ASIN.
    Если лёгкий запрос не сработал — берём полную историю, как раньше."""
    df = _load_latest_snapshot(days)
    return df if df is not None else get_full_history(days)


DICT_COLS = ["asin", "parent_asin", "category", "subcategory", "product_type", "brand", "market"]
# порядок алиасов = приоритет (первый найденный побеждает). Заточено под SPR Алёны:
# ASIN | категория | категории (Mens LS 165) | плотность | тип | Parent group | Category+parent | Архив …
DICT_ALIASES = {
    "asin": ["asin", "child", "child asin", "child_asin", "sku asin", "asin child"],
    "category": ["category+parent", "category + parent", "категория", "category", "cat"],
    "subcategory": ["parent group", "parent_group", "subcategory", "sub category", "sub_category", "подкатегория", "subcat",
                    "категории"],
    "product_type": ["тип", "product type", "product_type", "type", "вид", "вид товара", "kind", "плотность"],
    "brand": ["brand", "бренд"],
    "market": ["market", "country", "страна", "marketplace", "рынок"],
    "archive": ["архив", "archive", "archived"],
    # parent_asin последним: иначе «parent» перехватит «Parent group»
    "parent_asin": ["parent asin", "parent_asin", "парент", "родитель", "parent"],
}
DICT_COLS_ALL = DICT_COLS + ["archive"]


def ensure_dict_table():
    if not DATABASE_URL or st.session_state.get('_ensure_dict_table_ok'):
        return
    st.session_state['_ensure_dict_table_ok'] = True
    try:
        conn = _conn()
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS asin_dictionary (
                    asin TEXT PRIMARY KEY,
                    parent_asin TEXT,
                    category TEXT,
                    subcategory TEXT,
                    product_type TEXT,
                    brand TEXT,
                    market TEXT,
                    updated_at TIMESTAMPTZ DEFAULT NOW()
                );
                """)
        conn.commit()
        conn.close()
    except Exception:
        pass


@st.cache_data(ttl=180, show_spinner=False)
def get_dictionary():
    if not DATABASE_URL:
        return pd.DataFrame(columns=DICT_COLS)
    try:
        conn = _conn()
        df = pd.read_sql("SELECT " + ", ".join(DICT_COLS)
                         + ", COALESCE(manual_cat, '') AS manual_cat"
                         + ", COALESCE(title, '') AS title FROM asin_dictionary", conn)
        conn.close()
        return df
    except Exception:
        return pd.DataFrame(columns=DICT_COLS)


def normalize_dict_df(raw: pd.DataFrame) -> pd.DataFrame:
    """Приводит любой справочник (CSV/XLSX/Google Sheet) к DICT_COLS по алиасам колонок."""
    cols = {c: str(c).strip().lower() for c in raw.columns}
    mapping = {}
    for target, aliases in DICT_ALIASES.items():
        for a in aliases:                       # приоритет по порядку алиасов
            for c, lc in cols.items():
                if c in mapping.values():
                    continue
                if lc == a or (len(a) > 3 and lc.startswith(a)):
                    mapping[target] = c
                    break
            if target in mapping:
                break
    out = pd.DataFrame()
    for t in DICT_COLS_ALL:
        out[t] = raw[mapping[t]].astype(str).str.strip() if t in mapping else ""
    # архивные позиции выкидываем (в SPR колонка «Архив» с пометкой)
    if "archive" in mapping:
        arch = out["archive"].str.lower().isin(["1", "true", "да", "yes", "архив", "x", "+"])
        out = out[~arch]
    out = out.drop(columns=["archive"])
    out["asin"] = out["asin"].apply(lambda v: extract_asin(v) or "")
    out = out[out["asin"].str.len() == 10].copy()
    out["parent_asin"] = out["parent_asin"].apply(lambda v: extract_asin(v) or "")
    out["market"] = out["market"].str.upper().str.strip()
    out.loc[~out["market"].isin(MARKET_DOMAINS), "market"] = ""
    out = out.replace({"nan": "", "None": ""}).drop_duplicates("asin", keep="last")
    return out.reset_index(drop=True)


def save_dictionary(df: pd.DataFrame, replace: bool):
    ensure_dict_table()
    conn = _conn()
    with conn.cursor() as cur:
        if replace:
            cur.execute("DELETE FROM asin_dictionary;")
        for r in df.itertuples(index=False):
            cur.execute(
                """
                INSERT INTO asin_dictionary (asin, parent_asin, category, subcategory, product_type, brand, market, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (asin) DO UPDATE SET
                    parent_asin = EXCLUDED.parent_asin, category = EXCLUDED.category,
                    subcategory = EXCLUDED.subcategory, product_type = EXCLUDED.product_type,
                    brand = EXCLUDED.brand,
                    market = CASE WHEN EXCLUDED.market <> '' THEN EXCLUDED.market ELSE asin_dictionary.market END,
                    updated_at = NOW();
                """,
                (r.asin, r.parent_asin, r.category, r.subcategory, r.product_type, r.brand, r.market))
    conn.commit()
    conn.close()


def parse_asin_batch(text, existing, default_market=None):
    """Разбирает пачку ASIN/ссылок. Возвращает (new_codes, dup_codes, invalid_tokens, markets, dup_in_batch)."""
    raw_list = [a.strip() for a in re.split(r"[\s,;]+", text or "") if a.strip()]
    seen, new, dups, invalid, markets, batch_dups = set(), [], [], [], {}, []
    existing = set(existing)
    for tok in raw_list:
        code = extract_asin(tok)
        if not code or len(code) != 10:
            invalid.append(tok)
            continue
        if code in seen:
            batch_dups.append(code)
            continue
        seen.add(code)
        mk = None
        tail = tok.split(":")[-1].upper()
        if ":" in tok and tail in MARKET_DOMAINS:
            mk = tail
        else:
            # длинные домены первыми: иначе «amazon.com» съедает «amazon.com.be»,
            # «amazon.com.mx» и «amazon.com.au»
            low = tok.lower()
            for k, dom in sorted(MARKET_DOMAINS.items(), key=lambda kv: -len(kv[1])):
                if dom in low:
                    mk = k
                    break
        if not mk and default_market in MARKET_DOMAINS:
            mk = default_market
        if mk:
            markets[code] = mk
        (dups if code in existing else new).append(code)
    return new, dups, invalid, markets, batch_dups


def set_markets_bulk(pairs):
    """{asin: страна} — перезаписывает страну в справочнике, в отличие от save_markets."""
    _log_action("Смена страны", len(pairs or {}))
    if not pairs:
        return 0
    from psycopg2 import extras as _ex
    ensure_dict_table()
    conn = _conn()
    with conn.cursor() as cur:
        _ex.execute_values(
            cur,
            """
            INSERT INTO asin_dictionary (asin, market, updated_at) VALUES %s
            ON CONFLICT (asin) DO UPDATE SET market = EXCLUDED.market, updated_at = NOW();
            """,
            [(a, m, datetime.datetime.now(datetime.timezone.utc)) for a, m in pairs.items()],
            page_size=200)
    conn.commit()
    conn.close()
    st.cache_data.clear()
    return len(pairs)


def save_markets(markets):
    if not markets:
        return
    ensure_dict_table()
    conn = _conn()
    with conn.cursor() as cur:
        for code, mk in markets.items():
            cur.execute("INSERT INTO asin_dictionary (asin, market) VALUES (%s, %s) "
                        "ON CONFLICT (asin) DO UPDATE SET market = EXCLUDED.market, updated_at = NOW();", (code, mk))
    conn.commit()
    conn.close()


def ensure_schema():
    """Схема и индексы — один раз за сессию, а не при каждом чтении."""
    if st.session_state.get("_schema_ok"):
        return
    _collector_ensure_schema()
    st.session_state["_schema_ok"] = True


def ensure_settings_table():
    if not DATABASE_URL or st.session_state.get("_settings_table_ok"):
        return
    st.session_state["_settings_table_ok"] = True
    try:
        conn = _conn()
        with conn.cursor() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS radar_settings ("
                        "key TEXT PRIMARY KEY, value TEXT, updated_at TIMESTAMPTZ DEFAULT NOW());")
        conn.commit()
        conn.close()
    except Exception:
        pass


@st.cache_data(ttl=120, show_spinner=False)
def _read_setting(key):
    try:
        conn = _conn()
        with conn.cursor() as cur:
            cur.execute("SELECT value FROM radar_settings WHERE key = %s", (key,))
            row = cur.fetchone()
        conn.close()
        return row[0] if row else None
    except Exception:
        return None


def get_setting(key, default=None):
    ensure_settings_table()
    val = _read_setting(key)
    return default if val is None else val


def set_setting(key, value):
    ensure_settings_table()
    _read_setting.clear()      # сбросить кэш чтения
    try:
        conn = _conn()
        with conn.cursor() as cur:
            cur.execute("INSERT INTO radar_settings (key, value) VALUES (%s, %s) "
                        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW();",
                        (key, str(value)))
        conn.commit()
        conn.close()
    except Exception:
        pass


OWN_BRANDS_DEFAULT = "Merino.tech"
# конкурент с меньшим числом отзывов не считается «лучшим»: один-два отзыва
# дают 5.0 и портят сравнение
COMP_MIN_REVIEWS = int(os.environ.get("COMP_MIN_REVIEWS", "20"))


@st.cache_data(ttl=120, show_spinner=False)
def own_brands():
    raw = get_setting("own_brands", OWN_BRANDS_DEFAULT)
    return [b.strip().lower() for b in str(raw).split(",") if b.strip()]


def is_own_brand(brand):
    b = str(brand or "").lower()
    return any(ob and ob in b for ob in own_brands())


def enrich_dictionary_from_api(res: dict):
    """Пишет parent / категорию / страну из structured API в справочник.
    Значения из загруженного spr не затираются — они приоритетнее."""
    asin = res.get("asin")
    if not asin:
        return
    path = [x.strip() for x in (res.get("category_path") or "").split("›") if x.strip()]
    category = path[-1] if path else ""
    subcat = path[-2] if len(path) > 1 else ""
    ensure_dict_table()
    conn = _conn()
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO asin_dictionary (asin, parent_asin, category, subcategory, market, updated_at)
            VALUES (%s, %s, %s, %s, %s, NOW())
            ON CONFLICT (asin) DO UPDATE SET
                parent_asin = COALESCE(NULLIF(asin_dictionary.parent_asin, ''), EXCLUDED.parent_asin),
                category    = COALESCE(NULLIF(asin_dictionary.category, ''), EXCLUDED.category),
                subcategory = COALESCE(NULLIF(asin_dictionary.subcategory, ''), EXCLUDED.subcategory),
                market      = COALESCE(NULLIF(asin_dictionary.market, ''), EXCLUDED.market),
                updated_at  = NOW();
            """,
            (asin, res.get("parent_asin") or "", category, subcat, res.get("source") or ""))
        # бренд и название — если API их отдал
        if res.get("brand") or res.get("title"):
            cur.execute(
                """
                UPDATE asin_dictionary
                SET brand = COALESCE(NULLIF(%s, ''), brand),
                    title = COALESCE(NULLIF(%s, ''), title),
                    updated_at = NOW()
                WHERE asin = %s;
                """, (str(res.get("brand") or "")[:60], str(res.get("title") or "")[:200], asin))
    conn.commit()
    conn.close()


def gsheet_to_csv_url(url: str) -> str:
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", url)
    if not m:
        return url
    gid = re.search(r"[#&?]gid=(\d+)", url)
    return f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv" + (f"&gid={gid.group(1)}" if gid else "")


GROUP_LABELS = {"category": "Категория", "subcategory": "Подкатегория", "product_type": "Вид",
                "parent_asin": "Parent", "brand": "Бренд", "market": "Страна"}


def parse_hist(raw):
    if not raw:
        return None
    try:
        h = json.loads(raw) if isinstance(raw, str) else raw
        return {str(k): int(v) for k, v in h.items()}
    except Exception:
        return None


GH_REPO = os.environ.get("GITHUB_REPO", "maximumstores/merino-rating-radar")
BROWSER_RUN_LIMIT = int(os.environ.get("BROWSER_RUN_LIMIT", "80"))


ON_CLOUDRUN = os.environ.get("RUNNER") == "cloudrun"
RUN_WHERE = "в Google Cloud" if ON_CLOUDRUN else "на серверах GitHub"


def dispatch_cloudrun_job(force=True, scope="all"):
    """Запускает задание сбора rr-collect в Cloud Run (10 задач) с нужным срезом. Возвращает (ok, сообщение)."""
    _log_action("Запуск сбора (Cloud Run)", 1, scope)
    import gcp_run
    return gcp_run.run_collect(scope=scope, force=force)


def dispatch_github_run(force=True, workflow="collect.yml", scope="all"):
    """Запускает сбор в GitHub Actions (в Cloud Run — задание rr-collect). Возвращает (ok, сообщение)."""
    if ON_CLOUDRUN:
        return dispatch_cloudrun_job(force=force, scope=scope)
    _log_action("Запуск сбора (GitHub)", 1, scope)
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        return False, "Не задан GITHUB_TOKEN — добавь personal access token с правом actions:write в Secrets"
    try:
        import requests
        r = requests.post(
            f"https://api.github.com/repos/{GH_REPO}/actions/workflows/{workflow}/dispatches",
            headers={"Authorization": f"Bearer {token}",
                     "Accept": "application/vnd.github+json"},
            json={"ref": "main", "inputs": {"force": "true" if force else "false",
                                            "scope": scope}},
            timeout=30)
        if r.status_code == 204:
            what = {"all": "весь список", "child": "чайлды", "parent": "паренты",
                    "competitor": "конкуренты"}.get(scope, scope)
            return True, f"Запущено в GitHub Actions: {what}"
        return False, f"GitHub ответил {r.status_code}: {r.text[:200]}"
    except Exception as e:
        return False, str(e)


def actions_button(key, label=None, scope="all", ptype="primary"):
    label = label or f"🚀 Запустить сбор {RUN_WHERE}"
    if st.button(label, key=key, type=ptype, width="stretch",
                 help=f"Сбор пойдёт {RUN_WHERE} в 10 параллельных потоков. "
                      "Вкладку можно закрыть, отчёты придут в Telegram."):
        ok, msg = dispatch_github_run(scope=scope)
        if ok:
            st.success(f"{msg}. Идёт 5–10 минут, потом придут отчёты в Telegram. "
                       "Данные в дашборде появятся после «🔄 Обновить данные из базы».")
            if not ON_CLOUDRUN:
                st.markdown(f"[Смотреть ход прогона на GitHub →](https://github.com/{GH_REPO}/actions)")
        else:
            st.error(msg)


def run_collection(items, label="Прогон"):
    _log_action("Запуск сбора (браузер)", len(items or []), label)
    items = with_market(items)
    use_api = st.session_state.get("use_api_mode", True)
    ensure_schema()
    run_id = start_run(len(items))

    if len(items) > BROWSER_RUN_LIMIT:
        st.warning(f"В списке {len(items)} позиций. Сбор в браузере на такой длине часто обрывается — "
                   f"Streamlit разрывает соединение. Надёжнее запустить {RUN_WHERE}: "
                   f"10 параллельных шардов, несколько минут, вкладку можно закрыть.", icon="⚠️")
        actions_button(f"gh_run_{label}_{len(items)}")
        st.caption("Если всё же нужен сбор здесь — он пойдёт ниже, но может не дойти до конца.")

    st.session_state["stop_run"] = False
    head_l, head_r = st.columns([3, 1])
    head_l.markdown(f"**{label}** — {len(items)} позиций")
    stop_slot = head_r.empty()
    stop_slot.button("⏹ Стоп", key=f"stop_btn_{run_id}", width="stretch",
                     on_click=lambda: st.session_state.update(stop_run=True),
                     help="Остановить прогон — уже собранные позиции сохранятся")

    progress = st.progress(0.0, text=f"0/{len(items)}")
    cur_slot = st.empty()      # какой ASIN сейчас обрабатывается
    log_box = st.empty()
    log_lines = []
    ok = 0
    stopped = False

    def _dom_for(txt):
        low = str(txt).lower()
        for code, dom in MARKET_DOMAINS.items():
            if dom in low or low.endswith(":" + code.lower()):
                return dom
        return "amazon.com.be"

    for i, item in enumerate(items, 1):
        if st.session_state.get("stop_run"):
            stopped = True
            log_lines.append(f"⏹ Остановлено на {i - 1}/{len(items)}")
            log_box.code("\n".join(log_lines[-15:]))
            break

        code = extract_asin(item) or str(item)
        cur_slot.markdown(
            f"<div class='muted'>Сейчас: <a href='https://www.{_dom_for(item)}/dp/{code}' target='_blank' "
            f"style='font-family:ui-monospace,Menlo,monospace;font-weight:600;color:#0071e3;"
            f"text-decoration:none'>{code}</a> &nbsp;·&nbsp; {i} из {len(items)}</div>",
            unsafe_allow_html=True)
        def _log(msg, _lines=log_lines, _code=code):
            _lines.append(f"{_code} {msg.strip()}" if not msg.strip().startswith("===") else msg)
            log_box.code("\n".join(_lines[-15:]))
        try:
            res = check_asin_api(item, log=_log) if use_api else check_asin(item, log=_log)
        except Exception as e:
            _log(f"Ошибка {item}: {e}")
            res = {"asin": extract_asin(item), "source": "none", "rating": None, "count": None,
                   "hist": {}, "image_url": None, "bsr": None, "note": f"ошибка сбора: {e}"[:200]}
        try:
            save_to_db(res)   # пишем даже неудачный замер — иначе дыра в истории
        except Exception as e:
            _log(f"Не сохранился {item}: {e}")
        # всё, что API вернул о товаре — сразу в справочник: бренд, название, parent, категория
        if any(res.get(k) for k in ("parent_asin", "category_path", "brand", "title")):
            try:
                enrich_dictionary_from_api(res)
            except Exception:
                pass
        if res.get("source") in VALID_SOURCES:
            ok += 1
        progress.progress(i / len(items), text=f"{i}/{len(items)}")
    stop_slot.empty()
    cur_slot.empty()
    st.cache_data.clear()      # свежие данные вместо кэша
    finish_run(run_id, ok, "stopped" if stopped else "done")
    st.session_state["last_auto_run"] = time.time()
    st.session_state["stop_run"] = False
    msg = (f"{label} остановлен: собрано {ok} из {len(items)}."
           if stopped else f"{label} завершён: {ok}/{len(items)} успешно.")
    if not stopped and NOTIFIER_OK and st.session_state.get("tg_notify_on", True):
        # в прогоне конкурентов портфельных позиций нет — незачем слать пустой отчёт
        run_codes = {extract_asin(str(i)) for i in items}
        has_portfolio = bool(run_codes & set(tracked_kind))
        try:
            notifier.process_updates()
            if has_portfolio:
                res = notifier.notify_portfolios(header="Rating Radar — сбор завершён")
                msg += " Telegram: " + " · ".join(f"{k} {v[0]}/{v[1]}" for k, v in res.items()) + "."
        except Exception as e:
            msg += f" Telegram: ошибка отправки ({e})."

        # сводка по конкурентам — по тем странам, что были в прогоне
        try:
            import comp_report
            touched = set()
            comp_pairs = get_competitors()
            if not comp_pairs.empty:
                run_asins = {extract_asin(str(i)) for i in items}
                touched = set(comp_pairs[comp_pairs["asin"].isin(run_asins)]["market"])
            for mkt in sorted(touched):
                rep = comp_report.build_report(country=mkt)
                if not rep or mkt not in rep:
                    continue
                ch = notifier.channel_for_country(mkt)
                okn, tot = notifier.broadcast(rep[mkt], channel=ch)
                msg += f" Конкуренты {mkt}: {okn}/{tot}."
        except Exception as e:
            msg += f" Сводка конкурентов: ошибка ({e})."
    st.success(msg)
    st.rerun()


# ==================== РАСХОД РЕСУРСОВ (шапка) ====================
ACTIONS_MINUTES_LIMIT = int(os.environ.get("ACTIONS_MINUTES_LIMIT", "2000"))   # бесплатный план, только для приватного репо


@st.cache_data(ttl=900, show_spinner=False)
def get_scrapingdog_credits():
    """Кредиты Scrapingdog: {limit, used, pack}. Ответ API содержит email и ключ — наружу отдаём только нужные поля."""
    key = os.environ.get("SCRAPINGDOG_API_KEY", "")
    if not key:
        return None
    try:
        import requests
        r = requests.get("https://api.scrapingdog.com/account", params={"api_key": key}, timeout=10)
        r.raise_for_status()
        d = r.json()
        return {"limit": int(d["requestLimit"]), "used": int(d["requestUsed"]), "pack": str(d.get("pack") or "")}
    except Exception:
        return None


@st.cache_data(ttl=10800, show_spinner=False)
def get_actions_usage():
    """Минуты GitHub Actions за текущий месяц по запускам collect.yml и bot.yml.
    Считаем так, как биллит GitHub: каждая джоба округляется вверх до минуты (Linux x1).
    Публичный репозиторий минуты не тратит — флаг private нужен, чтобы показать «лимита нет»."""
    try:
        import math
        import requests
        from concurrent.futures import ThreadPoolExecutor
        hdr = {"Accept": "application/vnd.github+json"}
        tok = os.environ.get("GITHUB_TOKEN", "")
        if tok:
            hdr["Authorization"] = f"Bearer {tok}"
        base = f"https://api.github.com/repos/{GH_REPO}"

        def get(path, **params):
            r = requests.get(base + path, headers=hdr, params=params, timeout=20)
            r.raise_for_status()
            return r.json()

        def ts(x):
            return datetime.datetime.fromisoformat(x.replace("Z", "+00:00"))

        repo = get("")
        month_start = datetime.datetime.now(datetime.timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)

        def runs(wf):
            out, page = [], 1
            while page <= 10:
                rs = get(f"/actions/workflows/{wf}/runs", per_page=100, page=page,
                         created=f">={month_start:%Y-%m-%d}").get("workflow_runs", [])
                out += rs
                if len(rs) < 100:
                    break
                page += 1
            return out

        def run_minutes(run):
            js = get(f"/actions/runs/{run['id']}/jobs", per_page=100).get("jobs", [])
            return sum(math.ceil((ts(j["completed_at"]) - ts(j["started_at"])).total_seconds() / 60)
                       for j in js if j.get("started_at") and j.get("completed_at"))

        collect_runs = runs("collect.yml")
        with ThreadPoolExecutor(8) as ex:
            used = sum(ex.map(run_minutes, collect_runs))
        # у бота одна джоба на запуск — берём длительность запуска, без лишних запросов
        used += sum(math.ceil((ts(r["updated_at"]) - ts(r["run_started_at"])).total_seconds() / 60)
                    for r in runs("bot.yml") if r.get("status") == "completed" and r.get("run_started_at"))
        return {"used": int(used), "private": bool(repo.get("private")), "limit": ACTIONS_MINUTES_LIMIT,
                "month": f"{month_start:%m.%Y}"}
    except Exception:
        return None


def _fmt_int(n):
    return f"{int(n):,}".replace(",", " ")


def render_usage_caption():
    parts = []
    sd = get_scrapingdog_credits()
    if sd:
        parts.append(f"Scrapingdog: использовано **{_fmt_int(sd['used'])}** из {_fmt_int(sd['limit'])} · "
                     f"осталось **{_fmt_int(max(0, sd['limit'] - sd['used']))}**")
    gh = None if ON_CLOUDRUN else get_actions_usage()
    if gh:
        if gh["private"]:
            parts.append(f"GitHub Actions ({gh['month']}): **{_fmt_int(gh['used'])}** из {_fmt_int(gh['limit'])} мин · "
                         f"осталось **{_fmt_int(max(0, gh['limit'] - gh['used']))}**")
        else:
            parts.append(f"GitHub Actions ({gh['month']}): **{_fmt_int(gh['used'])}** мин · репозиторий публичный, лимита нет")
    if parts:
        st.caption(" · ".join(parts))


# дверь: шапка уже показывает цифры сборов, поэтому вход проверяем до неё
_login_gate()

# ==================== ШАПКА ====================
hdr_l, hdr_r = st.columns([3, 2])
with hdr_l:
    st.title("⭐ Merino Ratings")
    st.markdown("<div class='muted'>Мониторинг качества листингов и аналитика портфеля</div>", unsafe_allow_html=True)
with hdr_r:
    last_run = get_last_run()
    if last_run is not None:
        started_kyiv = pd.to_datetime(last_run["started_at"]).tz_convert(ZoneInfo("Europe/Kyiv"))
        status_label = {"done": "завершён", "stopped": "остановлен"}.get(last_run["status"], "в процессе")
        shards = int(last_run.get("shards") or 1)
        st.info(
            f"Последний сбор: **{started_kyiv:%d.%m.%Y %H:%M}** (Киев) · {status_label} · "
            f"валидных **{int(last_run['ok_count'] or 0)} / {int(last_run['asin_count'] or 0)}**"
            + (f" · шардов {shards}" if shards > 1 else ""))
        try:
            render_usage_caption()
        except Exception:
            pass
    else:
        st.warning("История сборов пуста")
    # какой бот за что отвечает — видно сразу в шапке
    def _pill(url, text):
        return (f"<a href='{url}' target='_blank' style='display:inline-block;background:#229ED9;"
                f"color:#fff;padding:5px 13px;border-radius:999px;font-size:12.5px;font-weight:600;"
                f"text-decoration:none;margin:0 6px 4px 0'>✈️ {text}</a>")

    _parent_bot, _child_bot = "RatingRadar_bot", None
    if NOTIFIER_OK:
        try:
            _parent_bot = notifier.bot_username("radar") or _parent_bot
            # отдельный бот только если токен реально другой
            if notifier.channel_token("radar_child") != notifier.channel_token("radar"):
                _child_bot = notifier.bot_username("radar_child")
        except Exception:
            pass

    pills = _pill(f"https://t.me/{_parent_bot}", f"Паренты — @{_parent_bot}")
    if _child_bot and _child_bot != _parent_bot:
        pills += _pill(f"https://t.me/{_child_bot}", f"Чайлды — @{_child_bot}")
        note = "по одному боту на портфель · подписка: /start"
    else:
        # без диагностики непонятно, чего не хватает: секрета, перезапуска или токен битый
        _raw = (os.environ.get("TELEGRAM_BOT_TOKEN_CHILD") or "").strip()
        if not _raw:
            why = "секрета TELEGRAM_BOT_TOKEN_CHILD нет в Secrets"
        elif NOTIFIER_OK and notifier.channel_token("radar_child") == notifier.channel_token("radar"):
            why = (f"секрет виден (…{_raw[-6:]}), но notifier загрузился раньше — "
                   "Manage app → ⋮ → Reboot app")
        else:
            _u, _e = (notifier.bot_username("radar_child", with_error=True)
                      if NOTIFIER_OK else (None, "notifier не импортирован"))
            why = f"Telegram не принял токен: {_e}"
        note = f"чайлды и паренты идут в один бот · {why}"
    st.markdown(f"<div style='margin-top:6px'>{pills}"
                f"<div class='muted' style='margin-top:2px'>{note}</div></div>",
                unsafe_allow_html=True)

def ensure_kind_column():
    if not DATABASE_URL or st.session_state.get('_ensure_kind_column_ok'):
        return
    st.session_state['_ensure_kind_column_ok'] = True
    try:
        conn = _conn()
        with conn.cursor() as cur:
            cur.execute("ALTER TABLE tracked_asins ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'child';")
        conn.commit()
        conn.close()
    except Exception:
        pass


@st.cache_data(ttl=120, show_spinner=False)
def get_tracked_with_kind():
    """{asin: 'child'|'parent'}"""
    ensure_schema()
    ensure_kind_column()
    try:
        conn = _conn()
        df = pd.read_sql("SELECT asin, COALESCE(kind, 'child') AS kind FROM tracked_asins ORDER BY asin", conn)
        conn.close()
        return dict(zip(df["asin"], df["kind"]))
    except Exception:
        return {a: "child" for a in get_tracked_asins()}


KIND_LABEL = {"child": "Чайлд", "parent": "Парент", "competitor": "Конкурент"}
# разбираем накопившиеся команды бота (/start и др.) — работает без отдельного воркера
@st.cache_resource(show_spinner=False)
def _bot_poll_state():
    return {"t": 0.0}


if NOTIFIER_OK and notifier.BOT_TOKEN and not ON_CLOUDRUN:
    # в Google команды ботов разбирает задание rr-bot по расписанию.
    # до 10 запросов к Telegram на каждый клик по разделу тормозили переключение;
    # команды ботов к тому же разбирает bot.yml раз в 10 минут, так что здесь хватает редкого опроса
    _bp = _bot_poll_state()
    if time.time() - _bp["t"] > 120:
        _bp["t"] = time.time()
        try:
            notifier.process_all_channels()
        except Exception:
            pass

tracked_kind = get_tracked_with_kind()
tracked = list(tracked_kind.keys())
tracked_by_kind = {k: [a for a, kk in tracked_kind.items() if kk == k] for k in KIND_LABEL}
asin_market_map = dict(get_asin_markets_map(tuple(tracked)))
_t_hist = time.time()

# замер скорости. Показываем цифры ПРЕДЫДУЩЕГО прогона: хвост скрипта
# исполняется не всегда (в прогнозе есть st.stop()), а сайдбар свёрнут.
_who = st.session_state.get("auth_email", "")
if _who and _who != "local":
    _wc1, _wc2 = st.columns([6, 1])
    _wc1.markdown(f"<div style='color:#6e6e73;font-size:13px;margin-top:6px'>👤 {_who}</div>",
                  unsafe_allow_html=True)
    _wc2.button("Выйти", key="logout_btn", width="stretch", on_click=st.logout)

_prev = st.session_state.get("_db_last")
if _prev and st.session_state.get("perf_show", True):
    _stg = _prev.get("stages") or {}
    _stg_txt = (" · этапы: " + ", ".join(f"{k} {v:.2f}" for k, v in _stg.items())) if _stg else ""
    st.caption(f"⏱ прошлый показ {_prev['sec']:.2f} с · БД: соединений взято "
               f"{_prev['taken']}, новых {_prev['opened']}, "
               f"на подключения {_prev['ms']:.0f} мс{_stg_txt}")

st.session_state["_db_stats"] = {"taken": 0, "opened": 0, "ms": 0.0}
st.session_state["_page_t0"] = _time.perf_counter()
_STAGES = {}          # секунды по этапам текущего прогона — для строки «⏱» на следующем
_stage_t = _time.perf_counter()


def _stage(name):
    """Фиксирует, сколько прошло с прошлой отметки."""
    global _stage_t
    now = _time.perf_counter()
    _STAGES[name] = now - _stage_t
    _stage_t = now


def _perf_snapshot():
    """Сохраняет замер текущего прогона — покажем его на следующем."""
    d = st.session_state.get("_db_stats", {})
    st.session_state["_db_last"] = {
        "sec": _time.perf_counter() - st.session_state.get("_page_t0", _time.perf_counter()),
        "taken": d.get("taken", 0), "opened": d.get("opened", 0), "ms": d.get("ms", 0.0),
        "stages": dict(_STAGES)}


# Разделы, которым нужен только последний замер по каждому ASIN. Для них не грузим всю историю
# (иначе каждый клик ждёт сотни тысяч строк, а прогон с добавлением ASIN легко прервать повторным кликом).
# Полная история — только в разделах с графиками/динамикой/прогнозом/конкурентами; для неизвестного раздела — тоже полная.
_LIGHT_SECTIONS = {"📋 Портфель (Чайлд)", "📋 Портфель (Парент)", "⭐ Рейтинги", "🧠 AI-анализ",
                   "⚙️ Сбор и управление", "👥 Активность дашборда", "ℹ️ Как это работает"}
_nav_early = st.session_state.get("nav_section") or "📋 Портфель (Чайлд)"
_period_days = int(st.session_state.get("period_days_sel", 30))   # 30 = значение по умолчанию у селектора
if _nav_early in _LIGHT_SECTIONS:
    full_df = get_latest_two(_period_days)
elif _nav_early == "🥊 Конкуренты":
    full_df = get_competitors_history(max(_period_days, 90))
else:
    full_df = get_full_history(_period_days)
st.session_state["full_df_sec"] = time.time() - _t_hist
_stage("история")
ensure_dict_table()


@st.cache_resource(show_spinner=False)
def _ensure_all_schemas():
    """CREATE TABLE/INDEX IF NOT EXISTS — один раз на процесс, а не на каждый клик."""
    try:
        ensure_schema()              # схема + индексы (без них выборки медленные)
        ensure_reviews_schema()      # таблицы отзывов — до первого сбора
        ensure_competitor_schema()   # comp_group / title в справочнике
    except Exception:
        return False
    return True


_ensure_all_schemas()
dict_df = get_dictionary()
dict_map = dict_df.set_index("asin").to_dict("index") if not dict_df.empty else {}
# страна из справочника имеет приоритет над каскадом
for a, row in dict_map.items():
    if row.get("market") in MARKET_DOMAINS and a in asin_market_map:
        asin_market_map[a] = row["market"]


def with_market(asin_list):
    """Коллектор понимает страну только из ссылки (extract_asin_and_market смотрит на домен),
    поэтому ASIN со страной из справочника или суффиксом :XX превращаем в полный URL."""
    out = []
    for a in asin_list:
        a = str(a).strip()
        if a.lower().startswith("http"):
            out.append(a)
            continue
        code = extract_asin(a)
        mk = None
        tail = a.split(":")[-1].upper()
        if ":" in a and tail in MARKET_DOMAINS:
            mk = tail
        elif code in dict_map and dict_map[code].get("market") in MARKET_DOMAINS:
            mk = dict_map[code]["market"]
        out.append(f"https://www.{MARKET_DOMAINS[mk]}/dp/{code}" if mk else code)
    return out

# ==================== РАСЧЁТ ТЕКУЩИХ МЕТРИК ====================
def build_calc_df(df):
    if df.empty:
        return pd.DataFrame()
    latest = df.sort_values("created_at").groupby("asin").last().reset_index()
    latest = latest.sort_values("created_at", ascending=False)

    # дельты vs предыдущий замер
    prev = (df.sort_values("created_at").groupby("asin").nth(-2)
            .reset_index()[["asin", "rating", "review_count"]]
            .rename(columns={"rating": "prev_rating", "review_count": "prev_reviews"}))
    latest = latest.merge(prev, on="asin", how="left")

    rows = []
    for _, r in latest.iterrows():
        rating = float(r["rating"]) if pd.notnull(r["rating"]) else None
        cnt = int(r["review_count"]) if pd.notnull(r["review_count"]) else None
        source = str(r["source"]) if pd.notnull(r["source"]) else "none"
        h = parse_hist(r["histogram_json"])
        bad_pct = (h.get("1", 0) + h.get("2", 0)) if h else 0
        five_pct = h.get("5", 0) if h else None

        margin = None
        if rating is not None and cnt is not None and rating > 4.0:
            margin = max(0, int((cnt * (rating - 4.0)) / 3.0))

        # Логика Amazon: ≥4.5 зелёный · 4.3–4.4 жёлтый · ≤4.2 красный
        if source == "none" or rating is None:
            status = "Нет данных"
        elif rating <= 4.24:
            status = "Риск"
        elif rating < 4.45:
            status = "Внимание"
        else:
            status = "ОК"

        trend = "—"
        if bad_pct > 20 or (rating is not None and rating < 4.2):
            trend = "↓"
        elif bad_pct < 8 and rating is not None and rating >= 4.5:
            trend = "↑"

        d_rating = (rating - float(r["prev_rating"])) if (rating is not None and pd.notnull(r["prev_rating"])) else None
        d_reviews = (cnt - int(r["prev_reviews"])) if (cnt is not None and pd.notnull(r["prev_reviews"])) else None

        img = r["image_url"]
        if not (isinstance(img, str) and img.startswith("http")):
            img = None
        bsr = r["bsr"] if pd.notnull(r["bsr"]) and r["bsr"] else "—"

        d = dict_map.get(str(r["asin"]), {})
        rows.append({
            "Выбор": False,
            "raw_asin": str(r["asin"]),
            # «child» по умолчанию сваливал в портфель чайлдов всё, чего нет
            # в списке: удалённые позиции и конкурентов
            "kind": tracked_kind.get(str(r["asin"]), "—"),
            "Parent": d.get("parent_asin") or "",
            "Категория": d.get("category") or "—",
            "Подкатегория": d.get("subcategory") or "—",
            "Вид": d.get("product_type") or "—",
            "Бренд": d.get("brand") or "—",
            "Статус": status,
            "raw_created_at": r["created_at"],
            "ASIN": f"https://www.{MARKET_DOMAINS.get(source, 'amazon.com.be')}/dp/{r['asin']}",
            "Фото": img,
            "Источник": source,
            "Рейтинг": rating,
            "Δ Рейтинг": d_rating,
            "Отзывы": cnt,
            "Δ Отзывы": d_reviews,
            "bad_pct": bad_pct,
            "five_pct": five_pct,
            "1–2★ %": f"{bad_pct}%" if h else "—",
            "Тренд": trend,
            "margin": margin,
            "Запас (до 4.0)": f"{margin} ед." if margin is not None else "—",
            "BSR": bsr,
            "Комментарий": r["note"] if pd.notnull(r["note"]) else "",
        })
    return pd.DataFrame(rows)


def rating_color(v):
    """Заливка ячейки рейтинга по логике Amazon."""
    if v is None or pd.isna(v):
        return ""
    if v >= 4.45:
        return "background-color:#7ee36b;color:#1d1d1f;font-weight:600"
    if v >= 4.25:
        return "background-color:#ffee58;color:#1d1d1f;font-weight:600"
    return "background-color:#e53935;color:#fff;font-weight:600"


def rating_emoji(r):
    if r is None or pd.isna(r):
        return "⚪"
    if r >= 4.45:
        return "🟢"
    if r >= 4.25:
        return "🟡"
    return "🔴"


_stage("справочник")
def _calc_key():
    try:
        dh = int(pd.util.hash_pandas_object(dict_df.astype(str), index=False).sum()) if not dict_df.empty else 0
        return (_period_days, str(full_df["created_at"].max()) if not full_df.empty else "",
                dh, hash(frozenset(tracked_kind.items())))
    except Exception:
        return None


_ck = _calc_key()
_memo = st.session_state.get("_calc_memo")
if _ck is not None and _memo and _memo[0] == _ck:
    calc_df = _memo[1].copy()
else:
    calc_df = build_calc_df(full_df)
    if _ck is not None:
        st.session_state["_calc_memo"] = (_ck, calc_df.copy())
# готовый прогноз по ASIN (считает forecast.py после сбора): значение на горизонте + статус
_fc_df = get_forecast_df()
if not calc_df.empty:
    if not _fc_df.empty:
        _fc_map = _fc_df.set_index("asin")
        calc_df["Прогноз"] = calc_df["raw_asin"].map(_fc_map["forecast"])
        calc_df["Прогноз статус"] = calc_df["raw_asin"].map(_fc_map["status"]).fillna("")
    else:
        calc_df["Прогноз"] = np.nan
        calc_df["Прогноз статус"] = ""
_stage("calc_df")
if not calc_df.empty:
    for c in ["Рейтинг", "Δ Рейтинг", "Отзывы", "Δ Отзывы", "margin"]:
        calc_df[c] = pd.to_numeric(calc_df[c], errors="coerce")
    calc_df["Рейтинг ★"] = [f"{rating_emoji(r)} {r:.2f}" if pd.notnull(r) else "⚪ —" for r in calc_df["Рейтинг"]]
    calc_df["Статус"] = [f"{rating_emoji(r)} {s_}" for r, s_ in zip(calc_df["Рейтинг"], calc_df["Статус"])]

# ==================== KPI ====================
if not calc_df.empty:
    n_total = len(calc_df)
    n_risk = int(calc_df["Статус"].str.endswith("Риск").sum())
    n_warn = int(calc_df["Статус"].str.endswith("Внимание").sum())
    n_ok = int(calc_df["Статус"].str.endswith("ОК").sum())
    n_none = int(calc_df["Статус"].str.endswith("Нет данных").sum())
    avg_r = calc_df["Рейтинг"].mean()
    w_avg = None
    if calc_df["Отзывы"].fillna(0).sum() > 0:
        m = calc_df.dropna(subset=["Рейтинг", "Отзывы"])
        w_avg = (m["Рейтинг"] * m["Отзывы"]).sum() / m["Отзывы"].sum()
    tot_reviews = int(calc_df["Отзывы"].fillna(0).sum())
    new_reviews = int(calc_df["Δ Отзывы"].fillna(0).clip(lower=0).sum())

    # разбивка по странам: справочник → иначе откуда реально собрали
    cty = {}
    for a in tracked:
        cty[asin_market_map.get(a, "—")] = cty.get(asin_market_map.get(a, "—"), 0) + 1
    cty_sorted = sorted(cty.items(), key=lambda kv: (kv[0] == "—", -kv[1]))
    cty_str = " · ".join(f"{k} {v}" for k, v in cty_sorted)
    n_cty = sum(1 for k in cty if k != "—")

    k1, k2, k3, k4, k5, k6, k7 = st.columns(7)
    kpi(k1, "Позиций", n_total, f"отслеживается {len(tracked)}")
    kpi(k7, "Стран", n_cty, cty_str)
    kpi(k2, "Средний рейтинг", f"{avg_r:.2f}" if pd.notnull(avg_r) else "—",
        f"взвеш. по отзывам {w_avg:.2f}" if w_avg else "")
    kpi(k3, "ОК", n_ok, f"{n_ok / n_total:.0%} портфеля", PALETTE["ok"])
    kpi(k4, "Внимание", n_warn, "4.3–4.4★", PALETTE["warn"])
    kpi(k5, "Риск", n_risk, "≤ 4.2★", PALETTE["risk"])
    kpi(k6, "Отзывов всего", f"{tot_reviews:,}".replace(",", " "),
        f"+{new_reviews} с прошлого замера" if new_reviews else f"нет данных: {n_none}")
    st.markdown(
        "<div class='muted' style='margin:8px 0 4px'>Цвета по логике Amazon: "
        f"{badge('ОК')} 4.5–5.0★ &nbsp; {badge('Внимание')} 4.3–4.4★ &nbsp; "
        f"{badge('Риск')} ≤ 4.2★ &nbsp; {badge('Нет данных')} данные не собраны</div>",
        unsafe_allow_html=True)
    st.markdown("<br>", unsafe_allow_html=True)

# ==================== ГЛОБАЛЬНЫЕ ФИЛЬТРЫ ====================
all_asins = calc_df["raw_asin"].tolist() if not calc_df.empty else []
all_sources = sorted(calc_df["Источник"].dropna().unique().tolist()) if not calc_df.empty else []
def _uniq_str(df, col):
    """Уникальные значения строкой — None и числа не должны ронять sorted()."""
    if df.empty or col not in df:
        return []
    vals = {str(v).strip() for v in df[col].dropna().tolist() if str(v).strip()}
    return sorted(vals)


all_cats = _uniq_str(calc_df, "Категория")
all_parents = _uniq_str(calc_df, "Parent")

fc1, fc2, fc3, fc4, fc5, fc6 = st.columns([1.8, 1.5, 1.5, 1.3, 1.4, 1.1])
with fc1:
    _mk_all = get_asin_markets_map(all_asins)
    sel_asins = st.multiselect("Фильтр ASIN", options=all_asins, default=[], placeholder="Все ASIN",
                               format_func=lambda a: asin_label(a, _mk_all, with_title=False))
with fc2:
    sel_cats = st.multiselect("Категория", options=all_cats, default=[], placeholder="Все")
with fc3:
    sel_parents = st.multiselect("Parent", options=all_parents, default=[], placeholder="Все")
with fc4:
    sel_sources = st.multiselect("Страна", options=all_sources, default=[], placeholder="Все")
with fc5:
    sel_status = st.multiselect("Статус", options=["🟢 ОК", "🟡 Внимание", "🔴 Риск", "⚪ Нет данных"], default=[],
                                placeholder="Все")
with fc6:
    st.markdown("<div style='margin-top:28px'></div>", unsafe_allow_html=True)
    only_us = st.toggle("🇺🇸 Только США", value=False)

fc7, fc8, fc9 = st.columns([1.6, 1.2, 3])
with fc7:
    selected_tz_label = st.selectbox("Часовой пояс", options=list(TIMEZONES.keys()), index=0, key="sel_tz_val")
    selected_tz = TIMEZONES[selected_tz_label]
    tz_short = selected_tz_label.split(" ")[0]
with fc8:
    period_days = st.selectbox("Период истории", options=[7, 14, 30, 60, 90, 365], index=2,
                               key="period_days_sel",
                               format_func=lambda d: f"{d} дн.")
with fc9:
    group_field = st.selectbox("Группировать по", options=["Нет"] + list(GROUP_LABELS.values()), index=0,
                               help="Группы берутся из справочника (вкладка «Сбор и управление» → Справочник)")
    group_col = {v: k for k, v in GROUP_LABELS.items()}.get(group_field)
    GROUP_DF_COL = {"category": "Категория", "subcategory": "Подкатегория", "product_type": "Вид",
                    "parent_asin": "Parent", "brand": "Бренд", "market": "Источник"}.get(group_col)

if not calc_df.empty:
    src_ok = ["US"] if only_us else (sel_sources if sel_sources else all_sources)
    filtered_df = calc_df[
        calc_df["raw_asin"].isin(sel_asins if sel_asins else all_asins)
        & (calc_df["Категория"].astype(str).isin(sel_cats) if sel_cats else True)
        & (calc_df["Parent"].isin(sel_parents) if sel_parents else True)
        & calc_df["Источник"].isin(src_ok)
        & (calc_df["Статус"].isin(sel_status) if sel_status else True)
    ].copy()
    if GROUP_DF_COL:
        filtered_df["_group"] = filtered_df[GROUP_DF_COL].replace("", "—")
    filtered_df["Время сбора"] = (
        pd.to_datetime(filtered_df["raw_created_at"], utc=True)
        .dt.tz_convert(ZoneInfo(selected_tz)).dt.strftime("%d.%m.%Y %H:%M").fillna("—"))
    f_asins = filtered_df["raw_asin"].tolist()
else:
    filtered_df = pd.DataFrame()
    f_asins = []
# hist_df тяжёлый (копия всей истории + пояс) и нужен только двум группам разделов —
# строим его ниже, после выбора раздела, и только для них.
hist_df = pd.DataFrame()
_stage("фильтры")

# ==================== ВКЛАДКИ ====================
# Навигация вместо st.tabs: Streamlit рисует ВСЕ вкладки при каждом клике,
# поэтому тяжёлые таблицы и графики тормозили даже при переключении фильтра.
# Здесь рендерится только выбранный раздел.
SECTIONS = ["📋 Портфель (Чайлд)", "📋 Портфель (Парент)", "⭐ Рейтинги", "🥊 Конкуренты", "🧠 AI-анализ",
            "📅 Динамика по дням (Чайлд)", "📅 Динамика по дням (Парент)", "📊 Аналитика", "🤖 Бот возвратов",
            "📈 Прогноз", "⚙️ Сбор и управление", "👥 Активность дашборда", "ℹ️ Как это работает"]

# Нативный переключатель: выглядит как вкладки, но выполняется только выбранный раздел.
if hasattr(st, "segmented_control"):
    nav = st.segmented_control("Раздел", SECTIONS, default=SECTIONS[0],
                               label_visibility="collapsed", key="nav_section") or SECTIONS[0]
else:
    nav = st.radio("Раздел", SECTIONS, horizontal=True,
                   label_visibility="collapsed", key="nav_section")
st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)

_HIST_SECTIONS = {"📅 Динамика по дням (Чайлд)", "📅 Динамика по дням (Парент)", "📊 Аналитика"}
if nav in _HIST_SECTIONS and f_asins:
    hist_df = full_df[full_df["asin"].isin(f_asins)]
    hist_df = hist_df[hist_df["created_at"] >= pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=period_days)].copy()
    hist_df["created_local"] = hist_df["created_at"].dt.tz_convert(ZoneInfo(selected_tz))
    _stage("hist_df")


def _log_view(section):
    """Какие разделы открывают. Один и тот же раздел в одной сессии пишем
    не чаще раза в 10 минут — иначе каждый клик по фильтру даст новую строку."""
    email = st.session_state.get("auth_email", "")
    if not email or email == "local" or not DATABASE_URL:
        return
    seen = st.session_state.setdefault("_views_logged", {})
    now = _time.time()
    if now - seen.get(section, 0) < 600:
        return
    seen[section] = now
    try:
        conn = _conn()
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS page_views (
                    id BIGSERIAL PRIMARY KEY,
                    email TEXT NOT NULL,
                    section TEXT NOT NULL,
                    viewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
            """)
            cur.execute("INSERT INTO page_views (email, section) VALUES (%s, %s)", (email, section))
        conn.commit()
        conn.close()
    except Exception:
        pass


_log_view(nav)

# ---------- ПОРТФЕЛЬ ----------
def render_portfolio(filtered_df, kind):
    kind_asins = tracked_by_kind.get(kind, [])
    filtered_df = filtered_df[filtered_df["kind"] == kind].copy() if not filtered_df.empty else filtered_df
    if not kind_asins and filtered_df.empty:
        st.info(f"Список «{KIND_LABEL[kind]}» пуст — добавь ASIN во вкладке «Сбор и управление» → "
                f"«Загрузка ASIN — Портфель ({KIND_LABEL[kind]})»")
    elif filtered_df.empty:
        st.warning("В базе нет сохранённых метрик под текущие фильтры")
        if kind_asins and st.button(f"▶ Прогнать {KIND_LABEL[kind].lower()}ов ({len(kind_asins)})",
                                    key=f"run_kind_empty_{kind}", type="primary"):
            run_collection(kind_asins, f"Прогон ({KIND_LABEL[kind]})")
    else:
        hc, rc, vc = st.columns([2.4, 1.4, 1])
        _no_data = len(kind_asins) - len(filtered_df)
        hc.markdown(
            f"### Сводный отчёт — {KIND_LABEL[kind]} <span class='muted'>· "
            f"{len(filtered_df)} из {len(kind_asins)} позиций"
            + (f" · без данных: {_no_data}" if _no_data > 0 else "") + "</span>",
            unsafe_allow_html=True)
        rc.markdown("<div style='margin-top:14px'></div>", unsafe_allow_html=True)
        if rc.button(f"▶ Прогнать {KIND_LABEL[kind].lower()}ов ({len(kind_asins)})",
                     key=f"run_kind_{kind}", type="primary", width="stretch",
                     disabled=not kind_asins,
                     help=f"Собрать только список «{KIND_LABEL[kind]}», не трогая второй портфель"):
            run_collection(kind_asins, f"Прогон ({KIND_LABEL[kind]})")
        view_mode = vc.radio("Вид", options=["Таблица", "Карточки"], horizontal=True, label_visibility="collapsed",
                             key=f"view_mode_{kind}")

        if GROUP_DF_COL:
            st.markdown(f"**Сводка по группам: {group_field}**")
            gsum = filtered_df.groupby("_group").agg(
                Позиций=("raw_asin", "count"), Рейтинг=("Рейтинг", "mean"),
                Отзывов=("Отзывы", "sum"), Риск=("Статус", lambda x: int(x.str.endswith("Риск").sum())),
                Внимание=("Статус", lambda x: int(x.str.endswith("Внимание").sum())),
                ОК=("Статус", lambda x: int(x.str.endswith("ОК").sum())),
                Негатив=("bad_pct", "mean")).reset_index().rename(columns={"_group": group_field})
            gsum = gsum.sort_values("Рейтинг")
            st.dataframe(gsum.style.format({"Рейтинг": "{:.2f}", "Отзывов": "{:,.0f}", "Негатив": "{:.0f}%"}),
                         width="stretch", hide_index=True, height=min(400, 40 + 35 * len(gsum)))
            st.markdown("<br>", unsafe_allow_html=True)

        if view_mode == "Таблица":
            cols_order = ["Выбор", "Статус", "Время сбора", "ASIN", "Фото", "Источник", "Категория", "Parent",
                          "Рейтинг ★", "Δ Рейтинг", "Прогноз", "Отзывы", "Δ Отзывы", "1–2★ %", "Тренд", "Запас (до 4.0)", "BSR",
                          "Комментарий"]
            if GROUP_DF_COL:
                cols_order = [GROUP_DF_COL] + [c for c in cols_order if c != GROUP_DF_COL]
                filtered_df = filtered_df.sort_values(["_group", "Рейтинг"], na_position="last")
            display_tbl = filtered_df[cols_order]
            if sel_asins:
                display_tbl = display_tbl.assign(Выбор=filtered_df["raw_asin"].isin(sel_asins))

            # отметить всё разом: по одной галочке на 240 строк — нерабочий вариант
            sa1, sa2, sa3 = st.columns([1.1, 1.1, 4])
            _mark_key = f"mark_all_{kind}"
            if sa1.button(f"☑️ Отметить все ({len(display_tbl)})", key=f"mark_{kind}",
                          width="stretch"):
                st.session_state[_mark_key] = True
                st.rerun()
            if sa2.button("☐ Снять отметки", key=f"unmark_{kind}", width="stretch"):
                st.session_state[_mark_key] = False
                st.rerun()
            if st.session_state.get(_mark_key) is not None:
                display_tbl = display_tbl.assign(Выбор=bool(st.session_state[_mark_key]))
                sa3.markdown(f"<div class='muted' style='margin-top:8px'>"
                             f"{'Отмечено всё, что прошло фильтры' if st.session_state[_mark_key] else 'Отметки сняты'}"
                             f" — дальше можно снять или поставить точечно</div>",
                             unsafe_allow_html=True)

            edited_df = st.data_editor(
                display_tbl,
                column_config={
                    "Выбор": st.column_config.CheckboxColumn("✓", default=False, width="small"),
                    "Статус": st.column_config.TextColumn("Статус", width="small", disabled=True),
                    "Время сбора": st.column_config.TextColumn(f"Сбор ({tz_short})", width="medium", disabled=True),
                    "ASIN": st.column_config.LinkColumn("ASIN", width="medium", disabled=True,
                                                        display_text=r"/dp/([A-Z0-9]{10})"),
                    "Фото": st.column_config.ImageColumn("Фото", width="small"),
                    "Источник": st.column_config.TextColumn("Страна", width="small", disabled=True),
                    "Категория": st.column_config.TextColumn("Категория", width="medium", disabled=True),
                    "Parent": st.column_config.TextColumn("Parent", width="small", disabled=True),
                    "С Amazon": st.column_config.TextColumn(
                        "С Amazon", width="medium", disabled=True,
                        help="Категория из API — только для справки, в фильтры не идёт"),
                    "Рейтинг ★": st.column_config.TextColumn("Рейтинг", width="small", disabled=True),
                    "Δ Рейтинг": st.column_config.NumberColumn("Δ★", format="%+.2f", width="small", disabled=True),
                    "Прогноз": st.column_config.NumberColumn(
                        "Прогноз", format="%.2f", width="small", disabled=True,
                        help="Рейтинг через ~2 недели по линейному тренду истории (считается после каждого сбора). "
                             "Пусто — меньше 5 дней данных. ≤4.2 — красная зона."),
                    "Отзывы": st.column_config.NumberColumn("Отзывы", width="small", disabled=True),
                    "Δ Отзывы": st.column_config.NumberColumn("Δ отз.", format="%+d", width="small", disabled=True),
                    "1–2★ %": st.column_config.TextColumn("1–2★", width="small", disabled=True),
                    "Тренд": st.column_config.TextColumn("Тренд", width="small", disabled=True),
                    "Запас (до 4.0)": st.column_config.TextColumn("Запас", width="small", disabled=True),
                    "BSR": st.column_config.TextColumn("BSR", width="small", disabled=True),
                    "Комментарий": st.column_config.TextColumn("Комментарий", width="large", disabled=True),
                },
                width="stretch", hide_index=True, key=f"table_editor_{kind}",
            )

            selected_asins = [extract_asin(u) for u in edited_df.loc[edited_df["Выбор"] == True, "ASIN"] if extract_asin(u)]

            a1, a2, a3, a4 = st.columns([3, 1, 1, 1])
            if selected_asins:
                _shown = ", ".join(selected_asins[:12]) + ("…" if len(selected_asins) > 12 else "")
                a1.markdown(f"**Выбрано: {len(selected_asins)}** · `{_shown}`")
            else:
                a1.caption("Отметьте строки галочкой для массовых действий")
            if a2.button(f"↻ Обновить выбранные ({len(selected_asins)})", width="stretch",
                         disabled=not selected_asins, key=f"upd_{kind}"):
                # страна берётся из справочника, иначе ушли бы на чужую витрину
                run_collection(with_market(selected_asins), "Обновление")
            if a3.button(f"✕ Удалить выбранные ({len(selected_asins)})", width="stretch",
                         disabled=not selected_asins, key=f"del_{kind}"):
                for a in selected_asins:
                    delete_asin_completely(a)
                st.success(f"Удалено: {len(selected_asins)}")
                st.rerun()
            csv = filtered_df.drop(columns=["Выбор", "raw_created_at", "Фото", "bad_pct", "five_pct", "margin", "Рейтинг ★"],
                                   errors="ignore") \
                .to_csv(index=False).encode("utf-8-sig")
            a4.download_button("⬇ CSV", csv, f"rating_radar_{kind}.csv", "text/csv", width="stretch", key=f"csv_{kind}")

        else:
            records = filtered_df.to_dict(orient="records")
            grid = st.columns(3)
            for i, item in enumerate(records):
                with grid[i % 3]:
                    with st.container(border=True):
                        st.markdown(
                            f"<span class='card-asin'><a href='{item['ASIN']}' target='_blank'>{item['raw_asin']}</a></span>"
                            f"&nbsp;&nbsp;{badge(item['Статус'])}", unsafe_allow_html=True)
                        ic, tc = st.columns([1, 2])
                        if item["Фото"]:
                            try:
                                ic.image(item["Фото"])
                            except Exception:
                                ic.caption("Нет фото")
                        else:
                            ic.caption("Нет фото")
                        r_val = f"{item['Рейтинг']:.2f}" if pd.notnull(item["Рейтинг"]) else "—"
                        d_r = f" ({item['Δ Рейтинг']:+.2f})" if pd.notnull(item["Δ Рейтинг"]) and abs(item["Δ Рейтинг"]) > 0.005 else ""
                        cnt = str(int(item["Отзывы"])) if pd.notnull(item["Отзывы"]) else "—"
                        d_c = f" (+{int(item['Δ Отзывы'])})" if pd.notnull(item["Δ Отзывы"]) and item["Δ Отзывы"] > 0 else ""
                        tc.markdown(f"**{r_val}★**{d_r} · {cnt} отз.{d_c}")
                        tc.markdown(f"Страна `{item['Источник']}` · BSR `{item['BSR']}`")
                        if item.get("Категория", "—") != "—":
                            tc.markdown(f"<span class='muted'>{item['Категория']}"
                                        f"{' · ' + item['Parent'] if item['Parent'] else ''}</span>", unsafe_allow_html=True)
                        tc.markdown(f"Негатив 1–2★: **{item['1–2★ %']}** {item['Тренд']}")
                        tc.markdown(f"Запас до 4.0: **{item['Запас (до 4.0)']}**")
                        st.caption(f"Обновлено: {item['Время сбора']}")



if nav == "📋 Портфель (Чайлд)":
    render_portfolio(filtered_df, "child")

if nav == "📋 Портфель (Парент)":
    render_portfolio(filtered_df, "parent")



# ---------- РЕЙТИНГИ: все наши ASIN по странам ----------
def render_ratings_by_country(filtered_df):
    st.markdown("### Рейтинги — все наши ASIN по странам")
    st.markdown("<div class='muted'>Последний замер по каждому ASIN (чайлды и паренты). "
                "Верхние фильтры страницы работают и здесь. Цвет — по логике Amazon: "
                "≥4.5 зелёный · 4.3–4.4 жёлтый · ≤4.2 красный.</div>", unsafe_allow_html=True)
    if filtered_df.empty:
        st.warning("В базе нет сохранённых метрик под текущие фильтры")
        return
    own = filtered_df[filtered_df["kind"].isin(["child", "parent"])].copy()
    if own.empty:
        st.info("Нет наших ASIN под текущие фильтры")
        return

    # страна: из замера, а если её там нет (none / пусто) — из справочника
    def _country(row):
        src = str(row["Источник"] or "").upper()
        if src in MARKET_DOMAINS:
            return src, ""
        dm = str((dict_map.get(row["raw_asin"]) or {}).get("market") or "").upper()
        if dm in MARKET_DOMAINS:
            return dm, "страна из справочника"
        return "—", "нет страны в справочнике"

    _res = own.apply(_country, axis=1)
    own["Страна"] = [c for c, _ in _res]
    own["_why"] = [w for _, w in _res]
    own["Тип"] = own["kind"].map({"child": "Чайлд", "parent": "Парент"})

    # --- сводка по странам ---
    def _cnt(sr, lo, hi):
        return int(((sr >= lo) & (sr < hi)).sum())
    summ = []
    for c, g in own.groupby("Страна"):
        r = g["Рейтинг"].dropna()
        summ.append({
            "Страна": c, "ASIN": len(g),
            "Ср. рейтинг": round(float(r.mean()), 2) if len(r) else None,
            "🟢 ≥4.5": _cnt(r, 4.45, 6), "🟡 4.3–4.4": _cnt(r, 4.25, 4.45), "🔴 ≤4.2": _cnt(r, 0, 4.25),
            "⚪ нет данных": int(g["Рейтинг"].isna().sum()),
            "Последний замер": pd.to_datetime(g["raw_created_at"]).max().tz_convert(ZoneInfo(selected_tz)).strftime("%d.%m %H:%M"),
        })
    summ = pd.DataFrame(summ).sort_values("ASIN", ascending=False)
    st.dataframe(summ, width="stretch", hide_index=True,
                 height=min(420, 40 + 35 * len(summ)),
                 column_config={"Ср. рейтинг": st.column_config.NumberColumn("Ср. рейтинг", format="%.2f")})

    # --- таблица по ASIN ---
    f1, f2, f3 = st.columns([2.2, 1.2, 1.4])
    countries = sorted(own["Страна"].unique())
    pick_c = f1.multiselect("Страна", countries, default=[], placeholder="Все страны", key="rt_countries")
    pick_t = f2.radio("Тип", ["Все", "Чайлд", "Парент"], horizontal=True, key="rt_kind")
    only_bad = f3.toggle("Только 🔴 и 🟡", value=False, key="rt_only_bad")

    view = own
    if pick_c:
        view = view[view["Страна"].isin(pick_c)]
    if pick_t != "Все":
        view = view[view["Тип"] == pick_t]
    if only_bad:
        view = view[view["Рейтинг"] < 4.45]
    if view.empty:
        st.info("Под выбранные условия ничего нет")
        return

    tz = ZoneInfo(selected_tz)
    view = view.sort_values(["Страна", "Рейтинг"], na_position="last")
    tbl = pd.DataFrame({
        "Страна": view["Страна"].values,
        "ASIN": [asin_url(a, c) for a, c in zip(view["raw_asin"], view["Страна"])],
        "Тип": view["Тип"].values,
        "Рейтинг": view["Рейтинг"].values,
        "Δ": view["Δ Рейтинг"].values,
        "Отзывы": view["Отзывы"].values,
        "Δ отз.": view["Δ Отзывы"].values,
        "Статус": view["Статус"].values,
        "Замер": [pd.to_datetime(t).tz_convert(tz).strftime("%d.%m %H:%M") if pd.notnull(t) else "—"
                  for t in view["raw_created_at"]],
        "Parent": view["Parent"].values,
        "Категория": view["Категория"].values,
        "Причина": [
            ("последний замер пустой" if pd.isna(r) and not w else
             (w + (" · замер пустой" if pd.isna(r) else "")) if w else "")
            for r, w in zip(view["Рейтинг"], view["_why"])],
    })
    _sty = tbl.style
    styled = (_sty.map(rating_color, subset=["Рейтинг"]) if hasattr(_sty, "map")
              else _sty.applymap(rating_color, subset=["Рейтинг"]))
    styled = styled.format({"Рейтинг": "{:.2f}", "Δ": "{:+.2f}", "Отзывы": "{:,.0f}", "Δ отз.": "{:+.0f}"}, na_rep="—")
    st.caption(f"Позиций: {len(tbl)}")
    st.dataframe(styled, width="stretch", hide_index=True, height=min(760, 40 + 35 * len(tbl)),
                 column_config={"ASIN": asin_link_config(),
                                "Замер": st.column_config.TextColumn("Замер", help="Когда сняли последние данные по ASIN")})
    csv = tbl.assign(ASIN=view["raw_asin"].values).to_csv(index=False).encode("utf-8-sig")
    st.download_button("⬇ CSV", csv, "ratings_by_country.csv", "text/csv", key="rt_csv")


if nav == "⭐ Рейтинги":
    render_ratings_by_country(filtered_df)


# ---------- КОНКУРЕНТЫ ----------
@st.cache_data(ttl=180, show_spinner=False)
def get_competitors():
    """Конкуренты: одна строка на пару (ASIN, страна) — один товар может
    продаваться в нескольких странах, и это разные позиции."""
    try:
        ensure_competitor_schema()
        conn = _conn()
        df = pd.read_sql(
            """
            SELECT c.asin,
                   COALESCE(c.comp_group, '') AS grp,
                   c.market                   AS market,
                   COALESCE(NULLIF(c.brand, ''), COALESCE(d.brand, '')) AS brand,
                   COALESCE(NULLIF(c.title, ''), COALESCE(d.title, '')) AS title
            FROM competitors c
            LEFT JOIN asin_dictionary d ON d.asin = c.asin
            ORDER BY c.market, grp, brand, c.asin;
            """, conn)
        conn.close()
        return df
    except Exception as e:
        st.error(f"Не читаются конкуренты: {e}")
        return pd.DataFrame(columns=["asin", "grp", "market", "brand", "title"])


def save_competitors(pairs, group):
    """pairs: [(asin, market), …] — одна позиция на страну."""
    _log_action("Конкуренты: добавление", len(pairs or []), group)
    from psycopg2 import extras as _ex
    ensure_competitor_schema()
    conn = _conn()
    now = datetime.datetime.now(datetime.timezone.utc)
    with conn.cursor() as cur:
        _ex.execute_values(
            cur,
            """
            INSERT INTO competitors (asin, market, comp_group, updated_at) VALUES %s
            ON CONFLICT (asin, market) DO UPDATE SET
                comp_group = EXCLUDED.comp_group, updated_at = NOW();
            """,
            [(a, m, group, now) for a, m in pairs], page_size=200)
    conn.commit()
    conn.close()
    st.cache_data.clear()


def delete_competitors(pairs):
    """pairs: [(asin, market), …] — убирает позиции из списка конкурентов."""
    _log_action("Конкуренты: удаление", len(pairs or []))
    if not pairs:
        return 0
    ensure_competitor_schema()
    conn = _conn()
    with conn.cursor() as cur:
        for a, m in pairs:
            cur.execute("DELETE FROM competitors WHERE asin = %s AND market = %s;", (a, m))
    conn.commit()
    conn.close()
    st.cache_data.clear()
    return len(pairs)


def save_categories(pairs):
    """pairs: {asin: категория}. Ручная категория, API её не перезаписывает."""
    _log_action("Категории", len(pairs or {}))
    if not pairs:
        return 0
    from psycopg2 import extras as _ex
    ensure_dict_table()
    ensure_competitor_schema()
    conn = _conn()
    with conn.cursor() as cur:
        _ex.execute_values(
            cur,
            """
            INSERT INTO asin_dictionary (asin, manual_cat, updated_at) VALUES %s
            ON CONFLICT (asin) DO UPDATE SET
                manual_cat = EXCLUDED.manual_cat, updated_at = NOW();
            """,
            [(a, (c or "").strip(), datetime.datetime.now(datetime.timezone.utc))
             for a, c in pairs.items()], page_size=200)
    conn.commit()
    conn.close()
    st.cache_data.clear()
    return len(pairs)


def save_asin_meta(asin, brand="", title="", market="", category=""):
    """Пишет бренд/название/категорию в справочник, не затирая уже заполненное."""
    ensure_competitor_schema()
    conn = _conn()
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO asin_dictionary (asin, brand, title, market, category, updated_at)
            VALUES (%s, %s, %s, %s, %s, NOW())
            ON CONFLICT (asin) DO UPDATE SET
                brand    = COALESCE(NULLIF(EXCLUDED.brand, ''), asin_dictionary.brand),
                title    = COALESCE(NULLIF(EXCLUDED.title, ''), asin_dictionary.title),
                market   = COALESCE(NULLIF(EXCLUDED.market, ''), asin_dictionary.market),
                category = COALESCE(NULLIF(EXCLUDED.category, ''), asin_dictionary.category),
                updated_at = NOW();
            """, (asin, brand, title, market, category))
    conn.commit()
    conn.close()


def pull_meta(asins, market, log=None):
    """Один запрос на ASIN: бренд, название, категория из structured API."""
    done, failed = 0, []
    for a in asins:
        try:
            obj = fetch_product_json(a, market, log=(log or (lambda m: None)))
            if not obj:
                failed.append(a)
                continue
            brand = extract_brand(obj)
            title = str(obj.get("title") or "")[:200]
            path = [x.strip() for x in str(obj.get("product_category") or "").split("›") if x.strip()]
            save_asin_meta(a, brand=brand, title=title, market=market,
                           category=path[-1] if path else "")
            if brand or title:
                done += 1
            else:
                failed.append(a)
        except Exception:
            failed.append(a)
    return done, failed


@st.cache_data(ttl=180, show_spinner=False)
def get_competitor_history(asins, days):
    if not asins:
        return pd.DataFrame()
    try:
        conn = _conn()
        df = pd.read_sql(
            """
            SELECT asin, source, rating, review_count, bsr, bsr_num, price, created_at
            FROM asin_metrics
            WHERE asin = ANY(%s) AND created_at >= NOW() - (%s || ' days')::interval
            ORDER BY created_at ASC;
            """, conn, params=(list(asins), str(int(days))))
        conn.close()
        df["created_at"] = pd.to_datetime(df["created_at"], utc=True)
        for c in ("rating", "review_count", "bsr_num"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df["price_num"] = df["price"].map(price_to_num)
        return df
    except Exception:
        return pd.DataFrame()


if nav == "🥊 Конкуренты":
    st.markdown("### Мониторинг конкурентов")
    st.markdown("<div class='muted'>ASIN конкурентов разложены по товарным группам и странам. "
                "Метрики идут блоками: BSR, отзывы, рейтинг, цена — колонки по датам замеров, "
                "как в гугл-таблице.</div>", unsafe_allow_html=True)

    @st.cache_data(ttl=3600, show_spinner=False)
    def _bot_name(channel):
        try:
            return notifier.bot_username(channel, with_error=True)
        except Exception as e:
            return None, str(e)

    comp_df = get_competitors()

    def parse_comp_table(raw_df):
        """Приводит любую таблицу к колонкам asin / group / market."""
        cols = {c: str(c).strip().lower() for c in raw_df.columns}
        alias = {
            "asin": ["asin", "child", "код", "артикул"],
            "group": ["group", "группа", "категория", "category", "лист", "sheet", "comp_group"],
            "market": ["market", "страна", "country", "домен", "domain"],
            "brand": ["brand", "бренд", "наименование"],
        }
        mapping = {}
        for target, names in alias.items():
            for n in names:
                for c, lc in cols.items():
                    if c in mapping.values():
                        continue
                    if lc == n or (len(n) > 3 and lc.startswith(n)):
                        mapping[target] = c
                        break
                if target in mapping:
                    break
        if "asin" not in mapping:
            return pd.DataFrame()
        out = pd.DataFrame()
        out["asin"] = raw_df[mapping["asin"]].apply(lambda v: extract_asin(v) or "")
        out["group"] = (raw_df[mapping["group"]].astype(str).str.strip()
                        if "group" in mapping else "")
        out["market"] = (raw_df[mapping["market"]].astype(str).str.upper().str.strip()
                         if "market" in mapping else "")
        out["brand"] = (raw_df[mapping["brand"]].astype(str).str.strip()
                        if "brand" in mapping else "")
        out.loc[~out["market"].isin(MARKET_DOMAINS), "market"] = ""
        out = out[out["asin"].str.len() == 10].drop_duplicates("asin", keep="last")
        return out.reset_index(drop=True)


    def save_competitors_table(df, default_market):
        _log_action("Конкуренты: загрузка таблицей", len(df))
        from psycopg2 import extras as _ex
        ensure_competitor_schema()
        now = datetime.datetime.now(datetime.timezone.utc)
        rows = [(r.asin, (r.market or default_market or "DE"), r.group, r.brand, now)
                for r in df.itertuples(index=False)]
        conn = _conn()
        with conn.cursor() as cur:
            _ex.execute_values(
                cur,
                """
                INSERT INTO competitors (asin, market, comp_group, brand, updated_at) VALUES %s
                ON CONFLICT (asin, market) DO UPDATE SET
                    comp_group = COALESCE(NULLIF(EXCLUDED.comp_group, ''), competitors.comp_group),
                    brand      = COALESCE(NULLIF(EXCLUDED.brand, ''), competitors.brand),
                    updated_at = NOW();
                """, rows, page_size=200)
        conn.commit()
        conn.close()
        st.cache_data.clear()


    if comp_df.empty:
        st.info("Конкуренты пока не добавлены — открой блок выше и загрузи первую группу")
    else:
        # ---- страна → её группы ----
        comp_df["market"] = comp_df["market"].replace("", "—")
        mkts = sorted({m for m in comp_df["market"].tolist() if m})
        cnt_by_mkt = comp_df.groupby("market")["asin"].count().to_dict()

        f1, f2, f3, f4, f5 = st.columns([1.2, 1.8, 0.9, 1.2, 1.4])
        sel_mkt = f1.selectbox("Страна", options=mkts, key="comp_f_mkt",
                               format_func=lambda m: f"{m} · {cnt_by_mkt.get(m, 0)} ASIN")
        in_mkt = comp_df[comp_df["market"] == sel_mkt]
        groups_all = sorted({g for g in in_mkt["grp"].tolist() if g})
        sel_groups = f2.multiselect("Группы", options=groups_all, default=groups_all,
                                    key=f"comp_f_grp_{sel_mkt}",
                                    placeholder="все группы этой страны")
        comp_days = f3.selectbox("Период", [7, 14, 30, 60, 90], index=0,
                                 format_func=lambda d: f"{d} дн.", key="comp_f_days")
        metrics = f4.multiselect("Метрики",
                                 ["BSR", "Reviews", "Rating", "Price", "List Price", "Скидка",
                                  "Deal", "Купон"],
                                 default=["BSR", "Reviews", "Rating", "Price"], key="comp_f_metrics",
                                 help="List Price — цена до скидки · Скидка — бейдж −N% · "
                                      "Deal — «Price Drop» и подобные · Купон — есть ли купон")
        color_mode = f5.selectbox(
            "Раскраска", ["Изменение к прошлому замеру", "Место в группе"], key="comp_color_mode",
            help="«Изменение» — стало лучше или хуже со вчера. "
                 "«Место в группе» — как позиция выглядит на фоне остальных в этой же группе.")

        # бот именно этой страны: свой, если задан TELEGRAM_BOT_TOKEN_<CC>, иначе общий
        if NOTIFIER_OK:
            ch_country = notifier.channel_for_country(sel_mkt)
            bot_user, bot_err = _bot_name(ch_country)
            own_bot = ch_country != "comp"
            if bot_user:
                st.markdown(
                    f"<div style='margin:2px 0 10px'>"
                    f"<a href='https://t.me/{bot_user}' target='_blank' style='display:inline-block;"
                    f"background:#229ED9;color:#fff;padding:5px 13px;border-radius:999px;font-size:13px;"
                    f"font-weight:600;text-decoration:none'>✈️ Отчёты по {sel_mkt} — @{bot_user}</a>"
                    f"<span class='muted' style='margin-left:10px'>подписка: /start"
                    + ("" if own_bot else f" · у {sel_mkt} своего бота нет, отчёты идут в общий "
                                          "(секрет TELEGRAM_BOT_TOKEN_" + sel_mkt + ")") +
                    "</span></div>", unsafe_allow_html=True)
            elif bot_err:
                st.caption(f"Telegram не принял токен канала {ch_country}: {bot_err}")

        use_groups = sel_groups or groups_all
        view = in_mkt[in_mkt["grp"].isin(use_groups)]
        asins = view["asin"].tolist()

        # ---- сводка «мы против лучшего конкурента» ----
        def _n(fmt, v):
            """Тысячи — неразрывным пробелом: 40 575, а не 40,575."""
            return fmt.format(v).replace(",", "\u00a0")

        def comp_takeaways(facts):
            """Короткий вывод в конце сводки: где горит, где выигрываем, что с ценой."""
            if not facts:
                return ""
            out = []
            worst = [f for f in facts if f["lag_rating"] and f["lag_bsr"] and f["lag_reviews"]]
            if worst:
                names = ", ".join(f["group"] for f in worst[:4])
                out.append(f"🔥 Отстаём по всему: {names}"
                           + (f" и ещё {len(worst) - 4}" if len(worst) > 4 else ""))
            gaps = [f for f in facts if f["lag_bsr"] and f["our_bsr"] and f["best_bsr"]]
            if gaps:
                top = max(gaps, key=lambda f: f["our_bsr"] / max(1, f["best_bsr"]))
                n = int(round(top["our_bsr"] / max(1, top["best_bsr"])))
                if n >= 3:
                    word = "раза" if n % 10 in (2, 3, 4) and not 11 <= n % 100 <= 14 else "раз"
                    out.append(f"📉 Дальше всех по BSR: {top['group']} — наш "
                               f"{top['our_bsr']:,.0f} против {top['best_bsr']:,.0f} "
                               f"у {top['best_bsr_brand']} (в {n} {word})".replace(",", " "))
            pricey = [f for f in facts if f["pricier"]]
            if pricey:
                both = [f["group"] for f in pricey if f["lag_bsr"]]
                out.append(f"💸 Дороже рынка: {', '.join(f['group'] for f in pricey[:4])}"
                           + (f" · из них просели по BSR: {', '.join(both)}" if both else ""))
            else:
                out.append("💸 По цене мы ниже рынка во всех группах")
            lead = [f for f in facts if not f["lag_rating"] and not f["lag_bsr"]]
            if lead:
                out.append(f"✅ Уверенно идём: {', '.join(f['group'] for f in lead[:5])}")
            lag_r = [f for f in facts if f["lag_rating"]]
            if len(lag_r) >= max(3, int(len(facts) * 0.6)):
                out.append(f"⭐ Рейтинг ниже конкурентов в {len(lag_r)} из {len(facts)} групп — "
                           "смотри причины негатива, это не разовое")
            return "\n<b>Итого</b>\n" + "\n".join(out) + "\n" if out else ""

        def _esc(v):
            """& < > ломают HTML-разметку Telegram — например «Men SS & Socks»."""
            return (str(v or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

        def build_group_report(country, groups, comp_view):
            ids = comp_view["asin"].tolist()
            cut3 = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=10)
            last = (full_df[(full_df["asin"].isin(ids)) & (full_df["source"] == country)
                            & (full_df["created_at"] >= cut3)].copy()
                    if not full_df.empty else pd.DataFrame())
            if last.empty:
                return None, pd.DataFrame()
            last = last.sort_values("created_at")
            latest = last.groupby("asin").last().reset_index()
            # у каждой метрики свой последний удачный замер: BSR приходит не всегда
            for _c in ("rating", "review_count", "bsr_num", "price_num"):
                _ok = last.dropna(subset=[_c]).groupby("asin").last()
                latest[_c] = latest["asin"].map(_ok[_c])
                latest[f"{_c}_at"] = latest["asin"].map(_ok["created_at"])
            m = comp_view.set_index("asin")
            latest["brand"] = [str(m.loc[a, "brand"]) if a in m.index else "" for a in latest["asin"]]
            latest["grp"] = [str(m.loc[a, "grp"]) if a in m.index else "" for a in latest["asin"]]
            latest["own"] = latest["brand"].apply(is_own_brand)

            facts = []
            lines = [f"📊 <b>Мониторинг конкурентов — {_esc(country)}</b>",
                     f"<i>{datetime.datetime.now(ZoneInfo(selected_tz)):%d.%m.%Y %H:%M}</i>", ""]
            rows = []
            for g in groups:
                part = latest[latest["grp"] == g]
                if part.empty:
                    continue
                ours, comp_all = part[part["own"]], part[~part["own"]]
                # «лучшим» не считаем новичка с парой оценок
                comp = comp_all[comp_all["review_count"].fillna(0) >= COMP_MIN_REVIEWS]
                if comp.empty:
                    comp = comp_all.iloc[0:0]
                lines.append(f"📌 <b>{_esc(g)}</b>")
                lines.append(f"  • Товары: {len(part)} (наших: {len(ours)}, конкурентов: {len(comp_all)}"
                             + (f", сопоставимых: {len(comp)}" if len(comp) != len(comp_all) else "") + ")")
                row = {"Группа": g, "ASIN всего": len(part),
                       "Наших": len(ours), "Конкурентов": len(comp_all)}

                def _age(row, col):
                    ts = row.get(f"{col}_at")
                    if ts is None or pd.isna(ts):
                        return ""
                    ts = pd.to_datetime(ts)
                    if (pd.Timestamp.now(tz="UTC") - ts).total_seconds() / 3600 <= 30:
                        return ""
                    return f" ⏳ от {ts.tz_convert(ZoneInfo(selected_tz)):%d.%m}"

                def cmp_line(label, col, better="max", fmt="{:.1f}"):
                    """Сравнение с сильнейшим конкурентом. Бренд показываем всегда;
                    ⏳ — цифра не из последнего прогона."""
                    o = ours[col].dropna()
                    c = comp[col].dropna()
                    if o.empty and c.empty:
                        return
                    if o.empty:
                        ov, o_age = None, ""
                    else:
                        oidx = o.idxmax() if better == "max" else o.idxmin()
                        ov, o_age = o.loc[oidx], _age(ours.loc[oidx], col)
                    if c.empty:
                        cv, cb, c_age = None, "", ""
                    else:
                        idx = c.idxmax() if better == "max" else c.idxmin()
                        cv = c.loc[idx]
                        cb = _esc(str(comp.loc[idx, "brand"])[:22]) or "конкурент"
                        c_age = _age(comp.loc[idx], col)
                    if ov is None:
                        lines.append(f"  • {label}: у нас данных нет · сильнейший "
                                     f"{_n(fmt, cv)}{c_age} — {cb} 🔴")
                        row[label] = f"— / {_n(fmt, cv)}"
                        return
                    if cv is None:
                        lines.append(f"  • {label}: у нас {fmt.format(ov)}{o_age} · "
                                     "сопоставимых конкурентов нет")
                        row[label] = f"{_n(fmt, ov)} / —"
                        return
                    win = ov >= cv if better == "max" else ov <= cv
                    verdict = "мы впереди 🟢" if win else "отстаём 🔴"
                    lines.append(f"  • {label}: у нас {_n(fmt, ov)}{o_age} · сильнейший "
                                 f"{_n(fmt, cv)}{c_age} ({cb}) — {verdict}")
                    row[label] = f"{_n(fmt, ov)} / {_n(fmt, cv)} {'🟢' if win else '🔴'}"

                cmp_line("Рейтинг", "rating", "max", "{:.1f}")
                cmp_line("BSR", "bsr_num", "min", "{:,.0f}")
                cmp_line("Отзывы", "review_count", "max", "{:,.0f}")
                # цена: сравниваем со средней у конкурентов
                po, pc = ours["price_num"].dropna(), comp["price_num"].dropna()
                pricier = False
                if not po.empty and not pc.empty:
                    avg = pc.mean()
                    pricier = po.mean() > avg
                    lines.append(f"  • Цена: у нас {po.mean():.2f} · средняя у конкурентов {avg:.2f} — "
                                 + ("мы дороже 🔴" if pricier else "мы дешевле 🟢"))
                    row["Цена"] = f"{po.mean():.2f} / {avg:.2f} {'🔴' if pricier else '🟢'}"

                # промо: купоны и Prime-эксклюзив — видно, чем давит конкурент
                for pcol, plabel in (("coupon", "Купоны"), ("prime_excl", "Prime")):
                    if pcol not in part.columns:
                        continue
                    o_on = int(ours[pcol].fillna(False).astype(bool).sum())
                    c_on = int(comp[pcol].fillna(False).astype(bool).sum())
                    if o_on == 0 and c_on == 0:
                        lines.append(f"  • {plabel}: нет ни у кого 🟢")
                    elif c_on and not o_on:
                        lines.append(f"  • {plabel}: у нас нет · у конкурентов {c_on} из "
                                     f"{len(comp)} 🔴")
                    elif o_on and not c_on:
                        lines.append(f"  • {plabel}: у нас {o_on} · у конкурентов нет 🟢")
                    else:
                        lines.append(f"  • {plabel}: у нас {o_on} из {len(ours)} · "
                                     f"у конкурентов {c_on} из {len(comp)}")

                def _lag(col, better):
                    o, c = ours[col].dropna(), comp[col].dropna()
                    if o.empty or c.empty:
                        return False, None, None, ""
                    ov = o.max() if better == "max" else o.min()
                    idx = c.idxmax() if better == "max" else c.idxmin()
                    cv = c.loc[idx]
                    lag = ov < cv if better == "max" else ov > cv
                    return bool(lag), float(ov), float(cv), str(comp.loc[idx, "brand"])[:22]

                _lr, _, _, _ = _lag("rating", "max")
                _lb, _ob, _cb, _bb = _lag("bsr_num", "min")
                _lv, _, _, _ = _lag("review_count", "max")
                facts.append({"group": g, "lag_rating": _lr, "lag_bsr": _lb, "lag_reviews": _lv,
                              "pricier": pricier, "our_bsr": _ob, "best_bsr": _cb,
                              "best_bsr_brand": _bb})
                lines.append("")
                rows.append(row)
            return "\n".join(lines) + comp_takeaways(facts), pd.DataFrame(rows)

        # быстрая отправка сводки по текущей стране
        if NOTIFIER_OK:
            _ch = notifier.channel_for_country(sel_mkt)
            _bu, _ = _bot_name(_ch)
            sb1, sb2 = st.columns([1.6, 4])
            if _bu and sb1.button(f"📤 Отправить сводку по {sel_mkt}", key=f"quick_send_{sel_mkt}",
                                  width="stretch",
                                  help=f"Посчитает и отправит в @{_bu} прямо сейчас"):
                with st.spinner("Считаю сводку…"):
                    txt, _df = build_group_report(sel_mkt, use_groups, view)
                if not txt:
                    st.warning("Нет свежих замеров по этой стране — сначала прогон")
                else:
                    try:
                        okn, tot = notifier.broadcast(
                            txt + f"\n<a href=\"{notifier.DASHBOARD_URL}\">Открыть дашборд →</a>",
                            channel=_ch)
                        if tot == 0:
                            st.warning(f"У @{_bu} нет подписчиков — открой бота и отправь /start")
                        elif okn < tot:
                            st.warning(f"Отправлено {okn} из {tot} в @{_bu}")
                            for err in getattr(notifier, "LAST_SEND_ERRORS", [])[:5]:
                                st.caption(f"Telegram: {err}")
                        else:
                            st.success(f"Отправлено {okn} из {tot} в @{_bu}")
                    except Exception as e:
                        st.error(f"Ошибка: {e}")
            sb2.markdown(f"<div class='muted' style='margin-top:8px'>Сводка по группам "
                         f"{sel_mkt} уходит в @{_bu or '—'}. То же самое приходит само "
                         f"после каждого сбора.</div>", unsafe_allow_html=True)

        # поиск по таблице: ASIN, бренд, название, группа
        q_comp = st.text_input("Поиск", key=f"comp_q_{sel_mkt}", label_visibility="collapsed",
                               placeholder="🔍 поиск: ASIN, бренд, название или группа")
        if q_comp.strip():
            ql = q_comp.strip().lower()
            _m = view.set_index("asin")
            keep = [a for a in asins
                    if ql in " ".join([a] + [str(_m.loc[a, f] or "") for f in
                                             ("brand", "title", "grp")]).lower()]
            if keep:
                asins = keep
                view = view[view["asin"].isin(keep)]   # история берётся по asins ниже
            else:
                st.warning(f"По запросу «{q_comp}» ничего не найдено")
                asins, view = [], view.iloc[0:0]

        st.markdown(f"#### Таблица — {sel_mkt} · {len(asins)} ASIN"
                    + (f" · фильтр: «{q_comp}»" if q_comp.strip() else ""))
        _t0 = time.time()
        _timing = {}
        # берём из уже загруженной истории — отдельный запрос к базе не нужен
        if full_df.empty or not asins:
            hist = pd.DataFrame()
        else:
            cut = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=int(comp_days))
            # source — страна, с витрины которой сняли замер: у одного ASIN
            # могут быть данные и по DE, и по CA, берём только нужную
            hist = full_df[(full_df["asin"].isin(asins))
                           & (full_df["source"] == sel_mkt)
                           & (full_df["created_at"] >= cut)].copy()
        if not asins:
            st.warning("В этой стране и группах нет ASIN — проверь фильтры выше")
        if hist.empty:
            st.warning("По этой стране ещё нет замеров — запусти прогон")
        else:
            hist["day"] = hist["created_at"].dt.tz_convert(ZoneInfo(selected_tz)).dt.floor("D")
            snap = hist.sort_values("created_at").groupby(["asin", "day"]).last().reset_index()
            days_c = sorted(snap["day"].unique())
            labels = [pd.Timestamp(d).strftime("%d.%m") for d in days_c]

            piv = {
                "BSR": snap.pivot(index="asin", columns="day", values="bsr_num").reindex(columns=days_c),
                "Reviews": snap.pivot(index="asin", columns="day", values="review_count").reindex(columns=days_c),
                "Rating": snap.pivot(index="asin", columns="day", values="rating").reindex(columns=days_c),
                "Price": snap.pivot(index="asin", columns="day", values="price_num").reindex(columns=days_c),
            }
            # промо-метрики: приходят строками, поэтому pivot без агрегации чисел
            for _key, _col in (("List Price", "list_price"), ("Скидка", "discount"),
                               ("Deal", "deal_info")):
                if _col in snap.columns:
                    piv[_key] = (snap.pivot(index="asin", columns="day", values=_col)
                                 .reindex(columns=days_c))
            if "coupon" in snap.columns:
                piv["Купон"] = (snap.assign(_c=snap["coupon"].map({True: "есть", False: ""}))
                                .pivot(index="asin", columns="day", values="_c")
                                .reindex(columns=days_c))
            meta = view.set_index("asin")

            TEXT_METRICS = {"List Price", "Скидка", "Deal", "Купон"}

            def fmt_v(metric, v):
                if pd.isna(v):
                    return ""
                if metric in TEXT_METRICS:          # приходят строкой как есть
                    return str(v)
                if metric == "Rating":
                    return f"{v:.1f}"
                if metric == "Price":
                    return f"{v:,.2f}".replace(",", " ")
                return f"{int(v):,}".replace(",", " ")

            # шкала «лучше → хуже» для режима «Место в группе»
            RANK_SCALE = ["#1f8a4c", "#7ec97e", "#d9f0d3", "#ffe9b3", "#ffc09b", "#e8534f"]

            def rank_css(pos, total):
                """pos — место (0 = лучший). Возвращает заливку из шкалы."""
                if total <= 1:
                    return ""
                idx = int(pos / max(1, total - 1) * (len(RANK_SCALE) - 1))
                bg = RANK_SCALE[idx]
                fg = ";color:#fff" if idx in (0, len(RANK_SCALE) - 1) else ""
                return f"background:{bg}{fg}"

            def cell_css_change(metric, v, prev):
                if pd.isna(v):
                    return ""
                if metric == "Rating":
                    return rating_color(v)
                if prev is None or pd.isna(prev) or v == prev:
                    return ""
                if metric == "BSR":        # меньше — лучше; насыщенность по силе изменения
                    delta = abs(prev - v) / prev if prev else 0
                    strong = delta > 0.15
                    if v < prev:
                        return "background:#57d957" if strong else "background:#c8f7c5"
                    return "background:#e8534f;color:#fff" if strong else "background:#ffcdd2"
                if metric == "Reviews":
                    return "background:#c8f7c5" if v > prev else "background:#ffe0b2"
                if metric in TEXT_METRICS:
                    return ""              # текст не красим: сравнивать нечего
                if metric == "Price":      # конкурент снизил цену — тревога
                    drop = abs(prev - v) / prev if prev else 0
                    strong = drop > 0.1
                    if v < prev:
                        return "background:#e8534f;color:#fff" if strong else "background:#ffcdd2"
                    return "background:#c8f7c5"
                return ""

            def cell_css_rank(metric, a, d, grp_asins, table):
                """Место позиции среди своей группы в этот же день."""
                v = table.loc[a, d] if a in table.index else None
                if v is None or pd.isna(v):
                    return ""
                vals = [(x, table.loc[x, d]) for x in grp_asins
                        if x in table.index and pd.notnull(table.loc[x, d])]
                if len(vals) < 2:
                    return ""
                better_first = metric in ("BSR", "Price")   # меньше — «сильнее»
                vals.sort(key=lambda kv: kv[1], reverse=not better_first)
                pos = [k for k, _ in vals].index(a)
                return rank_css(pos, len(vals))

            ncols = 4 + len(labels)
            rows_html = []
            for grp in use_groups:
                grp_asins = view[view["grp"] == grp]["asin"].tolist()
                if not grp_asins:
                    continue
                rows_html.append(
                    f"<tr class='ghead'><td colspan='{ncols}'>▸ {grp} "
                    f"<span style='font-weight:400;color:#6e6e73'>· {sel_mkt} · "
                    f"{len(grp_asins)} ASIN</span></td></tr>")
                # наши бренды — наверх группы, дальше конкуренты по бренду
                def sort_key(a):
                    b = str(meta.loc[a, "brand"]) if a in meta.index else ""
                    # наши → бренд → ASIN: позиции одного бренда всегда рядом
                    return (0 if is_own_brand(b) else 1, b.lower(), a)

                grp_asins = sorted(grp_asins, key=sort_key)

                for metric in metrics:
                    table = piv[metric]
                    present = [a for a in grp_asins if a in table.index]
                    if not present:
                        continue
                    rows_html.append(f"<tr class='mhead'><td colspan='{ncols}'>{metric}</td></tr>")
                    own_count = sum(1 for a in present
                                    if is_own_brand(str(meta.loc[a, "brand"]) if a in meta.index else ""))
                    for i_row, a in enumerate(present):
                        if own_count and i_row == own_count:
                            rows_html.append(
                                f"<tr class='sep'><td colspan='{ncols}'>— конкуренты —</td></tr>")
                        m = meta.loc[a] if a in meta.index else {}
                        brand = str(m.get("brand", "") or "")[:22]
                        title = str(m.get("title", "") or "")[:70]
                        dom = MARKET_DOMAINS.get(sel_mkt, "amazon.com.be")
                        no_data = all(pd.isna(table.loc[a, d]) for d in days_c)
                        flag = " ⚠️" if no_data else ""
                        mine = is_own_brand(brand)
                        cls = "c-asin" + (" nodata" if no_data else "")
                        tds = [f"<td class='{cls}'>"
                               f"<a href='https://www.{dom}/dp/{a}' target='_blank'>{a}</a>{flag}</td>",
                               f"<td class='c-brand'>{brand or '—'}</td>",
                               f"<td class='c-cty'>{sel_mkt}</td>",
                               f"<td class='c-title' title='{title}'>{title}</td>"]
                        prev = None
                        for d in days_c:
                            v = table.loc[a, d]
                            css = (cell_css_change(metric, v, prev)
                                   if color_mode.startswith("Изменение")
                                   else cell_css_rank(metric, a, d, present, table))
                            tds.append(f"<td style='{css}'>{fmt_v(metric, v)}</td>")
                            if pd.notnull(v):
                                prev = v
                        rows_html.append(f"<tr class='{'mine' if mine else ''}'>{''.join(tds)}</tr>")

            th = "".join(f"<th>{c}</th>" for c in ["ASIN", "Бренд", "Стр.", "Название"] + labels)
            html_c = f"""
<style>
.cmp-wrap {{ max-height:800px; overflow:auto; border:1px solid #e5e5ea; border-radius:12px; background:#fff; }}
.cmp {{ border-collapse:separate; border-spacing:0; font-size:12.5px; min-width:100%; }}
.cmp th {{ position:sticky; top:0; background:#f5f5f7; color:#6e6e73; font-weight:600;
           padding:8px 10px; border-bottom:1px solid #e5e5ea; white-space:nowrap; z-index:2; text-align:right; }}
.cmp th:nth-child(-n+4) {{ text-align:left; }}
.cmp td {{ padding:6px 10px; border-bottom:1px solid #f0f0f2; text-align:right; white-space:nowrap; }}
.cmp td:nth-child(-n+4) {{ text-align:left; }}
.cmp td.c-asin {{ position:sticky; left:0; background:#fff; z-index:1; min-width:130px;
                  font-family:ui-monospace,Menlo,monospace; font-weight:600; }}
.cmp td.c-brand {{ position:sticky; left:130px; background:#fff; z-index:1; min-width:150px; }}
.cmp td.c-asin a {{ color:#0071e3; text-decoration:none; }}
.cmp td.c-title {{ max-width:240px; overflow:hidden; text-overflow:ellipsis; color:#6e6e73; }}
.cmp td.nodata {{ background:#fff4f4; }}
.cmp tr.mine td {{ background:#eaf4ff; font-weight:600; }}
.cmp tr.mine td.c-asin {{ background:#eaf4ff; box-shadow: inset 3px 0 0 #0071e3; }}
.cmp tr.mine td.c-brand {{ background:#eaf4ff; color:#0056b3; }}
.cmp td.nodata a {{ color:#c5221f; }}
.cmp th:nth-child(1) {{ position:sticky; left:0; z-index:3; }}
.cmp th:nth-child(2) {{ position:sticky; left:130px; z-index:3; }}
.cmp tr.ghead td {{ background:#1d1d1f; color:#fff; font-size:13.5px; font-weight:650;
                    padding:9px 12px; position:sticky; left:0; }}
.cmp tr.mhead td {{ background:#e8e8ed; font-weight:650; padding:6px 12px;
                    border-top:1px solid #c7c7cc; position:sticky; left:0; }}
.cmp tr.sep td {{ background:#fafafa; color:#8e8e93; font-size:11.5px; padding:3px 12px;
                  border-top:1px dashed #c7c7cc; position:sticky; left:0; }}
</style>
<div class='cmp-wrap'><table class='cmp'><thead><tr>{th}</tr></thead>
<tbody>{''.join(rows_html)}</tbody></table></div>
"""
            # какие позиции пустые на последнем замере
            last_day = days_c[-1]
            empty_asins = [a for a in asins
                           if all(pd.isna(piv[m].loc[a, last_day])
                                  for m in ("BSR", "Reviews", "Rating", "Price")
                                  if a in piv[m].index)
                           or a not in piv["Rating"].index]

            _timing["подготовка"] = time.time() - _t0
            st.caption(f"Замеров в базе: {len(hist)} · дней: {len(days_c)} · "
                       f"позиций с данными: {piv['Rating'].shape[0]} · "
                       f"подготовка {_timing['подготовка']:.2f}с · "
                       f"история загружена за {st.session_state.get('full_df_sec', 0):.2f}с")
            # быстрый пересбор: проверить, что по позиции сейчас на Amazon
            rf1, rf2, rf3 = st.columns([2.4, 1.2, 1.2])
            pick_now = rf1.multiselect(
                "Обновить позиции", options=asins, default=[], key=f"comp_quick_{sel_mkt}",
                label_visibility="collapsed",
                format_func=lambda a: f"{a} · {sel_mkt}",
                placeholder="выбери ASIN — соберём заново и покажем актуальные данные")
            if rf2.button(f"↻ Обновить ({len(pick_now)})", disabled=not pick_now, type="primary",
                          key=f"comp_quick_btn_{sel_mkt}", width="stretch"):
                run_collection([f"https://www.{MARKET_DOMAINS[sel_mkt]}/dp/{a}" for a in pick_now],
                               "Конкуренты (точечно)")
            if rf3.button(f"↻ Всё, что видно ({len(asins)})", key=f"comp_quick_all_{sel_mkt}",
                          width="stretch", disabled=not asins,
                          help="Пересобрать все позиции, попавшие в таблицу после фильтров и поиска"):
                run_collection([f"https://www.{MARKET_DOMAINS[sel_mkt]}/dp/{a}" for a in asins],
                               f"Конкуренты ({sel_mkt})")

            vmode = st.radio("Вид", ["Список позиций", "По датам (как в шите)"], horizontal=True,
                             key=f"comp_view_{sel_mkt}", label_visibility="collapsed")

            if vmode == "Список позиций":
                last_day2 = days_c[-1]
                prev_day2 = days_c[-2] if len(days_c) > 1 else None

                def val(metric, a, d):
                    t = piv[metric]
                    return t.loc[a, d] if (a in t.index and d is not None) else None

                # время последнего замера по каждой позиции
                last_ts = (hist.sort_values("created_at").groupby("asin")["created_at"].last()
                           if not hist.empty else pd.Series(dtype="datetime64[ns, UTC]"))

                rows = []
                for a in asins:
                    m = meta.loc[a] if a in meta.index else {}
                    brand = str(m.get("brand", "") or "")
                    r = val("Rating", a, last_day2)
                    rc = val("Reviews", a, last_day2)
                    bs = val("BSR", a, last_day2)
                    pr = val("Price", a, last_day2)
                    d_bs = (val("BSR", a, prev_day2) - bs) if (prev_day2 is not None
                            and pd.notnull(bs) and pd.notnull(val("BSR", a, prev_day2))) else None
                    d_rc = (rc - val("Reviews", a, prev_day2)) if (prev_day2 is not None
                            and pd.notnull(rc) and pd.notnull(val("Reviews", a, prev_day2))) else None
                    d_pr = (pr - val("Price", a, prev_day2)) if (prev_day2 is not None
                            and pd.notnull(pr) and pd.notnull(val("Price", a, prev_day2))) else None
                    ts = last_ts.get(a)
                    rows.append({
                        "Наш": "🔵" if is_own_brand(brand) else "",
                        "Замер": (pd.to_datetime(ts).tz_convert(ZoneInfo(selected_tz)).strftime("%d.%m %H:%M")
                                  if pd.notnull(ts) else "—"),
                        "ASIN": f"https://www.{MARKET_DOMAINS.get(sel_mkt, 'amazon.com.be')}/dp/{a}",
                        "Бренд": brand or "—",
                        "Группа": str(m.get("grp", "") or ""),
                        "Рейтинг": f"{rating_emoji(r)} {r:.1f}" if pd.notnull(r) else "⚪ —",
                        "Отзывы": int(rc) if pd.notnull(rc) else None,
                        "Δ отз.": int(d_rc) if d_rc is not None else None,
                        "BSR": int(bs) if pd.notnull(bs) else None,
                        "Δ BSR": int(d_bs) if d_bs is not None else None,
                        "Цена": round(float(pr), 2) if pd.notnull(pr) else None,
                        "Δ цены": round(float(d_pr), 2) if d_pr is not None else None,
                        "Название": str(m.get("title", "") or ""),
                    })
                flat = pd.DataFrame(rows)
                flat["_b"] = flat["Бренд"].str.lower()
                flat = (flat.sort_values(["Группа", "Наш", "_b", "BSR"],
                                         ascending=[True, False, True, True], na_position="last")
                        .drop(columns=["_b"]))
                st.dataframe(
                    flat, width="stretch", hide_index=True,
                    height=min(760, 40 + 35 * len(flat)),
                    column_config={
                        "Наш": st.column_config.TextColumn("", width="small"),
                        "Замер": st.column_config.TextColumn(
                            "Замер", width="small",
                            help="Когда сняли последние данные по этой позиции"),
                        "ASIN": st.column_config.LinkColumn("ASIN", width="medium",
                                                            display_text=r"/dp/([A-Z0-9]{10})"),
                        "Бренд": st.column_config.TextColumn("Бренд", width="medium"),
                        "Группа": st.column_config.TextColumn("Группа", width="small"),
                        "Рейтинг": st.column_config.TextColumn("Рейтинг", width="small"),
                        "Отзывы": st.column_config.NumberColumn("Отзывы", width="small"),
                        "Δ отз.": st.column_config.NumberColumn("Δ отз.", format="%+d", width="small"),
                        "BSR": st.column_config.NumberColumn("BSR", format="%d", width="small"),
                        "Δ BSR": st.column_config.NumberColumn("Δ BSR", format="%+d", width="small",
                                                               help="Минус — позиция улучшилась"),
                        "Цена": st.column_config.NumberColumn("Цена", format="%.2f", width="small"),
                        "Δ цены": st.column_config.NumberColumn("Δ цены", format="%+.2f", width="small"),
                        "Название": st.column_config.TextColumn("Название", width="large"),
                    })
                st.caption(f"Последний замер {pd.Timestamp(last_day2).strftime('%d.%m')} · "
                           f"🔵 — наши позиции · Δ считается к предыдущему замеру · "
                           "колонки сортируются кликом по заголовку · "
                           f"таблица построена за {time.time() - _t0:.2f}с")

            if vmode != "Список позиций":
                st.caption(f"{len(use_groups)} групп · {len(asins)} ASIN × {len(days_c)} дней"
                           + (f" · без данных: {len(empty_asins)}" if empty_asins else ""))

                with st.expander("↻ Выбрать ASIN для пересбора"
                                 + (f" · без данных: {len(empty_asins)}" if empty_asins else ""),
                                 expanded=bool(empty_asins)):
                    # что реально собралось по каждой позиции на последнем замере
                    last_by_asin = (hist.sort_values("created_at").groupby("asin").last()
                                    if not hist.empty else pd.DataFrame())

                    def what_we_have(a):
                        if a not in last_by_asin.index:
                            return "—", "ни разу не собрано"
                        r = last_by_asin.loc[a]
                        got = []
                        got.append("★" if pd.notnull(r["rating"]) else "·")
                        got.append("💬" if pd.notnull(r["review_count"]) else "·")
                        got.append("#" if pd.notnull(r["bsr_num"]) else "·")
                        got.append("€" if pd.notnull(r["price_num"]) else "·")
                        when = pd.to_datetime(r["created_at"]).tz_convert(ZoneInfo(selected_tz))
                        return " ".join(got), when.strftime("%d.%m %H:%M")

                    have, when_col = zip(*[what_we_have(a) for a in asins]) if asins else ((), ())

                    pick_tbl = pd.DataFrame({
                        "✓": [a in empty_asins for a in asins],
                        "ASIN": asins,
                        "Бренд": [str(meta.loc[a, "brand"]) if a in meta.index else "" for a in asins],
                        "Группа": [str(meta.loc[a, "grp"]) if a in meta.index else "" for a in asins],
                        "Собрано": list(have),
                        "Когда": list(when_col),
                    })
                    edited_pick = st.data_editor(
                        pick_tbl, width="stretch", hide_index=True,
                        height=min(360, 40 + 35 * len(pick_tbl)),
                        key=f"comp_pick_{sel_mkt}_{len(empty_asins)}",
                        column_config={
                            "✓": st.column_config.CheckboxColumn("✓", width="small"),
                            "ASIN": st.column_config.TextColumn("ASIN", width="medium", disabled=True),
                            "Бренд": st.column_config.TextColumn("Бренд", width="medium", disabled=True),
                            "Группа": st.column_config.TextColumn("Группа", width="small", disabled=True),
                            "Собрано": st.column_config.TextColumn(
                                "Собрано", width="small", disabled=True,
                                help="★ рейтинг · 💬 отзывы · # BSR · € цена. Точка — метрики нет"),
                            "Когда": st.column_config.TextColumn("Последний сбор", width="small", disabled=True),
                        })
                    pick_comp = edited_pick.loc[edited_pick["✓"], "ASIN"].tolist()

                    b1, b2, b3 = st.columns([1.2, 1.2, 3])
                    if b1.button(f"↻ Обновить отмеченные ({len(pick_comp)})", disabled=not pick_comp,
                                 type="primary", key=f"comp_upd_btn_{sel_mkt}", width="stretch"):
                        run_collection([f"https://www.{MARKET_DOMAINS[sel_mkt]}/dp/{a}" for a in pick_comp], "Конкуренты (точечно)")
                    if b2.button(f"↻ Все в группе ({len(asins)})", key=f"comp_upd_grp_{sel_mkt}",
                                 width="stretch"):
                        run_collection([f"https://www.{MARKET_DOMAINS[sel_mkt]}/dp/{a}" for a in asins], f"Конкуренты ({sel_mkt})")

                    st.markdown("<div class='muted' style='margin-top:8px'>Колонка «Собрано»: "
                                "<b>★</b> рейтинг · <b>💬</b> отзывы · <b>#</b> BSR · <b>€</b> цена; "
                                "точка — метрика не пришла. Галочки стоят там, где не пришло ничего.</div>",
                                unsafe_allow_html=True)

                st.markdown(html_c, unsafe_allow_html=True)
                if color_mode.startswith("Изменение"):
                    legend = ("<b>BSR</b>: 🟩 позиция выросла (номер меньше) · 🟥 просела; яркий цвет — "
                              "сдвиг больше 15% &nbsp;·&nbsp; <b>Reviews</b>: 🟩 прибавились &nbsp;·&nbsp; "
                              "<b>Rating</b>: по логике Amazon &nbsp;·&nbsp; "
                              "<b>Price</b>: 🟥 конкурент снизил цену (яркий — больше 10%) · 🟩 поднял")
                else:
                    legend = ("Шкала от зелёного к красному — место в своей группе за этот день. "
                              "<b>BSR</b> и <b>Price</b>: меньше значит выше в шкале (дешевле = агрессивнее). "
                              "<b>Rating</b> и <b>Reviews</b>: больше значит выше. "
                              "Так видно, кто в группе лидер, а кто отстаёт, независимо от вчерашних колебаний.")
                st.markdown(f"<div class='muted' style='margin-top:6px'>{legend} &nbsp;·&nbsp; "
                            "<b style='background:#eaf4ff;padding:1px 8px;border-radius:4px;"
                            "box-shadow:inset 3px 0 0 #0071e3'>голубым</b> — наши позиции, они наверху группы</div>", unsafe_allow_html=True)

                csv_rows = []
                for metric in metrics:
                    t = piv[metric].copy()
                    t.columns = labels
                    t.insert(0, "Метрика", metric)
                    t.insert(1, "Группа", [str(meta.loc[a, "grp"]) if a in meta.index else "" for a in t.index])
                    t.insert(2, "Бренд", [str(meta.loc[a, "brand"]) if a in meta.index else "" for a in t.index])
                    t.index.name = "ASIN"
                    csv_rows.append(t.reset_index())
                out_csv = pd.concat(csv_rows, ignore_index=True)
                st.download_button("⬇ CSV", out_csv.to_csv(index=False).encode("utf-8-sig"),
                                   f"competitors_{sel_mkt}.csv", "text/csv", key="comp_csv")


        st.markdown("---")
        chips = " ".join(
            f"<span style='display:inline-block;background:#fff;border:1px solid #e5e5ea;border-radius:999px;"
            f"padding:3px 12px;margin:2px 4px 2px 0;font-size:12.5px'>{g} · "
            f"<b>{len(in_mkt[in_mkt['grp'] == g])}</b></span>" for g in groups_all)
        st.markdown(f"<div style='margin:2px 0 10px'>{chips}</div>", unsafe_allow_html=True)

        r1, r2, r3 = st.columns([3, 1, 1])
        r1.markdown(f"**{sel_mkt}** · групп: {len(use_groups)} · ASIN: {len(asins)}")
        if r2.button(f"▶ Прогнать {sel_mkt} ({len(asins)})", key="comp_run_mkt", type="primary",
                     width="stretch", disabled=not asins):
            run_collection([f"https://www.{MARKET_DOMAINS[sel_mkt]}/dp/{a}" for a in asins], f"Конкуренты ({sel_mkt})")
        if r3.button(f"▶ Всех ({len(comp_df)})", key="comp_run_all", width="stretch"):
            run_collection([f"https://www.{MARKET_DOMAINS.get(m, 'amazon.com')}/dp/{a}" for a, m in zip(comp_df["asin"], comp_df["market"])], "Конкуренты")

    with st.expander(f"📥 Добавить конкурентов — сейчас в базе: {len(comp_df)}", expanded=comp_df.empty):
        load_mode = st.radio("Способ загрузки",
                             ["Одна группа (пачкой)", "Таблицей: ASIN + группа + страна"],
                             horizontal=True, key="comp_load_mode")

        if load_mode == "Таблицей: ASIN + группа + страна":
            st.markdown("<div class='muted'>Вставь из гугл-шита или загрузи файл. Колонки распознаются "
                        "по названию: <code>ASIN</code>, <code>группа</code>/<code>group</code>, "
                        "<code>страна</code>/<code>market</code>, <code>бренд</code>. "
                        "Можно вставлять прямо со вкладками — как копируется из таблицы.</div>",
                        unsafe_allow_html=True)
            t1, t2 = st.columns([3, 1])
            pasted = t1.text_area(
                "Вставь таблицу (первая строка — заголовки)", height=160, key="comp_paste_tbl",
                placeholder=("ASIN\tГруппа\tСтрана\n"
                             "B08DG72NWJ\tMen LS\tDE\n"
                             "B09X77F1X1\tMen LS\tDE\n"
                             "B0B28QM7RQ\tMen Pants\tUS"))
            up = t2.file_uploader("…или файл", type=["csv", "xlsx"], key="comp_file")
            def_mkt = t2.selectbox("Страна по умолчанию", options=list(MARKET_DOMAINS.keys()), index=3,
                                   key="comp_def_mkt", help="Для строк, где страна не указана")

            raw = None
            try:
                if up is not None:
                    raw = pd.read_excel(up) if up.name.lower().endswith("xlsx") else pd.read_csv(up)
                elif pasted.strip():
                    import io as _io
                    txt = pasted.strip()
                    sep = "\t" if "\t" in txt else (";" if ";" in txt.splitlines()[0] else ",")
                    raw = pd.read_csv(_io.StringIO(txt), sep=sep, engine="python")
            except Exception as e:
                st.error(f"Не разобрал таблицу: {e}")

            if raw is not None and not raw.empty:
                parsed = parse_comp_table(raw)
                if parsed.empty:
                    st.error("Не нашёл колонку с ASIN")
                else:
                    known = set(comp_df["asin"].tolist())
                    fresh = parsed[~parsed["asin"].isin(known)]
                    st.markdown(f"Распознано **{len(parsed)}** строк · новых **{len(fresh)}** · "
                                f"уже есть **{len(parsed) - len(fresh)}**")
                    by_g = (parsed.groupby(["group", "market"]).size()
                            .reset_index(name="ASIN").rename(columns={"group": "Группа", "market": "Страна"}))
                    by_g["Страна"] = by_g["Страна"].replace("", def_mkt + " (по умолч.)")
                    st.dataframe(by_g, width="stretch", hide_index=True,
                                 height=min(260, 40 + 35 * len(by_g)))
                    if st.button(f"➕ Загрузить {len(parsed)} позиций", type="primary", key="comp_tbl_add"):
                        try:
                            save_competitors_table(parsed, def_mkt)
                            st.success(f"Загружено {len(parsed)} · новых {len(fresh)}")
                            st.rerun()
                        except Exception as e:
                            st.error(f"Ошибка: {e}")

        known_groups = sorted({g for g in comp_df["grp"].tolist() if g})
        g1, g2, g3 = st.columns([2, 1, 1])
        if load_mode != "Одна группа (пачкой)":
            g1, g2, g3 = st.empty(), st.empty(), st.empty()
        grp_mode = g1.radio("Группа", ["Выбрать", "Новая"], horizontal=True, key="comp_grp_mode",
                            label_visibility="collapsed") if load_mode == "Одна группа (пачкой)" else None
        if grp_mode == "Выбрать" and known_groups:
            comp_group = g1.selectbox("Товарная группа", options=known_groups, key="comp_grp_sel")
        else:
            comp_group = g1.text_input("Товарная группа", key="comp_grp_new",
                                       placeholder="Men LS, Men Pants, Men Sets, Women LS…")
        comp_market = g2.selectbox("Страна", options=list(MARKET_DOMAINS.keys()), index=3,
                                   key="comp_market", help="DE, US, CA… — к какому маркету относится пачка")
        g3.markdown("<div class='muted' style='margin-top:28px'>Одна пачка = одна группа + одна страна. "
                    "Страна из ссылки перебивает выбор.</div>", unsafe_allow_html=True)

        # что уже лежит в базе для выбранной группы + страны — показываем прямо в поле
        grp_clean = (comp_group or "").strip()
        cur_pairs = []
        if grp_clean and not comp_df.empty:
            _m = comp_df[(comp_df["grp"].astype(str) == grp_clean) & (comp_df["market"] == comp_market)]
            cur_pairs = [(a, comp_market) for a in _m["asin"].tolist()]
        cur_set = set(cur_pairs)

        # nonce меняется после сохранения: поле перечитывает актуальный список из базы
        nonce = st.session_state.setdefault("comp_nonce", 0)
        st.caption(f"В базе по «{grp_clean or '—'}» / {comp_market}: **{len(cur_pairs)}** — они подставлены "
                   "в поле ниже. Дописывай новые ASIN или ссылки, лишние строки удаляй.")

        st.info("🔵 **Свой ASIN кладётся в эту же группу** — в то же поле, что и конкуренты "
                "(не в «Конкуренты» отдельно и не в главное поле). Бренд подтянется сам: Merino.tech = наш, "
                "остальные = конкуренты. Нужны именно **чайлды** — парент рейтинга не имеет.")

        # форма: без неё Streamlit пересчитывает всю вкладку на каждый введённый символ
        with st.form("comp_add_form", clear_on_submit=False):
            comp_text = st.text_area(
                "ASIN или ссылки конкурентов", value="\n".join(a for a, _m2 in cur_pairs),
                height=max(110, min(420, 40 + 24 * len(cur_pairs))),
                key=f"comp_text_{grp_clean}_{comp_market}_{nonce}",
                placeholder="B08DG72NWJ\nhttps://www.amazon.de/dp/B09X77F1X1\n"
                            "B07NGJLLH4")
            checked = st.form_submit_button("🔍 Разобрать пачку", type="secondary")
        if checked or st.session_state.get("comp_parsed"):
            st.session_state["comp_parsed"] = True
        if (comp_text.strip() or cur_pairs) and st.session_state.get("comp_parsed"):
            codes, _d, inv_c, mk_map, bd = parse_asin_batch(comp_text, [], comp_market)
            # позиция = ASIN + страна: один товар бывает конкурентом и в DE, и в CA
            pairs = [(a, mk_map.get(a, comp_market)) for a in codes]
            have = set(zip(comp_df["asin"], comp_df["market"])) if not comp_df.empty else set()
            cmeta = comp_df.set_index(["asin", "market"]) if not comp_df.empty else None

            fresh = [(a, m) for a, m in pairs if (a, m) not in have]
            same = [(a, m) for a, m in pairs if (a, m) in have]
            regroup = [(a, m) for a, m in same
                       if str(cmeta.loc[(a, m), "grp"]) != grp_clean]
            unchanged = [p for p in same if p not in set(regroup)]
            removed = [p for p in cur_pairs if p not in set(pairs)]
            other_country = [a for a, m in fresh
                             if not comp_df.empty and a in set(comp_df["asin"])]

            c1, c2, c3, c4 = st.columns(4)
            c1.markdown(f"🟢 **Новых: {len(fresh)}**"
                        + (f"<br><span class='muted'>тот же ASIN уже есть в другой стране: "
                           f"{len(other_country)} — это отдельные позиции, "
                           f"старые не тронутся</span>" if other_country else ""),
                        unsafe_allow_html=True)
            c2.markdown(f"⚪ **Без изменений: {len(unchanged)}**"
                        + (f"<br><span class='muted'>перенесутся из другой группы в «{grp_clean}»: "
                           f"{len(regroup)}</span>" if regroup else ""), unsafe_allow_html=True)
            c3.markdown(f"🟠 **Убрано из поля: {len(removed)}**"
                        + ("<br><span class='muted'>из базы удалятся только с галочкой ниже</span>"
                           if removed else ""), unsafe_allow_html=True)
            c4.markdown(f"🔴 **Нераспознано: {len(inv_c)}**"
                        + (f" · повторов в пачке: {len(bd)}" if bd else ""))

            if inv_c:
                st.caption("Не распознано: " + ", ".join(inv_c[:15]) + (" …" if len(inv_c) > 15 else ""))

            do_delete = False
            if removed:
                do_delete = st.checkbox(
                    f"Удалить из базы {len(removed)} ASIN, которых нет в поле: "
                    + ", ".join(a for a, _m3 in removed[:8]) + (" …" if len(removed) > 8 else ""),
                    key="comp_confirm_delete")

            to_save = fresh + regroup
            to_delete = removed if do_delete else []
            parts = []
            if fresh:
                parts.append(f"➕ {len(fresh)} новых")
            if regroup:
                parts.append(f"перенести {len(regroup)}")
            if to_delete:
                parts.append(f"🗑 удалить {len(to_delete)}")
            btn = " · ".join(parts) if parts else "Нечего менять"
            if st.button(f"{btn} → «{grp_clean or '—'}» / {comp_market}",
                         type="primary", disabled=not ((to_save or to_delete) and grp_clean),
                         key="comp_add"):
                try:
                    if to_save:
                        save_competitors(to_save, grp_clean)
                        # бренд нужен сразу: по нему «наш/чужой» и отчёты в Telegram.
                        # Без этого он появлялся только после следующего сбора
                        _have_brand = set(comp_df.loc[comp_df["brand"].astype(str).str.strip() != "", "asin"]) \
                            if not comp_df.empty else set()
                        _need = [(a, m) for a, m in to_save if a not in _have_brand][:40]
                        if _need:
                            with st.spinner(f"Подтягиваю бренды: {len(_need)} позиций…"):
                                for _m in sorted({m for _a, m in _need}):
                                    pull_meta([a for a, m in _need if m == _m], _m)
                            st.cache_data.clear()
                    if to_delete:
                        delete_competitors(to_delete)
                    msg = []
                    if fresh:
                        msg.append(f"добавлено {len(fresh)}")
                    if regroup:
                        msg.append(f"перегруппировано {len(regroup)}")
                    if to_delete:
                        msg.append(f"удалено {len(to_delete)}")
                    st.session_state["comp_parsed"] = False
                    st.session_state["comp_nonce"] = nonce + 1
                    st.session_state.pop("comp_confirm_delete", None)
                    st.success(" · ".join(msg) + f" → «{grp_clean}» / {comp_market}")
                    st.rerun()
                except Exception as e:
                    st.error(f"Ошибка: {e}")

        with st.expander("📊 Сводка «мы против лучшего конкурента»", expanded=False):
            ob1, ob2 = st.columns([3, 1])
            cur_own = get_setting("own_brands", OWN_BRANDS_DEFAULT)
            new_own = ob1.text_input("Наши бренды (через запятую)", value=cur_own, key="own_brands_inp",
                                     help="По ним ASIN считается нашим, остальные — конкуренты")
            if new_own != cur_own:
                set_setting("own_brands", new_own)
                own_brands.clear()
                st.rerun()
            ob2.markdown("<div class='muted' style='margin-top:28px'>Бренд подтягивается из API "
                         "при каждом прогоне.</div>", unsafe_allow_html=True)

            rk = f"comp_rep_{sel_mkt}_{'|'.join(use_groups)}"
            if st.button("📊 Посчитать сводку", key=f"btn_{rk}", type="primary"):
                st.session_state[rk] = build_group_report(sel_mkt, use_groups, view)
            rep_text, rep_df = st.session_state.get(rk, (None, pd.DataFrame()))
            if rep_text is None:
                st.caption("Нажми «Посчитать сводку» — она сравнит наши позиции с лучшими "
                           "конкурентами по каждой группе. Считается по запросу, чтобы не "
                           "замедлять страницу.")
            else:
                if not rep_df.empty:
                    st.dataframe(rep_df, width="stretch", hide_index=True,
                                 height=min(420, 40 + 35 * len(rep_df)))
                with st.expander("Текст отчёта", expanded=False):
                    st.code(rep_text.replace("<b>", "").replace("</b>", "")
                            .replace("<i>", "").replace("</i>", ""), language=None)
                sc1, sc2 = st.columns([1, 3])
                ch_for = notifier.channel_for_country(sel_mkt) if NOTIFIER_OK else "comp"
                comp_token = notifier.channel_token(ch_for) if NOTIFIER_OK else None
                if comp_token and sc1.button(f"📤 Отправить в Telegram ({ch_for})",
                                             key="comp_send_tg", type="primary"):
                    try:
                        ok_n, total = notifier.broadcast(
                            rep_text + f"\n<a href=\"{notifier.DASHBOARD_URL}\">Открыть дашборд →</a>",
                            channel=ch_for)
                        if total == 0:
                            st.warning("В канале конкурентов пока нет подписчиков — открой бота и отправь /start")
                        else:
                            st.success(f"Отправлено {ok_n} из {total}")
                    except Exception as e:
                        st.error(f"Ошибка: {e}")
                _bu, _ = _bot_name(ch_for)
                if _bu:
                    sc2.markdown(
                        f"<div style='margin-top:6px'><a href='https://t.me/{_bu}' target='_blank' "
                        f"style='color:#229ED9;font-weight:600;text-decoration:none'>"
                        f"@{_bu} — подписаться на отчёты по {sel_mkt} →</a></div>",
                        unsafe_allow_html=True)
                sc2.download_button("⬇ Скачать отчёт", rep_text.encode("utf-8"),
                                    f"competitors_{sel_mkt}.txt", "text/plain", key="comp_rep_dl")

# ---------- AI-АНАЛИЗ ----------
if nav == "🧠 AI-анализ":
    if not AI_OK:
        st.error("Модуль ai_insights.py не найден")
    elif not ai_insights.API_KEY:
        st.warning("Не задан ANTHROPIC_API_KEY — добавь в Secrets приложения")
    else:
        st.markdown("### AI-анализ")
        st.markdown("<div class='muted'>Цифры считаются на нашей стороне, модель их только интерпретирует — "
                    "она ничего не пересчитывает и не выдумывает.</div>", unsafe_allow_html=True)

        # st.tabs исполняет все три подвкладки на каждом прогоне, включая
        # тяжёлый разбор отзывов. Радио рисует только выбранную.
        _ai_sub = st.radio("Раздел", ["📰 Дайджест", "💬 Причины негатива", "🔇 Оценки без текста"],
                           horizontal=True, key="ai_sub", label_visibility="collapsed")

        # ---------- дайджест ----------
        if _ai_sub == "📰 Дайджест":
            g1, g2, g3 = st.columns([1, 1, 2])
            dg_days = g1.selectbox("Период", [7, 14, 30], index=0, format_func=lambda d: f"{d} дн.",
                                   key="ai_days")
            dg_rollout = g2.date_input("Дата внедрения бота", value=datetime.date(2026, 8, 20), key="ai_rollout")
            g3.markdown("<div class='muted' style='margin-top:28px'>Один запрос к модели. "
                        "Подаются агрегаты: статусы, дельты, входящий рейтинг, разрез по категориям, до/после.</div>",
                        unsafe_allow_html=True)

            c1, c2 = st.columns([1, 1])
            if c1.button("🧠 Собрать дайджест", type="primary", key="ai_digest_btn"):
                with st.spinner("Считаю агрегаты и спрашиваю модель…"):
                    try:
                        text, agg = ai_insights.weekly_digest(days=dg_days, rollout_date=str(dg_rollout))
                        st.session_state["ai_digest_text"] = text
                        st.session_state["ai_digest_agg"] = agg
                    except Exception as e:
                        st.error(f"Ошибка: {e}")
            if c2.button("👁 Показать только агрегаты", key="ai_agg_btn"):
                try:
                    st.session_state["ai_digest_agg"] = ai_insights.collect_aggregates(
                        days=dg_days, rollout_date=str(dg_rollout))
                    st.session_state.pop("ai_digest_text", None)
                except Exception as e:
                    st.error(f"Ошибка: {e}")

            if st.session_state.get("ai_digest_text"):
                st.markdown("---")
                st.markdown(st.session_state["ai_digest_text"])
                s1, s2 = st.columns([1, 3])
                if NOTIFIER_OK and notifier.BOT_TOKEN and s1.button("📤 Отправить в Telegram", key="ai_send_tg"):
                    try:
                        body = st.session_state["ai_digest_text"].replace("<", "&lt;").replace(">", "&gt;")
                        ok_n, total = notifier.broadcast(
                            f"<b>Rating Radar — дайджест за {dg_days} дн.</b>\n\n{body}"
                            f"\n\n<a href=\"{notifier.DASHBOARD_URL}\">Открыть дашборд →</a>")
                        st.success(f"Отправлено {ok_n} из {total}")
                    except Exception as e:
                        st.error(f"Ошибка: {e}")
                s2.download_button("⬇ Скачать текст", st.session_state["ai_digest_text"].encode("utf-8"),
                                   f"digest_{dg_days}d.md", "text/markdown", key="ai_dl")

            if st.session_state.get("ai_digest_agg"):
                with st.expander("Агрегаты, которые ушли в модель", expanded=False):
                    st.json(st.session_state["ai_digest_agg"], expanded=False)

        # ---------- причины негатива ----------
        if _ai_sub == "💬 Причины негатива":
            st.markdown("**Шаг 1. Собрать тексты отзывов 1–2★**")
            st.markdown("<div class='muted'>Отдельный проход по страницам отзывов — это дополнительные запросы "
                        "к скрейперу, поэтому делается точечно, а не по всему портфелю.</div>",
                        unsafe_allow_html=True)
            f1, f2, f3, f4 = st.columns([2, 1, 1, 1])
            pool = filtered_df["raw_asin"].tolist() if not filtered_df.empty else all_asins
            default_pick = filtered_df.nsmallest(5, "Рейтинг")["raw_asin"].tolist() if not filtered_df.empty else []
            _rm = get_asin_markets_map(pool)
            rv_asins = f1.multiselect("ASIN для сбора отзывов", options=pool, default=default_pick,
                                      format_func=lambda a: asin_label(a, _rm, with_title=False),
                                      key="ai_rv_asins")
            rv_market = f2.selectbox("Страна", options=list(MARKET_DOMAINS.keys()), index=1, key="ai_rv_market")
            rv_pages = f3.number_input("Страниц", 1, 5, 2, key="ai_rv_pages")
            f4.markdown("<div style='margin-top:28px'></div>", unsafe_allow_html=True)
            if f4.button("📥 Собрать", disabled=not rv_asins, key="ai_rv_fetch", width="stretch"):
                prog = st.progress(0.0)
                log_box = st.empty()
                lines, total_saved = [], 0
                for i, a in enumerate(rv_asins, 1):
                    def _log(m, _l=lines):
                        _l.append(m)
                        log_box.code("\n".join(_l[-10:]))
                    try:
                        if st.session_state.get("use_api_mode", True):
                            data = fetch_reviews_api(a, market=rv_market, star_filter="critical",
                                                     pages=int(rv_pages), log=_log)
                            if not data["reviews"]:
                                _log(f"  {a}: API пусто, пробую HTML")
                                data = fetch_reviews(a, market=rv_market, star_filter="critical",
                                                     pages=int(rv_pages), log=_log)
                        else:
                            data = fetch_reviews(a, market=rv_market, star_filter="critical",
                                                 pages=int(rv_pages), log=_log)
                        total_saved += save_reviews(data)
                    except Exception as e:
                        _log(f"{a}: ошибка {e}")
                    prog.progress(i / len(rv_asins), text=f"{i}/{len(rv_asins)}")
                st.success(f"Сохранено новых отзывов: {total_saved}")

            st.markdown("---")
            st.markdown("**Шаг 2. Разбор причин**")
            a1, a2, a3 = st.columns([2, 1, 1])
            cats = _uniq_str(calc_df, "Категория")
            an_cat = a1.selectbox("Категория (или все)", options=["Все"] + [c for c in cats if c != "—"],
                                  key="ai_an_cat")
            an_limit = a2.number_input("Сколько отзывов", 10, 200, 60, step=10, key="ai_an_limit")
            a3.markdown("<div style='margin-top:28px'></div>", unsafe_allow_html=True)
            run_an = a3.button("🧠 Разобрать", type="primary", key="ai_an_btn", width="stretch")

            try:
                preview = ai_insights.get_reviews_for_analysis(
                    asins=rv_asins or None,
                    category=None if an_cat == "Все" else an_cat,
                    limit=int(an_limit))
            except Exception as e:
                preview = pd.DataFrame()
                st.error(f"Не читаются отзывы: {e}")
            st.caption(f"В базе под эти условия: {len(preview)} отзывов 1–2★")
            if not preview.empty:
                with st.expander("Показать тексты", expanded=False):
                    st.dataframe(preview[["asin", "stars", "title", "body", "review_date"]],
                                 width="stretch", hide_index=True, height=260)

            if run_an:
                with st.spinner("Читаю отзывы…"):
                    try:
                        ctx = f"Категория: {an_cat}. Бренд: мериносовая одежда, Amazon."
                        st.session_state["ai_causes"] = ai_insights.analyze_negative_reviews(preview, ctx)
                    except Exception as e:
                        st.error(f"Ошибка: {e}")
            if st.session_state.get("ai_causes"):
                st.markdown("---")
                st.markdown(st.session_state["ai_causes"])

        # ---------- rating-only ----------
        if _ai_sub == "🔇 Оценки без текста":
            st.markdown("**Прямая оценка бота: оценки без текста**")
            st.markdown("<div class='muted'>Всего оценок (с витрины) минус отзывы с текстом (со страницы отзывов). "
                        "Разница — оценки без текста, включая те, что оставляет бот возвратов. "
                        "Это точный счёт, в отличие от косвенной аномалии по округлённому рейтингу.</div>",
                        unsafe_allow_html=True)
            try:
                ro = ai_insights.rating_only_estimate()
            except Exception as e:
                ro = pd.DataFrame()
                st.error(f"Ошибка: {e}")
            if ro.empty:
                st.info("Нужны собранные отзывы — сделай «Собрать» на вкладке «Причины негатива». "
                        "Счётчик отзывов с текстом пишется автоматически при сборе.")
            else:
                m1, m2, m3 = st.columns(3)
                m1.metric("Позиций с данными", len(ro))
                m2.metric("Оценок всего", int(ro["review_count"].sum()))
                m3.metric("Без текста", int(ro["rating_only"].sum()),
                          delta=f"{ro['rating_only'].sum() / max(1, ro['review_count'].sum()) * 100:.0f}% от всех",
                          delta_color="off")
                show = ro[["asin", "source", "rating", "review_count", "reviews_with_text",
                           "rating_only", "rating_only_%"]].copy()
                show.columns = ["ASIN", "Страна", "Рейтинг", "Оценок всего", "С текстом",
                                "Без текста", "% без текста"]
                show["ASIN"] = [asin_url(a, m) for a, m in zip(show["ASIN"], show["Страна"])]
                st.dataframe(show, width="stretch", hide_index=True, height=380,
                             column_config={"ASIN": asin_link_config()})
                fig = px.bar(ro.head(20), x="asin", y="rating_only_%", color="rating_only_%",
                             color_continuous_scale=["#1f8a4c", "#c77800", "#d13438"],
                             labels={"asin": "", "rating_only_%": "% оценок без текста"})
                style_fig(fig, 320, showlegend=False, coloraxis_showscale=False)
                st.plotly_chart(fig, width="stretch")

# ---------- ДИНАМИКА ПО ДНЯМ (широкая таблица) ----------
def render_dynamics(filtered_df, hist_df, kind):
    st.markdown(f"### Динамика по дням — {KIND_LABEL[kind]}")
    kind_asins = set(tracked_by_kind.get(kind, []))
    filtered_df = filtered_df[filtered_df["kind"] == kind].copy() if not filtered_df.empty else filtered_df
    hist_df = hist_df[hist_df["asin"].isin(kind_asins)].copy() if not hist_df.empty else hist_df
    st.markdown("<div class='muted'>Каждый ASIN — блок строк (Rating / BSR / Reviews / 1–2★), колонки — даты замеров. "
                "Цвет рейтинга по логике Amazon. Период задаётся фильтром сверху.</div>", unsafe_allow_html=True)

    if not kind_asins:
        st.info(f"Список «{KIND_LABEL[kind]}» пуст — добавь ASIN во вкладке «Сбор и управление»")
    elif hist_df.empty:
        st.info("Нет истории под текущие фильтры")
    else:
        d1, d2, d3 = st.columns([2, 1.5, 1.5])
        params_sel = d1.multiselect("Параметры", ["Rating", "BSR", "Reviews", "Δ отзывов", "1–2★ %"],
                                    default=["Rating", "Reviews", "Δ отзывов"], key=f"dyn_params_{kind}")
        sort_by = d2.selectbox("Сортировка ASIN", ["По последнему рейтингу ↑", "По последнему рейтингу ↓",
                                                   "По падению за период", "По алфавиту"], key=f"dyn_sort_{kind}")
        gran_d = d3.radio("Шаг", ["День", "Неделя"], horizontal=True, key=f"dyn_gran_{kind}")
        fill_gaps = d3.checkbox("Заполнять пропуски", value=True, key=f"dyn_fill_{kind}",
                                help="В дни без сбора показывать последнее известное значение "
                                     "(курсивом и бледнее). В базу ничего не пишется.")


        h = hist_df.copy()
        h["day"] = (h["created_local"].dt.to_period("W").dt.start_time if gran_d == "Неделя"
                    else h["created_local"].dt.floor("D"))
        h["bad"] = h["histogram_json"].apply(lambda x: (lambda d: d.get("1", 0) + d.get("2", 0) if d else np.nan)(parse_hist(x)))
        h["bsr_num"] = pd.to_numeric(h["bsr"].astype(str).str.replace(r"[^\d]", "", regex=True), errors="coerce")
        snap_d = h.sort_values("created_at").groupby(["asin", "day"]).last().reset_index()
        days = sorted(snap_d["day"].unique())
        day_labels = [d.strftime("%d.%m.%Y") for d in days]

        piv_r = snap_d.pivot(index="asin", columns="day", values="rating").reindex(columns=days)
        piv_b = snap_d.pivot(index="asin", columns="day", values="bsr_num").reindex(columns=days)
        piv_c = snap_d.pivot(index="asin", columns="day", values="review_count").reindex(columns=days)
        piv_n = snap_d.pivot(index="asin", columns="day", values="bad").reindex(columns=days)

        # где реально был замер, а где значение будет перенесено
        measured = {"Rating": piv_r.notna(), "BSR": piv_b.notna(),
                    "Reviews": piv_c.notna(), "1–2★ %": piv_n.notna()}
        measured["Δ отзывов"] = piv_c.notna()
        if fill_gaps:
            piv_r = piv_r.ffill(axis=1)
            piv_b = piv_b.ffill(axis=1)
            piv_c = piv_c.ffill(axis=1)
            piv_n = piv_n.ffill(axis=1)

        # порядок ASIN
        last_r = piv_r.ffill(axis=1).iloc[:, -1]
        first_r = piv_r.bfill(axis=1).iloc[:, 0]
        if sort_by == "По последнему рейтингу ↑":
            order = last_r.sort_values().index
        elif sort_by == "По последнему рейтингу ↓":
            order = last_r.sort_values(ascending=False).index
        elif sort_by == "По падению за период":
            order = (last_r - first_r).sort_values().index
        else:
            order = sorted(piv_r.index)

        order = list(order)          # ниже нужны срезы и проверки длины
        # страна по каждому ASIN нужна уже здесь: она идёт в подписи списка
        src_map = filtered_df.set_index("raw_asin")["Источник"].to_dict()

        # поиск и выбор ASIN — фильтруют таблицу
        sq1, sq2 = st.columns([2, 3])
        q_dyn = sq1.text_input("Поиск в таблице", key=f"dyn_q_{kind}", label_visibility="collapsed",
                               placeholder="🔍 поиск: ASIN, категория, parent или название")
        picked = sq2.multiselect("Показать только эти ASIN", options=list(order), default=[],
                                 key=f"dyn_upd_{kind}", label_visibility="collapsed",
                                 format_func=lambda a: asin_label(a, src_map),
                                 placeholder="или выбери конкретные ASIN — таблица покажет только их")
        if picked:
            order = [a for a in order if a in picked]
        if q_dyn.strip():
            ql = q_dyn.strip().lower()

            def _hay(a):
                d = dict_map.get(a, {})
                parts = [a] + [str(d.get(f) or "") for f in ("manual_cat", "category", "parent_asin", "title")]
                return " ".join(parts).lower()

            order = [a for a in order if ql in _hay(a)]
            if len(order) == 0:
                st.warning(f"По запросу «{q_dyn}» ничего не найдено — сбрось поиск")
                order = []

        grp_map = filtered_df.set_index("raw_asin")["_group"].to_dict() if GROUP_DF_COL else {}
        blocks = []
        # прирост оценок за день: сколько новых оценок пришло между замерами
        piv_d = piv_c.diff(axis=1)
        # типичный дневной прирост по каждому ASIN — для сравнения со всплеском
        spike_ref = piv_d.where(piv_d > 0).median(axis=1)

        param_map = {"Rating": piv_r, "BSR": piv_b, "Reviews": piv_c,
                     "Δ отзывов": piv_d, "1–2★ %": piv_n}
        if GROUP_DF_COL:
            order = sorted(order, key=lambda a: (str(grp_map.get(a, "—")), list(order).index(a)))
        cur_group = object()
        for a in order:
            g_val = grp_map.get(a, "—") if GROUP_DF_COL else None
            if GROUP_DF_COL and g_val != cur_group:
                cur_group = g_val
                # строка-заголовок группы: средний рейтинг по дням
                members = [x for x in order if grp_map.get(x, "—") == g_val]
                blocks.append([f"▶ {g_val}", "", "Группа (ср. ★)"] + piv_r.loc[members].mean().round(2).tolist())
            for pname in params_sel:
                row = param_map[pname].loc[a].tolist()
                blocks.append([a, src_map.get(a, ""), pname] + row)
        wide = pd.DataFrame(blocks, columns=["ASIN", "Страна", "Parameter"] + day_labels)

        carried_rows = []
        for _, r in wide.iterrows():
            m = measured.get(r["Parameter"])
            if m is None or r["ASIN"] not in m.index:
                carried_rows.append([True] * len(day_labels))
            else:
                carried_rows.append([bool(x) for x in m.loc[r["ASIN"]].reindex(days).fillna(False).values])
        carried = pd.DataFrame(carried_rows, columns=day_labels)

        # --- стилизация ---
        def style_row(row):
            p = row["Parameter"]
            out = [""] * len(row)
            vals = row[day_labels]
            if p == "Группа (ср. ★)":
                out = ["background-color:#e8e8ed;font-weight:700"] * len(row)
                out[3:] = [rating_color(v) for v in vals]
                return out
            if p == "Rating":
                out[3:] = [rating_color(v) for v in vals]
            elif p == "1–2★ %":
                out[3:] = ["background-color:#ffcdd2" if pd.notnull(v) and v > 15 else
                           ("background-color:#fff9c4" if pd.notnull(v) and v > 8 else "") for v in vals]
            elif p == "Reviews":
                prev = None
                styles = []
                for v in vals:
                    if pd.notnull(v) and prev is not None and pd.notnull(prev) and v > prev:
                        styles.append("color:#1f8a4c;font-weight:600")
                    else:
                        styles.append("")
                    if pd.notnull(v):
                        prev = v
                out[3:] = styles
            elif p == "BSR":
                prev = None
                styles = []
                for v in vals:
                    if pd.notnull(v) and prev is not None and pd.notnull(prev):
                        styles.append("color:#d13438" if v > prev * 1.15 else ("color:#1f8a4c" if v < prev * 0.85 else ""))
                    else:
                        styles.append("")
                    if pd.notnull(v):
                        prev = v
                out[3:] = styles
            return out

        def fmt(v, p):
            if pd.isna(v):
                return ""
            if p in ("Rating", "Группа (ср. ★)"):
                return f"{v:.2f}" if p.startswith("Группа") else f"{v:.1f}"
            if p == "1–2★ %":
                return f"{int(v)}%"
            return f"{int(v)}"

        disp = wide.copy()
        for col in day_labels:
            disp[col] = [fmt(v, p) for v, p in zip(wide[col], wide["Parameter"])]
        # прячем повтор ASIN внутри блока; первая строка блока — кликабельная ссылка на листинг
        first_row = disp["Parameter"] == (params_sel[0] if params_sel else "")
        is_group = disp["Parameter"] == "Группа (ср. ★)"
        disp["ASIN"] = [
            (a if g else (f"https://www.{MARKET_DOMAINS.get(src, 'amazon.com.be')}/dp/{a}" if f else ""))
            for a, src, f, g in zip(wide["ASIN"], wide["Страна"], first_row, is_group)
        ]
        disp["Страна"] = disp["Страна"].where(first_row, "")

        # ---- рендер: HTML-таблица (заливка + кликабельные ASIN + липкие колонки) ----
        def fmt_cell(v, p):
            if pd.isna(v):
                return ""
            if p == "Группа (ср. ★)":
                return f"{v:.2f}"
            if p == "Rating":
                return f"{v:.1f}"
            if p == "1–2★ %":
                return f"{int(v)}%"
            if p == "Δ отзывов":
                return "—" if v == 0 else f"{int(v):+d}"
            return f"{int(v)}"

        def cell_style(p, v, prev, asin=None):
            if p in ("Группа (ср. ★)", "Rating"):
                return rating_color(v)
            if p == "Δ отзывов":
                if pd.isna(v):
                    return ""
                if v < 0:      # число оценок уменьшилось — Amazon снял отзывы
                    return "background:#d1c4e9;color:#311b92;font-weight:700"
                ref = spike_ref.get(asin, np.nan) if asin else np.nan
                if v == 0:
                    return "color:#c7c7cc"
                if pd.notnull(ref) and ref > 0:
                    if v >= ref * 3:
                        return "background:#e8534f;color:#fff;font-weight:700"
                    if v >= ref * 2:
                        return "background:#ffcc80;font-weight:600"
                return "color:#1f8a4c;font-weight:600"
            if p == "1–2★ %" and pd.notnull(v):
                return "background:#ffcdd2" if v > 15 else ("background:#fff9c4" if v > 8 else "")
            if p == "Reviews" and pd.notnull(v) and prev is not None and pd.notnull(prev) and v > prev:
                return "color:#1f8a4c;font-weight:600"
            if p == "BSR" and pd.notnull(v) and prev is not None and pd.notnull(prev):
                return "color:#d13438" if v > prev * 1.15 else ("color:#1f8a4c" if v < prev * 0.85 else "")
            return ""

        first_param = params_sel[0] if params_sel else ""
        th = "".join(f"<th>{c}</th>" for c in ["ASIN", "Страна", "Категория", "Параметр"] + day_labels)
        trs = []
        for _, r in wide.iterrows():
            p = r["Parameter"]
            is_grp = p == "Группа (ср. ★)"
            head = is_grp or p == first_param
            if is_grp:
                a_cell, c_cell = f"<b>{r['ASIN']}</b>", ""
            elif head:
                dom = MARKET_DOMAINS.get(r["Страна"], "amazon.com.be")
                a_cell = (f"<a href='https://www.{dom}/dp/{r['ASIN']}' target='_blank'>{r['ASIN']}</a>")
                c_cell = r["Страна"]
            else:
                a_cell, c_cell = "", ""
            cat_cell = ""
            if head and not is_grp:
                cat_cell = (dict_map.get(r["ASIN"], {}).get("manual_cat") or "")
                if isinstance(cat_cell, float):
                    cat_cell = ""
                cat_cell = str(cat_cell).strip()[:22]
            tds = [f"<td class='c-asin'>{a_cell}</td>", f"<td class='c-cty'>{c_cell}</td>",
                   f"<td class='c-cat'>{cat_cell}</td>",
                   f"<td class='c-par'>{'<b>' + p + '</b>' if is_grp else p}</td>"]
            prev = None
            for i, col in enumerate(day_labels):
                v = r[col]
                st_ = cell_style(p, v, prev, r["ASIN"])
                if not carried.loc[r.name, col]:
                    st_ = (st_ + ";" if st_ else "") + "font-style:italic;opacity:.45"
                tds.append(f"<td style='{st_}'>{fmt_cell(v, p)}</td>")
                if pd.notnull(v):
                    prev = v
            trs.append(f"<tr class='{'grp' if is_grp else ('blk' if head else '')}'>{''.join(tds)}</tr>")

        html = f"""
<style>
.dyn-wrap {{ max-height:760px; overflow:auto; border:1px solid #e5e5ea; border-radius:12px; background:#fff; }}
.dyn {{ border-collapse:separate; border-spacing:0; font-size:13px; min-width:100%; }}
.dyn th {{ position:sticky; top:0; background:#f5f5f7; color:#6e6e73; font-weight:600; text-align:right;
           padding:9px 12px; border-bottom:1px solid #e5e5ea; white-space:nowrap; z-index:2; }}
.dyn th:nth-child(-n+4) {{ text-align:left; }}
.dyn td {{ padding:7px 12px; border-bottom:1px solid #f0f0f2; text-align:right; white-space:nowrap; }}
.dyn td:nth-child(-n+4) {{ text-align:left; }}
.dyn td.c-asin {{ position:sticky; left:0; background:#fff; z-index:1; min-width:130px;
                  font-family:ui-monospace,Menlo,monospace; font-weight:600; }}
.dyn td.c-cty {{ position:sticky; left:130px; background:#fff; z-index:1; min-width:64px; }}
.dyn td.c-cat {{ position:sticky; left:194px; background:#fff; z-index:1; min-width:130px;
                 color:#6e6e73; font-size:12px; }}
.dyn th:nth-child(1) {{ position:sticky; left:0; z-index:3; }}
.dyn th:nth-child(2) {{ position:sticky; left:130px; z-index:3; }}
.dyn th:nth-child(3) {{ position:sticky; left:194px; z-index:3; }}
.dyn td.c-asin a {{ color:#0071e3; text-decoration:none; }}
.dyn td.c-asin a:hover {{ text-decoration:underline; }}
.dyn tr.blk td {{ border-top:1px solid #d9d9de; }}
.dyn tr.grp td {{ background:#e8e8ed; border-top:2px solid #c7c7cc; }}
.dyn tr.grp td.c-cat {{ background:#e8e8ed; }}
.dyn tr.grp td.c-asin, .dyn tr.grp td.c-cty {{ background:#e8e8ed; }}
</style>
<div class='dyn-wrap'><table class='dyn'><thead><tr>{th}</tr></thead><tbody>{''.join(trs)}</tbody></table></div>
"""

        # что происходило с позицией и как быстро она отыгрывает падения
        with st.expander("🕒 История изменений и скорость реакции", expanded=False):
            if len(order) == 0:
                st.caption("Нет позиций для разбора")
            else:
                h_asin = st.selectbox("ASIN", options=list(order), key=f"hist_asin_{kind}",
                                      format_func=lambda a: asin_label(a, src_map))
                h = (hist_df[hist_df["asin"] == h_asin].sort_values("created_at").copy()
                     if not hist_df.empty else pd.DataFrame())
                if h.empty:
                    st.info("По этой позиции замеров пока нет")
                else:
                    for _c in ("rating", "review_count", "bsr_num"):
                        if _c in h.columns:
                            h[_c] = pd.to_numeric(h[_c], errors="coerce")
                        else:
                            h[_c] = pd.NA

                    ev, prev = [], None
                    for _, r in h.iterrows():
                        if prev is None:
                            ev.append({"ts": r["created_at"], "what": "первый замер",
                                       "rating": r["rating"], "d_rating": None,
                                       "reviews": r["review_count"], "d_rev": None,
                                       "bsr": r["bsr_num"]})
                            prev = r
                            continue
                        dr = ((r["rating"] - prev["rating"])
                              if pd.notnull(r["rating"]) and pd.notnull(prev["rating"]) else 0)
                        dv = ((r["review_count"] - prev["review_count"])
                              if pd.notnull(r["review_count"]) and pd.notnull(prev["review_count"]) else 0)
                        if abs(dr) >= 0.05 or abs(dv) >= 1:
                            parts = []
                            if abs(dr) >= 0.05:
                                parts.append(f"рейтинг {dr:+.2f}")
                            if abs(dv) >= 1:
                                parts.append(f"оценок {int(dv):+d}")
                            ev.append({"ts": r["created_at"], "what": " · ".join(parts),
                                       "rating": r["rating"], "d_rating": dr,
                                       "reviews": r["review_count"], "d_rev": dv,
                                       "bsr": r["bsr_num"]})
                        prev = r

                    if len(ev) <= 1:
                        st.info("Изменений за период не было — позиция стоит ровно")
                    else:
                        ev_df = pd.DataFrame(ev)
                        ev_df["ts"] = pd.to_datetime(ev_df["ts"]).dt.tz_convert(ZoneInfo(selected_tz))
                        ev_df["Пауза"] = ev_df["ts"].diff().apply(
                            lambda d: "—" if pd.isna(d) else
                            (f"{d.days} дн." if d.days >= 1 else f"{int(d.total_seconds() // 3600)} ч"))

                        # скорость реакции: сколько прошло от падения до возврата на прежний уровень
                        rec = []
                        for _, d in ev_df[ev_df["d_rating"].fillna(0) <= -0.05].iterrows():
                            before = d["rating"] - d["d_rating"]
                            after = ev_df[(ev_df["ts"] > d["ts"]) & (ev_df["rating"] >= before - 0.001)]
                            if not after.empty:
                                rec.append(f"{d['ts']:%d.%m} падение на {abs(d['d_rating']):.2f} — "
                                           f"отыграно за {(after.iloc[0]['ts'] - d['ts']).days} дн.")
                            else:
                                # имя days занято списком дат таблицы выше — не затираем
                                held = (pd.Timestamp.now(tz=ZoneInfo(selected_tz)) - d["ts"]).days
                                rec.append(f"{d['ts']:%d.%m} падение на {abs(d['d_rating']):.2f} — "
                                           f"не отыграно, {held} дн.")

                        m1, m2, m3 = st.columns(3)
                        m1.metric("Событий", len(ev_df) - 1)
                        gaps = ev_df["ts"].diff().dropna()
                        m2.metric("Между изменениями", f"{gaps.mean().days} дн." if len(gaps) else "—")
                        m3.metric("Оценок за период", f"{int(ev_df['d_rev'].fillna(0).sum()):+d}")

                        if rec:
                            st.markdown("**Скорость восстановления после падений**")
                            for ln in rec[:8]:
                                st.markdown(f"- {ln}")

                        show = ev_df[["ts", "what", "rating", "reviews", "bsr", "Пауза"]].iloc[::-1]
                        show.columns = ["Когда", "Что изменилось", "Рейтинг", "Оценок", "BSR", "Пауза"]
                        show["Когда"] = show["Когда"].dt.strftime("%d.%m %H:%M")
                        st.dataframe(show, width="stretch", hide_index=True,
                                     height=min(400, 40 + 35 * len(show)))

        with st.expander(f"✏️ Категории — заполнить вручную ({len(order)} ASIN)", expanded=False):
            st.markdown("<div class='muted'>Впиши категорию напротив ASIN и нажми «Сохранить». "
                        "Значения попадут в справочник и станут доступны в фильтре «Категория» "
                        "и в группировке.</div>", unsafe_allow_html=True)
            def _dv(a, field):
                """Значение из справочника строкой: NaN и None → пустая строка."""
                v = dict_map.get(a, {}).get(field)
                if v is None or (isinstance(v, float) and pd.isna(v)):
                    return ""
                return str(v).strip()

            cat_tbl = pd.DataFrame({
                "ASIN": list(order),
                "Страна": [str(src_map.get(a, "") or "") for a in order],
                "Категория": [_dv(a, "manual_cat") for a in order],
                "Parent": [_dv(a, "parent_asin") for a in order],
                "С Amazon": [_dv(a, "category")[:40] for a in order],
                "Название": [_dv(a, "title")[:80] for a in order],
            })
            known_cats = sorted({str(c) for c in cat_tbl["Категория"].tolist() if str(c).strip()}
                                )
            if known_cats:
                st.caption("Уже используются: " + " · ".join(f"`{c}`" for c in known_cats[:20]))

            sc1, sc2, sc3 = st.columns([2, 1.6, 1.2])
            q = sc1.text_input("Поиск", key=f"cat_q_{kind}", placeholder="ASIN, часть названия или категории",
                               label_visibility="collapsed")
            only_empty = sc2.checkbox("Только без категории", key=f"cat_empty_{kind}")
            bulk = sc3.text_input("Проставить всем найденным", key=f"cat_bulk_{kind}",
                                  placeholder="категория для всех", label_visibility="collapsed")

            mask = pd.Series(True, index=cat_tbl.index)
            if q.strip():
                ql = q.strip().lower()
                mask &= (cat_tbl["ASIN"].str.lower().str.contains(ql)
                         | cat_tbl["Категория"].str.lower().str.contains(ql)
                         | cat_tbl["Название"].str.lower().str.contains(ql)
                         | cat_tbl["Parent"].str.lower().str.contains(ql))
            if only_empty:
                mask &= cat_tbl["Категория"].str.strip() == ""
            shown = cat_tbl[mask].reset_index(drop=True)
            st.caption(f"Показано {len(shown)} из {len(cat_tbl)}")

            if bulk.strip() and st.button(f"⇩ Поставить «{bulk.strip()}» всем показанным ({len(shown)})",
                                          key=f"cat_bulk_btn_{kind}", disabled=shown.empty):
                try:
                    n = save_categories({a: bulk.strip() for a in shown["ASIN"]})
                    st.success(f"Проставлено: {n}")
                    st.rerun()
                except Exception as e:
                    st.error(f"Ошибка: {e}")

            cat_tbl = shown
            edited_cat = st.data_editor(
                cat_tbl, width="stretch", hide_index=True,
                height=min(500, 40 + 35 * len(cat_tbl)), key=f"cat_editor_{kind}",
                column_config={
                    "ASIN": st.column_config.TextColumn("ASIN", width="medium", disabled=True),
                    "Страна": st.column_config.TextColumn("Стр.", width="small", disabled=True),
                    "Категория": st.column_config.TextColumn(
                        "Категория", width="medium",
                        help="Пиши что угодно: Men LS, Men Pants, Socks… Пустая ячейка ничего не изменит"),
                    "Parent": st.column_config.TextColumn("Parent", width="small", disabled=True),
                    "С Amazon": st.column_config.TextColumn(
                        "С Amazon", width="medium", disabled=True,
                        help="Категория из API — только для справки, в фильтры не идёт"),
                    "Название": st.column_config.TextColumn("Название", width="large", disabled=True),
                })
            cc1, cc2 = st.columns([1, 3])
            if cc1.button("💾 Сохранить категории", type="primary", key=f"cat_save_{kind}"):
                changed = {r["ASIN"]: str(r["Категория"] or "").strip()
                           for _, r in edited_cat.iterrows()
                           if str(r["Категория"] or "").strip() != _dv(r["ASIN"], "manual_cat")}
                if not changed:
                    st.info("Изменений нет")
                else:
                    try:
                        n = save_categories(changed)
                        st.success(f"Сохранено категорий: {n}")
                        st.rerun()
                    except Exception as e:
                        st.error(f"Ошибка сохранения: {e}")
            cc2.markdown("<div class='muted' style='margin-top:8px'>Можно вписывать любые названия. "
                         "Сохранённые категории сразу появятся в фильтре «Категория» и в группировке.</div>",
                         unsafe_allow_html=True)

        st.caption(f"{len(order)} ASIN × {len(days)} {'недель' if gran_d == 'Неделя' else 'дней'} · {len(wide)} строк"
                   + (f" · фильтр: «{q_dyn}»" if q_dyn.strip() else ""))

        u1, u2, u3 = st.columns([3, 1, 1])
        u1.markdown("<div class='muted' style='margin-top:8px'>Выбор ASIN и поиск — над таблицей. "
                    "Кнопки пересобирают то, что сейчас показано.</div>", unsafe_allow_html=True)
        if u2.button(f"↻ Обновить выбранные ({len(picked)})", disabled=not picked, type="primary",
                     key=f"dyn_upd_btn_{kind}", width="stretch"):
            run_collection(picked, "Обновление")
        if u3.button(f"↻ Все в таблице ({len(order)})", key=f"dyn_upd_all_{kind}", width="stretch",
                     help="Пересобрать все ASIN, попавшие в таблицу после фильтров"):
            run_collection(list(order), "Обновление")

        st.markdown(html, unsafe_allow_html=True)
        st.markdown("<div class='muted' style='margin-top:6px'>"
                    "🟢 ≥4.5 · 🟡 4.3–4.4 · 🔴 ≤4.2 · зелёные Reviews — прибавились · "
                    "красный BSR — просел более чем на 15%<br>"
                    "<b>Δ отзывов</b> — сколько оценок пришло за день: "
                    "<span style='background:#ffcc80;padding:0 6px;border-radius:3px'>жёлтый</span> — вдвое "
                    "больше обычного, <span style='background:#e8534f;color:#fff;padding:0 6px;"
                    "border-radius:3px'>красный</span> — втрое и выше, "
                    "<span style='background:#d1c4e9;padding:0 6px;border-radius:3px'>сиреневый</span> — "
                    "оценок стало меньше (Amazon снял). Сравнение с обычным дневным приростом этого же ASIN"
                    + (" · <i>курсивом и бледнее</i> — сбора в этот день не было, "
                       "показано последнее известное значение" if fill_gaps else "")
                    + "</div>", unsafe_allow_html=True)

        # Styler — только для выгрузки в Excel
        disp = wide.copy()
        for col in day_labels:
            disp[col] = [fmt_cell(v, p) for v, p in zip(wide[col], wide["Parameter"])]

        def style_rows(row):
            p = wide.loc[row.name, "Parameter"]
            vals = wide.loc[row.name, day_labels]
            a_ = wide.loc[row.name, "ASIN"]
            out = [""] * len(row)
            prev = None
            styles = []
            for v in vals:
                styles.append(cell_style(p, v, prev, a_))
                if pd.notnull(v):
                    prev = v
            out[3:] = styles
            return out

        styled = disp.style.apply(style_rows, axis=1)

        e1, e2 = st.columns([1, 5])
        e1.download_button("⬇ CSV", wide.to_csv(index=False).encode("utf-8-sig"), f"rating_dynamics_{kind}.csv", "text/csv",
                           width="stretch", key=f"dyn_csv_{kind}")
        try:
            import io
            buf = io.BytesIO()
            with pd.ExcelWriter(buf, engine="openpyxl") as xw:
                styled.to_excel(xw, sheet_name="Dynamics", index=False)
            e2.download_button("⬇ Excel с цветами", buf.getvalue(), f"rating_dynamics_{kind}.xlsx",
                               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"dyn_xlsx_{kind}")
        except Exception:
            pass


if nav == "📅 Динамика по дням (Чайлд)":
    render_dynamics(filtered_df, hist_df, "child")

if nav == "📅 Динамика по дням (Парент)":
    render_dynamics(filtered_df, hist_df, "parent")

# ---------- АНАЛИТИКА ----------
if nav == "📊 Аналитика":
    if filtered_df.empty:
        st.info("Нет данных")
    else:
        # --- ряд 1: распределение + динамика портфеля ---
        c1, c2 = st.columns([1, 2])
        with c1:
            st.markdown("**Распределение по статусу**")
            dist = filtered_df["Статус"].value_counts().reset_index()
            dist.columns = ["Статус", "Количество"]
            fig = px.pie(dist, values="Количество", names="Статус", hole=0.55, color="Статус",
                         color_discrete_map=STATUS_COLOR)
            fig.update_traces(textinfo="value+percent", textfont_size=12)
            style_fig(fig, 300, showlegend=True, legend=dict(orientation="h", y=-0.12))
            st.plotly_chart(fig, width="stretch")

        with c2:
            st.markdown("**Динамика портфеля** — средний рейтинг и доля позиций в риске")
            if hist_df.empty:
                st.caption("Нет истории за выбранный период")
            else:
                daily = hist_df.copy()
                daily["day"] = daily["created_local"].dt.floor("D")
                daily = daily.sort_values("created_at").groupby(["day", "asin"]).last().reset_index()
                agg = daily.groupby("day").agg(
                    avg=("rating", "mean"),
                    risk=("rating", lambda s: (s <= 4.2).mean() * 100),
                    n=("asin", "count"),
                ).reset_index()
                fig = go.Figure()
                fig.add_trace(go.Scatter(x=agg["day"], y=agg["avg"], name="Средний рейтинг", mode="lines+markers",
                                         line=dict(color=PALETTE["accent"], width=3)))
                fig.add_trace(go.Bar(x=agg["day"], y=agg["risk"], name="% в риске", yaxis="y2",
                                     marker_color=PALETTE["risk"], opacity=0.35))
                style_fig(fig, 300, legend=dict(orientation="h", y=-0.2),
                          yaxis=dict(title="Рейтинг", range=[3.5, 5.05]),
                          yaxis2=dict(title="% риск", overlaying="y", side="right", range=[0, 100], showgrid=False))
                st.plotly_chart(fig, width="stretch")

        if GROUP_DF_COL and filtered_df["_group"].nunique() > 1:
            st.markdown(f"**Разрез по: {group_field}** — средний рейтинг и доля позиций в риске")
            gb = filtered_df.groupby("_group").agg(
                avg=("Рейтинг", "mean"), n=("raw_asin", "count"),
                risk=("Статус", lambda x: x.str.endswith("Риск").mean() * 100),
                neg=("bad_pct", "mean")).reset_index().sort_values("avg")
            fig = go.Figure()
            fig.add_trace(go.Bar(x=gb["_group"], y=gb["avg"], name="Средний ★", text=gb["avg"].round(2),
                                 textposition="outside",
                                 marker_color=[PALETTE["risk"] if v <= 4.24 else (PALETTE["warn"] if v < 4.45 else PALETTE["ok"])
                                               for v in gb["avg"].fillna(0)]))
            fig.add_trace(go.Scatter(x=gb["_group"], y=gb["risk"], name="% в риске", yaxis="y2", mode="lines+markers",
                                     line=dict(color=PALETTE["ink"], width=2, dash="dot")))
            fig.add_hline(y=4.2, line_dash="dot", line_color=PALETTE["risk"])
            style_fig(fig, 340, legend=dict(orientation="h", y=-0.3), yaxis=dict(range=[3.0, 5.15]),
                      yaxis2=dict(title="% риск", overlaying="y", side="right", range=[0, 100], showgrid=False))
            st.plotly_chart(fig, width="stretch")

        # --- ряд 2: scatter + топ негатива ---
        c3, c4 = st.columns([3, 2])
        with c3:
            st.markdown("**Рейтинг × отзывы** — размер точки = доля 1–2★")
            sc = filtered_df.dropna(subset=["Рейтинг", "Отзывы"]).copy()
            if sc.empty:
                st.caption("Нет данных")
            else:
                sc["size"] = sc["bad_pct"].clip(lower=2) + 4
                fig = px.scatter(sc, x="Отзывы", y="Рейтинг", color="Статус", size="size", size_max=26,
                                 hover_name="raw_asin", hover_data={"size": False, "1–2★ %": True, "Источник": True},
                                 color_discrete_map=STATUS_COLOR, log_x=True)
                fig.add_hline(y=4.2, line_dash="dot", line_color=PALETTE["risk"], annotation_text="4.2 риск")
                fig.add_hline(y=4.5, line_dash="dot", line_color=PALETTE["ok"], annotation_text="4.5")
                style_fig(fig, 340, legend=dict(orientation="h", y=-0.2),
                          yaxis=dict(range=[min(3.0, sc["Рейтинг"].min() - 0.1), 5.05]))
                st.plotly_chart(fig, width="stretch")

        with c4:
            st.markdown("**Топ-15 по доле негатива (1–2★)**")
            top = filtered_df[filtered_df["bad_pct"] > 0].nlargest(15, "bad_pct").sort_values("bad_pct")
            if top.empty:
                st.caption("Нет гистограмм")
            else:
                fig = px.bar(top, x="bad_pct", y="raw_asin", orientation="h", color="Статус",
                             color_discrete_map=STATUS_COLOR, text="bad_pct",
                             labels={"bad_pct": "% 1–2★", "raw_asin": ""})
                fig.update_traces(texttemplate="%{text}%", textposition="outside")
                style_fig(fig, 340, showlegend=False, xaxis=dict(range=[0, max(top["bad_pct"].max() * 1.2, 10)]))
                st.plotly_chart(fig, width="stretch")

        # --- ряд 3: по источникам + запас ---
        c5, c6 = st.columns(2)
        with c5:
            st.markdown("**Рейтинги по источнику**")
            bx = filtered_df.dropna(subset=["Рейтинг"])
            if bx.empty:
                st.caption("Нет данных")
            else:
                fig = px.box(bx, x="Источник", y="Рейтинг", points="all", color="Источник",
                             hover_name="raw_asin", color_discrete_sequence=px.colors.qualitative.Set2)
                style_fig(fig, 320, showlegend=False, yaxis=dict(range=[min(3.0, bx["Рейтинг"].min() - 0.1), 5.05]))
                st.plotly_chart(fig, width="stretch")

        with c6:
            st.markdown("**Самый тонкий запас до 4.0** — сколько единичных отзывов выдержит")
            mg = filtered_df.dropna(subset=["margin"]).nsmallest(15, "margin").sort_values("margin", ascending=False)
            if mg.empty:
                st.caption("Нет данных")
            else:
                fig = px.bar(mg, x="margin", y="raw_asin", orientation="h", color="Статус",
                             color_discrete_map=STATUS_COLOR, text="margin", labels={"margin": "ед.", "raw_asin": ""})
                fig.update_traces(textposition="outside")
                style_fig(fig, 320, showlegend=False)
                st.plotly_chart(fig, width="stretch")

        # --- ряд 4: тепловая карта изменений + прирост отзывов ---
        st.markdown("---")
        c7, c8 = st.columns([3, 2])
        with c7:
            st.markdown("**Тепловая карта изменения рейтинга** (Δ к предыдущему замеру)")
            if hist_df.empty:
                st.caption("Нет истории")
            else:
                hm = hist_df.copy()
                hm["day"] = hm["created_local"].dt.strftime("%d.%m")
                hm = hm.sort_values("created_at").groupby(["asin", "day"]).last().reset_index()
                hm = hm.sort_values("created_at")
                hm["delta"] = hm.groupby("asin")["rating"].diff()
                piv = hm.pivot_table(index="asin", columns="day", values="delta", aggfunc="last")
                order = hm.drop_duplicates("day").sort_values("created_at")["day"].tolist()
                piv = piv.reindex(columns=order)
                piv = piv.loc[piv.abs().sum(axis=1).sort_values(ascending=False).index[:40]]
                if piv.dropna(how="all").empty:
                    st.caption("Изменений пока нет (нужно ≥2 замера на ASIN)")
                else:
                    fig = go.Figure(go.Heatmap(
                        z=piv.values, x=piv.columns, y=piv.index, colorscale="RdYlGn", zmid=0,
                        zmin=-0.3, zmax=0.3, colorbar=dict(title="Δ★", thickness=12),
                        hovertemplate="%{y}<br>%{x}: %{z:+.2f}<extra></extra>"))
                    style_fig(fig, max(300, 18 * len(piv) + 60))
                    fig.update_yaxes(showgrid=False, autorange="reversed")
                    st.plotly_chart(fig, width="stretch")

        with c8:
            st.markdown("**Прирост отзывов за период**")
            if hist_df.empty:
                st.caption("Нет истории")
            else:
                g = hist_df.sort_values("created_at").groupby("asin")["review_count"].agg(["first", "last"])
                g["growth"] = (g["last"] - g["first"]).fillna(0)
                g = g[g["growth"] > 0].nlargest(15, "growth").sort_values("growth").reset_index()
                if g.empty:
                    st.caption("Нет прироста")
                else:
                    g = g.merge(filtered_df[["raw_asin", "Статус"]], left_on="asin", right_on="raw_asin", how="left")
                    fig = px.bar(g, x="growth", y="asin", orientation="h", color="Статус",
                                 color_discrete_map=STATUS_COLOR, text="growth", labels={"growth": "новых отз.", "asin": ""})
                    fig.update_traces(textposition="outside")
                    style_fig(fig, 340, showlegend=False)
                    st.plotly_chart(fig, width="stretch")

        # --- ряд 5: все линии ---
        st.markdown("**Динамика рейтинга по ASIN**")
        if hist_df.empty:
            st.caption("Нет истории")
        else:
            fig = px.line(hist_df, x="created_local", y="rating", color="asin", markers=True,
                          labels={"created_local": "Дата", "rating": "Рейтинг", "asin": "ASIN"})
            fig.update_traces(line=dict(width=1.5), marker=dict(size=5), opacity=0.85)
            fig.add_hrect(y0=1.0, y1=4.2, fillcolor=PALETTE["risk"], opacity=0.05, line_width=0)
            fig.add_hrect(y0=4.2, y1=4.5, fillcolor=PALETTE["warn"], opacity=0.05, line_width=0)
            style_fig(fig, 380, yaxis=dict(range=[min(3.0, hist_df["rating"].min() - 0.1), 5.05]),
                      legend=dict(orientation="h", y=-0.2), showlegend=len(f_asins) <= 25)
            st.plotly_chart(fig, width="stretch")


# ---------- ДЕТЕКТОР БОТА ВОЗВРАТОВ ----------
if nav == "🤖 Бот возвратов":
    st.markdown("### Детектор ИИ-бота возвратов Amazon")
    st.markdown(
        "<div class='muted'>Маркер: рейтинг падает, а число оценок почти не растёт — значит новые оценки "
        "пришли пустыми 1–2★ (rating-only, без текста). Считаем по каждому замеру: сколько оценок добавилось "
        "и какой у них средний балл (входящий рейтинг), плюс оценку прироста негатива через гистограмму 1–2★.</div>",
        unsafe_allow_html=True)

    bc1, bc2, bc3, bc4 = st.columns([1.4, 1, 1, 1.2])
    rollout = bc1.date_input("Дата внедрения бота", value=datetime.date(2026, 8, 20))
    gran = bc2.radio("Гранулярность", ["День", "Неделя"], horizontal=True)
    drop_thr = bc3.number_input("Порог падения ★", value=0.1, step=0.05, min_value=0.05, format="%.2f")
    growth_thr = bc4.number_input("Макс. прирост оценок, %", value=0.5, step=0.1, min_value=0.0,
                                  help="Аномалия = рейтинг упал ≥ порога, а оценок прибавилось меньше этого % от базы")

    src_df = full_df[full_df["asin"].isin(f_asins)].copy() if not full_df.empty else pd.DataFrame()
    if src_df.empty:
        st.info("Нет данных под текущие фильтры")
    else:
        src_df["created_local"] = src_df["created_at"].dt.tz_convert(ZoneInfo(selected_tz))
        src_df["bucket"] = (src_df["created_local"].dt.to_period("W").dt.start_time
                            if gran == "Неделя" else src_df["created_local"].dt.floor("D"))
        src_df["bad_pct"] = src_df["histogram_json"].apply(lambda h: (lambda d: d.get("1", 0) + d.get("2", 0) if d else np.nan)(parse_hist(h)))
        # последний замер в бакете на ASIN
        snap = src_df.sort_values("created_at").groupby(["asin", "bucket"]).last().reset_index()
        snap = snap.sort_values(["asin", "bucket"]).dropna(subset=["rating", "review_count"])
        g = snap.groupby("asin")
        snap["prev_rating"] = g["rating"].shift()
        snap["prev_count"] = g["review_count"].shift()
        snap["prev_bad"] = g["bad_pct"].shift()
        snap = snap.dropna(subset=["prev_rating"])
        snap["new_ratings"] = (snap["review_count"] - snap["prev_count"]).clip(lower=0)
        snap["d_rating"] = snap["rating"] - snap["prev_rating"]
        snap["growth_pct"] = snap["new_ratings"] / snap["prev_count"].replace(0, np.nan) * 100
        # входящий рейтинг новых оценок (рейтинг на витрине округлён до 0.1 → даём диапазон)
        def incoming(r, c, pr, pc, n, shift):
            if n <= 0:
                return np.nan
            return ((r + shift) * c - (pr - shift) * pc) / n
        snap["in_rating"] = [np.clip(incoming(r, c, pr, pc, n, 0.0), 1, 5)
                             for r, c, pr, pc, n in zip(snap["rating"], snap["review_count"], snap["prev_rating"],
                                                        snap["prev_count"], snap["new_ratings"])]
        snap["in_rating_lo"] = [np.clip(incoming(r, c, pr, pc, n, -0.05), 1, 5)
                                for r, c, pr, pc, n in zip(snap["rating"], snap["review_count"], snap["prev_rating"],
                                                           snap["prev_count"], snap["new_ratings"])]
        # оценка негатива через гистограмму
        snap["neg_est"] = (snap["bad_pct"] / 100 * snap["review_count"]).round()
        snap["prev_neg_est"] = (snap["prev_bad"] / 100 * snap["prev_count"]).round()
        snap["new_neg"] = (snap["neg_est"] - snap["prev_neg_est"]).clip(lower=0)
        snap["anomaly"] = (snap["d_rating"] <= -drop_thr) & (snap["growth_pct"].fillna(0) <= growth_thr)
        snap["after"] = snap["bucket"].dt.date >= rollout

        # --- KPI до / после ---
        def period_stats(d):
            n = d["new_ratings"].sum()
            neg = d["new_neg"].sum()
            drops = int((d["d_rating"] < 0).sum())
            anom = int(d["anomaly"].sum())
            w_in = (d["in_rating"] * d["new_ratings"]).sum() / n if n > 0 else np.nan
            return n, neg, drops, anom, w_in

        before, after = snap[~snap["after"]], snap[snap["after"]]
        nb, negb, dropb, anb, inb = period_stats(before)
        na, nega, dropa, ana, ina = period_stats(after)
        share_b = negb / nb * 100 if nb else np.nan
        share_a = nega / na * 100 if na else np.nan

        st.markdown(f"**До {rollout:%d.%m} vs после** (по текущему фильтру, {len(snap['asin'].unique())} ASIN)")
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Новых оценок (после)", f"{int(na)}", delta=f"до: {int(nb)}", delta_color="off")
        m2.metric("Из них негатив (оценка)", f"{int(nega)}", delta=f"до: {int(negb)}", delta_color="off")
        m3.metric("Доля негатива во входящих", f"{share_a:.0f}%" if pd.notnull(share_a) else "—",
                  delta=f"{share_a - share_b:+.0f} п.п. к периоду до" if pd.notnull(share_a) and pd.notnull(share_b) else None,
                  delta_color="inverse")
        m4.metric("Входящий рейтинг (после)", f"{ina:.2f}" if pd.notnull(ina) else "—",
                  delta=f"{ina - inb:+.2f} к периоду до" if pd.notnull(ina) and pd.notnull(inb) else None)
        m5.metric("Аномалий (падение без роста)", f"{ana}", delta=f"до: {anb} · падений всего {dropa}", delta_color="off")

        # --- график 1: прирост оценок vs прирост негатива по периодам ---
        agg = snap.groupby("bucket").agg(new_ratings=("new_ratings", "sum"), new_neg=("new_neg", "sum"),
                                         anomalies=("anomaly", "sum"),
                                         drops=("d_rating", lambda x: int((x < 0).sum()))).reset_index()
        agg["neg_share"] = agg["new_neg"] / agg["new_ratings"].replace(0, np.nan) * 100
        snap["_w"] = snap["in_rating"].fillna(0) * snap["new_ratings"]
        w_sum = snap.groupby("bucket")["_w"].sum()
        agg["in_rating"] = (w_sum.reindex(agg["bucket"]).values
                            / agg["new_ratings"].replace(0, np.nan).values)

        rl = pd.Timestamp(rollout)
        gc1, gc2 = st.columns(2)
        with gc1:
            st.markdown(f"**Прирост оценок и негатива по {'неделям' if gran == 'Неделя' else 'дням'}**")
            fig = go.Figure()
            fig.add_trace(go.Bar(x=agg["bucket"], y=agg["new_ratings"], name="Новых оценок", marker_color="#c7c7cc"))
            fig.add_trace(go.Bar(x=agg["bucket"], y=agg["new_neg"], name="Из них 1–2★ (оценка)", marker_color=PALETTE["risk"]))
            fig.add_trace(go.Scatter(x=agg["bucket"], y=agg["neg_share"], name="Доля негатива, %", yaxis="y2",
                                     mode="lines+markers", line=dict(color=PALETTE["warn"], width=2)))
            fig.add_vline(x=rl, line_dash="dash", line_color=PALETTE["ink"], annotation_text="бот", annotation_position="top")
            style_fig(fig, 340, barmode="overlay", legend=dict(orientation="h", y=-0.25),
                      yaxis2=dict(title="%", overlaying="y", side="right", range=[0, 100], showgrid=False))
            st.plotly_chart(fig, width="stretch")
        with gc2:
            st.markdown("**Входящий рейтинг новых оценок и число аномалий**")
            fig = go.Figure()
            fig.add_trace(go.Scatter(x=agg["bucket"], y=agg["in_rating"], name="Входящий рейтинг", mode="lines+markers",
                                     line=dict(color=PALETTE["accent"], width=3)))
            fig.add_trace(go.Bar(x=agg["bucket"], y=agg["anomalies"], name="Аномалии (шт.)", yaxis="y2",
                                 marker_color=PALETTE["risk"], opacity=0.45))
            fig.add_trace(go.Bar(x=agg["bucket"], y=agg["drops"], name="Падений ★ (шт.)", yaxis="y2",
                                 marker_color=PALETTE["warn"], opacity=0.3))
            fig.add_vline(x=rl, line_dash="dash", line_color=PALETTE["ink"], annotation_text="бот", annotation_position="top")
            style_fig(fig, 340, barmode="overlay", legend=dict(orientation="h", y=-0.25),
                      yaxis=dict(title="★", range=[1, 5.05]),
                      yaxis2=dict(title="шт.", overlaying="y", side="right", showgrid=False, rangemode="tozero"))
            st.plotly_chart(fig, width="stretch")

        # --- график 2: scatter падение vs прирост ---
        st.markdown("**Карта аномалий** — каждая точка = замер ASIN; красная зона = падение рейтинга при почти нулевом приросте оценок")
        sc = snap.dropna(subset=["growth_pct"]).copy()
        sc["период"] = np.where(sc["after"], "после бота", "до бота")
        fig = px.scatter(sc, x="growth_pct", y="d_rating", color="период", symbol="anomaly",
                         hover_name="asin", hover_data={"bucket": True, "new_ratings": True, "in_rating": ":.2f", "anomaly": False},
                         color_discrete_map={"до бота": "#8e8e93", "после бота": PALETTE["accent"]},
                         symbol_map={True: "x", False: "circle"},
                         labels={"growth_pct": "Прирост оценок, % от базы", "d_rating": "Δ рейтинга"})
        fig.add_shape(type="rect", x0=0, x1=growth_thr, y0=-1, y1=-drop_thr, fillcolor=PALETTE["risk"], opacity=0.08, line_width=0)
        fig.add_hline(y=0, line_color="#c7c7cc")
        style_fig(fig, 340, legend=dict(orientation="h", y=-0.25),
                  yaxis=dict(range=[min(-0.3, sc["d_rating"].min() - 0.05), max(0.3, sc["d_rating"].max() + 0.05)]))
        st.plotly_chart(fig, width="stretch")

        # --- таблица аномалий ---
        st.markdown("**Замеры с аномалией**")
        an = snap[snap["anomaly"]].sort_values("bucket", ascending=False)
        if an.empty:
            st.caption("Аномалий под текущие пороги нет")
        else:
            show = an[["asin", "source", "bucket", "prev_rating", "rating", "d_rating", "prev_count", "review_count",
                       "new_ratings", "in_rating", "new_neg", "after"]].copy()
            show["bucket"] = show["bucket"].dt.strftime("%d.%m.%Y")
            show["after"] = show["after"].map({True: "после", False: "до"})
            show.columns = ["ASIN", "Страна", "Период", "Было ★", "Стало ★", "Δ★", "Было оценок", "Стало оценок",
                            "Новых", "Входящий ★", "Новых 1–2★", "Бот"]
            show_view = show.copy()
            show_view["ASIN"] = [asin_url(a, m) for a, m in zip(show_view["ASIN"], show_view["Страна"])]
            st.dataframe(show_view.style.format({"Было ★": "{:.1f}", "Стало ★": "{:.1f}", "Δ★": "{:+.2f}",
                                            "Входящий ★": "{:.2f}", "Было оценок": "{:.0f}", "Стало оценок": "{:.0f}",
                                            "Новых": "{:.0f}", "Новых 1–2★": "{:.0f}"}),
                         width="stretch", hide_index=True, height=min(420, 40 + 35 * len(show)),
                         column_config={"ASIN": asin_link_config()})
            st.download_button("⬇ CSV аномалий", show.to_csv(index=False).encode("utf-8-sig"), "bot_anomalies.csv", "text/csv")

        # --- по группе: до/после ---
        if GROUP_DF_COL:
            st.markdown(f"**По {group_field.lower()}: новые оценки и доля негатива до/после**")
            gm = filtered_df.set_index("raw_asin")["_group"].to_dict()
            snap["_group"] = snap["asin"].map(gm).fillna("—")
            gg = snap.groupby(["_group", "after"]).agg(n=("new_ratings", "sum"), neg=("new_neg", "sum"),
                                                        anom=("anomaly", "sum")).reset_index()
            gg["share"] = gg["neg"] / gg["n"].replace(0, np.nan) * 100
            gg["Период"] = gg["after"].map({True: "после", False: "до"})
            gt = gg.pivot(index="_group", columns="Период", values=["n", "share", "anom"])
            gt.columns = [f"{a} ({b})" for a, b in gt.columns]
            gt = gt.rename(columns=lambda c: c.replace("n (", "Новых оценок (").replace("share (", "% негатива (")
                           .replace("anom (", "Аномалий ("))
            st.dataframe(gt.reset_index().rename(columns={"_group": group_field}).style.format(
                {c: ("{:.0f}%" if "негатива" in c else "{:.0f}") for c in gt.columns}, na_rep="—"),
                width="stretch", hide_index=True)

        # --- по ASIN: до/после ---
        st.markdown("**По ASIN: доля негатива во входящих оценках до и после**")
        per = snap.groupby(["asin", "after"]).agg(n=("new_ratings", "sum"), neg=("new_neg", "sum")).reset_index()
        per["share"] = per["neg"] / per["n"].replace(0, np.nan) * 100
        pv = per.pivot(index="asin", columns="after", values="share").rename(columns={False: "до", True: "после"})
        pv = pv.dropna(how="all")
        if pv.empty or "после" not in pv:
            st.caption("Недостаточно замеров после даты внедрения")
        else:
            pv["Δ"] = pv["после"] - pv.get("до", np.nan)
            pv = pv.sort_values("после", ascending=False).head(30)
            fig = go.Figure()
            if "до" in pv:
                fig.add_trace(go.Bar(x=pv.index, y=pv["до"], name="до", marker_color="#c7c7cc"))
            fig.add_trace(go.Bar(x=pv.index, y=pv["после"], name="после", marker_color=PALETTE["risk"]))
            style_fig(fig, 320, barmode="group", yaxis=dict(title="% негатива", range=[0, 100]),
                      legend=dict(orientation="h", y=-0.3))
            st.plotly_chart(fig, width="stretch")

        st.caption("Оговорка: витринный рейтинг округлён до 0.1, а гистограмма — до 1 %, поэтому на больших базах "
                   "(тысячи оценок) входящий рейтинг и число новых 1–2★ — оценка, не точный счёт. "
                   "Чем чаще замеры, тем точнее.")

# ---------- ПРОГНОЗ ----------
if nav == "📈 Прогноз":
    if not all_asins:
        st.info("Нет данных")
    else:
        _fm = get_asin_markets_map(all_asins)
        pool_f = list(f_asins or all_asins)

        # страна → потом уже ASIN: без этого в списке две одинаковых позиции из разных стран
        fc0, fc1, fc2 = st.columns([1, 2.4, 1.2])
        mkts_f = sorted({_fm.get(a) or "—" for a in pool_f})
        sel_mkt_f = fc0.selectbox("Страна", options=["Все"] + mkts_f, key="fc_market")
        if sel_mkt_f != "Все":
            pool_f = [a for a in pool_f if (_fm.get(a) or "—") == sel_mkt_f]

        q_f = fc1.text_input("Поиск", key="fc_q", label_visibility="collapsed",
                             placeholder="🔍 поиск: ASIN или название")
        if q_f.strip():
            _dm_f = get_dictionary()
            _dm_f = _dm_f.set_index("asin") if not _dm_f.empty else None
            ql = q_f.strip().lower()

            def _hay_f(a):
                extra = ""
                if _dm_f is not None and a in _dm_f.index:
                    extra = f"{_dm_f.loc[a].get('title') or ''} {_dm_f.loc[a].get('brand') or ''}"
                return f"{a} {extra}".lower()

            pool_f = [a for a in pool_f if ql in _hay_f(a)]

        horizon = fc2.slider("Горизонт, дней", 7, 90, 30, step=1)

        if not pool_f:
            st.warning("Под фильтры ничего не попало")
            _perf_snapshot()
            st.stop()

        sc1, sc2 = st.columns([3, 1])
        # начальное значение кладём в session_state до создания виджета (вместе с default Streamlit ругается),
        # заодно выкидываем выбранное, чего уже нет в списке после смены фильтров
        if "fc_targets" not in st.session_state:
            st.session_state["fc_targets"] = pool_f[:1]
        else:
            st.session_state["fc_targets"] = [a for a in st.session_state["fc_targets"] if a in pool_f]
        targets = sc1.multiselect(
            "ASIN для прогноза", options=pool_f, key="fc_targets",
            format_func=lambda a: asin_label(a, _fm, with_title=False),
            help="Можно выбрать несколько — сверху появится сводная таблица по всем")
        def _fc_take_all(vals):
            # callback выполняется до отрисовки виджета, поэтому ключ multiselect можно менять
            st.session_state["fc_targets"] = list(vals)

        sc2.button(f"Взять все ({len(pool_f)})", key="fc_take_all", width="stretch",
                   on_click=_fc_take_all, args=(pool_f,))

        if not targets:
            st.info("Выбери хотя бы один ASIN")
            _perf_snapshot()
            st.stop()

        # сводка по всем выбранным: где просядем за горизонт
        if len(targets) > 1:
            rows_f = []
            for a in targets:
                hh = full_df[full_df["asin"] == a].sort_values("created_at")
                if hh.empty:
                    continue
                xs = hh["created_at"].astype(np.int64) // 10**9
                ys = hh["rating"].ffill().fillna(0.0).values
                cur = float(ys[-1])
                if len(hh) >= 2:
                    m = LinearRegression().fit(xs.values.reshape(-1, 1), ys)
                    slope_day = m.coef_[0] * 86400
                    pred = float(np.clip(cur + slope_day * horizon, 1, 5))
                    to42 = int((cur - 4.2) / -slope_day) if slope_day < 0 and cur > 4.2 else None
                else:
                    slope_day, pred, to42 = 0.0, cur, None
                rows_f.append({
                    "ASIN": a, "Страна": _fm.get(a) or "—",
                    "Сейчас": round(cur, 2), f"Через {horizon} дн.": round(pred, 2),
                    "Δ": round(pred - cur, 2), "★/мес": round(slope_day * 30, 3),
                    "Дней до 4.2": to42 if to42 is not None else "—",
                    "Замеров": len(hh)})
            if rows_f:
                sm = pd.DataFrame(rows_f).sort_values("Δ")
                sm["ASIN"] = [asin_url(a, m) for a, m in zip(sm["ASIN"], sm["Страна"])]
                st.markdown(f"**Сводный прогноз — {len(sm)} позиций**")
                st.dataframe(
                    sm.style.background_gradient(subset=["Δ"], cmap="RdYlGn", vmin=-0.3, vmax=0.3)
                      .format({"Сейчас": "{:.2f}", f"Через {horizon} дн.": "{:.2f}",
                               "Δ": "{:+.2f}", "★/мес": "{:+.3f}"}),
                    width="stretch", hide_index=True,
                    column_config={"ASIN": asin_link_config()},
                    height=min(420, 40 + 35 * len(sm)))
                st.caption("Δ — изменение рейтинга за горизонт по линейному тренду. "
                           "Красные строки — те, что просядут сильнее всего.")
                st.markdown("---")

        target = st.selectbox("Детальный разбор", options=targets, key="fc_detail",
                              format_func=lambda a: asin_label(a, _fm, with_title=False))

        ah = full_df[full_df["asin"] == target].sort_values("created_at").copy()
        if ah.empty:
            st.info("Нет данных по выбранному ASIN")
        else:
            ah["ts"] = ah["created_at"].astype(np.int64) // 10**9
            X = ah[["ts"]].values
            y_r = ah["rating"].ffill().fillna(0.0).values
            y_c = ah["review_count"].ffill().fillna(0).values
            cur_r, cur_c = float(y_r[-1]), int(y_c[-1])
            last_ts = X[-1][0]
            fdays = np.arange(1, horizon + 1)
            fts = np.array([[last_ts + d * 86400] for d in fdays])

            if len(ah) >= 2:
                mr = LinearRegression().fit(X, y_r)
                mc = LinearRegression().fit(X, y_c)
                pr = np.clip(mr.predict(fts), 1.0, 5.0)
                pc = np.maximum(cur_c, mc.predict(fts))
                r_slope_month = mr.coef_[0] * 86400 * 30
                resid = y_r - mr.predict(X)
                sigma = float(np.std(resid)) if len(resid) > 2 else 0.05
                r_diff, c_diff = cur_r - y_r[0], cur_c - int(y_c[0])
                days_to_42 = None
                if mr.coef_[0] < 0 and cur_r > 4.2:
                    days_to_42 = int((cur_r - 4.2) / (-mr.coef_[0] * 86400))
            else:
                pr = np.array([cur_r] * horizon)
                pc = np.array([cur_c] * horizon)
                r_slope_month, sigma, r_diff, c_diff, days_to_42 = 0.0, 0.05, 0.0, 0, None

            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Текущий рейтинг", f"{cur_r:.2f}", delta=f"{r_diff:+.2f}" if abs(r_diff) > 0.005 else None)
            m2.metric("Отзывов", f"{cur_c}", delta=f"{c_diff:+d}" if c_diff else None)
            m3.metric(f"Прогноз (+{horizon} дн.)", f"{pr[-1]:.2f}", delta=f"{pr[-1] - cur_r:+.2f}")
            m4.metric(f"Отзывов (+{horizon} дн.)", f"{int(pc[-1])}", delta=f"+{int(pc[-1]) - cur_c}")
            m5.metric("Дней до 4.2", f"{days_to_42}" if days_to_42 is not None else "—",
                      delta=f"тренд {r_slope_month:+.3f}★/мес" if len(ah) >= 2 else None,
                      delta_color="inverse" if r_slope_month < 0 else "normal")

            last_date = ah["created_at"].iloc[-1].tz_convert(ZoneInfo(selected_tz))
            hist_x = ah["created_at"].dt.tz_convert(ZoneInfo(selected_tz))
            fx = [last_date + pd.Timedelta(days=int(d)) for d in fdays]

            g1, g2 = st.columns([3, 2])
            with g1:
                fig = go.Figure()
                # доверительная полоса
                fig.add_trace(go.Scatter(x=fx + fx[::-1],
                                         y=list(np.clip(pr + 1.96 * sigma, 1, 5)) + list(np.clip(pr - 1.96 * sigma, 1, 5))[::-1],
                                         fill="toself", fillcolor="rgba(245,127,23,0.12)", line=dict(width=0),
                                         name="95% интервал", hoverinfo="skip"))
                fig.add_trace(go.Scatter(x=hist_x, y=ah["rating"], mode="lines+markers", name="История",
                                         line=dict(color=PALETTE["accent"], width=3)))
                fig.add_trace(go.Scatter(x=[last_date] + fx, y=[cur_r] + list(pr), mode="lines", name="Прогноз",
                                         line=dict(color="#f57f17", width=2, dash="dash")))
                fig.add_hline(y=4.2, line_dash="dot", line_color=PALETTE["risk"], annotation_text="4.2")
                style_fig(fig, 360, title=dict(text=f"Рейтинг · {target}", font=dict(size=14)),
                          yaxis=dict(range=[max(1.0, min(cur_r, pr.min()) - 0.4), 5.05]),
                          legend=dict(orientation="h", y=-0.2))
                st.plotly_chart(fig, width="stretch")

            with g2:
                h = parse_hist(ah["histogram_json"].iloc[-1])
                st.markdown("**Распределение звёзд (последний замер)**")
                if not h:
                    st.caption("Гистограммы нет")
                else:
                    stars = ["5", "4", "3", "2", "1"]
                    vals = [h.get(s, 0) for s in stars]
                    colors = [PALETTE["ok"], "#7cb342", PALETTE["warn"], "#e65100", PALETTE["risk"]]
                    fig = go.Figure(go.Bar(x=vals, y=[f"{s}★" for s in stars], orientation="h",
                                           marker_color=colors, text=[f"{v}%" for v in vals], textposition="outside"))
                    style_fig(fig, 360, showlegend=False, xaxis=dict(range=[0, max(vals + [10]) * 1.25]))
                    fig.update_yaxes(showgrid=False, autorange="reversed")
                    st.plotly_chart(fig, width="stretch")

            # отзывы + скорость
            g3, g4 = st.columns(2)
            with g3:
                fig = go.Figure()
                fig.add_trace(go.Scatter(x=hist_x, y=ah["review_count"], mode="lines+markers", name="Отзывы",
                                         line=dict(color="#5e5ce6", width=3)))
                fig.add_trace(go.Scatter(x=[last_date] + fx, y=[cur_c] + list(pc), mode="lines", name="Прогноз",
                                         line=dict(color="#5e5ce6", width=2, dash="dash")))
                style_fig(fig, 300, title=dict(text="Число отзывов", font=dict(size=14)), legend=dict(orientation="h", y=-0.25))
                st.plotly_chart(fig, width="stretch")
            with g4:
                vel = ah[["created_at", "review_count", "rating"]].copy()
                vel["d_reviews"] = vel["review_count"].diff()
                vel["d_days"] = vel["created_at"].diff().dt.total_seconds() / 86400
                vel["per_day"] = vel["d_reviews"] / vel["d_days"].replace(0, np.nan)
                vel["d_rating"] = vel["rating"].diff()
                vel = vel.dropna(subset=["per_day"])
                if vel.empty:
                    st.caption("Скорость отзывов: нужно ≥2 замера")
                else:
                    fig = go.Figure()
                    fig.add_trace(go.Bar(x=vel["created_at"].dt.tz_convert(ZoneInfo(selected_tz)), y=vel["per_day"],
                                         name="отз./день",
                                         marker_color=[PALETTE["risk"] if d < 0 else PALETTE["ok"] for d in vel["d_rating"].fillna(0)]))
                    style_fig(fig, 300, title=dict(text="Скорость отзывов (цвет = знак Δ рейтинга)", font=dict(size=14)),
                              showlegend=False)
                    st.plotly_chart(fig, width="stretch")

        # --- сводный прогноз по портфелю (готовая таблица из forecast.py) ---
        st.markdown("---")
        st.markdown("**Прогноз по всему портфелю** — кто пробьёт 4.2 вниз")
        _pf = get_forecast_df()
        if _pf.empty:
            st.caption("Прогноз по портфелю ещё не посчитан — появится после ближайшего сбора "
                       "(или запусти `python forecast.py --save`).")
        else:
            _pf = _pf[_pf["asin"].isin(f_asins or all_asins)].copy()
            _calc_at = pd.to_datetime(_pf["computed_at"], utc=True).max().tz_convert(ZoneInfo(selected_tz))
            st.caption(f"Посчитано: {_calc_at:%d.%m.%Y %H:%M} ({tz_short}) · линейный тренд по дневным замерам, "
                       f"горизонт до {int(_pf['horizon_used'].max()) if _pf['horizon_used'].notna().any() else '—'} дн. "
                       f"(не дальше половины истории ASIN)")
            _cnt = _pf["status"].value_counts()
            _k = st.columns(5)
            for _col, (_lbl, _key) in zip(_k, [("Уже в риске", "уже в риске"), ("Пробьёт 4.2", "пробьёт 4.2"),
                                               ("Возможен риск", "возможен риск"), ("Падает", "падает"),
                                               ("Мало данных / шум", "мало")]):
                _col.metric(_lbl, int(_cnt.get("мало данных", 0) + _cnt.get("мало отзывов", 0)
                                      + _cnt.get("ряд шумный", 0)) if _key == "мало"
                            else int(_cnt.get(_key, 0)))

            _risky = _pf[_pf["status"].isin(["пробьёт 4.2", "возможен риск", "падает"])].dropna(subset=["forecast"])
            _risky = _risky.sort_values("forecast").head(40)
            if not _risky.empty:
                fig = go.Figure()
                fig.add_trace(go.Bar(x=_risky["asin"], y=_risky["rating_now"], name="Сейчас", marker_color="#c7c7cc"))
                fig.add_trace(go.Bar(x=_risky["asin"], y=_risky["forecast"], name="Прогноз",
                                     marker_color=[PALETTE["risk"] if v <= 4.2 else (PALETTE["warn"] if v < 4.5 else PALETTE["ok"])
                                                   for v in _risky["forecast"]]))
                fig.add_hline(y=4.2, line_dash="dot", line_color=PALETTE["risk"])
                style_fig(fig, 340, barmode="group", yaxis=dict(range=[3.0, 5.05]), legend=dict(orientation="h", y=-0.3))
                st.plotly_chart(fig, width="stretch")
                st.caption("Показаны до 40 позиций с самым низким прогнозом среди «пробьёт 4.2 / возможен риск / падает».")

            _show = _pf.rename(columns={"asin": "ASIN", "source": "Рынок", "rating_now": "Сейчас", "forecast": "Прогноз",
                                        "forecast_lo": "Мин (95%)", "forecast_hi": "Макс (95%)",
                                        "slope_30d": "Тренд ★/мес", "days_to_risk": "Дней до 4.2", "reviews": "Отзывов",
                                        "days_with_data": "Дней данных", "status": "Статус"})
            _show = _show[["Статус", "ASIN", "Рынок", "Сейчас", "Отзывов", "Прогноз", "Мин (95%)", "Макс (95%)",
                           "Тренд ★/мес", "Дней до 4.2", "Дней данных"]]
            _show["ASIN"] = [asin_url(a, m) for a, m in zip(_show["ASIN"], _show["Рынок"])]
            st.dataframe(_show.style.format({"Сейчас": "{:.2f}", "Прогноз": "{:.2f}", "Мин (95%)": "{:.2f}",
                                             "Макс (95%)": "{:.2f}", "Тренд ★/мес": "{:+.3f}", "Дней до 4.2": "{:.0f}"},
                                            na_rep="—"),
                         width="stretch", hide_index=True,
                         column_config={"ASIN": asin_link_config()})

def render_asin_manager(kind):
    tracked_k = tracked_by_kind.get(kind, [])
    # --- одна страна на весь блок: и фильтр списка, и страна для новых ---
    by_country = {}
    for a in tracked_k:
        # страна = из справочника, иначе — откуда реально собрали в последний раз
        by_country.setdefault(asin_market_map.get(a, "—"), []).append(a)
    counts = " · ".join(f"**{k}**: {len(v)}" for k, v in sorted(by_country.items(), key=lambda kv: (kv[0] == "—", kv[0])))
    st.markdown(f"{KIND_LABEL[kind]} — отслеживается **{len(tracked_k)}** — {counts} &nbsp; "
                f"<span class='muted'>(страна — из справочника, иначе откуда реально собрали; «—» = ещё не собирали или не нашли)</span>",
                unsafe_allow_html=True)

    c_sel, c_hint = st.columns([1, 3])
    country = c_sel.selectbox(
        "Страна", options=["🌐 Авто (из ссылки)", "Все страны"] + list(MARKET_DOMAINS.keys()) + ["— без страны"],
        index=0, key=f"asin_country_sel_{kind}")
    c_hint.markdown(
        "<div class='muted' style='margin-top:30px'><b>🌐 Авто</b> — страна берётся у каждого ASIN из его "
        "собственной ссылки или суффикса, можно кидать вперемешку US, DE, BE в одной пачке. "
        "Выбор конкретной страны фильтрует список и проставляет её тем ASIN, у которых подсказки нет. "
        "Форматы: <code>B09NWGDK3S</code> · <code>B09NWGDK3S:DE</code> · "
        "<code>https://www.amazon.de/dp/B09NWGDK3S</code></div>", unsafe_allow_html=True)

    sel_market = country if country in MARKET_DOMAINS else None
    if country in ("Все страны", "🌐 Авто (из ссылки)"):
        display_tracked = tracked_k
    elif country == "— без страны":
        display_tracked = by_country.get("—", [])
    else:
        display_tracked = by_country.get(country, [])

    # ---- добавить пачку ----
    st.markdown("**➕ Добавить ASIN** <span class='muted'>— дубли не запишутся, только новые</span>",
                unsafe_allow_html=True)
    st.caption("Рейтинг есть у **чайлдов** (конкретный цвет/размер). Если вставишь парент — данных не будет: "
               "используй блок «👨‍👦 Подтянуть чайлдов из паренты» ниже, он покажет все варианты.")
    add_text = st.text_area("Пачка ASIN / ссылок", height=90, key=f"add_asins_text_{kind}",
                            placeholder="B09NWGDK3S, B0H6YBDKXJ:US, https://www.amazon.com/dp/…",
                            label_visibility="collapsed")
    if add_text.strip():
        # «уже есть» считаем по этому же списку: позиция из другого списка переносится сюда
        new_c, dup_c, inv_c, mk_map, bd = parse_asin_batch(add_text, tracked_k, sel_market)
        other = {"child": "parent", "parent": "child", "competitor": "child"}.get(kind, "child")
        moving = [c for c in new_c if tracked_kind.get(c) and tracked_kind[c] != kind]
        fresh = [c for c in new_c if c not in moving]

        p1, p2, p3, p4 = st.columns(4)
        p1.markdown(f"🟢 **Новых: {len(fresh)}**" + (f"<br><span class='muted'>{', '.join(fresh[:20])}"
                    f"{' …' if len(fresh) > 20 else ''}</span>" if fresh else ""), unsafe_allow_html=True)
        p2.markdown(f"🔵 **Переедут сюда: {len(moving)}**"
                    + (f"<br><span class='muted'>из «{KIND_LABEL.get(other, other)}»: "
                       f"{', '.join(moving[:20])}{' …' if len(moving) > 20 else ''}</span>" if moving else ""),
                    unsafe_allow_html=True)
        p3.markdown(f"🟡 **Уже здесь: {len(dup_c)}**" + (f"<br><span style='color:#b06000'>{', '.join(dup_c[:20])}"
                    f"{' …' if len(dup_c) > 20 else ''}</span>" if dup_c else ""), unsafe_allow_html=True)
        p4.markdown(f"🔴 **Нераспознано: {len(inv_c)}**" + (f"<br><span style='color:#c5221f'>{', '.join(inv_c[:10])}"
                    f"{' …' if len(inv_c) > 10 else ''}</span>" if inv_c else "")
                    + (f"<br><span class='muted'>повторы в пачке: {len(bd)}</span>" if bd else ""),
                    unsafe_allow_html=True)

        if new_c:      # как распределились по странам
            dist = {}
            for _c in new_c:
                key = mk_map.get(_c, "— каскад BE/NL")
                dist[key] = dist.get(key, 0) + 1
            st.markdown("**Распределение новых по странам:** " + " · ".join(
                f"`{k}` {v}" for k, v in sorted(dist.items(), key=lambda kv: (kv[0].startswith("—"), -kv[1]))))
        parts = []
        if fresh:
            parts.append(f"добавить {len(fresh)}")
        if moving:
            parts.append(f"перенести {len(moving)}")
        lbl = ("➕ " + " · ".join(parts) if parts else "➕ Нечего добавлять") \
            + (f" → {sel_market}" if sel_market and parts else "")
        if st.button(lbl, type="primary", disabled=not new_c, key=f"add_asins_btn_{kind}"):
            ensure_schema()
            try:
                conn = _conn()
                with conn.cursor() as cur:
                    for code in new_c:
                        cur.execute("INSERT INTO tracked_asins (asin, kind) VALUES (%s, %s) ON CONFLICT (asin) DO UPDATE SET kind = EXCLUDED.kind;", (code, kind))
                conn.commit()
                conn.close()
                save_markets({c: m for c, m in mk_map.items() if c in new_c})
                _log_action(f"Список {KIND_LABEL[kind]}: добавление", len(fresh) + len(moving))
                msg = []
                if fresh:
                    msg.append(f"добавлено {len(fresh)}")
                if moving:
                    msg.append(f"перенесено из «{KIND_LABEL.get(other, other)}»: {len(moving)}")
                if dup_c:
                    msg.append(f"пропущено дублей {len(dup_c)}")
                st.success(" · ".join(msg).capitalize())
                st.rerun()
            except Exception as e:
                st.error(f"Ошибка добавления: {e}")

    # ---- сменить страну у существующих ----
    st.markdown("---")
    with st.expander("🌍 Сменить страну у ASIN (уже в списке)", expanded=False):
        st.markdown("<div class='muted'>Вставь ссылки — страна определится по домену каждой. "
                    "Список отслеживания не меняется, обновляется только страна в справочнике.</div>",
                    unsafe_allow_html=True)
        mv_text = st.text_area("Ссылки", height=120, key=f"mv_text_{kind}",
                               placeholder="https://www.amazon.ca/dp/B08LL8Q71V\n"
                                           "https://www.amazon.ca/dp/B0HC6G7DKZ",
                               label_visibility="collapsed")
        if mv_text.strip():
            codes, _d, inv, mk_map, _b = parse_asin_batch(mv_text, [], None)
            in_list = [c for c in codes if c in tracked_k]
            not_in = [c for c in codes if c not in tracked_k]
            no_hint = [c for c in in_list if c not in mk_map]
            pairs = {c: mk_map[c] for c in in_list if c in mk_map}
            changed = {c: m for c, m in pairs.items() if asin_market_map.get(c) != m}

            q1, q2, q3 = st.columns(3)
            q1.markdown(f"🟢 **Сменится: {len(changed)}**")
            q2.markdown(f"⚪ **Уже верная: {len(pairs) - len(changed)}**")
            q3.markdown(f"🟡 **Нет в списке: {len(not_in)}**"
                        + (f"<br><span class='muted'>{', '.join(not_in[:10])}</span>" if not_in else ""),
                        unsafe_allow_html=True)
            if no_hint:
                st.caption(f"Без ссылки, страну не определить: {len(no_hint)} "
                           f"({', '.join(no_hint[:8])}) — добавь домен")
            if inv:
                st.caption(f"Не распознано: {len(inv)} ({', '.join(inv[:5])})")
            if changed:
                prev_now = {}
                for c, m in changed.items():
                    key = f"{asin_market_map.get(c, '—')} → {m}"
                    prev_now[key] = prev_now.get(key, 0) + 1
                st.markdown("**Что поменяется:** " + " · ".join(f"`{k}` {v}" for k, v in prev_now.items()))
            if st.button(f"🌍 Обновить страну у {len(changed)}", type="primary",
                         disabled=not changed, key=f"mv_btn_{kind}"):
                try:
                    n = set_markets_bulk(changed)
                    st.success(f"Страна обновлена у {n} позиций. Запусти прогон — "
                               "данные соберутся уже с правильной витрины.")
                    st.rerun()
                except Exception as e:
                    st.error(f"Ошибка: {e}")

    # ---- заменить ASIN ----
    st.markdown("---")
    st.markdown("**🔁 Заменить ASIN** <span class='muted'>— старый уходит из отслеживания, новый встаёт на его место "
                "и наследует категорию/parent/страну из справочника</span>", unsafe_allow_html=True)
    r1, r2, r3, r4 = st.columns([2, 2, 1.2, 1])
    old_asin = r1.selectbox("Старый ASIN", options=[""] + tracked_k, key=f"repl_old_{kind}",
                            format_func=lambda a: (asin_label(a, asin_market_map, with_title=False)
                                                   if a else "—"))
    new_asin_raw = r2.text_input("Новый ASIN / ссылка", key=f"repl_new_{kind}", placeholder="B0XXXXXXXX или ссылка")
    keep_hist = r3.checkbox("Сохранить историю старого", value=True, key=f"repl_keep_{kind}")
    new_code = extract_asin(new_asin_raw) if new_asin_raw.strip() else ""
    new_valid = bool(new_code) and len(new_code) == 10 and new_code != old_asin
    if new_asin_raw.strip() and not new_valid:
        r2.caption("⚠️ не похоже на ASIN")
    elif new_valid and new_code in tracked:
        r2.caption("⚠️ уже отслеживается — будет просто снят старый")
    r4.markdown("<div style='margin-top:28px'></div>", unsafe_allow_html=True)
    if r4.button("Заменить", disabled=not (old_asin and new_valid), key=f"repl_btn_{kind}", width="stretch"):
        try:
            ensure_schema()
            ensure_dict_table()
            conn = _conn()
            with conn.cursor() as cur:
                cur.execute("INSERT INTO tracked_asins (asin, kind) VALUES (%s, %s) ON CONFLICT (asin) DO UPDATE SET kind = EXCLUDED.kind;", (new_code, kind))
                cur.execute("DELETE FROM tracked_asins WHERE asin = %s;", (old_asin,))
                if not keep_hist:
                    cur.execute("DELETE FROM asin_metrics WHERE asin = %s;", (old_asin,))
                d = dict_map.get(old_asin)
                mk_new = None
                tail = new_asin_raw.split(":")[-1].upper()
                if ":" in new_asin_raw and tail in MARKET_DOMAINS:
                    mk_new = tail
                else:
                    for k, dom in MARKET_DOMAINS.items():
                        if dom in new_asin_raw.lower():
                            mk_new = k
                if d or mk_new:
                    cur.execute(
                        """
                        INSERT INTO asin_dictionary (asin, parent_asin, category, subcategory, product_type, brand, market, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
                        ON CONFLICT (asin) DO UPDATE SET
                            parent_asin = COALESCE(NULLIF(EXCLUDED.parent_asin, ''), asin_dictionary.parent_asin),
                            category = COALESCE(NULLIF(EXCLUDED.category, ''), asin_dictionary.category),
                            subcategory = COALESCE(NULLIF(EXCLUDED.subcategory, ''), asin_dictionary.subcategory),
                            product_type = COALESCE(NULLIF(EXCLUDED.product_type, ''), asin_dictionary.product_type),
                            brand = COALESCE(NULLIF(EXCLUDED.brand, ''), asin_dictionary.brand),
                            market = COALESCE(NULLIF(EXCLUDED.market, ''), asin_dictionary.market),
                            updated_at = NOW();
                        """,
                        (new_code, (d or {}).get("parent_asin", ""), (d or {}).get("category", ""),
                         (d or {}).get("subcategory", ""), (d or {}).get("product_type", ""),
                         (d or {}).get("brand", ""), mk_new or (d or {}).get("market", "") or ""))
                cur.execute("INSERT INTO asin_metrics (asin, source, note) VALUES (%s, %s, %s);",
                            (new_code, "none", f"заменил {old_asin}"))
            conn.commit()
            conn.close()
            _refresh_latest_snapshot([old_asin, new_code])
            st.success(f"{old_asin} → {new_code}. Запусти точечную проверку нового ASIN или дождись автосбора.")
            st.rerun()
        except Exception as e:
            st.error(f"Ошибка замены: {e}")

    # ---- редактор списка выбранной страны ----
    st.markdown("---")
    st.markdown(f"**Список ({'все' if country.startswith('🌐') else country})** "
                f"— {len(display_tracked)} из {len(tracked_k)} "
                "<span class='muted'>· удалить — сотри из текста и пересохрани</span>", unsafe_allow_html=True)
    lv1, lv2 = st.columns([1.4, 3])
    as_links = lv1.checkbox("Показывать ссылками", value=True, key=f"list_links_{kind}",
                            help="Ссылка несёт страну — так видно, где какая позиция, "
                                 "и при замене можно просто вставить другую ссылку")

    def _mk(a):
        m = asin_market_map.get(a)
        return f"https://www.{MARKET_DOMAINS[m]}/dp/{a}" if m in MARKET_DOMAINS else a

    if as_links:
        # группируем по странам: сначала те, у кого страна известна, потом «—»
        ordered = sorted(display_tracked,
                         key=lambda a: (asin_market_map.get(a, "—") == "—",
                                        asin_market_map.get(a, "—"), a))
        list_value = "\n".join(_mk(a) for a in ordered)
        by_c = {}
        for a in ordered:
            by_c[asin_market_map.get(a, "—")] = by_c.get(asin_market_map.get(a, "—"), 0) + 1
        lv2.markdown("<div class='muted' style='margin-top:8px'>По странам: "
                     + " · ".join(f"<b>{k}</b> {v}" for k, v in by_c.items())
                     + " — по одной ссылке в строке, порядок по странам</div>", unsafe_allow_html=True)
    else:
        ordered = sorted(display_tracked)
        list_value = ", ".join(ordered)

    # дубли внутри текущего среза
    dupes = [a for a in set(display_tracked) if display_tracked.count(a) > 1]
    if dupes:
        st.warning(f"Повторы в списке ({len(dupes)}): {', '.join(sorted(dupes)[:20])}"
                   + (" …" if len(dupes) > 20 else "") + " — при пересохранении останется по одному")

    edited = st.text_area("Список", value=list_value, height=220,
                          key=f"edit_tracked_list_{kind}_{country}_{len(display_tracked)}_{as_links}",
                          label_visibility="collapsed")
    b1, b2, b3 = st.columns([1.2, 1.2, 3])
    if b1.button("💾 Пересохранить список", key=f"resave_btn_{kind}"):
        _log_action(f"Список {KIND_LABEL[kind]}: пересохранение")
        clean, dup_c, inv_c, markets, bd = parse_asin_batch(edited, [], None)
        if sel_market:
            for code in clean:
                markets.setdefault(code, sel_market)
        if bd:
            st.caption(f"Повторов в тексте убрано: {len(bd)} ({', '.join(sorted(set(bd))[:10])})")
        ensure_schema()
        try:
            conn = _conn()
            with conn.cursor() as cur:
                # удаляем только из текущего среза; в «Все страны» — полная замена
                to_remove = [a for a in display_tracked if a not in clean]
                for a in to_remove:
                    cur.execute("DELETE FROM tracked_asins WHERE asin = %s;", (a,))
                for code in clean:
                    cur.execute("INSERT INTO tracked_asins (asin, kind) VALUES (%s, %s) ON CONFLICT (asin) DO UPDATE SET kind = EXCLUDED.kind;", (code, kind))
            conn.commit()
            conn.close()
            save_markets(markets)
            msg = f"Сохранено {len(clean)} ASIN"
            if to_remove:
                msg += f" · снято с отслеживания: {len(to_remove)}"
            if bd:
                msg += f" · повторов в тексте убрано: {len(bd)}"
            if inv_c:
                msg += f" · нераспознано: {len(inv_c)} ({', '.join(inv_c[:5])}{' …' if len(inv_c) > 5 else ''})"
            st.cache_data.clear()      # счётчик и список читаются из кэша — иначе покажет старое
            st.success(msg)
            st.rerun()
        except Exception as e:
            st.error(f"Ошибка сохранения: {e}")
    sure = b2.checkbox("подтвердить очистку", key=f"clear_ok_{kind}",
                       help="Удалится только список отслеживания. Замеры и справочник остаются")
    if b2.button(f"🗑️ Очистить список ({KIND_LABEL[kind]})", key=f"clear_btn_{kind}",
                 disabled=not sure):
        try:
            conn = _conn()
            with conn.cursor() as cur:
                cur.execute("DELETE FROM tracked_asins WHERE kind = %s;", (kind,))
                gone = cur.rowcount
            conn.commit()
            conn.close()
            st.cache_data.clear()      # иначе на экране останется прежний список из кэша
            _log_action(f"Список {KIND_LABEL[kind]}: очистка", gone)
            st.success(f"Список «{KIND_LABEL[kind]}» очищен: удалено {gone}. "
                       "Замеры и справочник не тронуты.")
            st.rerun()
        except Exception as e:
            st.error(f"Ошибка очистки: {e}")


# ---------- СБОР И УПРАВЛЕНИЕ ----------
if nav == "⚙️ Сбор и управление":
    o1, o2 = st.columns(2)
    if st.button("🔄 Обновить данные из базы", key="clear_cache",
                 help="Дашборд кэширует запросы к базе на 3 минуты, чтобы не тормозить при кликах"):
        st.cache_data.clear()
        st.rerun()

    st.session_state.setdefault("use_api_mode", True)
    mode_c1, mode_c2 = st.columns([1.2, 3])
    st.session_state["use_api_mode"] = mode_c1.toggle(
        "Structured API", value=st.session_state["use_api_mode"],
        help="Amazon Product API Scrapingdog (JSON) вместо парсинга HTML")
    mode_c2.markdown(
        "<div class='muted' style='margin-top:22px'><b>Structured API</b> отдаёт рейтинг, число отзывов, "
        "<b>parent ASIN</b>, категорию и цену готовым JSON — надёжнее HTML и не ломается от вёрстки. "
        "Parent и категория при этом сами пишутся в справочник. Если API не ответил — откат на HTML-парсер.</div>",
        unsafe_allow_html=True)
    st.markdown("---")

    with o1:
        n_child = len(tracked_by_kind.get("child", []))
        n_parent = len(tracked_by_kind.get("parent", []))
        comp_by_mkt = ""
        try:
            _cdf = get_competitors()
            n_comp = len(_cdf)
            if not _cdf.empty:
                _bm = _cdf.groupby("market").size().sort_values(ascending=False)
                comp_by_mkt = " (" + " · ".join(f"{k} {v}" for k, v in _bm.items()) + ")"
        except Exception:
            n_comp = 0
        n_all = n_child + n_parent + n_comp

        st.markdown("### Запустить сбор")
        st.markdown(f"<div class='muted'>В работе <b>{n_all}</b> позиций: "
                    f"чайлды {n_child} · паренты {n_parent} · конкуренты {n_comp}{comp_by_mkt}"
                    f"<br>Конкурент в двух странах — две позиции: и запросов будет два</div>",
                    unsafe_allow_html=True)

        st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
        actions_button("gh_run_ops", f"🚀 Собрать всё ({n_all}) — {RUN_WHERE}")
        st.caption("Весь список: 10 параллельных потоков, 5–10 минут. Вкладку можно закрыть — "
                   "отчёты придут в Telegram. Это же происходит само каждый день в заданное ниже время.")

        st.markdown("<div class='muted' style='margin:10px 0 4px'>Или собрать срез — "
                    "когда нужен не весь список</div>", unsafe_allow_html=True)
        gk1, gk2, gk3 = st.columns(3)
        with gk1:
            actions_button("gh_run_child", f"👶 Чайлды ({n_child})", scope="child", ptype="secondary")
        with gk2:
            actions_button("gh_run_parent", f"👪 Паренты ({n_parent})", scope="parent", ptype="secondary")
        with gk3:
            actions_button("gh_run_comp", f"🥊 Конкуренты ({n_comp})", scope="competitor",
                           ptype="secondary")

        with st.expander("Собрать в браузере (для мелких прогонов)", expanded=False):
            st.caption(f"Держать вкладку открытой. На списках больше {BROWSER_RUN_LIMIT} позиций "
                       "Streamlit обрывает соединение, поэтому для полного сбора — кнопка выше.")
            if st.button(f"▶ Все ({len(tracked)})", key="run_all",
                         width="stretch", disabled=not tracked):
                run_collection(tracked, "Прогон")
            rk1, rk2 = st.columns(2)
            if rk1.button(f"▶ Чайлды ({n_child})", key="run_child", width="stretch",
                          disabled=not n_child):
                run_collection(tracked_by_kind["child"], "Прогон (Чайлд)")
            if rk2.button(f"▶ Паренты ({n_parent})", key="run_parent", width="stretch",
                          disabled=not n_parent):
                run_collection(tracked_by_kind["parent"], "Прогон (Парент)")

        st.markdown("### Автосбор")
        saved_time = get_setting("auto_time", "13:00")
        try:
            _h, _m = (int(x) for x in str(saved_time).split(":")[:2])
        except Exception:
            _h, _m = 13, 0
        saved_on = str(get_setting("auto_enabled", "0")) == "1"

        t1, t2 = st.columns(2)
        target_daily_time = t1.time_input("Время ежедневного сбора", value=datetime.time(_h, _m),
                                          key="daily_run_time")
        t2.markdown("<div style='margin-top:28px'></div>", unsafe_allow_html=True)
        auto_timer_active = t2.checkbox("Автосбор включён", value=saved_on, key="auto_enabled_cb")

        # сохраняем только при реальном изменении
        if target_daily_time.strftime("%H:%M") != str(saved_time):
            set_setting("auto_time", target_daily_time.strftime("%H:%M"))
        if auto_timer_active != saved_on:
            set_setting("auto_enabled", "1" if auto_timer_active else "0")

        st.caption(f"Сохранено: {target_daily_time:%H:%M} {tz_short}, "
                   f"автосбор {'включён' if auto_timer_active else 'выключен'} — настройка хранится в базе "
                   "и переживает перезапуск.")
        if ON_CLOUDRUN:
            st.success("Сбор идёт в Google Cloud — каждые 30 минут проверка смотрит это время и "
                       "запускает прогон, когда пора. Вкладку держать открытой не нужно. "
                       "Логи прогонов: Google Cloud → Cloud Run → Jobs → rr-collect.", icon="✅")
        else:
            st.success("Сбор идёт через GitHub Actions — каждые 30 минут воркер проверяет это время и "
                       "запускает прогон, когда пора. Вкладку держать открытой не нужно. "
                       "Логи прогонов: репозиторий → Actions → «Rating Radar — сбор».", icon="✅")

        if auto_timer_active and tracked:
            now_tz = datetime.datetime.now(ZoneInfo(selected_tz))
            sched = datetime.datetime.combine(now_tz.date(), target_daily_time, tzinfo=ZoneInfo(selected_tz))
            if now_tz > sched:
                sched += datetime.timedelta(days=1)
            until = (sched - now_tz).total_seconds()
            st.caption(f"Следующий запуск: {sched:%d.%m %H:%M} ({tz_short}) · через {until / 3600:.1f} ч")
            if 0 <= until <= 60:
                st.warning(f"⏱️ Запуск автосбора в {target_daily_time:%H:%M} ({tz_short})...")
                run_collection(tracked, "Автосбор")

    with o2:
        st.markdown("### Точечная проверка")
        st.caption("Разовая проверка конкретных позиций")
        with st.form("ad_hoc_form"):
            adhoc_input = st.text_area("ASIN, комбинации B0XXXXXX:US или ссылки", height=100,
                                       placeholder="B0H6YBDKXJ:US, https://www.amazon.de/dp/B09NWGDK3S...")
            adhoc_submit = st.form_submit_button("Выполнить проверку")
        if adhoc_submit:
            raw_list = [a.strip() for a in re.split(r"[\s,]+", adhoc_input) if a.strip()]
            if raw_list:
                run_collection(raw_list, "Проверка")

    st.markdown("---")
    with st.expander("👨‍👦 Подтянуть чайлдов из паренты", expanded=False):
        st.markdown("<div class='muted'>Structured API возвращает все варианты (цвета и размеры) одним запросом. "
                    "Вводишь парент или любой чайлд — получаешь весь список и добавляешь нужные в отслеживание.</div>",
                    unsafe_allow_html=True)
        k1, k2, k3 = st.columns([2, 1, 1])
        parent_in = k1.text_input("ASIN паренты или чайлда", key="kids_asin", placeholder="B0H8SFPK44 или ссылка")
        _kh = parse_asin_batch(st.session_state.get("kids_asin", ""), [], None)[3]
        _kh = next(iter(_kh.values()), "US")          # страна из ссылки amazon.de/… или суффикса :DE
        _kopts = list(MARKET_DOMAINS.keys())
        kids_market = k2.selectbox("Страна", options=_kopts, index=_kopts.index(_kh),
                                   key=f"kids_market_{_kh}",
                                   help="Подставляется из ссылки; без ссылки — US")
        k3.markdown("<div style='margin-top:28px'></div>", unsafe_allow_html=True)
        if k3.button("🔍 Найти", disabled=not parent_in.strip(), key="kids_find", width="stretch"):
            with st.spinner("Запрашиваю API…"):
                try:
                    obj = fetch_product_json(parent_in, kids_market, log=lambda m: None)
                    st.session_state["kids_found"] = extract_children(obj) if obj else []
                    st.session_state["kids_parent"] = (obj or {}).get("parent_asin") or extract_asin(parent_in)
                except Exception as e:
                    st.error(f"Ошибка: {e}")

        kids = st.session_state.get("kids_found")
        if kids is not None:
            if not kids:
                st.warning("Вариантов не найдено — у товара нет вариаций или API не ответил")
            else:
                pa = st.session_state.get("kids_parent", "")
                st.success(f"Найдено вариантов: {len(kids)} · parent: {pa or '—'}")
                kdf = pd.DataFrame(kids)
                kdf["уже в базе"] = kdf["asin"].isin(tracked)
                st.dataframe(kdf.rename(columns={"asin": "ASIN", "value": "Вариант", "dim": "Измерение"}),
                             width="stretch", hide_index=True, height=260)
                fresh = [k["asin"] for k in kids if k["asin"] not in tracked]
                kk1, kk2 = st.columns([1, 1])
                add_kind = kk1.radio("Добавить как", ["Чайлд", "Парент"], horizontal=True, key="kids_kind")
                if kk2.button(f"➕ Добавить {len(fresh)} новых", type="primary", disabled=not fresh,
                              key="kids_add", width="stretch"):
                    kind_val = "child" if add_kind == "Чайлд" else "parent"
                    try:
                        ensure_schema()
                        conn = _conn()
                        with conn.cursor() as cur:
                            for a in fresh:
                                cur.execute("INSERT INTO tracked_asins (asin, kind) VALUES (%s, %s) "
                                            "ON CONFLICT (asin) DO UPDATE SET kind = EXCLUDED.kind;", (a, kind_val))
                        conn.commit()
                        conn.close()
                        save_markets({a: kids_market for a in fresh})
                        if pa:
                            ensure_dict_table()
                            conn = _conn()
                            with conn.cursor() as cur:
                                for a in fresh:
                                    cur.execute(
                                        "INSERT INTO asin_dictionary (asin, parent_asin) VALUES (%s, %s) "
                                        "ON CONFLICT (asin) DO UPDATE SET parent_asin = "
                                        "COALESCE(NULLIF(asin_dictionary.parent_asin,''), EXCLUDED.parent_asin), "
                                        "updated_at = NOW();", (a, pa))
                            conn.commit()
                            conn.close()
                        st.success(f"Добавлено {len(fresh)} позиций")
                        st.rerun()
                    except Exception as e:
                        st.error(f"Ошибка: {e}")

    st.markdown("---")
    with st.expander(f"📚 Справочник ASIN (категории / parent / вид / страна) — загружено: {len(dict_df)}", expanded=False):
        st.markdown("<div class='muted'>Колонки распознаются по названию: <code>asin</code>/<code>child</code>, "
                    "<code>parent</code>, <code>category</code>/<code>категория</code>, <code>subcategory</code>, "
                    "<code>type</code>/<code>вид</code>, <code>brand</code>, <code>market</code>/<code>страна</code> (US, BE…). "
                    "Лишние колонки игнорируются.</div>", unsafe_allow_html=True)
        s1, s2 = st.columns(2)
        up = s1.file_uploader("CSV / XLSX справочника", type=["csv", "xlsx"])
        gs_url = s2.text_input("…или ссылка на Google Sheet (доступ по ссылке)", placeholder="https://docs.google.com/spreadsheets/d/…")
        replace_mode = st.radio("Режим", ["Дополнить / обновить", "Заменить полностью"], horizontal=True)
        if st.button("📥 Загрузить справочник", type="primary"):
            try:
                if up is not None:
                    raw = pd.read_excel(up) if up.name.lower().endswith("xlsx") else pd.read_csv(up)
                elif gs_url.strip():
                    raw = pd.read_csv(gsheet_to_csv_url(gs_url.strip()))
                else:
                    raw = None
                if raw is None or raw.empty:
                    st.warning("Файл или ссылка не заданы")
                else:
                    nd = normalize_dict_df(raw)
                    if nd.empty:
                        st.error("Не нашёл колонку с ASIN")
                    else:
                        save_dictionary(nd, replace=(replace_mode == "Заменить полностью"))
                        st.success(f"Сохранено {len(nd)} строк · категорий: {nd['category'].replace('', np.nan).nunique()} · "
                                   f"parent: {nd['parent_asin'].replace('', np.nan).nunique()}")
                        st.rerun()
            except Exception as e:
                st.error(f"Ошибка загрузки: {e}")
        if not dict_df.empty:
            _dict_view = dict_df.rename(columns={"asin": "ASIN", "parent_asin": "Parent", "category": "Категория",
                                                 "subcategory": "Подкатегория", "product_type": "Вид",
                                                 "brand": "Бренд", "market": "Страна"})
            _dict_view["ASIN"] = [asin_url(a, m) for a, m in zip(_dict_view["ASIN"], _dict_view["Страна"])]
            st.dataframe(_dict_view, width="stretch", hide_index=True, height=260,
                         column_config={"ASIN": asin_link_config()})
            miss = [a for a in tracked if a not in dict_map]
            if miss:
                st.caption(f"Без записи в справочнике: {len(miss)} ASIN из списка отслеживания")

    with st.expander("📥 Загрузка ASIN — 📋 Портфель (Чайлд)", expanded=False):
        render_asin_manager("child")
    with st.expander("📥 Загрузка ASIN — 📋 Портфель (Парент)", expanded=False):
        render_asin_manager("parent")

    st.markdown("---")
    with st.expander("🔔 Telegram-уведомления (@RatingRadar_bot)", expanded=False):
        if not NOTIFIER_OK:
            st.error("Модуль notifier.py не найден или не импортируется")
        elif not notifier.BOT_TOKEN:
            st.warning("Не задан TELEGRAM_BOT_TOKEN — добавь его в Secrets приложения (или в .env локально)")
        else:
            st.session_state.setdefault("tg_notify_on", True)
            t1, t2, t3 = st.columns([1.4, 1.4, 2])
            st.session_state["tg_notify_on"] = t1.toggle("Слать после каждого прогона",
                                                         value=st.session_state["tg_notify_on"])
            try:
                subs = notifier.get_subscribers(active_only=False)
            except Exception as e:
                subs = pd.DataFrame()
                st.error(f"Не читаются подписчики: {e}")
            active_n = int(subs["active"].sum()) if not subs.empty else 0
            t2.metric("Подписчиков", f"{active_n}", delta=f"всего {len(subs)}", delta_color="off")
            t3.markdown(
                "<div style='margin-top:16px'>"
                "<a href='https://t.me/RatingRadar_bot' target='_blank' "
                "style='display:inline-block;background:#229ED9;color:#fff;padding:7px 16px;border-radius:999px;"
                "font-size:14px;font-weight:600;text-decoration:none'>✈️ Открыть @RatingRadar_bot</a>"
                "<div class='muted' style='margin-top:6px'>Подписка — <code>/start</code> в боте. "
                "Фильтры: <code>/kind</code>, <code>/country</code>, <code>/drop</code>, <code>/only_status</code>.</div>"
                "</div>", unsafe_allow_html=True)

            b1, b2, b3 = st.columns([1.2, 1.2, 2])
            if b1.button("📤 Отправить отчёт сейчас", key="tg_send_now"):
                try:
                    res = notifier.notify_portfolios(header="Rating Radar — отчёт по запросу",
                                                     silent_if_empty=False)
                    st.success(" · ".join(f"{k}: {v[0]} из {v[1]}" for k, v in res.items()))
                except Exception as e:
                    st.error(f"Ошибка: {e}")
            with st.expander("🩺 Диагностика бота", expanded=False):
                if st.button("Проверить связь", key="tg_diag"):
                    d = notifier.diagnose()
                    ok_token = d.get("bot_username")
                    if ok_token:
                        st.success(f"Бот на связи: @{ok_token} · токен {d['token_tail']}")
                    else:
                        st.error(f"Бот не отвечает. {d.get('error') or d.get('getMe')}")
                    if d.get("webhook_url"):
                        st.error(f"Установлен вебхук: {d['webhook_url']} — из-за него getUpdates не работает. "
                                 "Нажми «Снять вебхук» ниже.")
                    if d.get("getUpdates_error"):
                        st.error(f"getUpdates: {d['getUpdates_error']}")
                    st.write({
                        "токен виден": d.get("token_present"),
                        "DATABASE_URL виден": d.get("db_present"),
                        "offset": d.get("offset"),
                        "необработанных сообщений": d.get("pending"),
                        "они": d.get("pending_texts"),
                        "подписчиков в базе": d.get("subscribers"),
                    })
                d1, d2 = st.columns(2)
                if d1.button("Снять вебхук", key="tg_drop_wh"):
                    st.write(notifier.drop_webhook())
                if d2.button("Сбросить offset на 0", key="tg_reset_off",
                             help="Перечитать всю очередь Telegram с начала (последние 24ч)"):
                    notifier.reset_offset(0)
                    st.success("offset = 0, теперь нажми «Проверить новые команды»")

            if b1.button("🔄 Проверить новые команды", key="tg_poll"):
                try:
                    n = notifier.process_updates()
                    if n:
                        st.success(f"Обработано команд: {n}")
                        st.rerun()
                    else:
                        st.info("Новых команд нет. Если бот молчит — открой «Диагностика бота».")
                except Exception as e:
                    st.error(f"Ошибка: {e}")
            if b2.button("👁 Показать текст отчёта", key="tg_preview"):
                try:
                    al = notifier.build_alerts()
                    st.code(notifier.format_report(al, header="Rating Radar"), language="html")
                    st.caption(f"Алертов: {len(al)}")
                except Exception as e:
                    st.error(f"Ошибка: {e}")
            bc = b3.text_input("Разослать своё сообщение", key="tg_broadcast",
                               placeholder="текст всем подписчикам…")
            if bc.strip() and b3.button("Разослать", key="tg_bc_btn"):
                try:
                    ok_n, total = notifier.broadcast(bc.strip())
                    st.success(f"Разослано {ok_n} из {total}")
                except Exception as e:
                    st.error(f"Ошибка: {e}")

            st.markdown("---")
            st.markdown("**Второй бот — отчёты по конкурентам**")
            comp_tok = notifier.channel_token("comp")
            if not os.environ.get("TELEGRAM_BOT_TOKEN_COMP"):
                st.caption("Отдельный бот не настроен — отчёты по конкурентам уйдут в этот же канал. "
                           "Чтобы развести: создай бота у @BotFather и добавь его токен в Secrets "
                           "как TELEGRAM_BOT_TOKEN_COMP.")
            else:
                try:
                    csubs = notifier.get_subscribers(active_only=False, channel="comp")
                except Exception:
                    csubs = pd.DataFrame()
                cc1, cc2 = st.columns([1, 3])
                cc1.metric("Подписчиков", int(csubs["active"].sum()) if not csubs.empty else 0,
                           delta=f"всего {len(csubs)}", delta_color="off")
                cb1, cb2, cb3 = cc2.columns(3)
                if cb1.button("🔄 Проверить команды", key="tg_poll_comp", width="stretch"):
                    try:
                        n = notifier.process_updates(channel="comp")
                        st.success(f"Обработано команд: {n}")
                        st.rerun()
                    except Exception as e:
                        st.error(f"Ошибка: {e}")
                if cb2.button("🩺 Диагностика", key="tg_diag_comp", width="stretch"):
                    d = notifier.diagnose("comp")
                    if d.get("webhook_url"):
                        st.error(f"У бота установлен вебхук: {d['webhook_url']} — из-за него команды "
                                 "не читаются. Нажми «Снять вебхук».")
                    if d.get("getUpdates_error"):
                        st.error(f"getUpdates: {d['getUpdates_error']}")
                    st.write({"бот": d.get("bot_username"), "токен": d.get("token_tail"),
                              "вебхук": d.get("webhook_url") or "нет",
                              "необработанных": d.get("pending"), "они": d.get("pending_texts"),
                              "подписчиков": d.get("subscribers")})
                if cb3.button("🧹 Снять вебхук", key="tg_wh_comp", width="stretch",
                              help="Старый бот мог работать через webhook — тогда getUpdates не отдаёт команды"):
                    st.write(notifier.drop_webhook("comp"))
                    st.info("Теперь нажми «Проверить команды» и отправь боту /start ещё раз")
                if not csubs.empty:
                    st.dataframe(csubs[["username", "first_name", "active", "created_at"]]
                                 .rename(columns={"username": "Юзернейм", "first_name": "Имя",
                                                  "active": "Активен", "created_at": "Подписан"}),
                                 width="stretch", hide_index=True, height=180)
                else:
                    st.caption("Подписчиков нет — открой бота и отправь /start")

            st.markdown("---")
            if not subs.empty:
                show = subs.copy()
                for col, fmt_ in (("created_at", "%d.%m.%Y"), ("last_sent_at", "%d.%m %H:%M")):
                    if col in show.columns:
                        show[col] = pd.to_datetime(show[col], utc=True, errors="coerce").dt.strftime(fmt_)
                    else:
                        show[col] = "—"
                cols_map = {"username": "Юзернейм", "first_name": "Имя", "kinds": "Тип", "countries": "Страны",
                            "min_drop": "Порог ★", "only_status_change": "Только смена", "active": "Активен",
                            "created_at": "Подписан", "last_sent_at": "Последняя отправка"}
                have = [c for c in cols_map if c in show.columns]
                show = show[have].rename(columns=cols_map)
                st.dataframe(show, width="stretch", hide_index=True, height=220)
            else:
                st.caption("Подписчиков пока нет — открой бота и отправь /start")

    st.markdown("### История прогонов")
    runs = get_runs_history()
    if runs.empty:
        st.caption("Пусто")
    else:
        runs["started_at"] = pd.to_datetime(runs["started_at"], utc=True).dt.tz_convert(ZoneInfo(selected_tz))
        runs["finished_at"] = pd.to_datetime(runs["finished_at"], utc=True, errors="coerce").dt.tz_convert(ZoneInfo(selected_tz))
        runs["Длит., мин"] = ((runs["finished_at"] - runs["started_at"]).dt.total_seconds() / 60).round(1)
        runs["Успех, %"] = (runs["ok_count"].fillna(0) / runs["asin_count"].replace(0, np.nan) * 100).round(0)
        r1, r2 = st.columns([2, 3])
        with r1:
            fig = go.Figure()
            fig.add_trace(go.Bar(x=runs["started_at"], y=runs["asin_count"], name="ASIN", marker_color="#c7c7cc"))
            fig.add_trace(go.Bar(x=runs["started_at"], y=runs["ok_count"], name="Валидных", marker_color=PALETTE["ok"]))
            style_fig(fig, 260, barmode="overlay", legend=dict(orientation="h", y=-0.3))
            st.plotly_chart(fig, width="stretch")
        with r2:
            show = runs[["started_at", "status", "asin_count", "ok_count", "Успех, %", "Длит., мин"]].copy()
            show["started_at"] = show["started_at"].dt.strftime("%d.%m.%Y %H:%M")
            show.columns = [f"Старт ({tz_short})", "Статус", "ASIN", "Валидных", "Успех, %", "Длит., мин"]
            st.dataframe(show, width="stretch", hide_index=True, height=260)


# ---------- КАК ЭТО РАБОТАЕТ ----------
# ---------- АКТИВНОСТЬ ----------
@st.cache_data(ttl=300, show_spinner=False)
def _activity_data(days=60):
    """Входы и открытия разделов за период. Таблиц может ещё не быть —
    они создаются при первом входе, тогда отдаём пустые кадры."""
    out = {"logins": pd.DataFrame(columns=["email", "logged_in_at"]),
           "views": pd.DataFrame(columns=["email", "section", "viewed_at"]),
           "actions": pd.DataFrame(columns=["email", "action", "item_count", "created_at"]),
           "ever": set()}
    if not DATABASE_URL:
        return out
    try:
        conn = _conn()
        for key, sql in (
            ("logins", "SELECT email, logged_in_at FROM login_log "
                       "WHERE logged_in_at >= NOW() - (%s || ' days')::interval"),
            ("views", "SELECT email, section, viewed_at FROM page_views "
                      "WHERE viewed_at >= NOW() - (%s || ' days')::interval"),
            ("actions", "SELECT email, action, item_count, created_at FROM user_actions "
                        "WHERE created_at >= NOW() - (%s || ' days')::interval"),
        ):
            try:
                out[key] = pd.read_sql(sql, conn, params=(str(int(days)),))
            except Exception:
                conn.rollback()
        # команда = все, кто хоть раз заходил, за всё время
        for tbl in ("login_log", "page_views"):
            try:
                with conn.cursor() as cur:
                    cur.execute(f"SELECT DISTINCT lower(email) FROM {tbl}")
                    out["ever"] |= {r[0] for r in cur.fetchall() if r[0]}
            except Exception:
                conn.rollback()
        conn.close()
    except Exception:
        pass
    return out


def render_activity():
    h1, h2 = st.columns([5, 1])
    h1.markdown("### Активность дашборда")
    if h2.button("🔄 Обновить", key="act_refresh", width="stretch",
                 help="Иначе вкладка подтягивает свежее раз в 5 минут"):
        _activity_data.clear()
        st.rerun()
    tz = ZoneInfo("Europe/Kyiv")
    data = _activity_data(60)
    lg, vw, ac = data["logins"].copy(), data["views"].copy(), data["actions"].copy()
    if not ac.empty:
        ac["created_at"] = pd.to_datetime(ac["created_at"], utc=True).dt.tz_convert(tz)
        ac["email"] = ac["email"].str.lower()
    if not vw.empty:
        vw["email"] = vw["email"].str.lower()

    # вход = любое касание: и логин, и открытие раздела. Сессия Google живёт
    # долго, и человек может месяц не логиниться, но заходить каждый день.
    touch = pd.concat([
        lg.rename(columns={"logged_in_at": "ts"})[["email", "ts"]] if not lg.empty else None,
        vw.rename(columns={"viewed_at": "ts"})[["email", "ts"]] if not vw.empty else None,
    ]) if not (lg.empty and vw.empty) else pd.DataFrame(columns=["email", "ts"])

    # Команда собирается сама: все, кто хоть раз заходил. Вручную — только
    # добавить тех, кто ещё не заходил, или исключить тестовые аккаунты.
    team_raw = get_setting("team_emails", "") or ""
    excl_raw = get_setting("team_exclude", "") or ""
    team_extra = {e.strip().lower() for e in team_raw.split(",") if e.strip()}
    team_excl = {e.strip().lower() for e in excl_raw.split(",") if e.strip()}
    team_set = (set(data.get("ever", set())) | team_extra) - team_excl

    if touch.empty:
        st.info("Пока никто не заходил под Google-входом. Данные начнут копиться после "
                "первых входов — вкладка заполнится сама.")
    else:
        touch["ts"] = pd.to_datetime(touch["ts"], utc=True).dt.tz_convert(tz)
        touch["day"] = touch["ts"].dt.normalize()
        touch["email"] = touch["email"].str.lower()
        touch = touch[~touch["email"].isin(team_excl)]
        team = sorted(team_set | set(touch["email"]))
        n_team = max(1, len(team))

        today = pd.Timestamp.now(tz=tz).normalize()

        def _workdays(start, end):
            return [d for d in pd.date_range(start, end, freq="D") if d.weekday() < 5]

        def _score(start, end):
            """рабочие дни со входом у всей команды ÷ (рабочих дней × размер команды)"""
            wd = set(_workdays(start, end))
            hit = touch[touch["day"].isin(wd)].groupby("email")["day"].nunique()
            denom = len(wd) * n_team
            return (100 * hit.sum() / denom if denom else 0.0), int((hit > 0).sum()), len(wd)

        cur_pct, cur_users, cur_wd = _score(today - pd.Timedelta(days=6), today)
        prv_pct, prv_users, _ = _score(today - pd.Timedelta(days=13), today - pd.Timedelta(days=7))

        st.markdown("#### % для Scorecard — последние 7 дней")
        c1, c2, c3 = st.columns([1.2, 1.4, 1.4])
        c1.metric("Регулярность", f"{cur_pct:.0f}%", f"{cur_pct - prv_pct:+.0f} п.п. к прошлой неделе")
        c2.metric("Зашли", f"{cur_users} из {n_team}",
                  help=f"{(today - pd.Timedelta(days=6)):%d.%m} – {today:%d.%m}")
        avg_days = (touch[touch["day"] >= today - pd.Timedelta(days=6)]
                    .groupby("email")["day"].nunique().reindex(team, fill_value=0).mean())
        c3.metric("В среднем дней", f"{avg_days:.1f} из {cur_wd}")
        st.caption(f"7 дней до этого — {prv_pct:.0f}% ({prv_users} из {n_team} заходили). "
                   "% = рабочие дни со входом у всей команды ÷ (рабочих дней × размер команды). "
                   "100% — каждый заходил каждый рабочий день. "
                   + f"Команда — {n_team} чел.: все, кто хоть раз заходил"
                   + (f", плюс {len(team_extra)} добавлено вручную" if team_extra else "")
                   + (f", без {len(team_excl)} исключённых" if team_excl else "") + ".")

        period = st.radio("Период", [7, 14, 30, 60], index=1, horizontal=True,
                          format_func=lambda d: f"{d} дн.", key="act_period")
        cut = today - pd.Timedelta(days=period - 1)
        t_per = touch[touch["day"] >= cut]

        st.markdown("#### Кто пользуется")
        if t_per.empty:
            st.caption("За период входов не было.")
        else:
            by = t_per.groupby("email").agg(
                входов=("ts", "count"), дней=("day", "nunique"), последний=("ts", "max"))
            by = by.reindex(team).fillna({"входов": 0, "дней": 0})
            _vw_p = vw.copy()
            if not _vw_p.empty:
                _vw_p["viewed_at"] = pd.to_datetime(_vw_p["viewed_at"], utc=True).dt.tz_convert(tz)
                _vw_p = _vw_p[_vw_p["viewed_at"] >= cut]
            by["разделов"] = (_vw_p.groupby("email").size().reindex(by.index, fill_value=0)
                              if not _vw_p.empty else 0)
            _ac_p = ac[ac["created_at"] >= cut] if not ac.empty else ac
            by["правок"] = (_ac_p.groupby("email").size().reindex(by.index, fill_value=0)
                            if not _ac_p.empty else 0)
            by["Доля входов"] = (100 * by["входов"] / max(1, by["входов"].sum())).round(0)
            by["Активность"] = (100 * by["дней"] / period).round(0)
            by["Последний вход"] = by["последний"].apply(
                lambda t: t.strftime("%d.%m %H:%M") if pd.notnull(t) else "—")
            show = by.reset_index().rename(columns={"index": "Сотрудник", "email": "Сотрудник"})
            show = show[["Сотрудник", "входов", "дней", "Доля входов", "Активность",
                         "разделов", "правок", "Последний вход"]]
            show.columns = ["Сотрудник", "Входов", "Дней", "Доля входов, %", "Активность, %",
                            "Открыл разделов", "Правок", "Последний вход"]
            st.dataframe(show.sort_values("Входов", ascending=False), hide_index=True,
                         width="stretch")
            st.caption(f"За {period} дн., время киевское. «Доля входов» — какой процент всех "
                       "входов пришёлся на человека. «Активность» — в какой доле дней периода "
                       "он заходил хотя бы раз.")

        st.markdown("#### Какие разделы открывают")
        v_per = vw.copy()
        if not v_per.empty:
            v_per["viewed_at"] = pd.to_datetime(v_per["viewed_at"], utc=True).dt.tz_convert(tz)
            v_per = v_per[v_per["viewed_at"] >= cut]
        if v_per.empty:
            st.caption("Открытий разделов за период нет.")
        else:
            sec = (v_per.groupby("section").agg(открытий=("email", "count"),
                                                людей=("email", "nunique"),
                                                последний=("viewed_at", "max"))
                   .sort_values("открытий", ascending=False))
            fig = px.bar(sec.reset_index(), x="открытий", y="section", orientation="h",
                         text="открытий", color_discrete_sequence=[PALETTE["accent"]])
            fig.update_layout(height=max(220, 34 * len(sec)), margin=dict(l=10, r=10, t=10, b=10),
                              yaxis=dict(categoryorder="total ascending", title=None),
                              xaxis_title=None, plot_bgcolor="rgba(0,0,0,0)")
            st.plotly_chart(fig, width="stretch")
            st.dataframe(sec.reset_index().assign(
                последний=lambda d: d["последний"].dt.strftime("%d.%m %H:%M"))
                .rename(columns={"section": "Раздел", "открытий": "Открытий",
                                 "людей": "Людей", "последний": "Последний раз"}),
                hide_index=True, width="stretch")
        never = [x for x in SECTIONS if x not in set(v_per.get("section", []))
                 and x != "👥 Активность дашборда"]
        if never:
            st.caption("Ни разу не открывали за период — кандидаты на упрощение: "
                       + ", ".join(never))

        st.markdown("#### Кто вносит правки")
        if ac.empty or ac[ac["created_at"] >= cut].empty:
            st.caption(f"За {period} дн. правок не было. Просмотр без правок — «посмотрел», "
                       "правка — «работает с данными».")
        else:
            a_per = ac[ac["created_at"] >= cut]
            ed = (a_per.groupby(["email", "action"])
                  .agg(раз=("action", "count"), позиций=("item_count", "sum"),
                       последняя=("created_at", "max"))
                  .reset_index().sort_values(["email", "раз"], ascending=[True, False]))
            ed["последняя"] = ed["последняя"].dt.strftime("%d.%m %H:%M")
            ed.columns = ["Сотрудник", "Действие", "Раз", "Позиций", "Последний раз"]
            st.dataframe(ed, hide_index=True, width="stretch")
            st.caption("Действия: добавление и удаление позиций, смена страны, категории, "
                       "загрузка конкурентов, запуски сбора.")

        st.markdown("#### Регулярность по неделям")
        weeks = []
        for k in range(7, -1, -1):
            w_end = today - pd.Timedelta(days=today.weekday()) - pd.Timedelta(weeks=k) + pd.Timedelta(days=6)
            w_start = w_end - pd.Timedelta(days=6)
            w_end_eff = min(w_end, today)
            if w_end_eff < w_start:
                continue
            pct, users, wdn = _score(w_start, w_end_eff)
            if wdn:
                _wd = {d for d in pd.date_range(w_start, w_end_eff, freq="D") if d.weekday() < 5}
                hit_days = int(touch[touch["day"].isin(_wd)].groupby("email")["day"].nunique().sum())
                weeks.append({"Неделя": f"{w_start:%d.%m}–{(w_start + pd.Timedelta(days=6)):%d.%m}",
                              "%": round(pct), "Зашли": users,
                              "Дней со входом": hit_days, "Рабочих дней": wdn})
        if weeks:
            wdf = pd.DataFrame(weeks)
            fig2 = px.bar(wdf, x="Неделя", y="%", text="%",
                          color_discrete_sequence=[PALETTE["ok"]])
            fig2.update_layout(height=260, margin=dict(l=10, r=10, t=10, b=10),
                               yaxis=dict(range=[0, 105], title=None), xaxis_title=None,
                               plot_bgcolor="rgba(0,0,0,0)")
            st.plotly_chart(fig2, width="stretch")
            st.caption(f"Неделя — с понедельника, считаются рабочие дни. Команда — {n_team} чел. "
                       "Текущая неделя — по прошедшим рабочим дням.")
            st.markdown("#### % для Scorecard по неделям")
            wt = pd.DataFrame(weeks)
            st.dataframe(wt.iloc[::-1].rename(columns={"%": "% для Scorecard",
                                                       "Зашли": "Людей зашло"}),
                         hide_index=True, width="stretch")

        st.markdown("#### Входы по дням, 14 дней")
        d14 = touch[touch["day"] >= today - pd.Timedelta(days=13)]
        daily = (d14.groupby("day")["email"].nunique()
                 .reindex(pd.date_range(today - pd.Timedelta(days=13), today, freq="D", tz=tz),
                          fill_value=0))
        ddf = pd.DataFrame({"День": [d.strftime("%d.%m %a") for d in daily.index],
                            "Людей": daily.values})
        fig3 = px.bar(ddf, x="День", y="Людей", text="Людей",
                      color_discrete_sequence=[PALETTE["accent"]])
        fig3.update_layout(height=240, margin=dict(l=10, r=10, t=10, b=10),
                           xaxis_title=None, yaxis_title=None, plot_bgcolor="rgba(0,0,0,0)")
        st.plotly_chart(fig3, width="stretch")

    with st.expander("⚙️ Команда — настраивать необязательно", expanded=False):
        st.caption("Команда собирается автоматически: все, кто хоть раз входил. "
                   "Трогать это нужно только в двух случаях.")
        tc1, tc2 = st.columns(2)
        new_team = tc1.text_area(
            "Добавить тех, кто ещё не заходил", value=team_raw, height=80, key="team_emails_input",
            placeholder="olena@maximumstores.online, ...",
            help="Чтобы процент показал, что человек дашбордом не пользуется")
        new_excl = tc2.text_area(
            "Не учитывать", value=excl_raw, height=80, key="team_excl_input",
            placeholder="тестовый аккаунт, разработчик…",
            help="Например, свой аккаунт разработчика — чтобы не завышать регулярность")
        if st.button("Сохранить", key="team_save"):
            set_setting("team_emails", new_team.strip())
            set_setting("team_exclude", new_excl.strip())
            st.cache_data.clear()
            st.success("Сохранено")
            st.rerun()


if nav == "👥 Активность дашборда":
    render_activity()

if nav == "ℹ️ Как это работает":
    st.markdown(
        """
<style>
.hw h2 { font-size:22px; font-weight:700; margin:22px 0 8px; letter-spacing:-.02em; }
.hw h3 { font-size:15px; font-weight:650; margin:14px 0 6px; }
.hw p, .hw li { font-size:14px; line-height:1.5; color:#1d1d1f; }
.hw .grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(300px,1fr)); gap:14px; margin:8px 0 6px; }
.hw .card { background:#fff; border:1px solid #e5e5ea; border-radius:12px; padding:14px 16px; }
.hw .card .t { font-weight:650; font-size:14px; margin-bottom:6px; }
.hw .card .d { font-size:13px; color:#3a3a3c; line-height:1.45; }
.hw code { background:#f2f2f7; padding:1px 6px; border-radius:4px; font-size:12.5px; }
.hw .flow { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin:8px 0 14px; }
.hw .step { background:#fff; border:1px solid #e5e5ea; border-radius:999px; padding:6px 14px; font-size:13px; font-weight:600; }
.hw .arr { color:#8e8e93; }
.hw table { border-collapse:collapse; font-size:13px; margin:6px 0 10px; }
.hw th, .hw td { border-bottom:1px solid #e5e5ea; padding:6px 12px; text-align:left; vertical-align:top; }
.hw th { color:#6e6e73; font-weight:600; background:#f5f5f7; }
.hw .b { display:inline-block; padding:1px 9px; border-radius:999px; color:#fff; font-size:12px; font-weight:600; }
.hw .note { background:#fff8e1; border:1px solid #ffe082; border-radius:10px; padding:10px 14px; font-size:13px; margin:10px 0; }
.hw .ok { background:#e8f5e9; border:1px solid #a5d6a7; border-radius:10px; padding:10px 14px; font-size:13px; margin:10px 0; }
</style>
<div class="hw">

<h2>Что это</h2>
<p><b>Merino Ratings</b> (раньше Rating Radar) — мониторинг индивидуальных рейтингов чайлд-ASIN. На основных маркетплейсах рейтинг чайлда скрыт под парентом, поэтому радар снимает его с витрины напрямую и копит историю по дням: рейтинг, число оценок, распределение звёзд, BSR. На этой истории строятся статусы, динамика, детектор бота возвратов и прогноз.</p>

<h2>Как идёт сбор</h2>
<div class="flow">
  <span class="step">1. Список ASIN</span><span class="arr">→</span>
  <span class="step">2. Страна из справочника</span><span class="arr">→</span>
  <span class="step">3. Витрина Amazon</span><span class="arr">→</span>
  <span class="step">4. Парсинг метрик</span><span class="arr">→</span>
  <span class="step">5. База (история)</span><span class="arr">→</span>
  <span class="step">6. Дашборд</span>
</div>
<div class="grid">
  <div class="card"><div class="t">Когда</div><div class="d">Автосбор раз в сутки в заданное время (по умолчанию 13:00 Киев, вкладка «Сбор и управление») — либо вручную кнопкой «Запустить прогон». Отдельно — «Точечная проверка» для нескольких позиций и «Обновить выбранные» из таблицы портфеля.</div></div>
  <div class="card"><div class="t">Откуда</div><div class="d">Если у ASIN в справочнике стоит страна (например <code>US</code>) — коллектор идёт на <code>amazon.com</code>. Если страны нет — каскад <code>amazon.com.be → amazon.nl</code> (там чайлды показываются отдельно). Если и там пусто — фолбэк по письменным ревью, помечается как «неполные данные».</div></div>
  <div class="card"><div class="t">Что снимается</div><div class="d">Рейтинг (0.1), число оценок, гистограмма звёзд в %, BSR, фото. Каждый замер пишется отдельной строкой — ничего не перезаписывается, история сохраняется полностью.</div></div>
</div>

<h2>Как добавить свои ASIN и конкурентов (по шагам)</h2>
<div class="note"><b>Главное:</b> рейтинг есть только у <b>чайлдов</b>. Парент (ASIN, под которым собраны цвета/размеры) данных не даёт — открой «Подтянуть чайлдов из паренты» и добавь нужные варианты.</div>
<ol>
  <li><b>Свой ASIN</b> — «⚙️ Сбор и управление» → блок «Чайлды» → «➕ Добавить ASIN». Можно ссылку целиком, например <code>https://www.amazon.de/…/dp/B0XXXXXXXX</code> — страна определится по домену (amazon.de = DE). Или <code>B0XXXXXXXX:DE</code>.</li>
  <li><b>Конкуренты и наш ASIN в одной группе</b> — вкладка «🥊 Конкуренты» → «📥 Добавить конкурентов» → выбрать страну и группу → в <b>одно поле</b> вставить и конкурентов, и свой ASIN → «🔍 Разобрать пачку» → «➕ добавить». Отдельного места для «нашего» нет: наш/чужой определяется по бренду (Merino.tech = наш, 🔵).</li>
  <li><b>Бренды</b> подтягиваются сами сразу после добавления (несколько секунд). Если у какой-то позиции бренд пустой — проверь, что ASIN существует в этой стране.</li>
  <li><b>Telegram-отчёты</b> по группе приходят в бот страны (кнопка «✈️ Отчёты по DE» на вкладке «Конкуренты»). Один раз нажми в боте <code>/start</code>, иначе сообщения не придут. Отчёты — в 09:00 и 17:00 по Киеву; конкурент попадает в «сильнейшего» от 20 отзывов.</li>
</ol>

<h2>Статусы и цвета</h2>
<p>Пороги — по логике Amazon, одинаковые во всех вкладках:</p>
<table>
<tr><th>Статус</th><th>Рейтинг</th><th>Что значит</th></tr>
<tr><td><span class="b" style="background:#1f8a4c">ОК</span></td><td>≥ 4.5</td><td>Норма, ничего не делаем</td></tr>
<tr><td><span class="b" style="background:#c77800">Внимание</span></td><td>4.3 – 4.4</td><td>Рейтинг начал проседать, смотрим на негатив и запас</td></tr>
<tr><td><span class="b" style="background:#d13438">Риск</span></td><td>≤ 4.2</td><td>Красная зона, нужны меры</td></tr>
<tr><td><span class="b" style="background:#8e8e93">Нет данных</span></td><td>—</td><td>Витрина не отдала рейтинг (нет оценок, вариация, капча)</td></tr>
</table>
<h3>Дополнительные показатели</h3>
<ul>
  <li><b>1–2★ %</b> — доля единиц и двоек из гистограммы. Подсветка: &gt; 8% жёлтая, &gt; 15% красная.</li>
  <li><b>Запас (до 4.0)</b> — сколько единичных оценок выдержит рейтинг, прежде чем упадёт к 4.0. Формула: <code>оценок × (рейтинг − 4.0) / 3</code>. Чем меньше — тем уязвимее позиция.</li>
  <li><b>Δ★ / Δ отз.</b> — изменение к предыдущему замеру.</li>
  <li><b>Тренд</b> — ↓ если негатив &gt; 20% или рейтинг &lt; 4.2; ↑ если негатив &lt; 8% и рейтинг ≥ 4.5.</li>
</ul>

<h2>Фильтры и группировка</h2>
<p>Панель сверху действует на все вкладки сразу: ASIN, категория, parent, страна, статус, тумблер «Только США», часовой пояс, период истории. <b>«Группировать по»</b> включает разрез по категории / подкатегории / виду / parent / бренду / стране — появляется сводка по группам в портфеле, заголовки групп в таблице по дням, разрез по группам в аналитике и в боте.</p>

<h2>Справочник</h2>
<p>Группы и страны берутся из spr (Google Sheet или CSV/XLSX), загрузка во вкладке «Сбор и управление» → «Справочник». Колонки распознаются по названию:</p>
<table>
<tr><th>В радаре</th><th>Колонка в spr</th></tr>
<tr><td>Категория</td><td><code>Category+parent</code> (или <code>категория</code>, <code>category</code>)</td></tr>
<tr><td>Подкатегория</td><td><code>Parent group</code> (или <code>subcategory</code>)</td></tr>
<tr><td>Вид</td><td><code>тип</code> / <code>type</code> / <code>вид</code></td></tr>
<tr><td>Parent</td><td><code>Parent ASIN</code></td></tr>
<tr><td>Страна</td><td><code>market</code> / <code>country</code> / <code>страна</code> — US, BE, NL, DE, UK, FR, IT, ES</td></tr>
</table>
<p>Строки с пометкой в «Архив» пропускаются. Режим «дополнить» обновляет существующие записи и добавляет новые, «заменить» — стирает справочник и грузит заново.</p>

<h2>Вкладки</h2>
<div class="grid">
  <div class="card"><div class="t">📋 Портфель</div><div class="d">Текущее состояние каждой позиции: статус, рейтинг, оценки, дельты, негатив, запас, BSR. Галочки → массовое обновление или удаление. Вид «Карточки» — то же с фото. Выгрузка CSV.</div></div>
  <div class="card"><div class="t">📅 Динамика по дням</div><div class="d">Таблица ASIN × даты, как в гугл-шите: Rating / BSR / Reviews / 1–2★. Рейтинг закрашен по статусу, зелёные Reviews — выросли, красный BSR — просел на 15%+. Шаг день или неделя, сортировка по падению за период. Выгрузка в Excel с цветами.</div></div>
  <div class="card"><div class="t">📊 Аналитика</div><div class="d">Портфель целиком: распределение по статусам, средний рейтинг и % риска по дням, рейтинг × оценки (кто крупный и падает), топ по негативу, самый тонкий запас, разрез по странам и группам, тепловая карта Δ рейтинга, прирост оценок.</div></div>
  <div class="card"><div class="t">🤖 Бот возвратов</div><div class="d">Детектор ИИ-бота возвратов Amazon — см. ниже.</div></div>
  <div class="card"><div class="t">📈 Прогноз</div><div class="d">Линейный тренд по истории ASIN: рейтинг и оценки на 7–90 дней вперёд, 95% интервал, «дней до 4.2», скорость оценок в день, гистограмма звёзд. Сводный прогноз по портфелю на +30 дней — кто пробьёт красную зону.</div></div>
  <div class="card"><div class="t">⚙️ Сбор и управление</div><div class="d">Ручной прогон, автосбор, точечная проверка, справочник, список ASIN (добавление с проверкой дублей, редактирование, очистка), история прогонов.</div></div>
</div>

<h2>Детектор бота возвратов</h2>
<p><b>Гипотеза.</b> Новый ИИ-бот Amazon при возврате просит покупателя поставить оценку без текста. Такие оценки — в основном 1–2★. На витрине это выглядит так: <b>рейтинг падает, а число оценок почти не растёт</b>. Обычный негативный отзыв двигает обе цифры; бот двигает только рейтинг.</p>
<h3>Что считаем между двумя замерами</h3>
<ul>
  <li><b>Новых оценок</b> = оценок сейчас − оценок в прошлый раз.</li>
  <li><b>Входящий рейтинг</b> = средний балл именно новых оценок: <code>(R₂·N₂ − R₁·N₁) / (N₂ − N₁)</code>. Если по портфелю он ниже ~3 — заходит негатив.</li>
  <li><b>Новых 1–2★</b> ≈ Δ(% негатива × оценок) — сколько единиц/двоек добавилось.</li>
  <li><b>Аномалия</b> = рейтинг упал на ≥ порог (по умолчанию 0.1) <u>и</u> оценок прибавилось меньше порога % от базы (по умолчанию 0.5%). Оба порога настраиваются.</li>
</ul>
<h3>Что показываем</h3>
<ul>
  <li>KPI «до / после» даты внедрения (по умолчанию 20.08.2026): новых оценок, из них негатив, доля негатива во входящих, входящий рейтинг, число аномалий.</li>
  <li>Прирост оценок и негатива по дням/неделям с линией внедрения; входящий рейтинг и аномалии по периодам.</li>
  <li>Карта аномалий: каждая точка — замер ASIN, ось X прирост оценок %, ось Y Δ рейтинга; красная зона — «упал без роста».</li>
  <li>Таблица аномалий с CSV; разрез по группам и по ASIN до/после.</li>
</ul>
<div class="note"><b>Оговорка про точность.</b> Витринный рейтинг округлён до 0.1, гистограмма — до 1%. На большой базе (тысячи оценок) падение на 0.1 при +2 оценках математически означает, что реальный рейтинг был у границы округления — поэтому «входящий рейтинг» и «новых 1–2★» это оценка, не точный счёт. Сигнал надёжный на уровне портфеля и категорий, на уровне одного крупного ASIN — смотрим серию замеров, не один. Чем чаще сбор — тем точнее.</div>

<h2>Алерты в Telegram</h2>
<p>Бот <a href="https://t.me/RatingRadar_bot" target="_blank"><b>@RatingRadar_bot</b></a> — подписка командой <code>/start</code>.
После каждого сбора присылает: смену цвета листинга, падение рейтинга и аномалии бота возвратов.
Настройки подписки прямо в чате: <code>/kind child|parent|all</code>, <code>/country US,BE</code>,
<code>/drop 0.1</code> (порог падения), <code>/only_status on</code> (только смена цвета),
<code>/report</code> (отчёт по запросу), <code>/status</code> (мои настройки и сводка), <code>/stop</code>.</p>

<h2>Типовой сценарий</h2>
<ol>
  <li>Загрузить spr → включить «Группировать по: Категория».</li>
  <li>Добавить US-ASIN пачкой (страна US) → запустить прогон.</li>
  <li>Через несколько дней: «Портфель» — кто ушёл в жёлтую/красную зону; «Динамика» — где именно упало; «Бот возвратов» — вырос ли негатив после внедрения и в каких категориях.</li>
  <li>«Прогноз» — кому осталось меньше всего дней до 4.2, туда усилия в первую очередь.</li>
</ol>
<div class="ok"><b>Ограничение источника.</b> Официальный API Amazon отдаёт только текстовые отзывы, не оценки — поэтому всё берётся с витрины через скрейпинг. Это же причина, почему иногда встречается «Нет данных»: капча, вариация, временная недоступность. Такие позиции подхватятся на следующем прогоне.</div>

</div>
""",
        unsafe_allow_html=True,
    )

_perf_snapshot()

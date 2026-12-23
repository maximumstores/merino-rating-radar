"""Каталог наших ASIN для раздела «Рейтинги» в Merino Ratings.

Откуда список: витрина хаба `ratings_mart.asins` в BigQuery (копия листингов DataDoe; правила — репозиторий hub,
docs/ratings-mart.md). В DataDoe напрямую не ходим. Строка каталога = рынок × ASIN: один и тот же ASIN продаётся
в нескольких странах, и рейтинг у него в каждой свой.

Старые таблицы Rating Radar (asin_metrics, asin_latest) держат одну строку на ASIN без страны, поэтому замеры
каталога пишутся отдельно — в rating_daily, по одной строке на рынок × ASIN × день. Старые разделы и другие
инструменты (Listings, PPC Scorecard) это не затрагивает.

Что собирать, задаёт RADAR_CATALOG_MARKETS: пусто — каталог выключен; «UK,DE» — только эти рынки; «ALL» — все.
"""
import json
import re
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import psycopg2
import requests
from psycopg2 import extras

MART = os.environ.get("RATINGS_MART", "ratings_mart.asins")
BQ_LOCATION = os.environ.get("RATINGS_MART_LOCATION", "EU")
MIN_RATIO = float(os.environ.get("CATALOG_MIN_RATIO", "0.5"))  # новый снимок не меньше половины прошлого
TZ = os.environ.get("RADAR_TZ", "Europe/Kyiv")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS catalog_asins (
    market      TEXT NOT NULL,
    asin        TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'child',
    parent_asin TEXT,
    title       TEXT,
    image_url   TEXT,
    stores      TEXT,
    store_count INTEGER,
    status      TEXT,
    active      BOOLEAN NOT NULL DEFAULT FALSE,
    first_seen  DATE NOT NULL DEFAULT CURRENT_DATE,
    synced_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    gone_at     TIMESTAMPTZ,
    PRIMARY KEY (market, asin)
);
CREATE INDEX IF NOT EXISTS idx_catalog_parent ON catalog_asins (market, parent_asin);

CREATE TABLE IF NOT EXISTS rating_daily (
    market         TEXT NOT NULL,
    asin           TEXT NOT NULL,
    d              DATE NOT NULL,
    rating         NUMERIC(3,2),
    review_count   INTEGER,
    histogram_json JSONB,
    bsr_num        INTEGER,
    bsr            TEXT,
    price          TEXT,
    list_price     TEXT,
    coupon         BOOLEAN,
    source         TEXT,
    note           TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (market, asin, d)
);
CREATE INDEX IF NOT EXISTS idx_rating_daily_d ON rating_daily (d);
-- плашки Amazon на день замера: «часто возвращают», Amazon's Choice, скидка, акция, наличие
ALTER TABLE rating_daily ADD COLUMN IF NOT EXISTS often_returned BOOLEAN;
ALTER TABLE rating_daily ADD COLUMN IF NOT EXISTS amazon_choice BOOLEAN;
ALTER TABLE rating_daily ADD COLUMN IF NOT EXISTS discount TEXT;
ALTER TABLE rating_daily ADD COLUMN IF NOT EXISTS deal_info TEXT;
ALTER TABLE rating_daily ADD COLUMN IF NOT EXISTS availability TEXT;
-- место и название подкатегории — рядом с общим BSR
ALTER TABLE rating_daily ADD COLUMN IF NOT EXISTS bsr_sub INTEGER;
ALTER TABLE rating_daily ADD COLUMN IF NOT EXISTS bsr_sub_name TEXT;
"""


def _conn():
    return psycopg2.connect(os.environ["DATABASE_URL"])


def ensure_schema():
    with _conn() as c, c.cursor() as cur:
        cur.execute(SCHEMA_SQL)


def markets_setting():
    """None — каталог выключен; 'ALL' — все рынки; иначе множество кодов."""
    raw = (os.environ.get("RADAR_CATALOG_MARKETS") or "").strip().upper()
    if not raw:
        return None
    if raw == "ALL":
        return "ALL"
    return {m.strip() for m in raw.split(",") if m.strip()}


# ---------------------------------------------------------------- чтение витрины
def _meta(path):
    r = requests.get(f"http://metadata.google.internal/computeMetadata/v1/{path}",
                     headers={"Metadata-Flavor": "Google"}, timeout=5)
    r.raise_for_status()
    return r.text


def fetch_mart(http=requests):
    """Все строки витрины списком dict. Токен и проект — у сервера метаданных Google, ключей нет."""
    token = json.loads(_meta("instance/service-accounts/default/token"))["access_token"]
    project = _meta("project/project-id")
    head = {"Authorization": f"Bearer {token}"}
    base = f"https://bigquery.googleapis.com/bigquery/v2/projects/{project}"
    sql = (f"SELECT market, asin, parent_asin, title, image_url, stores, store_count, status, active "
           f"FROM `{project}.{MART}`")
    r = http.post(f"{base}/queries", headers=head, timeout=120,
                  json={"query": sql, "useLegacySql": False, "location": BQ_LOCATION,
                        "timeoutMs": 90000, "maxResults": 10000})
    r.raise_for_status()
    body = r.json()
    if not body.get("jobComplete"):
        raise RuntimeError("BigQuery не успел ответить за 90 секунд")
    return _read_pages(body, base, head, http)


def _read_pages(body, base, head, http):
    names = [f["name"] for f in body["schema"]["fields"]]
    out = [_row(names, r) for r in body.get("rows", [])]
    job = body.get("jobReference", {})
    token = body.get("pageToken")
    while token:
        r = http.get(f"{base}/queries/{job['jobId']}", headers=head, timeout=120,
                     params={"pageToken": token, "location": job.get("location", BQ_LOCATION), "maxResults": 10000})
        r.raise_for_status()
        page = r.json()
        out += [_row(names, x) for x in page.get("rows", [])]
        token = page.get("pageToken")
    return out


def _row(names, r):
    d = {n: c.get("v") for n, c in zip(names, r["f"])}
    d["active"] = str(d.get("active")).lower() == "true"
    d["store_count"] = int(d["store_count"]) if d.get("store_count") not in (None, "") else None
    return d


# ---------------------------------------------------------------- загрузка в базу
def clean_rows(rows):
    """Только строки с рынком и 10-значным ASIN; ключ (рынок, ASIN) без повторов."""
    out, seen = [], set()
    for r in rows:
        m = str(r.get("market") or "").strip().upper()
        a = str(r.get("asin") or "").strip().upper()
        if not m or len(a) != 10 or (m, a) in seen:
            continue
        seen.add((m, a))
        p = str(r.get("parent_asin") or "").strip().upper()
        out.append({**r, "market": m, "asin": a, "parent_asin": p if len(p) == 10 and p != a else None})
    return out


def parent_rows(children):
    """Паренты активных чайлдов: по строке на рынок × парент, магазины — объединение по детям."""
    acc = {}
    for r in children:
        if not r["active"] or not r["parent_asin"]:
            continue
        key = (r["market"], r["parent_asin"])
        stores = acc.setdefault(key, set())
        stores.update(s.strip() for s in str(r.get("stores") or "").split("·") if s.strip())
    return [{"market": m, "asin": a, "stores": " · ".join(sorted(s)) or None, "store_count": len(s) or None}
            for (m, a), s in sorted(acc.items())]


def sync(rows=None, force=False):
    """Обновляет catalog_asins из витрины. Возвращает словарь с числами; при подозрительно маленьком снимке
    ничего не меняет (прошлый каталог остаётся) и возвращает skipped."""
    ensure_schema()
    children = clean_rows(fetch_mart() if rows is None else rows)
    active = sum(1 for r in children if r["active"])
    with_parent = sum(1 for r in children if r["active"] and r["parent_asin"])
    with _conn() as c, c.cursor() as cur:
        cur.execute("SELECT count(*) FROM catalog_asins WHERE parent_asin IS NOT NULL AND active")
        before = cur.fetchone()[0]
        if not children or (not force and before and with_parent < before * MIN_RATIO):
            return {"skipped": True, "before": before, "active": active, "rows": len(children)}
        parents = parent_rows(children)
        # Часть парентов Amazon отдаёт в листингах своей строкой. Такая строка — парент (kind ниже), а не чайлд;
        # отдельную строку парента для неё не заводим.
        parent_keys = {(p["market"], p["asin"]) for p in parents}
        child_keys = {(r["market"], r["asin"]) for r in children}
        for r in children:
            r["kind"] = "parent" if (r["market"], r["asin"]) in parent_keys else "child"
        parents = [p for p in parents if (p["market"], p["asin"]) not in child_keys]
        extras.execute_values(cur, """
            INSERT INTO catalog_asins (market, asin, kind, parent_asin, title, image_url, stores, store_count, status, active, synced_at, gone_at)
            VALUES %s
            ON CONFLICT (market, asin) DO UPDATE SET
              kind = EXCLUDED.kind, parent_asin = EXCLUDED.parent_asin,
              title = COALESCE(EXCLUDED.title, catalog_asins.title),
              image_url = COALESCE(EXCLUDED.image_url, catalog_asins.image_url),
              stores = EXCLUDED.stores, store_count = EXCLUDED.store_count,
              status = EXCLUDED.status, active = EXCLUDED.active, synced_at = now(), gone_at = NULL""",
            [(r["market"], r["asin"], r["kind"], r["parent_asin"], r.get("title"), r.get("image_url"), r.get("stores"),
              r.get("store_count"), r.get("status"), r["active"]) for r in children]
            + [(p["market"], p["asin"], "parent", None, None, None, p["stores"], p["store_count"], "active", True)
               for p in parents],
            template="(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now(), NULL)", page_size=500)
        # чего в снимке больше нет — не удаляем (история остаётся), а снимаем со сбора
        keys = [(r["market"], r["asin"]) for r in children] + [(p["market"], p["asin"]) for p in parents]
        cur.execute("CREATE TEMP TABLE _cat_keys (market TEXT, asin TEXT) ON COMMIT DROP")
        extras.execute_values(cur, "INSERT INTO _cat_keys VALUES %s", keys, page_size=1000)
        cur.execute("""
            UPDATE catalog_asins c SET active = FALSE, gone_at = COALESCE(c.gone_at, now())
            WHERE NOT EXISTS (SELECT 1 FROM _cat_keys k WHERE k.market = c.market AND k.asin = c.asin)
              AND (c.active OR c.gone_at IS NULL)""")
        gone = cur.rowcount
    return {"skipped": False, "rows": len(children), "active": active,
            "parents": len(parent_keys), "gone": gone}


# ---------------------------------------------------------------- что собирать и куда писать
def targets():
    """[(asin, market)] активных чайлдов и парентов каталога по рынкам из RADAR_CATALOG_MARKETS."""
    want = markets_setting()
    if want is None:
        return []
    ensure_schema()
    with _conn() as c, c.cursor() as cur:
        if want == "ALL":
            cur.execute("SELECT asin, market FROM catalog_asins WHERE active ORDER BY market, asin")
        else:
            cur.execute("SELECT asin, market FROM catalog_asins WHERE active AND market = ANY(%s) ORDER BY market, asin",
                        (sorted(want),))
        return [(a, m) for a, m in cur.fetchall()]


def _bsr_int(v):
    try:
        from collector import bsr_to_int
        return bsr_to_int(v)
    except Exception:
        return None


def today():
    return datetime.now(ZoneInfo(TZ)).date()


def split_price(price):
    """'£22.94 with 6 percent savings' → ('£22.94', '-6%'). Обычная цена возвращается как есть."""
    p = str(price or "").strip()
    if not p:
        return None, None
    m = re.match(r"^(.*?\d)\s+with\s+(\d+)\s*(?:percent|%)", p, re.I)
    if m:
        return m.group(1).strip(), f"-{m.group(2)}%"
    return p, None


def save_daily(rows, keys, day=None):
    """Пишет замеры каталога: строка на рынок × ASIN × день. Повторный сбор в тот же день дополняет строку —
    пустое значение не затирает уже полученное. rows — как из check_asin_api, с полем _market."""
    day = day or today()
    vals = []
    for d in rows:
        m = d.get("_market")
        a = str(d.get("asin") or "").strip().upper()
        if not m or (a, m) not in keys:
            continue
        hist = d.get("hist") or None
        price, off = split_price(d.get("price"))
        vals.append((m, a, day, d.get("rating"), d.get("count"), json.dumps(hist) if hist else None,
                     _bsr_int(d.get("bsr")), d.get("bsr") or None, price,
                     d.get("list_price") or None, d.get("coupon"), d.get("source") or None,
                     (d.get("note") or None),
                     d.get("often_returned"), d.get("amazon_choice"), d.get("discount") or off,
                     d.get("deal_info") or None, d.get("availability") or None,
                     d.get("bsr_sub"), d.get("bsr_sub_name")))
    if not vals:
        return 0
    with _conn() as c, c.cursor() as cur:
        extras.execute_values(cur, """
            INSERT INTO rating_daily (market, asin, d, rating, review_count, histogram_json, bsr_num, bsr, price,
                                      list_price, coupon, source, note,
                                      often_returned, amazon_choice, discount, deal_info, availability,
                                      bsr_sub, bsr_sub_name)
            VALUES %s
            ON CONFLICT (market, asin, d) DO UPDATE SET
              rating = COALESCE(EXCLUDED.rating, rating_daily.rating),
              review_count = COALESCE(EXCLUDED.review_count, rating_daily.review_count),
              histogram_json = COALESCE(EXCLUDED.histogram_json, rating_daily.histogram_json),
              bsr_num = COALESCE(EXCLUDED.bsr_num, rating_daily.bsr_num),
              bsr = COALESCE(EXCLUDED.bsr, rating_daily.bsr),
              price = COALESCE(EXCLUDED.price, rating_daily.price),
              list_price = COALESCE(EXCLUDED.list_price, rating_daily.list_price),
              coupon = COALESCE(EXCLUDED.coupon, rating_daily.coupon),
              source = COALESCE(EXCLUDED.source, rating_daily.source),
              note = COALESCE(EXCLUDED.note, rating_daily.note),
              often_returned = COALESCE(EXCLUDED.often_returned, rating_daily.often_returned),
              amazon_choice = COALESCE(EXCLUDED.amazon_choice, rating_daily.amazon_choice),
              discount = COALESCE(EXCLUDED.discount, rating_daily.discount),
              deal_info = COALESCE(EXCLUDED.deal_info, rating_daily.deal_info),
              availability = COALESCE(EXCLUDED.availability, rating_daily.availability),
              bsr_sub = COALESCE(EXCLUDED.bsr_sub, rating_daily.bsr_sub),
              bsr_sub_name = COALESCE(EXCLUDED.bsr_sub_name, rating_daily.bsr_sub_name),
              created_at = now()""", vals, page_size=200)
    return len(vals)


if __name__ == "__main__":
    print(sync())

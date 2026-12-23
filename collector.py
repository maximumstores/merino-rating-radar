#!/usr/bin/env python3
"""Rating Radar: каскад BE->NL->reviews + авто-определение страны из ссылок (US, DE, UK, BE, NL и др.)."""

import json
import os
import re
import time
from urllib.parse import urlparse

import threading
from contextlib import contextmanager

import psycopg2
import requests
from psycopg2 import extras, pool
from bs4 import BeautifulSoup
from dotenv import load_dotenv

load_dotenv()

API_KEY = os.environ.get("SCRAPINGDOG_API_KEY", "")
DATABASE_URL = os.environ.get("DATABASE_URL", "")
SCRAPE_URL = "https://api.scrapingdog.com/scrape"
RETRIES = 5
TIMEOUT = 90
BSR_RETRIES = int(os.environ.get("BSR_RETRIES", "5"))   # доборы BSR/гистограммы, если не распарсились
# сколько раз переспрашивать API по своей стране: пустой ответ у Scrapingdog
# бывает и на третьем заходе, товар при этом на месте
API_MARKET_TRIES = int(os.environ.get("API_MARKET_TRIES", "4"))

DOMAIN_MARKETS = {
    "amazon.com": ("US", "https://www.amazon.com/dp/{asin}"),
    "amazon.ca": ("CA", "https://www.amazon.ca/dp/{asin}"),
    "amazon.com.mx": ("MX", "https://www.amazon.com.mx/dp/{asin}"),
    "amazon.com.br": ("BR", "https://www.amazon.com.br/dp/{asin}"),
    "amazon.com.be": ("BE", "https://www.amazon.com.be/dp/{asin}?language=en_GB"),
    "amazon.nl": ("NL", "https://www.amazon.nl/dp/{asin}?language=en_GB"),
    "amazon.de": ("DE", "https://www.amazon.de/dp/{asin}?language=en_GB"),
    "amazon.co.uk": ("UK", "https://www.amazon.co.uk/dp/{asin}"),
    "amazon.fr": ("FR", "https://www.amazon.fr/dp/{asin}"),
    "amazon.it": ("IT", "https://www.amazon.it/dp/{asin}"),
    "amazon.es": ("ES", "https://www.amazon.es/dp/{asin}"),
    "amazon.se": ("SE", "https://www.amazon.se/dp/{asin}?language=en_GB"),
    "amazon.pl": ("PL", "https://www.amazon.pl/dp/{asin}?language=en_GB"),
    "amazon.ie": ("IE", "https://www.amazon.ie/dp/{asin}"),
    "amazon.com.tr": ("TR", "https://www.amazon.com.tr/dp/{asin}"),
    "amazon.ae": ("AE", "https://www.amazon.ae/dp/{asin}"),
    "amazon.sa": ("SA", "https://www.amazon.sa/dp/{asin}?language=en_AE"),
    "amazon.eg": ("EG", "https://www.amazon.eg/dp/{asin}?language=en_AE"),
    "amazon.in": ("IN", "https://www.amazon.in/dp/{asin}"),
    "amazon.sg": ("SG", "https://www.amazon.sg/dp/{asin}"),
    "amazon.com.au": ("AU", "https://www.amazon.com.au/dp/{asin}"),
}
# порядок важен: сначала самые длинные домены, чтобы amazon.com не съел amazon.com.be
DOMAIN_ORDER = sorted(DOMAIN_MARKETS, key=len, reverse=True)
MARKET_DOMAIN_BY_CODE = {code: domain for domain, (code, _t) in DOMAIN_MARKETS.items()}

DEFAULT_MARKETS = [
    ("BE", "https://www.amazon.com.be/dp/{asin}?language=en_GB"),
    ("NL", "https://www.amazon.nl/dp/{asin}?language=en_GB"),
]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS asin_metrics (
    id SERIAL PRIMARY KEY,
    asin TEXT NOT NULL,
    source TEXT,
    rating NUMERIC(3,2),
    review_count INTEGER,
    histogram_json JSONB,
    image_url TEXT,
    bsr TEXT,
    note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS collection_runs (
    id SERIAL PRIMARY KEY,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    asin_count INTEGER,
    ok_count INTEGER,
    status TEXT DEFAULT 'running'
);

CREATE TABLE IF NOT EXISTS tracked_asins (
    asin TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'child',
    added_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def extract_asin(text: str) -> str:
    """Извлекает 10-значный чистый ASIN из текста или ссылки. Пустая строка, если не нашёл."""
    text = str(text).strip().upper()
    # 1) ссылка: ASIN стоит сразу после /dp/, /gp/product/, /product/ и т.п.
    m = re.search(r"/(?:DP|GP/PRODUCT|PRODUCT|GP/AW/D|ASIN)/(B[0-9A-Z]{9})(?![0-9A-Z])", text)
    if m:
        return m.group(1)
    # 2) отдельно стоящий токен: слова из названия товара («BETTWAESCHEGARNITUR») не подходят
    m = re.search(r"(?<![0-9A-Z])(B[0-9A-Z]{9})(?![0-9A-Z])", text)
    if m:
        return m.group(1)
    return ""


def extract_asin_and_market(text: str):
    """(clean_asin, market_code | None, url_template | None). Регистр ссылки не важен."""
    raw = str(text).strip()
    clean_asin = extract_asin(raw)
    if not clean_asin:
        return "", None, None

    low = raw.lower()

    # 1) прямая ссылка
    if low.startswith("http://") or low.startswith("https://"):
        try:
            host = urlparse(low).netloc.replace("www.", "")
            for domain in DOMAIN_ORDER:
                if host.endswith(domain):
                    code, tmpl = DOMAIN_MARKETS[domain]
                    return clean_asin, code, tmpl
        except Exception:
            pass

    # 2) суффикс вида B0XXXXXXXX:US
    if ":" in raw:
        tail = raw.rsplit(":", 1)[-1].strip().upper()
        for domain, (code, tmpl) in DOMAIN_MARKETS.items():
            if tail == code:
                return clean_asin, code, tmpl

    return clean_asin, None, None


# ---- пул соединений: при десятках потоков открывать коннект на каждую запись нельзя ----
_POOL = None
_POOL_LOCK = threading.Lock()
POOL_MAX = int(os.environ.get("DB_POOL_MAX", "10"))


def _get_pool():
    global _POOL
    if _POOL is None:
        with _POOL_LOCK:
            if _POOL is None:
                if not DATABASE_URL:
                    raise ValueError("DATABASE_URL не найден в .env")
                _POOL = pool.ThreadedConnectionPool(1, POOL_MAX, DATABASE_URL)
    return _POOL


@contextmanager
def db():
    """Соединение из пула. Возвращается обратно даже при ошибке."""
    p = _get_pool()
    conn = p.getconn()
    try:
        yield conn
    finally:
        try:
            p.putconn(conn)
        except Exception:
            pass


def get_db_connection():
    """Совместимость со старым кодом: отдельное соединение вне пула."""
    if not DATABASE_URL:
        raise ValueError("DATABASE_URL не найден в .env")
    return psycopg2.connect(DATABASE_URL)


def ensure_schema():
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)
            cur.execute("ALTER TABLE asin_metrics ADD COLUMN IF NOT EXISTS image_url TEXT;")
            cur.execute("ALTER TABLE asin_metrics ADD COLUMN IF NOT EXISTS bsr TEXT;")
            cur.execute("ALTER TABLE asin_metrics ADD COLUMN IF NOT EXISTS price TEXT;")
            cur.execute("ALTER TABLE asin_metrics ADD COLUMN IF NOT EXISTS bsr_num INTEGER;")
            # место и название подкатегории — рядом с общим BSR
            cur.execute("ALTER TABLE asin_metrics ADD COLUMN IF NOT EXISTS bsr_sub INTEGER;")
            cur.execute("ALTER TABLE asin_metrics ADD COLUMN IF NOT EXISTS bsr_sub_name TEXT;")
            # промо-признаки: API их отдаёт, в отчёте по конкурентам они важны
            cur.execute("ALTER TABLE asin_metrics ADD COLUMN IF NOT EXISTS coupon BOOLEAN;")
            cur.execute("ALTER TABLE asin_metrics ADD COLUMN IF NOT EXISTS prime_excl BOOLEAN;")
            # промо и цена «до»: в старом шите это были List Price / Discount / Deal
            cur.execute("ALTER TABLE asin_metrics ADD COLUMN IF NOT EXISTS list_price TEXT;")
            cur.execute("ALTER TABLE asin_metrics ADD COLUMN IF NOT EXISTS discount TEXT;")
            cur.execute("ALTER TABLE asin_metrics ADD COLUMN IF NOT EXISTS deal_info TEXT;")
            cur.execute("ALTER TABLE tracked_asins ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'child';")
            # индексы: без них выборка по ASIN и датам делает полный скан таблицы
            cur.execute("CREATE INDEX IF NOT EXISTS idx_metrics_asin_created "
                        "ON asin_metrics (asin, created_at DESC);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_metrics_created "
                        "ON asin_metrics (created_at DESC);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_runs_started "
                        "ON collection_runs (started_at DESC);")
        conn.commit()
    ensure_latest_table()


# ---------------------------------------------------------------- снимок «последнее по каждому ASIN»
# Дашборду для таблиц портфеля нужна одна строка на ASIN, а не 120 дней истории. Считаем её один раз
# при записи замера (только для затронутых ASIN) вместо пересчёта на каждый клик.
# Семантика ровно как у pandas groupby().last() / nth(-2) в app.build_calc_df:
#   - каждая колонка = последнее НЕпустое значение (coalesce-колонки уже без NULL),
#   - prev_* = рейтинг/отзывы предыдущего замера «как есть».
SNAPSHOT_DAYS = 365          # не меньше максимального «Периода истории» в дашборде
_SNAP_NULLABLE = ["source", "rating", "review_count", "histogram_json", "image_url",
                  "bsr", "bsr_num", "price", "note"]
_SNAP_ALWAYS = ["coupon", "prime_excl", "list_price", "discount", "deal_info"]
# время получения каждого «последнего непустого» значения: окно периода в дашборде короче года,
# и значение старше окна читатель обязан считать пустым (как делал расчёт по сырой истории)
_SNAP_TS = [f"ts_{c}" for c in _SNAP_NULLABLE]
_SNAP_COLS = (["asin"] + _SNAP_NULLABLE + _SNAP_ALWAYS + ["created_at"] + _SNAP_TS
              + ["prev_rating", "prev_review_count", "prev_created_at"])

LATEST_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS asin_latest (
    asin TEXT PRIMARY KEY,
    source TEXT, rating NUMERIC(3,2), review_count INTEGER, histogram_json JSONB,
    image_url TEXT, bsr TEXT, bsr_num INTEGER, price TEXT, note TEXT,
    coupon BOOLEAN, prime_excl BOOLEAN, list_price TEXT, discount TEXT, deal_info TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    ts_source TIMESTAMPTZ, ts_rating TIMESTAMPTZ, ts_review_count TIMESTAMPTZ, ts_histogram_json TIMESTAMPTZ,
    ts_image_url TIMESTAMPTZ, ts_bsr TIMESTAMPTZ, ts_bsr_num TIMESTAMPTZ, ts_price TIMESTAMPTZ, ts_note TIMESTAMPTZ,
    prev_rating NUMERIC(3,2), prev_review_count INTEGER, prev_created_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def ensure_latest_table():
    """Отдельное соединение и try: гонка CREATE TABLE между шардами не должна ронять сбор."""
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(LATEST_TABLE_SQL)
            conn.commit()
        return True
    except Exception:
        return False


def _latest_insert_sql(subset):
    agg = ",\n".join(
        [f"(array_agg({c} ORDER BY created_at DESC) FILTER (WHERE {c} IS NOT NULL))[1] AS {c}"
         for c in _SNAP_NULLABLE]
        + [f"(array_agg({c} ORDER BY created_at DESC))[1] AS {c}" for c in _SNAP_ALWAYS])
    ts_agg = ",\n".join(f"MAX(created_at) FILTER (WHERE {c} IS NOT NULL) AS ts_{c}" for c in _SNAP_NULLABLE)
    sel = ", ".join(f"l.{c}" for c in ["asin"] + _SNAP_NULLABLE + _SNAP_ALWAYS + ["created_at"] + _SNAP_TS)
    cols = ", ".join(_SNAP_COLS + ["updated_at"])
    upd = ", ".join(f"{c} = EXCLUDED.{c}" for c in _SNAP_COLS[1:] + ["updated_at"])
    return f"""
        WITH b AS (
            SELECT asin, source, rating, review_count, histogram_json, image_url, bsr, bsr_num, price, note,
                   COALESCE(coupon, FALSE) AS coupon, COALESCE(prime_excl, FALSE) AS prime_excl,
                   COALESCE(list_price, '') AS list_price, COALESCE(discount, '') AS discount,
                   COALESCE(deal_info, '') AS deal_info, created_at,
                   ROW_NUMBER() OVER (PARTITION BY asin ORDER BY created_at DESC) AS rn
            FROM asin_metrics
            WHERE asin NOT LIKE 'HTTP%%' AND LENGTH(asin) <= 10
              AND created_at >= NOW() - (%s || ' days')::interval
              {"AND asin = ANY(%s)" if subset else ""}
        )
        INSERT INTO asin_latest ({cols})
        SELECT {sel}, p.rating, p.review_count, p.created_at, NOW()
        FROM (SELECT asin, {agg}, {ts_agg}, MAX(created_at) AS created_at FROM b GROUP BY asin) l
        LEFT JOIN (SELECT asin, rating, review_count, created_at FROM b WHERE rn = 2) p USING (asin)
        ON CONFLICT (asin) DO UPDATE SET {upd};"""


def refresh_latest(asins=None):
    """Пересчитать снимок: для списка ASIN (после записи замера) или целиком (asins=None).
    Никогда не бросает исключение — запись замеров важнее снимка."""
    try:
        subset = asins is not None
        if subset:
            asins = sorted({extract_asin(a) for a in asins if a})
            asins = [a for a in asins if a]
            if not asins:
                return True
        ensure_latest_table()
        with db() as conn:
            with conn.cursor() as cur:
                if subset:
                    cur.execute("DELETE FROM asin_latest WHERE asin = ANY(%s)", (asins,))
                    cur.execute(_latest_insert_sql(True), (str(SNAPSHOT_DAYS), asins))
                else:
                    cur.execute("DELETE FROM asin_latest")
                    cur.execute(_latest_insert_sql(False), (str(SNAPSHOT_DAYS),))
            conn.commit()
        return True
    except Exception as e:
        print(f"[asin_latest] не обновился: {e}", flush=True)
        return False


def clean_db_trash():
    try:
        ensure_schema()
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM asin_metrics WHERE asin LIKE 'HTTP%' OR LENGTH(asin) > 10;")
            conn.commit()
    except Exception:
        pass


def delete_asin_completely(asin: str):
    clean = extract_asin(asin)
    if not clean:
        return
    ensure_schema()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM tracked_asins WHERE asin = %s", (clean,))
            cur.execute("DELETE FROM asin_metrics WHERE asin = %s", (clean,))
            cur.execute("DELETE FROM asin_latest WHERE asin = %s", (clean,))
        conn.commit()


def get_tracked_asins() -> list:
    ensure_schema()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT asin FROM tracked_asins ORDER BY asin")
            return [row[0] for row in cur.fetchall()]


def add_tracked_asins(asins: list, kind: str = "child"):
    ensure_schema()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            for raw in asins:
                clean_asin = extract_asin(raw)
                if clean_asin and len(clean_asin) == 10:
                    cur.execute(
                        "INSERT INTO tracked_asins (asin, kind) VALUES (%s, %s) "
                        "ON CONFLICT (asin) DO UPDATE SET kind = EXCLUDED.kind",
                        (clean_asin, kind),
                    )
        conn.commit()


def save_to_db(data: dict):
    clean_asin = extract_asin(data.get("asin", ""))
    if not clean_asin or len(clean_asin) != 10:
        return
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO asin_metrics
                    (asin, source, rating, review_count, histogram_json, image_url, bsr, bsr_num,
                     price, note, coupon, prime_excl, list_price, discount, deal_info, bsr_sub, bsr_sub_name)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    clean_asin,
                    data.get("source"),
                    data.get("rating"),
                    data.get("count"),
                    json.dumps(data.get("hist", {})),
                    data.get("image_url"),
                    data.get("bsr"),
                    bsr_to_int(data.get("bsr")),
                    data.get("price"),
                    data.get("note", ""),
                    data.get("coupon"),
                    data.get("prime_exclusive"),
                    data.get("list_price"),
                    data.get("discount"),
                    data.get("deal_info"),
                    data.get("bsr_sub"),
                    data.get("bsr_sub_name"),
                ),
            )
        conn.commit()
    refresh_latest([clean_asin])


def save_batch(rows: list) -> int:
    """Пишет пачку замеров одним запросом. rows — список dict как из check_asin."""
    clean = []
    for d in rows:
        a = extract_asin(d.get("asin", ""))
        if not a or len(a) != 10:
            continue
        clean.append((a, d.get("source"), d.get("rating"), d.get("count"),
                      json.dumps(d.get("hist", {})), d.get("image_url"),
                      d.get("bsr"), bsr_to_int(d.get("bsr")), d.get("price"), d.get("note", ""),
                      d.get("coupon"), d.get("prime_exclusive"),
                      d.get("list_price"), d.get("discount"), d.get("deal_info"),
                      d.get("bsr_sub"), d.get("bsr_sub_name")))
    if not clean:
        return 0
    with db() as conn:
        with conn.cursor() as cur:
            extras.execute_values(
                cur,
                "INSERT INTO asin_metrics "
                "(asin, source, rating, review_count, histogram_json, image_url, bsr, bsr_num, "
                "price, note, coupon, prime_excl, list_price, discount, deal_info, bsr_sub, bsr_sub_name) VALUES %s",
                clean, page_size=200)
        conn.commit()
    refresh_latest([row[0] for row in clean])
    return len(clean)


def start_run(asin_count: int) -> int:
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO collection_runs (asin_count, status) VALUES (%s, 'running') RETURNING id",
                (asin_count,),
            )
            run_id = cur.fetchone()[0]
        conn.commit()
    return run_id


def finish_run(run_id: int, ok_count: int, status: str = "done"):
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE collection_runs SET finished_at = now(), ok_count = %s, status = %s WHERE id = %s",
                (ok_count, status, run_id),
            )
        conn.commit()


def fetch(url: str) -> str:
    for attempt in range(1, RETRIES + 1):
        try:
            r = requests.get(
                SCRAPE_URL,
                params={"api_key": API_KEY, "url": url, "dynamic": "false"},
                timeout=TIMEOUT,
            )
            if r.status_code == 200 and len(r.text) > 5000:
                return r.text
        except requests.RequestException:
            pass
        time.sleep(2 * attempt)
    return None


def sanity_check(html: str) -> bool:
    low = html.lower()
    return not ("robot check" in low or "captcha" in low or "api-services-support@amazon" in low)


def in_variation(soup: BeautifulSoup) -> bool:
    """True, если на странице показан рейтинг паренты, а не конкретного чайлда.

    Признак: есть блок выбора вариаций (twister) и при этом рейтинг отдан на уровне
    родительской карточки. Тогда цифру брать нельзя — уходим на следующий маркет каскада.
    """
    try:
        twister = soup.select_one("#twister, #twisterContainer, #variation_size_name, #variation_color_name")
        if not twister:
            return False
        # На BE/NL у чайлда с собственными отзывами есть свой acrCustomerReviewText.
        own_reviews = soup.select_one("#acrCustomerReviewText")
        if own_reviews:
            digits = re.sub(r"[^\d]", "", own_reviews.get_text())
            if digits and int(digits) > 0:
                return False
        return True
    except Exception:
        return False


# Локализованные подписи блока с BSR. Ключевые слова можно дополнять через
# переменную окружения BSR_EXTRA_LABELS="слово1|слово2".
BSR_LABELS = {
    "US": ["best sellers rank", "amazon best sellers rank"],
    "CA": ["best sellers rank", "amazon best sellers rank", "classement des meilleures ventes"],
    "UK": ["best sellers rank", "amazon best sellers rank"],
    "BE": ["best sellers rank", "plaats in bestsellerlijst", "classement des meilleures ventes"],
    "NL": ["plaats in bestsellerlijst", "bestsellers-rang", "best sellers rank"],
    "DE": ["amazon bestseller-rang", "bestseller-rang", "amazon bestseller rang"],
    "FR": ["classement des meilleures ventes", "classement des meilleures ventes d'amazon"],
    "IT": ["posizione nella classifica bestseller", "posizione nella classifica"],
    "ES": ["clasificación en los más vendidos", "clasificacion en los mas vendidos"],
    "MX": ["clasificación en los más vendidos", "clasificacion en los mas vendidos"],
    "BR": ["ranking dos mais vendidos", "classificação nos mais vendidos"],
    "SE": ["försäljningsrankning", "rangordning för bästsäljare", "best sellers rank"],
    "PL": ["ranking bestsellerów", "pozycja w rankingu", "best sellers rank"],
    "TR": ["çok satanlar sıralaması", "best sellers rank"],
    "IE": ["best sellers rank"], "AE": ["best sellers rank"], "SA": ["best sellers rank"],
    "EG": ["best sellers rank"], "IN": ["best sellers rank"], "SG": ["best sellers rank"],
    "AU": ["best sellers rank"],
}
# «#123 in Category» на разных языках: перед номером и между номером и категорией
BSR_NUM_RE = re.compile(
    r"(?:#|nr\.?\s*|n°\s*|n\.\s*|nº\s*)\s*([0-9][0-9.,\s]{0,12})\s*"
    r"(?:in|en|dans|im|nella|nei|su)\s+([^#(\n\r]{2,45})", re.I)


# Amazon UK и FR пишут место без знака: «7,756 in Fashion», «4 873 en Mode». Такое число берём только
# сразу после подписи блока BSR — иначе под шаблон попадут «5 in stock» и другие числа со страницы.
BSR_PLAIN_RE = re.compile(
    r"(?<![\d.,#])(\d{1,3}(?:[.,\s]\d{3})+|\d{1,7})\s+(?:in|en|dans)\s+([^\W\d_][^#(\n\r]{1,44})", re.I)


def _bsr_near_label(text, labels):
    """'#7,756 Fashion' из текста, где есть подпись BSR, или None."""
    low = text.lower()
    m = BSR_NUM_RE.search(text)
    if not m:
        idx = min((i for i in (low.find(l) for l in labels) if i >= 0), default=-1)
        m = BSR_PLAIN_RE.search(text, idx, idx + 400) if idx >= 0 else None
    return f"#{m.group(1).strip()} {m.group(2).strip()[:35]}" if m else None


# Место в подкатегории стоит следом за общим: «#12,982 in Clothing (See Top 100…) #8 in Men's Base Layers»
_SUB_IN = r"(?:in|en|dans|im|nella|nei|su)"
_SUB_SIGN = r"(?:#|nr\.?|n[°º.])"
BSR_SUB_RE = re.compile(
    rf"(?<![\d.,])(\d{{1,3}}(?:[.,\u00a0\u202f ]\d{{3}})+|\d{{1,7}})\s+{_SUB_IN}\s+([^\W\d_][^\n\r(#;]{{1,58}}?)"
    rf"(?=\s*(?:$|[\n\r(#;])|\s+{_SUB_SIGN}\s*\d|\s+\d[\d.,]*\s+{_SUB_IN}\s)", re.I)


def pick_sub(pairs, main):
    """pairs — [(место, категория)] по порядку, main — общий BSR числом. Первая подкатегория или (None, None).
    Место в подкатегории не бывает хуже общего: такое число — не подкатегория, его не берём."""
    if main is None:
        return None, None
    rest = list(pairs)
    for i, (n, _name) in enumerate(rest):
        if n == main:
            del rest[i]
            break
    for n, name in rest:
        name = re.sub(r"\s+", " ", str(name or "")).strip(" ,.;:›>")[:60]
        if n and n <= main and name:
            return n, name
    return None, None


def sub_from_text(text, bsr, labels=None):
    """Место и название подкатегории из текста блока BSR. labels — искать только после подписи (страница целиком)."""
    text = str(text or "")
    if labels is not None:
        low = text.lower()
        idx = min((i for i in (low.find(l) for l in labels) if i >= 0), default=-1)
        if idx < 0:
            return None, None
        text = text[idx: idx + 600]
    text = re.sub(r"\([^)]*\)", "\n", text)      # «(See Top 100 in Fashion)» — ссылка, а не место
    pairs = [(_num(m.group(1)), m.group(2)) for m in BSR_SUB_RE.finditer(text)
             if "top" not in text[max(0, m.start() - 6):m.start()].lower()]
    return pick_sub(pairs, bsr_to_int(bsr))


def parse_sub_page(soup, bsr, market):
    """Подкатегория со страницы товара. Строки разделяем переносом: так название не слипается со следующей подписью."""
    labels = _labels_for(market)
    for sel in ("#SalesRank", "#detailBullets_feature_div", "#detailBulletsWrapper_feature_div",
                "#productDetails_detailBullets_sections1", "#productDetails_db_sections", "#prodDetails",
                "#detail_bullets_id", "table.prodDetTable"):
        for node in soup.select(sel):
            n, name = sub_from_text(node.get_text("\n", strip=True), bsr, labels)
            if n:
                return n, name
    return None, None


def parse_sub_json(obj, bsr):
    """Подкатегория из ответа API: список мест или строка характеристик."""
    raw = obj.get("bestsellers_rank") or obj.get("best_sellers_rank") or obj.get("bsr")
    if isinstance(raw, list) and any(isinstance(x, dict) for x in raw):
        n, name = pick_sub([(_num(x.get("rank")), x.get("category")) for x in raw if isinstance(x, dict)], bsr_to_int(bsr))
        if n:
            return n, name
    elif isinstance(raw, list):
        raw = "\n".join(str(x) for x in raw)
    if isinstance(raw, str):
        n, name = sub_from_text(raw, bsr)
        if n:
            return n, name
    text = _deep_search(obj, BSR_JSON_KEYS) or _value_search(obj.get("product_information", {}))
    return sub_from_text(text, bsr) if isinstance(text, str) else (None, None)


def _labels_for(market):
    extra = os.environ.get("BSR_EXTRA_LABELS", "")
    base = BSR_LABELS.get(market, []) + [l for ls in BSR_LABELS.values() for l in ls]
    if extra:
        base = [x.strip().lower() for x in extra.split("|") if x.strip()] + base
    seen, out = set(), []
    for l in base:
        if l not in seen:
            seen.add(l)
            out.append(l)
    return out


def parse_bsr_market(soup: BeautifulSoup, html: str, market: str = "BE"):
    """BSR с учётом языка страницы. Ищем локализованную подпись, потом номер рядом с ней."""
    labels = _labels_for(market)

    # 1) блоки, где Amazon обычно держит BSR
    for sel in ("#SalesRank", "#detailBullets_feature_div", "#detailBulletsWrapper_feature_div",
                "#productDetails_detailBullets_sections1", "#productDetails_db_sections",
                "#prodDetails", "#detail_bullets_id", "table.prodDetTable"):
        for node in soup.select(sel):
            text = node.get_text(" ", strip=True)
            low = text.lower()
            if not any(l in low for l in labels):
                continue
            found = _bsr_near_label(text, labels)
            if found:
                return found

    # 2) любой элемент списка, где встречается подпись
    for li in soup.select("li, tr, span.a-list-item"):
        text = li.get_text(" ", strip=True)
        if len(text) > 400:
            continue
        low = text.lower()
        if not any(l in low for l in labels):
            continue
        found = _bsr_near_label(text, labels)
        if found:
            return found

    # 3) последний шанс — по всему html рядом с подписью
    low_html = html.lower()
    for l in labels:
        idx = low_html.find(l)
        if idx == -1:
            continue
        window = html[idx: idx + 400]
        m = BSR_NUM_RE.search(window)
        if m:
            return f"#{m.group(1).strip()} {m.group(2).strip()[:35]}"
    return None


def parse_bsr(soup: BeautifulSoup, html: str, market: str = "BE"):
    return parse_bsr_market(soup, html, market)


def parse_review_count(soup: BeautifulSoup, html: str):
    node = soup.select_one("#acrCustomerReviewText, [data-hook='total-review-count']")
    if node:
        digits = re.sub(r"[^\d]", "", node.get_text())
        if digits:
            return int(digits)
    # запасной путь: "1 234 beoordelingen / ratings / évaluations / Bewertungen / valutazioni"
    m = re.search(r"([0-9][0-9.,\s]{0,12})\s*(?:global\s+)?"
                  r"(?:ratings?|reviews?|beoordelingen|évaluations|Bewertungen|valoraciones|valutazioni)",
                  html, re.I)
    if m:
        digits = re.sub(r"[^\d]", "", m.group(1))
        if digits:
            return int(digits)
    return None


def parse_rating(soup: BeautifulSoup, html: str, market: str = "BE") -> dict:
    out = {"rating": None, "count": None, "hist": {}, "image_url": None, "bsr": None}

    img = soup.select_one("#landingImage, #imgBlkFront, #main-image") or soup.select_one("img[data-old-hires]")
    if img:
        out["image_url"] = img.get("data-old-hires") or img.get("src")

    out["bsr"] = parse_bsr(soup, html, market)
    out["bsr_sub"], out["bsr_sub_name"] = parse_sub_page(soup, out["bsr"], market)

    m = re.search(r"([0-9][.,][0-9])\s*(?:out of|van|sur|von|di|de)\s*5", html, re.I)
    if m:
        out["rating"] = float(m.group(1).replace(",", "."))
    else:
        pop = soup.select_one("#acrPopover")
        title = pop.get("title") if pop else None
        if title:
            m2 = re.search(r"([0-9][.,][0-9])", title)
            if m2:
                out["rating"] = float(m2.group(1).replace(",", "."))

    out["count"] = parse_review_count(soup, html)

    for row in soup.select("#histogramTable tr, li[id*='star'], a[href*='filterByStar'], [data-hook='histogram-row']"):
        text = row.get_text(" ", strip=True)
        m3 = re.search(r"([1-5])\s*(?:star|ster|sterren|étoile|Stern|stelle|estrella)[^%]{0,40}?(\d{1,3})\s*%", text, re.I)
        if m3:
            out["hist"][int(m3.group(1))] = int(m3.group(2))

    if not out["hist"]:
        for m4 in re.finditer(r"([1-5])\s*st\w+[^%]{0,60}?(\d{1,3})\s*%", html, re.I):
            star, pct = int(m4.group(1)), int(m4.group(2))
            if star not in out["hist"]:
                out["hist"][star] = pct

    return out


def parse_reviews_page(asin: str) -> dict:
    url = f"https://www.amazon.com.be/product-reviews/{asin}?language=en_GB&reviewerType=all_reviews"
    html = fetch(url)
    if not html:
        return {"rating": None, "count": None, "image_url": None, "bsr": None}
    soup = BeautifulSoup(html, "html.parser")
    img = soup.select_one("img[data-hook='product-image'], #cm_cr-product_preview img")
    image_url = img.get("src") if img else None

    stars = [float(m.group(1).replace(",", "."))
             for m in re.finditer(r"([0-9][.,][0-9])\s*(?:out of|van|sur|von|di|de)\s*5", html, re.I)]
    stars = stars[1:] if len(stars) > 1 else []
    if not stars:
        return {"rating": None, "count": None, "image_url": image_url, "bsr": None}
    return {"rating": round(sum(stars) / len(stars), 2), "count": len(stars),
            "image_url": image_url, "bsr": None}


def check_asin(raw_input: str, log=print, only_market: str = None) -> dict:
    clean_asin, target_market, custom_tmpl = extract_asin_and_market(raw_input)
    if not clean_asin:
        log(f"  пропуск: не распознан ASIN в «{raw_input}»")
        return {"asin": "", "source": "none", "rating": None, "count": None,
                "hist": {}, "image_url": None, "bsr": None, "note": "не распознан ASIN"}

    log(f"=== {clean_asin} ===")

    # 1) явно указанная страна (ссылка или суффикс :US)
    if target_market and custom_tmpl:
        url = custom_tmpl.format(asin=clean_asin)
        log(f"  [{target_market}] прямой запрос…")
        try:
            html = fetch(url)
            if html and sanity_check(html):
                soup = BeautifulSoup(html, "html.parser")
                data = parse_rating(soup, html)
                if data["rating"] is not None:
                    log(f"  [{target_market}] OK: rating={data['rating']} count={data['count']}")
                    return {"asin": clean_asin, "source": target_market, **data}
                log(f"  [{target_market}] рейтинг не найден на странице")
            else:
                log(f"  [{target_market}] пусто или капча")
        except Exception as e:
            log(f"  [{target_market}] ошибка: {e}")

    # 2) каскад BE -> NL. Только если страна неизвестна: у товара с явной
    # страной чужая витрина даст чужие цифры.
    if only_market or target_market:
        log("  страна задана — каскад BE/NL пропускаем")
        return {"asin": clean_asin, "source": "none", "rating": None, "count": None,
                "hist": {}, "image_url": None, "bsr": None,
                "note": f"не найден на {only_market or target_market}"}

    for market, tmpl in DEFAULT_MARKETS:
        url = tmpl.format(asin=clean_asin)
        try:
            html = fetch(url)
            if not html or not sanity_check(html):
                log(f"  [{market}] пусто или капча")
                continue
            soup = BeautifulSoup(html, "html.parser")
            if in_variation(soup):
                log(f"  [{market}] рейтинг только у паренты — пропуск")
                continue
            data = parse_rating(soup, html, market)
            if data["rating"] is None:
                log(f"  [{market}] рейтинг не найден")
                continue
            if not data.get("bsr") or not data.get("hist"):
                extra = enrich_bsr_hist(clean_asin, market,
                                        need_bsr=not data.get("bsr"),
                                        need_hist=not data.get("hist"),
                                        tries=max(1, BSR_RETRIES - 1), log=log)
                data["bsr"] = data.get("bsr") or extra["bsr"]
                if not data.get("hist") and extra["hist"]:
                    data["hist"] = extra["hist"]
            log(f"  [{market}] OK: rating={data['rating']} count={data['count']} "
                f"bsr={data.get('bsr') or '—'}")
            return {"asin": clean_asin, "source": market, **data}
        except Exception as e:
            log(f"  [{market}] ошибка: {e}")

    # 3) фолбэк по письменным ревью
    log("  [reviews-only] фолбэк по письменным ревью (BE)")
    try:
        rv = parse_reviews_page(clean_asin)
    except Exception as e:
        log(f"  [reviews-only] ошибка: {e}")
        rv = {"rating": None, "count": None, "image_url": None, "bsr": None}

    if rv["rating"] is not None:
        return {"asin": clean_asin, "source": "reviews-only", "rating": rv["rating"], "count": rv["count"],
                "hist": {}, "image_url": rv["image_url"], "bsr": None,
                "note": "только письменные ревью, данные неполные"}

    log("  результат: данных нет")
    return {"asin": clean_asin, "source": "none", "rating": None, "count": None,
            "hist": {}, "image_url": None, "bsr": None, "note": "не найден ни на одном маркете"}


# ---------------------------------------------------------------- отзывы (тексты)
REVIEWS_SQL = """
CREATE TABLE IF NOT EXISTS asin_reviews (
    id SERIAL PRIMARY KEY,
    asin TEXT NOT NULL,
    market TEXT,
    review_id TEXT,
    stars NUMERIC(2,1),
    title TEXT,
    body TEXT,
    review_date TEXT,
    verified BOOLEAN,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (asin, review_id)
);

CREATE TABLE IF NOT EXISTS review_counts (
    id SERIAL PRIMARY KEY,
    asin TEXT NOT NULL,
    market TEXT,
    ratings_total INTEGER,      -- всего оценок (с витрины)
    reviews_with_text INTEGER,  -- из них с текстом (со страницы отзывов)
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

REVIEW_DOMAINS = {
    "US": "https://www.amazon.com/product-reviews/{asin}",
    "CA": "https://www.amazon.ca/product-reviews/{asin}",
    "MX": "https://www.amazon.com.mx/product-reviews/{asin}",
    "BR": "https://www.amazon.com.br/product-reviews/{asin}",
    "SE": "https://www.amazon.se/product-reviews/{asin}?language=en_GB",
    "PL": "https://www.amazon.pl/product-reviews/{asin}?language=en_GB",
    "IE": "https://www.amazon.ie/product-reviews/{asin}",
    "TR": "https://www.amazon.com.tr/product-reviews/{asin}",
    "AE": "https://www.amazon.ae/product-reviews/{asin}",
    "SA": "https://www.amazon.sa/product-reviews/{asin}?language=en_AE",
    "EG": "https://www.amazon.eg/product-reviews/{asin}?language=en_AE",
    "IN": "https://www.amazon.in/product-reviews/{asin}",
    "SG": "https://www.amazon.sg/product-reviews/{asin}",
    "AU": "https://www.amazon.com.au/product-reviews/{asin}",
    "BE": "https://www.amazon.com.be/product-reviews/{asin}?language=en_GB",
    "NL": "https://www.amazon.nl/product-reviews/{asin}?language=en_GB",
    "DE": "https://www.amazon.de/product-reviews/{asin}?language=en_GB",
    "UK": "https://www.amazon.co.uk/product-reviews/{asin}",
    "FR": "https://www.amazon.fr/product-reviews/{asin}",
    "IT": "https://www.amazon.it/product-reviews/{asin}",
    "ES": "https://www.amazon.es/product-reviews/{asin}",
}


def ensure_competitor_schema():
    """Конкуренты живут в своей таблице с ключом (asin, market):
    один и тот же товар продаётся в нескольких странах, и в каждой у него
    своя группа и свои показатели."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS asin_dictionary (
                    asin TEXT PRIMARY KEY, parent_asin TEXT, category TEXT, subcategory TEXT,
                    product_type TEXT, brand TEXT, market TEXT, updated_at TIMESTAMPTZ DEFAULT NOW());
            """)
            cur.execute("ALTER TABLE asin_dictionary ADD COLUMN IF NOT EXISTS comp_group TEXT;")
            # ручная категория — отдельно от category, которую пишет API
            cur.execute("ALTER TABLE asin_dictionary ADD COLUMN IF NOT EXISTS manual_cat TEXT;")
            cur.execute("ALTER TABLE asin_dictionary ADD COLUMN IF NOT EXISTS title TEXT;")
            cur.execute("ALTER TABLE asin_dictionary ADD COLUMN IF NOT EXISTS attrs TEXT;")

            cur.execute("""
                CREATE TABLE IF NOT EXISTS competitors (
                    asin       TEXT NOT NULL,
                    market     TEXT NOT NULL,
                    comp_group TEXT DEFAULT '',
                    brand      TEXT DEFAULT '',
                    title      TEXT DEFAULT '',
                    added_at   TIMESTAMPTZ DEFAULT NOW(),
                    updated_at TIMESTAMPTZ DEFAULT NOW(),
                    PRIMARY KEY (asin, market)
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_competitors_market "
                        "ON competitors (market, comp_group);")

            # разовая миграция старой схемы: конкуренты лежали в tracked_asins
            cur.execute("SELECT COUNT(*) FROM competitors;")
            if (cur.fetchone() or [0])[0] == 0:
                cur.execute("""
                    INSERT INTO competitors (asin, market, comp_group, brand, title)
                    SELECT t.asin,
                           COALESCE(NULLIF(d.market, ''), 'DE'),
                           COALESCE(d.comp_group, ''), COALESCE(d.brand, ''), COALESCE(d.title, '')
                    FROM tracked_asins t
                    LEFT JOIN asin_dictionary d ON d.asin = t.asin
                    WHERE t.kind = 'competitor'
                    ON CONFLICT (asin, market) DO NOTHING;
                """)
        conn.commit()


def ensure_reviews_schema():
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(REVIEWS_SQL)
        conn.commit()


def _reviews_url(asin, market, star_filter=None, page=1):
    base = REVIEW_DOMAINS.get(market, REVIEW_DOMAINS["BE"]).format(asin=asin)
    sep = "&" if "?" in base else "?"
    parts = ["reviewerType=all_reviews", f"pageNumber={page}", "sortBy=recent"]
    if star_filter:
        parts.append(f"filterByStar={star_filter}")   # critical | one_star | two_star | positive
    return base + sep + "&".join(parts)


def parse_reviews_html(html: str) -> dict:
    """Возвращает {'total_with_text': int|None, 'reviews': [ {...}, ... ]}"""
    soup = BeautifulSoup(html, "html.parser")
    out = {"total_with_text": None, "reviews": []}

    node = soup.select_one("[data-hook='cr-filter-info-review-rating-count']")
    if node:
        nums = re.findall(r"([0-9][0-9.,\s]*)", node.get_text(" ", strip=True))
        digits = [int(re.sub(r"[^\d]", "", n)) for n in nums if re.sub(r"[^\d]", "", n)]
        if len(digits) >= 2:
            out["total_with_text"] = digits[1]      # «X ratings, Y with reviews»
        elif digits:
            out["total_with_text"] = digits[0]

    for card in soup.select("[data-hook='review']"):
        try:
            rid = card.get("id")
            st_node = card.select_one("[data-hook='review-star-rating'], [data-hook='cmps-review-star-rating']")
            stars = None
            if st_node:
                m = re.search(r"([0-9][.,][0-9]|[1-5])", st_node.get_text(" ", strip=True))
                if m:
                    stars = float(m.group(1).replace(",", "."))
            title_node = card.select_one("[data-hook='review-title']")
            title = title_node.get_text(" ", strip=True) if title_node else ""
            title = re.sub(r"^[0-9][.,][0-9]\s*(out of|van|sur|von)\s*5\s*", "", title, flags=re.I).strip()
            body_node = card.select_one("[data-hook='review-body']")
            body = body_node.get_text(" ", strip=True) if body_node else ""
            date_node = card.select_one("[data-hook='review-date']")
            date = date_node.get_text(" ", strip=True) if date_node else ""
            verified = bool(card.select_one("[data-hook='avp-badge']"))
            if body or title:
                out["reviews"].append({"review_id": rid, "stars": stars, "title": title[:300],
                                       "body": body[:4000], "review_date": date[:100], "verified": verified})
        except Exception:
            continue
    return out


def fetch_reviews(asin: str, market: str = "BE", star_filter: str = "critical",
                  pages: int = 2, log=print) -> dict:
    """Тянет тексты отзывов. star_filter: critical (1-2★) | positive | None (все)."""
    clean = extract_asin(asin)
    if not clean:
        return {"asin": "", "market": market, "total_with_text": None, "reviews": []}

    all_reviews, total = [], None
    for page in range(1, max(1, pages) + 1):
        url = _reviews_url(clean, market, star_filter, page)
        html = fetch(url)
        if not html or not sanity_check(html):
            log(f"  [{market}] отзывы стр.{page}: пусто или капча")
            break
        parsed = parse_reviews_html(html)
        if total is None:
            total = parsed["total_with_text"]
        if not parsed["reviews"]:
            break
        all_reviews.extend(parsed["reviews"])
        if len(parsed["reviews"]) < 8:
            break
    log(f"  [{market}] отзывов собрано: {len(all_reviews)}")
    return {"asin": clean, "market": market, "total_with_text": total, "reviews": all_reviews}


def save_reviews(data: dict):
    if not data.get("asin"):
        return 0
    ensure_reviews_schema()
    saved = 0
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            for r in data.get("reviews", []):
                cur.execute(
                    """
                    INSERT INTO asin_reviews (asin, market, review_id, stars, title, body, review_date, verified)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (asin, review_id) DO NOTHING;
                    """,
                    (data["asin"], data.get("market"), r.get("review_id"), r.get("stars"),
                     r.get("title"), r.get("body"), r.get("review_date"), r.get("verified")))
                saved += cur.rowcount
            if data.get("total_with_text") is not None:
                cur.execute(
                    "INSERT INTO review_counts (asin, market, reviews_with_text) VALUES (%s, %s, %s);",
                    (data["asin"], data.get("market"), int(data["total_with_text"])))
        conn.commit()
    return saved


# ================================================================= Scrapingdog structured API
SD_PRODUCT_URL = "https://api.scrapingdog.com/amazon/product"
SD_REVIEWS_URL = "https://api.scrapingdog.com/amazon/reviews"

# код рынка -> (domain, country) для Scrapingdog. Нужны ОБА параметра.
SD_MARKET = {
    "US": ("com", "us"), "CA": ("ca", "ca"), "MX": ("com.mx", "mx"), "BR": ("com.br", "br"),
    "UK": ("co.uk", "gb"), "DE": ("de", "de"), "FR": ("fr", "fr"), "IT": ("it", "it"),
    "ES": ("es", "es"), "NL": ("nl", "nl"), "BE": ("com.be", "be"), "SE": ("se", "se"),
    "PL": ("pl", "pl"), "IE": ("ie", "ie"), "TR": ("com.tr", "tr"),
    "AE": ("ae", "ae"), "SA": ("sa", "sa"), "EG": ("eg", "eg"), "IN": ("in", "in"),
    "SG": ("sg", "sg"), "AU": ("com.au", "au"),
}


def _sd_params(market):
    domain, country = SD_MARKET.get(market, SD_MARKET["BE"])
    return {"api_key": API_KEY, "domain": domain, "country": country}


def _sd_get(url, params, tries=3):
    for attempt in range(1, tries + 1):
        try:
            r = requests.get(url, params=params, timeout=TIMEOUT)
            if r.status_code == 200:
                try:
                    return r.json()
                except ValueError:
                    return None
        except requests.RequestException:
            pass
        time.sleep(2 * attempt)
    return None


def _as_obj(payload):
    """Scrapingdog иногда отдаёт список из одного объекта."""
    if isinstance(payload, list):
        return payload[0] if payload else None
    return payload if isinstance(payload, dict) else None


def bsr_to_int(bsr):
    """'#12 345 Bekleidung' -> 12345"""
    if not bsr:
        return None
    m = re.search(r"#\s*([\d.,\s]+)", str(bsr))
    if not m:
        return None
    digits = re.sub(r"[^\d]", "", m.group(1))
    return int(digits) if digits else None


def _num(val):
    if val is None:
        return None
    digits = re.sub(r"[^\d]", "", str(val))
    return int(digits) if digits else None


def _rating(val):
    if val is None:
        return None
    m = re.search(r"([0-9][.,][0-9])|([1-5])", str(val))
    if not m:
        return None
    return float((m.group(0)).replace(",", "."))


def fetch_product_json(asin: str, market: str = "BE", log=print):
    """Товар через structured API Scrapingdog. Возвращает сырой JSON или None."""
    clean = extract_asin(asin)
    if not clean:
        return None
    if not API_KEY:
        log("  API: SCRAPINGDOG_API_KEY не задан")
        return None
    params = _sd_params(market)
    params["asin"] = clean
    data = _sd_get(SD_PRODUCT_URL, params)
    obj = _as_obj(data)
    if obj is None:
        log(f"  [{market}] API: пустой ответ")
    return obj


def parse_product_json(obj: dict, asin: str, market: str) -> dict:
    """Приводит JSON Scrapingdog к формату check_asin."""
    out = {"asin": asin, "source": market, "rating": None, "count": None, "hist": {},
           "image_url": None, "bsr": None, "bsr_sub": None, "bsr_sub_name": None, "note": ""}
    if not obj:
        return out

    out["rating"] = _rating(obj.get("average_rating") or obj.get("rating"))
    out["count"] = _num(obj.get("total_reviews") or obj.get("ratings_total") or obj.get("reviews_count"))
    out["image_url"] = obj.get("main_image") or (obj.get("images") or [None])[0]

    # BSR: сначала явные поля, потом глубокий поиск по product_information
    bsr = obj.get("bestsellers_rank") or obj.get("best_sellers_rank") or obj.get("bsr")
    first = bsr[0] if isinstance(bsr, list) and bsr else bsr
    if isinstance(first, dict):
        if _num(first.get("rank")) is not None:      # без места не пишем «#None»: ниже поищем в характеристиках
            out["bsr"] = f"#{_num(first.get('rank'))} {str(first.get('category', ''))[:30]}"
    elif isinstance(first, str) and first.strip():
        # строка без «#» («7,756 in Fashion», «Nr. 715 in Mode») в число потом не превратится — разбираем сразу
        out["bsr"] = first[:40] if bsr_to_int(first) else extract_bsr_json(
            {"Best Sellers Rank": first}, SD_MARKET.get(market, ("com", "us"))[1])
    if not out["bsr"]:
        out["bsr"] = extract_bsr_json(obj, SD_MARKET.get(market, ("com", "us"))[1])

    out["bsr_sub"], out["bsr_sub_name"] = parse_sub_json(obj, out["bsr"])

    # распределение звёзд: dict или список ratings_distribution
    hist = obj.get("rating_breakdown") or obj.get("histogram") or obj.get("ratings_breakdown")
    if isinstance(hist, dict):
        for k, v in hist.items():
            m = re.search(r"[1-5]", str(k))
            if not m:
                continue
            pct = _num(v.get("percentage") if isinstance(v, dict) else v)
            if pct is not None:
                out["hist"][int(m.group(0))] = pct

    rd = obj.get("ratings_distribution")
    if not out["hist"] and isinstance(rd, list):
        vals = {}
        for item in rd:
            if not isinstance(item, dict):
                continue
            star = _num(item.get("rating"))
            val = _num(item.get("distribution") or item.get("percentage") or item.get("count"))
            if star and 1 <= star <= 5 and val is not None:
                vals[star] = val
        if vals and sum(vals.values()) > 0:      # все нули = отзывов нет, не пишем
            out["hist"] = vals

    extra = []
    if obj.get("parent_asin"):
        extra.append(f"parent {obj['parent_asin']}")
    if obj.get("product_category"):
        extra.append(str(obj["product_category"])[:80])
    if obj.get("price"):
        extra.append(str(obj["price"]))
    out["note"] = " · ".join(extra)[:200]
    out["parent_asin"] = obj.get("parent_asin") or ""
    out["category_path"] = obj.get("product_category") or ""
    out["price"] = str(obj.get("price") or obj.get("exact_price") or "").strip()[:40]
    out["brand"] = extract_brand(obj)
    out["list_price"] = str(obj.get("list_price") or obj.get("previous_price")
                            or obj.get("original_price") or "").strip()[:40]
    # скидка: либо готовый бейдж, либо считаем из цены и list price
    badge = obj.get("discount") or obj.get("savings_percentage") or obj.get("deal_badge")
    out["discount"] = str(badge or "").strip()[:20]
    if not out["discount"] and out["list_price"] and out.get("price"):
        try:
            lp = float(re.sub(r"[^\d.,]", "", out["list_price"]).replace(",", "."))
            pp = float(re.sub(r"[^\d.,]", "", out["price"]).replace(",", "."))
            if lp > 0 and pp > 0 and pp < lp:
                out["discount"] = f"-{round((lp - pp) / lp * 100)}%"
        except Exception:
            pass
    out["deal_info"] = str(obj.get("deal") or obj.get("deal_info")
                           or obj.get("deal_badge") or "").strip()[:60]
    if not out["deal_info"] and obj.get("is_coupon_exists"):
        out["deal_info"] = "Coupon"
    # характеристики варианта: цвет, размер, материал — как в старом шите
    attrs = []
    pi = obj.get("product_information")
    if isinstance(pi, dict):
        for key in ("Colour", "Color", "Farbe", "Couleur", "Colore",
                    "Size", "Größe", "Taille", "Taglia", "Talla",
                    "Material", "Materialzusammensetzung", "Matière", "Composizione"):
            v = pi.get(key)
            if isinstance(v, str) and v.strip():
                attrs.append(f"{key}: {v.strip()[:40]}")
    out["attrs"] = " · ".join(attrs[:4])[:200]
    out["coupon"] = bool(obj.get("is_coupon_exists"))
    out["prime_exclusive"] = bool(obj.get("is_prime_exclusive"))
    out["often_returned"] = bool(obj.get("is_frequently_returned"))
    out["amazon_choice"] = bool(obj.get("is_amazon_choice"))
    out["availability"] = str(obj.get("availability_status") or "")[:60]
    out["has_content"] = bool(obj.get("title") or obj.get("product_information"))
    out["title"] = str(obj.get("title") or "")[:200]
    return out


def extract_children(obj: dict) -> list:
    """Все чайлды паренты из customization_options (цвета + размеры)."""
    kids = []
    opts = (obj or {}).get("customization_options") or {}
    for _dim, items in opts.items():
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            a = extract_asin(it.get("asin") or it.get("url") or "")
            if a and len(a) == 10:
                kids.append({"asin": a, "value": str(it.get("value") or "")[:80], "dim": _dim})
    seen, out = set(), []
    for k in kids:
        if k["asin"] not in seen:
            seen.add(k["asin"])
            out.append(k)
    return out


def fetch_reviews_api(asin: str, market: str = "BE", pages: int = 2, star_filter="critical", log=print) -> dict:
    """Отзывы через structured API. Возвращает тот же формат, что fetch_reviews."""
    clean = extract_asin(asin)
    if not clean or not API_KEY:
        return {"asin": clean, "market": market, "total_with_text": None, "reviews": []}

    collected, total = [], None
    for page in range(1, max(1, pages) + 1):
        params = _sd_params(market)
        params.update({"asin": clean, "page": page})
        if star_filter:
            params["filter_by_star"] = star_filter
        data = _sd_get(SD_REVIEWS_URL, params)
        obj = _as_obj(data) or {}
        items = obj.get("customer_reviews") or obj.get("reviews") or (data if isinstance(data, list) else [])
        if isinstance(items, dict):
            items = [items]
        if total is None:
            total = _num(obj.get("total_reviews_with_text") or obj.get("reviews_count") or obj.get("total_reviews"))
        if not items:
            log(f"  [{market}] API отзывы стр.{page}: пусто")
            break
        for it in items:
            if not isinstance(it, dict):
                continue
            body = it.get("review") or it.get("body") or it.get("text") or ""
            title = it.get("title") or it.get("review_title") or ""
            if not (body or title):
                continue
            collected.append({
                "review_id": str(it.get("id") or it.get("review_id") or f"{clean}-{page}-{len(collected)}")[:120],
                "stars": _rating(it.get("rating") or it.get("stars")),
                "title": str(title)[:300],
                "body": str(body)[:4000],
                "review_date": str(it.get("date") or it.get("review_date") or "")[:100],
                "verified": bool(it.get("verified_purchase") or it.get("verified")),
            })
        if len(items) < 5:
            break
    log(f"  [{market}] API отзывов собрано: {len(collected)}")
    return {"asin": clean, "market": market, "total_with_text": total, "reviews": collected}


def enrich_bsr_hist(asin: str, market: str, need_bsr=True, need_hist=True,
                    tries: int = None, log=print) -> dict:
    """Добирает BSR и гистограмму звёзд со страницы товара.

    Amazon отдаёт блок с BSR не на каждой выдаче (разные шаблоны страницы,
    ленивая подгрузка), поэтому пробуем несколько раз, чередуя варианты URL,
    пока не получим нужное. Возвращает {'bsr': ..., 'hist': {...}}.
    """
    tries = BSR_RETRIES if tries is None else tries
    out = {"bsr": None, "bsr_sub": None, "bsr_sub_name": None, "hist": {}}
    clean = extract_asin(asin)
    if not clean:
        return out
    need = [x for x, flag in (("BSR", need_bsr), ("гистограмма", need_hist)) if flag]
    if not need:
        return out
    log(f"  [{market}] добираю: {', '.join(need)}")

    domain = MARKET_DOMAIN_BY_CODE.get(market, "amazon.com.be")
    variants = [
        f"https://www.{domain}/dp/{clean}",
        f"https://www.{domain}/dp/{clean}?language=en_GB",
        f"https://www.{domain}/gp/product/{clean}",
        f"https://www.{domain}/dp/{clean}?th=1&psc=1",
    ]

    for attempt in range(1, max(1, tries) + 1):
        url = variants[(attempt - 1) % len(variants)]
        html = fetch(url)
        if not html or not sanity_check(html):
            log(f"  [{market}] добор BSR попытка {attempt}/{tries}: пусто или капча")
            time.sleep(1)
            continue

        soup = BeautifulSoup(html, "html.parser")
        if need_bsr and not out["bsr"]:
            out["bsr"] = parse_bsr(soup, html, market)
            out["bsr_sub"], out["bsr_sub_name"] = parse_sub_page(soup, out["bsr"], market)
        if need_hist and not out["hist"]:
            data = parse_rating(soup, html)
            if data.get("hist"):
                out["hist"] = data["hist"]

        got_bsr = bool(out["bsr"]) or not need_bsr
        got_hist = bool(out["hist"]) or not need_hist
        if got_bsr and got_hist:
            what = []
            if need_bsr:
                what.append(f"BSR {out['bsr']}")
            if need_hist:
                what.append("гистограмма")
            log(f"  [{market}] добор ок с попытки {attempt}"
                f"{' — ' + ', '.join(what) if what else ''}")
            return out
        log(f"  [{market}] добор попытка {attempt}/{tries}: "
            f"BSR {'есть' if out['bsr'] else 'нет'}, гистограмма {'есть' if out['hist'] else 'нет'}")
        time.sleep(1)

    return out


def check_asin_api(raw_input: str, market: str = None, log=print, fallback_html=True) -> dict:
    """Сбор через structured API с откатом на HTML-парсер.

    Если страна известна (ссылка, суффикс :DE, справочник) — работаем только по ней.
    Каскад BE→NL включается лишь когда страны нет: раньше он срабатывал всегда и
    тянул данные с чужой витрины, попутно расходуя кредиты.
    """
    clean, mkt_from_input, _ = extract_asin_and_market(raw_input)
    if not clean:
        return {"asin": "", "source": "none", "rating": None, "count": None,
                "hist": {}, "image_url": None, "bsr": None, "note": "не распознан ASIN"}

    known = market or mkt_from_input
    # Scrapingdog нередко отдаёт пусто с первого раза и нормально — с третьего.
    # Поэтому повторяем по своей стране, а не уходим на чужую витрину.
    tries = [known] * API_MARKET_TRIES if known else ["BE", "NL"]
    for attempt, mkt in enumerate([m for m in tries if m], 1):
        obj = fetch_product_json(clean, mkt, log=log if attempt == 1 else (lambda *_a, **_k: None))
        if not obj:
            if known and attempt < len(tries):
                log(f"  [{mkt}] пусто, попытка {attempt + 1}/{len(tries)}")
                time.sleep(1.5 * attempt)
            continue
        parsed = parse_product_json(obj, clean, mkt)

        # Карточка есть, но отзывов нет: Amazon просто не отдаёт average_rating.
        # Это валидный результат, а не повод искать товар в других странах.
        if parsed["rating"] is None and parsed.get("has_content"):
            if parsed["count"] is None:
                parsed["count"] = 0
            parsed["note"] = ("нет отзывов · " + parsed.get("note", ""))[:200]
            log(f"  [{mkt}] API OK: отзывов нет (карточка найдена, бренд "
                f"{parsed.get('brand') or '—'}), bsr={parsed.get('bsr') or '—'}")
            if not parsed.get("bsr"):
                extra = enrich_bsr_hist(clean, mkt, need_bsr=True, need_hist=False,
                                        tries=max(1, BSR_RETRIES - 2), log=log)
                parsed.update({k: extra[k] for k in ("bsr", "bsr_sub", "bsr_sub_name")})
            parsed["_raw"] = obj
            return parsed

        if parsed["rating"] is not None:
            log(f"  [{mkt}] API OK: rating={parsed['rating']} count={parsed['count']} "
                f"bsr={parsed.get('bsr') or '—'} hist={'есть' if parsed.get('hist') else 'нет'}")
            # structured API не отдаёт BSR и распределение звёзд — добираем со страницы
            if not parsed.get("bsr") or not parsed.get("hist"):
                extra = enrich_bsr_hist(clean, mkt,
                                        need_bsr=not parsed.get("bsr"),
                                        need_hist=not parsed.get("hist"), log=log)
                if not parsed.get("bsr"):
                    parsed.update({k: extra[k] for k in ("bsr", "bsr_sub", "bsr_sub_name")})
                if not parsed.get("hist") and extra["hist"]:
                    parsed["hist"] = extra["hist"]
            parsed["_raw"] = obj
            return parsed
        if attempt == len(tries) or not known:
            log(f"  [{mkt}] API: рейтинга нет в ответе")

    if fallback_html:
        log(f"  откат на HTML-парсер{f' ({known})' if known else ''}")
        return check_asin(raw_input, log=log, only_market=known)
    return {"asin": clean, "source": "none", "rating": None, "count": None,
            "hist": {}, "image_url": None, "bsr": None,
            "note": f"нет данных{f' на {known}' if known else ''}"}


# ================================================================= BSR из JSON структурированного API
# BSR лежит в product_information под локализованным ключом. Ключи и логика
# выбора ранга проверены на боевом сборе по всем маркетам.
BSR_JSON_KEYS = [
    "Best Sellers Rank", "Best-sellers rank", "Bestsellers Rank", "Sales Rank",
    "Amazon Bestseller-Rang", "Bestseller-Rang", "Rang",
    "Classement des meilleures ventes",
    "Clasificación en los más vendidos", "Clasificacin en los ms vendidos de Amazon",
    "Posizione nella classifica Bestseller",
    "Plaats in bestsellerlijst", "Bestsellerlijst",
]

# «#123 in», «Nr. 123 in», «n° 123 en», «nº 123 en», «n. 123 in»
BSR_VALUE_RE = re.compile(
    r"(?:#|Nr\.?\s*|n[°º]\s*|N[°º]\s*|n\.\s*)\s*([\d.,\s]{1,15})\s*(?:in|en|dans|im|nella|su)\s+",
    re.I)

MAIN_CATEGORIES = {
    "us": ["clothing", "shoes", "jewelry", "electronics", "books", "sports"],
    "ca": ["clothing", "shoes", "accessories", "electronics", "books", "sports"],
    "gb": ["clothing", "fashion", "electronics", "books", "sports"],
    "uk": ["clothing", "fashion", "electronics", "books", "sports"],
    "de": ["mode", "kleidung", "bekleidung", "elektronik", "bücher", "fashion", "sport"],
    "fr": ["mode", "vêtements", "vetements", "électronique", "livres", "fashion", "sport"],
    "it": ["moda", "abbigliamento", "elettronica", "libri", "fashion", "sport"],
    "es": ["moda", "ropa", "electrónicos", "libros", "fashion", "deporte"],
    "nl": ["kleding", "mode", "elektronica", "boeken", "sport"],
    "be": ["kleding", "mode", "clothing", "vêtements", "fashion"],
}


def _deep_search(obj, keys):
    """Ищет значение по названию ключа на любой глубине."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if any(key.lower() in str(k).lower() for key in keys):
                if isinstance(v, str) and v.strip():
                    return v
                if isinstance(v, list) and v:
                    joined = " ".join(str(x) for x in v if x)
                    if joined.strip():
                        return joined
            found = _deep_search(v, keys)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _deep_search(item, keys)
            if found:
                return found
    return None


def _value_search(obj):
    """Ищет строку с BSR-паттерном в любом значении — на случай сдвига ключей."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and BSR_VALUE_RE.search(v):
                return v
            found = _value_search(v)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _value_search(item)
            if found:
                return found
    return None


def _clean_rank(num: str):
    digits = re.sub(r"[^\d]", "", num)
    return int(digits) if digits else None


BRAND_KEYS = ["brand", "marke", "marque", "marca", "merk", "бренд", "manufacturer", "hersteller"]


def extract_brand(obj: dict) -> str:
    """Бренд из structured API: явное поле → brand_url → product_information → продавец → заголовок."""
    if not isinstance(obj, dict):
        return ""

    # 1) явное поле
    for k in ("brand", "brand_name"):
        v = obj.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()[:60]

    # 2) ссылка на бренд: ...&field-brandtextbin=Merino.tech
    bu = obj.get("brand_url") or ""
    if isinstance(bu, str):
        m = re.search(r"field-brandtextbin=([^&]+)", bu)
        if m:
            from urllib.parse import unquote_plus
            val = unquote_plus(m.group(1)).strip()
            if val:
                return val[:60]

    # 3) product_information: Brand / Marke / Marque / Marca
    pi = obj.get("product_information")
    if isinstance(pi, dict):
        for k, v in pi.items():
            if any(bk == str(k).strip().lower() or str(k).strip().lower().startswith(bk)
                   for bk in BRAND_KEYS):
                if isinstance(v, str) and v.strip():
                    return v.strip()[:60]

    # 4) продавец (в шите «Наименование» часто именно он)
    for k in ("merchant_info", "sold_by", "seller_name"):
        v = obj.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()[:60]

    # 5) первые слова заголовка — как последний вариант
    title = str(obj.get("title") or "").strip()
    if title:
        first = title.split()[0].strip(",.:;")
        if len(first) > 1:
            return first[:60]
    return ""


def extract_bsr_json(product_json: dict, country_code: str = "be"):
    """BSR из ответа structured API. Возвращает '#1234 Category' или None."""
    if not isinstance(product_json, dict):
        return None

    raw = _deep_search(product_json, BSR_JSON_KEYS)
    labeled = bool(raw)      # значение взято по подписи BSR — в нём можно верить и числу без «#»
    if not raw:
        raw = _value_search(product_json.get("product_information", {}))
    if not raw:
        raw = _value_search(product_json)
    if not raw:
        for field in ("product_category", "category_id", "product_details"):
            val = product_json.get(field)
            if isinstance(val, str) and BSR_VALUE_RE.search(val):
                raw = val
                break
    if not raw or not isinstance(raw, str):
        return None

    mains = MAIN_CATEGORIES.get(str(country_code).lower(), ["clothing", "fashion", "electronics"])
    candidates = []      # (ранг, приоритет, категория)

    found = list(BSR_VALUE_RE.finditer(raw))
    if not found and labeled:
        found = list(BSR_PLAIN_RE.finditer(raw))
    for m in found:
        rank = _clean_rank(m.group(1))
        if rank is None:
            continue
        # «Top 100» — это не ранг
        if "top" in raw[max(0, m.start() - 15):m.start()].lower():
            continue
        start = m.start(2) if m.re is BSR_PLAIN_RE else m.end()
        tail = raw[start: start + 120]
        category = re.split(r"[(\n\r#]|\s{2,}", tail)[0].strip(" ,.;:")[:35]
        is_main = any(c in tail.lower() for c in mains)
        candidates.append((rank, 1 if is_main else 2, category))

    if not candidates:
        return None

    # сначала основная категория; внутри неё берём больший ранг — это ранг
    # в общей категории, а не в узкой подкатегории
    rank, _prio, category = sorted(candidates, key=lambda x: (x[1], -x[0]))[0]
    return f"#{rank:,}".replace(",", " ") + (f" {category}" if category else "")

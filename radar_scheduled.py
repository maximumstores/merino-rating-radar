#!/usr/bin/env python3
"""radar_scheduled.py — сбор по расписанию без браузера.

Запуск:
    python radar_scheduled.py                    # весь список
    python radar_scheduled.py --shard 0 --shards 4    # только своя четверть
    python radar_scheduled.py --force            # игнорировать проверку времени

Параллельность задаётся переменной RADAR_WORKERS (по умолчанию 6).
Шардирование нужно, когда список большой: N джобов GitHub Actions идут
одновременно, каждый берёт свою часть по остатку от деления хеша ASIN.
"""

import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from zoneinfo import ZoneInfo

import psycopg2
from dotenv import load_dotenv

from collector import (check_asin_api, ensure_schema, finish_run,
                       get_tracked_asins, save_batch, start_run)

load_dotenv()
import warnings
warnings.filterwarnings("ignore", message="pandas only supports SQLAlchemy")
DATABASE_URL = os.environ.get("DATABASE_URL", "")
TZ = os.environ.get("RADAR_TZ", "Europe/Kyiv")
WORKERS = int(os.environ.get("RADAR_WORKERS", "6"))
VALID = ("US", "BE", "NL", "DE", "UK", "FR", "IT", "ES")


def _conn():
    return psycopg2.connect(DATABASE_URL)


def get_setting(key, default=None):
    try:
        with _conn() as c, c.cursor() as cur:
            cur.execute("SELECT value FROM radar_settings WHERE key = %s", (key,))
            row = cur.fetchone()
            return row[0] if row else default
    except Exception:
        return default


def already_ran_today():
    try:
        with _conn() as c, c.cursor() as cur:
            cur.execute("SELECT started_at FROM collection_runs "
                        "WHERE status = 'done' ORDER BY started_at DESC LIMIT 1")
            row = cur.fetchone()
        if not row or not row[0]:
            return False
        return row[0].astimezone(ZoneInfo(TZ)).date() == datetime.now(ZoneInfo(TZ)).date()
    except Exception:
        return False


def markets_map():
    try:
        with _conn() as c, c.cursor() as cur:
            cur.execute("SELECT asin, market FROM asin_dictionary WHERE market <> ''")
            return dict(cur.fetchall())
    except Exception:
        return {}


def build_targets(scope="all"):
    """Что собирать: [(asin, market)].

    scope: all | child | parent | competitor | scorecard | catalog — чтобы можно было гонять
    портфели и конкурентов по отдельности, не тратя запросы на всё сразу.
    """
    mk = markets_map()
    targets, seen = [], set()

    if scope in ("all", "child", "parent"):
        kinds = {}
        try:
            with _conn() as c, c.cursor() as cur:
                cur.execute("SELECT asin, COALESCE(kind, 'child') FROM tracked_asins")
                kinds = dict(cur.fetchall())
        except Exception as e:
            print("типы ASIN не прочитались:", e, flush=True)

        for a in get_tracked_asins():
            k = kinds.get(a, "child")
            if scope in ("child", "parent") and k != scope:
                continue
            if k == "competitor":          # конкуренты идут из своей таблицы
                continue
            pair = (a, mk.get(a))
            if pair not in seen:
                seen.add(pair)
                targets.append(pair)

    # Наши листинги для BSR в PPC Scorecard: по одному продающему чайлду на парент во всех 7 странах
    # (у вариаций BSR общий) — представление scorecard.bsr_targets. Нет его — пропускаем.
    if scope in ("all", "scorecard"):
        try:
            with _conn() as c, c.cursor() as cur:
                cur.execute("SELECT to_regclass('scorecard.bsr_targets')")
                if cur.fetchone()[0]:
                    cur.execute("SELECT asin, country FROM scorecard.bsr_targets")
                    n = 0
                    for a, m in cur.fetchall():
                        if (a, m) not in seen:
                            seen.add((a, m)); targets.append((a, m)); n += 1
                    print(f"наши листинги для скоркарда: +{n}", flush=True)
        except Exception as e:
            print("наши листинги скоркарда не прочитались:", e, flush=True)

    if scope in ("all", "competitor"):
        try:
            with _conn() as c, c.cursor() as cur:
                cur.execute("SELECT asin, market FROM competitors WHERE market <> ''")
                for a, m in cur.fetchall():
                    COMP_KEYS.add((a, m))
                    if (a, m) not in seen:
                        seen.add((a, m))
                        targets.append((a, m))
        except Exception as e:
            print("конкуренты не прочитались:", e, flush=True)
        # Конкуренты, которых добавили в PPC Scorecard (раздел «Конкуренты»); скрытые там — не собираем
        try:
            with _conn() as c, c.cursor() as cur:
                cur.execute("SELECT to_regclass('scorecard.competitors')")
                if cur.fetchone()[0]:
                    cur.execute("SELECT asin, country FROM scorecard.competitors WHERE removed_at IS NULL")
                    for a, m in cur.fetchall():
                        COMP_KEYS.add((a, m))
                        if (a, m) not in seen:
                            seen.add((a, m))
                            targets.append((a, m))
        except Exception as e:
            print("конкуренты скоркарда не прочитались:", e, flush=True)

    # Каталог наших ASIN из витрины хаба (раздел «Рейтинги»): рынок × ASIN. Какие рынки — RADAR_CATALOG_MARKETS.
    # Всё, что набрано выше, пишется в старые таблицы (LEGACY_KEYS); пары только из каталога — в rating_daily.
    # Каталог идёт отдельным ночным прогоном (scope=catalog), а не вместе со старыми списками: он в несколько раз
    # больше, и общий прогон задержал бы утренние рейтинги для Listings и алертов.
    LEGACY_KEYS.update(seen)
    if scope == "catalog":
        try:
            import catalog
            n = 0
            for a, m in catalog.targets():
                CATALOG_KEYS.add((a, m))
                if (a, m) not in seen:
                    seen.add((a, m)); targets.append((a, m)); n += 1
            if CATALOG_KEYS:
                print(f"каталог: {len(CATALOG_KEYS)} позиций, новых к сбору +{n}", flush=True)
        except Exception as e:
            print("каталог не прочитался:", e, flush=True)

    return targets


def pick_shard(pairs, shard, shards):
    """Делит стабильно: одна и та же позиция всегда попадает в тот же шард."""
    if shards <= 1:
        return pairs
    def key(p):
        a, m = p if isinstance(p, tuple) else (p, "")
        return sum(ord(ch) for ch in f"{a}{m or ''}")
    return [p for p in pairs if key(p) % shards == shard]


BATCH_SIZE = int(os.environ.get("RADAR_BATCH", "50"))
COMP_KEYS = set()   # (asin, market) конкурентов этого прогона — справку пишем только по ним
CATALOG_KEYS = set()   # (asin, market) из каталога — замеры идут в rating_daily
LEGACY_KEYS = set()    # (asin, market) из старых списков — замеры идут в asin_metrics, как раньше


def save_comp_info(rows):
    """Справка о конкурентах для PPC Scorecard: название, бренд, парент, фото → scorecard.competitor_info.
    Таблицы нет — молча пропускаем. Пустое значение не затирает уже известное."""
    vals = []
    for d in rows:
        m = d.get("_market")
        a = str(d.get("asin") or "").strip().upper()
        if (a, m) not in COMP_KEYS or not m:
            continue
        t, b, p, img = (d.get("title") or None), (d.get("brand") or None), (d.get("parent_asin") or None), (d.get("image_url") or None)
        if t or b or p or img:
            vals.append((m, a, t, b, p, img))
    if not vals:
        return
    try:
        with _conn() as c, c.cursor() as cur:
            cur.execute("SELECT to_regclass('scorecard.competitor_info')")
            if not cur.fetchone()[0]:
                return
            for v in vals:
                cur.execute("""
                    INSERT INTO scorecard.competitor_info (country, asin, title, brand, parent_asin, image_url)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (country, asin) DO UPDATE SET
                      title = COALESCE(EXCLUDED.title, competitor_info.title),
                      brand = COALESCE(EXCLUDED.brand, competitor_info.brand),
                      parent_asin = COALESCE(EXCLUDED.parent_asin, competitor_info.parent_asin),
                      image_url = COALESCE(EXCLUDED.image_url, competitor_info.image_url),
                      updated_at = now()""", v)
    except Exception as e:
        print("справка о конкурентах не сохранилась:", e, flush=True)


def collect_one(asin, market):
    """Один ASIN. Только сбор — запись идёт пачками в run(), чтобы не жечь коннекты."""
    try:
        res = check_asin_api(asin, market=market, log=lambda m: None)
        res["_market"] = market
        return res
    except Exception as e:
        return {"asin": asin, "source": "none", "rating": None, "count": None, "_market": market,
                "hist": {}, "image_url": None, "bsr": None, "note": f"ошибка: {e}"[:200]}


def run(shard=0, shards=1, scope="all"):
    ensure_schema()
    try:
        from collector import ensure_competitor_schema
        ensure_competitor_schema()
    except Exception:
        pass

    tracked = pick_shard(build_targets(scope), shard, shards)
    if not tracked:
        print("нечего собирать в этом шарде")
        return

    label = (f"шард {shard + 1}/{shards}" if shards > 1 else "полный список")
    label += "" if scope == "all" else f", только {scope}"
    print(f"старт: {len(tracked)} позиций ({label}), потоков {WORKERS}", flush=True)

    # Прогон каталога в журнал сборов не пишется: по журналу автосбор решает «сегодня уже собирали»,
    # и ночной каталог отменял бы утренний сбор. Время сбора каталога видно по rating_daily.
    run_id = None if scope == "catalog" else start_run(len(tracked))
    started = time.time()
    ok = done = 0

    buffer = []

    def flush():
        nonlocal buffer
        if not buffer:
            return
        # старые таблицы держат одну строку на ASIN без страны — туда идут только позиции старых списков
        legacy = [d for d in buffer if not CATALOG_KEYS or (d.get("asin"), d.get("_market")) in LEGACY_KEYS]
        try:
            save_batch(legacy)
        except Exception as e:
            print(f"  пачка не сохранилась ({len(legacy)}): {e}", flush=True)
        if CATALOG_KEYS:
            try:
                import catalog
                catalog.save_daily(buffer, CATALOG_KEYS)
            except Exception as e:
                print(f"  каталог: пачка не сохранилась ({len(buffer)}): {e}", flush=True)
        save_comp_info(buffer)
        buffer = []

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futures = [ex.submit(collect_one, a, m) for a, m in tracked]
        for fut in as_completed(futures):
            done += 1
            try:
                res = fut.result()
                buffer.append(res)
                ok += int(res.get("source") in VALID)
            except Exception as e:
                print(f"  сбой: {e}", flush=True)
            if len(buffer) >= BATCH_SIZE:
                flush()
            if done % 100 == 0 or done == len(tracked):
                el = time.time() - started
                rate = done / el if el else 0
                left = (len(tracked) - done) / rate if rate else 0
                print(f"  {done}/{len(tracked)} · ок {ok} · {el / 60:.1f} мин · "
                      f"осталось ~{left / 60:.1f} мин", flush=True)
    flush()

    if run_id is not None:
        finish_run(run_id, ok, "done")
    print(f"готово: {ok}/{len(tracked)} за {(time.time() - started) / 60:.1f} мин", flush=True)


def notify():
    try:
        import notifier
        sent, total = notifier.notify_all(header="Rating Radar — ежедневный сбор")
        print(f"telegram: {sent}/{total}")
    except Exception as e:
        print("telegram error:", e)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--scope", default="all", choices=["all", "child", "parent", "competitor", "scorecard", "catalog"],
                    help="что собирать: весь список или только один срез")
    ap.add_argument("--shards", type=int, default=1)
    ap.add_argument("--force", action="store_true", help="не проверять время и факт сбора")
    ap.add_argument("--notify", action="store_true", help="разослать алерты после сбора")
    args = ap.parse_args()

    if not args.force:
        if str(get_setting("auto_enabled", "0")) != "1":
            print("автосбор выключен в настройках")
            sys.exit(0)
        target = str(get_setting("auto_time", "13:00"))
        now = datetime.now(ZoneInfo(TZ))
        if now.strftime("%H:%M") < target:
            sys.exit(0)
        # проверку «уже собирали» делает только первый шард,
        # остальные ориентируются на него через свой же запуск в матрице
        if args.shard == 0 and already_ran_today():
            print("сегодня уже собирали")
            sys.exit(0)

    run(shard=args.shard, shards=max(1, args.shards), scope=args.scope)
    if args.notify:
        notify()

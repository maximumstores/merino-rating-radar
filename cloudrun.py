"""Rating Radar в Cloud Run (после переезда с GitHub Actions и Heroku): одна точка входа для заданий.

    python cloudrun.py collect   — сбор; задание из 10 задач, шард = CLOUD_RUN_TASK_INDEX (как матрица в collect.yml)
    python cloudrun.py finish    — после сбора: «последнее по ASIN», прогноз, алерты по портфелям, сводка по конкурентам
    python cloudrun.py bot       — команды Telegram-ботов (/start и др.)
    python cloudrun.py tick      — раз в 30 мин: если пришло время автосбора из настроек дашборда — запускает rr-collect
    python cloudrun.py nightly   — раз в сутки ночью: обновить каталог наших ASIN из витрины хаба и собрать по нему рейтинги
    python cloudrun.py catalog   — только обновить каталог

Секреты: DATABASE_URL и SCRAPINGDOG_API_KEY — переменными из Secret Manager; токены Telegram-ботов — одним
секретом rr-env (строки KEY=VALUE), смонтированным файлом /secrets/rr-env/env. Значения нигде не печатаются.
"""
import os
import subprocess
import sys

ENV_FILE = os.environ.get("RR_ENV_FILE", "/secrets/rr-env/env")
if os.path.exists(ENV_FILE):
    from dotenv import load_dotenv
    load_dotenv(ENV_FILE, override=False)

os.environ.setdefault("RADAR_TZ", "Europe/Kyiv")
os.environ.setdefault("RADAR_WORKERS", "3")     # 10 задач x 3 = 30 одновременных: Scrapingdog Standard (лимит 50) + Listings до 12
os.environ.setdefault("RADAR_BATCH", "50")
os.environ.setdefault("DB_POOL_MAX", "6")
os.environ.setdefault("BSR_RETRIES", "3")


def step(title, args):
    print(f"== {title}", flush=True)
    r = subprocess.run([sys.executable, *args])
    if r.returncode:
        print(f"   {title}: код {r.returncode}", flush=True)
    return r.returncode


def collect():
    shard = int(os.environ.get("CLOUD_RUN_TASK_INDEX", "0"))
    shards = int(os.environ.get("CLOUD_RUN_TASK_COUNT", "1"))
    args = ["radar_scheduled.py", "--shard", str(shard), "--shards", str(shards), "--scope", os.environ.get("RADAR_SCOPE", "all")]
    if os.environ.get("RADAR_FORCE") == "1":
        args.append("--force")
    return step(f"сбор, шард {shard} из {shards}", args)


def finish():
    bad = 0
    bad |= step("последнее по ASIN", ["-c", "import collector; print('asin_latest:', collector.refresh_latest())"])
    os.environ.setdefault("FORECAST_HORIZON", "14")
    bad |= step("прогноз рейтинга", ["forecast.py", "--save", "--if-new-data"])
    os.environ.setdefault("PORTFOLIO_REPORT_TIMES", "09:00,17:00")
    bad |= step("алерты по портфелям", ["-c", (
        "import os, notifier\n"
        "ok, why = notifier.due_now('portfolio_report', os.environ.get('PORTFOLIO_REPORT_TIMES', '09:00,17:00'), mark=False)\n"
        "print('пропуск отправки:', why) if not ok else None\n"
        "res = notifier.notify_portfolios(header='Rating Radar — сбор') if ok else {}\n"
        "ok and any(v[0] for v in res.values()) and notifier.mark_sent('portfolio_report', why)\n")])
    os.environ.setdefault("COMP_MIN_REVIEWS", "20")
    os.environ.setdefault("COMP_REPORT_TIMES", "09:00,17:00")
    bad |= step("сводка по конкурентам", ["comp_report.py", "--at", os.environ["COMP_REPORT_TIMES"]])
    return bad


def bot():
    return step("команды ботов", ["-c", "import notifier; print('обработано:', notifier.process_all_channels())"])


def tick():
    """Автосбор по времени из дашборда (radar_settings), как раньше делал cron collect.yml каждые 30 минут,
    но без подъёма 10 задач впустую: проверка — одна маленькая задача, сбор — только когда пора."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    import psycopg2
    import gcp_run
    tz = ZoneInfo(os.environ["RADAR_TZ"])
    with psycopg2.connect(os.environ["DATABASE_URL"]) as c, c.cursor() as cur:
        cur.execute("SELECT key, value FROM radar_settings WHERE key IN ('auto_enabled','auto_time')")
        cfg = dict(cur.fetchall())
        # последний прогон любого статуса: «уже собирали сегодня» или «идёт прямо сейчас»
        cur.execute("SELECT started_at, status FROM collection_runs ORDER BY started_at DESC LIMIT 1")
        last = cur.fetchone()
    if str(cfg.get("auto_enabled", "0")) != "1":
        print("автосбор выключен в настройках"); return 0
    now = datetime.now(tz)
    if now.strftime("%H:%M") < str(cfg.get("auto_time", "13:00")):
        print("ещё не время"); return 0
    if last and last[0] and last[0].astimezone(tz).date() == now.date():
        if last[1] == "done":
            print("сегодня уже собирали"); return 0
        # «running» младше 2 часов — сбор идёт; старше — прогон оборвался, можно запускать заново
        if last[1] == "running" and (now - last[0].astimezone(tz)).total_seconds() < 7200:
            print("идёт сбор"); return 0
    ok, msg = gcp_run.run_collect(scope="all", force=True)
    print(msg)
    return 0 if ok else 1


def nightly():
    """Ночной сбор каталога (задание rr-catalog, расписание — раз в сутки): обновить список из витрины хаба и
    запустить rr-collect только по каталогу. Задач меньше, потоков в задаче больше: сбор ждёт ответов сети,
    а не считает, так что одновременных запросов столько же (30), а процессорного времени втрое меньше."""
    import catalog
    import gcp_run
    if catalog.markets_setting() is None:
        print("каталог выключен (RADAR_CATALOG_MARKETS пуст)"); return 0
    sync_catalog()
    ok, msg = gcp_run.run_collect(scope="catalog", force=True,
                                  tasks=os.environ.get("CATALOG_TASKS", "5"),
                                  workers=os.environ.get("CATALOG_WORKERS", "6"),
                                  timeout=os.environ.get("CATALOG_TIMEOUT", "21600s"))
    print(msg)
    return 0 if ok else 1


def sync_catalog():
    """Перед сбором обновляет каталог наших ASIN из витрины хаба. Ошибка не мешает сбору: остаётся прошлый каталог."""
    try:
        import catalog
        if catalog.markets_setting() is None:
            print("каталог выключен (RADAR_CATALOG_MARKETS пуст)"); return 0
        print("каталог:", catalog.sync(), flush=True)
    except Exception as e:
        print("каталог не обновился:", str(e)[:300], flush=True)
    return 0


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "collect"
    sys.exit({"collect": collect, "finish": finish, "bot": bot, "tick": tick, "nightly": nightly, "catalog": sync_catalog}[mode]())

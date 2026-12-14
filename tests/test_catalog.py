"""Каталог: разбор ответа витрины, паренты, загрузка и запись замеров.
Запуск: python -m unittest discover tests. Проверки с базой идут, только если задан TEST_DATABASE_URL
(локальная временная база; в рабочую базу тесты не ходят)."""
import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import catalog  # noqa: E402

DB = os.environ.get("TEST_DATABASE_URL")


def row(market, asin, parent=None, active=True, stores="GearGuyz", title="t"):
    return {"market": market, "asin": asin, "parent_asin": parent, "title": title, "image_url": None,
            "stores": stores, "store_count": len(stores.split(" · ")), "status": "active" if active else "inactive",
            "active": active}


class Pure(unittest.TestCase):
    def test_clean_rows(self):
        got = catalog.clean_rows([
            row("uk", "b0aaaaaaa1", "B0PPPPPPP1"), row("UK", "B0AAAAAAA1"),       # повтор ключа
            row("", "B0AAAAAAA2"), row("DE", "короткий"),                          # мусор
            row("DE", "B0AAAAAAA3", "B0AAAAAAA3"),                                 # парент = сам себе → нет парента
        ])
        self.assertEqual([(r["market"], r["asin"], r["parent_asin"]) for r in got],
                         [("UK", "B0AAAAAAA1", "B0PPPPPPP1"), ("DE", "B0AAAAAAA3", None)])

    def test_parent_rows(self):
        ch = catalog.clean_rows([
            row("UK", "B0AAAAAAA1", "B0PPPPPPP1", stores="MR.EQUIPP (EU)"),
            row("UK", "B0AAAAAAA2", "B0PPPPPPP1", stores="MR.EQUIPP (EU) · SIUFooty"),
            row("UK", "B0AAAAAAA3", "B0PPPPPPP2", active=False),                   # неактивный ребёнок парента не даёт
            row("DE", "B0AAAAAAA1", "B0PPPPPPP1"),
        ])
        self.assertEqual(catalog.parent_rows(ch), [
            {"market": "DE", "asin": "B0PPPPPPP1", "stores": "GearGuyz", "store_count": 1},
            {"market": "UK", "asin": "B0PPPPPPP1", "stores": "MR.EQUIPP (EU) · SIUFooty", "store_count": 2},
        ])

    def test_pages(self):
        class Http:
            calls = []
            def get(self, url, **kw):
                Http.calls.append(kw["params"]["pageToken"])
                class R:
                    def raise_for_status(self): pass
                    def json(self): return {"rows": [{"f": [{"v": "DE"}, {"v": "B0AAAAAAA2"}, {"v": "false"}, {"v": None}]}]}
                return R()
        body = {"schema": {"fields": [{"name": "market"}, {"name": "asin"}, {"name": "active"}, {"name": "store_count"}]},
                "rows": [{"f": [{"v": "UK"}, {"v": "B0AAAAAAA1"}, {"v": "true"}, {"v": "2"}]}],
                "jobReference": {"jobId": "j1", "location": "EU"}, "pageToken": "p2"}
        got = catalog._read_pages(body, "http://x", {}, Http())
        self.assertEqual(Http.calls, ["p2"])
        self.assertEqual(got, [{"market": "UK", "asin": "B0AAAAAAA1", "active": True, "store_count": 2},
                               {"market": "DE", "asin": "B0AAAAAAA2", "active": False, "store_count": None}])

    def test_markets_setting(self):
        old = os.environ.get("RADAR_CATALOG_MARKETS")
        try:
            for raw, want in (("", None), ("all", "ALL"), ("uk, de", {"UK", "DE"})):
                os.environ["RADAR_CATALOG_MARKETS"] = raw
                self.assertEqual(catalog.markets_setting(), want)
        finally:
            os.environ.pop("RADAR_CATALOG_MARKETS", None)
            if old is not None:
                os.environ["RADAR_CATALOG_MARKETS"] = old


@unittest.skipUnless(DB, "нет TEST_DATABASE_URL")
class WithDb(unittest.TestCase):
    def setUp(self):
        os.environ["DATABASE_URL"] = DB
        with catalog._conn() as c, c.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS catalog_asins, rating_daily")
        os.environ["RADAR_CATALOG_MARKETS"] = "UK"

    def q(self, sql):
        with catalog._conn() as c, c.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()

    def test_sync_targets_and_gone(self):
        rows = [row("UK", "B0AAAAAAA1", "B0PPPPPPP1"), row("UK", "B0AAAAAAA2", "B0PPPPPPP1"),
                row("UK", "B0AAAAAAA3", active=False), row("DE", "B0AAAAAAA1", "B0PPPPPPP1"),
                row("DE", "B0PPPPPPP1")]                 # парент, который Amazon отдал своей строкой
        r = catalog.sync(rows)
        self.assertEqual((r["rows"], r["active"], r["parents"], r["gone"]), (5, 4, 2, 0))
        self.assertEqual(self.q("SELECT market, asin FROM catalog_asins WHERE kind = 'parent' ORDER BY 1"),
                         [("DE", "B0PPPPPPP1"), ("UK", "B0PPPPPPP1")])
        self.assertEqual(catalog.targets(), [("B0AAAAAAA1", "UK"), ("B0AAAAAAA2", "UK"), ("B0PPPPPPP1", "UK")])
        os.environ["RADAR_CATALOG_MARKETS"] = "ALL"
        self.assertEqual(len(catalog.targets()), 5)
        os.environ["RADAR_CATALOG_MARKETS"] = ""
        self.assertEqual(catalog.targets(), [])
        # маленький снимок (1 активный из 3) не применяется; с force — применяется, пропавшие сняты со сбора
        r = catalog.sync([row("UK", "B0AAAAAAA1", "B0PPPPPPP1")])
        self.assertTrue(r["skipped"])
        r = catalog.sync([row("UK", "B0AAAAAAA1", "B0PPPPPPP1")], force=True)
        self.assertEqual(r["gone"], 4)   # UK …A2, UK …A3, DE …A1 и парент DE
        self.assertEqual(self.q("SELECT count(*) FROM catalog_asins")[0][0], 6)           # строки не удаляются
        self.assertEqual(self.q("SELECT count(*) FROM catalog_asins WHERE active")[0][0], 2)
        # вернулся в снимок — снова в сборе, отметка «пропал» снята
        catalog.sync(rows, force=True)
        self.assertEqual(self.q("SELECT count(*) FROM catalog_asins WHERE gone_at IS NOT NULL")[0][0], 0)

    def test_save_daily(self):
        catalog.sync([row("UK", "B0AAAAAAA1"), row("DE", "B0AAAAAAA1")])
        keys = {("B0AAAAAAA1", "UK"), ("B0AAAAAAA1", "DE")}
        day = datetime.date(2026, 12, 13)
        n = catalog.save_daily([
            {"asin": "B0AAAAAAA1", "_market": "UK", "rating": 4.3, "count": 120, "hist": {"5": 70}, "bsr": "#1,234 in Clothing", "source": "UK"},
            {"asin": "B0AAAAAAA1", "_market": "DE", "rating": 4.5, "count": 300, "hist": {}, "source": "DE"},
            {"asin": "B0ZZZZZZZ9", "_market": "UK", "rating": 5.0, "count": 1},      # не из каталога
            {"asin": "B0AAAAAAA1", "_market": None, "rating": 1.0, "count": 1},      # старый список без страны
        ], keys, day)
        self.assertEqual(n, 2)
        self.assertEqual(self.q("SELECT market, rating::float, review_count FROM rating_daily ORDER BY market"),
                         [("DE", 4.5, 300), ("UK", 4.3, 120)])
        # повтор в тот же день: пустое не затирает, новое обновляет
        catalog.save_daily([{"asin": "B0AAAAAAA1", "_market": "UK", "rating": None, "count": 121, "hist": {}}], keys, day)
        self.assertEqual(self.q("SELECT rating::float, review_count, histogram_json FROM rating_daily WHERE market = 'UK'"),
                         [(4.3, 121, {"5": 70})])
        self.assertEqual(self.q("SELECT count(*) FROM rating_daily")[0][0], 2)

    def test_save_daily_badges(self):
        catalog.sync([row("UK", "B0AAAAAAA1")])
        keys = {("B0AAAAAAA1", "UK")}
        day = datetime.date(2026, 12, 14)
        catalog.save_daily([{"asin": "B0AAAAAAA1", "_market": "UK", "rating": 4.2, "count": 10, "hist": {},
                             "price": "£22.94 with 6 percent savings", "often_returned": True, "amazon_choice": False,
                             "deal_info": "Coupon", "availability": "In stock"}], keys, day)
        self.assertEqual(self.q("SELECT price, discount, often_returned, amazon_choice, deal_info, availability FROM rating_daily"),
                         [("£22.94", "-6%", True, False, "Coupon", "In stock")])
        # откат на HTML-парсер плашек не знает — прежние значения остаются
        catalog.save_daily([{"asin": "B0AAAAAAA1", "_market": "UK", "rating": 4.2, "count": 11, "hist": {}}], keys, day)
        self.assertEqual(self.q("SELECT often_returned, price FROM rating_daily"), [(True, "£22.94")])
        self.assertEqual(catalog.split_price("€44,99"), ("€44,99", None))
        self.assertEqual(catalog.split_price(""), (None, None))


if __name__ == "__main__":
    unittest.main()

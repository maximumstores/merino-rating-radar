"""Место в рейтинге (BSR) по странам. Запуск: python -m unittest discover tests.
Строки — в том виде, как их пишет Amazon в каждой стране; UK и FR — без «#»."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import collector as c  # noqa: E402

CASES = {
    "UK": ("Best Sellers Rank", "7,756 in Fashion (See Top 100 in Fashion) 12 in Men's Thermal Tops", 7756),
    "FR": ("Classement des meilleures ventes d'Amazon", "4 873 en Mode (Voir les 100 premiers en Mode) 9 en T-shirts thermiques homme", 4873),
    "US": ("Best Sellers Rank", "#12,982 in Clothing, Shoes & Jewelry (See Top 100 in Clothing) #8 in Men's Base Layers", 12982),
    "DE": ("Amazon Bestseller-Rang", "Nr. 715 in Fashion (Siehe Top 100 in Fashion) Nr. 3 in Herren-T-Shirts", 715),
    "IT": ("Posizione nella classifica Bestseller di Amazon", "n. 2.403 in Moda (Visualizza i Top 100 nella categoria Moda) n. 5 in Magliette", 2403),
    "ES": ("Clasificación en los más vendidos de Amazon", "nº1.234 en Moda (Ver el Top 100 en Moda) nº7 en Camisetas", 1234),
}


def rank(obj, market):
    return c.bsr_to_int(c.parse_product_json(obj, "B0AAAAAAA1", market)["bsr"])


SUB = {"UK": (12, "Men's Thermal Tops"), "FR": (9, "T-shirts thermiques homme"), "US": (8, "Men's Base Layers"),
       "DE": (3, "Herren-T-Shirts"), "IT": (5, "Magliette"), "ES": (7, "Camisetas")}


def sub(obj, market):
    p = c.parse_product_json(obj, "B0AAAAAAA1", market)
    return p["bsr_sub"], p["bsr_sub_name"]


class SubCategory(unittest.TestCase):
    def test_every_country(self):
        for m, (label, text, main) in CASES.items():
            shapes = {
                "характеристики": {"product_information": {label: text}},
                "строка": {"best_sellers_rank": [text]},
                "две строки": {"best_sellers_rank": [text.split(")")[0] + ")", text.split(")")[1].strip()]},
                "объекты": {"best_sellers_rank": [{"category": "Fashion", "rank": str(main)}, {"category": SUB[m][1], "rank": f"#{SUB[m][0]}"}]},
            }
            for name, obj in shapes.items():
                with self.subTest(market=m, shape=name):
                    self.assertEqual(sub(obj, m), SUB[m])

    def test_page(self):
        for m, (label, text, _main) in CASES.items():
            head, tail = text.split(")")
            num, name = tail.strip()[:-len(SUB[m][1])].strip(), SUB[m][1]
            html = (f"<div id='detailBullets_feature_div'><li>Size: 5 in stock</li><li><span>{label}:</span> {head})"
                    f"<ul><li><span>{num} <a href='#'>{name}</a></span></li></ul></li><li>Customer Reviews: 4.5</li></div>")
            soup = c.BeautifulSoup(html, "html.parser")
            with self.subTest(market=m):
                self.assertEqual(c.parse_sub_page(soup, c.parse_bsr(soup, html, m), m), SUB[m])

    def test_no_subcategory_is_none(self):
        for obj in ({"best_sellers_rank": ["#12,982 in Clothing (See Top 100 in Clothing)"]}, {}, {"title": "Pack of 3 in Black"},
                    {"best_sellers_rank": [{"category": "Fashion", "rank": 500}]},
                    {"best_sellers_rank": ["#50 in Fashion", "#900 in Other"]}):      # хуже общего — не подкатегория
            self.assertEqual(sub(obj, "US"), (None, None))

    def test_thousands_and_several(self):
        self.assertEqual(sub({"product_information": {"Best Sellers Rank": "#271,234 in Clothing (See Top 100 in Clothing) #1,204 in Men's Base Layers #3,001 in Men's Shirts"}}, "US"),
                         (1204, "Men's Base Layers"))
        self.assertEqual(sub({"product_information": {"Best Sellers Rank": "7,756 in Fashion 12 in Men's Thermal Tops"}}, "UK"), (12, "Men's Thermal Tops"))


class Bsr(unittest.TestCase):
    def test_every_country_every_shape(self):
        for m, (label, text, want) in CASES.items():
            num = text.split(" in ")[0].split(" en ")[0]
            shapes = {
                "характеристики": {"product_information": {label: text}},
                "список строк": {"best_sellers_rank": [text]},
                "список объектов": {"best_sellers_rank": [{"category": "Fashion", "rank": num}]},
                "объект без места": {"best_sellers_rank": [{"category": "x"}], "product_information": {label: text}},
            }
            for name, obj in shapes.items():
                with self.subTest(market=m, shape=name):
                    self.assertEqual(rank(obj, m), want)

    def test_page(self):
        for m, (label, text, want) in CASES.items():
            html = f"<div id='detailBullets_feature_div'><li>Size: 5 in stock</li><li><span>{label}: {text}</span></li></div>"
            with self.subTest(market=m):
                self.assertEqual(c.bsr_to_int(c.parse_bsr(c.BeautifulSoup(html, "html.parser"), html, m)), want)

    def test_other_numbers_are_not_rank(self):
        for obj in ({"product_information": {"Stock": "Only 5 in stock"}}, {"title": "Pack of 3 in Black"},
                    {"best_sellers_rank": [{"category": "x"}]}, {}):
            self.assertIsNone(rank(obj, "UK"))


if __name__ == "__main__":
    unittest.main()

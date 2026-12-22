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

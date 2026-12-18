import unittest
from official_products import official_products
from manufacturer_sources import parse_enterrise
class OfficialProductsTests(unittest.TestCase):
    def test_future_products_titles_and_common_names_without_inventing_models(self):
        html='<div class="card-slot"><p class="name">スマスロ モンスターハンターライズ：サンブレイク</p><div class="to-sp"><a href="./slot/mhrsb/">特設サイト</a></div></div><a href="slot.php?page=2">次へ</a>'
        rows,pages=parse_enterrise(html,'https://www.enterrise.co.jp/slot.php')
        self.assertEqual(pages,['https://www.enterrise.co.jp/slot.php?page=2'])
        entries=official_products({'enterrise':{'products':rows,'status':'fresh'}})
        self.assertEqual(len(entries),1)
        self.assertNotIn('modelName',entries[0])
        self.assertIn('モンハンサンブレイク',entries[0]['aliases'])
        self.assertIn('モンスターハンター サンブレイク',entries[0]['aliases'])
        self.assertFalse(entries[0]['manufacturerMatch']['stale'])
        stale=official_products({'enterrise':{'products':rows,'status':'stale'}})
        self.assertEqual(stale[0]['id'],entries[0]['id'])
        self.assertTrue(stale[0]['manufacturerMatch']['stale'])
    def test_schema_change_and_external_links_rejected(self):
        for html in ['', '<div class="card-slot"><p class="name">新機種</p><div class="to-sp"><a href="https://other.example/slot/new/">製品</a></div></div>']:
            with self.assertRaises(ValueError):parse_enterrise(html,'https://www.enterrise.co.jp/slot.php')

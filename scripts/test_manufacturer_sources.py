import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import match_manufacturer_names as matcher
from manufacturer_sources import parse_net, parse_takao, maruhon_links, collect_extra


def machine(model, maker, kind='pachislot'):
    return {'id': 'future', 'name': model, 'reading': model, 'modelName': model,
            'manufacturer': maker, 'kind': kind, 'aliases': [], 'nameOrigin': 'notice'}


def net_card(name='未来の新機種', model='L新型式ZZ', maker='株式会社新しい製造元', year=2027):
    return f'<li class="product-list release-{year}"><a href="/future/"><h3>{name}</h3><p class="caption">説明文<br>型式名：{model}　製造：{maker}</p></a></li>'


class AdditionalSourceTests(unittest.TestCase):
    def test_net_source_failure_keeps_previously_confirmed_future_name(self):
        rows, _ = parse_net('<ul id="productlist">'+net_card()+'</ul>', matcher.SOURCES['net']['indexes'][0])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            matcher.save(root/'catalog.json', {'machines': [machine('L新型式ZZ', '株式会社新しい製造元')]})
            matcher.save(root/'state.json', {'net': {'products': rows, 'status': 'fresh', 'fetchedAt': '2027-01-01T00:00:00Z'}})
            args = ['match', '--catalog', str(root/'catalog.json'), '--state', str(root/'state.json'), '--report', str(root/'report.json')]
            with patch('sys.argv', args), patch.dict(matcher.SOURCES, {'net': matcher.SOURCES['net']}, clear=True), patch.object(matcher, 'collect_source', side_effect=TimeoutError('site unavailable')):
                matcher.main()
            result = json.loads((root/'catalog.json').read_text())['machines'][0]
            self.assertEqual(result['name'], '未来の新機種')
            self.assertTrue(result['manufacturerMatch']['stale'])
            self.assertEqual(result['manufacturerMatch']['fetchedAt'], '2027-01-01T00:00:00Z')

    def test_future_net_product_and_unregistered_manufacturer_are_discovered(self):
        html = '<ul id="productlist">'+net_card()+'</ul>'
        with patch.object(matcher.OfficialClient, 'fetch', side_effect=lambda url, **kw: '' if url.endswith('/robots.txt') else html):
            rows = matcher.collect_source('net')
        catalog, report = matcher.enrich({'machines': [machine('Ｌ新型式ＺＺ', '株式会社 新しい製造元')]},
                                        {'net': {'products': rows, 'status': 'fresh'}})
        self.assertEqual(catalog['machines'][0]['name'], '未来の新機種')
        self.assertEqual(catalog['machines'][0]['modelName'], 'Ｌ新型式ＺＺ')
        self.assertEqual(report['matchMethods']['official-model-pair'], 1)
        self.assertFalse(matcher.candidate_matches(machine('L新型式ZZ', '別の製造元'), rows, 'net'))
        self.assertFalse(matcher.candidate_matches(machine('L新型式ZA', '新しい製造元'), rows, 'net'))
        self.assertFalse(matcher.candidate_matches(machine('L新型式ZZ', '新しい製造元', 'pachinko'), rows, 'net'))

    def test_net_combined_variants_are_not_assigned_the_same_title(self):
        card = net_card().replace('</p>', '<br>型式名：L別型式AA 製造：株式会社別工場</p>')
        self.assertEqual(parse_net('<ul id="productlist">'+card+'</ul>', matcher.SOURCES['net']['indexes'][0])[0], [])

    def test_net_missing_maker_does_not_guess_group_company(self):
        card = net_card().replace('製造：株式会社新しい製造元', 'メーカー非公開')
        self.assertEqual(parse_net('<ul id="productlist">'+card+'</ul>', matcher.SOURCES['net']['indexes'][0])[0], [])

    def test_net_follows_new_pages_but_rejects_external_pagination(self):
        html = '<ul id="productlist">'+net_card()+'</ul><ul class="pager"><a class="next" href="https://evil.example/product/page/2">次</a></ul>'
        with self.assertRaises(ValueError):
            parse_net(html, matcher.SOURCES['net']['indexes'][0])
        with patch.object(matcher.OfficialClient, 'fetch', side_effect=lambda url, **kw:
                          '' if url.endswith('/robots.txt') else
                          html.replace('https://evil.example/product/page/2', '/product/page/2') if url.endswith('/product') else
                          '<ul id="productlist">'+net_card('別の未来機種', 'L次の型式AA')+'</ul>'):
            self.assertEqual(len(matcher.collect_source('net')), 2)

    def test_net_stops_at_legacy_only_page_and_rejects_changed_layout(self):
        html = '<ul id="productlist">'+net_card(year=2017)+'</ul><ul class="pager"><a class="next" href="/product/page/99">次</a></ul>'
        self.assertEqual(parse_net(html, matcher.SOURCES['net']['indexes'][0]), ([], None))
        with self.assertRaises(ValueError):
            parse_net('<html>アクセス確認</html>', matcher.SOURCES['net']['indexes'][0])

    def test_future_takao_title_matches_only_same_series_kind_and_maker(self):
        html = '<div class="box-1"><h3 class="under-h3">P 未来物語3</h3><div class="box-img-1"><a href="2027/future.html">製品</a></div></div>'
        rows = parse_takao(html, matcher.SOURCES['takao']['indexes'][0])
        self.assertTrue(matcher.candidate_matches(machine('P未来物語3V2A', '株式会社高尾', 'pachinko'), rows, 'takao'))
        for raw, maker in [('P未来物語4V2A', '高尾'), ('e未来物語3V2A', '高尾'), ('P未来物語3V2A', '別会社'), ('P未来物語3LT', '高尾')]:
            self.assertFalse(matcher.candidate_matches(machine(raw, maker, 'pachinko'), rows, 'takao'))

    def test_maruhon_discovers_future_year_and_slot_category_without_year_dictionary(self):
        index = matcher.SOURCES['maruhon']['indexes'][0]
        home = '<a href="/product/p-2028/">最新</a><a href="https://evil.example/product/p-2028">外部</a>'
        page = '<section class="page_models"><div class="model_box"><dl><dt>P未来物語3</dt></dl></div></section><a href="/product/s-2028">スロット</a>'
        slot = '<section class="page_models"><div class="model_box"><dl><dt>L未来物語4</dt></dl></div></section>'
        self.assertEqual(maruhon_links(home, index), {index+'p-2028'})
        class Client:
            def fetch(self, url):
                return {index: home, index+'p-2028': page, index+'s-2028': slot}[url]
        rows = collect_extra('maruhon', Client())
        self.assertEqual([r['kind'] for r in rows], ['pachinko', 'pachislot'])
        self.assertTrue(matcher.candidate_matches(machine('P未来物語3DL', 'マルホン工業株式会社', 'pachinko'), rows, 'maruhon'))
        self.assertFalse(matcher.candidate_matches(machine('P未来物語3ST', 'マルホン工業株式会社', 'pachinko'), rows, 'maruhon'))

    def test_takao_ambiguous_variants_remain_pending(self):
        index = matcher.SOURCES['takao']['indexes'][0]
        from manufacturer_sources import product
        rows = [product('P未来物語3', index, index, '高尾'), product('P未来物語3 99ver.', index, index, '高尾')]
        catalog, report = matcher.enrich({'machines': [machine('P未来物語3V2A', '株式会社高尾', 'pachinko')]},
                                        {'takao': {'products': rows, 'status': 'fresh'}})
        self.assertEqual(report['counts']['matched'], 0)
        self.assertEqual(catalog['machines'][0]['nameOrigin'], 'notice')


if __name__ == '__main__':
    unittest.main()
